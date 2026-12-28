# Second step and passkeys. A part of NOIR: noir.py says how the parts belong together.

# --- Signing in: second step and passkeys -------------------------------------
# After the password, an account can ask for a code from an authenticator app (RFC 6238), a passkey or
# a recovery code. A passkey (WebAuthn) signs in without the password; the device asks for the finger,
# the face or its PIN, so it counts as both steps.
import base64 as _si_b64  # noqa: E402
import struct as _si_struct  # noqa: E402

_SI_TRUST_AGE = 30 * 86400
_SI_MAX_KEYS = 20
_si_lock = Lock()
_si_waiting = {}          # secret handed out -> {"kind", "user", "until", ...}; gone after a restart


def _si_tables(db):
    # The authenticator secret is as readable as this file is; backups and the disk protect it.
    db.execute("CREATE TABLE IF NOT EXISTS second_step (username TEXT PRIMARY KEY COLLATE NOCASE, secret TEXT, pending TEXT,"
               " enabled INTEGER NOT NULL DEFAULT 0, last_step INTEGER NOT NULL DEFAULT 0, stamp TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS recovery_codes (username TEXT NOT NULL COLLATE NOCASE, hash TEXT NOT NULL,"
               " PRIMARY KEY(username, hash))")
    db.execute("CREATE TABLE IF NOT EXISTS passkeys (id TEXT PRIMARY KEY, username TEXT NOT NULL COLLATE NOCASE, name TEXT NOT NULL,"
               " host TEXT NOT NULL, public_key TEXT NOT NULL, counter INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL, last_used REAL)")


def _si_b64e(data):
    return _si_b64.urlsafe_b64encode(data).decode().rstrip("=")


def _si_b64d(text):
    if not isinstance(text, str) or len(text) > 20000 or not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    return _si_b64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _si_give(kind, seconds=300, **more):
    """Hands out a secret that is good for a few minutes."""
    name, now = _si_b64e(os.urandom(32)), time.monotonic()
    with _si_lock:
        for old in [k for k, v in _si_waiting.items() if v["until"] < now]:
            del _si_waiting[old]
        while len(_si_waiting) >= 5000:
            del _si_waiting[next(iter(_si_waiting))]
        _si_waiting[name] = dict(more, kind=kind, until=now + seconds)
    return name


def _si_take(name, kind, keep=False):
    with _si_lock:
        found = _si_waiting.get(name) if isinstance(name, str) else None
        if found is None or found["kind"] != kind:
            return None
        if not keep or found["until"] < time.monotonic():
            del _si_waiting[name]
        return found if found["until"] >= time.monotonic() else None


def _si_row(username):
    with _reg_db() as db:
        return db.execute("SELECT * FROM second_step WHERE username=?", (username,)).fetchone()


def _si_on(username):
    row = _si_row(username)
    return bool(row and row["enabled"])


def _si_keys(username):
    with _reg_db() as db:
        return [dict(r) for r in db.execute("SELECT * FROM passkeys WHERE username=? ORDER BY created_at", (username,))]


# --- Codes ---

def _si_code(secret, step):
    mac = hmac.new(_si_b64.b32decode(secret), _si_struct.pack(">Q", step), hashlib.sha1).digest()
    at = mac[-1] & 15
    return "%06d" % ((_si_struct.unpack(">I", mac[at:at + 4])[0] & 0x7fffffff) % 1000000)


def _si_step_of(secret, code):
    """The time step of a code, with one step of tolerance for clocks. None if it is wrong."""
    now, found = int(time.time() // 30), None
    for step in (now - 1, now, now + 1):
        if hmac.compare_digest(_si_code(secret, step), code):
            found = step
    return found


def _si_check(username, text):
    """A code or a recovery code. Each counts once."""
    text = re.sub(r"[\s-]", "", text).lower() if isinstance(text, str) and len(text) < 100 else ""
    if re.fullmatch(r"[0-9]{6}", text):
        row = _si_row(username)
        step = _si_step_of(row["secret"], text) if row and row["secret"] else None
        if step is None:
            return ""
        with _reg_db() as db:
            fresh = db.execute("UPDATE second_step SET last_step=? WHERE username=? AND last_step<?", (step, username, step)).rowcount
        return "code" if fresh == 1 else ""
    if re.fullmatch(r"[a-z2-7]{16}", text):
        with _reg_db() as db:
            if db.execute("DELETE FROM recovery_codes WHERE username=? AND hash=?", (username, _si_hash(username, text))).rowcount == 1:
                return "recovery"
    return ""


def _si_hash(username, code):
    return hashlib.sha256(("noir-recovery|%s|%s" % (username.lower(), code)).encode()).hexdigest()


def _si_new_codes(db, username):
    codes = [_si_b64.b32encode(os.urandom(10)).decode().lower() for _ in range(10)]
    db.execute("DELETE FROM recovery_codes WHERE username=?", (username,))
    db.executemany("INSERT INTO recovery_codes(username,hash) VALUES(?,?)", [(username, _si_hash(username, c)) for c in codes])
    return ["-".join(c[i:i + 4] for i in range(0, 16, 4)) for c in codes]


# --- Passkeys ---

def _si_cbor(data, at=0, depth=0):
    """Reads one CBOR value. Only what passkeys need."""
    if depth > 8:
        raise ValueError("too deep")
    first = data[at]
    kind, size, at = first >> 5, first & 31, at + 1
    if size >= 24:
        if size > 27:
            raise ValueError("unsupported CBOR")
        length = 1 << (size - 24)
        if at + length > len(data):
            raise ValueError("cut off")
        size, at = int.from_bytes(data[at:at + length], "big"), at + length
    if kind == 0:
        return size, at
    if kind == 1:
        return -1 - size, at
    if kind in (2, 3):
        if at + size > len(data):
            raise ValueError("cut off")
        part = data[at:at + size]
        return (part if kind == 2 else part.decode()), at + size
    if kind in (4, 5):
        if size > 1000:
            raise ValueError("too long")
        out = []
        for _ in range(size * (kind - 3)):
            item, at = _si_cbor(data, at, depth + 1)
            out.append(item)
        return (out if kind == 4 else dict(zip(out[::2], out[1::2]))), at
    if kind == 7 and first & 31 in (20, 21, 22):
        return {20: False, 21: True, 22: None}[first & 31], at
    raise ValueError("unsupported CBOR")


def _si_public(raw):
    """The public key of a passkey (COSE). ES256, EdDSA or RS256."""
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa
    key, _ = _si_cbor(raw)
    kind = key.get(1), key.get(3), key.get(-1)
    if kind == (2, -7, 1):
        return ec.EllipticCurvePublicNumbers(int.from_bytes(key[-2], "big"), int.from_bytes(key[-3], "big"), ec.SECP256R1()).public_key()
    if kind == (1, -8, 6):
        return ed25519.Ed25519PublicKey.from_public_bytes(key[-2])
    if kind[:2] == (3, -257) and len(key[-1]) >= 256:
        return rsa.RSAPublicNumbers(int.from_bytes(key[-2], "big"), int.from_bytes(key[-1], "big")).public_key()
    raise ValueError("unsupported kind of key")


def _si_verify(public, signature, data):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec, ed25519, padding
    if isinstance(public, ed25519.Ed25519PublicKey):
        public.verify(signature, data)
    elif isinstance(public, ec.EllipticCurvePublicKey):
        public.verify(signature, data, ec.ECDSA(hashes.SHA256()))
    else:
        public.verify(signature, data, padding.PKCS1v15(), hashes.SHA256())


def _si_client(raw, kind, host):
    """Checks what the browser signed, and returns the challenge. The browser names the page, so a copied sign-in page fails."""
    data = json.loads(raw)
    origin = urllib.parse.urlsplit(data["origin"])
    if data["type"] != kind or data.get("crossOrigin") is True or (origin.hostname or "") != host \
            or origin.scheme != "https" and not (origin.scheme == "http" and host == "localhost"):
        raise ValueError("wrong page")
    return data["challenge"]


def _si_authenticator(raw, host):
    if len(raw) < 37 or raw[:32] != hashlib.sha256(host.encode()).digest():
        raise ValueError("wrong server")
    if raw[32] & 5 != 5:
        raise ValueError("the device did not ask for finger, face or PIN")
    return raw[32], int.from_bytes(raw[33:37], "big")


def _si_host(h):
    """The name in the address bar. A passkey belongs to exactly one name; an IP address cannot have one."""
    host = (h.headers.get("X-Forwarded-Host") or h.headers.get("Host") or "").split(",")[0].strip().lower()
    host = re.sub(r":\d+$", "", host)
    ok = re.fullmatch(r"[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?", host) and not re.fullmatch(r"[0-9.]+", host)
    return host if ok and VAULT_CRYPTO_OK and (h._cookie_secure() or host == "localhost") else ""


def _si_add_key(username, host, answer, name):
    client = _si_b64d(answer["clientDataJSON"])
    given = _si_take(_si_client(client, "webauthn.create", host), "add")
    if not given or given["user"] != username or given["host"] != host:
        raise ValueError("this took too long; please start again")
    auth = _si_cbor(_si_b64d(answer["attestationObject"]))[0]["authData"]
    flags, counter = _si_authenticator(auth, host)
    if not flags & 64 or len(auth) < 55:
        raise ValueError("no key")
    size = int.from_bytes(auth[53:55], "big")
    if not 1 <= size <= 1023 or len(auth) < 55 + size:
        raise ValueError("no key")
    kid, rest = auth[55:55 + size], auth[55 + size:]
    end = _si_cbor(rest)[1]
    _si_public(rest[:end])
    with _reg_db() as db:
        if db.execute("SELECT count(*) FROM passkeys WHERE username=?", (username,)).fetchone()[0] >= _SI_MAX_KEYS:
            raise ValueError("%d passkeys at most" % _SI_MAX_KEYS)
        db.execute("INSERT INTO passkeys(id,username,name,host,public_key,counter,created_at) VALUES(?,?,?,?,?,?,?)",
                   (_si_b64e(kid), username, name, host, _si_b64e(rest[:end]), counter, time.time()))


def _si_use_key(answer, kind, username=None):
    """Checks a passkey. Returns the username it belongs to, or None."""
    try:
        with _reg_db() as db:
            key = db.execute("SELECT * FROM passkeys WHERE id=?", (_si_b64e(_si_b64d(answer["id"])),)).fetchone()
        if key is None or username is not None and key["username"].lower() != username.lower():
            return None
        client, auth = _si_b64d(answer["clientDataJSON"]), _si_b64d(answer["authenticatorData"])
        given = _si_take(_si_client(client, "webauthn.get", key["host"]), kind)
        if not given or given.get("user") not in (None, key["username"]):
            return None
        _, counter = _si_authenticator(auth, key["host"])
        _si_verify(_si_public(_si_b64d(key["public_key"])), _si_b64d(answer["signature"]), auth + hashlib.sha256(client).digest())
        with _reg_db() as db:
            # Most passkeys always send 0. One that counts must go up, otherwise somebody has a copy of it.
            fresh = db.execute("UPDATE passkeys SET counter=?, last_used=? WHERE id=? AND (counter<? OR (counter=0 AND ?=0))",
                               (counter, time.time(), key["id"], counter, counter)).rowcount
        if fresh != 1:
            log_event(key["username"], "auth.login.failure", reason="passkey_copied")
            return None
        return key["username"]
    except Exception as err:       # whatever a stranger sends: it is no passkey
        log.info("a passkey was refused: %s", type(err).__name__)
        return None


# --- Signing in ---

def _si_trust(user, row, nonce, until):
    return hmac.new(bytes.fromhex(user["pw_hash"]), ("noir-trusted|%s|%s|%s|%s" % (user["username"], row["stamp"], nonce, until)).encode(),
                    hashlib.sha256).hexdigest()


def _si_trusted(h, user, row):
    found = re.search(r"(?:^|;\s*)noir-trusted=([0-9a-f]{32})\.(\d{1,12})\.([0-9a-f]{64})", h.headers.get("Cookie", ""))
    return bool(found) and int(found[2]) > time.time() and hmac.compare_digest(_si_trust(user, row, found[1], found[2]), found[3])


def _si_second(h, u, body):
    """After a correct password. True when the account asks for a second step; the answer is sent then."""
    row = _si_row(u["username"])
    if not row or not row["enabled"] or _si_trusted(h, u, row):
        return False
    ways = (["code"] if row["secret"] else []) + (["passkey"] if any(k["host"] == _si_host(h) for k in _si_keys(u["username"])) else [])
    ticket = _si_give("second", user=u["username"], hash=u["pw_hash"], tries=0)
    h._json(401, {"error": "This account also asks for a code. If you see no place to enter it, update the NOIR app.",
                  "second": {"ticket": ticket, "ways": ways + ["recovery"]}})
    return True


def _si_finish(h, u, how, cookies=()):
    """The session. For the app, a code that only the app that asked can change into one."""
    u = registry_get_user(u["username"])
    if u is None or u["status"] != "active" or (u["role"] or "") == "guest" or str(u["slug"] or "").startswith("share-"):
        h._json(403, {"error": "this account cannot sign in"})
        return
    log_event(u["username"], "auth.login.success", way=how)
    app = getattr(h, "_si_app", "")
    if app:
        h._json(200, {"ok": True, "app_code": _si_give("app", 120, user=u["username"], hash=u["pw_hash"], challenge=app)})
        return
    base = h._ui_base
    if base == "/" and h._ui_base_ok.fullmatch(str(u["slug"] or "")):
        base = "/" + u["slug"] + "/"
    tok = session_create(u["username"], u["slug"], u["id"])
    h._json(200, {"ok": True, "username": u["username"], "role": u["role"], "slug": _p1h_pub_slug(u["slug"]),
                  "agent_name": u["agent_name"], "redirect": base}, cookie=[*_login_with_device(h, tok, u), *cookies])


def _si_app_wish(h, body):
    """The app opened the browser. False if what it sent is broken."""
    wish = body.get("app")
    if wish is None:
        return True
    if not isinstance(wish, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", wish):
        h._json(400, {"error": "please start again in the app"})
        return False
    h._si_app = wish
    return True


# Who may ask for an account. The owner approves each one in any case.
SIGNUPS = ("open", "invite", "closed")
SIGNUPS_WAITING_MAX = 50


def _signups():
    chosen = get_setting("signups", "", DAEMON_OWNER)
    return chosen if chosen in SIGNUPS else "open"


def _si_login_post(h, action):
    """/api/login/...: everything after or instead of the password."""
    if not _rate_allow("login|" + _client_ip(h), 20, 12):
        h._json(429, {"error": "too many login attempts - slow down"})
        return
    body = h._json_object_body(STRANGER_BODY_CAP)
    if body is None or not _si_app_wish(h, body):
        return
    if action == "passkey-start":
        host = _si_host(h)
        if not host:
            h._json(409, {"error": "Passkeys need https and a name, not an IP address."})
            return
        h._json(200, {"challenge": _si_give("login"), "rpId": host})
    elif action == "passkey":
        username = _si_use_key(body, "login")
        if username is None:
            h._json(401, {"error": "This passkey was not accepted."})
            return
        _si_finish(h, {"username": username}, "passkey")
    elif action == "second":
        given = _si_take(body.get("ticket"), "second", keep=True)
        u = given and registry_get_user(given["user"])
        if not u or u["pw_hash"] != given["hash"]:
            h._json(401, {"error": "That took too long. Please enter your password again.", "again": True})
            return
        limit = ("second|" + u["username"].lower(), 10, 1 / 3)
        with _si_lock:
            given["tries"] += 1
        if given["tries"] > 5 or not _rate_allow(*limit, peek=True):
            _si_take(body.get("ticket"), "second")
            h._json(429, {"error": "Too many wrong codes. Wait a few minutes, then enter your password again.", "again": True})
            return
        how = _si_check(u["username"], body.get("code"))
        if not how:
            _rate_allow(*limit)
            log_event(u["username"], "auth.login.failure", reason="wrong_code")
            h._json(401, {"error": "This code is not right. Each code works only once."})
            return
        _si_take(body.get("ticket"), "second")
        cookies = []
        if body.get("trust") is True and not getattr(h, "_si_app", ""):
            nonce, until, row = os.urandom(16).hex(), str(int(time.time()) + _SI_TRUST_AGE), _si_row(u["username"])
            cookies = ["noir-trusted=%s.%s.%s; Path=/; HttpOnly;%s SameSite=Lax; Max-Age=%d" % (
                nonce, until, _si_trust(u, row, nonce, until), " Secure;" if h._cookie_secure() else "", _SI_TRUST_AGE)]
        _si_finish(h, u, how, cookies)
    elif action == "app":
        given, proof = _si_take(body.get("code"), "app"), body.get("verifier")
        if not given or not isinstance(proof, str) or not hmac.compare_digest(
                _si_b64e(hashlib.sha256(proof.encode()).digest()), given["challenge"]):
            h._json(401, {"error": "Signing in took too long. Please try again."})
            return
        u = registry_get_user(given["user"])
        if not u or u["pw_hash"] != given["hash"]:
            h._json(401, {"error": "The password was changed meanwhile. Please try again."})
            return
        _si_finish(h, u, "app")
    else:
        h._json(404, {"error": "not found"})


# --- Settings of the account ---

def _si_state(h, u):
    row = _si_row(u["username"])
    with _reg_db() as db:
        left = db.execute("SELECT count(*) FROM recovery_codes WHERE username=?", (u["username"],)).fetchone()[0]
    return {"on": bool(row and row["enabled"]), "app": bool(row and row["enabled"] and row["secret"]), "recovery": left, "host": _si_host(h),
            "passkeys": [{k: x[k] for k in ("id", "name", "host", "created_at", "last_used")} for x in _si_keys(u["username"])]}


def _si_confirm(h, u, body):
    """The user again, before anything about signing in changes. A stolen session alone must not be enough."""
    limit = ("confirm|" + str(u["username"]).lower(), 5, 1)
    if not _rate_allow(*limit, peek=True):
        h._json(429, {"error": "too many attempts - wait a few minutes"})
        return False
    password = body.get("password")
    ok = isinstance(password, str) and len(password) <= 1000 and hmac.compare_digest(_hash_pw(password, u["salt"]), u["pw_hash"])
    if ok and _si_on(u["username"]):
        given = body.get("passkey")
        ok = bool(_si_use_key(given, "confirm", u["username"]) if isinstance(given, dict) else _si_check(u["username"], body.get("code")))
    if not ok:
        _rate_allow(*limit)
        log_event(u["username"], "auth.confirm.failure")
        h._json(403, {"error": "The password or the code is not right."})
    return ok


def _si_account_post(h, action):
    u = h._need_user()
    if not u:
        return
    if (u["role"] or "") == "guest" or str(u["slug"] or "").startswith("share-"):
        h._json(403, {"error": "not for shared access"})
        return
    body, name = h._json_object_body(), u["username"]
    if body is None:
        return
    out = {"ok": True}
    if action == "ask":           # a passkey as the confirmation of a change
        h._json(200, {"challenge": _si_give("confirm", user=name), "rpId": _si_host(h),
                      "ids": [k["id"] for k in _si_keys(name) if k["host"] == _si_host(h)]})
        return
    if action == "passkey-add":   # was confirmed when it began
        host = _si_host(h)
        label = " ".join(str(body.get("name") or "").split())[:60] or "Passkey"
        try:
            _si_add_key(name, host, body, label)
        except sqlite3.IntegrityError:
            h._json(409, {"error": "This passkey is already there."})
            return
        except Exception as err:
            h._json(400, {"error": "The passkey was not added: %s." % (err if type(err) is ValueError else "the device sent something unexpected")})
            return
        log_event(name, "auth.passkey", action="added")
        h._json(200, out)
        return
    if action == "app-finish":    # the first code shows that the authenticator app works; the start was confirmed
        row = _si_row(name)
        code = re.sub(r"\s", "", str(body.get("code") or ""))
        if not _rate_allow("confirm|" + name.lower(), 5, 1):
            h._json(429, {"error": "too many attempts - wait a few minutes"})
            return
        step = _si_step_of(row["pending"], code) if row and row["pending"] and re.fullmatch(r"[0-9]{6}", code) else None
        if step is None:
            h._json(400, {"error": "This code is not right. Is the clock of your phone correct?"})
            return
        with _reg_db() as db:
            db.execute("UPDATE second_step SET secret=pending, pending=NULL, enabled=1, last_step=?, stamp=? WHERE username=?",
                       (step, os.urandom(8).hex(), name))
            out["codes"] = _si_new_codes(db, name)
        log_event(name, "auth.second", on=1)
        h._json(200, out)
        return
    if action not in ("app-start", "passkey-start", "passkey-only", "off", "codes", "passkey-remove"):
        h._json(404, {"error": "not found"})
        return
    if not _si_confirm(h, u, body):
        return
    if action == "app-start":
        secret = _si_b64.b32encode(os.urandom(20)).decode()
        with _reg_db() as db:
            db.execute("INSERT INTO second_step(username,pending,stamp) VALUES(?,?,?) ON CONFLICT(username) DO UPDATE SET pending=excluded.pending",
                       (name, secret, os.urandom(8).hex()))
        issuer = "NOIR (%s)" % (_si_host(h) or "server")
        link = "otpauth://totp/%s?secret=%s&issuer=%s" % (urllib.parse.quote("%s:%s" % (issuer, name)), secret, urllib.parse.quote(issuer))
        out.update(secret=" ".join(secret[i:i + 4] for i in range(0, 32, 4)), link=link, qr=_si_qr_svg(link))
    elif action == "passkey-start":
        host = _si_host(h)
        if not host:
            h._json(409, {"error": "Passkeys need https and a name in the address bar, not an IP address."})
            return
        out.update(challenge=_si_give("add", user=name, host=host), rpId=host, user=_si_b64e(hashlib.sha256(("noir|" + name.lower()).encode()).digest()),
                   name=name, have=[k["id"] for k in _si_keys(name) if k["host"] == host])
    elif action == "passkey-only":
        if not _si_keys(name):
            h._json(409, {"error": "Add a passkey first."})
            return
        with _reg_db() as db:
            db.execute("INSERT INTO second_step(username,enabled,stamp) VALUES(?,1,?) ON CONFLICT(username) DO UPDATE SET enabled=1, stamp=excluded.stamp",
                       (name, os.urandom(8).hex()))
            out["codes"] = _si_new_codes(db, name)
        log_event(name, "auth.second", on=1)
    elif action == "codes":
        with _reg_db() as db:
            out["codes"] = _si_new_codes(db, name)
    elif action == "off":
        _si_reset(name, passkeys=False)
        log_event(name, "auth.second", on=0)
    else:
        row, keys = _si_row(name), _si_keys(name)
        if row and row["enabled"] and not row["secret"] and len(keys) <= 1:
            h._json(409, {"error": "This is your only second step. Turn the second step off first."})
            return
        with _reg_db() as db:
            db.execute("DELETE FROM passkeys WHERE id=? AND username=?", (str(body.get("id") or ""), name))
        log_event(name, "auth.passkey", action="removed")
    h._json(200, out)


def _si_reset(username, passkeys=True):
    with _reg_db() as db:
        db.execute("DELETE FROM second_step WHERE username=?", (username,))
        db.execute("DELETE FROM recovery_codes WHERE username=?", (username,))
        if passkeys:
            db.execute("DELETE FROM passkeys WHERE username=?", (username,))


def _si_cli(argv):
    """--reset-second-step NAME: for someone who lost the phone and the recovery codes."""
    at = argv.index("--reset-second-step") + 1
    user = registry_get_user(argv[at]) if at < len(argv) else None
    if user is None:
        print("usage: " + SELF_NAME + " --reset-second-step <username>", file=sys.stderr)
        return 2
    _si_reset(user["username"])
    sessions_delete_all(user["username"])
    print("The second step and all passkeys of '%s' are gone. The password works alone now. All devices were signed out." % user["username"])
    return 0


# --- QR code (ISO/IEC 18004, bytes, level L, versions 1 to 9) ---

_SI_QR = {1: (19, 7, 1), 2: (34, 10, 1), 3: (55, 15, 1), 4: (80, 20, 1), 5: (108, 26, 1), 6: (68, 18, 2), 7: (78, 20, 2), 8: (97, 24, 2), 9: (116, 30, 2)}
_SI_QR_MARKS = {2: (6, 18), 3: (6, 22), 4: (6, 26), 5: (6, 30), 6: (6, 34), 7: (6, 22, 38), 8: (6, 24, 42), 9: (6, 26, 46)}


def _si_qr_check(data, count):
    """Reed-Solomon over GF(256)."""
    def times(x, y):
        z = 0
        for i in range(7, -1, -1):
            z = (z << 1) ^ ((z >> 7) * 0x11d) ^ (((y >> i) & 1) * x)
        return z
    poly, root = [0] * (count - 1) + [1], 1
    for _ in range(count):
        for j in range(count):
            poly[j] = times(poly[j], root) ^ (poly[j + 1] if j + 1 < count else 0)
        root = times(root, 2)
    rest = [0] * count
    for byte in data:
        factor = byte ^ rest.pop(0)
        rest.append(0)
        rest = [r ^ times(p, factor) for r, p in zip(rest, poly)]
    return rest


def _si_qr(text):
    data = text.encode()
    version = next(v for v, (size, _, blocks) in _SI_QR.items() if len(data) + 2 <= size * blocks)
    size, checks, blocks = _SI_QR[version]
    bits = "0100" + format(len(data), "08b") + "".join(format(b, "08b") for b in data) + "0000"
    raw = [int(bits[i:i + 8], 2) for i in range(0, len(bits), 8)]
    raw += [(0xEC, 0x11)[i % 2] for i in range(size * blocks - len(raw))]
    parts = [raw[i * size:(i + 1) * size] for i in range(blocks)]
    ends = [_si_qr_check(p, checks) for p in parts]
    stream = "".join(format(b, "08b") for group in (parts, ends) for row in zip(*group) for b in row)
    n = 17 + 4 * version
    grid = [[None] * n for _ in range(n)]
    for i in range(n):
        grid[6][i] = grid[i][6] = i % 2 == 0
    for cx, cy in ((3, 3), (n - 4, 3), (3, n - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                if 0 <= cx + dx < n and 0 <= cy + dy < n:
                    grid[cy + dy][cx + dx] = max(abs(dx), abs(dy)) not in (2, 4)
    marks = _SI_QR_MARKS.get(version, ())
    for y in marks:
        for x in marks:
            if (x, y) not in ((6, 6), (marks[-1], 6), (6, marks[-1])):
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        grid[y + dy][x + dx] = max(abs(dx), abs(dy)) != 1
    code = 0b01000 << 10                 # level L, mask 0
    for i in range(14, 9, -1):
        if code >> i & 1:
            code ^= 0x537 << (i - 10)
    code = (0b01000 << 10 | code) ^ 0x5412
    bit = lambda i: code >> i & 1 == 1
    for i in range(8):
        grid[8][n - 1 - i] = bit(i)
        grid[i if i < 6 else i + 1][8] = bit(i)
    for i in range(7):
        grid[n - 7 + i][8] = bit(8 + i)
        grid[8][(7, 5, 4, 3, 2, 1, 0)[i]] = bit(8 + i)
    grid[n - 8][8] = True
    if version >= 7:
        rest = version
        for _ in range(12):
            rest = rest << 1 ^ (rest >> 11) * 0x1F25
        info = version << 12 | rest
        for i in range(18):
            grid[i // 3][n - 11 + i % 3] = grid[n - 11 + i % 3][i // 3] = info >> i & 1 == 1
    at, up = 0, True
    for right in (x if x > 6 else x - 1 for x in range(n - 1, 0, -2)):
        for y in range(n - 1, -1, -1) if up else range(n):
            for x in (right, right - 1):
                if grid[y][x] is None:
                    dark = at < len(stream) and stream[at] == "1"
                    grid[y][x] = dark != ((x + y) % 2 == 0)
                    at += 1
        up = not up
    return grid


def _si_qr_svg(text):
    grid = _si_qr(text)
    n = len(grid) + 8
    dots = "".join("M%d %dh1v1h-1z" % (x + 4, y + 4) for y, row in enumerate(grid) for x, dark in enumerate(row) if dark)
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="220" height="220" role="img" aria-label="QR code">'
            '<path fill="#fff" d="M0 0h%dv%dH0z"/><path d="%s"/></svg>' % (n, n, n, n, dots))
# --- end of signing in ---
