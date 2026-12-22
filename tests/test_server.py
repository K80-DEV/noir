"""Checks for backups, command approval and the chat list, with NOIR's real server and schema."""
import contextlib
import http.client
import io
import json
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch

import test_mobile_sync

PASSWORD = "a long backup password"


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = test_mobile_sync.MobileSyncTest
        cls.addClassCleanup(cls.base.doClassCleanups)
        cls.base.setUpClass()
        cls.noir = cls.base.noir
        cls.owner = cls.base.login("owner")

    def send(self, method, path, body=None, headers=None, cookie=None):
        client = http.client.HTTPSConnection("127.0.0.1", self.base.server.server_port, timeout=60,
                                             context=self.base.trust)
        with contextlib.closing(client):
            client.request(method, path, body=body, headers=dict(headers or {}, Cookie=cookie or self.owner))
            response = client.getresponse()
            return response.status, response.read()

    def add_chat(self, cid, title="Chat", user="owner", when=0, **message):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("INSERT INTO conversations(id, title, created_at, updated_at, user_id) VALUES(?,?,?,?,?)",
                       (cid, title, when, when, user))
            row = dict({"id": cid + "-m", "conv_id": cid, "role": "user", "content": "hello", "ts": when}, **message)
            db.execute("INSERT INTO messages(%s) VALUES(%s)" % (",".join(row), ",".join("?" * len(row))),
                       tuple(row.values()))

    # --- backups -------------------------------------------------------------
    def fill(self):
        """One chat, sync data and a file in every tree. The upload is above the old limit per file."""
        noir = self.noir
        self.add_chat("backup-%d" % time.time_ns(), "Before the backup")
        noir._mobile_pieces_db().close()
        files = {noir.UPLOADS_DIR / "c" / "big.bin": bytes(range(256)) * 160_000,
                 noir.UPLOADS_DIR / "c" / ("long name " * 12 + "é.txt"): b"",
                 noir.IDENTITY / "memory" / "owner.md": b"remember", noir.SECRETS / "one": b"secret",
                 noir.AVATAR_DIR / "owner.png": b"face"}
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return files

    def export(self, **options):
        out = io.BytesIO()
        return out, self.noir.f22_export(out, PASSWORD, **options)

    def test_backup_restores_everything(self):
        noir, files = self.noir, self.fill()
        with contextlib.closing(noir._mobile_pieces_db()) as pieces, pieces:
            pieces.execute("INSERT OR REPLACE INTO pieces VALUES('owner','kept',1,'x')")
        out, stats = self.export()
        self.assertEqual((stats["files_skipped"], stats["bytes"]), (0, len(out.getvalue())))
        self.assertNotIn(b"remember", out.getvalue())
        backup = noir.BASE / "copy.noirbackup"
        backup.write_bytes(out.getvalue())
        for path in files:
            path.write_bytes(b"changed")
        (noir.UPLOADS_DIR / "new").write_bytes(b"made later")
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db, db:
            db.execute("DELETE FROM conversations")
        with contextlib.closing(noir._mobile_pieces_db()) as pieces, pieces:
            pieces.execute("DELETE FROM pieces")
        # What a crash leaves behind must not be replayed into the restored database.
        journal = noir.STATE / "conversations.db-journal"
        journal.write_bytes(b"left by a crash")
        result = noir.f22_apply(str(backup), PASSWORD)
        self.assertFalse(journal.exists())
        self.assertGreater(result["conversations"], 0)
        for path, data in files.items():
            self.assertEqual(path.read_bytes(), data, path)
        self.assertFalse((noir.UPLOADS_DIR / "new").exists())
        with contextlib.closing(noir._mobile_pieces_db()) as pieces:
            self.assertEqual(pieces.execute("SELECT data FROM pieces WHERE hash='kept'").fetchone(), ("x",))
        self.assertEqual(list(noir.STATE.glob("*.f22tmp")) + list(noir.BASE.glob("restore-stage-*")), [])

    def test_damaged_backups_change_nothing(self):
        noir, files = self.noir, self.fill()
        data = self.export()[0].getvalue()
        frame = noir.F22_FRAME + 16
        start = data.index(b"\n", len(noir.F22_MAGIC)) + 1
        broken = {"cut": data[:-1], "cut at a frame": data[:start + 3 * frame], "one byte": data[:-50] + bytes([data[-50] ^ 1]) + data[-49:],
                  "swapped": data[:start] + data[start + frame:start + 2 * frame] + data[start:start + frame]
                  + data[start + 2 * frame:], "longer": data + b"x", "header": data.replace(b'"iter"', b'"itex"', 1),
                  "empty": b"", "other": b"PK\3\4 something else"}
        path = noir.BASE / "broken.noirbackup"
        for name, content in broken.items():
            path.write_bytes(content)
            with self.subTest(name), self.assertRaises(ValueError):
                noir.f22_apply(str(path), PASSWORD)
        with self.assertRaisesRegex(ValueError, "wrong password"):
            noir.f22_scan(io.BytesIO(data), "not the right password")
        self.assertTrue(all(p.read_bytes() == d for p, d in files.items()))
        self.assertEqual(list(noir.STATE.glob("*.f22tmp")) + list(noir.BASE.glob("restore-stage-*")), [])

    def test_backup_over_https(self):
        noir = self.noir
        self.fill()
        ask = json.dumps({"password": PASSWORD, "include_uploads": True, "ticket": True})
        self.assertEqual(self.send("POST", "/api/backup/export", ask, cookie=self.base.alice)[0], 403)
        status, reply = self.send("POST", "/api/backup/export", ask)
        self.assertEqual(status, 200, reply)
        link = "/api/backup/download?ticket=" + json.loads(reply)["ticket"]
        status, data = self.send("GET", link)
        self.assertEqual((status, data[:8]), (200, noir.F22_MAGIC))
        self.assertEqual(self.send("GET", link)[0], 410)

        def upload(path, password, content, **headers):
            body = len(password).to_bytes(4, "big") + password.encode() + content
            status, reply = self.send("POST", path, body, {"Content-Type": "application/octet-stream", **headers})
            return status, json.loads(reply)
        start = data[:2 * 1024 * 1024]
        self.assertEqual(upload("/api/backup/verify?start=1", PASSWORD, start)[0], 200)
        self.assertEqual(upload("/api/backup/verify?start=1", "wrong", start)[0], 400)
        self.assertEqual(upload("/api/backup/verify", PASSWORD, data)[0], 200)
        self.assertEqual(upload("/api/backup/verify", PASSWORD, data[:-9])[0], 400)
        self.assertEqual(upload("/api/backup/import", PASSWORD, b"")[0], 400)
        staged = noir.STAGE_DIR / "staged.cbk.json"
        self.assertFalse(staged.exists())
        status, reply = upload("/api/backup/import", PASSWORD, data, **{"X-Noir-Confirm": "REPLACE"})
        self.assertEqual((status, reply.get("staged")), (200, True), reply)
        self.assertEqual(staged.read_bytes(), data)

    # --- command approval ----------------------------------------------------
    def gate(self, conv, turn=None, name="execute_shell", args=None, decide=None, user="owner", cancel=None):
        """Run the gate and answer as [decide] does. Returns the refusal and the request."""
        seen, result = [], []
        turn = {} if turn is None else turn
        worker = threading.Thread(target=lambda: result.append(self.noir._command_gate(
            name, args or {"command": "id"}, user, conv, turn, cancel, lambda kind, data: seen.append(data))))
        worker.start()
        while worker.is_alive() and not seen:
            time.sleep(0.01)
        if seen and decide:
            decide(seen[0]["approval"])
        worker.join(10)
        self.assertFalse(worker.is_alive())
        return result[0], seen

    def decide(self, action, cookie=None):
        return lambda item: self.assertEqual(self.send(
            "POST", "/api/cmd-approvals", json.dumps({"id": item["id"], "action": action}), cookie=cookie)[0], 200)

    def test_commands_ask_only_after_outside_content(self):
        call = json.dumps([{"name": "web_fetch", "arguments": "{}", "result": "text"}])
        self.add_chat("gate-clean")
        self.add_chat("gate-web", tool_calls=call)
        self.add_chat("gate-file", attachments='[{"id":"1"}]')
        self.add_chat("gate-curl", tool_calls=json.dumps(
            [{"name": "execute_shell", "arguments": '{"command":"curl example.com"}'}]))
        self.assertEqual(self.gate("gate-clean"), (None, []))
        for conv in ("gate-web", "gate-file", "gate-curl"):
            refusal, seen = self.gate(conv, decide=self.decide("approve"))
            self.assertIsNone(refusal)
            self.assertIn("command: id", seen[0]["approval"]["preview"])
        for name in ("write_file", "edit_file", "create_task", "create_skill_file", "edit_skill_file"):
            self.assertIn("denied", self.gate("gate-web", name=name, decide=self.decide("deny"))[0])
        self.assertEqual(self.gate("gate-web", name="web_search"), (None, []))
        # Read during this turn, so not saved yet.
        self.assertIn("denied", self.gate("gate-clean", {"outside": True}, decide=self.decide("deny"))[0])
        with patch.object(self.noir, "SHELL_APPROVAL", "always"):
            self.assertIn("denied", self.gate("gate-clean", decide=self.decide("deny"))[0])
        with patch.object(self.noir, "SHELL_APPROVAL", "off"):
            self.assertEqual(self.gate("gate-web"), (None, []))
        self.assertEqual(self.noir._APPROVALS, {})

    def test_refused_commands_do_not_ask_again(self):
        self.add_chat("gate-again", attachments='[{"id":"1"}]')
        turn = {}
        self.gate("gate-again", turn, decide=self.decide("deny"))
        refusal, seen = self.gate("gate-again", turn)
        self.assertTrue(refusal and not seen)
        with patch.object(self.noir, "APPROVAL_TTL", 0.5):
            self.assertIn("in time", self.gate("gate-again")[0])
        cancel = threading.Event()
        self.assertIsNotNone(self.gate("gate-again", decide=lambda item: cancel.set(), cancel=cancel)[0])

    def test_only_the_right_person_can_approve(self):
        self.noir.registry_create_user("adam", "fixture-password", "Adam", "NOIR", "adam", role="admin", status="active")
        adam = self.base.login("adam")
        self.add_chat("gate-who", attachments='[{"id":"1"}]')

        def answer(item):
            body = json.dumps({"id": item["id"], "action": "approve"})
            self.assertEqual(self.send("POST", "/api/cmd-approvals", body, cookie=self.base.alice)[0], 403)
            self.assertEqual(self.send("POST", "/api/cmd-approvals", body, cookie=adam)[0], 409)
            self.assertEqual(json.loads(self.send("GET", "/api/cmd-approvals", cookie=adam)[1]), {"approvals": []})
            waiting = json.loads(self.send("GET", "/api/cmd-approvals")[1])["approvals"]
            self.assertEqual([(w["id"], w["conv"]) for w in waiting], [(item["id"], "gate-who")])
            self.decide("deny")(item)
        self.gate("gate-who", decide=answer)
        self.assertIsNone(self.gate("gate-who", user="adam", decide=self.decide("approve", adam))[0])
        disguised = self.gate("gate-who", args={"command": "a\u202eb"}, decide=self.decide("deny"))[1]
        self.assertIn("a\\u202eb", disguised[0]["approval"]["preview"])

    # --- chat list -----------------------------------------------------------
    def test_every_chat_can_be_listed_and_found(self):
        for number in range(130):
            self.add_chat("list-%d" % number, "Größe %d" % number, user="bob", when=number)
        self.add_chat("list-other", "GRÖSSE of someone else", user="alice")

        def titles(query):
            return [c["title"] for c in json.loads(self.send("GET", "/api/conversations" + query, cookie=self.base.bob)[1])]
        self.assertEqual(len(titles("")), 100)
        self.assertEqual(len(titles("?limit=500")), 130)
        self.assertEqual(titles("?limit=2&offset=128"), ["Größe 1", "Größe 0"])
        self.assertEqual(titles("?q=gr%C3%96%C3%9Fe%203"), ["Größe %d" % n for n in (*range(39, 29, -1), 3)])
        self.assertEqual(titles("?q=%25"), [])


if __name__ == "__main__":
    unittest.main()
