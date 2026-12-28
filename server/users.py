# People, passwords and sessions. A part of NOIR: noir.py says how the parts belong together.

# --- User registry & sessions (P3.3 S1) ------------------------------------
REGISTRY_PATH = Path(os.environ.get("NOIR_REGISTRY", _default_registry_path()))
PBKDF2_ITERS = 600000
SESSION_MAX_AGE = 31536000  # P1-B: absolute session life 365d (idle kill below)
SESSION_IDLE_MAX = 45 * 86400  # P1-B (K80 ruling 2026-09-22): 45 days idle = dead
STRANGER_BODY_CAP = 64 * 1024   # what somebody who has not signed in may send
BODY_CAP = 24 * 1024 * 1024  # P1-B: default _read_body cap (upload/import pass own)
def _tok_hash(tok):
    # P1-B (audit): sessions store sha256(token) only. A stolen users.db is
    # now a list of dead hashes; the raw token lives solely in the cookie.
    return hashlib.sha256(str(tok).encode()).hexdigest()
import threading as _p1b_threading  # P1-B owns its imports (F4 threading scar)
_RATE_BUCKETS = {}
_RATE_LOCK = _p1b_threading.Lock()
def _rate_allow(bucket, capacity, refill_per_min, peek=False):
    """P1-B (audit M1): tiny in-memory token bucket. No deps, no persistence -
    a firehose nozzle, not a WAF. Single-box daemon; restart refills, fine.
    peek=True answers "is there a token?" without taking one: a bucket that
    has never been seen is always allowed, and a peek never decrements."""
    now = time.time()
    with _RATE_LOCK:
        if peek:
            b = _RATE_BUCKETS.get(bucket)
            if b is None:
                return True
            b[0] = min(capacity, b[0] + (now - b[1]) / 60.0 * refill_per_min)
            b[1] = now
            return b[0] >= 1.0
        if len(_RATE_BUCKETS) > 4096:
            for _k in [k for k, v in _RATE_BUCKETS.items() if now - v[1] > 3600]:
                _RATE_BUCKETS.pop(_k, None)
        if len(_RATE_BUCKETS) > 4096:
            # P1-C/F5: attacker-chosen keys can keep every bucket fresh, so
            # stale-eviction never fires and the dict grows forever. The fullest
            # go: they limit nobody. A used-up one stays, otherwise a flood of
            # new names would give more guesses at the password of one account.
            def _left(v):
                return min(v[2], v[0] + (now - v[1]) / 60.0 * v[3]) / v[2]
            for _k, _v in sorted(_RATE_BUCKETS.items(), key=lambda kv: -_left(kv[1]))[:1024]:
                _RATE_BUCKETS.pop(_k, None)
        b = _RATE_BUCKETS.get(bucket)
        if b is None:
            _RATE_BUCKETS[bucket] = [capacity - 1.0, now, capacity, refill_per_min]
            return True
        b[0] = min(capacity, b[0] + (now - b[1]) / 60.0 * refill_per_min)
        b[1] = now
        if b[0] >= 1.0:
            b[0] -= 1.0
            return True
        return False
def _client_ip(handler):
    """Who is asking, for the limits. An IPv6 user has a whole /64 of addresses, which count as one."""
    return _ip_key(_client_address(handler))


def _client_address(handler):
    # P1-C/F5 (round-2 audit): X-Forwarded-For is honest ONLY when the peer is
    # our own proxy. Behind Caddy the peer is loopback and Caddy appends the
    # real client, so the last hop is the observed one. From any other peer the
    # header is attacker-choir: ignore it entirely and use the socket truth.
    peer = handler.client_address[0]
    if peer not in ("127.0.0.1", "::1"):
        return peer
    # When this daemon terminates TLS there is no HTTP proxy in front of it. A
    # loopback peer is then a raw TCP relay, and the header was written by the
    # remote client: trusting it hands out a fresh rate-limit bucket per guess.
    from ssl import SSLSocket
    if isinstance(getattr(handler, "connection", None), SSLSocket):
        return peer
    xff = handler.headers.get("X-Forwarded-For") or ""
    hops = [p.strip() for p in xff.split(",") if p.strip()]
    return hops[-1] if hops else peer

def _reg_db():
    db = sqlite3.connect(REGISTRY_PATH)
    db.row_factory = sqlite3.Row
    return db

def init_registry():
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _reg_db() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            display_name TEXT,
            agent_name TEXT,
            slug TEXT NOT NULL UNIQUE COLLATE NOCASE,
            role TEXT NOT NULL DEFAULT 'user',
            status TEXT NOT NULL DEFAULT 'pending',
            salt TEXT NOT NULL,
            pw_hash TEXT NOT NULL,
            created_at REAL NOT NULL,
            approved_at REAL
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            created_at REAL NOT NULL,
            expires_at REAL,
            last_seen REAL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(username);
        CREATE TABLE IF NOT EXISTS invites (
            id TEXT PRIMARY KEY,
            code TEXT NOT NULL UNIQUE,
            kind TEXT NOT NULL DEFAULT 'resident',
            role TEXT NOT NULL DEFAULT 'user',
            note TEXT,
            created_by TEXT,
            created_at REAL NOT NULL,
            expires_at REAL,
            max_uses INTEGER NOT NULL DEFAULT 1,
            uses INTEGER NOT NULL DEFAULT 0,
            revoked INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS shares (
            id TEXT PRIMARY KEY,
            principal TEXT NOT NULL UNIQUE,
            owner TEXT NOT NULL,
            label TEXT NOT NULL,
            salt TEXT NOT NULL,
            pw_hash TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            expires_at REAL,
            created_at REAL NOT NULL,
            has_tier1 INTEGER NOT NULL DEFAULT 0
        );
        """)
        # P1-B session-hardening migration: hashed tokens + expiry columns.
        # Raw-token rows from the old world cannot be carried over (we keep
        # only hashes now) - ONE forced re-login, K80-approved 2026-09-22.
        # 0.6l invite-to-instance (K80 S21 design 2026-09-23): provenance and
        # the family flag live on the registry row. Defaults keep every
        # existing row behaving exactly as before.
        _add_col(db, "users", "family", "INTEGER NOT NULL DEFAULT 0")
        _add_col(db, "users", "invite_id", "TEXT")
        # S06 (0.6r): share grants (all OFF by default - K80 ruling), the
        # presence dead-man table (missing/stale row == away == no tools),
        # and the approval inbox. Canon: share-clones design, 0.6r addendum.
        _add_col(db, "shares", "allow_tools", "INTEGER NOT NULL DEFAULT 0")
        _add_col(db, "shares", "tools", "TEXT")
        _add_col(db, "shares", "allow_memory", "INTEGER NOT NULL DEFAULT 0")
        _add_col(db, "shares", "allow_history", "INTEGER NOT NULL DEFAULT 0")
        # B16 (round-9): per-share Tier projection switches. DEFAULT ON on
        # purpose: unlike the capability boxes (all default OFF), these two
        # switch OFF a leak - 0.6v projected both by default, so existing and
        # new shares keep byte-identical prompts until a sharer opts out.
        _add_col(db, "shares", "project_tier0", "INTEGER NOT NULL DEFAULT 1")
        _add_col(db, "shares", "project_tier2", "INTEGER NOT NULL DEFAULT 1")
        # V19 (round-9): share lifecycle state. 'active' = normal;
        # 'creating' = quota reserved, creation ceremony still running;
        # 'deleting' = tombstone: revoked and closed, cleanup incomplete and
        # retriable. The DEFAULT keeps every existing row byte-identical.
        _add_col(db, "shares", "state", "TEXT NOT NULL DEFAULT 'active'")
        db.execute("CREATE TABLE IF NOT EXISTS share_presence ("
                   "owner TEXT PRIMARY KEY, seen_at REAL NOT NULL)")
        db.execute("CREATE TABLE IF NOT EXISTS share_approvals ("
                   "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                   " share_id TEXT NOT NULL, tool_name TEXT NOT NULL,"
                   " note TEXT, status TEXT NOT NULL DEFAULT 'pending',"
                   " requested_by TEXT, created_at REAL NOT NULL,"
                   " decided_at REAL, decided_by TEXT)")
        # One phone per session, so that its messages end together with the session.
        _si_tables(db)
        db.execute("CREATE TABLE IF NOT EXISTS push_devices (session TEXT PRIMARY KEY, endpoint TEXT NOT NULL,"
                   " p256dh TEXT NOT NULL, auth TEXT NOT NULL, created_at REAL NOT NULL, last_ok REAL, last_error TEXT)")
        db.execute("CREATE TRIGGER IF NOT EXISTS push_device_cleanup AFTER DELETE ON sessions"
                   " BEGIN DELETE FROM push_devices WHERE session=OLD.token; END")
        _scols = [r[1] for r in db.execute("PRAGMA table_info(sessions)").fetchall()]
        if "expires_at" not in _scols:
            if _add_col(db, "sessions", "expires_at", "REAL"):
                _add_col(db, "sessions", "last_seen", "REAL")
                db.execute("DELETE FROM sessions")
                log.info("registry migration: sessions hashed + expiring (ALL sessions cleared - one forced re-login)")
        # C03 (0.6v): guest identity rides the session row. Deliberately NO
        # session wipe: share guests keep their sessions and self-heal their
        # stamp on first fenced request (legacy row -> mint once, ride it).
        # 1: the app may read this account's API keys in this session.
        _add_col(db, "sessions", "secrets", "INTEGER NOT NULL DEFAULT 0")
        if _add_col(db, "sessions", "guest_id", "TEXT"):
            log.info("registry migration: added sessions.guest_id (C03)")
    log.info("user registry ready: %s", REGISTRY_PATH)

def _hash_pw(pw, salt_hex):
    return hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt_hex), PBKDF2_ITERS).hex()

def registry_get_user(username):
    with _reg_db() as db:
        return db.execute("SELECT * FROM users WHERE username=?", (username,)).fetchone()

def registry_get_by_id(uid):
    with _reg_db() as db:
        return db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()

def registry_create_user(username, password, display_name, agent_name, slug, role="user", status="pending", approved_at=None, family=0, invite_id=None):
    uid = str(uuid.uuid4())
    salt = os.urandom(16).hex()
    with _reg_db() as db:
        db.execute(
            "INSERT INTO users (id, username, display_name, agent_name, slug, role, status, salt, pw_hash, created_at, approved_at, family, invite_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (uid, username, display_name, agent_name, slug, role, status, salt, _hash_pw(password, salt), time.time(), approved_at, int(family or 0), invite_id))
    return uid

def registry_authenticate(username, password):
    u = registry_get_user(username)
    if not u:
        # P1-C/F6: burn the same 600k-PBKDF2 time a real row costs. Without
        # this, response time is a username oracle AND every guess against a
        # real name costs the box CPU the attacker got for free.
        try:
            _hash_pw(password or "", _P1C_DUMMY_SALT)
        except Exception:
            pass
        return None
    if hmac.compare_digest(_hash_pw(password, u["salt"]), u["pw_hash"]):
        return u
    return None

def registry_set_status(uid, status, role=None):
    with _reg_db() as db:
        if role:
            db.execute("UPDATE users SET status=?, role=?, approved_at=? WHERE id=?", (status, role, time.time(), uid))
        else:
            db.execute("UPDATE users SET status=? WHERE id=?", (status, uid))

def registry_set_role(uid, role):
    # S4f3 (K80 13:19): pure role flip - status/approved_at untouched.
    with _reg_db() as db:
        db.execute("UPDATE users SET role=? WHERE id=?", (role, uid))

def session_create(username, slug, uid, guest_id=None):
    # P3.3 S3e: self-describing session token - <slug>-<account-id>-<256-bit random>
    # (K80 08:35+08:40). Slug = whose agent, account id = which human (invisible,
    # rotated on logout-all), random = the actual key. Older shapes still parse.
    tok = slug + "-" + uid + "-" + os.urandom(32).hex()
    now = time.time()
    # P1-B: DB sees sha256(token) only. Absolute expiry 365d; idle 45d is
    # enforced (and touched) in session_user.
    with _reg_db() as db:
        db.execute("INSERT INTO sessions (token, username, created_at, expires_at, last_seen, guest_id) VALUES (?,?,?,?,?,?)",
                   (_tok_hash(tok), username, now, now + SESSION_MAX_AGE, now, guest_id))
    return tok

def session_user(token):
    # P1-B: hashed lookup, absolute (365d) + idle (45d) enforcement server-
    # side. last_seen touches at most once a minute - busy chat does not
    # write the registry on every request.
    if not token:
        return None
    now = time.time()
    htok = _tok_hash(token)
    with _reg_db() as db:
        row = db.execute("SELECT username, expires_at, last_seen, created_at FROM sessions WHERE token=?",
                         (htok,)).fetchone()
        if not row:
            return None
        if (row["expires_at"] or row["created_at"] + SESSION_MAX_AGE) < now:
            db.execute("DELETE FROM sessions WHERE token=?", (htok,))
            return None
        _seen = row["last_seen"] or row["created_at"]
        if now - _seen > SESSION_IDLE_MAX:
            db.execute("DELETE FROM sessions WHERE token=?", (htok,))
            return None
        if now - _seen > 60:
            db.execute("UPDATE sessions SET last_seen=? WHERE token=?", (now, htok))
    return row["username"]

def session_delete(token):
    # P1-B: rows are keyed by hash now - hash before delete.
    with _reg_db() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (_tok_hash(token),))

def sessions_delete_all(username):
    with _reg_db() as db:
        db.execute("DELETE FROM sessions WHERE username=?", (username,))
def _pw_policy(pw):
    # T-B15 (R9 B15): house standard = signup's 14-char floor. New passwords
    # only - existing accounts keep working (same stance as signup).
    if not isinstance(pw, str) or len(pw) < 14:
        return "password: minimum 14 characters"
    return None

def registry_set_password(uid, new_pw):
    # T-B15 (R9 B15): salt+hash exactly like registry_create_user, then
    # logout-all - a credential change kills every session it authenticated.
    # Returns the username, or None when the uid does not exist.
    salt = os.urandom(16).hex()
    with _reg_db() as db:
        row = db.execute("SELECT username FROM users WHERE id=?", (uid,)).fetchone()
        if row is None:
            return None
        db.execute("UPDATE users SET salt=?, pw_hash=? WHERE id=?", (salt, _hash_pw(new_pw, salt), uid))
    sessions_delete_all(row["username"])
    return row["username"]

def _cli_reset_password(argv):
    # T-B15 (R9 B15): operator recovery for a locked-out account (usually the
    # owner). Dispatched from main() AFTER init_registry(); a short sqlite
    # write is safe alongside the running daemon. Prints the temporary
    # password once - it is not stored anywhere in plaintext.
    if "--reset-password" not in argv:
        print("usage: " + SELF_NAME + " --reset-password <username>", file=sys.stderr)
        return 2
    _i = argv.index("--reset-password")
    name = argv[_i + 1] if _i + 1 < len(argv) else ""
    if not name or name.startswith("-"):
        print("usage: " + SELF_NAME + " --reset-password <username>", file=sys.stderr)
        return 2
    u = registry_get_user(name)
    if not u:
        print("no such user: %s" % name, file=sys.stderr)
        return 1
    temp = os.urandom(12).hex()
    if registry_set_password(u["id"], temp) is None:
        print("no such user: %s" % name, file=sys.stderr)
        return 1
    print("Password reset for '%s'." % u["username"])
    print("Temporary password (shown ONCE): %s" % temp)
    print("All sessions for this account were signed out.")
    return 0

def rotate_user_id(username):
    # P3.3 S3e: logout-all reissues the account id (K80 08:42) - passport
    # reissue: anything leaked with the old id is dead. Uniqueness-checked
    # against existing ids (uuid4 collisions are theoretical; the check is free).
    with _reg_db() as db:
        while True:
            new_id = str(uuid.uuid4())
            if not db.execute("SELECT 1 FROM users WHERE id=?", (new_id,)).fetchone():
                break
        db.execute("UPDATE users SET id=? WHERE username=?", (new_id, username))
    return new_id

def _session_cookie(tok, secure=True):
    # R4: secure flag follows what the BROWSER sees (see _cookie_secure), not a constant.
    return "cairn-session=%s; Path=/; HttpOnly;%s SameSite=Lax; Max-Age=%d" % (tok, " Secure;" if secure else " ", SESSION_MAX_AGE)
# Wrong passwords are counted per account as well as per address, because an attacker can have
# many addresses. A device that signed in to the account before proves that with a cookie and has
# an allowance of its own, so nobody can lock the account's user out by guessing.
# The key of the proof is the account's password hash: a new password ends all old proofs.
_DEVICE_COOKIE_AGE = 2 * 365 * 86400


def _device_proof(user, nonce):
    return hmac.new(bytes.fromhex(user["pw_hash"]), ("noir-known-device|%s|%s" % (user["id"], nonce)).encode(),
                    hashlib.sha256).hexdigest()


def _device_cookie(user, secure=True):
    nonce = os.urandom(16).hex()
    return "noir-device=%s.%s; Path=/; HttpOnly;%s SameSite=Lax; Max-Age=%d" % (
        nonce, _device_proof(user, nonce), " Secure;" if secure else "", _DEVICE_COOKIE_AGE)


def _login_bucket(h, username):
    """(bucket, capacity, refill per minute) that wrong passwords for this account count against."""
    known = re.search(r"(?:^|;\s*)noir-device=([0-9a-f]{32})\.([0-9a-f]{64})", h.headers.get("Cookie", ""))
    user = registry_get_user(username) if known else None
    if user is not None and hmac.compare_digest(_device_proof(user, known[1]), known[2]):
        return "logindevice|" + known[1], 10, 2
    return "loginaccount|" + hashlib.sha256(username.encode("utf-8", "replace")).hexdigest(), 10, 1 / 3


def _login_with_device(h, tok, user):
    """The cookies after a correct password."""
    return [_session_cookie(tok, h._cookie_secure()), _device_cookie(user, h._cookie_secure())]


def _clear_cookie(secure=True):
    return "cairn-session=; Path=/; HttpOnly;%s SameSite=Lax; Max-Age=0" % (" Secure;" if secure else " ")


def get_api_key() -> str | None:
    if KEY_PATH.exists() and KEY_PATH.stat().st_size > 0:
        return KEY_PATH.read_text().strip()
    return None
