"""Updates without a click, with signed lists from a local server. The last test runs real processes."""
import base64
import contextlib
import hashlib
import http.client
import http.server
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

import test_mobile_sync
import test_server

SOURCE = Path(__file__).resolve().parent.parent / "noir.py"


class Publisher:
    """A folder with signed releases, as the agent would publish them."""

    def __init__(self):
        self.key, self.files, self.nonce = Ed25519PrivateKey.generate(), {}, 10
        self.pin = base64.b64encode(self.key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
        publisher = self

        class Files(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                data = publisher.files.get(self.path)
                self.send_response(200 if data is not None else 404)
                self.end_headers()
                self.wfile.write(data or b"")

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Files)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d/updates/" % self.server.server_port

    def release(self, version, days=0.0, security=False, code=b"new code", lists=("manifest",), floor="0.1"):
        self.nonce += 1
        out = datetime.now(timezone.utc) - timedelta(days=days)
        man = {"schema": 1, "version": version, "min_allowed_version": floor, "nonce": self.nonce, "notes": "",
               "released_utc": out.strftime("%Y-%m-%dT%H:%M:%SZ"), "base_url": self.base + version + "/",
               "files": [{"path": "cairn.py", "sha256": hashlib.sha256(code).hexdigest(), "bytes": len(code)}]}
        if security:
            man["security"] = True
        text = json.dumps(man, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        man["sig"] = base64.b64encode(self.key.sign(text)).decode()
        self.files["/updates/%s/cairn.py" % version] = code
        for name in lists:
            self.files["/updates/%s.json" % name] = json.dumps(man).encode()


class UpdatesTest(unittest.TestCase):
    send = test_server.ServerTest.send

    @classmethod
    def setUpClass(cls):
        test_server.ServerTest.setUpClass.__func__(cls)

    def setUp(self):
        self.pub = Publisher()
        self.addCleanup(self.pub.server.server_close)
        self.addCleanup(self.pub.server.shutdown)
        for name, value in (("_F20_PIN_B64", self.pub.pin), ("START_TIME", 0)):
            change = patch.object(self.noir, name, value)
            change.start()
            self.addCleanup(change.stop)
        for path in (self.noir._F20_AUTO, self.noir._F20_SEEN, self.noir._F20_TRIAL, self.noir._F20_STATEFILE, self.noir._F20_PINFILE):
            path.unlink(missing_ok=True)
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("DELETE FROM settings WHERE key LIKE 'update_%'")
        self.noir._f20_init()
        self.noir._RATE.clear() if hasattr(self.noir, "_RATE") else None
        self.config(lan=True, url=self.pub.base + "manifest.json")

    def post(self, path, body, cookie=None):
        with patch.object(self.noir, "_rate_allow", lambda *a, **k: True):
            status, data = self.send("POST", path, json.dumps(body), {"Content-Type": "application/json"}, cookie)
        return status, json.loads(data)

    def config(self, **values):
        self.assertEqual(200, self.post("/api/update/config", values)[0], values)

    def pick(self):
        found = self.noir._f20_auto_pick()
        return found and found[1]["version"]

    def run_once(self):
        """One round with everything real except the test start, the swap and the restart."""
        done = []
        with patch.object(self.noir, "_f20_prepare", lambda man, summ, **_: done.append(summ["version"]) or ("stop here", None)):
            self.assertTrue(self.noir._f20_auto_lock.acquire(timeout=5))
            self.noir._f20_auto_run()
        return done

    def test_only_the_latest_security_update_comes_by_itself(self):
        self.pub.release("9.1", security=True, lists=("security",))
        self.pub.release("9.2", days=90)
        self.assertEqual("9.1", self.pick())
        self.config(enabled=True, auto=True, wait=0)
        self.assertEqual("9.2", self.pick())
        self.pub.release("9.3", security=True)
        self.config(auto=False)
        self.assertEqual("9.3", self.pick())
        self.noir.set_setting("update_security", "0", "owner")
        self.assertIsNone(self.pick())

    def test_a_version_can_have_up_to_six_parts(self):
        self.config(enabled=True, auto=True, wait=0)
        for version in ("9.1", "9.1.0.1", "9.1.0.1.1", "9.1.0.1.1.1", "9.1.0.2", "9.1.1"):
            self.pub.release(version)
            self.assertEqual(version, self.pick())
        self.pub.release("9.2.0.0.0.0.1")  # one too many: this list is ignored
        self.assertEqual("9.1.1", self.pick())

    def test_the_wait_goes_on_when_newer_versions_come(self):
        self.config(enabled=True, auto=True, wait=3)
        self.pub.release("9.1", days=4)
        self.pub.release("9.1", days=2.9)
        self.assertIsNone(self.pick())
        self.pub.release("9.2", days=0)
        self.assertIsNone(self.pick())
        with patch.object(self.noir._f20_time, "time", lambda real=time.time: real() + 86400):
            self.assertEqual("9.1", self.pick())
            self.pub.release("9.3", days=0, floor="9.2")   # says that 9.1 must not be used
            self.assertIsNone(self.pick())

    def test_a_list_of_somebody_else_is_ignored(self):
        self.pub.key = Ed25519PrivateKey.generate()
        self.pub.release("9.1", security=True)
        self.assertIsNone(self.pick())

    def test_a_release_without_its_files_is_left_out(self):
        self.config(enabled=True, auto=True, wait=0)
        self.pub.release("9.1")
        self.pub.files.pop("/updates/9.1/cairn.py")
        self.assertEqual([], self.run_once())
        self.assertIsNone(self.noir._f20_problem())

    def test_a_failure_is_told_and_not_repeated_at_once(self):
        self.pub.release("9.1", security=True)
        self.assertEqual(["9.1"], self.run_once())
        self.assertIn("Security update 9.1 could not be installed: stop here", self.noir._f20_problem())
        self.assertEqual([], self.run_once())
        self.noir._f20_auto_note(tried_at=time.time() - 90000)
        self.assertEqual(["9.1"], self.run_once())

    def test_nothing_is_cut_off(self):
        self.pub.release("9.1", security=True)
        self.noir._CANCEL_EVENTS["chat"] = threading.Event()
        threading.Timer(1, self.noir._CANCEL_EVENTS.clear).start()
        with patch.object(self.noir._f20_time, "sleep", lambda _, real=time.sleep: real(0.1)):
            start = time.monotonic()
            self.assertEqual(["9.1"], self.run_once())
        self.assertGreater(time.monotonic() - start, 0.9)

    def fast(self):
        return patch.object(self.noir._f20_time, "sleep", lambda _, real=time.sleep: real(0.02))

    def test_every_kind_of_work_holds_an_update_back(self):
        n = self.noir
        self.assertEqual([], n._f20_waits_for())
        seat = type("Seat", (), {"busy": True})()
        old = time.monotonic() - 60
        for place, value in ((n._CANCEL_EVENTS, threading.Event()), (n._STREAMS, {}), (n._U28_JOBS, {"state": "running"}), (n._f18_inflight, True),
                             (n._gr_seats, seat), (n._embed_pulls, {"running": True}), (n._f20_posts, old)):
            with patch.dict(place, {"x": value}):
                self.assertFalse(n._f20_quiet(), place)
        with patch.dict(n._U28_JOBS, {"x": {"state": "done"}}), patch.dict(n._f20_posts, {"x": time.monotonic()}):
            self.assertTrue(n._f20_quiet())
        n._u44_inflight.add("x")
        self.addCleanup(n._u44_inflight.discard, "x")
        self.assertEqual(["a loop"], n._f20_work())

    def test_a_command_in_the_background_counts_for_a_day(self):
        n = self.noir
        self.assertIn("started", n._sjob_start("sleep 60", None, "tester"))
        job = next(m for m in (n._sjob_load(d.name) for d in n.SHELL_JOB_DIR.iterdir()) if m["cmd"] == "sleep 60")
        self.assertEqual(["a command in the background"], n._f20_waits_for())
        self.assertTrue(n._f20_quiet())          # a restart does not end it, so two servers may still change places
        n._sjob_save(dict(job, started=time.time() - 90000))
        self.assertEqual([], n._f20_waits_for())
        n._sjob_save(job)
        os.killpg(job["pid"], 9)
        end = time.monotonic() + 5
        while n._f20_waits_for() and time.monotonic() < end:
            time.sleep(0.05)
        self.assertEqual([], n._f20_waits_for())

    def test_long_output_of_a_background_command_shows_how_it_ended(self):
        n = self.noir
        n._sjob_start("echo begin; head -c 300000 /dev/zero | tr '\\0' x; echo; echo FAILED: out of cards", None, "tester")
        job = next(m for m in (n._sjob_load(d.name) for d in n.SHELL_JOB_DIR.iterdir()) if m["cmd"].startswith("echo begin"))
        out = n._tool_wait_for_job({"job_id": job["id"], "timeout_ms": 10000}, "tester")
        shown = out.split("bytes on disk):", 1)[1]
        self.assertIn("begin", shown)
        self.assertIn("\nFAILED: out of cards", shown)
        self.assertIn("bytes left out here", shown)
        self.assertLess(len(out), 70000)

    def test_an_update_never_cuts_in_however_long_it_takes(self):
        self.pub.release("9.1", security=True)
        with patch.dict(self.noir._CANCEL_EVENTS, {"chat": threading.Event()}), self.fast(), \
                patch.object(self.noir, "_F20_PATIENCE", 0.3):
            self.assertEqual([], self.run_once())
            self.assertEqual({"version": "9.1", "for": ["an answer"]}, self.noir._f20_auto_waits())
        note = json.loads(self.noir._F20_AUTO.read_text())
        self.assertNotIn("tried", note)
        self.assertLess(note["last_look"] + self.noir._F20_EVERY - time.time(), 301)
        self.assertEqual(["9.1"], self.run_once())
        self.assertIsNone(self.noir._f20_auto_waits())

    def test_work_that_begins_during_the_preparation_wins(self):
        n, looks, swapped = self.noir, [], []
        self.pub.release("9.1", security=True, code=Path(n._F20_SRC).read_bytes() + b"# new\n")
        code = Path(n._F20_SRC).read_bytes()

        def snapshot(stamp, real=n._f20_snapshot):
            looks.append(stamp)
            if len(looks) == 1:                  # a task begins while the databases are copied
                n._f18_inflight["t"] = True
                threading.Timer(0.5, n._f18_inflight.clear).start()
            return real("%s-%d" % (stamp, len(looks)))

        def replace(new, old):
            self.assertTrue(n._f20_hold.is_set())
            self.assertEqual(503, self.post("/api/chat", {"message": "hello"})[0])
            self.assertFalse(n._ha_runs_jobs())
            swapped.append(new)
            raise OSError("stop here")

        before = set(n._F20_BACKUPS.glob("pre-update-*"))
        with patch.object(n, "_f20_smoke", lambda _: None), patch.object(n, "_f20_snapshot", snapshot), self.fast(), \
                patch.object(n._f20_os, "replace", lambda a, b, real=os.replace: replace(a, b) if str(a).endswith(".f20new") else real(a, b)):
            self.assertTrue(n._f20_auto_lock.acquire(timeout=5))
            n._f20_auto_run()
        self.assertEqual((2, 1), (len(looks), len(swapped)))
        self.assertFalse(n._f20_hold.is_set())    # it failed, so everything goes on
        self.assertEqual(1, len(set(n._F20_BACKUPS.glob("pre-update-*")) - before))
        self.assertEqual(code, Path(n._F20_SRC).read_bytes())
        self.assertNotEqual(503, self.post("/api/chat", {"message": ""})[0])

    def test_turning_security_updates_off_takes_two_minutes(self):
        status = lambda: json.loads(self.send("GET", "/api/update/status")[1])["security"]
        off = lambda **body: self.post("/api/update/security-off", body)
        self.config(security=False)   # the ordinary way does nothing
        self.assertTrue(status())
        self.assertEqual(409, off(ticket="")[0])
        first = off(start=True)[1]
        self.assertEqual(120, first["wait"])
        self.assertEqual(409, off(ticket=first["ticket"])[0])
        clock = time.monotonic
        with patch.object(self.noir._f20_time, "monotonic", lambda: clock() + 119):
            second = off(start=True)[1]["ticket"]      # closed and opened again
        with patch.object(self.noir._f20_time, "monotonic", lambda: clock() + 121):
            self.assertEqual(409, off(ticket=first["ticket"])[0])
            self.assertEqual(409, off(ticket=second)[0])
            self.assertTrue(status())
        with patch.object(self.noir._f20_time, "monotonic", lambda: clock() + 240):
            self.assertEqual(200, off(ticket=second)[0])
            self.assertFalse(status())
            self.config(security=True)
            self.assertTrue(status())
            self.assertEqual(409, off(ticket=second)[0])

    def test_choices_are_checked_and_only_the_owner_gets_here(self):
        for bad in ({"wait": 2}, {"wait": True}, {"keep": 0}, {"keep": "3"}, {"auto": 1}):
            self.assertEqual(400, self.post("/api/update/config", bad)[0], bad)
        self.config(keep=2)
        self.assertEqual(2, self.noir._f20_keep())
        self.assertIn(self.post("/api/update/security-off", {"start": True}, "x=y")[0], (401, 403))


class PackedTest(unittest.TestCase):
    """Real processes: a packed release updates itself, and comes back from a broken version."""

    @staticmethod
    def variant(source, version, pin, broken=""):
        changes = [(r'(?m)^VERSION = "[^"]+"', 'VERSION = "%s"' % version), (r'(?m)^_F20_PIN_B64 = "[^"]+"', '_F20_PIN_B64 = "%s"' % pin),
                   (r"(?m)^F18_TICK_SECONDS = \d+", "F18_TICK_SECONDS = 1"), (r"(?m)^_F20_EVERY = .*", "_F20_EVERY = 2"),
                   (r"START_TIME < 300", "START_TIME < 0")]
        if broken:   # works with an empty folder, as in the test start, but not with the data that is there
            changes.append((r"(?m)^    init_db\(\)\n    init_registry\(\)", '    if DB_PATH.exists():\n        %s\n        raise ValueError("cannot read this")\n    init_db()\n    init_registry()' % broken))
        for old, new in changes:
            source, count = re.subn(old, lambda _: new, source, count=1)
            assert count == 1, old
        return source.encode()

    def test_a_server_updates_itself_and_comes_back_from_a_broken_version(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        env = dict(os.environ, NOIR_HOME=str(root / "home"), NOIR_REGISTRY=str(root / "reg.db"), NOIR_HOST="127.0.0.1",
                   VAULT_KEY_PATH=str(root / "vault.key"))
        (root / "vault.key").write_bytes(os.urandom(4096))
        env.pop("NOIR_TLS_MODE", None)
        subprocess.run([sys.executable, str(SOURCE), "--pack-release", str(root / "packed.py")], env=env, check=True, capture_output=True, timeout=30)
        packed = (root / "packed.py").read_text(encoding="utf-8")
        pub = Publisher()
        self.addCleanup(pub.server.server_close)
        self.addCleanup(pub.server.shutdown)
        live = root / "app" / "cairn.py"
        live.parent.mkdir()
        live.write_bytes(self.variant(packed, "9.0", pub.pin))
        with contextlib.closing(socket.socket()) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        env["NOIR_PORT"] = str(port)
        shutil.rmtree(root / "home", ignore_errors=True)
        # The connectors come out of the file itself: there is no folder next to it.
        shown = subprocess.run([sys.executable, "-c", "import sys, runpy; m = runpy.run_path(sys.argv[1]); print(len(m['_cx']()[0].services))", str(live)],
                               env=env, capture_output=True, text=True, timeout=30)
        self.assertGreater(int(shown.stdout.split()[-1]), 100, shown.stderr[-500:])
        with open(root / "log", "wb") as out:
            process = subprocess.Popen([sys.executable, str(live)], env=env, stdout=out, stderr=out, cwd=root)
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.kill)
        state = root / "home" / "state"

        def until(what, seconds=45):
            end = time.monotonic() + seconds
            while time.monotonic() < end:
                self.assertIsNone(process.poll(), (root / "log").read_text()[-1500:])
                with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
                    if what():
                        return
                time.sleep(0.3)
            self.fail((root / "log").read_text()[-3000:])

        def answers():
            client = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            with contextlib.closing(client):
                client.request("GET", "/health")
                return client.getresponse().status == 200

        until(answers)
        with contextlib.closing(sqlite3.connect(root / "home" / "state" / "conversations.db")) as db, db:
            owner = "owner"
            for key, value in (("update_url", pub.base + "manifest.json"), ("update_allow_lan", "1")):
                db.execute("INSERT OR REPLACE INTO settings (username, key, value) VALUES (?,?,?)", (owner, key, value))
        good = self.variant(packed, "9.1", pub.pin).replace(b"good >= 6", b"good >= 1")
        pub.release("9.1", security=True, code=good)
        until(lambda: live.read_bytes() == good and answers() and not (state / "update-trial.json").exists())
        bad = self.variant(packed, "9.2", pub.pin, broken="pass")
        pub.release("9.2", security=True, code=bad)
        until(lambda: "went back to 9.1" in json.loads((state / "update-auto.json").read_text()).get("problem", ""))
        until(lambda: live.read_bytes() == good and answers())
        self.assertIn("ValueError", json.loads((state / "update-auto.json").read_text())["problem"])
        self.assertEqual(2, len(list((root / "home" / "backups").glob("pre-update-*"))))

        # This one neither ends nor answers.
        until(lambda: not (state / "update-trial.json").exists())
        stuck = self.variant(packed, "9.2.5", pub.pin, broken="__import__('time').sleep(999)")
        stuck = stuck.replace(b"_F20_TRIAL_TIME = 600", b"_F20_TRIAL_TIME = 3")
        pub.release("9.2.5", security=True, code=stuck)
        until(lambda: "9.2.5 did not work here (it did not answer)" in json.loads((state / "update-auto.json").read_text())["problem"])
        until(lambda: live.read_bytes() == good and answers())

        # This one also ruins the database, so the old version cannot start with it.
        worse = self.variant(packed, "9.3", pub.pin, broken="DB_PATH.write_bytes(b'ruined' * 1000)")
        until(lambda: not (state / "update-trial.json").exists())
        pub.release("9.3", security=True, code=worse)
        until(lambda: "databases from just before the update" in json.loads((state / "update-auto.json").read_text())["problem"])
        until(lambda: live.read_bytes() == good and answers() and not (state / "update-trial.json").exists())
        with contextlib.closing(sqlite3.connect(state / "conversations.db")) as db:
            self.assertEqual(1, db.execute("SELECT COUNT(*) FROM settings WHERE key='update_url'").fetchone()[0])
        kept = list((root / "home" / "backups").glob("pre-update-*/after-the-update/conversations.db"))
        self.assertTrue(kept[0].read_bytes().startswith(b"ruined"))


if __name__ == "__main__":
    unittest.main()
