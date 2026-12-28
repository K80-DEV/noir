"""What runs when NOIR restarts goes on afterwards: real processes and a model server that waits in the middle of an answer."""
import contextlib
import http.client
import http.server
import json
import os
import shutil
import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import ha_pair
import test_long_tasks


def text(*parts):
    return [{"content": p} for p in parts]


def call(command):
    return [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "execute_shell", "arguments": json.dumps({"command": command})}}]}]


class GoOnTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "vault.key").write_bytes(os.urandom(4096))
        case, self.plans, self.asked, self.lock, self.free = self, {}, {}, threading.Lock(), threading.Event()
        self.addCleanup(self.free.set)

        class Models(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                said = json.dumps(body["messages"])
                key = next((k for k in case.plans if "request " + k in said), None)
                with case.lock:
                    steps = []
                    if key and body.get("stream"):       # not for a title
                        case.asked.setdefault(key, []).append(body["messages"])
                        steps = case.plans[key].pop(0) if case.plans[key] else text("Nothing planned")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                with contextlib.suppress(OSError):
                    for step in steps:
                        if step == "wait":
                            while not case.free.wait(0.2):
                                self.wfile.write(b": still here\n\n")
                                self.wfile.flush()
                            return
                        end = "tool_calls" if "tool_calls" in step else None
                        self.wfile.write(b"data: " + json.dumps({"choices": [{"index": 0, "delta": step, "finish_reason": end}]}).encode() + b"\n\n")
                        self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")

        self.models = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Models)
        self.models.daemon_threads = True
        threading.Thread(target=self.models.serve_forever, daemon=True).start()
        self.addCleanup(self.models.server_close)
        self.addCleanup(self.models.shutdown)
        self.noir = ha_pair.Server(self, self.root, "one")
        self.noir.make_owner("owner")
        for key, value in (("model_provider", "custom"), ("model", "main"), ("model_custom", "http://127.0.0.1:%d/v1" % self.models.server_port),
                           ("shell_approval", "off"), ("title_gen", "off")):
            self.noir.sql("INSERT OR REPLACE INTO settings (username, key, value) VALUES ('owner',?,?)", (key, value))
        self.noir.start()
        self.until(self.answers)
        self.noir.login("owner")

    def until(self, what, seconds=45):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
                if found := what():
                    return found
            time.sleep(0.1)
        self.fail((self.noir.home / "log").read_text()[-4000:])

    def answers(self):
        return self.noir.send("GET", "/health", raw=True)[0] == 200

    def chat(self, key):
        """Asks in a chat of its own and collects what the page gets."""
        events = []

        def read():
            client = http.client.HTTPConnection("127.0.0.1", self.noir.port, timeout=60)
            with contextlib.closing(client), contextlib.suppress(OSError, http.client.HTTPException):
                client.request("POST", "/api/chat", json.dumps({"conversation_id": "chat-" + key, "message": "request " + key}),
                               {"Cookie": self.noir.cookie, "Content-Type": "application/json"})
                kind = ""
                for line in client.getresponse():
                    if line.startswith(b"event:"):
                        kind = line[6:].strip().decode()
                    elif line.startswith(b"data:"):
                        events.append((kind, json.loads(line[5:])))
        threading.Thread(target=read, daemon=True).start()
        return events

    def said(self, chat):
        return self.noir.sql("SELECT role, content, tool_calls, stopped, blocks FROM messages WHERE conv_id=? ORDER BY ts, rowid", (chat,))

    def pid_start(self):
        return Path("/proc/%d/stat" % self.noir.process.pid).read_text().rsplit(")", 1)[1]

    def restart(self):
        self.assertEqual(200, self.noir.send("POST", "/api/tls", {"action": "restart"})[0])

    def boots(self):
        return (self.noir.home / "log").read_text().count(" listening on ")

    def test_answers_go_on_after_a_restart(self):
        done = self.root / "done"
        self.plans = {
            "half": [text("One two ", "thr") + ["wait"], text("ee four")],
            "tool": [text("I look. ") + call("sleep 2; echo ran >> %s; echo fine" % done), text("All is fine")],
            "thinks": [[{"reasoning_content": "Hmm"}, "wait"], [{"reasoning_content": "Aha"}, {"content": "Got it"}]],
            "quick": [text("Ready")]}
        views = {key: self.chat(key) for key in self.plans}
        self.until(lambda: self.said("chat-quick")[1:])
        self.until(lambda: any(k == "message" and "thr" in d["content"] for k, d in views["half"]))
        self.until(lambda: any(k == "tool_call" for k, _ in views["tool"]))
        self.until(lambda: any(k == "reasoning" for k, _ in views["thinks"]))
        self.restart()
        self.until(lambda: any(k == "restart" for k, _ in views["half"]))
        self.assertFalse([k for k, _ in views["half"] if k in ("stopped", "error", "done")])
        self.until(lambda: self.boots() == 2 and self.answers())
        # The page comes back and sees the answer from its beginning.
        status, seen = self.noir.send("GET", "/api/stream/chat-half", raw=True)
        self.assertEqual(200, status)
        self.assertEqual("One two three four", "".join(json.loads(l[6:])["content"] for l in seen.decode().split("event: message\n")[1:] for l in [l.split("\n")[0]]))
        for key, answer in (("half", "One two three four"), ("tool", "All is fine"), ("thinks", "Got it"), ("quick", "Ready")):
            rows = self.until(lambda: self.said("chat-" + key)[1:])
            self.assertEqual([("assistant", answer, 0)], [(r[0], r[1], r[3]) for r in rows], key)
        self.assertEqual("ran\n", done.read_text())             # the tool ran once
        self.assertIn("fine", self.asked["tool"][1][-1]["content"])
        self.assertEqual("tool", self.asked["tool"][1][-1]["role"])
        kept = self.said("chat-tool")[1]
        self.assertEqual(1, len(json.loads(kept[2])))
        self.assertEqual(["t", "x", "t"], [b["k"] for b in json.loads(kept[4])])
        self.assertIn("Go on exactly where you stopped", self.asked["half"][1][-1]["content"])
        self.assertEqual("One two thr", self.asked["half"][1][-2]["content"])
        self.assertEqual("user", self.asked["thinks"][1][-1]["role"])
        self.assertFalse((self.noir.state / "go-on.json").exists())
        self.until(lambda: not self.noir.send("GET", "/api/stream/chat-tool")[1]["active"])

    def test_a_stopped_service_a_long_tool_a_task_and_a_long_task(self):
        done = self.root / "done"
        self.plans = {
            "slow": [call("echo began >> %s; sleep 14; echo ended >> %s" % (done, done)), text("I looked first")],
            "task": [text("The report ") + ["wait"], text("is ready")],
            "goal": [text("Step ") + ["wait"], text("one done")]}
        status, said = self.noir.send("POST", "/api/tasks", {"name": "Report", "cron": "0 0 1 1 *", "prompt": "request task"})
        self.assertEqual(200, status, said)
        self.assertEqual(200, self.noir.send("POST", "/api/tasks/run", {"id": said.get("id") or said["task"]["id"]})[0])
        self.noir.add_chat("chat-goal", "Goal")
        status, said = self.noir.send("POST", "/api/loops/start", {"action": "long", "conv_id": "chat-goal", "goal": "request goal", "max_steps": 1})
        self.assertEqual(200, status, said)
        view = self.chat("slow")
        self.until(lambda: any(k == "tool_call" for k, _ in view) and done.exists() and self.asked.get("task") and self.asked.get("goal"))
        time.sleep(0.5)
        self.noir.process.send_signal(signal.SIGTERM)
        self.noir.process.wait(20)
        kept = self.noir.state / "go-on.json"
        self.assertEqual(0o600, kept.stat().st_mode & 0o777)
        self.assertEqual({"chat", "task", "loop"}, {r["kind"] for r in json.loads(kept.read_text())})
        self.noir.start()
        self.until(self.answers)
        self.until(lambda: self.said("chat-slow")[1:])
        self.assertEqual("I looked first", self.said("chat-slow")[1][1])
        self.assertIn("the result is not known", self.asked["slow"][1][-1]["content"])
        self.assertEqual(1, done.read_text().count("began"))
        chat = self.until(lambda: self.noir.sql("SELECT conv_id, last_result FROM tasks WHERE last_result LIKE 'ok%'"))[0][0]
        self.assertEqual(["user", "assistant"], [r[0] for r in self.said(chat)])
        self.assertEqual("The report is ready", self.said(chat)[1][1])
        self.until(lambda: self.said("chat-goal")[1:])
        self.assertEqual("Step one done", self.said("chat-goal")[1][1])
        self.until(lambda: self.noir.sql("SELECT status, cycles_done FROM loops") == [("paused", 1)])
        self.assertEqual(2, len(self.asked["goal"]))
        self.assertFalse(kept.exists())


class NoRestartTest(unittest.TestCase):
    """In one process: a restart that fails, and records that may not go on."""
    setUpClass = classmethod(test_long_tasks.LongTasksTest.setUpClass.__func__)
    request = classmethod(test_long_tasks.LongTasksTest.request.__func__)
    login = classmethod(test_long_tasks.LongTasksTest.login.__func__)
    setUp = test_long_tasks.LongTasksTest.setUp

    def tearDown(self):
        self.noir._f20_hold.clear()
        self.noir._go_live.clear()
        self.noir._GO_FILE.unlink(missing_ok=True)

    def test_when_the_restart_fails_it_goes_on_right_here(self):
        noir, events, out = self.noir, [], []
        started, free = threading.Event(), threading.Event()

        def slow(name, args, *a, **k):
            self.ran.append(name)
            started.set()
            free.wait(5)
            return "files"
        self.plan = [test_long_tasks.calls("execute_shell"), test_long_tasks.says("Finished")]
        cfg = noir.model_config("owner")[0]
        live = noir._go_new("chat", self.chat, "owner", threading.Event(), off_think=False, names=[], guest=None)
        with patch.object(noir, "execute_tool", slow), patch.object(noir.os, "execv", side_effect=OSError("no")):
            worker = threading.Thread(target=lambda: out.append(noir.agent_loop(
                [{"role": "user", "content": "Do it"}], cfg, lambda kind, data: events.append(kind), live=live, username="owner",
                tool_names=frozenset(["execute_shell"]), conv_id=self.chat)))
            worker.start()
            self.assertTrue(started.wait(5))
            threading.Timer(0.5, free.set).start()
            with self.assertRaises(OSError):
                noir._go_exec("noir.py")
            worker.join(10)
        self.assertEqual("Finished", out[0][0])
        self.assertEqual(["execute_shell"], self.ran)
        self.assertEqual("files", self.asked[-1]["messages"][-1]["content"])
        self.assertNotIn("stopped", events)
        self.assertFalse(noir._f20_hold.is_set() or noir._GO_FILE.exists())

    def test_what_the_user_stopped_stays_stopped(self):
        live = self.noir._go_new("chat", self.chat, "owner", threading.Event(), off_think=False, names=[], guest=None)
        live["cancel"].set()
        self.assertEqual(0, self.noir._go_save(1))
        self.assertFalse(self.noir._GO_FILE.exists())

    def record(self, **more):
        live = self.noir._go_new("chat", self.chat, "owner", threading.Event(), off_think=False, names=["execute_shell"], guest=None)
        live.update(messages=[{"role": "user", "content": "Hi"}], kept=["Half"], rec={"blocks": [], "tools": []})
        return {**json.loads(self.noir._go_text(live)), **more}

    def test_a_record_goes_on_only_for_who_may_still_be_here(self):
        noir = self.noir
        self.assertIsNone(noir._go_chat(self.record(user="somebody")))
        self.assertIsNone(noir._go_chat(self.record(conv="gone")))
        with patch.object(noir, "registry_get_user", lambda name: {"username": name, "status": "disabled", "role": "owner"}):
            self.assertIsNone(noir._go_chat(self.record()))
        self.assertNotIn(self.chat, noir._STREAMS)
        # After a long time nobody waits for the rest, but what was written is not lost.
        noir._go_chat(self.record(at=time.time() - noir._GO_OLD - 60))()
        with contextlib.closing(noir.sqlite3.connect(noir.DB_PATH)) as db:
            self.assertEqual([("Half", 1)], db.execute("SELECT content, stopped FROM messages WHERE conv_id=?", (self.chat,)).fetchall())
        self.assertEqual([], self.asked)
        self.assertNotIn(self.chat, noir._STREAMS)

    def test_a_tool_that_was_taken_away_meanwhile_is_not_used(self):
        noir, used = self.noir, []
        with patch.object(noir, "effective_tool_names", lambda *_: frozenset(["long_task", "web_search"])), \
                patch.object(noir, "_chat_answer", lambda live, tell, cfg, allowed, names: used.append(names)):
            noir._go_chat(self.record())()
        self.assertEqual([frozenset()], used)

    def test_new_messages_wait_and_the_page_is_told_why(self):
        self.noir._f20_hold.set()
        status, said = self.request("/api/chat", cookie=self.owner, body={"conversation_id": self.chat, "message": "Hi"})[:2]
        self.assertEqual((503, True), (status, said["restarting"]))


if __name__ == "__main__":
    unittest.main()
