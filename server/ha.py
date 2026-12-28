# Two servers: messages and the log of changes. A part of NOIR: noir.py says how the parts belong together.

# Two servers as one (high availability) --------------------------------------
# One server is active, the other one stands by with a complete copy. How it works:
#
# * Copying. Triggers write the key of every changed row into ha_log, in the same transaction as
#   the change itself. The other server asks for what is new and reads the rows as they are now.
#   Files are found by looking at size and time, and go through the same log.
# * Roles. "epoch" counts every change of the active server. If both think they are active, the
#   higher epoch stays, and the other one steps down and offers what it saved in the meantime.
# * Merging. The active server takes those changes in. A row that only one side changed is copied.
#   A chat that was continued on both sides becomes two chats. For a memory, a skill, a setting, a
#   task or a password the newer one counts, and the other one is kept so that the user can choose.
# * Everything between the servers, and to the witness, is signed or encrypted with a key that both
#   got when they were connected. Between the servers there is also a new key for every message, made
#   from numbers that are thrown away soon after. Whoever records the messages and steals ha.json
#   later still cannot read them. The clocks of the servers are used only to say which is newer.
#
# state/ha.json belongs to one server and is never copied. Without it nothing here runs.
import http.client as _ha_http  # noqa: E402
import socket as _ha_socket  # noqa: E402
import stat as _ha_stat  # noqa: E402
import struct as _ha_struct  # noqa: E402
import subprocess as _ha_sp  # noqa: E402
import threading as _ha_th  # noqa: E402
import zlib as _ha_zlib  # noqa: E402

HA_PROTO, HA_PROTO_OLDEST = 1, 1      # what this version speaks, and the oldest it still understands
HA_FILE = STATE / "ha.json"
HA_KEPT = STATE / "ha-kept"           # the other version of a file, until the user chooses
HA_TMP = STATE / "ha-tmp"
HA_PORT = _env_int("NOIR_HA_PORT", 8471, 1, 65535)
_HA_DBS = {"u": lambda: str(REGISTRY_PATH), "c": lambda: str(DB_PATH)}
_HA_OWN = ("ha_state", "ha_log", "ha_files", "ha_seen", "ha_held", "ha_usage")
_HA_SKIP = _HA_OWN + ("events", "user_quota", "share_presence", "settings_new")   # kept per server, or counted anew
_HA_CHAT = ("conversations", "messages", "attachments", "compactions", "conv_folders", "mobile_sync_archives")
_HA_CHUNK = 4 * 1024 * 1024
_HA_PAIR_TIME = 900
_HA_NEW = b"NOIR-HA2"                    # starts a message with a key of its own
_HA_DH_TIME = 600                     # seconds until this server makes a new number for these keys
_HA_ARRIVE = 10                       # seconds in which a message of somebody unknown has to arrive
_HA_SETTINGS = {
    "safe": False,          # answer only when both servers have saved
    "takeover": "manual",   # or "auto"
    "after": 15,            # seconds of silence before the other server counts as gone
    "witness": "",          # host:port
    "last": False,          # take over without the witness if the network around this server still answers
    "devices": [],          # what has to answer for that
    "prefer": 0,            # the server that should normally be active: 1, 2 or 0 for either
    "back": False,          # hand back to it without a click
    "delay": 60,            # minutes before a server that took over starts scheduled tasks
    "tasks": True,          # keep scheduled tasks running while the servers cannot see each other
    "tell": True,           # tell the AI about the failure in those tasks
    "repair": 3,            # runs of a task that is only for failures, per failure
    "only_one": False,      # without contact, only the server that the witness names may save
    "address": "",          # shared address, like 192.168.1.50/24
    "hook": "",             # a program that is started with "active" or "standby"
}


class _HaError(Exception):
    pass


class _HA:
    """What this process knows. Everything that must survive a restart is in cfg."""

    def __init__(self):
        self.cfg = None
        self.lock = _ha_th.RLock()
        self.boot = os.urandom(8).hex()
        self.peer, self.heard, self.peer_boot = {}, {}, ""     # the last word of the other server, per path the time
        self.number, self.numbers = time.time_ns(), []
        self.dh, self.peer_dh, self.hello = [], b"", True      # own private numbers (newest first), the other server's public one
        self.known = set()             # addresses that proved to have the key
        self.peer_cursor, self.cursors = {}, _ha_th.Condition()
        self.draining = self.frozen = False
        self.posts, self.posts_free = 0, _ha_th.Condition()
        self.files, self.files_lock, self.att_seq = None, _ha_th.RLock(), 0
        self.schema, self.tables = {}, {}
        self.young, self.settling = {}, {}          # new columns, see _ha_young
        self.slow_until = 0.0
        self.pair = None               # {"key", "until"} while a code can be used
        self.started = time.monotonic()
        self.witness = {}              # the last answer: {"holder", "epoch", "at"}
        self.witness_boot, self.witness_lock = b"", Lock()
        self.missed, self.latch, self.repairs = set(), {}, {}
        self.busy, self.error, self.moving, self.address_ok = "", "", Lock(), None
        self.update_error, self.listener, self.steady = "", None, 0.0


_ha = _HA()


def _ha_on():
    return bool(_ha.cfg and _ha.cfg.get("peer"))


def _ha_active():
    return not _ha_on() or _ha.cfg["role"] == "active"


def _ha_set(name):
    return _ha.cfg["settings"].get(name, _HA_SETTINGS[name])


def _ha_contact():
    now = time.monotonic()
    return any(now - at < _ha_set("after") for at in list(_ha.heard.values()))


def _ha_peer_name():
    return _ha.cfg["peer"]["name"]


def _ha_save():
    with _ha.lock:
        _f22_write_json(HA_FILE, _ha.cfg)


def _ha_load():
    try:
        cfg = json.loads(HA_FILE.read_text(encoding="utf-8"))
        assert cfg["key"] and cfg["role"] in ("active", "standby")
    except FileNotFoundError:
        return
    except Exception:
        # Without the file this server would run alone and nobody would notice.
        log.exception("HA: %s cannot be read", HA_FILE)
        _ha.error = "The file %s is damaged, so this server runs without its second server." % HA_FILE
        return
    _ha.cfg = cfg


# Messages between the servers ---

def _ha_seal(key, way, data):
    salt = os.urandom(16)
    packed = _ha_zlib.compress(data, 1)
    data = b"\1" + packed if len(packed) < len(data) else b"\0" + data
    # Every message has a key of its own, so the counter of the cipher can stay at zero.
    return salt + _VAULT_AESGCM(hmac.new(key, b"NOIR-HA " + way + salt, hashlib.sha256).digest()).encrypt(b"\0" * 12, data, None)


def _ha_open(key, way, sealed):
    try:
        salt, data = sealed[:16], sealed[16:]
        data = _VAULT_AESGCM(hmac.new(key, b"NOIR-HA " + way + salt, hashlib.sha256).digest()).decrypt(b"\0" * 12, data, None)
    except Exception:
        raise _HaError("the message has another key") from None
    return _ha_zlib.decompress(data[1:]) if data[:1] == b"\1" else data[1:]


# Keys that are thrown away: each server tells the other one a public number (X25519) and forgets the private one after at most
# twice _HA_DH_TIME. Every message brings a second number that is made only for it. The shared key still counts, so nobody can step in.

def _ha_dh():
    """The public number of this server, or b"" if the encryption library cannot do it."""
    try:
        from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        with _ha.lock:
            now = time.monotonic()
            if not _ha.dh or now - _ha.dh[0][2] > _HA_DH_TIME:
                private = X25519PrivateKey.generate()
                _ha.dh = [(private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw), private, now)] + _ha.dh[:1]
            _ha.dh = [one for one in _ha.dh if now - one[2] <= 2 * _HA_DH_TIME]
            return _ha.dh[0][0]
    except Exception:
        return b""


def _ha_mix(key, private, public, mine, theirs):
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PublicKey
    return hmac.new(key, _HA_NEW + mine + theirs + private.exchange(X25519PublicKey.from_public_bytes(public)), hashlib.sha256).digest()


def _ha_new_seal(key, there, data):
    """(message, key of this message)"""
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey
    from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
    private = X25519PrivateKey.generate()
    mine = private.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    once = _ha_mix(key, private, there, mine, there)
    body = _HA_NEW + mine + there + _ha_seal(once, b"q", data)
    return body + hmac.new(key, body, hashlib.sha256).digest(), once


def _ha_new_open(key, sealed):
    """(message, key of this message). The key is None if the number of this server is no longer known."""
    body, mark = sealed[:-32], sealed[-32:]
    if len(body) < 72 or not hmac.compare_digest(hmac.new(key, body, hashlib.sha256).digest(), mark):
        raise _HaError("the message has another key")
    theirs, mine = body[8:40], body[40:72]
    with _ha.lock:
        private = next((one[1] for one in _ha.dh if one[0] == mine), None)
    if private is None:
        return b"", None
    once = _ha_mix(key, private, theirs, theirs, mine)
    return _ha_open(once, b"q", body[72:]), once


def _ha_here():
    return {"boot": _ha.boot, "dh": _ha_dh().hex()}


def _ha_pack(head, payload=b""):
    return json.dumps(head, separators=(",", ":")).encode() + b"\n" + payload


def _ha_unpack(data):
    head, _, payload = data.partition(b"\n")
    return json.loads(head), payload


def _ha_key():
    return base64.b64decode(_ha.cfg["key"])


def _ha_split(address):
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit():
        host, port = address, str(HA_PORT)
    return host.strip("[]"), int(port)


def _ha_exchange(address, key, head, payload, timeout, dh=b""):
    host, port = _ha_split(address)
    once = key
    if dh:
        question, once = _ha_new_seal(key, dh, _ha_pack(head, payload))
    else:
        question = _ha_seal(key, b"q", _ha_pack(head, payload))
    client = _ha_http.HTTPConnection(host, port, timeout=timeout)
    try:
        client.request("POST", "/", question)
        there = client.sock.getpeername()[0]
        answer = client.getresponse()
        data = answer.read()
        if answer.status != 200:
            _ha.hello = True          # maybe it went back to an older version: ask first, without any content
            raise _HaError("the other server refused the message (%d)" % answer.status)
    except (OSError, _ha_http.HTTPException) as err:
        raise _HaError("no answer from %s (%s)" % (address, type(err).__name__)) from None
    finally:
        client.close()
    if dh and data[:1] == b"K":       # it does not know its number any more, and says which one it has now
        once = key
    answer = _ha_unpack(_ha_open(once, b"a" + question[:40], data[1:]) if dh else _ha_open(key, b"a" + question[:16], data))
    if dh and data[:1] == b"K" and not answer[0].get("boot"):
        raise _HaError("the message has another key")
    _ha_proved(there)
    return answer


def _ha_proved(ip):
    if ip not in _ha.known:
        if len(_ha.known) >= 64:
            _ha.known.clear()
        _ha.known.add(ip)


def _ha_call(op, timeout=10, link=None, payload=b"", **args):
    """Asks the other server over the first path that works. Returns (answer, bytes)."""
    links = [link] if link else sorted(_ha.cfg["peer"]["links"], key=lambda x: time.monotonic() - _ha.heard.get(x, -1e9) > 5)
    problem = None
    for address in links:
        for _ in range(4):
            with _ha.lock:
                _ha.number += 1
                hello, dh = _ha.hello, _ha.peer_dh
                # Before the numbers are known, a question without content asks for them.
                head = {"op": "" if hello else op, "to": "" if hello else _ha.peer_boot, "n": _ha.number, "from": _ha.boot,
                        "args": {} if hello else args}
            try:
                answer, data = _ha_exchange(address, _ha_key(), head, b"" if hello else payload, timeout, b"" if hello else dh)
            except _HaError as err:
                problem = err
                if _ha.hello and not hello:
                    continue
                break
            if answer.get("boot"):          # it was started again since the last message, or has a new number
                with _ha.lock:
                    _ha.peer_boot, _ha.peer_dh, _ha.hello = answer["boot"], bytes.fromhex(answer.get("dh") or ""), False
                continue
            if answer.get("dh"):
                _ha.peer_dh = bytes.fromhex(answer["dh"])
            if answer.get("error"):
                raise _HaError(answer["error"])
            return answer["ok"], data
    raise problem or _HaError("no path to the other server")


def _ha_receive(sealed):
    """Answers one message. Unknown senders get None."""
    pair = _ha.pair
    if pair and time.monotonic() < pair["until"]:
        with contextlib.suppress(_HaError):
            head, _ = _ha_unpack(_ha_open(pair["key"], b"q", sealed))
            return _ha_seal(pair["key"], b"a" + sealed[:16], _ha_pack({"ok": _ha_accept(head["args"])}))
    if not _ha_on():
        return None
    key = once = _ha_key()
    new = sealed[:8] == _HA_NEW
    try:
        if new:
            opened, once = _ha_new_open(key, sealed)
            if once is None:
                return b"K" + _ha_seal(key, b"a" + sealed[:40], _ha_pack(_ha_here()))
        else:
            opened = _ha_open(key, b"q", sealed)
        head, payload = _ha_unpack(opened)
    except _HaError:
        return None
    data = b""
    with _ha.lock:
        # Only messages made for this start of NOIR count, and each only once.
        numbers = _ha.numbers
        fresh = head["to"] == _ha.boot
        used = fresh and (head["n"] in numbers or len(numbers) >= 2000 and head["n"] < numbers[0])
        if fresh and not used:
            numbers.append(head["n"])
            if len(numbers) > 4000:
                numbers.sort()
                del numbers[:2000]
    if not fresh:
        answer = _ha_here()
    elif used:
        return None
    else:
        _ha.pair = None
        _ha.peer_boot = head["from"]
        try:
            answer = {"ok": None}
            result = _HA_OPS[head["op"]](**head["args"])
            answer["ok"], data = result if isinstance(result, tuple) else (result, b"")
        except _HaError as err:
            answer = {"error": str(err)}
        except Exception as err:
            log.exception("HA: %s failed", head["op"])
            answer = {"error": "%s failed there: %s" % (head["op"], type(err).__name__)}
    answer.setdefault("dh", _ha_dh().hex())
    return b"D" + _ha_seal(once, b"a" + sealed[:40], _ha_pack(answer, data)) if new else _ha_seal(key, b"a" + sealed[:16], _ha_pack(answer, data))


class _HaHandler(BaseHTTPRequestHandler):
    timeout = 20

    def do_POST(self):
        try:
            size = int(self.headers.get("Content-Length") or 0)
            sealed = self.rfile.read(size) if 32 < size <= 1024 * 1024 + 256 else b""
            _deadline_disarm(self.connection)
            answer = _ha_receive(sealed) if sealed else None
            if answer:
                _ha_proved(self.client_address[0])
        except (OSError, ValueError, KeyError, TypeError):
            answer = None
        self.send_response(200 if answer else 403)
        self.send_header("Content-Length", str(len(answer or b"")))
        self.end_headers()
        self.wfile.write(answer or b"")
        self.close_connection = True

    def log_message(self, *args):
        pass


class _HaServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, *args):
        super().__init__(*args)
        # Strangers have a few places of their own. If they could take all of them, each server
        # would think that the other one is gone, and both would become active.
        self.free, self.few = _ha_th.BoundedSemaphore(32), _ha_th.BoundedSemaphore(8)

    def process_request(self, request, address):
        known = address[0] in _ha.known or _ha_on() and any(_ha_split(link)[0] == address[0] for link in _ha.cfg["peer"]["links"])
        places = self.free if known else self.few
        if not places.acquire(blocking=False):
            return self.shutdown_request(request)
        _ha_th.Thread(target=self.work, args=(request, address, places), daemon=True).start()

    def work(self, request, address, places):
        try:
            _deadline_arm(request, 60 if places is self.free else _HA_ARRIVE)
            self.process_request_thread(request, address)
        finally:
            _deadline_disarm(request)
            places.release()

    def handle_error(self, request, address):
        log.debug("HA: broken connection from %s", address, exc_info=True)


def _ha_listen():
    if _ha.listener is None:
        _ha.listener = _HaServer((os.environ.get("NOIR_HA_HOST", "0.0.0.0"), HA_PORT), _HaHandler)
        _ha_th.Thread(target=_ha.listener.serve_forever, name="ha-listener", daemon=True).start()


# The log of changes ---

def _ha_db(name):
    db = sqlite3.connect(_HA_DBS[name](), timeout=60, isolation_level=None, check_same_thread=False)
    db.execute("PRAGMA temp_store=MEMORY")
    return contextlib.closing(db)


@contextlib.contextmanager
def _ha_write(name, applying=False):
    """One transaction. With applying, the triggers write nothing into the log."""
    with _ha_db(name) as db:
        db.execute("BEGIN IMMEDIATE")
        try:
            if applying:
                _ha_quiet(db, True)
            yield db
            if applying:
                _ha_quiet(db, False)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise


def _ha_quiet(db, on):
    if on:
        db.execute("INSERT OR REPLACE INTO ha_state(k,v) VALUES('applying','1')")
    else:
        db.execute("DELETE FROM ha_state WHERE k='applying'")


def _ha_get(db, key, default=None):
    row = db.execute("SELECT v FROM ha_state WHERE k=?", (key,)).fetchone()
    return default if row is None else row[0]


def _ha_put_state(db, key, value):
    if value is None:
        db.execute("DELETE FROM ha_state WHERE k=?", (key,))
    else:
        db.execute("INSERT OR REPLACE INTO ha_state(k,v) VALUES(?,?)", (key, str(value)))


def _ha_top(db):
    return (db.execute("SELECT seq FROM sqlite_sequence WHERE name='ha_log'").fetchone() or (0,))[0]


def _ha_tables(name, db):
    """{table: (columns, key columns)} of everything that is copied."""
    version = db.execute("PRAGMA schema_version").fetchone()[0]
    if _ha.tables.get(name, (None,))[0] != version:
        found = {}
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
                                   " AND name NOT LIKE 'messages_fts%'").fetchall():
            info = db.execute('PRAGMA table_info("%s")' % table).fetchall()
            key = [x[1] for x in sorted((x for x in info if x[5]), key=lambda x: x[5])]
            if table not in _HA_SKIP and key:
                found[table] = ([x[1] for x in info], key)
        _ha.tables[name] = (version, found)
    return _ha.tables[name][1]


def _ha_young(name, db):
    """{table: {column: its default}} of columns that this server got just now, by an update.

    The other server may have had them for longer. Until its rows were here once more ("columns" in ha_state is
    written then), a default in such a column only means that nobody has told this server the value yet."""
    version = db.execute("PRAGMA schema_version").fetchone()[0]
    if _ha.young.get(name, (None,))[0] != version:
        known, found = json.loads(_ha_get(db, "columns") or "{}"), {}
        for table, (columns, _) in _ha_tables(name, db).items():
            new = set(columns) - set(known.get(table, columns))
            if new:
                found[table] = {x[1]: x[4] and db.execute("SELECT " + x[4]).fetchone()[0]
                                for x in db.execute('PRAGMA table_info("%s")' % table).fetchall() if x[1] in new}
        _ha.young[name] = (version, found)
    return _ha.young[name][1]


def _ha_settled(name):
    with _ha_write(name) as db:
        _ha_put_state(db, "columns", json.dumps({t: c for t, (c, _) in _ha_tables(name, db).items()}))
    _ha.young.pop(name, None)


def _ha_keys(key, row=""):
    return "json_array(%s)" % ",".join('%s"%s"' % (row, k) for k in key)


def _ha_track(name):
    """Puts the triggers on every table that has none yet, and notes all rows of such a table."""
    with _ha_db(name) as db:
        if _ha.schema.get(name) == db.execute("PRAGMA schema_version").fetchone()[0]:
            return
    with _ha_write(name) as db:
        if _ha.cfg is None:        # separated while this waited for its turn
            return
        db.execute("CREATE TABLE IF NOT EXISTS ha_state(k TEXT PRIMARY KEY, v TEXT)")
        db.execute("CREATE TABLE IF NOT EXISTS ha_log(seq INTEGER PRIMARY KEY AUTOINCREMENT, tbl TEXT NOT NULL,"
                   " key TEXT NOT NULL, op TEXT NOT NULL, ts REAL NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS ha_log_key ON ha_log(tbl, key)")
        db.execute("CREATE TABLE IF NOT EXISTS ha_seen(tbl TEXT, key TEXT, PRIMARY KEY(tbl, key))")
        db.execute("CREATE TABLE IF NOT EXISTS ha_held(tbl TEXT, key TEXT, v TEXT, PRIMARY KEY(tbl, key))")
        if name == "c":
            db.execute("CREATE TABLE IF NOT EXISTS ha_files(path TEXT PRIMARY KEY, size INTEGER, mtime INTEGER, sha TEXT, mode INTEGER)")
            db.execute("CREATE TABLE IF NOT EXISTS ha_splits(id TEXT PRIMARY KEY, ended REAL, summary TEXT)")
            db.execute("CREATE TABLE IF NOT EXISTS ha_conflicts(id TEXT PRIMARY KEY, split TEXT, ts REAL, username TEXT,"
                       " tbl TEXT, key TEXT, label TEXT, kept TEXT, other TEXT, state TEXT)")
        if _ha_get(db, "gen") is None:
            _ha_put_state(db, "gen", os.urandom(8).hex())
        there = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='trigger'")}
        for table, (_, key) in _ha_tables(name, db).items():
            if "ha_i_" + table in there:
                continue
            for letter, event, row in (("i", "INSERT", "NEW."), ("u", "UPDATE", "NEW."), ("d", "DELETE", "OLD.")):
                note = ("INSERT INTO ha_log(tbl,key,op,ts) VALUES('{t}',{k},CASE WHEN '{l}'='u' AND EXISTS(SELECT 1 FROM ha_log"
                        " WHERE tbl='{t}' AND key={k} AND op='i') THEN 'i' ELSE '{l}' END,(julianday('now')-2440587.5)*86400.0);"
                        " DELETE FROM ha_log WHERE tbl='{t}' AND key={k} AND seq<(SELECT max(seq) FROM ha_log);")
                body = note.format(t=table, k=_ha_keys(key, row), l=letter)
                db.execute('CREATE TRIGGER "ha_%s_%s" AFTER %s ON "%s" WHEN NOT EXISTS(SELECT 1 FROM ha_state WHERE k=\'applying\')'
                           " BEGIN %s END" % (letter, table, event, table, body))
                if letter == "u":       # the key itself changed: the old one is gone
                    db.execute('CREATE TRIGGER "ha_k_%s" AFTER UPDATE ON "%s" WHEN %s IS NOT %s AND NOT EXISTS(SELECT 1 FROM ha_state'
                               " WHERE k='applying') BEGIN %s END" % (table, table, _ha_keys(key, "OLD."), _ha_keys(key, "NEW."),
                                                                      note.format(t=table, k=_ha_keys(key, "OLD."), l="d")))
            _ha_mark(db, table, key)
        _ha.schema[name] = db.execute("PRAGMA schema_version").fetchone()[0]


def _ha_mark(db, table, key, where="", args=(), ts=None):
    """Notes rows as changed without touching them. With the time 0, any real change is stronger, here and there."""
    db.execute("DELETE FROM ha_log WHERE tbl=? AND key IN (SELECT %s FROM \"%s\" %s)" % (_ha_keys(key), table, where), (table, *args))
    db.execute("INSERT INTO ha_log(tbl,key,op,ts) SELECT ?,%s,'m',? FROM \"%s\" %s" % (_ha_keys(key), table, where),
               (table, time.time() if ts is None else ts, *args))


def _ha_heal(path):
    """Up to 0.8.7.8, separating two servers could leave triggers behind whose tables were gone. Nothing could be saved then."""
    if not os.path.exists(path):
        return
    with contextlib.closing(sqlite3.connect(str(path), timeout=60)) as db:
        broken = db.execute("SELECT (SELECT count(*) FROM sqlite_master WHERE type='trigger' AND name LIKE 'ha~__~_%' ESCAPE '~')"
                            " AND NOT (SELECT count(*) FROM sqlite_master WHERE type='table' AND name='ha_state')").fetchone()[0]
    if broken:
        log.warning("HA: leftovers of an earlier separation are removed from %s", os.path.basename(str(path)))
        _ha_forget(path)


def _ha_forget(path):
    """Takes everything of HA out of a database: after a restore, or when the servers are separated."""
    with contextlib.closing(sqlite3.connect(str(path), timeout=60, isolation_level=None)) as db, db:
        db.execute("BEGIN IMMEDIATE")      # all or nothing: a trigger without its table would refuse every change
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'ha~__~_%' ESCAPE '~'").fetchall():
            db.execute('DROP TRIGGER "%s"' % name)
        for table in _HA_OWN:
            db.execute("DROP TABLE IF EXISTS " + table)


def _ha_row(db, table, info, key):
    columns, names = info
    extra = ',rowid AS "rowid"' if table == "messages" else ""
    row = db.execute('SELECT %s%s FROM "%s" WHERE %s' % (",".join('"%s"' % c for c in columns), extra, table,
                                                        " AND ".join('"%s" IS ?' % k for k in names)), json.loads(key)).fetchone()
    return None if row is None else dict(zip(columns + ["rowid"], row))


def _ha_encode(row):
    return row and {k: {"$": base64.b64encode(v).decode()} if isinstance(v, bytes) else v for k, v in row.items()}


def _ha_decode(row):
    return row and {k: base64.b64decode(v["$"]) if isinstance(v, dict) else v for k, v in row.items()}


def _ha_changes(name, after):
    """What was changed after a number of the log, as it is now."""
    with _ha_db(name) as db:
        db.execute("BEGIN")
        tables, young, top = _ha_tables(name, db), _ha_young(name, db), _ha_top(db)
        out = {"gen": _ha_get(db, "gen"), "top": top, "next": top, "lost": after > top, "changes": [], "data": HA_DATA}
        size = 0
        for seq, table, key, ts in db.execute("SELECT seq,tbl,key,ts FROM ha_log WHERE seq>? ORDER BY seq", (after,)):
            if size > _HA_CHUNK or len(out["changes"]) >= 1000:
                out["next"] = out["changes"][-1][0]
                break
            if table == "file":
                row = db.execute("SELECT size,sha,mode FROM ha_files WHERE path=?", json.loads(key)).fetchone()
                size += min(row[0], _HA_CHUNK) if row else 0
            elif table in tables:
                row = _ha_row(db, table, tables[table], key)
                for column, default in young.get(table, {}).items() if row else ():
                    if row[column] == default:
                        del row[column]        # the other server keeps what it has
                row = _ha_encode(row)
                size += sum(len(v) if isinstance(v, str) else len(v["$"]) if isinstance(v, dict) else 8 for v in (row or {}).values())
            else:
                continue
            size += 60
            out["changes"].append([seq, table, key, ts, row])
        db.execute("COMMIT")
        return out


def _ha_op_pull(after, gens, wait):
    """The other server asks for changes. That it asks for number N also says that it has saved everything before."""
    for name in _HA_DBS:
        with _ha_db(name) as db:
            gen, top = _ha_get(db, "gen"), _ha_top(db)
        if gens[name] != gen or after[name] > top:       # it follows a log that is gone, so its number says nothing
            return {n: {"gen": gen if n == name else gens[n], "top": top if n == name else after[n], "next": after[n],
                        "lost": n == name, "changes": []} for n in _HA_DBS}
    _ha_ack(after)
    end = time.monotonic() + min(wait, 20)
    while time.monotonic() < end:
        with _ha_db("u") as u, _ha_db("c") as c:
            if _ha_top(u) != after["u"] or _ha_top(c) != after["c"]:
                break
            while time.monotonic() < end and _ha_top(u) == after["u"] and _ha_top(c) == after["c"]:
                time.sleep(0.03)
        break
    return {name: _ha_changes(name, after[name]) for name in _HA_DBS}


def _ha_ack(after):
    for name, number in after.items():
        if number > 0 and _ha.peer_cursor.get(name) != number:
            with _ha_write(name) as db:
                db.execute("DELETE FROM ha_log WHERE seq<=?", (number,))
    with _ha.cursors:
        _ha.peer_cursor = dict(after)
        _ha.cursors.notify_all()


def _ha_tops():
    out = {}
    for name in _HA_DBS:
        with _ha_db(name) as db:
            out[name] = _ha_top(db)
    return out


def _ha_wait_saved(seconds):
    """True when the other server has everything that is saved here now."""
    tops = _ha_tops()
    with _ha.cursors:
        return _ha.cursors.wait_for(lambda: all(_ha.peer_cursor.get(n, -1) >= t for n, t in tops.items()), seconds)


def _ha_confirm():
    """With "safe", an answer goes out only after both servers have saved. Alone, one has to be enough."""
    if _ha_on() and _ha_active() and _ha_set("safe") and _ha_contact() and not _ha.peer.get("offer") \
            and not _ha.peer.get("behind", "the").startswith("the") and time.monotonic() > _ha.slow_until:
        if not _ha_wait_saved(5):
            _ha.slow_until = time.monotonic() + 30        # do not make everyone wait again and again
            _ha.error = "The second server is slow. Some answers went out before it had saved them."


def _ha_op_mark(name):
    """The other server wants a complete copy."""
    _ha_track(name)
    if name == "c":
        _ha_scan(True)
    with _ha_write(name) as db:
        for table, (_, key) in _ha_tables(name, db).items():
            _ha_mark(db, table, key)
        if name == "c":
            db.execute("DELETE FROM ha_log WHERE tbl='file'")
            db.execute("INSERT INTO ha_log(tbl,key,op,ts) SELECT 'file',json_array(path),'m',? FROM ha_files", (time.time(),))
        return _ha_top(db)


# Files ---

def _ha_trees():
    return F22_TREES


def _ha_path(path):
    """The place of a file that the other server names, or an error if it would lie outside."""
    tree, _, rest = path.partition("/")
    base = dict(_ha_trees()).get(tree)
    parts = rest.split("/")
    if base is None or not rest or any(p in ("", ".", "..") or "\0" in p for p in parts):
        raise _HaError("a file outside the known folders was refused")
    target = base.joinpath(*parts)
    for folder in list(target.parents)[:len(parts) - 1]:
        if folder.is_symlink():
            raise _HaError("a file behind a link was refused")
    return target


def _ha_hash(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for piece in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(piece)
    return digest.hexdigest()


def _ha_scan(everything):
    """Finds changed files. The uploads are many, so between the full looks only chats with new uploads are read."""
    with _ha.files_lock:
        if _ha.files is None:
            with _ha_db("c") as db:
                _ha.files = {p: (s, m) for p, s, m in db.execute("SELECT path,size,mtime FROM ha_files")}
        roots = [(n, d, n + "/") for n, d in _ha_trees() if everything or n != "uploads"]
        if not everything:
            with _ha_db("c") as db:
                top = _ha_top(db)
                for (chat,) in db.execute("SELECT DISTINCT a.conv_id FROM ha_log l JOIN attachments a ON l.key=json_array(a.id)"
                                          " WHERE l.tbl='attachments' AND l.seq>?", (_ha.att_seq,)):
                    if chat and "/" not in chat and chat not in (".", ".."):
                        roots.append(("uploads", UPLOADS_DIR / chat, "uploads/%s/" % chat))
                _ha.att_seq = top
        changed, gone = [], []
        for tree, folder, prefix in roots:
            found = set()
            for here, folders, names in os.walk(folder):
                folders[:] = [f for f in folders if not f.startswith(".")]
                for name in names:
                    if name.startswith(".") or name.endswith((".tmp", ".part", ".partial", ".f22tmp")):
                        continue
                    full = os.path.join(here, name)
                    path = prefix + os.path.relpath(full, folder).replace(os.sep, "/")
                    try:
                        path.encode()
                        st = os.lstat(full)
                        if not _ha_stat.S_ISREG(st.st_mode):
                            continue
                        found.add(path)
                        if _ha.files.get(path) == (st.st_size, st.st_mtime_ns):
                            continue
                        sha = _ha_hash(full)
                        now = os.lstat(full)
                    except (OSError, UnicodeEncodeError):
                        continue
                    if (now.st_size, now.st_mtime_ns) == (st.st_size, st.st_mtime_ns):   # else it is still being written
                        changed.append((path, st.st_size, st.st_mtime_ns, sha, st.st_mode & 0o777))
            known = [p for p in _ha.files if p.startswith(prefix)]
            if known and not found and len(known) > 3 and prefix.count("/") == 1:
                # A folder that is suddenly empty is more likely a disk that is missing.
                _ha.error = "The folder %s is empty. NOIR did not empty it on the second server, too." % tree
                continue
            gone += [p for p in known if p not in found]
        if changed or gone:
            with _ha_write("c") as db:
                for item in changed:
                    old = db.execute("SELECT sha FROM ha_files WHERE path=?", (item[0],)).fetchone()
                    db.execute("INSERT OR REPLACE INTO ha_files(path,size,mtime,sha,mode) VALUES(?,?,?,?,?)", item)
                    if old is None or old[0] != item[3]:
                        _ha_log_file(db, item[0], item[2] / 1e9)
                for path in gone:
                    db.execute("DELETE FROM ha_files WHERE path=?", (path,))
                    _ha_log_file(db, path, time.time())
            for item in changed:
                _ha.files[item[0]] = item[1:3]
            for path in gone:
                _ha.files.pop(path, None)


def _ha_log_file(db, path, ts):
    key = json.dumps([path], ensure_ascii=False)
    db.execute("DELETE FROM ha_log WHERE tbl='file' AND key=?", (key,))
    db.execute("INSERT INTO ha_log(tbl,key,op,ts) VALUES('file',?,'u',?)", (key, ts))


def _ha_op_file(path, offset):
    with open(_ha_path(path), "rb") as f:
        f.seek(offset)
        return {}, f.read(_HA_CHUNK)


def _ha_fetch(path, row):
    """Downloads a file to a temporary place, unless the same one is here already."""
    target = _ha_path(path)
    try:
        if target.stat().st_size == row[0] and _ha_hash(target) == row[1]:
            return None
    except OSError:
        pass
    HA_TMP.mkdir(mode=0o700, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=HA_TMP)
    try:
        with os.fdopen(fd, "wb") as f:
            offset = 0
            while offset < row[0]:
                _, data = _ha_call("file", timeout=60, path=path, offset=offset)
                if not data:
                    break
                f.write(data)
                offset += len(data)
        os.chmod(name, row[2] & 0o777)
        return name
    except BaseException:
        os.unlink(name)
        raise


def _ha_place(db, path, name):
    """Puts a downloaded file into its place, or removes the file. The next look must not take it for a change of ours."""
    target = _ha_path(path)
    if name is None:
        target.unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            if target.parent.parent == UPLOADS_DIR:
                target.parent.rmdir()
        db.execute("DELETE FROM ha_files WHERE path=?", (path,))
        _ha.files.pop(path, None)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(name, target)
    except OSError as err:
        if err.errno != 18:       # the folder is on another disk
            raise
        near = target.with_name("." + target.name + ".tmp")
        shutil.copy2(name, near)
        os.replace(near, target)
        os.unlink(name)
    _ha_know(db, path)


def _ha_know(db, path):
    target = _ha_path(path)
    st = target.stat()
    db.execute("INSERT OR REPLACE INTO ha_files(path,size,mtime,sha,mode) VALUES(?,?,?,?,?)",
               (path, st.st_size, st.st_mtime_ns, _ha_hash(target), st.st_mode & 0o777))
    _ha.files[path] = (st.st_size, st.st_mtime_ns)
