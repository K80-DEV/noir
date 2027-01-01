"""Integration checks for the mobile API with NOIR's real registry and SQLite schema."""
import base64
import hashlib
import http.client
import io
import importlib.util
import json
import os
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import zipfile
import zlib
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
        self.assertTrue(filename.endswith(".noir"))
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

    def sync_request(self, path, cookie, body=None, headers=None):
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=60, context=self.trust)
        try:
            client.request("GET" if body is None else "POST", "/api/mobile-sync/v1/" + path, body=body,
                           headers=dict(headers or {}, Cookie=cookie))
            response = client.getresponse()
            return response.status, response.read(), response.getheader("ETag")
        finally:
            client.close()

    def send_pieces(self, cookie, pieces):
        """Send only what the server lacks, as Android does. Returns the number of pieces sent."""
        status, reply, _ = self.sync_request("pieces/plan", cookie, json.dumps({"pieces": list(pieces)}))
        self.assertEqual(status, 200, reply)
        missing = json.loads(reply)["missing"]
        while missing:
            group, missing = missing[:8], missing[8:]
            frames = [zlib.compress(pieces[name]) for name in group]
            body = b"".join(len(frame).to_bytes(4, "big") + frame for frame in frames)
            status, reply, _ = self.sync_request("pieces/store", cookie, body)
            self.assertEqual(status, 200, reply)
            self.sent += len(group)

    def archive(self, cid, cookie, payload=None, base="new", operation="1" * 32, native=False):
        """Upload a ZIP as pieces, or download the pieces and return them as a ZIP."""
        self.sent = 0
        if payload is not None:
            members, pieces = [], {}
            with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                for name in archive.namelist():
                    parts = []
                    for data in self.noir._mobile_split(name, io.BytesIO(archive.read(name))):
                        digest = hashlib.sha256(data).hexdigest()
                        pieces[digest] = data
                        parts.append([digest, len(data)])
                    members.append({"name": name, "pieces": parts})
            self.send_pieces(cookie, pieces)
            return self.sync_request("archive?id=" + cid, cookie, json.dumps({"members": members}),
                                     {"X-Noir-Sync-Base": base, "X-Noir-Sync-Operation": operation})[:2]
        status, reply, _ = self.sync_request("archive?id=" + cid + ("&native=1" if native else ""), cookie)
        if status != 200:
            return status, reply
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for member in json.loads(reply)["members"]:
                data = b""
                for digest, size in member["pieces"]:
                    status, frame, _ = self.sync_request("pieces/fetch", cookie, json.dumps({"pieces": [digest]}))
                    self.assertEqual((status, int.from_bytes(frame[:4], "big")), (200, len(frame) - 4))
                    part = zlib.decompress(frame[4:])
                    self.assertEqual((hashlib.sha256(part).hexdigest(), len(part)), (digest, size))
                    data += part
                archive.writestr(member["name"], data)
        return 200, buffer.getvalue()

    def web_turn(self, cid, *texts):
        with sqlite3.connect(self.noir.DB_PATH) as db:
            for number, text in enumerate(texts):
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)",
                           (cid + "-" + text, cid, "assistant" if number % 2 else "user", text, time.time()))

    def row_ids(self, cid):
        with sqlite3.connect(self.noir.DB_PATH) as db:
            return [r[0] for r in db.execute("SELECT id FROM messages WHERE conv_id=? ORDER BY ts, rowid", (cid,))]

    @staticmethod
    def linear(*texts, pad=0):
        return [{"id": text, "participant": "MODEL" if number % 2 else "USER", "text": text + "." * pad,
                 "timestamp": 1000 + number, "parentId": texts[number - 1] if number else None}
                for number, text in enumerate(texts)]

    def test_non_conflicting_changes_merge_and_real_conflicts_do_not(self):
        cid = "mobile-merge"
        first = self.conversation_archive(cid, self.linear("ask", "reply"))[0]
        base = json.loads(self.archive(cid, self.alice, first)[1])["revision"]
        self.web_turn(cid, "web-ask", "web-reply")
        web_rows = self.row_ids(cid)[2:]
        # The phone added another branch and a title. The selected history did not move, so both changes stay.
        messages = self.linear("ask", "reply")
        messages[0]["text"] = "ask, corrected"
        messages.append({"id": "alternate", "participant": "MODEL", "text": "alternate", "timestamp": 1005,
                         "parentId": "ask"})
        choice = {"title": "Phone title", "selectedBranchesJson": json.dumps({"ask": "reply"})}
        changed, entry = self.conversation_archive(cid, messages, **choice)
        status, reply = self.archive(cid, self.alice, changed, base=base, operation="2" * 32)
        self.assertEqual(status, 200, reply)
        merged = json.loads(reply)
        self.assertTrue(merged["merged"])
        self.assertEqual(self.web_text(cid), ["ask, corrected", "reply", "web-ask", "web-reply"])
        self.assertEqual(self.row_ids(cid)[2:], web_rows)
        peek = json.loads(self.sync_request("archive?peek=1&id=" + cid, self.alice)[1])
        self.assertEqual(peek, {"revision": merged["revision"], "operation": "2" * 32, "merged": True})
        with zipfile.ZipFile(io.BytesIO(self.archive(cid, self.alice)[1])) as archive:
            graph = json.loads(archive.read(entry))
        self.assertEqual(graph["conversations"][0]["title"], "Phone title")
        self.assertIn("alternate", [m["id"] for m in graph["messages"]])
        visible = self.noir._agora_visible_history(graph["conversations"][0], graph["messages"])
        self.assertEqual([m["text"] for m in visible], ["ask, corrected", "reply", "web-ask", "web-reply"])
        # A phone that never fetched the merge can still send its next change, based on its own upload.
        choice["title"] = "Phone title 2"
        again = self.conversation_archive(cid, messages, **choice)[0]
        status, reply = self.archive(cid, self.alice, again, base="2" * 32, operation="3" * 32)
        self.assertEqual((status, json.loads(reply)["merged"]), (200, True), reply)
        self.assertEqual(self.row_ids(cid)[2:], web_rows)
        # Both sides continued from the same message: nothing may change.
        before = self.web_text(cid)
        messages.append({"id": "more", "participant": "USER", "text": "more", "timestamp": 1010, "parentId": "reply"})
        clash = self.conversation_archive(cid, messages, **choice)[0]
        status, reply = self.archive(cid, self.alice, clash, base="3" * 32, operation="4" * 32)
        self.assertEqual(status, 412, reply)
        self.assertEqual(self.web_text(cid), before)
        # The user keeps the phone version.
        current = json.loads(self.sync_request("archive?peek=1&id=" + cid, self.alice)[1])["revision"]
        self.assertEqual(self.archive(cid, self.alice, clash, base=current, operation="5" * 32)[0], 200)
        self.assertEqual(self.web_text(cid), ["ask, corrected", "reply", "more"])

    def test_title_change_on_noir_merges_with_new_phone_messages(self):
        cid = "mobile-title"
        base = json.loads(self.archive(cid, self.alice, self.conversation_archive(
            cid, self.linear("ask", "reply"))[0])[1])["revision"]
        with sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("UPDATE conversations SET title='Web title' WHERE id=?", (cid,))
        longer = self.conversation_archive(cid, self.linear("ask", "reply", "next"))[0]
        status, reply = self.archive(cid, self.alice, longer, base=base, operation="2" * 32)
        self.assertEqual((status, json.loads(reply)["merged"]), (200, True), reply)
        self.assertEqual(self.web_text(cid), ["ask", "reply", "next"])
        with sqlite3.connect(self.noir.DB_PATH) as db:
            self.assertEqual(db.execute("SELECT title FROM conversations WHERE id=?", (cid,)).fetchone()[0], "Web title")

    def test_files_attached_on_the_web_survive_an_android_update(self):
        cid = "mobile-files"
        sent = {"doc.pdf": ("application/pdf", b"%PDF-1.4 " + bytes(2000)), "note.txt": ("text/plain", b"readable")}
        ids = []
        for name, (mime, data) in sent.items():
            status, reply, _ = self.request("/api/upload", cookie=self.alice, body={
                "conversation_id": cid, "name": name, "mime": mime, "data": base64.b64encode(data).decode()})
            self.assertEqual(status, 200, reply)
            ids.append({key: reply[key] for key in ("id", "name", "mime", "size", "kind")})
        with sqlite3.connect(self.noir.DB_PATH) as db:
            for item in ids:
                item["stored_name"] = db.execute("SELECT stored_name FROM attachments WHERE id=?",
                                                 (item["id"],)).fetchone()[0]
            db.execute("INSERT INTO messages (id, conv_id, role, content, ts, attachments) VALUES (?,?,?,?,?,?)",
                       ("mobile-files-ask", cid, "user", "See files", time.time() - 1, json.dumps(ids)))
        with zipfile.ZipFile(io.BytesIO(self.archive(cid, self.alice)[1])) as web:
            messages = json.loads(web.read("conversations.json"))["messages"]
            files = {name: web.read(name) for name in web.namelist() if name.startswith("media/")}
        self.assertEqual(sorted(files.values()), sorted(data for _, data in sent.values()))
        # Android gives the files new names and keeps the type "file".
        meta = json.loads(messages[0]["attachmentMeta"])
        renamed = {}
        for number, item in enumerate(meta["items"]):
            new = "media/files/android-%d" % number
            renamed[new] = files[item["cairn_entry"]]
            item["cairn_entry"] = new
        messages[0]["attachmentMeta"] = json.dumps(meta)
        messages.append({"id": "phone", "participant": "MODEL", "text": "phone", "parentId": messages[0]["id"],
                         "timestamp": messages[0]["timestamp"] + 1})
        payload = self.conversation_archive(cid, messages, renamed)[0]
        base = json.loads(self.sync_request("archive?peek=1&id=" + cid, self.alice)[1])["revision"]
        status, reply = self.archive(cid, self.alice, payload, base=base)
        self.assertEqual(status, 200, reply)
        rows = self.request("/api/conversations/" + cid + "/messages", cookie=self.alice)[1]
        self.assertEqual([row["content"] for row in rows], ["See files", "phone"])
        # The model only reads files of the kind "text".
        self.assertEqual({item["name"]: item["kind"] for item in rows[0]["attachments"]},
                         {"doc.pdf": "file", "note.txt": "text"})
        for item in rows[0]["attachments"]:
            stored = self.noir.UPLOADS_DIR / cid / item["stored_name"]
            self.assertEqual(stored.read_bytes(), sent[item["name"]][1])

    def test_edited_web_history_asks_and_either_version_can_be_kept(self):
        cid = "mobile-edited"
        payload = self.conversation_archive(cid, self.linear("ask", "reply"))[0]
        base = json.loads(self.archive(cid, self.alice, payload)[1])["revision"]
        with sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("UPDATE messages SET content='edited' WHERE conv_id=? AND content='reply'", (cid,))
        self.assertEqual(self.archive(cid, self.alice)[0], 412)
        self.assertEqual(self.archive(cid, self.alice, payload, base=base, operation="2" * 32)[0], 412)
        status, kept = self.archive(cid, self.alice, native=True)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(kept)) as archive:
            texts = [m["text"] for m in json.loads(archive.read("conversations.json"))["messages"]]
        self.assertEqual(texts, ["ask", "edited"])

    def test_long_chat_syncs_in_pieces_and_only_sends_what_changed(self):
        cid = "mobile-long"
        photo = os.urandom(3 * 1024 * 1024 + 5)
        texts = ["%05d" % number for number in range(6000)]
        def build(names):
            messages = self.linear(*names, pad=2000)
            messages[1].update(images=["media/images/a.png"],
                               attachmentMeta='{"items":[{"type":"image","image_index":0}]}')
            return self.conversation_archive(cid, messages, {"media/images/a.png": photo})[0]
        payload = build(texts)
        # The connection drops after some pieces. The next attempt sends only the rest.
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            head = list(self.noir._mobile_split("a.png", archive.open("media/images/a.png")))
        self.sent = 0
        self.send_pieces(self.alice, {hashlib.sha256(d).hexdigest(): d for d in head})
        self.assertEqual(self.sent, 4)
        with patch.object(self.noir, "USER_UPLOAD_QUOTA", 1024):
            status, reply = self.archive(cid, self.alice, payload)
        self.assertEqual(status, 200, reply)
        full, base = self.sent, json.loads(reply)["revision"]
        self.assertGreater(full, 50)
        rows = self.row_ids(cid)
        self.assertEqual(len(rows), 6000)
        self.assertEqual([p.read_bytes() for p in (self.noir.UPLOADS_DIR / cid).iterdir()], [photo])
        listing = json.loads(self.sync_request("conversations?after=mobile-lon", self.alice)[1])
        self.assertEqual({"id": cid, "title": "Fixture", "revision": base}, listing["items"][0])
        status, reply = self.archive(cid, self.alice, build(texts + ["last"]), base=base, operation="2" * 32)
        self.assertEqual(status, 200, reply)
        self.assertLessEqual(self.sent, 3)
        self.assertEqual(self.row_ids(cid)[:6000], rows)  # Existing web messages were not rewritten.
        self.web_turn(cid, "web")
        status, merged = self.archive(cid, self.alice)
        self.assertEqual(status, 200)
        with zipfile.ZipFile(io.BytesIO(merged)) as archive:
            self.assertEqual(archive.read("media/images/a.png"), photo)
        with sqlite3.connect(self.noir.DB_PATH) as db:
            used = db.execute("SELECT used_bytes FROM user_quota WHERE username='alice'").fetchone()
        self.assertLess(used[0] if used else 0, len(photo))

    def test_pieces_are_private_checked_and_deleted_with_the_chat(self):
        cid = "mobile-private"
        payload = self.conversation_archive(cid, self.linear("secret question"))[0]
        self.assertEqual(self.archive(cid, self.alice, payload)[0], 200)
        def stored():
            db = sqlite3.connect(self.noir.STATE / "mobile_sync.db")
            try:
                return {h for h, data in db.execute("SELECT hash, data FROM pieces WHERE username='alice'")
                        if b"secret question" in zlib.decompress(data)}
            finally:
                db.close()
        names = list(stored())
        self.assertTrue(names)
        body = json.dumps({"pieces": names})
        self.assertEqual(json.loads(self.sync_request("pieces/plan", self.bob, body)[1])["missing"], names)
        self.assertEqual(self.sync_request("pieces/fetch", self.bob, body)[0], 409)
        self.assertEqual(self.sync_request("pieces/fetch", "", body)[0], 401)
        bomb = zlib.compress(bytes(8 * 1024 * 1024))
        self.assertEqual(self.sync_request("pieces/store", self.alice, len(bomb).to_bytes(4, "big") + bomb)[0], 400)
        for name in ("../escape", "media/images/../../x", "settings.json"):
            members = json.dumps({"members": [{"name": name, "pieces": []}]})
            self.assertEqual(self.sync_request("archive?id=x1", self.alice, members, {
                "X-Noir-Sync-Base": "new", "X-Noir-Sync-Operation": "1" * 32})[0], 400)
        self.assertEqual(self.request("/api/conversations/" + cid + "/delete", cookie=self.alice, body={})[0], 200)
        self.assertFalse(stored())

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
        self.assertEqual(self.request(peek, cookie=self.alice)[1],
                         {"revision": base, "operation": "1" * 32, "merged": False})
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
        later = self.request(peek, cookie=self.alice)[1]
        self.assertEqual((later["operation"], later["merged"]), ("2" * 32, True))
        self.assertEqual(self.archive(cid, self.alice, payload, base="f" * 64)[0], 412)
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

    def test_skills_sync_only_with_an_app_that_asks_for_them(self):
        path, cookie, noir = "/api/mobile-sync/v1/library", self.alice, self.noir
        new = path + "?skills=1"
        self.assertEqual(self.request("/api/skills", cookie=cookie, body={"name": "web.md", "content": "From the web"})[0], 200)
        before = self.request(new, cookie=cookie)[1]
        self.assertEqual(before["skill_bytes"], 256 * 1024)
        self.assertEqual((before["skills"], before["entries"]["skill:web.md"]), (True, {"label": "", "text": "From the web"}))
        old = self.request(path, cookie=cookie)[1]
        self.assertFalse(old["skills"])
        self.assertFalse([k for k in old["entries"] if k.startswith("skill:")])
        entry = {"label": "How to cook", "text": "# Cooking"}
        self.assertEqual(self.request(path, cookie=cookie, body={"base": old["revision"], "changes": {"skill:cook.md": entry}})[0], 400)
        self.assertEqual(self.request(new, cookie=cookie, body={"base": before["revision"], "changes": {"skill:cook.md": entry}})[0], 200)
        after = self.request(new, cookie=cookie)[1]
        self.assertEqual(after["entries"]["skill:cook.md"], entry)
        self.assertIn("cook.md", noir._skills_selected("alice"))
        self.assertIn("# Cooking", noir._skills_block_for("alice"))
        self.assertNotIn("skill:cook.md", self.request(new, cookie=self.bob)[1]["entries"])
        # Switched off here, it stays off when the phone changes its text.
        noir._skills_set_selected("alice", ["web.md"])
        change = {"skill:cook.md": dict(entry, text="# Baking"), "skill:web.md": None}
        self.assertEqual(self.request(new, cookie=cookie, body={"base": after["revision"], "changes": change})[0], 200)
        self.assertEqual((noir._skills_selected("alice"), [f["name"] for f in noir._skills_list("alice")]), ([], ["cook.md"]))
        last = self.request(new, cookie=cookie)[1]
        for name, text, status in (("../x.md", "a", 400), ("skills.json", "a", 400), ("big.md", "a" * 262145, 413)):
            body = {"base": last["revision"], "changes": {"skill:" + name: {"label": "", "text": text}}}
            self.assertEqual(self.request(new, cookie=cookie, body=body)[0], status, name)
        self.assertEqual(self.request(new, cookie=cookie)[1]["revision"], last["revision"])

    def test_the_face_syncs_only_with_an_app_that_asks_for_it(self):
        old, new, cookie, key = "/api/mobile-sync/v1/library?skills=1", "/api/mobile-sync/v1/library?skills=1&face=1", self.alice, "setting:face"
        face = lambda who=cookie: {k: v for k, v in self.request("/api/settings", cookie=who)[1]["face"].items() if k not in ("character", "picture")}
        usual = {"face": "eyes", "color": "neon", "small": True, "size": 32}
        self.addCleanup(self.noir.set_setting, "face", "", "alice")
        first = self.request(new, cookie=cookie)[1]
        self.assertEqual((True, False, usual), (first["face"], key in first["entries"], face()))
        # The same text as in NoirChoicesTest.kt of the app.
        text = '{"face":"cat","color":"neon","small":true,"size":64}'
        change = {"base": first["revision"], "changes": {key: {"label": "", "text": text}}}
        self.assertEqual(self.request(old, cookie=cookie, body=change)[0], 400)
        self.assertEqual(self.request(new, cookie=cookie, body=change)[0], 200)
        self.assertEqual((dict(usual, face="cat", size=64), usual), (face(), face(self.bob)))
        before = self.request(old, cookie=cookie)[1]
        self.assertEqual((False, False), (before["face"], key in before["entries"]))
        # From the page, also only a part of it.
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"face": {"color": "ice", "small": False}})[0], 200)
        there = self.request(new, cookie=cookie)[1]
        self.assertEqual({"label": "", "text": '{"face":"cat","color":"ice","small":false,"size":64}'}, there["entries"][key])
        for wrong in ({"face": "dog"}, {"size": 500}, {"size": True}, {"small": 1}, {"more": 1}, "cat", None):
            self.assertEqual(self.request("/api/settings", cookie=cookie, body={"face": wrong})[0], 400, wrong)
        for wrong in ('{"size":64}', '{"face": "cat","color":"neon","small":true,"size":64}', "x", "[]"):
            body = {"base": there["revision"], "changes": {key: {"label": "", "text": wrong}}}
            self.assertEqual(self.request(new, cookie=cookie, body=body)[0], 400, wrong)
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"face": usual})[0], 200)
        self.assertNotIn(key, self.request(new, cookie=cookie)[1]["entries"])

    def test_a_character_goes_both_ways_and_only_its_account_can_see_it(self):
        noir, alice = self.noir, self.alice
        picture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")
        rig = {"format": 1, "name": "Robin", "body": [0, 0, 1024, 1024], "ears": [[10, 10, 5]], "neck": {"pivot": [5, 5], "rows": [1, 9]},
               "friend": {"body": [1, 1, 9, 9], "hip": [1, 1], "neck": [2, 2], "hipRows": [1, 2], "neckRows": [1, 2], "feetRows": [1, 2]}}

        def packed(rig, **parts):
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("character.json", rig if isinstance(rig, str) else json.dumps(rig))
                for name, data in parts.items():
                    z.writestr(name + ".png", data)
            return out.getvalue()

        def send(data, digest=None, cookie=alice):
            return self.sync_request("face/character", cookie, data, {"X-Noir-Sha256": digest or hashlib.sha256(data).hexdigest()})[0]
        self.addCleanup(noir._face_file("alice", "character").unlink, missing_ok=True)
        self.addCleanup(noir._face_file("alice", "picture").unlink, missing_ok=True)
        good = packed(rig, body=picture, friend=picture)
        self.assertEqual({"sha256": ""}, json.loads(self.sync_request("face/character", alice)[1]))
        self.assertEqual(404, self.request("/api/face/character", cookie=alice)[0])
        self.assertEqual("", self.request("/api/settings", cookie=alice)[1]["face"]["character"])
        self.assertEqual(200, send(good))
        self.assertEqual({"sha256": hashlib.sha256(good).hexdigest()}, json.loads(self.sync_request("face/character", alice)[1]))
        self.assertEqual(good, self.sync_request("face/character?file=1", alice)[1])
        status, shown, _ = self.request("/api/face/character", cookie=alice)
        self.assertEqual((200, rig, {"rig", "body", "friend"}), (status, shown["rig"], set(shown)))
        self.assertTrue(shown["body"].startswith("data:image/png;base64,"))
        self.assertTrue(self.request("/api/settings", cookie=alice)[1]["face"]["character"])
        self.assertEqual(0o600, noir._face_file("alice", "character").stat().st_mode & 0o777)
        # Nobody else gets it.
        self.assertEqual(404, self.request("/api/face/character", cookie=self.bob)[0])
        self.assertEqual(401, self.request("/api/face/character")[0])
        # What cannot be shown, or is made to do harm, is refused, and the good one stays.
        wrong = [dict(rig, format=2), dict(rig, name=" "), dict(rig, body=[0, 0, 1e9, 1]), dict(rig, ears="x"), dict(rig, neck={}, friend=None, chest=[4, 3, 2, 1]), [1], "{", "[" * 50000,
                 dict(rig, eyes=[{"lens": [[1, 1]] * 3, "start": [1, 1], "end": [2, 2], "top": 1, "bottom": 2, "lid": ["#000000", "#000000", "url(x)"], "line": "#000000", "lash": "#000000"}]),
                 json.dumps(rig).replace("1024", "NaN"), dict(rig, name="x" * 70000)]
        for one in wrong:
            self.assertEqual(400, send(packed(one, body=picture, friend=picture)), str(one)[:80])
        for data in (b"no zip", packed(rig, body=picture), packed(rig, body=b"<svg onload=alert(1)>", friend=picture), packed(rig, body=picture + bytes(9 * 1024 * 1024), friend=picture), good[:-30]):
            self.assertEqual(400, send(data))
        self.assertEqual(400, send(good, "0" * 64))
        self.assertEqual(200, self.request("/api/face/character", cookie=alice)[0])
        self.assertEqual(200, self.sync_request("face/character?gone=1", alice, b"{}")[0])
        self.assertEqual(404, self.request("/api/face/character", cookie=alice)[0])
        # The page can bring and remove both kinds, too.
        for kind, data in (("picture", picture), ("character", good)):
            address, sent = "/api/face/" + kind, {"file": base64.b64encode(data).decode()}
            for wrong in ({}, {"file": "*"}, {"file": 1}, {"file": base64.b64encode(b"<svg/>").decode()}):
                self.assertEqual(400, self.request(address, cookie=alice, body=wrong)[0], wrong)
            self.assertEqual(401, self.request(address, body=sent)[0])
            self.assertTrue(self.request(address, cookie=alice, body=sent)[1]["version"])
            self.assertEqual(data, self.sync_request("face/%s?file=1" % kind, alice)[1])
            self.assertEqual(404, self.sync_request("face/%s?file=1" % kind, self.bob)[0])
            self.assertEqual("", self.request(address, cookie=alice, body={"file": ""})[1]["version"])
            self.assertEqual(404, self.request(address, cookie=alice)[0])
        self.assertEqual([404, 404], [self.request("/api/face/..%2Fx", cookie=alice)[0], self.sync_request("face/x", alice)[0]])

    def test_what_does_not_sync_is_the_same_list_on_both_sides(self):
        alice, page = self.alice, lambda who=self.alice: self.request("/api/settings", cookie=who)[1]["sync_off"]
        self.addCleanup(self.noir.set_setting, "sync_off", "", "alice")
        self.assertEqual({"off": []}, json.loads(self.sync_request("parts", alice)[1]))
        answer = json.loads(self.sync_request("parts", alice, json.dumps({"off": ["tasks", "chats", "something new"]}))[1])
        self.assertEqual(({"off": ["chats", "tasks"]}, ["chats", "tasks"], []), (answer, page(), page(self.bob)))
        self.assertEqual(200, self.request("/api/settings", cookie=alice, body={"sync_off": ["face"]})[0])
        self.assertEqual({"off": ["face"]}, json.loads(self.sync_request("parts", alice)[1]))
        for wrong in ("face", [1], None):
            self.assertEqual(400, self.request("/api/settings", cookie=alice, body={"sync_off": wrong})[0])
            self.assertEqual(400, self.sync_request("parts", alice, json.dumps({"off": wrong}))[0])

    def test_encrypted_app_backups_arrive_in_pieces_and_stay_private(self):
        noir, name = self.noir, "NOIR_backup_2026-12-0%d_03-00-00.noir"
        data = b"NOIRENC1" + bytes(range(256)) * 1000
        where = "folder=Pixel%%20a1b2&name=%s"

        def send(at, piece, day=1, size=len(data), keep=2, cookie=self.alice, digest=None):
            status, body, _ = self.sync_request("backups/piece?" + where % (name % day) + "&size=%d&at=%d&keep=%d" % (size, at, keep), cookie, piece,
                                                {"X-Noir-Sha256": digest or hashlib.sha256(piece).hexdigest()})
            return status, json.loads(body)

        def there(cookie=self.alice):
            return json.loads(self.sync_request("backups", cookie)[1])["items"]
        self.assertEqual((200, {"have": 0, "done": False}), send(0, b""))
        self.assertEqual(422, send(0, b"PK" + data[2:])[0])
        self.assertEqual(400, send(0, data[:1000], digest="0" * 64)[0])
        self.assertEqual((200, {"have": 1000, "done": False}), send(0, data[:1000]))
        self.assertEqual([], there(), "half a backup is none")
        # The connection broke: the phone asks, and goes on where it was. A piece that is there already is not stored twice.
        self.assertEqual({"have": 1000, "done": False}, send(0, b"")[1])
        self.assertEqual({"have": 1000, "done": False}, send(0, data[:1000])[1])
        self.assertEqual(400, send(1000, data[1000:] + b"more")[0])
        self.assertEqual({"have": len(data), "done": True}, send(1000, data[1000:])[1])
        self.assertEqual({"have": len(data), "done": True}, send(0, b"")[1])
        self.assertEqual([("Pixel a1b2", name % 1, len(data))], [(i["folder"], i["name"], i["size"]) for i in there()])
        status, back, _ = self.sync_request("backups/file?" + where % (name % 1) + "&from=1000", self.alice)
        self.assertEqual((200, data[1000:]), (status, back))
        # Other accounts see nothing of it, and no name leads anywhere else.
        self.assertEqual([], there(self.bob))
        self.assertEqual(404, self.sync_request("backups/file?" + where % (name % 1), self.bob)[0])
        for bad in ("folder=..&name=" + name % 1, "folder=a/b&name=" + name % 1, "folder=a&name=../users.db", "folder=a&name=" + name % 1 + ".part", "folder=.&name=x"):
            self.assertEqual(400, self.sync_request("backups/file?" + bad, self.alice)[0], bad)
        # The phone says how many it wants to keep.
        send(0, data, 2)
        send(0, data, 3)
        self.assertEqual([name % 3, name % 2], [i["name"] for i in there()])
        # The page
        self.assertEqual(401, self.request("/api/phone-backups")[0])
        self.assertEqual(2, len(self.request("/api/phone-backups", cookie=self.alice)[1]["items"]))
        self.assertEqual(403, self.request("/api/phone-backups/limit", cookie=self.alice, body={"gb": 5})[0])
        self.assertEqual(404, self.request("/api/phone-backups/delete", cookie=self.bob, body={"folder": "Pixel a1b2", "name": name % 3})[0])
        self.assertEqual(1, len(self.request("/api/phone-backups/delete", cookie=self.alice, body={"folder": "Pixel a1b2", "name": name % 3})[1]["items"]))
        with patch.object(noir, "_pb_limit", lambda: len(data) + 5):
            self.assertEqual(507, send(0, data, 4)[0])
        with patch.object(noir, "_pb_limit", lambda: 0):
            self.assertEqual(403, send(0, data, 4)[0])
        with patch.object(noir.shutil, "disk_usage", lambda p: type("Disk", (), {"free": 1024})):
            self.assertEqual(507, send(0, data, 4)[0])
        self.assertEqual(200, self.request("/api/phone-backups/limit", cookie=self.login("owner"), body={"gb": 5})[0])
        self.assertEqual(5 * 1024 ** 3, noir._pb_limit())

    def test_agora_sqlite_snapshot_import(self):
        for mode in ("DELETE", "WAL"):  # Room uses WAL on Android, and a checkpoint keeps the flag.
            with self.subTest(mode), tempfile.TemporaryDirectory() as folder:
                path = Path(folder) / "room.db"
                db = sqlite3.connect(path)
                db.execute("PRAGMA journal_mode=" + mode)
                db.executescript("""
                    CREATE TABLE conversations (id TEXT, title TEXT, selectedBranchesJson TEXT);
                    CREATE TABLE messages (id TEXT, conversationId TEXT, parentId TEXT, text TEXT,
                                           thoughts TEXT, participant TEXT, status TEXT, timestamp INTEGER,
                                           toolCallJson TEXT, attachmentMeta TEXT, runSequence INTEGER);
                    INSERT INTO conversations VALUES ('room', 'Room fixture', NULL);
                    INSERT INTO messages VALUES ('first', 'room', NULL, 'Local chat', NULL, 'USER',
                                                 'SUCCESS', 1000, NULL, NULL, 0);
                """)
                db.close()
                payload = path.read_bytes()
                self.assertEqual(payload[18], 2 if mode == "WAL" else 1)
                status, result = self.import_bytes(payload)
                self.assertEqual(status, 200, result)
                self.assertEqual((result["format"], result["messages"]), ("agora-sqlite", 1))

    def conversation_archive(self, cid, messages, media=None, **fields):
        entry = "conv/items/" + cid.encode().hex() + ".json"
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("manifest.json", '{"agora_export_version":6,"categories":["conversations"]}')
            archive.writestr("conv/index.json", json.dumps({"conversations": [{"id": cid, "entry": entry}]}))
            archive.writestr(entry, json.dumps({
                "conversations": [dict({"id": cid, "title": "Fixture"}, **fields)], "runs": [], "loops": [],
                "messages": [dict(message, conversationId=cid) for message in messages],
            }, separators=(",", ":")))
            for name, data in (media or {}).items():
                archive.writestr(name, data)
        return buffer.getvalue(), entry

    def web_text(self, cid):
        rows = self.request("/api/conversations/" + cid + "/messages", cookie=self.alice)[1]
        return [row["content"] for row in rows]

    def test_queued_and_mid_run_user_messages_stay_visible(self):
        cid = "mobile-guidance"
        rows = [("ask", "USER", "Plan a trip", 0), ("queued", "USER", "Keep it cheap", 1),
                ("reply", "MODEL", "Working", 2), ("tool_call", "MODEL", "", 3),
                ("result_call", "USER", "tool output", 4), ("steer", "USER", "By train", 5),
                ("final", "MODEL", "Done", 6)]
        messages = [{"id": key, "participant": who, "text": text, "timestamp": 1000 + i, "runId": "run",
                     "runSequence": i, "parentId": rows[i - 1][0] if i else None}
                    for i, (key, who, text, _) in enumerate(rows)]
        payload, _ = self.conversation_archive(cid, messages)
        self.assertEqual(self.archive(cid, self.alice, payload)[0], 200)
        shown = self.web_text(cid)
        self.assertEqual([t for t in shown if t], ["Plan a trip", "Keep it cheap", "Working", "By train", "Done"])
        # v4 archives do not mark protocol rows, so the older rule still applies to them.
        row = {"id": "echo", "runSequence": 3}
        self.assertTrue(self.noir._agora_fidelity(row, "user")[0])
        self.assertFalse(self.noir._agora_fidelity(row, "user", 6)[0])

    def test_fast_phone_clock_keeps_web_replies_last(self):
        cid = "mobile-clock"
        ahead = int((time.time() + 3600) * 1000)
        payload, entry = self.conversation_archive(cid, [
            {"id": "ask", "participant": "USER", "text": "Question", "timestamp": ahead},
            {"id": "reply", "participant": "MODEL", "text": "Answer", "timestamp": ahead + 1, "parentId": "ask"}])
        self.assertEqual(self.archive(cid, self.alice, payload)[0], 200)
        with sqlite3.connect(self.noir.DB_PATH) as db:
            for key, role in (("clock-q", "user"), ("clock-a", "assistant")):
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)",
                           (key, cid, role, key, time.time()))
        expected = ["Question", "Answer", "clock-q", "clock-a"]
        self.assertEqual(self.web_text(cid), expected)
        status, merged = self.archive(cid, self.alice)
        self.assertEqual(status, 200, merged[:256])
        with zipfile.ZipFile(io.BytesIO(merged)) as archive:
            graph = json.loads(archive.read(entry))
        visible = self.noir._agora_visible_history(graph["conversations"][0], graph["messages"])
        self.assertEqual([m["text"] for m in visible], expected)

    def test_relayed_clients_cannot_choose_their_rate_limit_bucket(self):
        def attempt(server, client_type, address, **options):
            client = client_type("127.0.0.1", server.server_port, timeout=5, **options)
            try:
                client.request("POST", "/api/login", json.dumps({"username": "nobody", "password": "x"}),
                               {"Content-Type": "application/json", "X-Forwarded-For": address})
                response = client.getresponse()
                response.read()
                return response.status
            finally:
                client.close()

        buckets = []
        def record(bucket, *_args, **_kwargs):
            buckets.append(bucket)
            return False
        with patch.object(self.noir, "_rate_allow", side_effect=record):
            for address in ("203.0.113.1", "203.0.113.2"):
                self.assertEqual(attempt(self.server, http.client.HTTPSConnection, address, context=self.trust), 429)
            # A plain HTTP connection from loopback is still a local reverse proxy.
            with self.noir._BoundedHTTPServer(("127.0.0.1", 0), self.noir.MaraHandler) as plain:
                threading.Thread(target=plain.serve_forever, daemon=True).start()
                try:
                    self.assertEqual(attempt(plain, http.client.HTTPConnection, "203.0.113.3"), 429)
                finally:
                    plain.shutdown()
        self.assertEqual(buckets, ["login|127.0.0.1", "login|127.0.0.1", "login|203.0.113.3"])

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
        self.assertTrue(listing["agent"])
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

    def test_proxy_on_this_machine_needs_permission_and_https(self):
        noir = self.noir
        allowed = {"X-Forwarded-Proto": "https", "X-Forwarded-For": "192.0.2.7"}

        def ask(headers, path="conversations", cookie=self.alice):
            client = http.client.HTTPConnection("127.0.0.1", plain.server_port, timeout=5)
            try:
                client.putrequest("GET", "/api/mobile-sync/v1/" + path)
                for name, value in [("Cookie", cookie), *headers]:
                    client.putheader(name, value)
                client.endheaders()
                response = client.getresponse()
                return response.status, json.loads(response.read())
            finally:
                client.close()

        def permit(allow, cookie):
            return self.request("/api/tls", cookie=cookie, body={"action": "app-proxy", "allow": allow})[0]

        owner = self.login("owner")
        self.addCleanup(noir.set_setting, "mobile_sync_proxy", "", noir.DAEMON_OWNER)
        with noir._BoundedHTTPServer(("127.0.0.1", 0), noir.MaraHandler) as plain, \
                patch.object(noir, "TLS_SERVED", False):
            threading.Thread(target=plain.serve_forever, daemon=True).start()
            try:
                self.assertEqual(ask(allowed.items())[0], 426)
                self.assertEqual(permit(True, self.alice), 403)
                self.assertEqual(ask(allowed.items())[0], 426)

                # Every account decides for itself, and only for itself.
                def own(allow, cookie):
                    return self.request("/api/tls/app", cookie=cookie, body={"allow": allow})[0]
                self.assertFalse(self.request("/api/tls/app", cookie=self.alice)[1]["ready"])
                self.assertEqual(own(True, None), 401)
                self.assertEqual(own("yes", self.alice), 400)
                self.assertEqual(own(True, self.alice), 200)
                card = self.request("/api/tls/app", cookie=self.alice)[1]
                self.assertEqual((card["ready"], card["everyone"]), (True, False))
                self.assertEqual(ask(allowed.items())[0], 200)
                self.assertEqual(ask([])[0], 426)
                status, body = ask(allowed.items(), cookie=self.bob)
                self.assertEqual((status, "your account" in body["error"]), (426, True))
                self.assertEqual(ask(allowed.items(), path="secrets", cookie=self.bob)[0], 426)
                self.assertEqual(own(False, self.alice), 200)
                self.assertEqual(ask(allowed.items())[0], 426)

                self.assertEqual(permit("yes", owner), 400)
                self.assertEqual(permit(True, owner), 200)
                self.assertTrue(self.request("/api/tls", cookie=owner)[1]["app_proxy"])
                card = self.request("/api/tls/app", cookie=self.alice)[1]
                self.assertEqual((card["ready"], card["proxy"], card["fingerprint"]), (True, True, None))
                self.assertEqual(card["drop"], "")
                self.assertEqual(self.request("/alice/api/tls/app", cookie=self.alice)[1]["drop"], "/alice/")
                status, body = ask(allowed.items())
                self.assertEqual((status, "items" in body), (200, True))
                self.assertEqual(ask(allowed.items(), path="transport", cookie="none=1"),
                                 (200, {"transport": "proxy-tls"}))
                self.assertEqual(ask(allowed.items(), cookie="none=1")[0], 401)
                for refused in ([], [("X-Forwarded-Proto", "https")], [("X-Forwarded-For", "192.0.2.7")],
                                [("X-Forwarded-For", "192.0.2.7"), ("X-Forwarded-Proto", "http")],
                                [("X-Forwarded-For", "192.0.2.7"), ("X-Forwarded-Proto", "https, http")],
                                [*allowed.items(), ("X-Forwarded-Proto", "http")]):
                    self.assertEqual(ask(refused)[0], 426, refused)
                get = noir._mobile_sync_from_proxy
                fake = type("Request", (), {"client_address": ("192.0.2.9", 1), "headers": http.client.HTTPMessage()})()
                for name, value in allowed.items():
                    fake.headers[name] = value
                self.assertFalse(get(fake))
                fake.client_address = ("127.0.0.1", 1)
                self.assertTrue(get(fake))
                with patch.object(noir, "TLS_SERVED", True):
                    self.assertFalse(get(fake))
                self.assertEqual(permit(False, owner), 200)
                self.assertEqual(ask(allowed.items())[0], 426)
            finally:
                plain.shutdown()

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
                    self.assertIn("through a proxy", response.read().decode())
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
