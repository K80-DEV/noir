"""Integration checks for the mobile API with NOIR's real registry and SQLite schema."""
import base64
import http.client
import io
import importlib.util
import json
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import unittest
import zipfile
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
        noir.registry_create_user("owner", "fixture-password", "Owner", "NOIR", "owner",
                                  role="owner", status="active")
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

    def import_bytes(self, payload, cookie=None):
        return self.request("/api/import", cookie=cookie or self.alice, body={
            "data": base64.b64encode(payload).decode(),
        })[:2]

    def test_agora_v6_import_and_noir_v4_export_round_trip(self):
        cid = "agora-v6-fixture"
        entry = "conv/items/" + cid.encode().hex() + ".json"
        image = "media/images/fixture.png"
        clip = "media/videos/fixture.mp4"
        conversations = [{"id": cid, "title": "Agora v6 fixture",
                          "selectedBranchesJson": json.dumps({"first": "chosen"})}]
        messages = [
            {"id": "first", "conversationId": cid, "text": "Question",
             "participant": "USER", "timestamp": 1000},
            {"id": "chosen", "parentId": "first", "conversationId": cid, "text": "Selected answer",
             "participant": "MODEL", "timestamp": 2000, "images": [image],
             "attachmentMeta": json.dumps({"items": [{"type": "image", "image_index": 0},
                                                    {"type": "video", "originalUri": clip,
                                                     "file_name": "fixture.mp4"}]})},
            {"id": "alternate", "parentId": "first", "conversationId": cid, "text": "Alternate",
             "participant": "MODEL", "timestamp": 3000},
            {"id": "next", "parentId": "chosen", "conversationId": cid, "text": "Next question",
             "participant": "USER", "timestamp": 4000, "runSequence": 0,
             "sourceJson": '{"type":"loop"}'},
            {"id": "last", "parentId": "next", "conversationId": cid, "text": "Second answer",
             "participant": "MODEL", "timestamp": 5000},
        ]
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("manifest.json", json.dumps({"agora_export_version": 6,
                                                         "categories": ["conversations"]}))
            archive.writestr("conv/index.json", json.dumps({"conversations": [{"id": cid, "entry": entry}]}))
            archive.writestr(entry, json.dumps({"conversations": conversations,
                                               "messages": messages, "runs": [], "loops": []}))
            archive.writestr(image, b"fixture image bytes")
            archive.writestr(clip, b"fixture video bytes")
        status, result = self.import_bytes(buffer.getvalue())
        self.assertEqual(status, 200, result)
        self.assertEqual((result["messages"], result["attachments"], result["branches_messages_omitted"]), (4, 2, 1))
        tmp, _, filename = self.noir._build_cairn_export("alice")
        self.addCleanup(Path(tmp).unlink, missing_ok=True)
        self.assertTrue(filename.endswith(".cairn"))
        with zipfile.ZipFile(tmp) as exported:
            self.assertEqual(json.loads(exported.read("manifest.json"))["agora_export_version"], 4)
            graph = json.loads(exported.read("conversations.json"))
            saved = next(c for c in graph["conversations"] if c["title"] == "Agora v6 fixture")
            ordered = [m for m in graph["messages"] if m["conversationId"] == saved["id"]]
            self.assertEqual([m["text"] for m in ordered],
                             ["Question", "Selected answer", "Next question", "Second answer"])
            self.assertEqual([m["parentId"] for m in ordered], [None] + [m["id"] for m in ordered[:-1]])
            self.assertEqual([m["runSequence"] for m in ordered], [0, 1, 0, 1])
            runs = [r for r in graph["runs"] if r["conversationId"] == saved["id"]]
            self.assertEqual([r["endReason"] for r in runs], ["MODEL_COMPLETED", "MODEL_COMPLETED"])
            self.assertEqual(runs[1]["parentRunId"], runs[0]["id"])
            items = json.loads(ordered[1]["attachmentMeta"])["items"]
            photo = next(item for item in items if item["type"] == "image")
            video = next(item for item in items if item["type"] == "video")
            self.assertIn(photo["imageArtifacts"][0]["path"], exported.namelist())
            self.assertIn(video["originalUri"], exported.namelist())
        status, result = self.import_bytes(Path(tmp).read_bytes(), self.bob)
        self.assertEqual(status, 200, result)
        self.assertGreaterEqual(result["messages"], 4)
        _, listing, _ = self.request("/api/conversations", cookie=self.bob)
        imported = next(c for c in listing if c["title"] == "Agora v6 fixture")
        _, transcript, _ = self.request("/api/conversations/" + imported["id"] + "/messages", cookie=self.bob)
        self.assertEqual([m["content"] for m in transcript],
                         ["Question", "Selected answer", "Next question", "Second answer"])

    def archive(self, cid, cookie, payload=None, base="new", operation="1" * 32):
        headers = {"Cookie": cookie, "X-Noir-Sync-Base": base, "X-Noir-Sync-Operation": operation}
        if payload is not None:
            headers["Content-Type"] = "application/zip"
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=5, context=self.trust)
        try:
            client.request("GET" if payload is None else "POST", "/api/mobile-sync/v1/archive?id=" + cid,
                           body=payload, headers=headers)
            response = client.getresponse()
            return response.status, response.read()
        finally:
            client.close()

    def test_rich_chat_crosses_real_https_in_both_directions(self):
        cid = "mobile-rich"
        entry = "conv/items/" + cid.encode().hex() + ".json"
        image = "media/images/sync.png"
        graph = {
            "conversations": [{"id": cid, "title": "From Android",
                               "selectedBranchesJson": '{"start":"selected"}'}],
            "messages": [
                {"id": "start", "conversationId": cid, "participant": "USER", "text": "Question",
                 "timestamp": 1000},
                {"id": "selected", "conversationId": cid, "participant": "MODEL", "text": "Android answer",
                 "parentId": "start", "timestamp": 2000, "images": [image],
                 "attachmentMeta": '{"items":[{"type":"image","image_index":0}]}'},
                {"id": "alternate", "conversationId": cid, "participant": "MODEL", "text": "Alternate answer",
                 "parentId": "start", "timestamp": 2200},
            ],
            "runs": [],
            "loops": [],
        }
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("manifest.json", '{"agora_export_version":6,"categories":["conversations"]}')
            archive.writestr("conv/index.json", json.dumps({"conversations": [{"id": cid, "entry": entry}]}))
            archive.writestr(entry, json.dumps(graph))
            archive.writestr(image, b"image bytes")
        payload = buffer.getvalue()
        status, response = self.archive(cid, self.alice, payload)
        self.assertEqual(status, 200, response)
        base = json.loads(response)["revision"]
        self.assertEqual(self.archive(cid, self.bob)[0], 404)
        peek = "/api/mobile-sync/v1/archive?id=" + cid + "&peek=1"
        self.assertEqual(self.request(peek, cookie=self.alice)[1], {"revision": base, "operation": "1" * 32})
        status, web, _ = self.request("/api/conversations/" + cid + "/messages", cookie=self.alice)
        self.assertEqual(status, 200)
        self.assertEqual([m["content"] for m in web], ["Question", "Android answer"])
        self.assertTrue(web[1]["attachments"])
        status, response = self.archive(cid, self.alice, payload, base=base, operation="2" * 32)
        self.assertEqual(status, 200, response)
        base = json.loads(response)["revision"]
        with sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("UPDATE conversations SET title='Renamed in NOIR' WHERE id=?", (cid,))
            db.executemany("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)", [
                ("web-rich-question", cid, "user", "Web question", 3),
                ("web-rich-answer", cid, "assistant", "Web answer", 4),
            ])
        self.assertIsNone(self.request(peek, cookie=self.alice)[1]["operation"])
        self.assertEqual(self.archive(cid, self.alice, payload, base=base)[0], 409)
        status, merged = self.archive(cid, self.alice)
        self.assertEqual(status, 200, merged[:256])
        with zipfile.ZipFile(io.BytesIO(merged)) as archive:
            self.assertEqual(archive.read(image), b"image bytes")
            full = json.loads(archive.read(entry))
        saved = full["conversations"][0]
        self.assertEqual(saved["title"], "Renamed in NOIR")
        self.assertIn("Alternate answer", [m["text"] for m in full["messages"]])
        visible = self.noir._agora_visible_history(saved, full["messages"])
        self.assertEqual([m["text"] for m in visible], ["Question", "Android answer", "Web question", "Web answer"])

    def test_account_library_uses_native_stores_and_revisions(self):
        path = "/api/mobile-sync/v1/library"
        cookie = self.alice
        _, before, _ = self.request(path, cookie=cookie)
        pid = "mobile-library-test"
        changes = {
            "memory:mobile.md": {"label": "Mobile description", "text": "Android note"},
            "prompt:" + pid: {"label": "Mobile prompt", "text": "Android profile"},
        }
        body = {"base": before["revision"], "changes": changes}
        self.assertEqual(self.request(path, cookie=cookie, body=body)[0], 200)
        self.assertEqual(self.request(path, cookie=cookie, body=body)[0], 409)
        self.assertEqual(self.request("/api/prompts", cookie=cookie, body={"action": "get", "id": pid})[1]["body"],
                         "Android profile")
        self.assertEqual(self.noir._memory_file_path("mobile.md", "alice").read_text(), "Android note")
        self.assertNotIn("memory:mobile.md", self.request(path, cookie=self.bob)[1]["entries"])
        edit = {"action": "save", "id": pid, "name": "Web prompt", "body": "Web profile"}
        self.assertEqual(self.request("/api/prompts", cookie=cookie, body=edit)[0], 200)
        _, after, _ = self.request(path, cookie=cookie)
        self.assertEqual(after["entries"]["prompt:" + pid], {"label": "Web prompt", "text": "Web profile"})
        remove = {"base": after["revision"], "changes": {"memory:mobile.md": None, "prompt:" + pid: None}}
        self.assertEqual(self.request(path, cookie=cookie, body=remove)[0], 200)
        self.assertFalse(self.noir._memory_file_path("mobile.md", "alice").exists())
        self.assertEqual(self.request("/api/prompts", cookie=cookie, body={"action": "get", "id": pid})[0], 404)

    def test_agora_sqlite_snapshot_import(self):
        with sqlite3.connect(":memory:") as db:
            db.executescript("""
                CREATE TABLE conversations (id TEXT, title TEXT, selectedBranchesJson TEXT);
                CREATE TABLE messages (id TEXT, conversationId TEXT, parentId TEXT, text TEXT,
                                       thoughts TEXT, participant TEXT, status TEXT, timestamp INTEGER,
                                       toolCallJson TEXT, attachmentMeta TEXT, runSequence INTEGER);
                INSERT INTO conversations VALUES ('room', 'Room fixture', NULL);
                INSERT INTO messages VALUES ('first', 'room', NULL, 'Local chat', NULL, 'USER',
                                             'SUCCESS', 1000, NULL, NULL, 0);
            """)
            payload = db.serialize()
        status, result = self.import_bytes(payload)
        self.assertEqual(status, 200, result)
        self.assertEqual((result["format"], result["messages"]), ("agora-sqlite", 1))

    def test_v1_model_discovery_uses_owner_credentials(self):
        status, _, _ = self.request("/v1/models")
        self.assertEqual(status, 401)
        status, _, _ = self.request("/v1/models", cookie=self.alice)
        self.assertEqual(status, 401)
        self.noir.set_setting("model", "fixture-model", self.noir.DAEMON_OWNER)
        original = self.noir.get_setting
        token = "fixture-token-used-for-discovery-only"
        def setting(key, *args, **kwargs):
            return token if key == "v1_token" else original(key, *args, **kwargs)
        with patch.object(self.noir, "get_setting", side_effect=setting):
            client = http.client.HTTPSConnection(
                "127.0.0.1", self.server.server_port, timeout=5, context=self.trust
            )
            try:
                client.request("GET", "/v1/models", headers={"Authorization": "Bearer " + token})
                response = client.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read())["data"][0]["id"], "fixture-model")
                with patch.object(self.noir, "_instance_principal", return_value="owner"):
                    client.request("GET", "/v1/models", headers={"Authorization": "Bearer " + token})
                    response = client.getresponse()
                    self.assertEqual(response.status, 200)
                    self.assertEqual(json.loads(response.read())["data"][0]["id"], "fixture-model")
                    client.request("GET", "/v1/models", headers={"Authorization": "Bearer " + token,
                                                                 "X-Cairn-Slug": "wrong"})
                    response = client.getresponse()
                    self.assertEqual(response.status, 302)
                    response.read()
            finally:
                client.close()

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
