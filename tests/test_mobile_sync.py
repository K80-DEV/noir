"""Integration checks for the mobile API with NOIR's real registry and SQLite schema."""
import http.client
import importlib.util
import json
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch


class MobileSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.scratch.cleanup)
        root = Path(cls.scratch.name)
        spec = importlib.util.spec_from_file_location("noir_test", Path(__file__).resolve().parents[1] / "noir.py")
        noir = importlib.util.module_from_spec(spec)
        env = patch.dict("os.environ", {
            "NOIR_HOME": str(root),
            "NOIR_REGISTRY": str(root / "users.db"),
            "LEDGER_DATA": str(root / "ledger"),
        })
        env.start()
        cls.addClassCleanup(env.stop)
        spec.loader.exec_module(noir)
        cls.noir = noir
        noir.STATE.mkdir(parents=True, exist_ok=True)
        noir.init_db()
        noir.init_registry()
        for name in ("alice", "bob"):
            noir.registry_create_user(name, "fixture-password", name, "NOIR", name, status="active")
        server_key = root / "fixture.key"
        server_cert = root / "fixture.crt"
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1",
             "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
             "-addext", "basicConstraints=critical,CA:FALSE",
             "-keyout", str(server_key), "-out", str(server_cert)],
            check=True, capture_output=True,
        )
        cls.trust = ssl.create_default_context(cafile=str(server_cert))
        cls.server = noir._BoundedHTTPServer(("127.0.0.1", 0), noir.MaraHandler)
        cls.server._tls_ctx = noir._tls_ctx_from(server_cert, server_key)
        noir.TLS_SERVED = True
        cls.addClassCleanup(cls.server.server_close)
        thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.server.shutdown)
        cls.alice = cls.login("alice")
        cls.bob = cls.login("bob")

    @classmethod
    def request(cls, path, *, cookie=None, body=None):
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        client = http.client.HTTPSConnection(
            "127.0.0.1", cls.server.server_port, timeout=5, context=cls.trust
        )
        try:
            client.request("GET" if body is None else "POST", path,
                           body=None if body is None else json.dumps(body), headers=headers)
            res = client.getresponse()
            return res.status, json.loads(res.read()), res.getheader("Set-Cookie")
        finally:
            client.close()

    @classmethod
    def login(cls, username):
        status, _, cookie = cls.request("/api/login", body={"username": username, "password": "fixture-password"})
        if status != 200:
            raise RuntimeError("Test account login failed: %d" % status)
        return cookie.split(";", 1)[0]

    def thread(self, cid, **kwargs):
        return self.request("/api/mobile-sync/v1/thread?id=" + cid, **kwargs)[:2]

    @staticmethod
    def turn(question, answer):
        return [{"role": "user", "text": question}, {"role": "assistant", "text": answer}]

    def test_roundtrip_retry_concurrency_and_account_scope(self):
        cid = "mobile-roundtrip"
        original = self.turn("Android question", "Android reply")
        first = {"base": None, "title": "Mobile test", "append": original}
        self.assertEqual(self.thread(cid, cookie=self.alice, body=first), (200, {"count": 2}))
        self.assertEqual(self.thread(cid, cookie=self.alice, body=first)[0], 409)
        self.assertEqual(self.thread(cid)[0], 401)
        self.assertEqual(self.thread(cid, cookie=self.bob)[0], 404)
        self.assertEqual(self.thread(cid, cookie=self.bob, body=first)[0], 404)
        status, listing, _ = self.request("/api/mobile-sync/v1/conversations", cookie=self.alice)
        self.assertEqual(status, 200)
        self.assertIn(cid, [c["id"] for c in listing["items"]])
        _, other, _ = self.request("/api/mobile-sync/v1/conversations", cookie=self.bob)
        self.assertNotEqual(listing["account"], other["account"])
        self.assertNotIn(cid, [c["id"] for c in other["items"]])
        _, before = self.thread(cid, cookie=self.alice)
        browser = self.turn("Browser question", "Browser reply")
        with sqlite3.connect(self.noir.DB_PATH) as db:
            db.executemany("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)",
                           [(f"browser-{i}", cid, message["role"], message["text"], 9e9 + i)
                            for i, message in enumerate(browser)])
        more = self.turn("Second Android question", "Second Android reply")
        self.assertEqual(self.thread(cid, cookie=self.alice,
                         body={"base": before["revision"], "append": more})[0], 409)
        _, after = self.thread(cid, cookie=self.alice)
        self.assertEqual(after["messages"], original + browser)
        self.assertEqual(self.thread(cid, cookie=self.alice,
                         body={"base": after["revision"], "append": more}), (200, {"count": 6}))
        _, final = self.thread(cid, cookie=self.alice)
        self.assertEqual(final["messages"], original + browser + more)
        status, web_messages, _ = self.request("/api/conversations/" + cid + "/messages", cookie=self.alice)
        self.assertEqual(status, 200)
        self.assertEqual([m["content"] for m in web_messages], [m["text"] for m in final["messages"]])

    def test_requires_daemon_tls_even_if_proxy_marks_plain_http_secure(self):
        status, body, _ = self.request("/api/mobile-sync/v1/transport")
        self.assertEqual((status, body), (200, {"transport": "tls"}))
        with self.noir._BoundedHTTPServer(("127.0.0.1", 0), self.noir.MaraHandler) as plain:
            thread = threading.Thread(target=plain.serve_forever, daemon=True)
            thread.start()
            try:
                client = http.client.HTTPConnection("127.0.0.1", plain.server_port, timeout=5)
                try:
                    client.request("GET", "/api/mobile-sync/v1/conversations",
                                   headers={"Cookie": self.alice, "X-Forwarded-Proto": "https"})
                    response = client.getresponse()
                    self.assertEqual(response.status, 426)
                    self.assertIn("terminated by the NOIR daemon", response.read().decode())
                finally:
                    client.close()
            finally:
                plain.shutdown()

    def test_invalid_turn_and_active_conversation_are_safe(self):
        cid = "mobile-validation"
        first = {"base": None, "title": "Invalid", "append": self.turn("user", "assistant")[:1]}
        self.assertEqual(self.thread(cid, cookie=self.alice, body=first)[0], 422)
        self.assertEqual(self.thread(cid, cookie=self.alice)[0], 404)
        first["append"] = self.turn("valid", "valid")
        self.assertEqual(self.thread(cid, cookie=self.alice, body=first)[0], 200)
        self.noir._STREAMS[cid] = {}
        try:
            self.assertEqual(self.thread(cid, cookie=self.alice)[0], 409)
        finally:
            self.noir._STREAMS.pop(cid)
        with sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("UPDATE messages SET tool_calls='[{}]' WHERE conv_id=?", (cid,))
        self.assertEqual(self.thread(cid, cookie=self.alice)[0], 422)


if __name__ == "__main__":
    unittest.main()
