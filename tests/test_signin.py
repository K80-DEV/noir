"""Second step and passkeys, with attacks that a stranger or a thief of a password could try."""
import base64
import contextlib
import hashlib
import json
import os
import sqlite3
import struct
import time
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding, rsa

import test_mobile_sync

PW, HOST = "fixture-password", "localhost"


def b64(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def cbor(x):
    def head(kind, n):
        return bytes([kind << 5 | n]) if n < 24 else bytes([kind << 5 | 24, n]) if n < 256 else bytes([kind << 5 | 25]) + n.to_bytes(2, "big")
    if isinstance(x, int):
        return head(0, x) if x >= 0 else head(1, -1 - x)
    if isinstance(x, bytes):
        return head(2, len(x)) + x
    if isinstance(x, str):
        return head(3, len(x.encode())) + x.encode()
    return head(5, len(x)) + b"".join(cbor(k) + cbor(v) for k, v in x.items())


class Device:
    """A passkey, as a phone would keep it."""

    def __init__(self, kind="ec", host=HOST):
        self.host, self.kid, self.kind, self.counter = host, os.urandom(16), kind, 0
        size = lambda n: n.to_bytes((n.bit_length() + 7) // 8, "big")
        if kind == "ec":
            self.key = ec.generate_private_key(ec.SECP256R1())
            n = self.key.public_key().public_numbers()
            self.cose = {1: 2, 3: -7, -1: 1, -2: n.x.to_bytes(32, "big"), -3: n.y.to_bytes(32, "big")}
        elif kind == "ed":
            self.key = ed25519.Ed25519PrivateKey.generate()
            self.cose = {1: 1, 3: -8, -1: 6, -2: self.key.public_key().public_bytes_raw()}
        else:
            self.key = rsa.generate_private_key(65537, 2048)
            n = self.key.public_key().public_numbers()
            self.cose = {1: 3, 3: -257, -1: size(n.n), -2: size(n.e)}

    def client(self, kind, challenge, origin):
        return json.dumps({"type": kind, "challenge": challenge, "origin": origin or "https://" + self.host, "crossOrigin": False}).encode()

    def auth(self, flags):
        return hashlib.sha256(self.host.encode()).digest() + bytes([flags]) + struct.pack(">I", self.counter)

    def create(self, challenge, origin=None, flags=0x45):
        auth = self.auth(flags) + b"\0" * 16 + struct.pack(">H", 16) + self.kid + cbor(self.cose)
        return {"clientDataJSON": b64(self.client("webauthn.create", challenge, origin)),
                "attestationObject": b64(cbor({"fmt": "none", "attStmt": {}, "authData": auth}))}

    def use(self, challenge, origin=None, flags=5, kind="webauthn.get"):
        client, auth = self.client(kind, challenge, origin), self.auth(flags)
        data = auth + hashlib.sha256(client).digest()
        sign = self.key.sign(data) if self.kind == "ed" else self.key.sign(data, ec.ECDSA(hashes.SHA256())) if self.kind == "ec" \
            else self.key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        return {"id": b64(self.kid), "clientDataJSON": b64(client), "authenticatorData": b64(auth), "signature": b64(sign)}


class SignInTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = test_mobile_sync.MobileSyncTest
        cls.addClassCleanup(cls.base.doClassCleanups)
        cls.base.setUpClass()
        cls.noir = cls.base.noir

    def setUp(self):
        noir = self.noir
        patcher = patch.object(noir, "_rate_allow", self.rate)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.spent = {}
        host = patch.object(noir, "_si_host", lambda h: HOST)
        host.start()
        self.addCleanup(host.stop)
        for name in ("alice", "bob", "owner"):
            noir._si_reset(name)
        self.clock = time.time()
        now = patch.object(noir.time, "time", lambda: self.clock)
        now.start()
        self.addCleanup(now.stop)
        self.cookie = self.login("alice")[2]

    def rate(self, bucket, capacity, refill, peek=False):
        """The real rule without the refill."""
        if bucket.startswith("login|"):
            return True
        used = self.spent.get(bucket, 0)
        if not peek and used < capacity:
            self.spent[bucket] = used + 1
        return used < capacity

    def post(self, path, body=None, cookie=None):
        return self.base.request(path, cookie=cookie, body=body or {})

    def login(self, name, cookie=None, **more):
        status, answer, cookies = self.post("/api/login", {"username": name, "password": PW, **more}, cookie)
        return status, answer, (cookies or "").split(";")[0]

    def own(self, action, cookie=None, **body):
        return self.post("/api/account/signin/" + action, body, cookie or self.cookie)[:2]

    def turn_on(self, name="alice"):
        cookie = self.login(name)[2]
        status, answer = self.own("app-start", cookie, password=PW)
        self.assertEqual(200, status, answer)
        secret = answer["secret"].replace(" ", "")
        self.assertIn(secret, answer["link"])
        status, answer = self.own("app-finish", cookie, code=self.code(secret))
        self.assertEqual(200, status, answer)
        self.clock += 30
        return secret, answer["codes"]

    def code(self, secret, step=0):
        return self.noir._si_code(secret, int(self.clock // 30) + step)

    def add_key(self, device, name="alice", **confirm):
        cookie = self.login(name)[2] if name != "alice" else self.cookie
        status, answer = self.own("passkey-start", cookie, password=PW, **confirm)
        self.assertEqual(200, status, answer)
        return self.own("passkey-add", cookie, name="Phone", **device.create(answer["challenge"]))

    def challenge(self):
        return self.post("/api/login/passkey-start")[1]["challenge"]

    def test_codes_as_in_the_standard(self):
        secret = base64.b32encode(b"12345678901234567890").decode()          # RFC 6238, appendix B, the last six digits
        for when, code in ((59, "287082"), (1111111109, "081804"), (1111111111, "050471"), (1234567890, "005924"), (2000000000, "279037")):
            self.assertEqual(code, self.noir._si_code(secret, when // 30))

    def test_password_and_code(self):
        secret, recovery = self.turn_on()
        status, answer, cookie = self.login("alice")
        self.assertEqual((401, "", ["code", "recovery"]), (status, cookie, answer["second"]["ways"]))
        ticket = answer["second"]["ticket"]
        wrong = "%06d" % ((int(self.code(secret)) + 1) % 1000000)
        self.assertEqual(401, self.post("/api/login/second", {"ticket": ticket, "code": wrong})[0])
        good = self.code(secret)
        status, answer, cookie = self.post("/api/login/second", {"ticket": ticket, "code": good[:3] + " " + good[3:]})
        self.assertEqual((200, "alice"), (status, answer["username"]))
        self.assertEqual("alice", self.base.request("/api/me", cookie=cookie.split(";")[0])[1]["username"])
        # The same code or ticket again, for example read over the shoulder.
        self.assertEqual(401, self.post("/api/login/second", {"ticket": ticket, "code": self.code(secret, 1)})[0])
        again = self.login("alice")[1]["second"]["ticket"]
        self.assertEqual(401, self.post("/api/login/second", {"ticket": again, "code": good})[0])
        # A recovery code works once.
        self.assertEqual(200, self.post("/api/login/second", {"ticket": again, "code": recovery[0].upper()})[0])
        again = self.login("alice")[1]["second"]["ticket"]
        self.assertEqual(401, self.post("/api/login/second", {"ticket": again, "code": recovery[0]})[0])
        self.assertEqual(200, self.login("bob")[0])
        self.assertEqual(401, self.post("/api/login/second", {"ticket": again, "code": None})[0])
        self.assertEqual(401, self.post("/api/login/second", {"ticket": ["x"], "code": good})[0])
        self.assertEqual(400, self.post("/api/login/second", {"ticket": again, "code": good, "app": "short"})[0])

    def test_guessing_ends(self):
        secret, _ = self.turn_on()
        checked = 0
        for _ in range(3):
            ticket = self.login("alice")[1]["second"]["ticket"]
            answers = [self.post("/api/login/second", {"ticket": ticket, "code": "00000a"})[1] for _ in range(6)]
            checked += sum("not right" in a["error"] for a in answers)
            self.assertTrue(answers[-1]["again"])
        self.assertEqual(10, checked)          # five for each password, ten altogether
        ticket = self.login("alice")[1]["second"]["ticket"]
        self.assertEqual(429, self.post("/api/login/second", {"ticket": ticket, "code": self.code(secret)})[0])

    def test_a_ticket_of_somebody_else_or_an_old_one(self):
        secret, _ = self.turn_on()
        bobs, _ = self.turn_on("bob")
        ticket = self.login("alice")[1]["second"]["ticket"]
        self.assertEqual(401, self.post("/api/login/second", {"ticket": ticket, "code": self.code(bobs)})[0])
        with patch.object(self.noir.time, "monotonic", lambda t=time.monotonic(): t + 301):
            self.assertEqual(401, self.post("/api/login/second", {"ticket": ticket, "code": self.code(secret)})[0])

    def test_a_trusted_device(self):
        secret, _ = self.turn_on()
        ticket = self.login("alice")[1]["second"]["ticket"]
        import http.client
        client = http.client.HTTPSConnection("127.0.0.1", self.base.server.server_port, timeout=5, context=self.base.trust)
        with contextlib.closing(client):
            client.request("POST", "/api/login/second", json.dumps({"ticket": ticket, "code": self.code(secret), "trust": True}))
            cookies = client.getresponse().msg.get_all("Set-Cookie")
        trusted = next(c for c in cookies if c.startswith("noir-trusted="))
        self.assertIn("HttpOnly", trusted)
        trusted = trusted.split(";")[0]
        self.assertEqual(200, self.login("alice", trusted)[0])
        name, until, proof = trusted.split(".")
        self.assertEqual(401, self.login("alice", "%s.%d.%s" % (name, int(until) + 9999, proof))[0])
        self.turn_on("bob")
        self.assertEqual(401, self.login("bob", trusted)[0])
        self.clock += 30 * 86400 + 60
        self.assertEqual(401, self.login("alice", trusted)[0])

    def test_passkeys_of_every_kind(self):
        for kind in ("ec", "ed", "rsa"):
            device = Device(kind)
            self.assertEqual(200, self.add_key(device)[0])
            answer = device.use(self.challenge())
            status, body, cookie = self.post("/api/login/passkey", answer)
            self.assertEqual((200, "alice"), (status, body["username"]))
            self.assertEqual(200, self.base.request("/api/account/signin", cookie=cookie.split(";")[0])[0])
            self.assertEqual(401, self.post("/api/login/passkey", answer)[0])        # recorded and sent again
        self.assertEqual(3, len(self.base.request("/api/account/signin", cookie=self.cookie)[1]["passkeys"]))

    def test_passkeys_that_must_fail(self):
        device, other = Device(), Device()
        self.assertEqual(200, self.add_key(device)[0])
        refuse = lambda answer: self.assertEqual(401, self.post("/api/login/passkey", answer)[0], answer)
        refuse(device.use(self.challenge(), origin="https://localhost.evil.example"))
        refuse(device.use(self.challenge(), origin="http://evil.example"))
        refuse(device.use(self.challenge(), flags=1))                                   # nobody checked who holds the phone
        refuse(device.use(self.challenge(), kind="webauthn.create"))
        refuse(device.use(b64(os.urandom(32))))
        refuse({**device.use(self.challenge()), "signature": other.use(self.challenge())["signature"]})
        refuse(other.use(self.challenge()))
        refuse({**other.use(self.challenge()), "id": b64(device.kid)})
        confirm = self.own("ask")[1]["challenge"]                                      # meant for something else
        refuse(device.use(confirm))
        for broken in ({}, {"id": 1}, {"id": "ä"}, {"id": b64(device.kid)}, {**device.use(self.challenge()), "authenticatorData": "AA"},
                       {**device.use(self.challenge()), "clientDataJSON": b64(b"[]")}):
            refuse(broken)
        device.counter = 7
        self.assertEqual(200, self.post("/api/login/passkey", device.use(self.challenge()))[0])
        refuse(device.use(self.challenge()))                                            # a copy that counts the same
        device.counter = 8
        with contextlib.closing(sqlite3.connect(self.noir.REGISTRY_PATH)) as db, db:
            db.execute("UPDATE users SET status='suspended' WHERE username='alice'")
        try:
            self.assertEqual(403, self.post("/api/login/passkey", device.use(self.challenge()))[0])
        finally:
            with contextlib.closing(sqlite3.connect(self.noir.REGISTRY_PATH)) as db, db:
                db.execute("UPDATE users SET status='active' WHERE username='alice'")

    def test_adding_a_passkey(self):
        device, bob = Device(), self.login("bob")[2]
        start = lambda: self.own("passkey-start", password=PW)[1]["challenge"]
        self.assertEqual(403, self.own("passkey-start", password="wrong")[0])
        self.assertEqual(403, self.own("passkey-start")[0])
        self.assertEqual(400, self.own("passkey-add", bob, **device.create(start()))[0])
        self.assertEqual(400, self.own("passkey-add", **device.create(start(), origin="https://evil.example"))[0])
        self.assertEqual(400, self.own("passkey-add", **device.create(start(), flags=0x41))[0])
        self.assertEqual(400, self.own("passkey-add", **device.create(self.challenge()))[0])
        for junk in (b"", b"\xff", b"\xbf", b"\x9b" + b"\xff" * 8, b"\x81" * 5000, cbor({"authData": b"x" * 60}), cbor({"authData": 5})):
            self.assertEqual(400, self.own("passkey-add", **{**device.create(start()), "attestationObject": b64(junk)})[0])
        self.assertEqual([], self.noir._si_keys("alice"))
        self.assertEqual(200, self.own("passkey-add", **device.create(start()))[0])
        self.assertEqual(409, self.own("passkey-add", **device.create(start()))[0])
        self.assertEqual(403, self.own("passkey-remove", bob, password="x", id=b64(device.kid))[0])
        self.own("passkey-remove", bob, password=PW, id=b64(device.kid))
        self.assertEqual(1, len(self.noir._si_keys("alice")))

    def test_changes_need_the_second_step_too(self):
        device = Device()
        self.assertEqual(200, self.add_key(device)[0])
        secret, _ = self.turn_on()
        for action in ("app-start", "passkey-start", "off", "codes", "passkey-remove"):
            self.assertEqual(403, self.own(action, password=PW, id=b64(device.kid))[0], action)
            self.spent.clear()
        self.assertTrue(self.noir._si_on("alice"))
        self.assertEqual(200, self.own("codes", password=PW, passkey=device.use(self.own("ask")[1]["challenge"]))[0])
        self.assertEqual(403, self.own("codes", password=PW, passkey=device.use(self.challenge()))[0])
        self.assertEqual(200, self.own("off", password=PW, code=self.code(secret))[0])
        self.assertEqual(200, self.login("alice")[0])
        self.assertFalse(self.base.request("/api/account/signin", cookie=self.cookie)[1]["on"])
        self.assertEqual(401, self.post("/api/account/signin/off", {"password": PW})[0])

    def test_only_passkeys(self):
        self.assertEqual(409, self.own("passkey-only", password=PW)[0])
        device = Device()
        self.add_key(device)
        codes = self.own("passkey-only", password=PW)[1]["codes"]
        second = self.login("alice")[1]["second"]
        self.assertEqual(["passkey", "recovery"], second["ways"])
        self.assertEqual(401, self.post("/api/login/second", {"ticket": second["ticket"], "code": "123456"})[0])
        self.assertEqual(409, self.own("passkey-remove", password=PW, code=codes[0], id=b64(device.kid))[0])
        self.assertEqual(200, self.post("/api/login/second", {"ticket": second["ticket"], "code": codes[1]})[0])

    def test_the_app_through_the_browser(self):
        device = Device()
        self.add_key(device)
        proof = b64(os.urandom(32))
        wish = b64(hashlib.sha256(proof.encode()).digest())
        status, answer, cookie = self.post("/api/login/passkey", {**device.use(self.challenge()), "app": wish})
        self.assertEqual((200, None), (status, cookie))                # the browser itself is not signed in
        self.assertEqual({"ok", "app_code"}, set(answer))
        self.assertEqual(401, self.post("/api/login/app", {"code": answer["app_code"], "verifier": "guess"})[0])
        self.assertEqual(401, self.post("/api/login/app", {"code": answer["app_code"], "verifier": proof})[0])      # one try only
        self.turn_on()
        second = self.login("alice", app=wish)[1]["second"]
        secret = self.noir._si_row("alice")["secret"]
        code = self.post("/api/login/second", {"ticket": second["ticket"], "code": self.code(secret), "app": wish})[1]["app_code"]
        status, answer, cookie = self.post("/api/login/app", {"code": code, "verifier": proof})
        self.assertEqual((200, "alice"), (status, answer["username"]))
        self.assertTrue(cookie.startswith("cairn-session="))

    def test_a_new_password(self):
        noir, kept = self.noir, self.noir.registry_get_user("alice")
        def back():
            with noir._reg_db() as db:
                db.execute("UPDATE users SET salt=?, pw_hash=? WHERE id=?", (kept["salt"], kept["pw_hash"], kept["id"]))
        self.addCleanup(back)
        here, other, new = self.login("alice")[2], self.login("alice")[2], "a much better password"
        change = lambda **b: self.post("/api/account/password", b, here)
        self.assertEqual(403, change(old="wrong", new=new)[0])
        self.assertEqual(400, change(old=PW, new="short")[0])
        status, _, cookie = change(old=PW, new=new)
        self.assertEqual(200, status)
        me = lambda c: self.base.request("/api/me", cookie=c)[1].get("authenticated")
        self.assertEqual([True, False, False], [bool(me(c)) for c in (cookie.split(";")[0], here, other)])
        self.assertNotEqual(200, self.login("alice")[0])
        path = "/api/users/%s/password-reset" % kept["id"]
        self.assertEqual(403, self.post(path, {}, self.login("bob")[2])[0])
        status, answer, _ = self.post(path, {}, self.login("owner")[2])
        self.assertEqual(200, status)
        self.assertEqual(200, self.post("/api/login", {"username": "alice", "password": answer["temp_password"]})[0])

    def test_the_owner_can_help(self):
        self.add_key(Device())
        self.turn_on()
        user = self.noir.registry_get_user("alice")["id"]
        path = "/api/users/%s/second-step-reset" % user
        self.assertEqual(403, self.post(path, {}, self.login("bob")[2])[0])
        owner = self.login("owner")[2]
        self.assertEqual(200, self.post(path, {}, owner)[0])
        self.assertEqual(200, self.login("alice")[0])
        self.assertEqual([], self.noir._si_keys("alice"))
        self.assertEqual(404, self.post("/api/users/%s/second-step-reset" % self.noir.registry_get_user("owner")["id"], {}, owner)[0])
        self.assertEqual((0, 2), (self.noir._si_cli(["x", "--reset-second-step", "owner"]), self.noir._si_cli(["x", "--reset-second-step", "nobody"])))


if __name__ == "__main__":
    unittest.main()
