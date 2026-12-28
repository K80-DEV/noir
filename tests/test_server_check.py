"""The test of a server of one's own, with a stand-in for Strata, llama.cpp and others (pretend_server.py)."""
import contextlib
import json
import time
import unittest

import test_mobile_sync
from pretend_server import Pretend

ME = "owner"


def cfg(base, provider="custom"):
    return {"provider": provider, "base": base, "url": base + "/chat/completions", "model": "pretend", "key": "", "native": False, "username": ME}


class ServerCheck(unittest.TestCase):
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)
    setUpClass = classmethod(test_mobile_sync.MobileSyncTest.setUpClass.__func__)       # its own folder and database, never the real ones

    def setUp(self):
        for name in ("server_tuning", "warm_up"):
            self.noir.set_setting(name, "", ME)
        self.addCleanup(setattr, self.noir, "model_config", self.noir.model_config)

    def database(self):
        return contextlib.closing(self.noir.sqlite3.connect(self.noir.DB_PATH))

    def check(self, kind, **more):
        with Pretend(kind, reads=6000, **more) as server:
            return self.noir._sv_check(cfg(server.url))

    def test_one_model_across_two_cards(self):
        found = self.check("split")
        self.assertTrue(found["keeps"] and found["keeps_after_other"])
        self.assertFalse(found["together"] or found["keeps_with_thinking"] or found["keeps_without_tools"] or found["keeps_sometimes"])
        self.assertTrue(self.check("split", tells=False)["keeps"], "the clock tells it if the server does not")

    def test_one_slot_on_each_card(self):
        found = self.check("slots")
        self.assertTrue(found["keeps_sometimes"] and found["together"])
        self.assertFalse(found["keeps"])
        self.assertIn("parallel 1", " ".join(self.noir._sv_found({"on": True, "thinking": False, "check": found})))
        found = self.check("best")
        self.assertTrue(found["keeps"] and found["together"] and found["keeps_after_other"])

    def test_other_kinds(self):
        found = self.check("whole")
        self.assertTrue(not found["keeps"] and found["keeps_with_thinking"])
        found = self.check("tools")
        self.assertTrue(not found["keeps"] and found["keeps_without_tools"])
        found = self.check("small")
        self.assertTrue(found["keeps"] and not found["keeps_after_other"])
        found = self.check("none")
        self.assertFalse(any(v for k, v in found.items() if k.startswith("keeps")))

    def test_only_own_servers_by_themselves(self):
        def on(address, provider="custom"):
            return self.noir._sv_plan(cfg(address, provider), ME)["on"]
        for address in ("http://127.0.0.1:8080/v1", "http://192.168.1.10:8080/v1", "http://100.101.1.1/v1", "http://strata.lan/v1", "http://box/v1", "http://[fd00::1]/v1"):
            self.assertTrue(on(address), address)
        for address in ("https://llm.chutes.ai/v1", "https://models.example.com/v1", "https://8.8.8.8/v1", "nonsense"):
            self.assertFalse(on(address), address)
        self.assertFalse(on("http://127.0.0.1/v1", "openai"))
        self.noir._sv_save(ME, "https://models.example.com/v1", auto=True)
        self.noir._sv_save(ME, "http://192.168.1.10:8080/v1", auto=False)
        self.assertTrue(on("https://models.example.com/v1"))
        self.assertFalse(on("http://192.168.1.10:8080/v1"))

    def test_the_result_decides(self):
        home = "http://127.0.0.1:8080/v1"
        base = {"at": 1, "model": "m", "tokens": 1, "first": 1, "next": 1, "keeps": False, "keeps_with_thinking": False}
        self.assertFalse(self.noir._sv_plan(cfg(home), ME)["ahead"])
        self.noir.set_setting("warm_up", "on", ME)
        self.assertTrue(self.noir._sv_plan(cfg(home), ME)["ahead"], "without a test the user's choice counts")
        self.assertFalse(self.noir._sv_plan(cfg("https://llm.chutes.ai/v1"), ME)["ahead"], "never at a paid service")
        self.noir._sv_save(ME, home, check=base)
        self.assertFalse(self.noir._sv_plan(cfg(home), ME)["ahead"], "it would read everything twice")
        self.noir._sv_save(ME, home, check=dict(base, keeps_with_thinking=True))
        plan = self.noir._sv_plan(cfg(home), ME)
        self.assertTrue(plan["ahead"] and plan["thinking"])
        self.noir._sv_save(ME, home, auto=False)
        self.assertFalse(self.noir._sv_plan(cfg(home), ME)["thinking"])

    def test_thinking_goes_back_only_if_needed(self):
        with self.database() as db, db:
            db.execute("INSERT OR IGNORE INTO conversations (id, title, created_at, updated_at, user_id) VALUES ('c_sv', 't', 1, 1, ?)", (ME,))
            for n, (role, text, thought) in enumerate([("user", "Hi", None), ("assistant", "Hello", "a greeting"), ("user", "And now?", None)]):
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts, reasoning) VALUES (?, 'c_sv', ?, ?, ?, ?)", ("sv%d" % n, role, text, n, thought))
        home = cfg("http://127.0.0.1:8080/v1")

        def sent():
            with self.database() as db:
                db.row_factory = self.noir.sqlite3.Row
                rows = db.execute("SELECT id, role, content, attachments, stopped FROM messages WHERE conv_id='c_sv' ORDER BY ts").fetchall()
            return json.dumps(self.noir.build_api_messages("c_sv", rows, home, username=ME), default=str)
        self.assertNotIn("a greeting", sent())
        self.noir._sv_save(ME, home["base"], check={"keeps": False, "keeps_with_thinking": True})
        self.assertIn('"reasoning_content": "a greeting"', sent())

    def test_the_engine_is_recognised(self):
        for engine in ("strata", "llama", None):
            self.assertEqual(engine, self.check("split", engine=engine)["engine"])
        with Pretend("whole", reads=6000, engine="strata") as server:
            self.assertTrue(self.noir._sv_check(cfg(server.url))["keeps_with_thinking"])
            told = [m.get("chat_template_kwargs") for m in server.asked if any("reasoning_content" in x for x in m["messages"])]
            self.assertTrue(told and all(t["preserve_thinking"] for t in told), "a template may drop it otherwise")

    def test_the_chosen_engine(self):
        home, away = cfg("http://127.0.0.1:8080/v1"), cfg("https://models.example.com/v1")

        def sent(cfg, **payload):
            request = self.noir.build_model_request(cfg, dict({"model": "m", "messages": []}, **payload))
            return {k: v for k, v in json.loads(request.data).items() if k not in ("model", "messages")}

        def choose(cfg, engine, **more):
            self.noir.model_config = lambda username=None, *a, **k: (cfg, None)
            self.assertIsNone(self.noir._sv_change(ME, dict(engine=engine, **more)))
            return self.noir._sv_plan(cfg, ME)
        self.assertEqual({}, sent(home, side_job=True), "nobody knows yet what runs there")
        for where in (home, away):
            plan = choose(where, "strata")
            self.assertTrue(plan["on"] and plan["ahead"] and plan["side"])
            self.assertEqual({}, sent(where))
            self.assertEqual({"strata_checkpoint": False}, sent(where, side_job=True))
            plan = choose(where, "llama")
            self.assertTrue(plan["on"] and plan["ahead"] and not plan["side"])
            self.assertEqual({"cache_prompt": True}, sent(where, side_job=True))
            for engine in ("api", "off"):
                plan = choose(where, engine)
                self.assertFalse(plan["on"] or plan["ahead"] or plan["thinking"] or plan["side"], "the address does not matter")
                self.assertEqual({}, sent(where, side_job=True))
        plan = choose(home, "auto")
        self.assertTrue(plan["on"])
        self.assertFalse(choose(away, "auto")["on"])
        plan = choose(away, "own", picks=["ahead", "side"])
        self.assertEqual((False, True, False, True), (plan["on"], plan["ahead"], plan["thinking"], plan["side"]))
        choose(home, "strata")
        choose(home, "own")
        self.assertEqual(["steady", "ahead", "side"], self.noir._sv_view(ME)["picks"], "it starts with what was on")
        self.assertFalse(any(choose(home, "own", picks=[])[k] for k in ("on", "ahead", "thinking", "side")))
        for wrong in ({"engine": "x"}, {"picks": []}, {"engine": "own", "picks": ["x"]}, {"engine": "own", "picks": "ahead"}, {"engine": ["auto"]}):
            self.assertIn("offered", self.noir._sv_change(ME, wrong))
        # The thinking that goes back has to survive the chat template, and the user's own parameters count more.
        self.noir._sv_save(ME, home["base"], engine="strata", check={"keeps": False, "keeps_with_thinking": True})
        self.assertEqual({"chat_template_kwargs": {"preserve_thinking": True, "preserve_reasoning": True}}, sent(home))
        got = sent(home, side_job=True, extra_params={"strata_checkpoint": True, "chat_template_kwargs": {"preserve_thinking": False, "x": 1}})
        self.assertEqual({"strata_checkpoint": True, "chat_template_kwargs": {"preserve_thinking": False, "preserve_reasoning": True, "x": 1}}, got)
        self.noir._sv_save(ME, home["base"], engine="strata", check={"keeps": False, "keeps_with_thinking": False})
        self.assertFalse(self.noir._sv_plan(home, ME)["ahead"], "the test knows better")
        self.assertEqual("strata", self.noir._sv_plan(home, "somebody")["engine"], "family uses the key and the choice of the payer")

    def test_what_was_chosen_before_stays(self):
        self.noir._sv_save(ME, "http://192.168.1.10:8080/v1", auto=False)
        self.assertEqual("off", self.noir._sv_plan(cfg("http://192.168.1.10:8080/v1"), ME)["engine"])

    def test_page(self):
        cookie = self.login("owner")
        status, view = self.request("/api/server-check", cookie=cookie)[:2]
        self.assertEqual(200, status)
        self.assertFalse(view["own"])
        self.assertEqual(400, self.request("/api/server-check", cookie=cookie, body={"test": True})[0])
        self.assertEqual(401, self.request("/api/server-check")[0])

    def test_button(self):
        with Pretend("split", reads=6000) as server:
            self.noir.model_config = lambda username=None, *a, **k: (cfg(server.url), None)
            self.assertIsNone(self.noir._sv_change(ME, {"test": True}))
            self.assertIn("already", self.noir._sv_change(ME, {"test": True}))
            end = time.time() + 20
            while self.noir._sv_view(ME)["step"] and time.time() < end:
                time.sleep(0.05)
            view = self.noir._sv_view(ME)
            self.assertIsNone(view["error"])
            self.assertTrue(view["on"] and "remembers the chat" in view["found"][1])
        self.assertIsNone(self.noir._sv_change(ME, {"test": True}))
        while self.noir._sv_view(ME)["step"] and time.time() < end + 20:
            time.sleep(0.05)
        self.assertIn("did not work", self.noir._sv_view(ME)["error"])
        self.assertTrue(self.noir._sv_view(ME)["found"], "the last result stays")
        self.noir.model_config = lambda username=None, *a, **k: (cfg("https://api.openai.com/v1", "openai"), None)
        self.assertIn("server of your own", self.noir._sv_change(ME, {"test": True}))


if __name__ == "__main__":
    unittest.main()
