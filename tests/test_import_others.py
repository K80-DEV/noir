"""Chats from other apps: Kai 9000, Kate (Alexandria) and Claude."""
import base64
import contextlib
import http.client
import json
import pathlib
import sqlite3
import unittest
from unittest.mock import patch

import test_mobile_sync

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==")


def message(mid, role, content, **more):
    return {"id": mid, "role": role, "content": content, **more}


def kai():
    return {
        "version": 1,
        "soul_text": "You are Kai.",
        "agent_memories": [{"key": "tea", "content": "Likes green tea", "createdAt": 1, "updatedAt": 2}],
        "scheduled_tasks": [{"id": "t", "prompt": "p"}],
        "configured_services": [{"instanceId": "openai", "serviceId": "openai"}],
        "instance_settings": [{"instanceId": "openai", "api_key": "sk-private"}],
        "conversations": [{
            "id": "c1", "createdAt": 1700000000000, "updatedAt": 1700000100000, "title": "Kai's  first",
            "messages": [
                message("m1", "user", "Look", attachments=[
                    {"data": base64.b64encode(PNG).decode(), "mimeType": "image/png", "fileName": "../../a b.png"},
                    {"data": "%%%", "mimeType": "image/png"}]),
                message("m2", "assistant", "I should search", isThinking=True, reasoningContent="I should search"),
                message("m3", "tool", "tool output"),
                message("m4", "assistant", "A dot", reasoningContent="One pixel"),
                message("m5", "user", "Old file", data=base64.b64encode(b"hello").decode(), mimeType="text/plain"),
            ]}, {"id": "empty", "createdAt": 1, "updatedAt": 1, "messages": []}, "broken"],
    }


def kate():
    """The sample that came with the format."""
    return json.loads(pathlib.Path(__file__).with_name("kate_export.json").read_text("utf-8"))


class ImportOthersTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def send(self, data, **more):
        text = base64.b64encode(json.dumps(data).encode()).decode()
        return self.request("/api/import", cookie=more.pop("cookie", self.alice), body={"data": text, **more})[:2]

    def added(self, data):
        said = self.send(data)[1]
        return said["conversations"], said["messages"]

    def rows(self, query, *args):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            return db.execute(query, args).fetchall()

    def chat(self, title):
        return self.rows("SELECT id, user_id, created_at, updated_at FROM conversations WHERE title=?", title)

    def tearDown(self):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            for table in ("messages", "attachments"):
                db.execute("DELETE FROM %s WHERE conv_id IN (SELECT id FROM conversations WHERE title IN "
                           "('Kai''s first','From Claude','Garden planning','Example sketch'))" % table)
            db.execute("DELETE FROM conversations WHERE title IN ('Kai''s first','From Claude','Garden planning','Example sketch')")
            db.commit()

    def test_kai_chats_with_files_and_thoughts(self):
        status, said = self.send(kai())
        self.assertEqual((200, "kai", 1, 3, 2), (status, said["format"], said["conversations"], said["messages"], said["attachments"]))
        self.assertEqual(["scheduled tasks", "model services and keys", "memories", "system prompt"], said["left_out"])
        self.assertNotIn("sk-private", json.dumps(said))
        (cid, owner, created, updated), = self.chat("Kai's first")
        self.assertEqual((1700000000, 1700000100), (created, updated))
        found = self.rows("SELECT role, content, reasoning, attachments, ts FROM messages WHERE conv_id=? ORDER BY ts", cid)
        self.assertEqual(["user", "assistant", "user"], [x[0] for x in found])
        self.assertIn("1 file(s) could not be read", found[0][1])
        self.assertEqual(("A dot", "I should search\n\nOne pixel"), found[1][1:3])
        picture, = json.loads(found[0][3])
        self.assertEqual(("a b.png", "image/png", "image"), (picture["name"], picture["mime"], picture["kind"]))
        self.assertEqual(PNG, self.noir._att_path(cid, picture["stored_name"]).read_bytes())
        old, = json.loads(found[2][3])
        self.assertEqual(("file.txt", b"hello"), (old["name"], self.noir._att_path(cid, old["stored_name"]).read_bytes()))

    def test_a_second_kai_import_adds_only_what_is_new(self):
        data = kai()
        self.assertEqual(3, self.send(data)[1]["messages"])
        self.assertEqual((0, 0), self.added(data))
        data["conversations"][0]["messages"] = data["conversations"][0]["messages"][3:] + [message("m6", "assistant", "New")]
        self.assertEqual((1, 1), self.added(data))
        (cid, *_), = self.chat("Kai's first")
        self.assertEqual(["A dot", "Old file", "New"], [x[0] for x in self.rows(
            "SELECT content FROM messages WHERE conv_id=? ORDER BY ts", cid)][1:])

    def test_a_full_quota_leaves_nothing_behind(self):
        before = set(self.noir.UPLOADS_DIR.rglob("*.*"))
        with patch.object(self.noir, "USER_UPLOAD_QUOTA", len(PNG) + 1):
            self.assertEqual(507, self.send(kai())[0])
        self.assertEqual([], self.chat("Kai's first"))
        self.assertEqual(before, set(self.noir.UPLOADS_DIR.rglob("*.*")))

    def test_only_the_owner_takes_over_memories_and_the_prompt(self):
        self.assertEqual(403, self.send(kai(), restore_identity=True)[0])
        noir, stats = self.noir, {"memories": 0}
        prompt = noir.SYSTEM_PROMPT_PATH
        before = prompt.read_bytes() if prompt.exists() else None
        folder = noir._user_memory_dir(noir.DAEMON_OWNER)
        try:
            self.assertTrue(noir._import_kai_identity(kai(), noir.DAEMON_OWNER, stats))
            self.assertIn("## tea\n\nLikes green tea", (folder / "kai-memories.md").read_text())
            self.assertEqual((1, "You are Kai.\n"), (stats["memories"], prompt.read_text()))
            many = {"agent_memories": [{"key": str(i), "content": "x" * 100000} for i in range(6)]}
            noir._import_kai_identity(many, noir.DAEMON_OWNER, stats)
            files = sorted(folder.glob("kai-memories*.md"))
            self.assertEqual(3, len(files))
            self.assertTrue(all(x.stat().st_size <= noir.MEMORY_FILE_CAP for x in files))
        finally:
            for path in folder.glob("kai-memories*.md"):
                path.unlink()
            prompt.write_bytes(before) if before is not None else prompt.unlink()
            for path in prompt.parent.glob("system_prompt.md.bak-kai-*"):
                path.unlink()
            noir.reload_identity()

    def test_kate_chats_keep_their_times_and_order(self):
        data = kate()
        data["conversations"][0]["messages"].reverse()
        status, said = self.send(data)
        self.assertEqual((200, "kate", 2, 5, 0), (status, said["format"], said["conversations"], said["messages"], said["attachments"]))
        self.assertEqual(["memories"], said["left_out"])
        (cid, owner, created, updated), = self.chat("Garden planning")
        self.assertEqual((1768471200, 1768471320), (created, updated))
        found = self.rows("SELECT role, content, ts FROM messages WHERE conv_id=? ORDER BY ts", cid)
        self.assertEqual(["user", "assistant", "user"], [x[0] for x in found])
        self.assertEqual([1768471200, 1768471260, 1768471320], [x[2] for x in found])
        self.assertEqual("Thanks! \U0001f331", found[2][1])
        (cid, *_), = self.chat("Example sketch")
        first = self.rows("SELECT content, attachments FROM messages WHERE conv_id=? ORDER BY ts", cid)[0]
        self.assertEqual(("Here is a fictional reference image.\n\n[import note: not in the export: example-image.png]", None), first)

    def test_a_second_kate_import_adds_only_what_is_new(self):
        data = kate()
        self.assertEqual((2, 5), self.added(data))
        self.assertEqual((0, 0), self.added(data))
        data["conversations"][0]["messages"].append({"id": "n", "sequence": 4, "role": "user", "text": "Look", "attachments": [
            {"media_type": "image/png", "display_name": "../a.png", "included": True, "data": base64.b64encode(PNG).decode()}]})
        self.assertEqual((1, 1), self.added(data))
        (cid, *_), = self.chat("Garden planning")
        picture, = json.loads(self.rows("SELECT attachments FROM messages WHERE conv_id=? ORDER BY ts DESC", cid)[0][0])
        self.assertEqual(("a.png", "image"), (picture["name"], picture["kind"]))

    def test_kate_notes_and_past_tasks_become_a_memory_file(self):
        noir, stats = self.noir, {"memories": 0}
        folder = noir._user_memory_dir(noir.DAEMON_OWNER)
        prompt = noir.SYSTEM_PROMPT_PATH
        before = prompt.read_bytes() if prompt.exists() else None
        try:
            self.assertTrue(noir._import_kai_identity(noir._kate_to_kai(kate()), noir.DAEMON_OWNER, stats, "Kate"))
            text = (folder / "kate-memories.md").read_text()
            self.assertTrue(text.startswith("# Memories from Kate\n\n## Note\n\nExample preference: short bulleted checklists."), text)
            self.assertIn("Nothing here is still to be done.\n\n- Make basil repotting checklist (completed, 2026-01-15)", text)
            self.assertEqual(before, prompt.read_bytes() if prompt.exists() else None)
        finally:
            (folder / "kate-memories.md").unlink(missing_ok=True)
            noir.reload_identity()

    def test_damaged_and_unknown_kate_exports_do_no_harm(self):
        self.assertEqual(400, self.send({**kate(), "schema_version": 2})[0])
        self.assertEqual(400, self.send({**kate(), "schema_version": True})[0])
        odd = {"format": "assistant-portable-export", "schema_version": 1, "memory_notes": 7, "historical_tasks": [1, {}],
               "conversations": [3, {"id": "x"}, {"id": "y", "messages": [4, {"id": [1], "role": "tool", "text": "t"}, {"role": "user", "text": "no id"},
                                                                          {"id": "z", "role": "user", "text": 5, "sequence": "a", "created_at": {}}]}]}
        self.assertEqual((200, 0), (lambda s, d: (s, d["messages"]))(*self.send(odd)))

    def test_a_large_kai_export_can_be_streamed(self):
        body = json.dumps(kai()).encode()
        status, said = self.raw(body)
        self.assertEqual((200, "kai", 3), (status, said["format"], said["messages"]))
        self.assertEqual(400, self.raw(b"no archive at all")[0])

    def raw(self, body):
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=5, context=self.trust)
        try:
            client.request("POST", "/api/import", body, {
                "Cookie": self.alice, "X-Noir-Raw": "1", "Content-Type": "application/octet-stream"})
            answer = client.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            client.close()

    def test_claude_chats_keep_what_the_user_wrote(self):
        status, said = self.send([{"uuid": "u", "name": "From Claude", "chat_messages": [
            {"uuid": "1", "sender": "human", "text": "Hi", "created_at": "2025-01-01T10:00:00Z"},
            {"uuid": "2", "sender": "assistant", "text": "Hello", "created_at": "2025-01-01T10:00:01Z"}]}])
        self.assertEqual((200, "claude", 2), (status, said["format"], said["messages"]))
        (cid, *_), = self.chat("From Claude")
        self.assertEqual([("user", "Hi"), ("assistant", "Hello")],
                         self.rows("SELECT role, content FROM messages WHERE conv_id=? ORDER BY ts", cid))


if __name__ == "__main__":
    unittest.main()
