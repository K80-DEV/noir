"""API keys and connections that the app syncs, and the connectors that use them."""
import json
import os
import unittest
from unittest.mock import patch

import test_mobile_sync

SECRETS = "/api/mobile-sync/v1/secrets"
GITHUB = "ghp_" + "a" * 36


class SecretsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        key = os.path.join(cls.scratch.name, "vault.key")
        with open(key, "wb") as f:
            f.write(os.urandom(cls.noir.VAULT_KEY_BYTES))
        cls.key = patch.object(cls.noir, "_vault_key_candidates", lambda: [key])
        cls.key.start()
        cls.addClassCleanup(cls.key.stop)

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def allow(self, cookie, password="fixture-password"):
        return self.request(SECRETS + "/allow", cookie=cookie, body={"password": password})[0]

    def change(self, cookie, **changes):
        revision = self.request(SECRETS, cookie=cookie)[1]["revision"]
        changes = {k.replace("_", ":", 1): v for k, v in changes.items()}
        return self.request(SECRETS, cookie=cookie, body={"base": revision, "changes": changes})[:2]

    def test_only_a_session_with_the_password_gets_keys(self):
        self.noir.set_setting("model_key_openai", "sk-alice", "alice")
        self.assertEqual(self.request(SECRETS)[0], 401)
        cookie, other = self.login("alice"), self.login("alice")
        status, reply, _ = self.request(SECRETS, cookie=cookie)
        self.assertEqual((status, reply["confirm"]), (403, "password"))
        self.assertNotIn("sk-alice", json.dumps(reply))
        self.assertEqual(self.request(SECRETS, cookie=cookie, body={"base": "", "changes": {}})[0], 403)
        self.assertEqual(self.allow(cookie, "wrong"), 403)
        self.assertEqual(self.request(SECRETS, cookie=cookie)[0], 403)
        self.assertEqual(self.allow(cookie), 200)
        self.assertEqual(self.request(SECRETS, cookie=cookie)[1]["entries"]["model:openai"], "sk-alice")
        self.assertEqual(self.request(SECRETS, cookie=other)[0], 403)
        bob = self.login("bob")
        self.assertEqual(self.allow(bob), 200)
        self.assertNotIn("model:openai", self.request(SECRETS, cookie=bob)[1]["entries"])
        self.assertEqual(self.request(SECRETS + "/stop", cookie=cookie, body={})[0], 200)
        self.assertEqual(self.request(SECRETS, cookie=cookie)[0], 403)

    def test_guessing_the_password_is_slowed_down(self):
        self.noir.registry_create_user("carol", "fixture-password", "Carol", "NOIR", "carol", status="active")
        cookie = self.login("carol")
        self.assertEqual([self.allow(cookie, "guess%d" % i) for i in range(11)], [403] * 10 + [429])
        self.assertEqual(self.allow(cookie), 429)

    def test_the_app_can_save_keys_and_connections(self):
        cookie = self.login("alice")
        self.allow(cookie)
        nextcloud = json.dumps({"address": "https://cloud.example/", "user": "alice", "secret": "abcde-fghij"})
        status, reply = self.change(cookie, model_groq="gsk-1", search_brave="b-1", connect_nextcloud=nextcloud,
                                    connect_github=json.dumps({"address": "", "user": "", "secret": GITHUB}))
        self.assertEqual((status, reply["refused"]), (200, {}))
        entries = self.request(SECRETS, cookie=cookie)[1]["entries"]
        self.assertEqual((entries["model:groq"], entries["search:brave"]), ("gsk-1", "b-1"))
        # The same spelling as in the app, or each sync would see a change.
        self.assertEqual(entries["connect:nextcloud"],
                         '{"address":"https://cloud.example","secret":"abcde-fghij","user":"alice"}')
        self.assertEqual(self.noir.get_setting("model_key_groq", "", "alice"), "gsk-1")
        self.assertEqual(self.noir.vault_use("alice", self.noir.GH_TOKEN_NAME, len), len(GITHUB))
        # A second app that knows only the older state must look again first.
        self.assertEqual(self.request(SECRETS, cookie=cookie, body={"base": "0", "changes": {"model:groq": "x"}})[0], 409)

    def test_mcp_servers_and_the_custom_provider(self):
        noir, owner, alice = self.noir, self.login("owner"), self.login("alice")
        self.allow(owner)
        self.allow(alice)
        for who in ("owner", "alice"):
            for key in ("mcp_servers", "model_custom", "model_key_custom", "model_provider"):
                self.addCleanup(noir.set_setting, key, "", who)
        noir.set_setting("mcp_servers", json.dumps([{"name": "files", "command": "npx", "args": ["x"]},
                                                    {"name": "home", "url": "https://mcp.example/a", "transport": "http"}]), "owner")
        entries = self.request(SECRETS, cookie=owner)[1]["entries"]
        self.assertEqual(entries["mcp:home"], '{"headers":{},"url":"https://mcp.example/a"}')
        self.assertNotIn("mcp:files", entries)
        new = '{"headers":{"Authorization":"Bearer s3cret"},"transport":"sse","url":"https://mcp.example/b"}'
        self.assertEqual(self.change(owner, mcp_new=new, mcp_home='{"headers":{},"url":"https://mcp.example/c"}'), (200, {"refused": {}}))
        entries = self.request(SECRETS, cookie=owner)[1]["entries"]
        self.assertEqual(entries["mcp:new"], new)
        self.assertEqual([s.get("transport") for s in noir._mcp_servers_for("owner")], [None, "http", "sse"])
        for name, value in (("mcp_files", new), ("mcp_run", '{"command":"sh","url":""}'), ("mcp_run", '{"command":"sh","url":"https://a.b"}'),
                            ("mcp_a__b", new), ("mcp_x", '{"url":"file:///etc/passwd"}'), ("mcp_x", "[]")):
            refused = self.change(owner, **{name: value})[1]["refused"]
            self.assertEqual(len(refused), 1, (name, value))
            self.assertNotIn("s3cret", json.dumps(refused))
        self.assertEqual(len(noir._mcp_servers_for("owner")), 3)
        # Everybody else has no MCP servers on NOIR.
        self.assertIn("only the owner", self.change(alice, mcp_new=new)[1]["refused"]["mcp:new"])
        self.assertFalse(noir.get_setting("mcp_servers", "", "alice"))
        # One custom provider, its address and key together.
        mine = '{"key":"k-1","url":"https://models.example/v1"}'
        self.assertEqual(self.change(alice, provider_custom=mine, model_deepseek="ds-1")[1]["refused"], {})
        self.assertEqual(self.request(SECRETS, cookie=alice)[1]["entries"]["provider:custom"], mine)
        self.assertEqual([noir.get_setting(k, "", "alice") for k in ("model_custom", "model_key_custom")], ["https://models.example/v1", "k-1"])
        self.assertEqual(noir.model_config("alice", {"provider": "deepseek", "model": "m"})[0]["key"], "ds-1")
        for bad in ('{"key":"","url":"ftp://x"}', '{"url":"https://x"}', '{"key":"a b","url":"https://x.y"}', "nonsense"):
            self.assertIn("provider:custom", self.change(alice, provider_custom=bad)[1]["refused"])
        noir.set_setting("model_provider", "ollama", "alice")
        self.assertNotIn("provider:custom", self.request(SECRETS, cookie=alice)[1]["entries"])
        self.assertIn("Ollama", self.change(alice, provider_custom=mine)[1]["refused"]["provider:custom"])

    def test_bad_values_are_refused_without_repeating_them(self):
        cookie = self.login("alice")
        self.allow(cookie)
        def home(address):
            return json.dumps({"address": address, "user": "", "secret": "eyJ" + "x" * 60})
        status, reply = self.change(cookie, model_openai="two words", model_custom="k", search_tavily="",
                                    connect_homeassistant=home("http://example.com"), connect_github="[]", other_x="y")
        self.assertEqual(status, 200)
        self.assertEqual(set(reply["refused"]), {"model:openai", "model:custom", "search:tavily", "connect:homeassistant",
                                                 "connect:github", "other:x"})
        self.assertNotIn("two words", json.dumps(reply))
        self.assertEqual(self.change(cookie, connect_homeassistant=home("http://192.168.1.5:8123"))[1]["refused"], {})

    def test_a_locked_vault_is_not_an_empty_one(self):
        cookie = self.login("bob")
        self.allow(cookie)
        value = json.dumps({"address": "", "user": "", "secret": GITHUB})
        self.assertEqual(self.change(cookie, connect_github=value)[1]["refused"], {})
        with patch.object(self.noir, "_vault_key_candidates", lambda: []):
            reply = self.request(SECRETS, cookie=cookie)[1]
            self.assertEqual((reply["locked"], "connect:github" in reply["entries"]), (["connect:github"], False))
            self.assertEqual(set(self.change(cookie, connect_github=value)[1]["refused"]), {"connect:github"})
        self.assertIn("connect:github", self.request(SECRETS, cookie=cookie)[1]["entries"])

    def test_services_from_the_catalogue_sync_as_well(self):
        cookie = self.login("bob")
        self.allow(cookie)
        def entry(**fields):
            return json.dumps({"address": "", "user": "", "secret": "", **fields})
        status, reply = self.change(cookie, connect_todoist=entry(secret="t-1"), connect_metube=entry(address="http://127.0.0.1:8081"),
                                    connect_opnsense_2=entry(address="https://10.0.0.1", user="k", secret="s", label="Office"),
                                    connect_google=entry(user="id", secret="s"), connect_unheard=entry(secret="s"),
                                    connect_gitea=entry(address="https://git.example"))
        self.assertEqual((status, set(reply["refused"])), (200, {"connect:google", "connect:unheard", "connect:gitea"}))
        entries = self.request(SECRETS, cookie=cookie)[1]["entries"]
        self.assertEqual(entries["connect:todoist"], '{"address":"","secret":"t-1","user":""}')
        self.assertEqual(entries["connect:metube"], '{"address":"http://127.0.0.1:8081","secret":"","user":""}')
        self.assertEqual(json.loads(entries["connect:opnsense_2"])["label"], "Office")


if __name__ == "__main__":
    unittest.main()
