"""Checks for automatic backups and for the restore from the website, also with a real NOIR process."""
import contextlib
import http.client
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync
import test_server

PASSWORD = test_server.PASSWORD

SOURCE = Path(__file__).resolve().parents[1] / "noir.py"


class BackupTest(unittest.TestCase):
    setUpClass = classmethod(test_server.ServerTest.setUpClass.__func__)
    send, add_chat = test_server.ServerTest.send, test_server.ServerTest.add_chat
    fill, export = test_server.ServerTest.fill, test_server.ServerTest.export

    def post(self, path, body=None, cookie=None):
        self.noir._RATE_BUCKETS.clear()
        status, reply = self.send("POST", path, json.dumps(body or {}), {"Content-Type": "application/json"}, cookie)
        return status, json.loads(reply)

    def setUp(self):
        self.folder = Path(self.base.scratch.name) / ("copies-" + self._testMethodName)
        self.addCleanup(self.noir.F22_AUTO.unlink, missing_ok=True)

    def plan(self, **changes):
        return dict({"enabled": True, "every": "day", "weekday": 6, "time": "03:30", "keep": 2,
                     "folder": str(self.folder), "uploads": True, "password": PASSWORD}, **changes)

    def run_now(self):
        """Makes a backup like the scheduler, but waits for it. Names hold seconds, so time moves on."""
        noir = self.noir
        BackupTest.clock = getattr(BackupTest, "clock", time.time()) + 5
        real = time.time
        with patch.object(noir.time, "time", lambda: max(BackupTest.clock, real())):
            self.assertTrue(noir._f22_auto_active.acquire(blocking=False))
            noir._f22_auto_run()
        return noir._f22_auto_load()

    # --- the plan ---------------------------------------------------------------
    def test_plan_and_due_times(self):
        noir = self.noir
        noir.set_setting("timezone", "America/Chicago", noir.DAEMON_OWNER)
        self.addCleanup(noir.set_setting, "timezone", "", noir.DAEMON_OWNER)

        def at(text):
            return datetime.fromisoformat(text).timestamp()
        daily = {"enabled": True, "every": "day", "weekday": 6, "time": "03:30", "since": at("2026-12-20T12:00-06:00")}
        now = at("2026-12-24T04:00-06:00")
        self.assertEqual(noir._f22_auto_slot(daily, now), at("2026-12-24T03:30-06:00"))
        self.assertEqual(noir._f22_auto_slot(daily, now, True), at("2026-12-25T03:30-06:00"))
        self.assertEqual(noir._f22_auto_slot(daily, at("2026-12-24T03:30-06:00")), at("2026-12-24T03:30-06:00"))
        self.assertEqual(noir._f22_auto_slot(daily, at("2026-07-01T00:00-05:00")), at("2026-06-30T03:30-05:00"))
        weekly = dict(daily, every="week")   # 20 and 27 December 2026 are Sundays
        self.assertEqual(noir._f22_auto_slot(weekly, now), at("2026-12-20T03:30-06:00"))
        self.assertEqual(noir._f22_auto_slot(weekly, now, True), at("2026-12-27T03:30-06:00"))
        self.assertFalse(noir._f22_auto_due(weekly, now), "a new plan starts with its next time")
        self.assertTrue(noir._f22_auto_due(daily, now))
        self.assertTrue(noir._f22_auto_due(daily, at("2026-12-29T20:00-06:00")), "catches up after NOIR was off")
        self.assertFalse(noir._f22_auto_due(dict(daily, last_ok=now - 60), now))
        self.assertFalse(noir._f22_auto_due(dict(daily, last_try=now - 60), now), "a failed one waits an hour")
        self.assertTrue(noir._f22_auto_due(dict(daily, last_try=now - 60), now + 3600))
        self.assertTrue(noir._f22_auto_due(dict(daily, last_try=at("2026-12-24T03:29-06:00")), at("2026-12-24T03:30-06:00")))
        self.assertFalse(noir._f22_auto_due(dict(daily, enabled=False), now))
        self.assertFalse(noir._f22_auto_due({}, now))

    def test_settings_are_checked_and_the_password_is_not_saved(self):
        noir = self.noir
        for path in ("", "/run", "/delete"):
            self.assertEqual(self.post("/api/backup/auto" + path, self.plan(), self.base.alice)[0], 403)
        self.assertEqual(self.send("GET", "/api/backup/auto", cookie=self.base.alice)[0], 403)
        self.assertEqual(self.send("GET", "/api/backup/auto/file?name=x", cookie=self.base.alice)[0], 403)
        self.assertEqual(self.post("/api/backup/auto/run")[0], 400)
        for wrong in ({"password": "short"}, {"password": ""}, {"keep": 0}, {"keep": True}, {"keep": "2"}, {"time": "24:00"},
                      {"every": "hour"}, {"weekday": 7}, {"folder": "relative"}, {"folder": "/no/such/place"},
                      {"folder": str(noir.UPLOADS_DIR / "x")}, {"folder": str(noir.STATE)}):
            with self.subTest(wrong):
                status, reply = self.post("/api/backup/auto", self.plan(**wrong))
                self.assertEqual(status, 400, reply)
                self.assertFalse(noir.F22_AUTO.exists())
        status, reply = self.post("/api/backup/auto", self.plan())
        self.assertEqual((status, reply["enabled"], reply["has_password"], reply["same_disk"]), (200, True, True, True), reply)
        saved = noir.F22_AUTO.read_text()
        self.assertNotIn(PASSWORD, saved)
        self.assertNotIn(json.loads(saved)["key"], json.dumps(reply))
        self.assertEqual(noir.F22_AUTO.stat().st_mode & 0o777, 0o600)
        # Saved again without a password: the old one stays.
        self.assertEqual(self.post("/api/backup/auto", self.plan(password="", keep=5))[1]["keep"], 5)
        self.assertEqual(json.loads(noir.F22_AUTO.read_text())["key"], json.loads(saved)["key"])
        self.assertFalse(self.post("/api/backup/auto", {"enabled": False})[1]["enabled"])

    # --- making them --------------------------------------------------------------
    def test_automatic_backups_open_with_the_password_and_old_ones_go(self):
        noir, files = self.noir, self.fill()
        self.post("/api/backup/auto", self.plan())
        other = self.folder / "noir-auto-ffffff-20200101T000000Z.noirbackup"
        mine = self.folder / "holiday.noirbackup"
        other.write_bytes(b"of another server")
        mine.write_bytes(b"not an automatic backup")
        names = []
        for _ in range(3):
            state = self.run_now()
            self.assertEqual(state["last_error"], "")
            names.append(state["last_name"])
        self.assertEqual({p.name for p in self.folder.iterdir()}, {other.name, mine.name, *names[1:]})
        with open(self.folder / names[2], "rb") as backup:
            parts = {}
            noir.f22_scan(backup, PASSWORD, lambda part, size, data: parts.__setitem__(part, size))
        self.assertEqual(parts["uploads/c/big.bin"], len(files[noir.UPLOADS_DIR / "c" / "big.bin"]))
        with open(self.folder / names[2], "rb") as backup, self.assertRaisesRegex(ValueError, "wrong password"):
            noir.f22_scan(backup, "not the right password")
        # Each file has its own key, although the salt is the same.
        heads = [(self.folder / n).read_bytes()[8:].split(b"\n")[0] for n in names[1:]]
        self.assertEqual(json.loads(heads[0])["salt"], json.loads(heads[1])["salt"])
        self.assertNotEqual(*heads)

        listed = json.loads(self.send("GET", "/api/backup/auto")[1])["files"]
        self.assertEqual([(x["name"], x["own"]) for x in listed], [(names[2], True), (names[1], True), (other.name, False)])
        status, data = self.send("GET", "/api/backup/auto/file?name=" + names[1])
        self.assertEqual((status, data), (200, (self.folder / names[1]).read_bytes()))
        for bad in (mine.name, "../" + self.folder.name + "/" + names[1], "", names[0]):
            self.assertEqual(self.send("GET", "/api/backup/auto/file?name=" + bad)[0], 404)
            self.assertEqual(self.post("/api/backup/auto/delete", {"name": bad})[0], 400)
        self.assertEqual(self.post("/api/backup/auto/delete", {"name": names[1]})[0], 200)
        self.assertFalse((self.folder / names[1]).exists())
        self.assertTrue(mine.exists())

    def test_a_failed_backup_deletes_nothing_and_is_reported(self):
        noir = self.noir
        self.fill()
        self.post("/api/backup/auto", self.plan(keep=1))
        good = self.run_now()["last_name"]
        self.assertIsNone(noir._f22_problem())
        real = noir.f22_export

        def damaged(out, *args):
            stats = real(out, *args)
            out.seek(-20, os.SEEK_CUR)
            out.write(b"x")
            return stats

        def full(out, *args):
            out.write(b"half")
            raise OSError(28, "No space left on device")
        for name, broken in (("read back", damaged), ("disk full", full)):
            with self.subTest(name), patch.object(noir, "f22_export", broken), self.assertLogs(noir.log):
                self.assertTrue(self.run_now()["last_error"])
                self.assertEqual([p.name for p in self.folder.iterdir()], [good])
                self.assertIn("failed", noir._f22_problem())
        noir._f22_auto_update(other_disk=True)
        with self.assertLogs(noir.log):
            self.assertIn("not connected", self.run_now()["last_error"])
        noir._f22_auto_update(other_disk=False)
        (self.folder / (".noir-auto-%s-x.part" % noir._f22_auto_load()["id"])).write_bytes(b"left by a crash")
        self.assertEqual(self.run_now()["last_error"], "")
        self.assertEqual(len(list(self.folder.iterdir())), 1)

    def test_backups_without_the_vault_never_push_out_the_last_complete_one(self):
        noir = self.noir
        self.post("/api/backup/auto", self.plan(keep=2))
        good = self.run_now()["last_name"]
        with patch.object(noir, "_f22_vault_reseal", lambda: (b"[]", 0, 3)):
            for _ in range(3):
                state = self.run_now()
        self.assertIn("3 saved passwords are missing", state["last_note"])
        files = noir._f22_auto_list(state)
        self.assertEqual([x["incomplete"] for x in files], [True, True, False])
        self.assertEqual(files[-1]["name"], good)
        self.run_now()
        self.assertNotIn(good, [x["name"] for x in noir._f22_auto_list(noir._f22_auto_load())])

    # --- undoing a restore ----------------------------------------------------------
    def snapshot(self):
        noir = self.noir
        content = {}
        for _, tree in noir.F22_TREES:
            content.update({str(p): p.read_bytes() for p in tree.rglob("*") if p.is_file()})
        for path in (noir.DB_PATH, noir.REGISTRY_PATH, noir.STATE / "mobile_sync.db"):
            for name in (str(path), *(str(path) + s for s in noir._F22_SIDECARS)):
                if os.path.exists(name):
                    content[name] = Path(name).read_bytes()
        return content

    def leave_wal(self):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            db.execute("PRAGMA journal_mode=DELETE")

    def test_a_restore_that_breaks_off_anywhere_is_undone(self):
        noir = self.noir
        self.fill()
        (noir.UPLOADS_DIR / "c" / "big.bin").write_bytes(b"small, because this restores many times")
        backup = noir.BASE / "undo.noirbackup"
        backup.write_bytes(self.export()[0].getvalue())
        self.addCleanup(backup.unlink)
        (noir.UPLOADS_DIR / "later").write_bytes(b"made later")
        self.addCleanup((noir.UPLOADS_DIR / "later").unlink)
        # Data that is only in the write-ahead log must survive as well.
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as held:
            held.execute("PRAGMA journal_mode=WAL")
            self.addCleanup(self.leave_wal)
            held.execute("SELECT count(*) FROM conversations").fetchone()
            self.add_chat("undo-%d" % time.time_ns(), "Only in the log")
            before = self.snapshot()
            self.assertIn(str(noir.DB_PATH) + "-wal", before)

            class Stop(BaseException):
                """A power cut: nothing gets to clean up."""

            def power_cut():
                raise Stop
            steps = [(noir._f22_os, "replace"), (noir._f22_os, "rename"), (noir._f22_shutil, "move"),
                     (noir, "_f22_fsync_dir")]
            tried = 0
            for owner, name in steps:
                for number in range(1, 40):
                    real, seen = getattr(owner, name), []

                    def counted(*args, **kw):
                        result = real(*args, **kw)
                        if noir.F22_JOURNAL.exists():
                            seen.append(1)
                            if len(seen) == number:
                                raise Stop
                        return result
                    undo = noir.f22_rollback
                    with patch.object(owner, name, counted), patch.object(noir, "f22_rollback", power_cut):
                        try:
                            noir.f22_apply(str(backup), PASSWORD, trial=True)
                        except Stop:
                            pass
                    broke_off = len(seen) >= number
                    self.assertTrue(noir.F22_JOURNAL.exists())
                    with self.assertRaisesRegex(ValueError, "not finished"):
                        noir.f22_apply(str(backup), PASSWORD)
                    if number % 2:   # the undo is cut off too
                        cut = []

                        def second(*args, **kw):
                            cut.append(1)
                            if len(cut) == 3:
                                raise Stop
                            return copy(*args, **kw)
                        copy = noir._f22_fsync_dir
                        with patch.object(noir, "_f22_fsync_dir", second), contextlib.suppress(Stop):
                            undo()
                    undo()
                    with self.subTest(step=name, number=number):
                        self.assertEqual(self.snapshot(), before)
                        self.assertFalse(noir.F22_JOURNAL.exists())
                        self.assertEqual(list(noir.STATE.glob("*.f22*")), [])
                    tried += 1
                    if not broke_off:
                        break
            self.assertGreater(tried, 15)
        for old in noir.BASE.glob("restore-stage-*"):
            noir.shutil.rmtree(old)

    def test_restore_is_refused_before_anything_stops(self):
        noir = self.noir
        self.post("/api/backup/auto", self.plan())
        name = self.run_now()["last_name"]
        right = {"source": name, "password": PASSWORD, "account_password": "fixture-password", "confirm": "REPLACE"}
        with patch.object(noir, "_f22_reexec") as restart:
            self.assertEqual(self.post("/api/backup/restore", right, self.base.alice)[0], 403)
            for change, status in (({"account_password": "wrong"}, 403), ({"confirm": ""}, 400), ({"password": "wrong"}, 400),
                                   ({"source": "../x"}, 400), ({"source": ""}, 400)):
                with self.subTest(change):
                    self.assertEqual(self.post("/api/backup/restore", dict(right, **change))[0], status)
            restart.assert_not_called()
            self.assertFalse(noir._F22_LOCK.locked())


class RealProcessTest(unittest.TestCase):
    """Starts NOIR as a service would, restores a backup from the website and looks at the result."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("NOIR_")} | {
            "NOIR_HOME": str(self.home), "NOIR_REGISTRY": str(self.home / "users.db"), "NOIR_HOST": "127.0.0.1",
            "NOIR_PORT": str(self.port), "LEDGER_DATA": str(self.home / "ledger"), "NOIR_OWNER": "owner",
            "NOIR_TLS_MODE": "proxy"}
        prepare = ("import sys,importlib.util as u;s=u.spec_from_file_location('n',%r);n=u.module_from_spec(s);"
                   "s.loader.exec_module(n);n.STATE.mkdir(parents=True,exist_ok=True);n.init_db();n.init_registry();"
                   "n.registry_create_user('owner','fixture-password','O','N','owner',role='owner',status='active')" % str(SOURCE))
        subprocess.run([sys.executable, "-W", "ignore", "-c", prepare], env=self.env, check=True, capture_output=True)
        self.log = open(self.home / "out.txt", "wb")
        self.addCleanup(self.log.close)
        self.process = subprocess.Popen([sys.executable, "-W", "ignore", str(SOURCE)], env=self.env,
                                        stdout=self.log, stderr=self.log)
        self.addCleanup(self.process.wait)
        self.addCleanup(self.process.kill)
        self.cookie = None

    def call(self, method, path, body=None, headers=None):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        with contextlib.closing(client):
            client.request(method, path, body if isinstance(body, bytes) else json.dumps(body or {}),
                           dict({"Content-Type": "application/json", "Cookie": self.cookie or ""}, **(headers or {})))
            response = client.getresponse()
            return response.status, json.loads(response.read()), response.getheader("Set-Cookie")

    def sign_in(self):
        for _ in range(150):
            with contextlib.suppress(OSError, http.client.HTTPException):
                status, reply, cookie = self.call("POST", "/api/login", {"username": "owner", "password": "fixture-password"})
                self.assertEqual(status, 200, reply)
                self.cookie = cookie.split(";")[0]
                return
            time.sleep(0.1)
        self.fail((self.home / "out.txt").read_text())

    def database(self, sql):
        with contextlib.closing(sqlite3.connect(self.home / "state" / "conversations.db", timeout=20)) as db, db:
            return db.execute(sql).fetchall()

    def backup(self):
        plan = {"enabled": True, "every": "day", "weekday": 0, "time": "03:30", "keep": 3, "folder": "", "uploads": True,
                "password": PASSWORD}
        self.assertEqual(self.call("POST", "/api/backup/auto", plan)[0], 200)
        self.assertEqual(self.call("POST", "/api/backup/auto/run")[0], 200)
        for _ in range(100):
            state = self.call("GET", "/api/backup/auto")[1]
            if not state["running"]:
                self.assertFalse(state["last_error"])
                return state["files"][0]["name"]
            time.sleep(0.1)
        self.fail("the backup did not finish")

    def restore(self, source):
        status, reply, _ = self.call("POST", "/api/backup/restore", {
            "source": source, "password": PASSWORD, "account_password": "fixture-password", "confirm": "REPLACE"})
        self.assertEqual((status, reply.get("restarting")), (200, True), reply)
        time.sleep(0.3)
        self.sign_in()
        return self.call("GET", "/api/backup/auto")[1]["restore"]

    def test_restore_and_return(self):
        self.sign_in()
        self.database("INSERT INTO conversations(id,title,created_at,updated_at,user_id) VALUES('a','Before',1,1,'owner')")
        (self.home / "uploads" / "a").mkdir(parents=True)
        (self.home / "uploads" / "a" / "file").write_bytes(b"before")
        name = self.backup()
        self.database("UPDATE conversations SET title='After'")
        (self.home / "uploads" / "a" / "file").write_bytes(b"after")
        pid = self.process.pid
        result = self.restore(name)
        self.assertEqual((result["ok"], result["conversations"]), (True, 1), result)
        self.assertEqual(self.database("SELECT title FROM conversations"), [("Before",)])
        self.assertEqual((self.home / "uploads" / "a" / "file").read_bytes(), b"before")
        self.assertIsNone(self.process.poll())
        self.assertEqual(self.process.pid, pid)
        self.assertFalse((self.home / "state" / "restore-journal.json").exists())
        self.assertNotIn(PASSWORD.encode(), (self.home / "out.txt").read_bytes())
        self.assertNotIn(b"NOIR_RESTORE_FD", Path("/proc/%d/environ" % pid).read_bytes())

        # A backup whose data NOIR cannot start with: everything comes back by itself.
        data = (self.home / "backups" / name).read_bytes()
        self.database("UPDATE conversations SET title='Current'")
        broken = self.make_unusable(data)
        body = len(PASSWORD).to_bytes(4, "big") + PASSWORD.encode() + broken
        status, reply, _ = self.call("POST", "/api/backup/import", body, {"Content-Type": "application/octet-stream",
                                                                       "X-Noir-Confirm": "REPLACE"})
        self.assertEqual(status, 200, reply)
        self.assertIsNotNone(self.call("GET", "/api/backup/auto")[1]["staged"])
        result = self.restore("staged")
        self.assertFalse(result["ok"])
        self.assertIn("did not start", result["error"])
        self.assertEqual(self.database("SELECT title FROM conversations"), [("Current",)])
        self.assertFalse((self.home / "state" / "restore-journal.json").exists())
        self.assertIsNone(self.process.poll())

    def make_unusable(self, data):
        """The same backup, but its chat table is a view, which NOIR cannot update at start."""
        spec = test_mobile_sync.importlib.util.spec_from_file_location("noir_writer", SOURCE)
        noir = test_mobile_sync.importlib.util.module_from_spec(spec)
        with patch.dict(os.environ, self.env):
            spec.loader.exec_module(noir)
        parts = []
        manifest = noir.f22_scan(io.BytesIO(data), PASSWORD, lambda part, size, file: parts.append((part, file.read())))
        out = io.BytesIO()
        writer = noir._F22Writer(out, PASSWORD)
        with noir._f22_tar.open(fileobj=writer, mode="w|", format=noir._f22_tar.PAX_FORMAT) as tar:
            def add(name, content):
                info = noir._f22_tar.TarInfo(name)
                info.size = len(content)
                tar.addfile(info, io.BytesIO(content))
            add("manifest.json", json.dumps({k: v for k, v in manifest["manifest"].items() if k != "parts"}).encode())
            for name, content in parts:
                if name == "part/state.db":
                    path = self.home / "unusable.db"
                    path.write_bytes(content)
                    with contextlib.closing(sqlite3.connect(path)) as db:
                        db.executescript("PRAGMA journal_mode=DELETE; DROP TABLE messages; CREATE VIEW messages AS SELECT 1 AS id;")
                    content = path.read_bytes()
                add(name, content)
            add("inventory.json", json.dumps({"parts": len(parts), "bytes": 0, "skipped_files": []}).encode())
        writer.close()
        return out.getvalue()


if __name__ == "__main__":
    unittest.main()
