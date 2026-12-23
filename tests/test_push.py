"""Push messages for the app: encryption, who gets them, and where NOIR may send them."""
import base64
import http.server
import json
import queue
import threading
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

import test_mobile_sync

PUSH = "/api/mobile-sync/v1/push"


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def derive(secret, salt, info, size):
    return HKDF(algorithm=hashes.SHA256(), length=size, salt=salt, info=info).derive(secret)


class Phone:
    """What the app does with its keys, written from RFC 8291 and not from the code under test."""

    def __init__(self):
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.public = self.key.public_key().public_bytes(
            serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.auth = b"0123456789abcdef"

    def body(self, endpoint, **more):
        return {"endpoint": endpoint, "p256dh": b64(self.public), "auth": b64(self.auth), **more}

    def read(self, data):
        salt, size, sender, sealed = data[:16], data[20], data[21:86], data[86:]
        assert size == 65
        shared = self.key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))
        secret = derive(shared, self.auth, b"WebPush: info\0" + self.public + sender, 32)
        plain = AESGCM(derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)).decrypt(
            derive(secret, salt, b"Content-Encoding: nonce\0", 12), sealed, None).rstrip(b"\0")
        assert plain[-1:] == b"\x02"
        return json.loads(plain[:-1])


class PushTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        noir = self.noir
        self.got, self.answers = queue.Queue(), []
        case = self

        class Provider(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                case.got.put((self.path, dict(self.headers), self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(case.answers.pop(0) if case.answers else 201)
                self.send_header("Location", "/elsewhere")
                self.end_headers()

            def log_message(self, *args):
                pass

        self.provider = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=self.provider.serve_forever, daemon=True).start()
        self.addCleanup(self.provider.server_close)
        self.addCleanup(self.provider.shutdown)
        self.host = "127.0.0.1:%d" % self.provider.server_port
        self.endpoint = "http://%s/up?id=1" % self.host
        self.owner = self.login("owner")
        self.phone = Phone()
        with noir._reg_db() as db:
            db.execute("DELETE FROM push_devices")
        noir.set_setting(noir._PUSH_HOSTS_KEY, "", noir.DAEMON_OWNER)
        noir._push_tested.clear()

    def register(self, cookie=None, endpoint=None, **more):
        return self.request(PUSH, cookie=cookie or self.owner, body=self.phone.body(endpoint or self.endpoint, **more))[:2]

    def allow(self, host=None, allow=True, cookie=None):
        return self.request("/api/push", cookie=cookie or self.owner, body={"host": host or self.host, "allow": allow})[:2]

    def test_example_of_rfc_8291(self):
        key = ec.derive_private_key(int.from_bytes(unb64("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"), "big"), ec.SECP256R1())
        sealed = self.noir._push_encrypt(
            b"When I grow up, I want to be a watermelon\x02",
            unb64("BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"),
            unb64("BTBZMqHH6r4Tts7J_aSIgg"), key, unb64("DGv6ra1nlYgDCS1FRnbzlw"))
        self.assertEqual(b64(sealed),
                         "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVBSt2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN")

    def test_command_reaches_the_phone_encrypted_and_signed(self):
        noir = self.noir
        server_key = self.request(PUSH, cookie=self.owner)[1]["key"]
        self.assertEqual(self.allow()[0], 200)
        self.assertEqual(self.register(), (200, {"registered": True}))
        sizes = set()
        for preview in ("command: ls", "command: " + "\u00fc" * 200, "x" * 6000):
            item = {"tool": "bash", "user": "owner", "ts": time.time(), "preview": preview}
            noir._push_command("a1", item)
            path, headers, body = self.got.get(timeout=5)
            sizes.add(len(body))
            self.assertLessEqual(len(body), 4096)
            message = self.phone.read(body)
            self.assertEqual(message.get("preview"), preview if len(preview) < 3000 else None)
            self.assertEqual((path, message["id"], message["type"]), ("/up?id=1", "a1", "command"))
            self.assertEqual((headers["Content-Encoding"], headers["Urgency"]), ("aes128gcm", "high"))
            self.assertTrue(290 <= int(headers["TTL"]) <= 300)
            token, _, shown = headers["Authorization"].removeprefix("vapid t=").partition(", k=")
            self.assertEqual(shown, server_key)
            head, claims, signature = token.split(".")
            raw = unb64(signature)
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), unb64(shown)).verify(
                encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big")),
                (head + "." + claims).encode(), ec.ECDSA(hashes.SHA256()))
            claims = json.loads(unb64(claims))
            self.assertEqual(claims["aud"], "http://" + self.host)
            self.assertEqual(set(claims), {"aud", "exp"})
        self.assertEqual(len(sizes), 1, "the size must not tell how long a command is")
        self.assertEqual(noir._PUSH_KEY_PATH.stat().st_mode & 0o777, 0o600)

    def test_the_gate_announces_a_waiting_command(self):
        noir = self.noir
        self.allow(), self.register()
        turn = {"outside": True}
        name = sorted(noir.COMMAND_TOOLS)[0]
        run = threading.Thread(target=noir._command_gate, args=(name, {"command": "id"}, "owner", "c", turn, None, lambda *a: None))
        run.start()
        message = self.phone.read(self.got.get(timeout=5)[2])
        self.assertEqual((message["tool"], message["preview"]), (name, "command: id"))
        self.assertEqual(self.request("/api/cmd-approvals", cookie=self.owner, body={"id": message["id"], "action": "deny"})[0], 200)
        run.join(5)
        self.assertFalse(run.is_alive())

    def test_only_those_who_may_decide_get_messages(self):
        noir = self.noir
        alice = self.login("alice")
        self.assertEqual(self.register(cookie=alice)[0], 403)
        self.assertEqual(self.request(PUSH, cookie="none=1")[0], 401)
        self.assertEqual(self.request("/api/push", cookie=alice)[0], 403)
        self.assertEqual(self.allow(cookie=alice)[0], 403)
        if noir.registry_get_user("adam") is None:
            noir.registry_create_user("adam", "fixture-password", "Adam", "NOIR", "adam", role="admin", status="active")
        adam = self.login("adam")
        self.allow()
        self.assertEqual(self.register(cookie=adam)[1], {"registered": True})
        tool = sorted(noir.COMMAND_TOOLS)[0]
        noir._push_command("other", {"tool": tool, "user": "owner", "ts": time.time(), "preview": "x"})
        noir._push_command("own", {"tool": tool, "user": "adam", "ts": time.time(), "preview": "x"})
        self.assertEqual(self.phone.read(self.got.get(timeout=5)[2])["id"], "own")
        time.sleep(0.3)
        self.assertTrue(self.got.empty())

    def test_messages_end_with_the_session(self):
        noir = self.noir
        item = {"tool": "bash", "user": "owner", "ts": time.time(), "preview": "x"}
        self.allow(), self.register()
        noir.session_delete(self.owner.split("cairn-session=")[1].split(";")[0])
        with noir._reg_db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM push_devices").fetchone()[0], 0)
        self.owner = self.login("owner")
        self.register()
        self.assertEqual(self.request(PUSH + "/remove", cookie=self.owner, body={})[0], 200)
        self.assertFalse(self.request(PUSH, cookie=self.owner)[1]["registered"])
        self.register()
        with noir._reg_db() as db:
            db.execute("UPDATE sessions SET last_seen=1")
        noir._push_command("a", item)
        time.sleep(0.3)
        self.assertTrue(self.got.empty())

    def test_own_network_needs_the_owner(self):
        noir = self.noir
        status, reply = self.register()
        self.assertEqual((status, reply["registered"], reply["host"], reply["can_allow"]), (200, False, self.host, True))
        self.assertFalse(self.register(allow_host="other:1")[1]["registered"])
        self.assertEqual(self.register(allow_host=self.host)[1], {"registered": True})
        self.assertEqual(self.request("/api/push", cookie=self.owner)[1]["hosts"], [self.host])
        if noir.registry_get_user("adam") is None:
            noir.registry_create_user("adam", "fixture-password", "Adam", "NOIR", "adam", role="admin", status="active")
        adam = self.login("adam")
        self.assertEqual(self.allow(allow=False)[1]["hosts"], [])
        reply = self.register(cookie=adam, allow_host=self.host)[1]
        self.assertEqual((reply["registered"], reply["can_allow"]), (False, False))
        # A removed host gets nothing more, not even for a phone that is already registered.
        self.assertIn("own network", self.request(PUSH + "/test", cookie=self.owner, body={})[1]["error"])
        self.assertTrue(self.got.empty())
        for bad in ("", "a/b", "user@host", "host:99999", "ho st", None, "a?b"):
            self.assertEqual(self.request("/api/push", cookie=self.owner, body={"host": bad, "allow": True})[0], 400, bad)
        self.assertEqual(self.allow("Cloud.Example.LAN")[1]["hosts"], ["cloud.example.lan:443"])

    def test_addresses_that_are_never_allowed(self):
        noir = self.noir

        def target(url, *addresses):
            with patch("socket.getaddrinfo", lambda *a, **k: [(0, 0, 0, "", (x, 0)) for x in addresses]):
                return noir._push_target(url)

        self.assertEqual(target("https://push.example/x", "8.8.8.8")[1:], (443, "8.8.8.8"))
        noir.set_setting(noir._PUSH_HOSTS_KEY, json.dumps(["push.example:443", "push.example:80", "push.example:%d" % noir.PORT]), noir.DAEMON_OWNER)
        self.assertEqual(target("https://push.example/x", "100.64.1.2")[2], "100.64.1.2")
        for url, *found in (
                ("https://push.example/x", "169.254.169.254"), ("https://push.example/x", "::ffff:169.254.169.254"),
                ("https://push.example/x", "8.8.8.8", "169.254.169.254"), ("https://push.example/x", "0.0.0.0"),
                ("https://push.example/x", "fe80::1"), ("http://push.example/x", "8.8.8.8"),
                ("https://push.example:%d/x" % noir.PORT, "127.0.0.1"), ("https://other.example/x", "8.8.8.8", "10.0.0.1"),
                ("https://other.example/x", "100.64.1.2"), ("https://a@push.example/x", "8.8.8.8"),
                ("ftp://push.example/x", "8.8.8.8"), ("https://push.example/x\r\nX: y", "8.8.8.8"), ("https:///x", "8.8.8.8")):
            with self.assertRaises(noir._PushError, msg=(url, found)):
                target(url, *found)

    def test_failures_are_kept_for_the_user(self):
        noir = self.noir
        self.allow(), self.register()

        def test():
            noir._push_tested.clear()
            return self.request(PUSH + "/test", cookie=self.owner, body={})[1]

        self.assertEqual(test(), {"ok": True, "error": None})
        self.assertEqual(self.phone.read(self.got.get(timeout=5)[2]), {"type": "test"})
        self.assertEqual(self.request(PUSH + "/test", cookie=self.owner, body={})[0], 429)
        self.answers = [302]
        self.assertIn("HTTP 302", test()["error"])
        self.assertEqual(self.got.get(timeout=5)[0], "/up?id=1")
        self.assertTrue(self.got.empty(), "a redirect must not be followed")
        self.assertIn("HTTP 302", self.request(PUSH, cookie=self.owner)[1]["error"])
        self.answers = [503, 201]
        with patch.object(noir.time, "sleep"):
            device = noir._push_devices()[0]
            noir._push_deliver(device, {"type": "test"}, time.time() + 300)
        self.assertEqual(self.got.qsize(), 2)
        self.assertIsNone(self.request(PUSH, cookie=self.owner)[1]["error"])
        self.answers = [410]
        self.assertIn("removed", test()["error"])
        self.assertFalse(self.request(PUSH, cookie=self.owner)[1]["registered"])
        for wrong in ({"p256dh": b64(b"\x04" + bytes(64))}, {"auth": "short"}, {"p256dh": None}, {"endpoint": 5}):
            self.assertEqual(self.register(**wrong)[0] if "endpoint" not in wrong else
                             self.request(PUSH, cookie=self.owner, body={**self.phone.body("x"), **wrong})[0], 400, wrong)


if __name__ == "__main__":
    unittest.main()
