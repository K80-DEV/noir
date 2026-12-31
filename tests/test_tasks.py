"""Scheduled tasks: backup models, one list for website and app, and who runs a task."""
import contextlib
import http.server
import json
import sqlite3
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import test_mobile_sync

TASKS = "/api/mobile-sync/v1/tasks"


class TasksTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        cls.owner = cls.login("owner")

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        noir, case = self.noir, self
        self.asked, self.plan = [], {}

        class Models(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.asked.append(body)
                step = case.plan[body["model"]]
                step = step.pop(0) if isinstance(step, list) else step
                if isinstance(step, int):
                    self.send_response(step)
                    self.end_headers()
                    self.wfile.write(b'{"error": {"message": "quota is used up"}}')
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for delta in step:
                    if delta == "cut":
                        self.wfile.write(b'data: {"choices": [{"del')
                        self.connection.close()
                        return
                    choice = {"index": 0, "delta": delta}
                    self.wfile.write(b"data: " + json.dumps({"choices": [choice]}).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")

        self.models = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Models)
        self.models.daemon_threads = True
        threading.Thread(target=self.models.serve_forever, daemon=True).start()
        for key, value in (("model_provider", "custom"), ("model", "main"), ("model_params", '{"seed": 7}'),
                           ("model_custom", "http://127.0.0.1:%d/v1" % self.models.server_port)):
            noir.set_setting(key, value, "owner")

    def tearDown(self):
        self.models.shutdown()
        self.models.server_close()
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            for table in ("tasks", "task_runs", "settings"):
                db.execute("DELETE FROM " + table)
            db.commit()
        self.noir._f18_last_min = None

    def ask(self, body, path="", cookie=None):
        return self.request(TASKS + path, cookie=cookie or self.owner, body=body)[:2]

    def listed(self):
        return self.request(TASKS, cookie=self.owner)[1]

    def add(self, **more):
        status, said = self.ask({"name": "Log", "cron": "* * * * *", "prompt": "Look", **more})
        self.assertEqual(200, status, said)
        return said["id"]

    def tick(self, at=None):
        now = at or datetime.now(timezone.utc)
        self.noir._f18_last_min = None
        with patch.object(self.noir, "_f18_pool", None):
            return self.noir._f18_tick(now)

    def task(self, tid):
        return next(t for t in self.listed()["tasks"] if t["id"] == tid)

    @staticmethod
    def refs(*names):
        return [{"provider": "", "model": n} for n in names]

    def test_a_backup_goes_on_without_repeating_a_command(self):
        call = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "run_shell", "arguments": "{}"}}]}
        self.plan = {"main": [[{"content": "First "}, call], [{"content": "half an ans"}, "cut"]],
                     "second": 429, "third": [[{"content": "Done"}]]}
        ran = []
        with patch.object(self.noir, "effective_tool_names", return_value=frozenset(["run_shell"])), \
                patch.object(self.noir, "_command_gate", return_value=None), \
                patch.object(self.noir, "_b19_still_allowed", return_value=True), \
                patch.object(self.noir, "execute_tool", side_effect=lambda *a, **k: ran.append(a) or "files"):
            tid = self.add(backups=self.refs("second", "third"))
            fired, = self.tick()
        self.assertTrue(fired["ok"], fired)
        self.assertEqual(1, len(ran))
        self.assertEqual(["main", "main", "second", "third"], [x["model"] for x in self.asked])
        self.assertEqual("files", self.asked[-1]["messages"][-1]["content"])
        self.assertEqual([7, None], [self.asked[0].get("seed"), self.asked[-1].get("seed")])
        task = self.task(tid)
        self.assertTrue(task["last_model"].endswith("/ third"))
        self.assertIn("HTTP 429 - quota is used up", task["last_result"])
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            text, = db.execute("SELECT content FROM messages WHERE conv_id=? AND role='assistant'", (task["conv_id"],)).fetchone()
        self.assertEqual("Done", text)

    def test_the_default_list_applies_unless_a_task_has_its_own(self):
        self.plan = {"main": 500, "usual": [[{"content": "A"}]] * 1, "own": [[{"content": "B"}]]}
        self.assertEqual(200, self.ask({"backups": self.refs("usual")}, "/defaults")[0])
        first, own, none = self.add(), self.add(backups=self.refs("own")), self.add(backups=[])
        self.tick()
        self.assertTrue(self.task(first)["last_model"].endswith("usual"))
        self.assertTrue(self.task(own)["last_model"].endswith("own"))
        self.assertIsNone(self.task(none)["last_model"])
        self.assertIn("no model answered", self.task(none)["last_result"])
        self.assertEqual(self.refs("usual"), self.listed()["backups"])

    def test_more_than_eight_in_one_minute_all_run(self):
        self.plan = {"main": [[{"content": "A"}]]}
        ids = {self.add() for _ in range(12)}
        self.assertEqual(ids, {x["id"] for x in self.tick()})

    def test_what_was_due_during_a_restart_is_made_up_for_once(self):
        self.plan = {"main": [[{"content": "A"}]]}
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        missed = self.add(cron="%d * * * *" % (now - timedelta(minutes=5)).minute)
        often = self.add()
        not_yet = self.add(cron="%d * * * *" % (now + timedelta(minutes=20)).minute)
        with patch.object(self.noir, "_f18_pool", None):
            self.noir._f18_last_min = now - timedelta(minutes=10)
            self.noir._f18_remember()
            self.noir._f18_last_min = None                     # the server starts anew
            self.noir._f18_recall()
            fired = [x["id"] for x in self.noir._f18_tick(now)]
            self.assertEqual(sorted((missed, often)), sorted(fired))
            self.assertNotIn(not_yet, fired)
            # A clock that was wrong must not hold back everything.
            self.noir._f18_last_min = now + timedelta(days=1)
            self.noir._f18_remember()
            self.noir._f18_last_min = None
            self.noir._f18_recall()
            self.assertIsNone(self.noir._f18_last_min)

    def test_an_empty_answer_and_a_broken_provider_go_to_the_next(self):
        self.plan = {"main": [[]], "last": [[{"content": "Yes"}]]}
        tid = self.add(backups=[{"provider": "groq", "model": "x"}] + self.refs("last"), cloud_ok=True)
        self.tick()
        self.assertTrue(self.task(tid)["last_model"].endswith("last"))
        self.assertIn("empty reply", self.task(tid)["last_result"])
        self.assertIn("not configured", self.task(tid)["last_result"])

    def test_the_cloud_takes_over_from_a_local_model_only_when_allowed(self):
        self.noir.set_setting("model_key_groq", "k", "owner")
        cloud = {"backups": [{"provider": "groq", "model": "x"}]}
        with patch.object(self.noir, "_model_is_local", side_effect=lambda cfg: cfg["provider"] == "custom"):
            status, said = self.ask({"name": "a", "cron": "* * * * *", "prompt": "p", **cloud})
            self.assertEqual((409, "cloud_ok"), (status, said["confirm"]))
            self.assertEqual([], self.listed()["tasks"])
            tid = self.add(**cloud, cloud_ok=True)
            self.add(**cloud)   # asked only once
            self.noir.set_setting("task_cloud_backups", "0", "owner")
            self.plan = {"main": 500}
            self.tick()
        self.assertIn("not allowed to take over", self.task(tid)["last_result"])

    def test_local_addresses(self):
        for base, provider, local in (("http://127.0.0.1:1/v1", "custom", True), ("http://10.0.0.2/v1", "openai", True),
                                      ("https://8.8.8.8/v1", "custom", False), ("http://nowhere.invalid/v1", "ollama", True),
                                      ("http://nowhere.invalid/v1", "openai", False)):
            self.assertEqual(local, self.noir._model_is_local({"base": base, "provider": provider}), base)

    def test_a_run_belongs_to_one_side(self):
        self.plan = {"main": [[{"content": "x"}]] * 3}
        tid = self.add(runs_on="server_phone", wait_minutes=5)
        now = datetime.now(timezone.utc)
        due = now.timestamp() // 60 * 60
        self.tick(now)
        status, run = self.ask({"id": tid, "due": due, "device": "Pixel"}, "/claim")
        self.assertEqual((200, False, "server", "ok"), (status, run["yours"], run["by"], run["state"]))
        # The server was off: the phone runs it, and the server does not run the same minute later.
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            db.execute("DELETE FROM task_runs")
            db.execute("UPDATE tasks SET last_fire_utc=NULL, last_ts=NULL")
            db.commit()
        self.assertTrue(self.ask({"id": tid, "due": due, "device": "Pixel"}, "/claim")[1]["yours"])
        self.assertFalse(self.ask({"id": tid, "due": due, "device": "Tablet"}, "/claim")[1]["yours"])
        self.assertEqual([], self.tick(now))
        self.assertTrue(self.ask({"id": tid, "due": due, "device": "Pixel", "ok": True, "model": "gemma", "result": "fine"}, "/finish")[1]["yours"])
        task = self.task(tid)
        self.assertEqual(("fine | on Pixel", "gemma"), (task["last_result"], task["last_model"]))
        self.assertEqual(1, len(self.asked))

    def test_a_run_that_failed_before_it_did_anything_can_be_taken_over(self):
        self.plan = {"main": 500}
        tid = self.add(runs_on="server_phone")
        now = datetime.now(timezone.utc)
        self.tick(now)
        due = now.timestamp() // 60 * 60
        self.assertTrue(self.ask({"id": tid, "due": due, "device": "Pixel"}, "/claim")[1]["yours"])
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            db.execute("UPDATE task_runs SET state='failed', tools=2")
            db.commit()
        self.assertFalse(self.ask({"id": tid, "due": due, "device": "Tablet"}, "/claim")[1]["yours"])

    def test_a_task_of_a_phone_is_only_listed(self):
        tid = self.add(runs_on="phone", device="Pixel  8")
        self.assertEqual([], self.tick())
        self.assertEqual("Pixel 8", self.task(tid)["device"])

    def test_a_task_that_runs_once(self):
        self.plan = {"main": [[{"content": "x"}]] * 3}
        now = datetime.now(timezone.utc)
        tid = self.add(cron="", run_at=now.timestamp() - 7200)
        self.assertEqual(1, len(self.tick(now)))
        self.assertEqual(0, self.task(tid)["enabled"])
        self.assertEqual([], self.tick(now))
        again = {"id": tid, "name": "Log", "prompt": "Look", "run_at": now.timestamp() - 60}
        self.assertEqual(200, self.ask(again)[0])
        self.assertEqual(1, len(self.tick(now)))
        taken = self.add(cron="", run_at=now.timestamp() - 1200, runs_on="server_phone")
        self.assertEqual([], self.tick(now))
        self.assertEqual(200, self.ask({"id": taken}, "/delete")[0])
        late = self.add(cron="", run_at=now.timestamp() - 3 * 86400)
        self.assertEqual([], self.tick(now))
        self.assertIn("missed", self.task(late)["last_result"])

    def test_a_change_made_elsewhere_is_not_overwritten(self):
        tid = self.add(model={"provider": "", "model": "m"}, wait_minutes=9)
        seen = self.task(tid)
        body = {"id": tid, "name": "New", "cron": seen["cron"], "prompt": "p", "base": seen["updated_at"]}
        self.assertEqual(200, self.ask(body)[0])
        self.assertEqual(409, self.ask(body)[0])
        after = self.task(tid)
        self.assertEqual(("New", {"provider": "", "model": "m"}, 9), (after["name"], after["model"], after["wait_minutes"]))
        self.assertNotIn("lease_token", after)

    def test_a_task_that_only_runs_by_hand(self):
        tid = self.add(cron="", manual=True)
        self.assertEqual(("", 0), (self.task(tid)["cron"], self.task(tid)["enabled"]))

    def test_the_app_names_its_own_tasks(self):
        name = "0b0f7a52-1111-4222-8333-444455556666"
        self.assertEqual([name, name], [self.add(new_id=name), self.add(new_id=name, name="Again")])
        self.assertEqual(["Again"], [t["name"] for t in self.listed()["tasks"]])
        self.assertEqual(400, self.ask({"name": "a", "cron": "* * * * *", "prompt": "p", "new_id": "../x"})[0])

    def test_only_sound_values_and_only_the_owner(self):
        for bad in ({"runs_on": "moon"}, {"wait_minutes": 0}, {"model": {"model": ""}}, {"model": {"provider": "x", "model": "y"}},
                    {"backups": [5]}, {"backups": self.refs(*"abcdefghi")}, {"run_at": "soon"}, {"cron": "x"}):
            self.assertEqual(400, self.ask({"name": "a", "cron": "* * * * *", "prompt": "p", **bad})[0], bad)
        tid = self.add()
        due = time.time() // 60 * 60
        self.assertEqual(409, self.ask({"id": tid, "due": due, "device": "P"}, "/claim")[0])
        for bad in ({"due": due + 1}, {"due": due - 86400 * 30}, {"due": due + 3600}, {"device": "server"}, {"device": ""}):
            self.assertEqual(400, self.ask({"id": tid, "due": due, "device": "P", **bad}, "/claim")[0], bad)
        for path in ("", "/defaults", "/claim", "/delete"):
            self.assertEqual(403, self.ask({"id": tid}, path, cookie=self.alice)[0])
        self.assertEqual(403, self.request(TASKS, cookie=self.alice)[0])

    def test_a_run_outside_the_schedule(self):
        self.plan = {"main": [[{"content": "x"}]]}
        tid = self.add(cron="", run_at=time.time() + 86400)
        self.assertEqual(200, self.ask({"id": tid}, "/run")[0])
        for _ in range(100):
            task = self.task(tid)
            if not task["running"]:
                break
            time.sleep(0.05)
        self.assertEqual(("ok", 1), (task["last_result"], task["enabled"]))
        self.assertEqual(404, self.ask({"id": "x"}, "/run")[0])

    def test_the_agent_can_choose_models(self):
        said = json.loads(self.noir._u46_task_tool("create_task", {
            "name": "a", "cron": "* * * * *", "prompt": "p", "model": "openrouter/vendor/m", "backup_models": ["local-m"]}, "owner"))
        task = self.task(said["id"])
        self.assertEqual({"provider": "openrouter", "model": "vendor/m"}, task["model"])
        self.assertEqual(self.refs("local-m"), task["backups"])

    def test_the_next_run_is_the_first_minute_that_matches(self):
        noir, now = self.noir, int(time.time())
        for zone in ("UTC", "America/Chicago"):
            noir.set_setting("timezone", zone, "owner")
            for cron in ("*/20 9-17 * * 1-5", "15 */2 * * *", "30 7 * * 0,6", "0 9 * * 7"):
                got = noir._task_next_run({"owner": "owner", "enabled": 1, "cron": cron})
                wall = lambda at: noir._f18_dt.fromtimestamp(at, noir._f18_zi(zone)).replace(tzinfo=None)
                first = next(m for m in range(now - now % 60 + 60, now + 9 * 86400, 60) if noir._f18_cron_match(cron, wall(m)))
                self.assertEqual(first, got, (zone, cron))
            leap = noir._f18_dt.fromtimestamp(noir._task_next_run({"owner": "owner", "enabled": 1, "cron": "0 0 29 2 *"}), noir._f18_zi(zone))
            self.assertEqual((2, 29, 0), (leap.month, leap.day, leap.hour))
        noir.set_setting("timezone", "", "owner")
        self.assertIsNone(noir._task_next_run({"owner": "owner", "enabled": 0, "cron": "* * * * *"}))
        self.assertIsNone(noir._task_next_run({"owner": "owner", "enabled": 1, "cron": ""}))
        self.assertIsNone(noir._task_next_run({"owner": "owner", "enabled": 1, "cron": "", "run_at": now - 5}))

if __name__ == "__main__":
    unittest.main()
