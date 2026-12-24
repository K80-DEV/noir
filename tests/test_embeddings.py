"""Search by meaning with a provider of its own, whoever answers the chat."""

import http.server
import json
import threading
import time
import unittest

import test_mobile_sync


class EmbeddingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        cls.owner = cls.login("owner")

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        case = self
        self.asked, self.status, self.mixed, self.single = [], 200, False, False

        class Provider(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                case.assertEqual("/api/tags", self.path)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"models": [{"name": n} for n in case.installed]}).encode())

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.asked.append((self.path, self.headers["Authorization"], body))
                if self.path == "/api/pull":
                    self.send_response(200)
                    self.end_headers()
                    for step in case.steps:
                        self.wfile.write(json.dumps(step).encode() + b"\n")
                    if case.steps[-1] == {"status": "success"}:
                        case.installed.append(body["model"] + ":latest")
                    return
                if len(str(body["input"])) > case.most:
                    self.send_response(400)
                    self.end_headers()
                    return
                if case.single and not isinstance(body["input"], str):
                    self.send_response(422)
                    self.end_headers()
                    return
                if isinstance(body["input"], str):
                    body["input"] = [body["input"]]
                self.send_response(case.status)
                self.end_headers()
                # Animals point one way, everything else another.
                rows = [{"index": i, "embedding": [1.0 if "cat" in t or "animal" in t else 0.0, 0.0 if "cat" in t or "animal" in t else 1.0]
                         + [0.01] * 8} for i, t in enumerate(body["input"])]
                self.wfile.write(json.dumps({"data": rows[::-1] if case.mixed else rows}).encode())

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.installed, self.steps, self.most = ["llama3:8b", "bge-m3:latest"], [], 100000
        self.base = "http://127.0.0.1:%d/v1" % self.server.server_port
        self.noir.EMBED_PAUSE = 0
        for key in ("embed_model", "embed_provider", "embed_base", "model_key_embed", "conv_search", "model_key_openai"):
            self.noir.set_setting(key, "", "owner")
        self.noir.set_setting("model_provider", "anthropic", "owner")
        self.noir.set_setting("model_key_anthropic", "chat-key", "owner")
        now = time.time()
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("DELETE FROM msg_vec")
            db.execute("DELETE FROM messages")
            db.execute("DELETE FROM conversations")
            db.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at) VALUES ('c1','owner','Pets',?,?)", (now, now))
            db.executemany("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,'c1','user',?,?)",
                           [("m1", "my cat is called Tom", now), ("m2", "the invoice is paid", now + 1)])

    def tearDown(self):
        self.settled()
        self.server.shutdown()
        self.server.server_close()

    def settled(self):
        end = time.time() + 10
        while time.time() < end and (self.noir._embed_jobs.get("owner") or {}).get("running"):
            time.sleep(0.02)

    def post(self, path, body):
        return self.request(path, cookie=self.owner, body=body)[:2]

    def save(self, **body):
        status, answer = self.post("/api/settings", body)
        self.settled()
        return status, answer

    def own(self, **more):
        return self.save(embed_provider="custom", embed_base=self.base, embed_key="embed-key", embed_model="tiny",
                         conv_search="semantic", **more)

    def count(self):
        return self.noir._embed_count("owner", "tiny")

    def test_another_provider_than_the_chat(self):
        self.assertEqual(200, self.own()[0])
        self.assertEqual(2, self.count())
        found = self.noir._tool_recall({"query": "which animal"}, username="owner")
        self.assertIn("my cat is called Tom", found)
        self.assertNotIn("invoice", found)
        self.assertEqual({("/v1/embeddings", "Bearer embed-key")}, {a[:2] for a in self.asked})
        self.assertNotIn("chat-key", str(self.asked))

    def test_only_the_new_message_and_the_question_are_sent_again(self):
        self.own()
        self.asked.clear()
        self.noir._tool_recall({"query": "which animal"}, username="owner")
        self.assertEqual([["which animal"]], [a[2]["input"] for a in self.asked])

    def test_rows_in_another_order(self):
        self.mixed = True
        self.own()
        self.assertIn("Tom", self.noir._tool_recall({"query": "which animal"}, username="owner"))

    def test_a_server_that_takes_one_text_at_a_time(self):
        self.single = True
        self.own()
        self.assertEqual(2, self.count())
        self.assertIn("Tom", self.noir._tool_recall({"query": "which animal"}, username="owner"))

    def test_chutes_has_another_address_for_embeddings(self):
        self.noir.set_setting("model_key_chutes", "chutes-key", "owner")
        self.noir.set_setting("embed_model", "Qwen/Qwen3-Embedding-8B-TEE", "owner")
        for provider, chat in (("chutes", "anthropic"), ("", "chutes")):
            self.noir.set_setting("embed_provider", provider, "owner")
            self.noir.set_setting("model_provider", chat, "owner")
            conf = self.noir._embed_conf("owner")
            self.assertEqual(("https://chutes-qwen-qwen3-embedding-8b-tee.chutes.ai/v1", "chutes-key"), (conf["base"], conf["key"]))

    def test_a_text_that_is_too_long_does_not_stop_the_index(self):
        self.most = 1500
        with self.noir.sqlite3.connect(self.noir.DB_PATH) as db:
            db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES ('m3','c1','user',?,?)", ("word " * 700, time.time()))
        self.own()
        self.assertEqual(3, self.count())

    def test_a_local_model_is_downloaded_and_used(self):
        address = self.base[:-3]
        state = self.post("/api/embed", {"action": "local", "base": self.base})[1]
        self.assertEqual(["bge-m3"], state["installed"])
        self.assertEqual(400, self.post("/api/embed", {"action": "pull", "base": self.base, "model": "evil.example/x"})[0])
        self.steps = [{"status": "pulling", "digest": "a", "total": 10, "completed": 4}, {"status": "success"}]
        self.assertEqual(200, self.post("/api/embed", {"action": "pull", "base": address, "model": "embeddinggemma"})[0])
        end = time.time() + 5
        while self.noir._embed_pulls["owner"]["running"] and time.time() < end:
            time.sleep(0.02)
        state = self.post("/api/embed", {"action": "local", "base": self.base})[1]
        self.assertEqual((["bge-m3", "embeddinggemma"], 10, ""), (state["installed"], state["pull"]["total"], state["pull"]["error"]))
        self.asked.clear()
        self.save(embed_provider="ollama", embed_base=self.base, embed_model="embeddinggemma", conv_search="semantic")
        self.assertIn("title: none | text: my cat is called Tom", self.asked[0][2]["input"])
        self.assertIn("Tom", self.noir._tool_recall({"query": "which animal"}, username="owner"))
        self.assertEqual(["task: search result | query: which animal"], self.asked[-1][2]["input"])

    def test_a_failed_download_is_told(self):
        for steps, said in (([{"error": "no space left"}], "no space left"), ([{"status": "pulling"}], "stopped early")):
            self.steps = steps
            self.post("/api/embed", {"action": "pull", "base": self.base, "model": "bge-m3"})
            end = time.time() + 5
            while self.noir._embed_pulls["owner"]["running"] and time.time() < end:
                time.sleep(0.02)
            self.assertIn(said, self.noir._embed_pulls["owner"]["error"])

    def test_the_saved_key_stays_with_its_address(self):
        self.own()
        self.assertEqual("embed-key", self.noir._embed_ollama("owner", self.base)[0]["key"])
        self.assertEqual("no-key", self.noir._embed_ollama("owner", "http://127.0.0.1:1/v1")[0]["key"])
        self.assertIsNone(self.noir._embed_ollama("somebody", "")[0])

    def test_a_listed_provider_uses_its_own_key(self):
        self.noir.set_setting("model_key_openai", "openai-key", "owner")
        self.noir.set_setting("embed_provider", "openai", "owner")
        self.noir.set_setting("embed_model", "text-embedding-3-small", "owner")
        conf = self.noir._embed_conf("owner")
        self.assertEqual(("https://api.openai.com/v1", "openai-key"), (conf["base"], conf["key"]))
        self.assertEqual("anthropic", self.noir.model_config("owner")[0]["provider"])

    def test_empty_stays_the_chat_provider(self):
        self.noir.set_setting("embed_model", "x", "owner")
        self.assertEqual("anthropic", self.noir._embed_conf("owner")["provider"])

    def test_a_change_starts_a_new_index_and_drops_the_key(self):
        self.own()
        self.asked.clear()
        self.save(embed_provider="custom", embed_base=self.base + "/other", embed_model="tiny", conv_search="semantic")
        self.assertEqual("Bearer embed-key", self.asked[0][1])
        self.assertEqual(2, self.count())
        self.save(embed_provider="custom", embed_base="https://example.org/v1", embed_model="", conv_search="keyword")
        self.assertEqual("", self.noir.get_setting("model_key_embed", "", "owner"))
        self.assertEqual(0, self.count())

    def test_failure_is_told_and_words_still_find(self):
        self.status = 500
        self.own()
        answer = self.post("/api/embed", {"action": "status"})[1]
        self.assertIn("does not answer", answer["error"])
        self.assertFalse(answer["running"])
        self.assertIn("Tom", self.noir._tool_recall({"query": "cat"}, username="owner"))

    def test_address_and_key_are_checked_and_never_shown(self):
        self.assertEqual(400, self.save(embed_provider="custom", embed_base="ftp://example.org")[0])
        self.assertEqual(400, self.save(embed_provider="custom", embed_base=self.base, embed_key="a b")[0])
        self.own()
        shown = self.request("/api/settings", cookie=self.owner)[1]
        self.assertEqual("custom", shown["embed_provider"])
        self.assertIn("custom", shown["embed_keys"])
        self.assertNotIn("embed-key", str(shown))

    def test_other_accounts_only_reach_public_addresses(self):
        for key, value in (("embed_provider", "ollama"), ("embed_model", "tiny"), ("embed_base", self.base)):
            self.noir.set_setting(key, value, "somebody")
        self.assertIsNone(self.noir._embed_conf("somebody"))


if __name__ == "__main__":
    unittest.main()
