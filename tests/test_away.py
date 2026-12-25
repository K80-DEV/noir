"""Copies of the automatic backups in Nextcloud. The Nextcloud is a stand-in with the answers of version 35."""
import http.server
import json
import os
import re
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch
from xml.sax.saxutils import escape

import test_mobile_sync

BACKUP, LOGIN, PASS = "a long backup password", "noir@example.org", "made-up-app-password"
API = "/api/backup/away"


class Cloud(http.server.BaseHTTPRequestHandler):
    """Users have the ID "noir id" here, which is not their name for the login."""
    protocol_version = "HTTP/1.1"

    def log_message(self, *_): pass

    def answer(self, status, body=b""):
        body = json.dumps(body).encode() if isinstance(body, dict) else body
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def everything(self):
        w, body = self.server.world, self.rfile.read(int(self.headers.get("Content-Length") or 0))
        path = urllib.parse.unquote(self.path)
        w["calls"].append((self.command, path, len(body)))
        if w["trouble"] and w["trouble"](self.command, path):
            return self.answer(w["trouble"](self.command, path))
        if path == "/cloud/index.php/login/v2":
            return self.answer(200, {"poll": {"token": "tok", "endpoint": "http://192.0.2.1/steal"}, "login": "https://cloud.example/flow/1"})
        if path == "/cloud/index.php/login/v2/poll":
            return self.answer(200, {"server": "http://192.0.2.1", "loginName": LOGIN, "appPassword": PASS}) if w["agreed"] and body == b"token=tok" else self.answer(404, b"[]")
        import base64
        if self.headers.get("Authorization") != "Basic " + base64.b64encode((LOGIN + ":" + PASS).encode()).decode() or w["revoked"]:
            return self.answer(401)
        if path.startswith("/cloud/ocs/v2.php/cloud/user"):
            return self.answer(200, {"ocs": {"data": {"id": "noir id"}}})
        if path == "/cloud/ocs/v2.php/core/apppassword":
            w["revoked"] = True
            return self.answer(200)
        files, path = w["files"], path.rstrip("/")
        if not re.match(r"/cloud/remote\.php/dav/(files|uploads)/noir id(/|$)", path):
            return self.answer(404)
        parent = path.rsplit("/", 1)[0]
        if self.command == "MKCOL":
            if path in files or parent not in files: return self.answer(405 if path in files else 409)
            files[path] = None
            return self.answer(201)
        if self.command == "PROPFIND":
            if path not in files: return self.answer(404)
            found = [path] + [p for p in files if p.rsplit("/", 1)[0] == path and self.headers["Depth"] == "1"]
            size = lambda p: "<d:resourcetype><d:collection/></d:resourcetype><d:quota-available-bytes>%d</d:quota-available-bytes>" % w["free"] \
                if files[p] is None else "<d:getcontentlength>%d</d:getcontentlength>" % len(files[p])
            return self.answer(207, ('<?xml version="1.0"?><d:multistatus xmlns:d="DAV:">%s</d:multistatus>' % "".join(
                "<d:response><d:href>%s</d:href><d:propstat><d:prop>%s</d:prop></d:propstat></d:response>" % (escape(urllib.parse.quote(p)), size(p))
                for p in found)).encode())
        if self.command == "PUT":
            files[path] = body
            return self.answer(201)
        if self.command == "DELETE":
            return self.answer(204 if files.pop(path, None) is not None else 404)
        if self.command == "MOVE":
            parts = sorted(p for p in files if p.startswith(parent + "/"))
            whole = b"".join(files[p] for p in parts)
            if len(whole) != int(self.headers["OC-Total-Length"]): return self.answer(400)
            files[urllib.parse.unquote(urllib.parse.urlsplit(self.headers["Destination"]).path)] = whole
            for p in parts + [parent]: del files[p]
            return self.answer(w["move"])

    do_GET = do_POST = do_PUT = do_DELETE = do_MKCOL = do_PROPFIND = do_MOVE = everything


class AwayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        key = os.path.join(cls.scratch.name, "vault.key")
        with open(key, "wb") as f:
            f.write(os.urandom(cls.noir.VAULT_KEY_BYTES))
        cls.keys = [key]
        held = patch.object(cls.noir, "_vault_key_candidates", lambda: cls.keys)
        held.start()
        cls.addClassCleanup(held.stop)
        cls.clock = time.time()

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        noir = self.noir
        self.cloud = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Cloud)
        self.world = self.cloud.world = {"files": {"/cloud/remote.php/dav/%s/noir id" % k: None for k in ("files", "uploads")}, "calls": [],
                                         "trouble": None, "agreed": False, "revoked": False, "free": -3, "move": 201}
        threading.Thread(target=self.cloud.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(self.cloud.server_close)
        self.addCleanup(self.cloud.shutdown)
        self.address = "http://127.0.0.1:%d/cloud" % self.cloud.server_port
        self.addCleanup(noir.F22_AUTO.unlink, missing_ok=True)
        self.addCleanup(noir._cst_unseal, noir.DAEMON_OWNER, noir._AWAY_LOGIN)
        noir._RATE_BUCKETS.clear()
        self.cookie = self.login("owner")
        self.folder = Path(self.scratch.name) / self._testMethodName
        small = patch.object(noir._cx_away(), "PART", 40_000)
        small.start()
        self.addCleanup(small.stop)

    def post(self, path=API, **body):
        self.noir._RATE_BUCKETS.clear()
        return self.request(path, cookie=self.cookie, body=body)[:2]

    def plan(self):
        status, reply = self.post("/api/backup/auto", enabled=True, every="day", weekday=6, time="03:30", keep=9,
                                  folder=str(self.folder), uploads=True, password=BACKUP)
        self.assertEqual(status, 200, reply)

    def connect(self):
        self.plan()
        status, reply = self.post(op="connect", address=self.address, login=LOGIN, password=PASS)
        self.assertEqual(status, 200, reply)
        return reply["away"]

    def backup(self):
        noir, real = self.noir, time.time
        AwayTest.clock = max(AwayTest.clock + 5, real())
        with patch.object(noir.time, "time", lambda: AwayTest.clock):
            self.assertTrue(noir._f22_auto_active.acquire(blocking=False))
            noir._f22_auto_run()
        return noir._f22_auto_load()["last_name"]

    def tick(self):
        self.noir._away_tick()
        return self.wait()

    def wait(self):
        until = time.monotonic() + 20
        while self.noir._away_active.locked():
            self.assertLess(time.monotonic(), until)
            time.sleep(.01)
        return self.noir._away_status(self.noir._f22_auto_load())

    def there(self, folder="NOIR/Server"):
        root = "/cloud/remote.php/dav/files/noir id/%s/" % folder
        return {p[len(root):]: data for p, data in self.world["files"].items() if p.startswith(root)}

    def test_only_the_owner_and_only_with_a_backup_password(self):
        other = self.login("alice")
        self.assertEqual(self.request(API, cookie=other, body={"op": "connect"})[0], 403)
        self.assertEqual(self.post(op="connect", address=self.address)[0], 400)
        self.assertEqual(self.world["calls"], [], "nothing is asked before the backups are encrypted")
        self.plan()
        self.assertEqual(self.post(op="save", folder="x", keep=1)[0], 400)
        for wrong in ("", "ftp://x", "http://192.0.2.1", "https://a b"):
            self.assertEqual(self.post(op="connect", address=wrong)[0], 400, wrong)

    def test_the_browser_signs_in_and_nextcloud_cannot_name_another_place(self):
        self.plan()
        status, reply = self.post(op="connect", address=self.address + "/index.php/apps/files/?dir=/")
        self.assertEqual((status, reply), (200, {"open": "https://cloud.example/flow/1"}))
        self.assertEqual(self.post(op="wait")[1], {"waiting": True})
        self.world["agreed"] = True
        away = self.post(op="wait")[1]["away"]
        self.assertEqual((away["address"], away["login"], away["folder"], away["on"]), (self.address, LOGIN, "NOIR/Server", True))
        self.assertEqual(self.post(op="wait")[0], 400, "a sign-in counts once")
        noir = self.noir
        self.assertNotIn(PASS, noir.F22_AUTO.read_text())
        self.assertNotIn(noir._AWAY_LOGIN, noir.vault_list(noir.DAEMON_OWNER))
        self.assertIn("only for NOIR", noir._run_with_secret(noir.DAEMON_OWNER, {"command": "true", "secret_name": noir._AWAY_LOGIN}))

    def test_the_newest_backup_goes_there_unchanged_and_old_ones_go(self):
        self.connect()
        names = []
        foreign = "/cloud/remote.php/dav/files/noir id/NOIR/Server/"
        self.world["files"].update({foreign + "photo.jpg": b"mine", foreign + "noir-auto-ffffff-20200101T000000Z.noirbackup": b"other server"})
        self.assertEqual(self.post(op="save", folder="NOIR/Server", keep=2, on=True)[0], 200)
        for _ in range(3):
            names.append(self.backup())
            state = self.tick()
            self.assertFalse(state["waiting"], state)
        self.assertGreater(len([c for c in self.world["calls"] if c[0] == "PUT"]), 5, "it went in parts")
        there = self.there()
        self.assertEqual(set(there), {"photo.jpg", "noir-auto-ffffff-20200101T000000Z.noirbackup", *names[1:]})
        self.assertEqual(there[names[2]], (self.folder / names[2]).read_bytes())
        calls = len(self.world["calls"])
        self.tick()
        self.assertEqual(len(self.world["calls"]), calls, "nothing to do")

    def test_goes_on_with_the_missing_parts(self):
        self.connect()
        name = self.backup()
        self.world["trouble"] = lambda method, path: 500 if path.endswith("/00003") else None
        state = self.tick()
        self.assertEqual((state["waiting"], state["last"]["failed"]), (True, 1))
        self.assertEqual(self.there(), {}, "no half file")
        calls = len(self.world["calls"])
        self.tick()
        self.assertEqual(len(self.world["calls"]), calls, "waits an hour")
        self.assertIsNone(self.noir._f22_problem())
        self.world.update(trouble=None, calls=[])
        self.assertEqual(self.post(op="send")[0], 200)
        self.assertFalse(self.wait()["waiting"])
        self.assertFalse([c for c in self.world["calls"] if c[1].endswith(("/00001", "/00002"))])
        self.assertEqual(self.there()[name], (self.folder / name).read_bytes())

    def test_a_proxy_that_stops_waiting_does_no_harm(self):
        self.connect()
        name = self.backup()
        self.world["move"] = 504
        self.assertFalse(self.tick()["waiting"])
        self.assertIn(name, self.there())

    def test_problems_are_said_and_delete_nothing(self):
        self.connect()
        first = self.backup()
        self.tick()
        self.assertEqual(self.post(op="save", folder="NOIR/Server", keep=1, on=True)[0], 200)
        self.backup()
        self.world["free"] = 1000
        self.assertIn("free", self.tick()["last"]["error"])
        self.world["free"] = -3
        for status, words in ((507, "enough space"), (503, "maintenance"), (401, "Connect it again")):
            self.world["trouble"] = lambda method, path, status=status: status if method in ("PUT", "MKCOL") else None
            self.post(op="send")
            self.assertIn(words, self.wait()["last"]["error"])
        self.assertIn("do not reach Nextcloud", self.noir._f22_problem())
        self.assertEqual(set(self.there()), {first})
        self.world["trouble"] = None
        with patch.object(AwayTest, "keys", []):
            self.post(op="send")
            self.assertIn("vault", self.wait()["last"]["error"])

    def test_a_backup_without_passwords_replaces_none_that_has_them(self):
        self.connect()
        self.post(op="save", folder="NOIR/Server", keep=1, on=True)
        first = self.backup()
        self.tick()
        second = self.backup()
        self.noir._f22_auto_update(incomplete=[second])
        self.assertFalse(self.tick()["waiting"])
        self.assertEqual(set(self.there()), {first, second})

    def test_folder_and_disconnecting(self):
        self.connect()
        name = self.backup()
        self.tick()
        for wrong in ("", "../x", "a//b", "a/../b", "a\\b"):
            self.assertEqual(self.post(op="save", folder=wrong, keep=2, on=True)[0], 400, wrong)
        self.assertEqual(self.post(op="save", folder="Backups/Ä & Co 100%", keep=2, on=True)[0], 200)
        self.tick()
        self.assertEqual(set(self.there("Backups/Ä & Co 100%")), {name})
        self.assertEqual(self.post(op="save", folder="Backups/Ä & Co 100%", keep=2, on=False)[0], 200)
        self.backup()
        self.assertFalse(self.tick()["waiting"], "turned off")
        status, reply = self.post(op="remove")
        self.assertEqual((status, reply["away"], reply["note"]), (200, None, ""))
        self.assertTrue(self.world["revoked"])
        self.assertFalse(self.noir._vault_peek_exists(self.noir.DAEMON_OWNER, self.noir._AWAY_LOGIN))
        self.assertIn(name, self.there("Backups/Ä & Co 100%"), "the copies stay")


if __name__ == "__main__":
    unittest.main()
