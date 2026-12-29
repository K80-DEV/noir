# Group chats: encryption and the host. A part of NOIR: noir.py says how the parts belong together.

# Group chats ----------------------------------------------------------------
# Several people and their AIs in one chat, each from their own client. One NOIR hosts the chat: it has a
# port of its own, which listens only while a group is open. Everybody else (a NOIR server or the app) is a
# client of that port and runs its own AI, with its own model, tools and rules. The host never gets more
# than what is written in the chat.
#
# The way to the host: TLS 1.3 with the host's own certificate, whose fingerprint is in the invite. Inside
# it a second layer: X25519 and ML-KEM-768 together, bound to the secret of the invite or of the member,
# then AES-256-GCM. New keys for every connection. Whoever does not know a secret gets no answer at all.
import socket as _gr_socket  # noqa: E402
import ssl as _gr_ssl  # noqa: E402
import unicodedata as _gr_uni  # noqa: E402
import http.client as _gr_http  # noqa: E402
import http.server as _gr_server  # noqa: E402
import ipaddress as _gr_ip  # noqa: E402

_GR_TEXT_MAX = 16000          # characters of one message
_GR_MEMBERS_MAX = 24
_GR_POLL = 10                 # seconds a question for news may wait
_GR_PAUSE = 20                # no sign of life for so long: the AI waits
_GR_GONE = 60                 # and for so long: it is off, and nothing is allowed any more
_GR_SESSION = 3600            # new keys at least this often
_GR_ALL_MAX = 60              # minutes for "everything"
_GR_UNTIL_MAX = 240           # minutes for "until"
_GR_KINDS = {"web": "search and open web pages", "memory": "look into your memories and other chats", "files": "read and write files",
             "commands": "run commands", "services": "use your connected services", "secrets": "use a saved password or key",
             "personal": "know your personal details", "all": "use everything that is switched on"}
_GR_TOOLS = {"web": ("web_search", "web_fetch"), "memory": ("memory", "recall", "list_conversations", "read_conversation"),
             "files": ("read_file", "glob_files", "grep_files", "write_file", "edit_file"),
             "commands": ("execute_shell", "sandbox_run", "list_shell_jobs", "get_shell_job", "wait_for_job", "stop_shell_job"),
             "secrets": ("ssh_run", "run_with_secret")}
_gr_cv = threading.Condition()     # guards everything below; woken when something happens
_gr_sessions = {}             # session id -> {"key", "member" or "invite", "until", "seen"}
_gr_presence = {}             # member id -> {"at", "ai", "busy"}
_gr_seats = {}                # joined id -> _GrSeat
_gr_listener = None
_gr_pass = threading.local()       # the call with a saved secret that the user has just allowed


class _GrError(Exception):
    pass


def _gr_tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS group_port (id INTEGER PRIMARY KEY CHECK(id=1), port INTEGER NOT NULL, cert TEXT NOT NULL, key TEXT NOT NULL,"
               " addresses TEXT NOT NULL DEFAULT '[]')")
    db.execute("CREATE TABLE IF NOT EXISTS groups (id TEXT PRIMARY KEY, owner TEXT NOT NULL, title TEXT NOT NULL, open INTEGER NOT NULL DEFAULT 1,"
               " internet INTEGER NOT NULL DEFAULT 0, ai_limit INTEGER NOT NULL DEFAULT 6, ask_join INTEGER NOT NULL DEFAULT 1, created_at REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS group_invites (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, secret TEXT NOT NULL, uses INTEGER NOT NULL,"
               " until REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS group_members (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, secret TEXT NOT NULL, name TEXT NOT NULL,"
               " ai_name TEXT NOT NULL DEFAULT '', state TEXT NOT NULL, muted INTEGER NOT NULL DEFAULT 0, first INTEGER NOT NULL DEFAULT 0, joined_at REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS group_messages (group_id TEXT NOT NULL, seq INTEGER NOT NULL, at REAL NOT NULL, member TEXT NOT NULL,"
               " kind TEXT NOT NULL, name TEXT NOT NULL, ai_of TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, nonce TEXT, PRIMARY KEY(group_id, seq))")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS group_messages_once ON group_messages(group_id, member, nonce)")
    db.execute("CREATE TABLE IF NOT EXISTS group_seats (id TEXT PRIMARY KEY, username TEXT NOT NULL, group_id TEXT NOT NULL, title TEXT NOT NULL,"
               " name TEXT NOT NULL, ai_name TEXT NOT NULL DEFAULT '', addresses TEXT NOT NULL, fingerprint TEXT NOT NULL, member TEXT NOT NULL,"
               " secret TEXT NOT NULL, settings TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'in', created_at REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS group_copies (seat TEXT NOT NULL, seq INTEGER NOT NULL, message TEXT NOT NULL, PRIMARY KEY(seat, seq))")


@contextlib.contextmanager
def _gr_db():
    db = sqlite3.connect(DB_PATH, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()


def _gr_ready():
    """Why this server cannot do group chats, or an empty text."""
    try:
        from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey
        MLKEM768PrivateKey.generate()
    except Exception:
        return ("Group chats need the Python package \"cryptography\" 48 or newer (for the post-quantum encryption). "
                "The help page \"Group chats\" shows how to install it.")
    return "" if _gr_ssl.HAS_TLSv1_3 else "This Python has no TLS 1.3."


# Names ---
# Everybody in a group has another name, also for the eye: "Kat" and "Кat" would be the same person.

_GR_SAME = str.maketrans("0135|!іıаеосрхуѕјԁӏαορυνικτβηчԛԝ", "olesllliaeocpxysjdlaopuviktbn4qw")
_GR_RESERVED = {"noir", "system", "host", "everyone", "all", "person", "ai", "you", "user", "assistant"}


def _gr_look(name):
    text = "".join(c for c in _gr_uni.normalize("NFKD", name).casefold() if c.isalnum())
    return text.translate(_GR_SAME).replace("rn", "m").replace("vv", "w").replace("i", "l")


def _gr_name(value):
    name = " ".join(_gr_uni.normalize("NFKC", value).split()) if isinstance(value, str) else ""
    if not 1 <= len(name) <= 32 or not _gr_look(name) or not all(c.isalnum() or c in " -_.'" or _gr_uni.combining(c) for c in name):
        raise _GrError("Please choose a name with 1 to 32 letters, digits or spaces.")
    scripts = {_gr_uni.name(c, "?").split()[0] for c in name if c.isalpha()}
    if len(scripts & {"LATIN", "CYRILLIC", "GREEK", "ARMENIAN", "CHEROKEE", "COPTIC"}) > 1:
        raise _GrError("The name \"%s\" mixes alphabets that look alike." % name)
    if name.casefold() in _GR_RESERVED:
        raise _GrError("The name \"%s\" is reserved." % name)
    return name


def _gr_free(db, group, names):
    taken = {_gr_look(n) for r in db.execute("SELECT name, ai_name FROM group_members WHERE group_id=? AND state!='out'", (group,)) for n in r if n}
    looks = [_gr_look(n) for n in names if n]
    if len(set(looks)) < len(looks) or taken & set(looks):
        raise _GrError("This name is taken in the group, or looks like another one. Please choose a different one.")


# The inner encryption ---

def _gr_b64(data):
    return base64.b64encode(data).decode()


def _gr_keys(secret, shared, transcript):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    raw = HKDF(algorithm=hashes.SHA256(), length=96, salt=secret, info=b"noir group 1|" + hashlib.sha256(transcript).digest()).derive(shared)
    return raw[:32], raw[32:64], raw[64:]


def _gr_mac(secret, what, data):
    return hmac.new(secret, b"noir group 1|" + what + b"|" + data, hashlib.sha256).digest()


def _gr_seal(key, way, number, session, data):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(key).encrypt(way + number.to_bytes(8, "big"), data, session)


def _gr_open(key, way, number, session, data):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    return AESGCM(key).decrypt(way + number.to_bytes(8, "big"), data, session)


_GR_UP, _GR_DOWN = b"up..", b"down"


def _gr_hello(who, secret):
    """What the client sends first, and what it has to remember."""
    from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    x, k = X25519PrivateKey.generate(), MLKEM768PrivateKey.generate()
    hello = json.dumps({"v": 1, "id": who, "x": _gr_b64(x.public_key().public_bytes_raw()), "k": _gr_b64(k.public_key().public_bytes_raw()),
                        "t": int(time.time())}).encode()
    return json.dumps({"h": _gr_b64(hello), "m": _gr_b64(_gr_mac(secret, b"hello", hello))}).encode(), (hello, x, k)


def _gr_answered(secret, kept, data):
    """The client has the answer of the host. Returns (session, key up, key down)."""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    hello, x, k = kept
    answer = json.loads(data)
    raw = base64.b64decode(answer["r"], validate=True)
    reply = json.loads(raw)
    shared = x.exchange(X25519PublicKey.from_public_bytes(base64.b64decode(reply["x"]))) + k.decapsulate(base64.b64decode(reply["c"]))
    up, down, proof = _gr_keys(secret, shared, hello + raw)
    if not hmac.compare_digest(_gr_mac(proof, b"host", b""), base64.b64decode(answer["m"])):
        raise _GrError("this is not the host of the group")
    return base64.b64decode(reply["s"]), up, down


def _gr_welcome(body, ip):
    """The host answers a hello. None for a stranger."""
    from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PublicKey
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
    outer = json.loads(body)
    hello = base64.b64decode(outer["h"], validate=True)
    ask = json.loads(hello)
    who, now = ask["id"], time.time()
    with _gr_db() as db:
        row = db.execute("SELECT m.id, m.secret, 'member' AS kind, g.internet FROM group_members m JOIN groups g ON g.id=m.group_id WHERE m.id=? AND m.state!='out' AND g.open=1"
                         " UNION ALL SELECT i.id, i.secret, 'invite', g.internet FROM group_invites i JOIN groups g ON g.id=i.group_id"
                         " WHERE i.id=? AND i.uses>0 AND i.until>? AND g.open=1", (str(who), str(who), now)).fetchone()
    secret = base64.b64decode(row["secret"]) if row else os.urandom(32)
    if not hmac.compare_digest(_gr_mac(secret, b"hello", hello), base64.b64decode(outer["m"])) or row is None or not row["internet"] and not _gr_near(ip):
        return None
    if ask.get("v") != 1 or abs(now - ask["t"]) > 86400:       # a clock may be wrong; an old recording is useless anyway
        return None
    x = X25519PrivateKey.generate()
    kem, sealed = MLKEM768PublicKey.from_public_bytes(base64.b64decode(ask["k"])).encapsulate()
    session = os.urandom(16)
    raw = json.dumps({"s": _gr_b64(session), "x": _gr_b64(x.public_key().public_bytes_raw()), "c": _gr_b64(sealed)}).encode()
    shared = x.exchange(X25519PublicKey.from_public_bytes(base64.b64decode(ask["x"]))) + kem
    up, down, proof = _gr_keys(secret, shared, hello + raw)
    with _gr_cv:
        for old in [k for k, v in _gr_sessions.items() if v["until"] < now or v["who"] == row["id"] and row["kind"] == "member" and v["until"] - now < _GR_SESSION - 300]:
            del _gr_sessions[old]
        while len(_gr_sessions) >= 500:
            del _gr_sessions[next(iter(_gr_sessions))]
        _gr_sessions[session] = {"up": up, "down": down, "who": row["id"], "kind": row["kind"], "until": now + _GR_SESSION, "seen": set(), "top": 0}
    return json.dumps({"r": _gr_b64(raw), "m": _gr_b64(_gr_mac(proof, b"host", b""))}).encode()


def _gr_receive(body):
    """One sealed question at the host. None for anything that is not from a member."""
    session, number = body[:16], int.from_bytes(body[16:24], "big")
    with _gr_cv:
        s = _gr_sessions.get(session)
        if s is None or s["until"] < time.time():
            return None
    data = _gr_open(s["up"], _GR_UP, number, session, body[24:])
    with _gr_cv:            # only after the check, so that a stranger cannot use up numbers
        if number in s["seen"] or number <= s["top"] - 200:
            return None
        s["seen"].add(number)
        s["top"] = max(s["top"], number)
        s["seen"] = {n for n in s["seen"] if n > s["top"] - 200}
    try:
        answer = {"ok": _gr_op(s["who"], s["kind"], json.loads(data))}
    except _GrError as err:
        answer = {"error": str(err)}
    return _gr_seal(s["down"], _GR_DOWN, number, session, json.dumps(answer).encode())


# The port ---

class _GrHandler(_gr_server.BaseHTTPRequestHandler):
    """Says nothing about itself: no name, no version, and no difference between a wrong secret and nonsense."""
    timeout = 15

    def do_POST(self):
        answer = None
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if 0 < size <= 200000 and _rate_allow("group|" + _ip_key(self.client_address[0]), 120, 240):
                _deadline_arm(self.connection, 15)      # a body that drips in does not hold a place
                try:
                    body = self.rfile.read(size)
                finally:
                    _deadline_disarm(self.connection)
                if self.path == "/h":
                    answer = _gr_welcome(body, self.client_address[0]) if _rate_allow("group-hello|" + _ip_key(self.client_address[0]), 20, 20) else None
                elif self.path == "/m":
                    answer = _gr_receive(body)
        except Exception as err:       # whatever a stranger sends
            log.info("group port: refused a request (%s)", type(err).__name__)
        with contextlib.suppress(OSError):
            self.wfile.write(b"HTTP/1.0 %s\r\nContent-Length: %d\r\n\r\n" % (b"200 OK" if answer else b"404 Not Found", len(answer or b"")) + (answer or b""))

    def do_GET(self, *_):
        with contextlib.suppress(OSError):
            self.wfile.write(b"HTTP/1.0 404 Not Found\r\nContent-Length: 0\r\n\r\n")

    do_HEAD = send_error = do_GET

    def log_message(self, *args):
        pass


class _GrServer(_BoundedHTTPServer):
    def server_bind(self):          # IPv4 and IPv6 on one port; without the name lookup of the original
        if self.address_family == _gr_socket.AF_INET6:
            self.socket.setsockopt(_gr_socket.IPPROTO_IPV6, _gr_socket.IPV6_V6ONLY, 0)
        self.socket.setsockopt(_gr_socket.SOL_SOCKET, _gr_socket.SO_REUSEADDR, 1)
        self.socket.bind(self.server_address)
        self.server_name, self.server_port = "localhost", self.server_address[1]

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._worker_sem = threading.BoundedSemaphore(96)
        self.places, self.places_lock = {}, Lock()

    def process_request(self, request, client_address):
        ip, who = client_address[0], _ip_key(client_address[0])
        with self.places_lock:
            full = self.places.get(who, 0) >= 32
            if not full:
                self.places[who] = self.places.get(who, 0) + 1
        if full or not _gr_near(ip) and not _gr_internet() or not self._worker_sem.acquire(blocking=False):
            if not full:
                self.left(ip)
            return self.shutdown_request(request)
        threading.Thread(target=self.work, args=(request, client_address), daemon=True).start()

    def left(self, ip):
        ip = _ip_key(ip)
        with self.places_lock:
            self.places[ip] -= 1
            if not self.places[ip]:
                del self.places[ip]

    def work(self, request, client_address):
        try:
            request = self._tls_ctx.wrap_socket(request, server_side=True, do_handshake_on_connect=False)
            request.settimeout(_TLS_HANDSHAKE_TIMEOUT)
            _deadline_arm(request, _TLS_HANDSHAKE_TIMEOUT)
            try:
                request.do_handshake()
            finally:
                _deadline_disarm(request)
            self.finish_request(request, client_address)
        except Exception as err:
            log.debug("group port: %s", type(err).__name__)
        finally:
            self.shutdown_request(request)
            self.left(client_address[0])
            self._worker_sem.release()


def _gr_near(ip):
    try:
        address = _gr_ip.ip_address(ip.split("%")[0])
        address = getattr(address, "ipv4_mapped", None) or address
        return address.is_private or address.is_loopback or address.is_link_local or address in _gr_ip.ip_network("100.64.0.0/10")
    except (ValueError, TypeError):
        return False


def _gr_internet():
    with _gr_db() as db:
        return db.execute("SELECT 1 FROM groups WHERE open=1 AND internet=1").fetchone() is not None


def _gr_port():
    """Number, certificate and key of the port. Made once; they stay the same, also on a second server."""
    with _gr_db() as db:
        row = db.execute("SELECT * FROM group_port").fetchone()
        if row:
            return dict(row)
        from datetime import datetime, timedelta, timezone
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import NameOID
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])      # tells strangers nothing
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=2)).not_valid_after(now + timedelta(days=7300)).sign(key, hashes.SHA256()))
        while True:
            port = 20000 + int.from_bytes(os.urandom(4), "big") % 40000
            with contextlib.suppress(OSError), contextlib.closing(_gr_socket.socket()) as s:
                s.bind(("", port))
                break
        db.execute("INSERT INTO group_port(id,port,cert,key) VALUES(1,?,?,?)", (
            port, cert.public_bytes(serialization.Encoding.PEM).decode(),
            key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()))
        return dict(db.execute("SELECT * FROM group_port").fetchone())


def _gr_fingerprint(cert):
    return hashlib.sha256(_gr_ssl.PEM_cert_to_DER_cert(cert)).hexdigest()


def _gr_listen():
    """Opens the port when a group is open here, and closes it when none is. Returns a problem or an empty text."""
    global _gr_listener
    with _gr_db() as db:
        wanted = db.execute("SELECT 1 FROM groups WHERE open=1").fetchone() is not None
    wanted = wanted and (not _ha_on() or _ha_active()) and not _gr_ready()
    with _gr_cv:
        if _gr_listener is not None and not wanted:
            _gr_listener.shutdown()
            _gr_listener.server_close()
            _gr_listener = None
            _gr_sessions.clear()
            log.info("group chats: the port is closed")
        if _gr_listener is not None or not wanted:
            return ""
        mine = _gr_port()
        folder = tempfile.mkdtemp(prefix="noir-group-")       # OpenSSL reads the key only from a file
        try:
            os.chmod(folder, 0o700)
            for part in ("cert", "key"):
                with open(os.open(os.path.join(folder, part), os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
                    f.write(mine[part])
            context = _tls_ctx_from(os.path.join(folder, "cert"), os.path.join(folder, "key"))
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        context.minimum_version = _gr_ssl.TLSVersion.TLSv1_3
        try:
            both = _gr_socket.has_dualstack_ipv6()
            _GrServer.address_family = _gr_socket.AF_INET6 if both else _gr_socket.AF_INET
            server = _GrServer(("::" if both else "0.0.0.0", mine["port"]), _GrHandler)
        except OSError as err:
            log.error("group chats: port %d cannot be opened: %s", mine["port"], err)
            return "Port %d is used by another program. Choose another one." % mine["port"]
        server._tls_ctx = context
        _gr_listener = server
        threading.Thread(target=server.serve_forever, name="group-port", daemon=True).start()
        log.info("group chats: listening on port %d", mine["port"])
    return ""


# What the host does ---

def _gr_add(db, group, member, kind, name, text, ai_of="", nonce=None):
    seq = db.execute("SELECT coalesce(max(seq),0)+1 FROM group_messages WHERE group_id=?", (group,)).fetchone()[0]
    db.execute("INSERT INTO group_messages(group_id,seq,at,member,kind,name,ai_of,text,nonce) VALUES(?,?,?,?,?,?,?,?,?)",
               (group, seq, time.time(), member, kind, name, ai_of, text, nonce))
    return seq


def _gr_wake():
    with _gr_cv:
        _gr_cv.notify_all()


def _gr_ai_state(m):
    """What the others see: on, waits, off or muted."""
    seen = _gr_presence.get(m["id"])
    if not m["ai_name"]:
        return ""
    if m["muted"]:
        return "muted"
    past = time.monotonic() - seen["at"] if seen else 1e9
    return "off" if past > _GR_GONE or seen["ai"] == "off" else "waits" if past > _GR_PAUSE or seen["ai"] == "waits" else "on"


def _gr_people(db, group):
    return [{"id": m["id"], "name": m["name"], "ai": m["ai_name"], "state": m["state"], "ai_state": _gr_ai_state(m),
             "busy": bool(_gr_presence.get(m["id"], {}).get("busy")) and _gr_ai_state(m) == "on",
             "here": time.monotonic() - _gr_presence.get(m["id"], {"at": -1e9})["at"] < _GR_PAUSE + 5}
            for m in db.execute("SELECT * FROM group_members WHERE group_id=? AND state!='out' ORDER BY joined_at", (group,))]


def _gr_op(who, kind, ask):
    """One request of a client. Who it comes from is known from its key, never from what it says."""
    op = ask.get("op")
    if kind == "invite":
        if op != "join":
            raise _GrError("join first")
        return _gr_op_join(who, ask)
    with _gr_db() as db:
        m = db.execute("SELECT m.*, g.title, g.open, g.ai_limit FROM group_members m JOIN groups g ON g.id=m.group_id WHERE m.id=?", (who,)).fetchone()
    if m is None or m["state"] == "out" or not m["open"]:
        raise _GrError("You are not in this group any more." if m is None or m["state"] == "out" else "The group is closed.")
    if op == "poll":
        return _gr_op_poll(m, ask)
    if m["state"] == "waits" and op != "leave":
        raise _GrError("The host has not let you in yet.")
    if op == "say":
        return _gr_op_say(m, ask)
    if op == "leave":
        _gr_remove(m["group_id"], m["id"], "left")
        return True
    raise _GrError("unknown request")


def _gr_op_join(invite, ask):
    name, ai = _gr_name(ask.get("name")), _gr_name(ask["ai"]) if ask.get("ai") else ""
    member, secret = uuid.uuid4().hex, _gr_b64(os.urandom(32))
    with _gr_db() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT g.* FROM group_invites i JOIN groups g ON g.id=i.group_id WHERE i.id=? AND i.uses>0 AND i.until>? AND g.open=1",
                         (invite, time.time())).fetchone()
        if row is None:
            raise _GrError("This invite has run out.")
        if db.execute("SELECT count(*) FROM group_members WHERE group_id=? AND state!='out'", (row["id"],)).fetchone()[0] >= _GR_MEMBERS_MAX:
            raise _GrError("The group is full.")
        _gr_free(db, row["id"], [name, ai])
        db.execute("UPDATE group_invites SET uses=uses-1 WHERE id=?", (invite,))
        _gr_enter(db, row["id"], member, secret, name, ai, "waits" if row["ask_join"] else "in")
    _gr_wake()
    return {"member": member, "secret": secret, "title": row["title"], "state": "waits" if row["ask_join"] else "in", "group": row["id"]}


def _gr_enter(db, group, member, secret, name, ai, state):
    first = db.execute("SELECT coalesce(max(seq),0) FROM group_messages WHERE group_id=?", (group,)).fetchone()[0]
    db.execute("INSERT INTO group_members(id,group_id,secret,name,ai_name,state,first,joined_at) VALUES(?,?,?,?,?,?,?,?)",
               (member, group, secret, name, ai, state, first, time.time()))
    if state == "in":
        _gr_add(db, group, member, "note", name, "%s joined%s." % (name, " with the AI %s" % ai if ai else ""))


def _gr_op_poll(m, ask):
    ai = ask.get("ai") if ask.get("ai") in ("on", "waits") else "off"
    after = max(int(ask.get("after") or 0), m["first"])
    look = lambda: (ai, bool(ask.get("busy")))
    with _gr_cv:
        old = _gr_presence.get(m["id"])
        _gr_presence[m["id"]] = {"at": time.monotonic(), "ai": ai, "busy": bool(ask.get("busy"))}
        if not old or (old["ai"], old["busy"]) != look() or time.monotonic() - old["at"] > _GR_PAUSE:
            _gr_cv.notify_all()
    end = time.monotonic() + min(max(float(ask.get("wait") or 0), 0), _GR_POLL)
    known = ask.get("people")
    while True:
        with _gr_db() as db:
            now = db.execute("SELECT m.state, g.open, g.title, g.ai_limit FROM group_members m JOIN groups g ON g.id=m.group_id WHERE m.id=?", (m["id"],)).fetchone()
            if now is None or now["state"] == "out" or not now["open"]:
                raise _GrError("The group is closed." if now and not now["open"] else "You are not in this group any more.")
            people = _gr_people(db, m["group_id"]) if now["state"] == "in" else []
            rows = db.execute("SELECT seq, at, member, kind, name, ai_of, text FROM group_messages WHERE group_id=? AND seq>? ORDER BY seq LIMIT 100",
                              (m["group_id"], after)).fetchall() if now["state"] == "in" else []
        stamp = hashlib.sha256(json.dumps([people, now["state"], now["title"]]).encode()).hexdigest()[:16]
        if rows or stamp != known or time.monotonic() >= end:
            return {"messages": [dict(r) for r in rows], "people": people, "stamp": stamp, "state": now["state"], "title": now["title"], "ai_limit": now["ai_limit"]}
        with _gr_cv:
            _gr_cv.wait(min(2, max(0.05, end - time.monotonic())))       # also looks by itself: people go away without a word


def _gr_op_say(m, ask):
    text, nonce, ai = ask.get("text"), ask.get("nonce"), ask.get("as") == "ai"
    if not isinstance(text, str) or not text.strip() or len(text) > _GR_TEXT_MAX:
        raise _GrError("A message has 1 to %d characters." % _GR_TEXT_MAX)
    if not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise _GrError("the message has no number")
    if ai and (not m["ai_name"] or m["muted"]):
        raise _GrError("The host has muted this AI." if m["muted"] else "You came without an AI.")
    if not _rate_allow("group-say|" + m["id"], 20, 30):
        raise _GrError("Too many messages. Wait a moment.")
    with _gr_db() as db:
        db.execute("BEGIN IMMEDIATE")
        old = db.execute("SELECT seq FROM group_messages WHERE group_id=? AND member=? AND nonce=?", (m["group_id"], m["id"], nonce)).fetchone()
        if old:                 # the answer got lost on the way, and the client asked again
            return {"seq": old[0]}
        if ai:                  # AIs that talk to each other cost money and never end by themselves
            last = db.execute("SELECT coalesce(max(seq),0) FROM group_messages WHERE group_id=? AND kind='person'", (m["group_id"],)).fetchone()[0]
            if db.execute("SELECT count(*) FROM group_messages WHERE group_id=? AND kind='ai' AND seq>?", (m["group_id"], last)).fetchone()[0] >= m["ai_limit"]:
                raise _GrError("limit: the AIs wait until a person writes again.")
        seq = _gr_add(db, m["group_id"], m["id"], "ai" if ai else "person", m["ai_name"] if ai else m["name"], text, m["name"] if ai else "", nonce)
    _gr_wake()
    return {"seq": seq}


def _gr_remove(group, member, why):
    with _gr_db() as db:
        m = db.execute("SELECT * FROM group_members WHERE id=? AND group_id=? AND state!='out'", (member, group)).fetchone()
        if m is None:
            raise _GrError("This person is not in the group.")
        db.execute("UPDATE group_members SET state='out', secret='' WHERE id=?", (member,))
        if m["state"] == "in":
            _gr_add(db, group, member, "note", m["name"], "%s %s." % (m["name"], "left" if why == "left" else "was removed by the host"))
    with _gr_cv:
        for old in [k for k, v in _gr_sessions.items() if v["who"] == member]:
            del _gr_sessions[old]
        _gr_presence.pop(member, None)
        _gr_cv.notify_all()


def _gr_invite(group, uses=1, hours=24):
    mine = _gr_port()
    invite, secret = uuid.uuid4().hex, _gr_b64(os.urandom(32))
    with _gr_db() as db:
        row = db.execute("SELECT * FROM groups WHERE id=? AND open=1", (group,)).fetchone()
        if row is None:
            raise _GrError("Open the group first.")
        db.execute("DELETE FROM group_invites WHERE until<? OR uses<=0", (time.time(),))
        db.execute("INSERT INTO group_invites(id,group_id,secret,uses,until) VALUES(?,?,?,?,?)", (invite, group, secret, uses, time.time() + hours * 3600))
    places = _gr_places(mine)
    if not places:
        raise _GrError("Enter an address of this server first.")
    data = {"v": 1, "a": places, "f": _gr_fingerprint(mine["cert"]), "i": invite, "s": secret, "t": row["title"]}
    return "noir://group/" + base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).decode().rstrip("=")


def _gr_places(mine):
    """The addresses for an invite, each with its port. A name may have a port of its own when the router changes it."""
    chosen = json.loads(mine["addresses"]) or _ha_addresses()
    return [a if re.search(r":\d+$", a) and not a.endswith("]") and a.count(":") == 1 or "]:" in a else "%s:%d" % ("[%s]" % a if a.count(":") > 1 and a[0] != "[" else a, mine["port"])
            for a in chosen]


def _gr_read_invite(link):
    try:
        text = re.sub(r"\s", "", link)
        data = json.loads(base64.urlsafe_b64decode(text[len("noir://group/"):] + "==="))
        if not text.startswith("noir://group/") or data["v"] != 1 or not re.fullmatch(r"[0-9a-f]{64}", data["f"]) or not re.fullmatch(r"[0-9a-f]{32}", data["i"]) \
                or len(base64.b64decode(data["s"])) != 32 or not isinstance(data["t"], str) or not 1 <= len(data["a"]) <= 8:
            raise ValueError
        for address in data["a"]:
            _gr_address(address)
        return data
    except (ValueError, KeyError, TypeError, AttributeError):
        raise _GrError("This is not a complete invite. Copy the whole link that starts with noir://group/") from None


def _gr_address(text):
    found = re.fullmatch(r"(\[[0-9A-Fa-f:.]+\]|[A-Za-z0-9.-]{1,253}):(\d{1,5})", text) if isinstance(text, str) else None
    if not found or not 1 <= int(found[2]) <= 65535:
        raise ValueError("no address")
    return found[1].strip("[]"), int(found[2])
