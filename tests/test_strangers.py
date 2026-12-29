"""What somebody without an account can do, and what text of a guest does in the browser of the owner."""
import http.client
import json
import re
import base64
import contextlib
import hashlib
import subprocess
import unittest
from pathlib import Path
from shutil import which
from types import SimpleNamespace

import test_mobile_sync

ROOT = Path(__file__).resolve().parents[1]
EVIL = '<x onfocus=evil() autofocus tabindex=1>"&\''


class Strangers(unittest.TestCase):
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)
    setUpClass = classmethod(test_mobile_sync.MobileSyncTest.setUpClass.__func__)

    def setUp(self):
        self.noir._RATE_BUCKETS.clear()
        self.noir.set_setting("signups", "", "owner")

    def page(self, path, cookie=None):
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=10, context=self.trust)
        try:
            client.request("GET", path, headers={"Cookie": cookie} if cookie else {})
            answer = client.getresponse()
            return answer.status, answer.read().decode(), answer.getheader("Content-Security-Policy")
        finally:
            client.close()

    # text of others in a page
    def test_every_escape_function_escapes(self):
        files = [*(ROOT / "server/web").glob("*.html"), *(ROOT / "server").glob("*.py")]
        found = 0
        for file in files:
            text = file.read_text(encoding="utf-8")
            self.assertNotRegex(text, r"fromCharCode\((60|62)\) *\+ *.[lg]t;", file.name)
            for body in re.findall(r"(?:const esc = \(x\) => |var esc=function\(s\)\{return )(String\(.*?)(?:;\n|\};\n)", text):
                found += 1
                if which("node"):
                    name = "x" if "x == null" in body else "s"
                    out = subprocess.run(["node", "-e", "const %s=process.argv[1];console.log(%s)" % (name, body), EVIL], capture_output=True, text=True, check=True).stdout
                    self.assertNotRegex(out, '[<>"]', file.name)
        self.assertGreaterEqual(found, 2)

    def test_pages_run_only_their_own_scripts(self):
        owner = self.login("owner")
        for path, cookie in (("/login", None), ("/signup", None), ("/help", None), ("/", owner), ("/settings", owner), ("/shares", owner), ("/groups", owner),
                             ("/meetings", owner), ("/translate", owner), ("/notebook", owner), ("/profile", owner), ("/vault-key", owner), ("/update/console", owner)):
            status, text, policy = self.page(path, cookie)
            self.assertEqual(200, status, path)
            allowed = re.search(r"script-src ([^;]*);", policy)[1]
            self.assertNotIn("unsafe-inline", allowed, path)
            self.assertNotIn("unsafe-eval", allowed, path)
            self.assertIn("'sha256-", allowed, path)
            for script in re.findall(r"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", text, re.S):
                self.assertIn(base64.b64encode(hashlib.sha256(script.encode()).digest()).decode(), allowed, path)
            self.assertLess(len(policy), 16000, path)
        self.assertEqual("", self.noir._page_scripts("<p>no scripts</p>"))
        self.assertIn("'unsafe-hashes'", self.noir._page_scripts('<button onclick="go(&quot;a&quot;)">'))

    # new accounts
    def ask(self, name, **more):
        self.noir._RATE_BUCKETS.clear()
        return self.request("/api/signup", body=dict({"username": name, "password": "a long enough password", "agent_name": "a" + name}, **more))[:2]

    def test_who_may_ask_for_an_account(self):
        owner, alice = self.login("owner"), self.login("alice")
        self.assertEqual(200, self.ask("carl")[0])
        self.assertEqual(409, self.ask("carl")[0])
        self.assertEqual(403, self.request("/api/settings", cookie=alice, body={"signups": "open"})[0])
        self.assertEqual(400, self.request("/api/settings", cookie=owner, body={"signups": "maybe"})[0])
        self.assertEqual(200, self.request("/api/settings", cookie=owner, body={"signups": "invite"})[0])
        self.assertEqual("invite", self.request("/api/settings", cookie=owner)[1]["signups"])
        self.assertIsNone(self.request("/api/settings", cookie=alice)[1]["signups"])
        self.assertEqual(self.ask("carl"), self.ask("nobody"), "it does not tell which names exist")
        self.assertEqual(400, self.ask("dora", invite="0" * 32)[0])
        code = self.request("/api/invites", cookie=owner, body={"action": "create", "kind": "resident", "role": "user", "days": 1})[1]["code"]
        self.assertEqual(200, self.ask("dora", invite=code)[0])
        self.noir.set_setting("signups", "closed", "owner")
        self.assertEqual(403, self.ask("emil", invite=code)[0])
        self.assertEqual(302, self.page("/signup")[0])
        self.assertNotIn('href="signup"', self.page("/login")[1])

    def test_only_so_many_wait(self):
        self.addCleanup(setattr, self.noir, "SIGNUPS_WAITING_MAX", self.noir.SIGNUPS_WAITING_MAX)
        self.noir.SIGNUPS_WAITING_MAX = 0
        self.assertEqual(429, self.ask("fred")[0])

    # limits
    def test_strangers_send_small_things(self):
        for path in ("/api/login", "/api/signup", "/api/login/passkey-start", "/api/share/login"):
            for _ in range(20):       # NOIR answers without reading all of it, so the rest may hit a closed line
                self.noir._RATE_BUCKETS.clear()
                with contextlib.suppress(OSError):
                    self.assertEqual(413, self.request(path, body={"username": "x" * 70000})[0], path)
                    break
            else:
                self.fail("no answer for " + path)

    def test_a_flood_of_names_gives_no_more_guesses(self):
        allow, buckets = self.noir._rate_allow, self.noir._RATE_BUCKETS
        while allow("loginaccount|owner", 10, 1 / 3):
            pass
        for n in range(9000):
            allow("loginaccount|%d" % n, 10, 1 / 3)
        self.assertLessEqual(len(buckets), 4100)
        self.assertFalse(allow("loginaccount|owner", 10, 1 / 3))

    def test_one_ipv6_network_counts_as_one(self):
        def who(address, forwarded=None):
            return self.noir._client_ip(SimpleNamespace(client_address=(address, 1), headers={"X-Forwarded-For": forwarded} if forwarded else {}))
        self.assertEqual(who("2001:db8:1:2::1"), who("2001:db8:1:2:ffff::9"))
        self.assertNotEqual(who("2001:db8:1:2::1"), who("2001:db8:1:3::1"))
        self.assertEqual(who("127.0.0.1", "2001:db8:1:2::7"), who("2001:db8:1:2::1"))
        self.assertEqual("203.0.113.5", who("203.0.113.5", "198.51.100.1"))

    def test_status_tells_strangers_nothing(self):
        self.assertEqual({"ledger": {"ok": True}}, self.request("/api/ledger-status")[1])
        self.assertIn("rows_total", json.dumps(self.request("/api/ledger-status", cookie=self.login("alice"))[1]))


if __name__ == "__main__":
    unittest.main()
