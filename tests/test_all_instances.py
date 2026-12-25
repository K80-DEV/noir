"""One update for every NOIR on a machine. Three real processes: two share their code file, one has its own."""
import contextlib
import http.client
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import ha_pair
import test_updates

SOURCE = test_updates.SOURCE


class One:
    def __init__(self, test, name, code):
        self.test, self.name, self.code, self.port = test, name, code, ha_pair.free_port()
        self.home, self.process, self.log = test.root / name, None, test.root / (name + ".log")
        self.state = self.home / "state"
        self.env = dict(test.env, NOIR_HOME=str(self.home), NOIR_REGISTRY=str(self.home / "reg.db"), NOIR_PORT=str(self.port))

    def start(self):
        with open(self.log, "ab") as out:
            self.process = subprocess.Popen([sys.executable, str(self.code)], env=self.env, stdout=out, stderr=out, cwd=self.test.root)

    def version(self):
        """The version that answers now, once its trial is over."""
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=2)
        with contextlib.suppress(OSError, http.client.HTTPException, ValueError), contextlib.closing(client):
            client.request("GET", "/health")
            if client.getresponse().status == 200 and not (self.state / "update-trial.json").exists():
                return next(json.loads(p.read_text())["version"] for p in self.test.notes.glob("*.json")
                            if json.loads(p.read_text())["port"] == self.port)
        return None

    def setting(self, key, value):
        with contextlib.closing(sqlite3.connect(self.state / "conversations.db", timeout=10)) as db, db:
            db.execute("INSERT OR REPLACE INTO settings (username, key, value) VALUES ('owner',?,?)", (key, value))

    def snapshots(self):
        return sorted(p.name for p in (self.home / "backups").glob("pre-update-*"))

    def problem(self):
        with contextlib.suppress(OSError, ValueError):
            return json.loads((self.state / "update-auto.json").read_text()).get("problem", "")
        return ""


class AllTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)
        self.notes = self.root / "notes"
        self.env = dict(os.environ, NOIR_HOST="127.0.0.1", VAULT_KEY_PATH=str(self.root / "vault.key"), NOIR_SIBLINGS=str(self.notes))
        self.env.pop("NOIR_TLS_MODE", None)
        (self.root / "vault.key").write_bytes(os.urandom(4096))
        subprocess.run([sys.executable, str(SOURCE), "--pack-release", str(self.root / "packed.py")],
                       env=dict(self.env, NOIR_HOME=str(self.root / "pack")), check=True, capture_output=True, timeout=30)
        self.packed = (self.root / "packed.py").read_text(encoding="utf-8")
        self.pub = test_updates.Publisher()
        self.addCleanup(self.pub.server.server_close)
        self.addCleanup(self.pub.server.shutdown)
        shared, own = self.root / "shared" / "cairn.py", self.root / "own" / "cairn.py"
        for path in (shared, own):
            path.parent.mkdir()
            path.write_bytes(self.variant("9.0"))
        self.a, self.b, self.c = self.every = One(self, "a", shared), One(self, "b", shared), One(self, "c", own)
        self.addCleanup(self.stop)
        for one in self.every:
            one.start()
        self.until(lambda: [x.version() for x in self.every] == ["9.0"] * 3)
        for one in self.every:       # only the first looks for updates itself
            for key, value in (("update_url", self.pub.base + "manifest.json"), ("update_allow_lan", "1"), ("update_security", "1" if one is self.a else "0")):
                one.setting(key, value)

    def stop(self):
        for one in self.every:
            with contextlib.suppress(OSError):
                one.process.kill()
            one.process.wait(10)

    def variant(self, version, broken_for=""):
        code = test_updates.PackedTest.variant(self.packed, version, self.pub.pin, broken="pass" if broken_for else "").decode()
        if broken_for:
            code = code.replace("    if DB_PATH.exists():\n        pass\n", "    if STATE.parent.name == %r and DB_PATH.exists():\n" % broken_for, 1)
        for old, new in (("good >= 6", "good >= 1"), ("_F20_ALL_TICK = 5", "_F20_ALL_TICK = 0.3")):
            assert code.count(old) == 1, old
            code = code.replace(old, new)
        return code.encode()

    def release(self, version, **more):
        self.pub.release(version, security=True, code=self.variant(version, **more))

    def until(self, what, seconds=40):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if what():
                return
            time.sleep(0.2)
        self.fail("%s\n%s" % ([(x.name, x.version(), x.problem()) for x in self.every], self.a.log.read_text()[-1500:]))

    def versions(self, *wanted):
        self.until(lambda: [x.version() for x in self.every] == list(wanted))

    def test_all_of_them_with_one_update(self):
        self.release("9.1")
        self.versions("9.1", "9.1", "9.1")
        self.assertEqual([1, 1, 1], [len(x.snapshots()) for x in self.every])
        for one in self.every:       # each snapshot has the code that really ran before
            self.assertIn(b'\nVERSION = "9.0"', (one.home / "backups" / one.snapshots()[0] / "marahome.py").read_bytes())
        # Not ready for the third one: only that one goes back.
        self.release("9.2", broken_for="c")
        self.versions("9.2", "9.2", "9.1")
        self.until(lambda: "on port %d" % self.c.port in self.a.problem())
        self.assertIn("ValueError", self.a.problem())

    def test_a_shared_file_has_one_version(self):
        self.release("9.1", broken_for="b")
        self.until(lambda: "went back" in self.b.problem() and "went back" in self.a.problem())
        self.until(lambda: self.a.version() == self.b.version() == "9.0")
        self.assertEqual(self.a.code.read_bytes(), self.variant("9.0"))
        time.sleep(4)               # nobody starts it all over again
        self.assertEqual("9.0", self.a.version())
        self.release("9.2")
        self.versions("9.2", "9.2", "9.2")

    def test_left_out_and_restarted_in_between(self):
        self.c.setting("update_together", "0")
        self.b.process.send_signal(signal.SIGSTOP)       # hangs, and is restarted while the new code is already there
        self.release("9.1")
        self.until(lambda: list(self.notes.glob("*.ask")))
        self.b.process.kill()
        self.b.process.wait(10)
        self.b.start()
        self.versions("9.1", "9.1", "9.0")
        self.assertEqual(1, len(self.b.snapshots()))
        self.assertIn(b'\nVERSION = "9.0"', (self.b.home / "backups" / self.b.snapshots()[0] / "marahome.py").read_bytes())
        self.until(lambda: not list(self.notes.glob("*.ask")))


if __name__ == "__main__":
    unittest.main()
