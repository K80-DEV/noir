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

    def test_connector_requests_that_the_services_accept(self):
        noir, asked = self.noir, []

        def graph(_token, path, params=None, headers=None):
            asked.append((path, dict(params or ())))
            return {"value": [{"id": "A" * 150 + "=", "subject": "Hello", "from": {"emailAddress": {"address": "a@example.com"}}}]}, None

        def firewall(_user, path):
            asked.append((path, {}))
            if path.endswith("status"):
                return {"product": {"product_version": "26.7"}, "status_msg": "There are <b>2</b> updates", "all_packages": {"a": {}, "b": {}}}, None
            return {"rows": [{"name": "unbound", "running": 1, "description": "DNS"}, {"name": "dhcpd", "running": 0}]}, None

        with patch.object(noir, "ms_access_token", lambda u: "t"), patch.object(noir, "_ms_graph", graph), \
                patch.object(noir, "_opn_call", firewall):
            mails = noir.execute_ms_tool("outlook_search", {"query": "hi"}, "alice")
            services = noir.execute_cst_tool("opnsense_services", {}, "alice")
            status = noir.execute_cst_tool("opnsense_status", {}, "alice")
        # Microsoft refuses a search with $orderby, and outlook_read needs the complete ID.
        self.assertNotIn("$orderby", asked[0][1])
        self.assertIn("[" + "A" * 150 + "=]", mails)
        self.assertEqual(asked[1][0], "/api/core/service/search")
        self.assertIn("2 total, 1 not running", services)
        self.assertIn("unbound: running", services)
        self.assertIn("26.7", status)
        self.assertIn("2 package(s)", status)


if __name__ == "__main__":
    unittest.main()
