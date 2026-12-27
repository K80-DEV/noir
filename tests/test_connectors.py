"""Connectors: the catalogue, the requests that the app must build in the same way, permissions and questions."""
import base64
import contextlib
import datetime
import email
import email.policy
import http.server
import importlib.util
import json
import os
import re
import socketserver
import sqlite3
import ssl
import subprocess
import threading
import time
import unittest
import urllib.parse
import zoneinfo
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync
import test_tasks

ROOT = Path(__file__).resolve().parents[1]
API = "/api/connections"


class CatalogueTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("connector_engine", ROOT / "connectors" / "engine.py")
        cls.engine = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.engine)
        cls.catalogue = cls.engine.Catalogue(str(ROOT / "connectors"))

    def test_every_service_can_be_offered(self):
        for sid, about in self.catalogue.services.items():
            service = self.catalogue.service(sid)
            self.assertIn(about["cat"], self.catalogue.index["categories"])
            self.assertEqual(set(about["areas"]), {o.area for o in service.ops.values()}, sid)
            shown = self.engine.tool(service, sid, self.engine.permissions({}))["function"]
            self.assertLess(len(shown["description"]), 9000, sid)
            for op in service.ops.values():
                self.assertIn(op.kind, self.engine.KINDS)
                if op.spec is None:
                    self.assertIn(op.method, self.engine.METHODS)
                op.matcher()
                self.assertTrue(service.op(op.name) is op)

    def test_requests_and_answers(self):
        data = json.loads((ROOT / "tests" / "connector_calls.json").read_text("utf-8"))
        engine = self.engine
        for case in data["calls"]:
            service, left, sent = self.catalogue.service(case["service"]), list(case["replies"]), []

            def send(method, url, headers, body):
                sent.append({"method": method, "url": url, "headers": headers, "body": None if body is None else body.decode()})
                reply = left.pop(0)
                return reply["status"], reply["headers"], reply["body"].encode()

            def socket(url, _token, message):
                sent.append({"method": "WS", "url": url, "headers": {}, "body": engine.compact(message)})
                return {"success": True, "result": {"ok": 1}}
            with self.subTest(case["service"] + " " + case["action"], args=case["args"]):
                runner = engine.Runner(service, case["entry"], send, {}, socket, zoneinfo.ZoneInfo(data["zone"]),
                                       datetime.datetime.fromisoformat(data["now"]), lambda: data["id"])
                try:
                    call = engine.resolve(service, case["action"], engine.arguments(case["args"]), case.get("text"))
                    mode = engine.allowed(engine.permissions({}), call.kind, call.area)
                    self.assertEqual((call.kind, call.area, mode), (case["kind"], case["area"], case["mode"]))
                    result = engine.refusal(call) if mode == "off" else runner.run(call, case.get("fields"))
                except engine.ConnectorError as e:
                    result = str(e)
                self.assertEqual(result, case["result"])
                self.assertEqual(sent, case["requests"])
                self.assertNotIn(case["entry"]["secret"], result)

    def test_the_stricter_setting_counts(self):
        e = self.engine
        p = e.permissions({"kinds": {"r": "allow", "w": "allow", "d": "never", "x": "ask"},
                           "areas": {"DNS": "read", "VPN": "off", "System": "ask", "Odd": "allow"}})
        self.assertEqual([e.allowed(p, k, "Other") for k in "rwsdx"], ["allow", "allow", "ask", "ask", "ask"])
        self.assertEqual([e.allowed(p, k, "DNS") for k in "rwx"], ["allow", "off", "off"])
        self.assertEqual([e.allowed(p, k, "VPN") for k in "rw"], ["off", "off"])
        self.assertEqual([e.allowed(p, k, "System") for k in "rw"], ["ask", "ask"])
        self.assertNotIn("Odd", p["areas"])

    def test_a_request_is_never_milder_than_the_action(self):
        """Whoever leaves the named actions and calls the address directly gets no more rights."""
        order = "rwsdx"
        for sid in self.catalogue.services:
            service = self.catalogue.service(sid)
            for op in service.ops.values():
                if op.method not in self.engine.METHODS or op.spec and (op.spec.get("by") or not op.path):
                    continue
                path = re.sub(r"\{[^{}]*\*?\}", "zz9", op.path.split("?")[0]) or "/"
                if "//" in path or path.startswith("origin:"):
                    continue
                call = self.engine.resolve(service, "request", {"method": op.method, "path": path})
                self.assertGreaterEqual(order.index(call.kind), order.index(op.kind), (sid, op.name, call.path))


class ConnectionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        cls.owner = cls.login("owner")
        key = os.path.join(cls.scratch.name, "vault.key")
        with open(key, "wb") as f:
            f.write(os.urandom(cls.noir.VAULT_KEY_BYTES))
        locked = patch.object(cls.noir, "_vault_key_candidates", lambda: [key])
        locked.start()
        cls.addClassCleanup(locked.stop)

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        case = self
        self.seen, self.answer = [], lambda method, path, body: {"product": {"product_name": "OPNsense"}}

        class Service(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def handle_one(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(size).decode()
                case.seen.append((self.command, self.path, self.headers.get("Authorization"), body))
                reply = case.answer(self.command, self.path, body)
                status, reply = reply if isinstance(reply, tuple) else (200, reply)
                data = json.dumps(reply).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            do_GET = do_POST = do_PUT = do_DELETE = handle_one
        self.service = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Service)
        self.service.daemon_threads = True
        self.address = "http://127.0.0.1:%d" % self.service.server_port
        self.addCleanup(self.service.server_close)

    def serve(self):
        threading.Thread(target=self.service.serve_forever, daemon=True).start()
        self.addCleanup(self.service.shutdown)

    def tearDown(self):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            for table in ("settings", "vault"):
                db.execute("DELETE FROM " + table)
        self.noir._CX_SESSIONS.clear()
        self.noir._CX_GRANTED.clear()

    def ask(self, **body):
        return self.request(API, cookie=self.owner, body=body)[:2]

    def firewall(self, **more):
        return self.ask(op="save", service="opnsense", address=self.address, user="key", secret="top-secret", **more)

    def test_connecting_is_tried_first_and_shows_no_key(self):
        self.serve()
        self.answer = lambda *a: (401, {"message": "no"})
        status, reply = self.firewall()
        self.assertEqual((status, reply["can_save"]), (502, True))
        self.assertEqual(self.request(API, cookie=self.owner)[1]["connections"], [])
        self.answer = lambda *a: {"product": {"product_version": "26.7"}}
        status, reply = self.firewall()
        self.assertEqual(status, 200, reply)
        shown, = reply["connections"]
        self.assertEqual((shown["id"], shown["ready"], shown["enabled"], shown["has_secret"]), ("opnsense", True, True, True))
        self.assertNotIn("top-secret", json.dumps(reply))
        self.assertTrue(self.seen[-1][2].startswith("Basic "))
        # A second one is separate; the first one keeps its key when only the name changes.
        status, reply = self.firewall(label="Office")
        self.assertEqual([c["id"] for c in reply["connections"]], ["opnsense", "opnsense_2"])
        self.assertEqual(self.ask(op="save", id="opnsense_2", address=self.address, user="key", label="Lab")[0], 200)
        # The saved key must not go to another address.
        status, reply = self.ask(op="save", id="opnsense_2", address="http://127.0.0.1:1", user="key")
        self.assertEqual(status, 400)
        self.assertIn("again", reply["error"])
        self.assertEqual(self.ask(op="remove", id="opnsense")[1]["connections"][0]["id"], "opnsense_2")
        self.assertFalse(self.noir._vault_peek_exists("owner", self.noir.OPN_SECRET_NAME))

    def test_the_old_settings_door_does_not_carry_a_key_to_another_address(self):
        self.serve()
        self.assertEqual(self.firewall()[0], 200)
        self.assertEqual(self.request("/api/settings", cookie=self.owner, body={"opnsense_url": self.address})[0], 200)
        self.assertTrue(self.noir._vault_peek_exists("owner", self.noir.OPN_SECRET_NAME))
        self.assertEqual(self.request("/api/settings", cookie=self.owner, body={"opnsense_url": "https://10.9.9.9"})[0], 200)
        self.assertFalse(self.noir._vault_peek_exists("owner", self.noir.OPN_SECRET_NAME))

    def test_a_certificate_of_its_own_needs_a_yes(self):
        def certificate(name):
            path = Path(self.scratch.name) / name
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1", "-subj", "/CN=box",
                            "-keyout", "%s.key" % path, "-out", "%s.crt" % path], check=True, capture_output=True)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain("%s.crt" % path, "%s.key" % path)
            return context
        plain = self.service.socket
        self.service.socket = certificate("one").wrap_socket(plain, server_side=True)
        self.address = self.address.replace("http", "https")
        self.serve()
        status, reply = self.firewall()
        self.assertEqual((status, reply["changed"]), (409, False))
        self.assertEqual(self.seen, [])   # nothing was sent before the yes
        self.assertEqual(self.firewall(certificate="AA:BB")[0], 409)
        self.assertEqual(self.firewall(certificate=reply["certificate"])[0], 200)
        c = self.noir._cx_get("owner", "opnsense")
        self.assertEqual(c["certificate"], reply["certificate"])
        self.noir._cx_change("owner", "opnsense", certificate="00:" + reply["certificate"][3:])
        self.seen.clear()
        said = self.noir._cx_execute("opnsense", {"action": "opnsense_status"}, "owner")
        self.assertIn("another certificate", said)
        self.assertEqual(self.seen, [])

    def test_signing_in_to_a_personal_microsoft_account(self):
        asked = []
        def post(url, form):
            asked.append((url, dict(form)))
            if url.endswith("devicecode"):
                return {"device_code": "d", "user_code": "ABCD", "interval": 1, "verification_uri": "https://microsoft.com/link"}
            if form["grant_type"] == "refresh_token":
                return {"access_token": "access-1", "expires_in": 3600}
            return {"refresh_token": "r-personal", "access_token": "x"}
        noir = self.noir
        with patch.object(noir, "_ms_post", post), patch.object(noir, "_cx_problem", lambda u, c: ("anna@outlook.com", None)), \
             patch.object(noir.time, "sleep", lambda s: None):
            self.assertFalse(self.request(API, cookie=self.owner)[1]["sign_in"]["microsoft"])
            status, reply = self.ask(op="save", service="outlook")
            self.assertEqual(status, 200, reply)
            self.assertEqual([(c["id"], c["ready"]) for c in reply["connections"]], [("outlook", False)])
            status, reply = self.ask(op="sign_in", id="outlook", scope="full")
            self.assertEqual(status, 400)
            self.assertIn("client", reply["error"])
            self.assertEqual(asked, [])
            self.assertEqual(self.ask(op="save", id="outlook", user="my-app")[0], 200)
            self.assertEqual(self.ask(op="sign_in", id="outlook", scope="work")[0], 400)   # Teams is not for these accounts
            self.assertEqual(self.ask(op="sign_in", id="outlook", scope="full")[0], 200)
            for _ in range(200):
                if (noir._cx_get("owner", "outlook") or {}).get("account"): break
                threading.Event().wait(0.02)
            c = noir._cx_get("owner", "outlook")
            self.assertEqual((c["ready"], c["account"], c["scope"]), (True, "anna@outlook.com", "full"))
            # The second account needs only the button: the registration is known by now.
            shown = self.request(API, cookie=self.owner)[1]
            self.assertEqual((shown["sign_in"]["microsoft"], shown["microsoft_flow"]["id"]), (True, "outlook"))
            self.assertEqual(self.ask(op="save", service="outlook")[0], 200)
            self.assertEqual(self.ask(op="sign_in", id="outlook_2", scope="read")[0], 200)
            self.assertEqual(noir._cx_get("owner", "outlook_2")["user"], "my-app")
            self.assertEqual(noir.ms_access_token("owner", "outlook"), "access-1")
            self.assertTrue(all("/consumers/" in url for url, _form in asked), asked)
            self.assertNotIn("Teams", json.dumps([f for _u, f in asked]))
            # The work connection keeps the address for both kinds, and may exist once.
            self.assertIn("/common/", noir._ms_urls("microsoft")[0])
            self.assertEqual(self.ask(op="save", service="microsoft", user="w")[0], 200)
            self.assertEqual(self.ask(op="save", service="microsoft", user="w")[0], 409)
            self.assertEqual(self.ask(op="remove", id="outlook")[0], 200)
            self.assertFalse(noir._vault_peek_exists("owner", "connect-outlook-refresh"))
        self.assertNotIn("r-personal", json.dumps(self.request(API, cookie=self.owner)[1]))

    def test_gmail_asks_for_mail_only_and_uses_the_known_registration(self):
        noir, asked = self.noir, []
        def post(form):
            asked.append(dict(form))
            return {"access_token": "a", "refresh_token": "r-gmail", "expires_in": 3600}
        with patch.object(noir, "_google_redirect_uri", lambda: "https://noir.example.org/oauth/callback"), \
             patch.object(noir, "_g_token_post", post), patch.object(noir, "_cx_problem", lambda u, c: ("anna@gmail.com", None)):
            self.assertEqual(self.ask(op="save", service="google", user="g-app", secret="g-secret")[0], 200)
            self.assertEqual(self.ask(op="save", service="gmail")[0], 200)
            status, reply = self.ask(op="sign_in", id="gmail", scope="full")
            self.assertEqual(status, 200, reply)
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(reply["open"]).query)
            self.assertEqual(query["client_id"], ["g-app"])
            self.assertEqual({s.rpartition("/")[2] for s in query["scope"][0].split()}, {"gmail.modify", "gmail.settings.basic"})
            back = "/oauth/callback?code=c&state=" + query["state"][0]
            self.assertIn("another session", noir.google_oauth_callback("somebody", {"code": "c", "state": "x"}))
            said = noir.google_oauth_callback("owner", {"code": "c", "state": query["state"][0]})
            self.assertIn("Gmail connected", said, back)
            self.assertEqual(asked[0]["client_secret"], "g-secret")
            # It has its own copy, so it still works without the other connection.
            self.assertEqual(self.ask(op="remove", id="google")[0], 200)
            self.assertEqual(noir.google_access_token("owner", "gmail"), "a")
            self.assertEqual((asked[-1]["client_secret"], asked[-1]["refresh_token"]), ("g-secret", "r-gmail"))
            self.assertFalse(noir._cx_get("owner", "google"))
            self.assertIn("drive", noir._google_scopes("google", "full"))
        catalogue = self.request(API + "/catalogue", cookie=self.owner)[1]
        self.assertNotIn("sign_in", catalogue)
        self.assertTrue(noir._mobile_secrets_store("owner", "connect:gmail", '{"address":"","user":"x","secret":"y"}'))

    def test_only_the_owner_or_an_admin_and_only_their_own(self):
        self.serve()
        self.firewall()
        self.assertEqual(self.request(API, cookie=self.alice)[0], 403)
        self.assertEqual(self.request(API)[0], 401)
        self.assertEqual(self.noir._cx_tool_names("alice"), frozenset())
        self.assertIn("opnsense", self.noir.effective_tool_names("owner"))
        self.ask(op="enable", id="opnsense", on=False)
        self.assertNotIn("opnsense", self.noir.effective_tool_names("owner"))
        self.assertIn("not connected", self.noir._cx_execute("opnsense", {"action": "opnsense_status"}, "owner"))
        # An import cannot bring connections or permissions.
        self.assertNotIn("connections", self.noir._NOIR_SAFE_SETTINGS)
        self.assertNotIn("nc_url", self.noir._NOIR_SAFE_SETTINGS)

    def test_a_tool_that_was_switched_off_stays_off(self):
        self.noir._vault_seal("owner", self.noir.GH_TOKEN_NAME, "api_key", "ghp_" + "a" * 36)
        self.assertTrue(self.noir._cx_get("owner", "github")["enabled"])
        self.noir.set_setting("tools_disabled", '["github_repos"]', "owner")
        self.assertFalse(self.noir._cx_get("owner", "github")["enabled"])

    def gate(self, args, decide="approve", chat="c1", turn=None):
        asked, turn = [], {} if turn is None else turn

        def event(_kind, data):
            asked.append(data["approval"])
            threading.Thread(target=lambda: self.request("/api/cmd-approvals", cookie=self.owner,
                                                         body={"id": data["approval"]["id"], "action": decide})).start()
        return self.noir._cx_gate("opnsense", args, "owner", chat, turn, None, event), asked

    def test_questions(self):
        self.serve()
        self.firewall()
        noir = self.noir
        rule = {"action": "firewall/filter/toggle_rule", "args": '{"uuid":"u1","enabled":"0"}'}
        self.assertEqual(self.gate({"action": "opnsense_status"}), (None, []))
        self.assertEqual(self.gate({"action": "find", "text": "alias"}), (None, []))
        refusal, asked = self.gate(dict(rule), "deny")
        self.assertIn("denied", refusal)
        self.assertEqual((asked[0]["service"], asked[0]["lasting"]), ("OPNsense", True))
        for part in ("Change", "toggle_rule", '"uuid": "u1"', '"enabled": "0"'):
            self.assertIn(part, asked[0]["preview"])
        # Without the mark of the gate nothing that needs a question runs.
        self.seen.clear()
        self.assertIn("approval", noir._cx_execute("opnsense", dict(rule), "owner"))
        self.assertIn("approval", noir._cx_execute("opnsense", dict(rule), "owner"))
        self.assertEqual(self.seen, [])
        args = dict(rule)
        self.assertIsNone(self.gate(args)[0])
        self.assertNotIn("Error", noir._cx_execute("opnsense", args, "owner"))
        self.assertEqual(self.seen[0][:2], ("POST", "/api/firewall/filter/toggle_rule/u1/0"))
        # Once is once; for 15 minutes counts for this action in this chat.
        self.assertEqual(len(self.gate(dict(rule))[1]), 1)
        self.assertEqual(len(self.gate(dict(rule), "approve_minutes")[1]), 1)
        self.assertEqual(self.gate(dict(rule)), (None, []))
        self.assertEqual(len(self.gate(dict(rule), chat="c2")[1]), 1)
        self.assertEqual(len(self.gate({"action": "firewall/filter/set_rule", "args": '{"uuid":"u1"}'})[1]), 1)
        # Deleting is asked about every time.
        gone = {"action": "firewall/filter/del_rule", "args": '{"uuid":"u1"}'}
        for _ in range(2):
            _refusal, asked = self.gate(dict(gone), "approve")
            self.assertEqual((len(asked), asked[0]["lasting"]), (1, False))
        # What is off is not even asked about, and the direct way is no way around.
        status, _ = self.ask(op="permissions", id="opnsense", permissions={"kinds": {"d": "off"}, "areas": {"DNS": "off"}})
        self.assertEqual(status, 200)
        for args in (gone, {"action": "request", "args": '{"method":"POST","path":"/firewall/filter/DEL_RULE/u1"}'},
                     {"action": "unbound/settings/get"}, {"action": "request", "args": '{"path":"/unbound/settings/get"}'}):
            refusal, asked = self.gate(dict(args))
            self.assertIn("does not allow", refusal)
            self.assertEqual(asked, [])
        # A no counts for the rest of the turn.
        turn = {}
        self.gate(dict(rule), "deny", "c3", turn)
        self.assertEqual(self.gate(dict(rule), "approve", "c3", turn)[1], [])

    def test_a_model_uses_a_connection(self):
        """From the offer to the approval and the answer, with a model that speaks over HTTP."""
        self.serve()
        self.firewall()
        call = {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "opnsense", "arguments": json.dumps(
            {"action": "firewall/filter/toggle_rule", "args": '{"uuid":"u1"}'})}}]}
        models = next(c for c in vars(test_tasks).values() if isinstance(c, type) and issubclass(c, unittest.TestCase) and "ask" in vars(c))
        helper = models("ask")
        helper.noir, helper.owner = self.noir, self.owner
        type(helper).request, type(helper).login = type(self).request, type(self).login
        models.setUp(helper)
        self.addCleanup(helper.models.server_close)
        self.addCleanup(helper.models.shutdown)
        helper.plan = {"main": [[call], [{"content": "Done"}]]}
        self.answer = lambda *a: {"result": "top-secret saved"}
        self.seen.clear()
        done = threading.Event()

        def approve():
            while not done.wait(0.05):
                for item in self.request("/api/cmd-approvals", cookie=self.owner)[1]["approvals"]:
                    self.request("/api/cmd-approvals", cookie=self.owner, body={"id": item["id"], "action": "approve"})
        threading.Thread(target=approve, daemon=True).start()
        self.assertEqual(200, helper.ask({"name": "Rule", "cron": "* * * * *", "prompt": "Switch it"})[0])
        fired, = helper.tick()
        done.set()
        self.assertTrue(fired["ok"], fired)
        self.assertEqual(helper.asked[-1]["messages"][-1]["content"], '{"result":"••• saved"}')
        offered = {t["function"]["name"]: t["function"]["description"] for t in helper.asked[0]["tools"]}
        self.assertIn("firewall/filter/toggle_rule", offered["opnsense"])
        self.assertIn("Switched off by the user: access and secrets", offered["opnsense"])
        self.assertNotIn("opnsense_status", offered)
        self.assertEqual([s[:2] for s in self.seen], [("POST", "/api/firewall/filter/toggle_rule/u1")])

    def test_which_addresses_are_fine(self):
        net = self.noir._cx()[2]
        for bad in ("ftp://x", "http://", "https://a@b", "https://x/?q=1", "https://x y", "https://x:0", "javascript:alert(1)"):
            with self.assertRaises(net.NetError, msg=bad):
                net.address(bad)
        self.assertEqual(net.address(" box.lan:8443/ "), "https://box.lan:8443")
        for host, tls in (("169.254.169.254", True), ("0.0.0.0", True), ("8.8.8.8", False), ("::ffff:169.254.169.254", True)):
            with self.assertRaises(net.NetError, msg=host):
                net.dial(host, 80, tls)
        self.assertTrue(net.dial("100.64.1.2", 80, False))
        with self.assertRaises(net.NetError):
            net.dial("127.0.0.1", 80, True, outside=True)


class Smtp(socketserver.StreamRequestHandler):
    """A server for sending that wants encryption and keeps what it gets."""
    def handle(self):
        server, secure, people = self.server, False, []

        def say(text):
            self.wfile.write(text.encode() + b"\r\n")
            self.wfile.flush()
        say("220 test")
        while line := self.rfile.readline().decode().strip():
            word = line.upper()
            server.lines.append((secure, line))
            if word.startswith("EHLO"):
                say("250-test\r\n250 " + ("AUTH PLAIN" if secure else server.offers))
            elif word == "STARTTLS":
                say("220 go")
                self.connection = server.context.wrap_socket(self.connection, server_side=True)
                self.rfile, self.wfile, secure = self.connection.makefile("rb"), self.connection.makefile("wb"), True
            elif word.startswith("AUTH"):
                say("235 ok" if base64.b64decode(line.split()[2]) == b"\0anna@example.org\0top-secret" else "535 no")
            elif word.startswith("RCPT"):
                people.append(line[8:])
                say("550 unknown" if "nobody@" in line else "250 ok")
            elif word == "DATA":
                say("354 go")
                data = b""
                while (row := self.rfile.readline()) != b".\r\n":
                    data += row
                server.mails.append((people, data.decode("ascii")))
                say("250 ok")
            else:
                say("250 ok")


class MailTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        cls.box, cls.net = cls.noir._cx_mail(), cls.noir._cx()[2]

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def serve(self, offers="STARTTLS"):
        server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Smtp)
        server.daemon_threads, server.offers, server.lines, server.mails = True, offers, [], []
        server.handle_error = lambda *a: None
        server.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        root = os.path.join(self.scratch.name, "fixture.")
        server.context.load_cert_chain(root + "crt", root + "key")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def test_addresses_of_servers(self):
        ok = self.box.address
        self.assertEqual(ok(" imap.Example.org ,smtp.example.org:587 "), "imap.example.org:993, smtp.example.org:587")
        self.assertEqual(ok("127.0.0.1:1143 127.0.0.1:1025"), "127.0.0.1:1143, 127.0.0.1:1025")
        for bad in ("", "a b c", "http://x", "x:0", "x:99999", "a@b", "x/../y", "x\r\ny z"):
            with self.assertRaises(self.net.NetError, msg=bad):
                ok(bad)
        for name in ("Büro & Co", "INBOX", "日本/語"):
            self.assertEqual(self.box.decode_folder(self.box.encode_folder(name)), name)
        self.assertEqual(self.box.encode_folder("Büro & Co"), "B&APw-ro &- Co")

    def send(self, server, trusted, **mail):
        address = "127.0.0.1:1, 127.0.0.1:%d" % server.server_address[1]
        box = self.box.Box({"address": address, "user": "anna@example.org", "secret": "top-secret"}, trusted,
                           datetime.datetime.now(datetime.timezone.utc), datetime.timezone.utc)
        with patch.object(self.box.time, "sleep"):
            return box.run({"do": "send", "to": "b@example.org", "subject": "s", "text": "t", **mail})

    def test_sending(self):
        server = self.serve()
        seen = self.net.fingerprint(ssl.PEM_cert_to_DER_cert(Path(self.scratch.name, "fixture.crt").read_text()))
        for trusted in ("", "AA:BB"):
            with self.assertRaises(self.net.NetError) as no:
                self.send(server, trusted)
            self.assertEqual(no.exception.kind, "certificate")
        said = self.send(server, seen, to="Bert Ü <b@example.org>", bcc=["c@example.org"], subject="Grüße\r\nBcc: evil@example.org", text="Zeile ü\n.\n")
        self.assertIn("Sent.", said)
        self.assertIn("copy", said)   # there is no server for reading in this test
        (people, text), = server.mails
        self.assertEqual(people, ["<b@example.org>", "<c@example.org>"])
        mail = email.message_from_string(text, policy=email.policy.default)
        self.assertEqual((mail["Subject"], mail["Bcc"], mail["To"]), ("Grüße Bcc: evil@example.org", None, "Bert Ü <b@example.org>"))
        for bad in ({"to": "nobody@example.org"}, {"to": "no address"}, {"to": "b@example.org\r\nX: y"}, {"to": ""}):
            with self.assertRaises(self.box.MailError, msg=bad):
                self.send(server, seen, **bad)
        self.assertEqual(len(server.mails), 1)
        # Nothing but the greeting ever goes out unencrypted, also when a server claims to have no encryption.
        plain = self.serve("AUTH PLAIN")
        with self.assertRaises(self.net.NetError):
            self.send(plain, seen)
        for one in (server, plain):
            self.assertEqual({line.split()[0].upper() for secure, line in one.lines if not secure} - {"EHLO", "STARTTLS"}, set())

    def test_the_servers_for_an_address(self):
        known = self.noir._cx()[0].index["mail"]
        self.assertEqual(len({d for p in known for d in p["domains"]}), sum(len(p["domains"]) for p in known))
        for p in known:
            self.assertTrue(p.get("servers") or p["hint"], p["name"])
            if p.get("servers"):
                self.assertEqual(len(self.box.servers(self.box.address(p["servers"]))), 2)
            if p.get("use"):
                self.assertIn(p["use"], self.noir._cx()[0].services)
        asked, opened = [], []
        answers = {}
        def request(method, url, **_):
            asked.append(url)
            if url not in answers: raise self.net.NetError("unreachable", "no")
            return 200, [], answers[url].encode()
        def opens(kind, host, port, trusted):
            opened.append((host, port))
            if (host, port) not in (("mail.example.org", 993), ("mail.example.org", 587)): raise self.net.NetError("unreachable", "no")
        with patch.object(self.net, "request", request), patch.object(self.box, "_open", opens):
            self.assertEqual(self.box.find("Anna@GMAIL.com", known), "imap.gmail.com:993, smtp.gmail.com:465")
            for refused in ("a@hotmail.com", "a@proton.me", "a@tuta.com", "anna", "a@", "a@localhost", "a@x.org/..", "a@1.2.3.4", "a@b c.org"):
                with self.assertRaises(self.box.MailError, msg=refused):
                    self.box.find(refused, known)
            self.assertEqual((asked, opened), ([], []))
            self.assertEqual(self.box.find("anna@example.org", known), "mail.example.org:993, mail.example.org:587")
            self.assertTrue(asked and not any("anna" in url for url in asked))
            answers["https://autoconfig.example.org/mail/config-v1.1.xml"] = """<clientConfig><emailProvider id="x">
                <incomingServer type="pop3"><hostname>pop.example.net</hostname><port>995</port><socketType>SSL</socketType></incomingServer>
                <incomingServer type="imap"><hostname>in.example.net</hostname><port>143</port><socketType>STARTTLS</socketType></incomingServer>
                <incomingServer type="imap"><hostname>in.example.net</hostname><port>993</port><socketType>SSL</socketType></incomingServer>
                <incomingServer type="imap"><hostname>also.example.net</hostname><port>993</port><socketType>SSL</socketType></incomingServer>
                <outgoingServer type="smtp"><hostname>plain.example.net</hostname><port>25</port><socketType>plain</socketType></outgoingServer>
                <outgoingServer type="smtp"><hostname>out.example.net</hostname><port>587</port><socketType>STARTTLS</socketType></outgoingServer>
                </emailProvider></clientConfig>"""
            opened.clear()
            self.assertEqual(self.box.find("anna@example.org", known), "in.example.net:993, out.example.net:587")
            self.assertEqual(opened, [])
        self.assertIsNone(self.box.published("<html>not that</html>"))

    def test_a_short_name_is_only_tried_where_it_is_known(self):
        self.assertEqual(self.box._names("imap.mail.me.com", "anna@icloud.com"), ["anna@icloud.com", "anna"])
        self.assertEqual(self.box._names("imap.example.org", "anna@example.org"), ["anna@example.org"])

    def test_a_saved_mail_connection_without_servers(self):
        server = self.serve()
        key = os.path.join(self.scratch.name, "vault.key")
        if not os.path.exists(key):
            Path(key).write_bytes(os.urandom(self.noir.VAULT_KEY_BYTES))
        cookie = self.login("owner")
        found = "127.0.0.1:1, 127.0.0.1:%d" % server.server_address[1]
        body = {"op": "save", "service": "email", "address": "", "user": "anna@example.org", "secret": "top-secret", "force": True, "label": "Auto"}
        with patch.object(self.noir, "_vault_key_candidates", lambda: [key]), patch.object(self.box, "find", lambda user, known: found):
            status, reply = self.request(API, cookie=cookie, body=body)[:2]
            self.assertEqual(status, 200, reply)
            mine, = [c for c in reply["connections"] if c["label"] == "Auto"]
            self.assertEqual((mine["address"], mine["ready"]), (found, True))
            self.request(API, cookie=cookie, body={"op": "remove", "id": mine["id"]})
        with patch.object(self.noir, "_vault_key_candidates", lambda: [key]):
            status, reply = self.request(API, cookie=cookie, body={**body, "user": "anna@hotmail.com"})[:2]
        self.assertEqual(status, 400)
        self.assertIn("Personal", reply["error"])

    def test_a_saved_mail_connection(self):
        server = self.serve()
        key = os.path.join(self.scratch.name, "vault.key")
        Path(key).write_bytes(os.urandom(self.noir.VAULT_KEY_BYTES))
        cookie = self.login("owner")
        body = {"op": "save", "service": "email", "address": "127.0.0.1:1 127.0.0.1:%d" % server.server_address[1],
                "user": "anna@example.org", "secret": "top-secret"}
        with patch.object(self.noir, "_vault_key_candidates", lambda: [key]), patch.object(self.box.time, "sleep"):
            status, reply = self.request(API, cookie=cookie, body=body)[:2]
            self.assertEqual((status, reply["can_save"]), (502, True))   # no server for reading here
            status, reply = self.request(API, cookie=cookie, body={**body, "force": True})[:2]
            self.assertEqual(status, 200, reply)
            self.noir._cx_change("owner", "email", certificate=self.net.fingerprint(ssl.PEM_cert_to_DER_cert(
                Path(self.scratch.name, "fixture.crt").read_text())))
            args = {"action": "send", "args": '{"to":"b@example.org","subject":"s"}', "text": "Hello"}
            self.assertIn("approval", self.noir._cx_execute("email", dict(args), "owner"))
            self.assertEqual(server.mails, [])
            self.noir._cx_change("owner", "email", permissions={"kinds": {"s": "allow"}})
            self.assertIn("Sent.", self.noir._cx_execute("email", dict(args), "owner"))
        self.assertEqual(len(server.mails), 1)

    def test_ids_and_quotes_cannot_carry_commands(self):
        for bad in ("1:*", "1 2", "1\r\nA LOGOUT", "", "x"):
            with self.assertRaises(self.box.MailError, msg=bad):
                self.box._ids(bad)
        self.assertEqual(self.box._quote('a"b\\'), '"a\\"b\\\\"')
        with self.assertRaises(self.box.MailError):
            self.box._quote("a\nb")


if __name__ == "__main__":
    unittest.main()
