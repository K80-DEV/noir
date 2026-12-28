"""The notebook of a long chat: what stays word for word, looking back, and summing up early."""
import contextlib
import json
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync
import test_tasks

ANSWER = """The handoff.

=== NOTEBOOK ===
- decision #1: The server is called basalt
- fact #2: The port is 8470
- task #3: Order the cable
- something else
"""


class NotebookTest(unittest.TestCase):
    setUpClass = classmethod(test_tasks.TasksTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def chat(self, count=30, words="message", user="owner"):
        conv = str(uuid.uuid4())
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)", (conv, "t", 1, 1, user))
            for n in range(1, count + 1):
                calls = json.dumps([{"name": "web_search", "arguments": '{"query": "cable %d"}' % n, "result": "found %d" % n, "s": 0}]) if n % 2 == 0 else None
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts, tool_calls, reasoning) VALUES (?,?,?,?,?,?,?)",
                           ("%s-%03d" % (conv[:8], n), conv, "assistant" if n % 2 == 0 else "user", "%s %d" % (words, n), 1000 + n, calls,
                            "because of %d" % n if calls else None))
        return conv

    def rows(self, conv):
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            db.row_factory = self.noir.sqlite3.Row
            return db.execute("SELECT * FROM messages WHERE conv_id=? AND compacted_at IS NULL ORDER BY ts", (conv,)).fetchall()

    def fold(self, conv, answer=ANSWER, cfg=None):
        noir, asked = self.noir, []

        class Answer:
            def __enter__(self): return self
            def __exit__(self, *a): pass
        rows = [{"role": r["role"], "content": r["content"], "_mid": r["id"]} for r in self.rows(conv)]
        with patch.object(noir, "build_model_request", lambda c, payload: asked.append((c, payload))), \
                patch.object(noir, "_provider_urlopen", lambda *a, **k: Answer()), \
                patch.object(noir, "_p1h_read", lambda *a: json.dumps({"choices": [{"message": {"content": answer}}]})):
            summary = noir.run_compaction(conv, rows, cfg or {"model": "m", "native": False}, username="owner")
        return summary, asked

    def test_what_must_last_is_kept(self):
        noir, conv = self.noir, self.chat()
        summary, asked = self.fold(conv)
        self.assertEqual(summary, "The handoff.")
        text = asked[0][1]["messages"][0]["content"]
        self.assertIn("[USER #1]\nmessage 1", text)
        self.assertNotIn("ALREADY IN THE NOTEBOOK", text)
        notes = noir._lg_notes(conv)
        self.assertEqual([(n["kind"], n["text"], n["message"][-3:]) for n in notes],
                         [("decision", "The server is called basalt", "001"), ("fact", "The port is 8470", "002"), ("task", "Order the cable", "003")])
        # The next time, the model sees them, crosses one out and repeats another.
        self.request("/api/notebook", cookie=self.login("owner"), body={"conv": conv, "id": notes[1]["id"], "kind": "fact", "text": "The port is 9000"})
        with noir.sqlite3.connect(noir.DB_PATH) as db:
            for n in range(31, 60):
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)", ("%s-%03d" % (conv[:8], n), conv, "user", "more %d" % n, 1000 + n))
        _, asked = self.fold(conv, "Two.\n=== NOTEBOOK ===\n- gone [%s]\n- gone [%s]\n- decision #1: the server is called BASALT" % (notes[2]["id"][:6], notes[1]["id"][:6]))
        self.assertIn("- [%s] task: Order the cable" % notes[2]["id"][:6], asked[0][1]["messages"][0]["content"])
        self.assertEqual([n["text"] for n in noir._lg_notes(conv)], ["The server is called basalt", "The port is 9000"])

    def test_the_agent_reads_it_and_can_look_back(self):
        noir, conv = self.noir, self.chat()
        self.fold(conv)
        build = lambda: noir.build_api_messages(conv, self.rows(conv), {"model": "m", "provider": "custom"}, username="owner")[0]["content"]
        first = build()
        self.assertIn("The server is called basalt", first)
        self.assertIn("web_search {\"query\": \"cable 18\"} → found 18", first)
        self.assertNotIn("cable 20", first)
        # New messages do not change the beginning, so the cache of the provider keeps working.
        with noir.sqlite3.connect(noir.DB_PATH) as db:
            db.execute("INSERT INTO messages (id, conv_id, role, content, ts, tool_calls) VALUES (?,?,?,?,?,?)",
                       (str(uuid.uuid4()), conv, "assistant", "new", 5000, json.dumps([{"name": "recall", "arguments": "{}", "result": "x"}])))
        self.assertEqual(first, build())
        look = lambda **a: noir.execute_tool("look_back", a, "owner", conv_id=conv)
        self.assertIn("decision: The server is called basalt", look(what="notebook"))
        self.assertIn("found 4", look(what="tools", query="cable 4"))
        self.assertNotIn("found 6", look(what="tools", query="cable 4"))
        self.assertIn("because of 30", look(what="thinking"))
        self.assertIn("message 7", look(what="messages", query="message 7"))
        self.assertIn("Tool web_search", look(what="message", message=conv[:8] + "-004"))
        self.assertIn("Error", look(what="other"))
        self.assertIn("Nothing found", look(what="tools", query="no such thing"))
        # Another account, or no chat at all, gets nothing.
        self.assertIn("Error", noir.execute_tool("look_back", {"what": "messages"}, "somebody", conv_id=conv))
        self.assertIn("Error", noir.execute_tool("look_back", {"what": "messages"}, "owner"))

    def test_each_chat_has_its_own_settings(self):
        noir, conv, cookie = self.noir, self.chat(), self.login("owner")
        send = lambda **b: self.request("/api/notebook", cookie=cookie, body=dict(b, conv=conv))
        self.assertEqual(send(options={"thinking": 2, "tools": 3})[0], 200)
        self.assertEqual(noir.execute_tool("look_back", {"what": "thinking"}, "owner", conv_id=conv).count("because of"), 2)
        self.fold(conv)
        self.assertEqual(noir._lg_block(conv, noir._lg_options("owner", conv)).count("web_search"), 3)
        self.assertEqual(send(options={"thinking": 0})[1]["options"], {"on": True, "early": True, "tools": 3, "thinking": 0, "steps": "own", "result": 24000})
        self.assertIn("switched off", noir.execute_tool("look_back", {"what": "thinking"}, "owner", conv_id=conv))
        for wrong in ({"thinking": -1}, {"tools": 501}, {"tools": True}, {"on": 1}, {"other": 1}, []):
            self.assertEqual(send(options=wrong)[0], 400, wrong)
        self.assertFalse(send(options=None)[1]["own"])
        self.assertEqual(send(text="", kind="fact")[0], 400)
        self.assertEqual(send(text="x", kind="odd")[0], 400)
        view = send(text="A <b>line</b>", kind="fact")[1]
        line = [n for n in view["notes"] if n["by_user"]][0]
        self.assertEqual(len(send(id=line["id"], delete=True)[1]["notes"]), len(view["notes"]) - 1)
        self.assertEqual(self.request("/api/notebook?conv=" + self.chat(user="somebody"), cookie=cookie)[0], 404)
        self.assertEqual(self.request("/api/notebook?conv=" + conv)[0], 401)
        with noir.sqlite3.connect(noir.DB_PATH) as db:
            db.execute("DELETE FROM conversations WHERE id=?", (conv,))
        self.assertEqual(noir._lg_notes(conv, gone=True), [])

    def test_switched_off_the_request_is_the_old_one(self):
        noir, conv, cookie = self.noir, self.chat(), self.login("owner")
        self.addCleanup(noir.set_setting, "notebook", "", "owner")
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"notebook": {"on": False}})[0], 200)
        self.assertFalse(self.request("/api/settings", cookie=cookie)[1]["notebook"]["on"])
        _, asked = self.fold(conv, "Plain.")
        text = asked[0][1]["messages"][0]["content"]
        self.assertIn("[USER]\nmessage 1", text)
        self.assertNotIn("NOTEBOOK", text)
        self.assertEqual(noir._lg_block(conv, noir._lg_options("owner", conv)), "")
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"notebook": {"on": "yes"}})[0], 400)

    def test_another_model_can_do_it(self):
        noir, cookie = self.noir, self.login("owner")
        self.addCleanup(noir.set_setting, "compaction_model", "", "owner")
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"compaction_model": {"provider": "nobody", "model": "x"}})[0], 400)
        noir.set_setting("model_key_openai", "k", "owner")
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"compaction_model": {"provider": "openai", "model": "small"}})[0], 200)
        _, asked = self.fold(self.chat())
        self.assertEqual((asked[0][0]["provider"], asked[0][1]["model"]), ("openai", "small"))

    def test_if_it_fails_the_next_model_on_the_list_does_it(self):
        noir, cookie = self.noir, self.login("owner")
        for key in ("compaction_model", "compaction_backups", "compaction_cloud_backups", "providers_off", "model_custom", "model_key_groq"):
            self.addCleanup(noir.set_setting, key, "", "owner")
        save = lambda **b: self.request("/api/settings", cookie=cookie, body=b)
        noir.set_setting("model_key_openai", "k", "owner")
        noir.set_setting("model_key_groq", "k", "owner")
        noir.set_setting("model_custom", "http://127.0.0.1:9/v1", "owner")
        self.assertEqual(save(compaction_backups=[{"provider": "nobody", "model": "x"}])[0], 400)
        backups = [{"provider": "groq", "model": "two"}, {"provider": "openai", "model": "three"}]
        self.assertEqual(save(compaction_model={"provider": "openai", "model": "one"}, compaction_backups=backups)[0], 200)
        self.assertEqual(self.request("/api/settings", cookie=cookie)[1]["compaction_backups"], backups)
        chat = {"provider": "custom", "model": "home", "base": "http://127.0.0.1:9/v1", "native": False}

        def fold(*broken, prior="Older."):
            asked, told, conv = [], [], self.chat()

            def ask(cfg, *a, **k):
                asked.append(cfg["model"])
                if cfg["model"] in broken:
                    raise noir.urllib.error.HTTPError("http://x", 400, "no", {}, None)
                return contextlib.nullcontext()
            rows = [{"role": r["role"], "content": r["content"], "_mid": r["id"]} for r in self.rows(conv)]
            with patch.object(noir, "build_model_request", lambda c, payload: None), patch.object(noir, "_provider_urlopen", ask), \
                    patch.object(noir, "_p1h_read", lambda *a: json.dumps({"choices": [{"message": {"content": "Sum."}}]})):
                return noir.run_compaction(conv, rows, chat, status=told.append, username="owner", prior_summary=prior), asked, told, len(self.rows(conv))
        self.assertEqual(fold()[1], ["one"])
        text, asked, told, left = fold("one", "two")
        self.assertEqual((text, asked), ("Sum.", ["one", "two", "three"]))
        self.assertIn("two could not sum up. Trying three...", told)
        text, asked, _, all_there = fold("one", "two", "three", "home")
        self.assertEqual((text, asked), ("", ["one", "two", "three", "home"]))
        self.assertGreater(all_there, left)
        # One that is turned off is passed over.
        self.assertEqual(save(providers_off=["groq"])[0], 200)
        self.assertEqual(fold("one")[1], ["one", "three"])
        # A local model does not hand the chat to the cloud unasked.
        self.assertEqual(save(compaction_model={"provider": "custom", "model": "small"})[0], 200)
        self.assertEqual(fold("small")[1], ["small", "home"])
        status, answer = save(compaction_backups=backups)[:2]
        self.assertEqual((status, answer["confirm"]), (409, "cloud_ok"))
        self.assertEqual(save(compaction_backups=backups, cloud_ok=True)[0], 200)
        self.assertEqual(fold("small")[1], ["small", "three"])

    def test_a_provider_that_is_turned_off_gets_nothing(self):
        noir, cookie = self.noir, self.login("owner")
        self.addCleanup(noir.set_setting, "providers_off", "", "owner")
        noir.set_setting("model_key_openai", "k", "owner")
        ref = {"provider": "openai", "model": "m"}
        self.assertTrue(noir.model_config("owner", override=ref)[0])
        for wrong in (["nobody"], "openai", [1]):
            self.assertEqual(self.request("/api/settings", cookie=cookie, body={"providers_off": wrong})[0], 400)
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"providers_off": ["openai"]})[0], 200)
        self.assertEqual(self.request("/api/settings", cookie=cookie)[1]["providers_off"], ["openai"])
        cfg, why = noir.model_config("owner", override=ref)
        self.assertIsNone(cfg)
        self.assertIn("OpenAI is turned off", why)
        self.assertEqual(noir._service_key("owner", "openai", "OpenAI")[0], "")
        self.assertIn({"id": "openai", "name": "OpenAI (off)"}, self.request("/api/tasks", cookie=cookie)[1]["providers"])
        self.assertEqual(noir.get_setting("model_key_openai", "", "owner"), "k")
        self.assertNotIn("providers_off", noir._NOIR_SAFE_SETTINGS)
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"providers_off": []})[0], 200)
        self.assertTrue(noir.model_config("owner", override=ref)[0])

    def test_early_and_nobody_does_it_twice(self):
        noir, conv = self.noir, self.chat(40, "word " * 400)
        ran = []
        def worker(conv_id, username, job):
            ran.append(conv_id)
            with noir.sqlite3.connect(noir.DB_PATH) as db:
                db.execute("INSERT INTO compactions VALUES (?,?,?,?,?)", (str(uuid.uuid4()), conv, "early", 28, time.time()))
                db.execute("UPDATE messages SET compacted_at=1 WHERE conv_id=? AND ts<=1028", (conv,))
            time.sleep(0.5)
            job["state"] = "done"
        cfg = ({"model": "m", "provider": "openai", "native": False}, None)
        with patch.object(noir, "_u28_compact_worker", worker), patch.object(noir, "model_config", lambda *a, **k: cfg), \
                patch.object(noir, "run_compaction", lambda *a, **k: self.fail("done twice")):
            with patch.object(noir, "ctx_budget", lambda *a: 1_000_000):
                self.assertFalse(noir._lg_early(conv, "owner"))
            size = noir.messages_token_count([dict(r) for r in self.rows(conv)]) + noir._est_prompt_tokens("owner")
            rows = self.rows(conv)
            with patch.object(noir, "ctx_budget", lambda *a: int(size / 0.7)):
                self.assertTrue(noir._lg_early(conv, "owner"))
                self.assertFalse(noir._lg_early(conv, "owner"))
            time.sleep(0.1)
            # A question while it runs and there is no room any more: it waits, and goes on with the result.
            with patch.object(noir, "ctx_budget", lambda *a: int(size * 1.05)):
                messages = noir.build_api_messages(conv, rows, cfg[0], username="owner")
        self.assertEqual(ran, [conv])
        self.assertEqual(len(messages), 13)
        self.assertIn("early", messages[0]["content"])

    def test_reading_ahead_and_the_face(self):
        noir, conv, cookie = self.noir, self.chat(6), self.login("owner")
        for key in ("warm_up", "web_face"):
            self.addCleanup(noir.set_setting, key, "", "owner")
        warm = lambda: self.request("/api/warm", cookie=cookie, body={"conv": conv})[1]["started"]
        cfg, asked, done = {"model": "m", "provider": "custom", "native": False, "base": "http://127.0.0.1:1"}, [], noir.threading.Event()

        class Answer:
            def __enter__(self): return self
            def __exit__(self, *a): done.set()
            def read(self, *a): return b"{}"

        def build(c, payload):
            asked.append(payload)
            return "request"
        with patch.object(noir, "model_config", lambda *a, **k: (dict(cfg), None)), patch.object(noir, "build_model_request", build), \
                patch.object(noir, "_provider_urlopen", lambda *a, **k: Answer()):
            self.assertFalse(warm())            # off unless the user wants it
            self.assertEqual(self.request("/api/settings", cookie=cookie, body={"warm_up": True, "web_face": True})[0], 200)
            self.assertTrue(warm())
            self.assertTrue(done.wait(10))
            self.assertFalse(warm())            # nothing new was said
            cfg["provider"] = "openai"
            noir._WARM.clear()
            self.assertFalse(warm())            # this one costs money
        self.assertEqual((len(asked), asked[0]["max_tokens"], asked[0]["stream"]), (1, 1, False))
        self.assertTrue(asked[0]["tools"])
        self.assertEqual(asked[0]["messages"][-1]["content"], "message 6")
        self.assertIn("[face: curious]", asked[0]["messages"][0]["content"])
        self.assertIn("annoyed, angry.", asked[0]["messages"][0]["content"])

    def test_marks_of_the_face(self):
        noir, conv = self.noir, self.chat(2)
        for name in noir.FEELINGS.replace(" ", "").split(","):
            self.assertEqual(noir.face_marks("[ %s] Hi. **[%s]** Go" % (name, name), True), "Hi. Go")
            self.assertEqual(noir.face_marks("[ %s ] Hi. [%s] Go" % (name, name), False), "Hi. [%s] Go" % name)
        for text in ("[ happy](https://x.y)", "a[0] [x] - [ ] calm", "```\n[ happy]\n``` and `[ sad]`", "[Curious George]", "", None):
            self.assertEqual(noir.face_marks(text, True), text)
        self.assertEqual(noir.face_marks("**[mood: Happy \U0001F60A]** Yes", False), "Yes")
        # The app and the page have the same examples.
        for text, wanted in json.loads((Path(__file__).parent / "face_marks.json").read_text("utf-8")):
            self.assertEqual(noir.face_marks(text, True).strip(), wanted, text)
        # The AI sees its earlier marks as they should be, or not at all without a face.
        with noir.sqlite3.connect(noir.DB_PATH) as db:
            db.execute("UPDATE messages SET content='[ confident] Done.' WHERE conv_id=? AND role='assistant'", (conv,))
        cfg = {"model": "m", "provider": "custom", "native": False, "base": "http://127.0.0.1:1", "username": "owner"}
        self.addCleanup(noir.set_setting, "web_face", "", "owner")
        for on, seen in (("", "Done."), ("on", "[face: confident] Done.")):
            noir.set_setting("web_face", on, "owner")
            self.assertEqual(noir.build_api_messages(conv, self.rows(conv), cfg, username="owner")[-1]["content"], seen)

    def test_the_sign_for_the_end_is_not_shown(self):
        def come(text, size, last=()):
            chunks = [{"choices": [{"delta": {"content": text[i:i + size]}}]} for i in range(0, len(text), size)]
            return "".join(c["choices"][0]["delta"].get("content") or "" for c in self.noir._end_signs_out(chunks + list(last)) if c.get("choices"))
        stop = [{"choices": [{"delta": {}, "finish_reason": "stop"}]}, {"usage": {}}]
        for text, wanted in (("Go hit that update button. :)</s>", "Go hit that update button. :)"), ("Hi <|im_end|>\n", "Hi"), ("Hi</s></s>", "Hi"), ("<s>old</s>", "<s>old</s>"),
                             ("a < b", "a < b"), ("if a <", "if a <"), ("x </s", "x </s"), ("The </s> tag", "The </s> tag"), ("a\n\n<b>x</b>\n", "a\n\n<b>x</b>\n"),
                             ("<s>a</s> b</s>", "<s>a</s> b")):
            for size in range(1, len(text) + 1):
                self.assertEqual(come(text, size).rstrip(" "), wanted, (text, size))
                self.assertEqual(come(text, size, stop).rstrip(" "), wanted, (text, size))
        call = {"choices": [{"delta": {"tool_calls": [{}]}}]}
        self.assertEqual([bool(c["choices"][0]["delta"].get("tool_calls")) for c in self.noir._end_signs_out([{"choices": [{"delta": {"content": "x <"}}]}, call])], [False, False, True])


if __name__ == "__main__":
    unittest.main()
