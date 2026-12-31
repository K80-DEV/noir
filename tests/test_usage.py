"""Usage: what the providers count, how much of it came from their cache, and why it was little."""

import http.client
import http.server
import json
import threading
import unittest

import test_mobile_sync


class UsageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        cls.owner = cls.login("owner")

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        case = self
        self.asked, self.figures, self.strict = [], [], False

        class Models(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.asked.append(body)
                if case.strict and "stream_options" in body:
                    self.send_response(400)
                    self.end_headers()
                    self.wfile.write(b'{"error": "unknown field stream_options"}')
                    return
                self.send_response(200)
                self.end_headers()
                if not body.get("stream"):
                    self.wfile.write(b'{"choices": [{"message": {"content": "A title"}}]}')
                    return
                chunks = [{"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}], "usage": None}]
                if case.figures:
                    chunks.append({"choices": [], "usage": case.figures.pop(0)})
                for chunk in chunks:
                    self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")

        self.models = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Models)
        self.models.daemon_threads = True
        threading.Thread(target=self.models.serve_forever, daemon=True).start()
        self.base = "http://127.0.0.1:%d/v1" % self.models.server_port
        for key, value in (("model_provider", "custom"), ("model", "main"), ("model_custom", self.base), ("title_gen", "off")):
            self.noir.set_setting(key, value, "owner")
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("DELETE FROM usage_days")

    def tearDown(self):
        self.models.shutdown()
        self.models.server_close()

    def chat(self, text, conv=None):
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=10, context=self.trust)
        try:
            client.request("POST", "/api/chat", json.dumps({"message": text, "conversation_id": conv}),
                           {"Content-Type": "application/json", "Cookie": self.owner})
            raw = client.getresponse().read().decode()
        finally:
            client.close()
        for block in raw.split("\n\n"):
            if "event: done" in block:
                return json.loads(next(x[6:] for x in block.split("\n") if x.startswith("data: ")))
        self.fail(raw)

    @staticmethod
    def told(tokens, cached, out=5):
        return {"prompt_tokens": tokens, "completion_tokens": out, "prompt_tokens_details": {"cached_tokens": cached}}

    def test_a_chat_shows_its_share_and_the_likely_cause(self):
        self.figures = [self.told(4000, 0), self.told(4000, 3000), self.told(4000, 0)]
        first = self.chat("Hello")
        self.assertEqual(first["usage"].pop("speed")["rn"], 4000)
        self.assertEqual(first["usage"], {"in": 4000, "out": 5, "told": 4000, "cached": 0, "why": "first"})
        conv = first["conversation_id"]
        self.assertNotIn("why", self.chat("Again", conv)["usage"])
        self.noir.set_setting("model", "other", "owner")
        self.assertEqual(self.chat("And now", conv)["usage"]["why"], "model")
        rows = self.request("/api/conversations/" + conv + "/messages", cookie=self.owner)[1]
        self.assertEqual([r["usage"] and r["usage"]["cached"] for r in rows], [None, 0, None, 3000, None, 0])
        self.assertEqual(self.request("/api/ctx?conv=" + conv, cookie=self.owner)[1]["cache"], {"told": 12000, "cached": 3000})
        days = self.request("/api/usage?days=1", cookie=self.owner)[1]["models"]
        self.assertEqual([(m["model"], m["requests"], m["input"], m["told"], m["cached"], m["output"]) for m in days],
                         [("main", 2, 8000, 8000, 3000, 10), ("other", 1, 4000, 4000, 0, 5)])

    def test_not_reported_is_not_zero(self):
        self.figures = [{"prompt_tokens": 300, "completion_tokens": 5}]
        done = self.chat("Hello")
        self.assertEqual(done["usage"].pop("speed")["tn"], 1)
        self.assertEqual(done["usage"], {"in": 300, "out": 5})
        self.assertNotIn("usage", self.chat("No figures at all", done["conversation_id"]))
        self.assertEqual(self.request("/api/usage", cookie=self.owner)[1]["models"][0]["told"], 0)

    def test_a_server_that_refuses_the_question_still_answers(self):
        self.strict = True
        conv = self.chat("Hello")["conversation_id"]
        self.assertEqual(["stream_options" in b for b in self.asked], [True, False])
        self.chat("Again", conv)
        self.assertNotIn("stream_options", self.asked[-1])

    def test_the_figures_of_each_provider(self):
        read = self.noir._usage_read
        self.assertEqual(read(self.told(10, 4)), {"in": 10, "cached": 4, "out": 5})
        self.assertEqual(read({"prompt_tokens": 10, "prompt_cache_hit_tokens": 6})["cached"], 6)
        start = read({"input_tokens": 10, "cache_read_input_tokens": 80, "cache_creation_input_tokens": 10, "output_tokens": 1})
        self.assertEqual(read({"output_tokens": 7}, start), {"in": 100, "cached": 80, "out": 7})
        for odd in ("x", [], {"prompt_tokens": "9"}, {"prompt_tokens": 5, "prompt_tokens_details": {"cached_tokens": 9}}):
            self.assertIsNone((read(odd) or {"cached": None})["cached"])

    def test_the_cache_does_not_make_reading_look_fast(self):
        add, total = self.noir._usage_speed, {}
        add(total, {"in": 100000, "cached": 98000, "out": 100}, "m", 10, 11, 13, False)
        # Nearly all of it from the cache, a burst, and thinking that nobody saw: none of them tells how fast it is.
        add(total, {"in": 100000, "cached": 99950, "out": 100}, "m", 20, 21, 21.1, False)
        add(total, {"in": 9000, "cached": 0, "out": 900}, "m", 30, 60, 61, True)
        add(total, None, "m", 30, 60, 61, False)
        self.assertEqual(total["speed"], {"model": "m", "rn": 2000, "rs": 1, "wn": 100, "ws": 2, "tn": 3, "ts": 32, "at": 61})
        add(total, {"in": 4000, "cached": None, "out": 50}, "other", 40, 42, 43, False)
        self.assertEqual(total["speed"], {"model": "other", "rn": 4000, "rs": 2, "wn": 50, "ws": 1, "tn": 1, "ts": 2, "guess": 1, "at": 43})

    def test_the_first_difference_is_the_cause(self):
        def why(before, after, use=None, tools=((), ()), pause=1):
            chat = "c%d" % id(before)
            cfg = {"base": "b"}
            start = [{"role": "system", "content": before[0]}] + before[1]
            self.noir._cache_why(chat, cfg, {"model": "m", "tools": list(tools[0]), "messages": start}, None, 1000)
            then = [{"role": "system", "content": after[0]}] + after[1]
            return self.noir._cache_why(chat, cfg, {"model": "m", "tools": list(tools[1]), "messages": then},
                                        use or {"in": 4000, "cached": 0, "out": 1}, 1000 + pause)

        u, a = {"role": "user", "content": "Hello"}, {"role": "assistant", "content": "Hi"}
        call = {"role": "assistant", "content": None, "tool_calls": [{"id": "1"}]}
        same = ("Be kind", [u])
        self.assertEqual(why(same, ("Be kind", [u, a, u])), "provider")
        self.assertEqual(why(same, ("Be kind", [u, a, u]), pause=400), "pause")
        self.assertEqual(why(same, same, use={"in": 900, "cached": 0, "out": 1}), "short")
        self.assertEqual(why(same, same, tools=((), ({"n": 1},))), "tools")
        self.assertEqual(why(("At 09:15", [u]), ("At 10:16", [u])), "time")
        self.assertEqual(why(("Tea", [u]), ("Coffee at 10:16", [u])), "prompt")
        self.assertEqual(why(("P", [u, a, u]), ("P", [a, u])), "history")
        self.assertEqual(why(("P", [u, call, {"role": "tool", "content": "x"}]), ("P", [u, a, u])), "steps")
        self.assertEqual(why(same, ("Other", [u]), use={"in": 4000, "cached": 2000, "out": 1}), "")
        self.assertEqual(why(same, ("Other", [u]), use={"in": 4000, "cached": None, "out": 1}), "")

    def test_anthropic_is_told_what_to_keep(self):
        body = self.noir._anthropic_body
        ask = [{"role": "system", "content": "Be kind"}, {"role": "user", "content": "Hello"}]
        mark = {"type": "ephemeral"}
        made = body({"model": "m", "messages": ask, "stream": True})
        self.assertEqual(made["system"], [{"type": "text", "text": "Be kind", "cache_control": mark}])
        self.assertEqual(made["messages"][-1]["content"], [{"type": "text", "text": "Hello", "cache_control": mark}])
        tools = ask + [{"role": "assistant", "content": None, "tool_calls": [{"id": "1", "function": {"name": "t", "arguments": "{}"}}]},
                       {"role": "tool", "tool_call_id": "1", "content": "x"}]
        made = body({"model": "m", "messages": tools, "stream": True})
        self.assertEqual(json.dumps(made).count("cache_control"), 2)
        self.assertEqual(made["messages"][-1]["content"][-1]["cache_control"], mark)
        self.assertNotIn("cache_control", json.dumps(body({"model": "m", "messages": ask})))
        lines = [b"event: message_start\n", b'data: {"message": {"usage": {"input_tokens": 3, "cache_read_input_tokens": 9}}}\n',
                 b"event: message_delta\n", b'data: {"delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}}\n']
        use = None
        for chunk in self.noir.iter_anthropic_chunks(lines):
            use = self.noir._usage_read(chunk["usage"], use) if chunk.get("usage") else use
        self.assertEqual(use, {"in": 12, "cached": 9, "out": 4})


if __name__ == "__main__":
    unittest.main()
