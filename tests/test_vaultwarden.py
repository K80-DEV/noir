"""Logins from Vaultwarden: used without being seen. The tool "bw" is a stand-in with the answers of the real one."""
import json
import os
import re
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch

import test_mobile_sync

API = "/api/vaultwarden"
LOGIN = {"id": "user.ff311642-7a85-49e5-ba77-65acac51e16f", "secret": "api-secret-made-up", "password": "made-up long password"}
PASS, TOKEN, NOTE = "router-made-up-77", "tok-made-up-4711", "note-made-up-secret"
ITEMS = [
    {"type": 1, "name": "Router", "notes": NOTE, "reprompt": 0, "fields": [{"name": "API token", "value": TOKEN, "type": 1}],
     "login": {"username": "admin", "password": PASS, "totp": "JBSWY3DP", "uris": [{"uri": "https://router.example"}]}},
    {"type": 1, "name": "NAS", "login": {"username": "root", "password": "nas-1-made-up"}},
    {"type": 1, "name": "NAS", "login": {"username": "guest", "password": "nas-2-made-up"}},
    {"type": 1, "name": "Same", "login": {"username": "x", "password": "same-1"}},
    {"type": 1, "name": "Same", "login": {"username": "x", "password": "same-2"}},
    {"type": 1, "name": "Bank", "reprompt": 1, "login": {"username": "me", "password": "bank-made-up"}},
    {"type": 1, "name": "Hidden", "login": {"username": "h", "password": None}},
    {"type": 5, "name": "Key", "sshKey": {"privateKey": "ssh-private-made-up"}},
    {"type": 2, "name": "Note", "notes": "whole-note-made-up"},
]
TOOL = r'''
import json, os, sys
home, args = os.environ["BITWARDENCLI_APPDATA_DIR"], sys.argv[1:]
world = os.path.dirname(os.path.abspath(__file__))
state = json.load(open(home + "/data.json"))
with open(world + "/calls", "a") as f:
    f.write(json.dumps([args, home, state["global_applicationId_appId"], sorted(os.environ)]) + "\n")
def no(text):
    print(text, file=sys.stderr); sys.exit(1)
trouble = open(world + "/trouble").read() if os.path.exists(world + "/trouble") else ""
login = json.load(open(world + "/login.json"))
if args[0] == "login":
    if trouble: no(trouble)
    if (os.environ["BW_CLIENTID"], os.environ["BW_CLIENTSECRET"]) != (login["id"], login["secret"]): no("client_id or client_secret is incorrect. Try again.")
    state["user_token"] = os.environ["BW_CLIENTSECRET"]; json.dump(state, open(home + "/data.json", "w"))
elif "user_token" not in state: no("You are not logged in.")
elif args[0] == "unlock":
    if os.environ["BW_PASSWORD"] != login["password"]: no("ERROR bitwarden_crypto::keys::master_key: error=The decryption operation failed")
    print("session-" + str(len(open(world + "/calls").readlines())), end="")
elif args[0] == "sync":
    if trouble: no(trouble)
elif os.path.exists(world + "/lock"):
    os.remove(world + "/lock"); no("Vault is locked.")
elif not os.environ.get("BW_SESSION", "").startswith("session-"): no("Vault is locked.")
else: print(open(world + "/items.json").read())
'''


class VaultwardenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        key = os.path.join(cls.scratch.name, "vault.key")
        with open(key, "wb") as f:
            f.write(os.urandom(cls.noir.VAULT_KEY_BYTES))
        cls.key = patch.object(cls.noir, "_vault_key_candidates", lambda: [key])
        cls.key.start()
        cls.addClassCleanup(cls.key.stop)
        cls.owner = "owner"

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.world = folder.name
        self.put("bw", "#!%s -I\n%s" % (sys.executable, TOOL))
        os.chmod(self.path("bw"), stat.S_IRWXU)
        self.put("items.json", json.dumps(ITEMS))
        self.put("login.json", json.dumps(LOGIN))
        env = patch.dict(os.environ, {"NOIR_BW": self.path("bw")})
        env.start()
        self.addCleanup(env.stop)
        self.cookie = self.login(self.owner)
        self.addCleanup(lambda: self.post(action="disconnect"))

    def path(self, name):
        return os.path.join(self.world, name)

    def put(self, name, text):
        with open(self.path(name), "w") as f:
            f.write(text)

    def calls(self, first=None):
        with open(self.path("calls")) as f:
            return [c for c in map(json.loads, f) if first in (None, c[0][0])]

    def post(self, **body):
        return self.request(API, cookie=self.cookie, body=body)[:2]

    def connect(self, **other):
        return self.post(**{"action": "connect", "address": "https://vault.example/", **LOGIN, **other})

    def run_secret(self, name, command='test -n "$S" && echo ok ${#S}'):
        return self.noir._run_with_secret(self.owner, {"command": command, "secrets": [{"vault": name, "env": "S"}]})

    def folders(self):
        return [f for f in os.listdir("/dev/shm") if f.startswith("noir-vw-%d-" % os.getpid())]

    def test_connect_look_disconnect(self):
        status, reply = self.connect()
        self.assertEqual((status, reply["connected"], reply["address"]), (200, True, "https://vault.example"))
        self.assertEqual({e["name"] for e in reply["entries"]},
                         {"Router", "NAS (root)", "NAS (guest)", "Same (x)", "Bank", "Hidden", "Key", "Note"})
        for secret in [PASS, TOKEN, NOTE, "JBSWY3DP", "nas-1", "bank-made-up", "ssh-private", "whole-note"] + list(LOGIN.values()):
            self.assertNotIn(secret, json.dumps(reply))
            self.assertNotIn(secret, self.noir.vault_list(self.owner))
        self.assertIn("vaultwarden:Router", self.noir.vault_list(self.owner))
        self.assertNotIn("Bank", self.noir.vault_list(self.owner))
        self.assertNotIn("vaultwarden-login", self.noir.vault_list(self.owner))
        with open(self.noir.DB_PATH, "rb") as f:
            stored = f.read()
        for secret in (LOGIN["secret"], LOGIN["password"], PASS):
            self.assertNotIn(secret.encode(), stored)
        self.assertEqual(self.post(action="disconnect")[1]["connected"], False)
        self.assertEqual(self.folders(), [])
        self.assertIn("not connected", self.run_secret("vaultwarden:Router"))

    def test_a_program_gets_the_value_and_nobody_else(self):
        self.connect()
        for name, value in (("Router", PASS), ("Router#password", PASS), ("Router#API token", TOKEN), ("Router#notes", NOTE),
                            ("NAS (guest)", "nas-2-made-up"), ("Key", "ssh-private-made-up"), ("Note", "whole-note-made-up")):
            self.assertIn("ok %d" % len(value), self.run_secret("vaultwarden:" + name), name)
        shown = self.run_secret("vaultwarden:Router", 'echo "$S"')
        self.assertIn("leak-guard", shown)
        self.assertNotIn(PASS, shown)
        self.assertIn("embeds the secret", self.run_secret("vaultwarden:Router", "echo " + PASS))
        for name, why in (("Same (x)", "several"), ("Bank", "only for people"), ("Hidden", "hidden"), ("Router#totp", "one-time"),
                          ("Router#username", "no secret"), ("Router#other", "no such field"), ("Nothing", "no such entry"), ("NAS", "no such entry")):
            answer = self.run_secret("vaultwarden:" + name)
            self.assertIn(why, answer, name)
            self.assertNotIn("exit_code", answer)
        # The login itself is out of reach for the tools.
        self.assertIn("only for NOIR", self.run_secret("vaultwarden-login"))
        self.assertIn("only for NOIR", self.noir._ssh_run(self.owner, {"host": "h", "command": "c", "key_name": "vaultwarden-login"}))

    def test_each_use_waits_for_the_owner(self):
        self.connect()
        before = len(self.calls())
        answer = self.noir.execute_cred_tool_gated("run_with_secret", {"command": "true", "secrets": [{"vault": "vaultwarden:Router", "env": "S"}]}, self.owner)
        self.assertIn("PENDING OWNER APPROVAL", answer)
        self.assertEqual(len(self.calls()), before)
        waiting = self.noir._APPROVALS[re.search("approval_id=([0-9a-f]{16})", answer)[1]]
        self.assertIn("vaultwarden:Router", waiting["preview"])

    def test_one_login_for_many_uses_and_a_changed_password_counts_at_once(self):
        self.connect()
        for _ in range(3):
            self.assertIn("ok", self.run_secret("vaultwarden:Router"))
        self.assertEqual(len(self.calls("login")), 1)
        self.assertEqual(len({c[2] for c in self.calls()}), 1)  # always the same device
        items = json.loads(json.dumps(ITEMS))
        items[0]["login"]["password"] = "new"
        self.put("items.json", json.dumps(items))
        self.assertIn("ok 3", self.run_secret("vaultwarden:Router"))
        # Forgets the key after a while; the login stays. Then a lost session heals itself.
        session = self.noir._VW_SESSIONS[self.owner]
        session.lock_again()
        self.assertIsNone(session.key)
        self.assertIn("ok 3", self.run_secret("vaultwarden:Router"))
        self.assertEqual(len(self.calls("login")), 1)
        self.put("lock", "")
        self.assertIn("ok 3", self.run_secret("vaultwarden:Router"))
        self.assertEqual(len(self.calls("login")), 2)
        # While Vaultwarden cannot be reached, the last copy still helps to repair it.
        self.put("trouble", "FetchError: reason: connect ECONNREFUSED")
        self.assertIn("ok 3", self.run_secret("vaultwarden:Router"))

    def test_the_tool_works_in_memory_only_and_gets_no_secrets_of_noir(self):
        with patch.dict(os.environ, {"VAULT_KEY_PATH_X": "1", "MODEL_API_KEY": "sk"}):
            self.connect()
            self.run_secret("vaultwarden:Router")
        # The real tool sends everything to a proxy, also what no_proxy excludes.
        proxy = {"https_proxy": "http://proxy.example:3128", "no_proxy": "vault.example"}
        with patch.dict(os.environ, proxy):
            self.run_secret("vaultwarden:Router")
        self.assertNotIn("https_proxy", self.calls()[-1][3])
        with patch.dict(os.environ, {**proxy, "no_proxy": "other.example"}):
            self.run_secret("vaultwarden:Router")
        self.assertIn("https_proxy", self.calls()[-1][3])
        for args, home, _, env in self.calls():
            self.assertTrue(home.startswith("/dev/shm/noir-vw-"))
            self.assertNotIn("MODEL_API_KEY", env)
            self.assertIn(args[0], ("login", "unlock", "sync", "list"))   # only reading
            for secret in LOGIN.values():
                self.assertNotIn(secret, args)                             # visible to every account of the machine
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join("/dev/shm", self.folders()[0])).st_mode), 0o700)
        dead = "/dev/shm/noir-vw-4194999-test"
        os.makedirs(dead, exist_ok=True)
        self.noir._vw_clean()
        self.assertFalse(os.path.exists(dead))
        self.assertEqual(self.folders(), [])

    def test_a_connection_that_does_not_work_is_not_saved(self):
        for other, why in (({"secret": "wrong"}, "client_secret is wrong"), ({"password": "wrong"}, "master password is wrong"),
                           ({"id": "someone"}, "starts with user."), ({"address": "http://vault.example"}, "https"),
                           ({"address": "https://a:b@vault.example"}, "https"), ({"password": ""}, "needed")):
            status, reply = self.connect(**other)
            self.assertEqual(status, 400, other)
            self.assertIn(why, reply["error"])
        for trouble, why in (("Rate limit exceeded. Try again later.", "Try again in a minute"), ("reason: self-signed certificate", "not trusted"),
                             ("connect ECONNREFUSED 1.2.3.4", "cannot be reached")):
            self.put("trouble", trouble)
            self.assertIn(why, self.connect()[1]["error"])
        self.assertFalse(self.request(API, cookie=self.cookie)[1]["connected"])
        self.assertEqual(self.folders(), [])

    def test_after_a_refused_login_it_waits(self):
        self.connect()
        self.noir._vw_clean()
        self.noir._VW_SESSIONS.clear()
        self.put("trouble", "Rate limit exceeded.")
        before = len(self.calls("login"))
        for _ in range(4):
            self.assertIn("Try again in a minute", self.run_secret("vaultwarden:Router"))
        self.assertEqual(len(self.calls("login")), before + 1)

    def test_only_the_owner(self):
        self.assertEqual(self.request(API)[0], 401)
        other = self.login("bob")
        self.assertEqual(self.request(API, cookie=other)[0], 403)
        self.assertEqual(self.request(API, cookie=other, body={"action": "look"})[0], 403)


if __name__ == "__main__":
    unittest.main()
