"""The assistant's chats: their own list, their own search, moving them, and deleting old ones."""
import time
import unittest
import uuid
from unittest.mock import patch

import test_mobile_sync
import test_tasks


class ChatKindsTest(unittest.TestCase):
    setUpClass = classmethod(test_tasks.TasksTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        self.noir.set_setting("assistant_chats_days", "", "owner")
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            for table in ("messages", "conversations", "chat_kinds"):
                db.execute("DELETE FROM " + table)

    def chat(self, title, text="nothing", user="owner", age=0):
        cid, now = str(uuid.uuid4()), time.time() - age * 86400
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)", (cid, title, now, now, user))
            db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)", (str(uuid.uuid4()), cid, "user", text, now))
        return cid

    def titles(self, cookie, query=""):
        return {c["title"]: c["assistant"] for c in self.request("/api/conversations" + query, cookie=cookie)[1]}

    def test_the_agent_chooses_which_kind_to_search(self):
        noir = self.noir
        project, quick = self.chat("Garden plan", "the blue lamp"), self.chat("Lamp off", "turn off the lamp")
        call = lambda name="recall", conv=None, **args: noir.execute_tool(name, args, "owner", conv_id=conv)
        self.assertNotIn("==", call(query="lamp"))            # Nobody who has only one kind is bothered with it.
        noir._ck_move("owner", [quick], True)
        for name, args in (("recall", {"query": "lamp"}), ("list_conversations", {})):
            shown = lambda **more: tuple(t in call(name, **args, **more) for t in ("Garden plan", "Lamp off"))
            self.assertEqual((True, False), shown())
            self.assertEqual((False, True), shown(conv=quick))
            self.assertEqual((False, True), shown(kind="assistant"))
            self.assertEqual((False, True), shown(kind="my voice assistant"))
            self.assertEqual((True, False), shown(kind="project chats", conv=quick))
            self.assertEqual((True, True), shown(kind="both"))
            self.assertEqual((True, True), shown(kind="chats and assistant"))
        both = call(query="lamp", kind="both")
        self.assertLess(both.index("== Chats =="), both.index("Garden plan"))
        self.assertLess(both.index("== Assistant chats =="), both.index("Lamp off"))
        self.assertIn("kind=assistant looks in the assistant chats", call(query="off"))
        self.assertIn("kind=chats looks in the chats", call(query="blue", kind="assistant"))

    def test_the_lists_and_moving(self):
        noir, cookie = self.noir, self.login("owner")
        a, b, foreign = self.chat("A"), self.chat("B"), self.chat("C", user="alice")
        self.assertEqual({"A": 0, "B": 0}, self.titles(cookie))
        post = lambda body, who=cookie: self.request("/api/chat-kinds", body=body, cookie=who)
        self.assertEqual(1, post({"ids": [a, foreign, "x"], "assistant": True})[1]["moved"])
        self.assertEqual(({"B": 0}, {"A": 1}, {"A": 1, "B": 0}), tuple(self.titles(cookie, q) for q in ("?kind=chats", "?kind=assistant", "")))
        self.assertEqual({"C": 0}, self.titles(self.login("alice")))
        noir._ck_written("owner", a)
        self.assertEqual({}, self.titles(cookie, "?kind=assistant"))
        for bad in ({"ids": "a"}, {"ids": [1]}, {"days": 3}, {"days": True}, {"days": "7"}):
            self.assertEqual(400, post(bad)[0])

    def test_the_app_and_the_web_agree_on_the_newest(self):
        noir, now = self.noir, int(time.time() * 1000)
        cid, later = self.chat("A"), str(uuid.uuid4())
        noir._ck_store("owner", {cid: (True, now - 50), later: (True, now - 50)})
        self.assertTrue(noir._ck_is_assistant("owner", cid))
        noir._ck_store("owner", {cid: (False, now - 90)})
        self.assertTrue(noir._ck_is_assistant("owner", cid))
        noir._ck_store("owner", {cid: (True, now + 10 ** 9)})          # A clock that is far ahead
        time.sleep(0.005)
        noir._ck_move("owner", [cid], False)
        self.assertFalse(noir._ck_is_assistant("owner", cid))
        self.assertFalse(noir._ck_is_assistant("alice", later))
        self.assertTrue(noir._ck_is_assistant("owner", later))         # Known before the chat itself arrives

    def test_the_app_syncs_them(self):
        noir, said = self.noir, []
        class Page:
            def _json(self, status, body): said.append((status, body))
        a, now = self.chat("A"), int(time.time() * 1000)
        noir._ck_sync(Page(), "owner", {"kinds": {a: [True, now - 5]}, "days": [30, now - 5]})
        self.assertEqual((200, {"kinds": {a: [True, now - 5]}, "days": [30, now - 5]}), said[-1])
        for bad in ({"kinds": []}, {"kinds": {"../x": [True, 1]}}, {"kinds": {a: [1, 1]}}, {"kinds": {a: [True]}}, {"kinds": {a: 5}}, {"days": [3, 1]}, {"days": 7}):
            noir._ck_sync(Page(), "owner", bad)
            self.assertEqual(400, said[-1][0], bad)

    def test_old_ones_are_deleted_only_when_asked_and_never_ordinary_chats(self):
        noir, cookie = self.noir, self.login("owner")
        old, fresh, ordinary, busy = (self.chat(t, age=d) for t, d in (("old", 40), ("fresh", 2), ("ordinary", 400), ("busy", 40)))
        noir._ck_move("owner", [old, fresh, busy], True)
        noir._ck_sync(type("P", (), {"_json": lambda *a: None})(), "owner", {})
        self.assertEqual(4, len(self.titles(cookie)))
        with patch.dict(noir._STREAMS, {busy: {}}):
            self.request("/api/chat-kinds", body={"days": 30}, cookie=cookie)
        self.assertEqual({"fresh": 1, "ordinary": 0, "busy": 1}, self.titles(cookie))
        with noir.sqlite3.connect(noir.DB_PATH) as db:
            self.assertEqual((0, 0), tuple(db.execute("SELECT count(*) FROM %s WHERE conv_id=?" % t, (old,)).fetchone()[0] for t in ("messages", "chat_kinds")))
        self.assertEqual(200, self.request("/api/conversations/%s/delete" % ordinary, body={}, cookie=cookie)[0])
        self.assertNotIn("ordinary", self.titles(cookie))


if __name__ == "__main__":
    unittest.main()
