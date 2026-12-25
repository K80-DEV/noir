"""Context limits for a model or provider, and spending limits (off until someone turns them on)."""

import http.client
import json
import unittest

import test_usage


class LimitsTest(test_usage.UsageTest):
    # Only the helpers of UsageTest, not its tests.
    for _name in [n for n in dir(test_usage.UsageTest) if n.startswith("test_")]:
        locals()[_name] = None
    del _name

    def setUp(self):
        super().setUp()
        for key in ("model_limits", "spending", "context_budget"):
            self.noir.set_setting(key, "", "owner")

    def save(self, **body):
        return self.request("/api/settings", body=body, cookie=self.owner)[:2]

    def settings(self):
        return self.request("/api/settings", cookie=self.owner)[1]

    def say(self, conv=None):
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=10, context=self.trust)
        try:
            client.request("POST", "/api/chat", json.dumps({"message": "Hello", "conversation_id": conv}),
                           {"Content-Type": "application/json", "Cookie": self.owner})
            raw = client.getresponse().read().decode()
        finally:
            client.close()
        return {b.split("\n")[0][7:]: json.loads(b.split("\ndata: ")[1]) for b in raw.split("\n\n") if b.startswith("event: ")}

    def spent(self, provider="custom", model="main", tokens=1000000, user="owner", day=None):
        day = day or self.noir._f18_local(self.noir._f18_dt.now(), "owner").strftime("%Y-%m-%d")
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("INSERT OR REPLACE INTO usage_days (username, day, provider, model, requests, input, told, cached, output)"
                       " VALUES (?,?,?,?,1,?,0,0,0)", (user, day, provider, model, tokens))

    PRICE = [{"provider": "custom", "model": "main", "in": "1.5", "out": 6, "cached": ""}]

    def test_a_model_comes_before_its_provider_and_both_before_the_general_window(self):
        status, _ = self.save(context_budget=512000, model_limits=[
            {"provider": "custom", "model": "", "tokens": 256000}, {"provider": "custom", "model": "Big", "tokens": "1000000"}])
        self.assertEqual(200, status)
        window = lambda p, m: self.noir.ctx_budget("owner", {"provider": p, "model": m})
        self.assertEqual([256000, 1000000, 512000], [window("custom", "main"), window("custom", "big"), window("chutes", "main")])
        self.assertEqual(512000, self.settings()["context_budget"])

    def test_the_window_follows_when_the_model_of_a_chat_changes(self):
        self.save(context_budget=512000, model_limits=[{"provider": "custom", "model": "big", "tokens": 1000000}])
        done = self.say()["done"]
        self.assertEqual(512000, done["context_budget"])
        self.request("/api/conv/model", body={"conversation_id": done["conversation_id"], "provider": "custom", "model": "big"}, cookie=self.owner)
        meter = self.request("/api/ctx?conv=" + done["conversation_id"], cookie=self.owner)[1]
        self.assertEqual(1000000, meter["context_budget"])
        self.assertEqual(1000000, self.say(done["conversation_id"])["done"]["context_budget"])

    def test_wrong_rules_are_refused_and_change_nothing(self):
        good = [{"provider": "custom", "model": "", "tokens": 1000}]
        self.save(model_limits=good)
        for bad in ([{"provider": "nobody", "tokens": 1}], [{"provider": "custom", "tokens": 0}], [{"provider": "custom", "tokens": "many"}],
                    [{"provider": "custom", "tokens": True}], good + good, "x", {"a": 1}, [{"provider": "custom", "model": "a b", "tokens": 5}]):
            self.assertEqual(400, self.save(model_limits=bad)[0], bad)
        for bad in ({"on": True}, {"on": True, "day": -1}, {"on": True, "day": "NaN"}, {"on": True, "day": "inf"},
                    {"on": True, "day": 1, "prices": [{"provider": "custom", "in": 1}]}, {"day": 1, "prices": [{"provider": "custom", "in": -1, "out": 1}]}):
            self.assertEqual(400, self.save(spending=bad)[0], bad)
        self.assertEqual(good, self.settings()["model_limits"])
        self.assertFalse(self.settings()["spending"]["on"])

    def test_nothing_is_limited_until_it_is_turned_on(self):
        self.spent(tokens=10 ** 12)
        self.assertNotIn("spending", self.say()["done"])
        self.save(spending={"on": False, "day": 1, "prices": self.PRICE})
        self.assertNotIn("spending", self.say()["done"])

    def test_the_limit_stops_a_request_before_it_goes_out(self):
        self.assertEqual(200, self.save(spending={"on": True, "day": 1, "prices": self.PRICE})[0])
        self.spent()
        self.asked.clear()
        events = self.say()
        self.assertIn("Today's spending limit is reached: 1.50 of 1.00.", events["error"]["message"])
        self.assertEqual([], self.asked)
        self.assertEqual(1.5, self.settings()["spending"]["now"]["day"])

    def test_a_warning_only_warns(self):
        self.save(spending={"on": True, "month": 1, "stop": False, "prices": self.PRICE})
        self.spent()
        done = self.say()["done"]
        self.assertEqual("over", done["spending"]["level"])
        self.save(spending={"on": True, "month": 1.7, "stop": True, "prices": self.PRICE})
        self.assertEqual("near", self.say()["done"]["spending"]["level"])

    def test_a_model_without_a_price_goes_on_at_the_limit(self):
        self.save(spending={"on": True, "day": 1, "prices": [{"provider": "chutes", "in": 1.5, "out": 6}]})
        self.spent("chutes", "paid")
        self.figures.append({"prompt_tokens": 5, "completion_tokens": 1})
        self.assertIn("done", self.say())
        self.assertEqual(["main"], self.settings()["spending"]["now"]["unpriced"])

    def test_cached_input_has_its_own_price(self):
        row = {"provider": "custom", "model": "main", "input": 1000000, "cached": 400000, "output": 100000}
        prices = self.noir._spend_parse({"prices": [{"provider": "custom", "in": 2, "out": 10, "cached": 0.5}]})[0]["prices"]
        self.assertAlmostEqual(1.2 + 0.2 + 1.0, self.noir._spend_cost(prices, row))

    def test_yesterday_counts_for_the_month_only(self):
        now = self.noir._f18_local(self.noir._f18_dt.now(), "owner")
        self.save(spending={"on": True, "day": 1, "prices": self.PRICE})
        self.spent(day=(now.replace(day=1)).strftime("%Y-%m-%d"))
        spent = self.settings()["spending"]["now"]
        self.assertEqual((1.5 if now.day == 1 else 0, 1.5), (spent["day"], spent["month"]))

    def test_the_family_counts_for_the_owner(self):
        with self.noir._reg_db() as db:
            db.execute("UPDATE users SET family=1 WHERE username='alice'")
        try:
            self.save(spending={"on": True, "day": 1, "prices": self.PRICE})
            self.spent(user="alice")
            cfg = self.noir.model_config("alice")[0]
            with self.assertRaises(self.noir.SpendingLimit):
                self.noir.build_model_request(cfg, {"model": "main", "messages": []})
        finally:
            with self.noir._reg_db() as db:
                db.execute("UPDATE users SET family=0 WHERE username='alice'")

    def test_a_task_says_why_and_a_free_backup_takes_over(self):
        self.save(spending={"on": True, "day": 1, "prices": self.PRICE})
        self.spent()
        cfg = self.noir.model_config("owner")[0]
        turn = dict(send_event=lambda *a: None, allow_tools=False)
        task = {"owner": "owner", "id": "t"}
        text, _, label, failed = self.noir._task_agent(task, [{"role": "user", "content": "Hi"}], [("paid", cfg, None)], [], **turn)
        self.assertEqual("", text)
        self.assertIn("spending limit is reached", failed[0])
        text, _, label, _ = self.noir._task_agent(task, [{"role": "user", "content": "Hi"}],
                                                  [("paid", cfg, None), ("free", dict(cfg, model="free"), None)], [], **turn)
        self.assertEqual(("Hi", "free"), (text, label))

    def test_a_chat_can_be_renamed_by_its_owner_only(self):
        conv = self.say()["done"]["conversation_id"]
        path = "/api/conversations/%s/title" % conv
        status, said, _ = self.request(path, body={"title": " Garden \n plan "}, cookie=self.owner)
        self.assertEqual((200, "Garden plan"), (status, said["title"]))
        self.assertEqual(404, self.request(path, body={"title": "Mine"}, cookie=self.login("alice"))[0])
        self.assertEqual(400, self.request(path, body={"title": " \n"}, cookie=self.owner)[0])


if __name__ == "__main__":
    unittest.main()
