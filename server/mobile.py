# Sync with the app. A part of NOIR: noir.py says how the parts belong together.

MANIFEST_WEB = """{"id": "/noir/", "name": "NOIR", "short_name": "NOIR", "description": "Your own AI: chats, memory and tools on your server.", "start_url": "/noir/", "scope": "/noir/", "display": "standalone", "orientation": "any", "background_color": "#05070d", "theme_color": "#05070d", "icons": [{"src": "/noir/static/color.png", "sizes": "192x192", "type": "image/png", "purpose": "any"}, {"src": "/noir/static/color.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable"}]}"""

SERVICE_WORKER = """/* Service worker: keeps the page itself, never an answer of the API. */
const CACHE = 'cairn-shell-v1';
const SHELL = ['./', 'settings', 'static/color.png', 'manifest.webmanifest'];

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(SHELL)).then(() => self.skipWaiting()));
});

self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener('fetch', (e) => {
  if (e.request.method !== 'GET') return;
  const url = new URL(e.request.url);
  if (url.origin !== self.location.origin) return;
  const p = url.pathname;
  if (p.indexOf('/api/') !== -1 || p.indexOf('/v1/') !== -1 || p.indexOf('/health') !== -1) return;
  e.respondWith(
    fetch(e.request).then((resp) => {
      /* cache GOOD same-origin answers only. The old put() also
         stored 404/500 pages and login redirects, then served them back as
         the "offline" copy of that URL. */
      if (resp && resp.ok && resp.type === 'basic') {
        const copy = resp.clone();
        caches.open(CACHE).then((c) => c.put(e.request, copy)).catch(() => {});
      }
      return resp;
    }).catch(() =>
      caches.match(e.request).then((r) => r || caches.match('./'))
    )
  );
});"""

# Stock
# ThreadingHTTPServer is thread-per-connection with NO admission control -
# any client that can reach the port can park as many workers as it likes,
# each held for the full socket timeout. The semaphore below is the budget
# the server never had: over budget gets an immediate 503 + close, never a
# queued thread. Env NOIR_MAX_WORKERS (default 64) is the whole knob; the
# reverse-proxy guidance in /help/tls still applies (limits there help too).
import ssl as _mb_ssl  # noqa: E402
import threading as _h16_th
MAX_WORKERS = max(4, _env_int("NOIR_MAX_WORKERS", 64, 1, 100000))
_TLS_HANDSHAKE_TIMEOUT = 15.0  # Bound on one server-side TLS handshake
HEADER_TIMEOUT_S = 15.0  # Request line + headers must arrive inside
                         # this. The long guard starts only once a
                         # full request exists,
                         # and the header deadline re-arms for EVERY request
                         # on a keep-alive connection (handle_one_request).
PER_IP_MAX = max(4, MAX_WORKERS // 4)  # Per-address live-socket cap.
                         # Enforced only when NOIR faces clients directly
                         # (TLS mode != proxy): behind a reverse proxy every
                         # client shares the proxy's address and the proxy
                         # owns slowloris defence - /help/tls guidance stands.
_ip_live = {}            # Accepted sockets currently held, per peer IP
_ip_lock = _h16_th.Lock()
def _ip_key(ip):
    # An IPv6 host owns a whole /64 - count it as one peer.
    try:
        a = _nc_ip.ip_address(ip)
        if a.version == 6 and a.ipv4_mapped is None:
            return str(_nc_ip.ip_network(ip + "/64", strict=False))
    except ValueError:
        pass
    return ip
_DEADLINES = {}          # Socket -> monotonic wall-clock deadline
_DEADLINE_LOCK = _h16_th.Lock()
def _deadline_arm(sock, seconds):
    with _DEADLINE_LOCK:
        _DEADLINES[sock] = time.monotonic() + seconds
def _deadline_disarm(sock):
    with _DEADLINE_LOCK:
        _DEADLINES.pop(sock, None)
def _deadline_reaper():
    # Settimeout is an IDLE timeout per recv, so
    # one byte every 14 s held a worker forever. This is the real deadline: a
    # socket still inside its header/body window when the clock runs out is
    # shut down, which wakes the blocked recv with EOF and frees the worker.
    import socket as _dl_sock
    while True:
        time.sleep(1.0)
        now = time.monotonic()
        with _DEADLINE_LOCK:
            late = [s for s, d in _DEADLINES.items() if d <= now]
            for s in late:
                _DEADLINES.pop(s, None)
        for s in late:
            try:
                s.shutdown(_dl_sock.SHUT_RDWR)
            except (OSError, ValueError):
                pass
_h16_th.Thread(target=_deadline_reaper, name="r10-deadline", daemon=True).start()
def _ip_admit(ip):
    ip = _ip_key(ip)
    with _ip_lock:
        n = _ip_live.get(ip, 0)
        if n >= PER_IP_MAX:
            return False
        _ip_live[ip] = n + 1
        return True
def _ip_release(ip):
    ip = _ip_key(ip)
    with _ip_lock:
        n = _ip_live.get(ip, 1) - 1
        if n <= 0:
            _ip_live.pop(ip, None)
        else:
            _ip_live[ip] = n

class _BoundedHTTPServer(ThreadingHTTPServer):
    daemon_threads = True  # the historical main posture now lives with the class
    _tls_ctx = None  # Set by _tls_wire; None => plaintext server
    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self._worker_sem = _h16_th.BoundedSemaphore(MAX_WORKERS)
    def _refuse(self, request):
        # Admission refusal (extracted from process_request, same bytes).
        # On a TLS server the peer is still waiting for a ServerHello;
        # raw HTTP bytes would be garbage, so the honest 503 is plaintext-only.
        if self._tls_ctx is None:
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\n"
                                b"Connection: close\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
        self.shutdown_request(request)
    def process_request(self, request, client_address):
        if not self._worker_sem.acquire(blocking=False):
            return self._refuse(request)
        # Per-IP cap AFTER the global slot; an IP refusal hands its
        # global slot straight back. Skipped in proxy mode, where every
        # client shares the proxy's address and the proxy owns slowloris
        # defence (/help/tls guidance unchanged).
        if _TLS_RUNTIME != "proxy" and not _ip_admit(client_address[0]):
            self._worker_sem.release()
            return self._refuse(request)
        _h16_th.Thread(target=self._worker, args=(request, client_address),
                       daemon=True).start()
    def _worker(self, request, client_address):
        try:
            if self._tls_ctx is not None:
                # The TLS handshake happens HERE - per accepted
                # connection, inside a bounded worker - never inside accept.
                # The listener stays a plain socket, so an idle or stalled TCP
                # connection can burn at most ONE worker slot
                # and only until the handshake timeout below fires.
                request = self._tls_ctx.wrap_socket(
                    request, server_side=True, do_handshake_on_connect=False)
                request.settimeout(_TLS_HANDSHAKE_TIMEOUT)
                # Settimeout is a per-recv IDLE timeout; a ClientHello
                # dribbled one byte at a time resets it forever and pins this
                # worker. The reaper is the real wall clock - arm it
                # around the handshake too (it shuts the socket down, which
                # unblocks do_handshake's recv).
                _deadline_arm(request, _TLS_HANDSHAKE_TIMEOUT)
                try:
                    request.do_handshake()
                finally:
                    _deadline_disarm(request)
            self.finish_request(request, client_address)
        except (_mb_ssl.SSLError, ConnectionError, TimeoutError):
            # A scanner, a browser that does not trust the certificate, or a connection that broke off.
            log.debug("connection from %s ended early", client_address[0])
        except Exception:
            self.handle_error(request, client_address)
        finally:
            self.shutdown_request(request)
            if _TLS_RUNTIME != "proxy":  # Mirror of the admission
                _ip_release(client_address[0])  # gate; _TLS_RUNTIME is fixed
                                                # for the life of the process
            self._worker_sem.release()
# NOIR Mobile sync v1. The browser and Android store ordinary conversations.
# This protocol exchanges complete plain-text turns and never replaces history.
_MOBILE_SYNC_PATH = "/api/mobile-sync/v1"
_MOBILE_SYNC_MAX_MESSAGES = 1000
_MOBILE_SYNC_MAX_TEXT = 64 * 1024
_MOBILE_SYNC_MAX_TOTAL = 1024 * 1024
_MOBILE_SYNC_BODY_CAP = 7 * 1024 * 1024


class _MobileSyncError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _mobile_sync_validate(messages):
    if len(messages) > _MOBILE_SYNC_MAX_MESSAGES:
        raise _MobileSyncError(413, "conversation exceeds the sync limit")
    if len(messages) % 2:
        raise _MobileSyncError(422, "sync needs completed user and assistant turns")
    total = 0
    for i, message in enumerate(messages):
        role = "user" if i % 2 == 0 else "assistant"
        if not isinstance(message, dict) or set(message) != {"role", "text"} or message["role"] != role:
            raise _MobileSyncError(422, "sync needs alternating user and assistant messages")
        value = message["text"]
        if not isinstance(value, str) or not value.strip() or "\x00" in value:
            raise _MobileSyncError(422, "sync needs nonempty text messages")
        try:
            size = len(value.encode("utf-8"))
        except UnicodeEncodeError:
            raise _MobileSyncError(422, "invalid message text") from None
        total += size
        if size > _MOBILE_SYNC_MAX_TEXT or total > _MOBILE_SYNC_MAX_TOTAL:
            raise _MobileSyncError(413, "conversation exceeds the sync text limit")


def _mobile_sync_snapshot(db, row):
    cid, title = row
    if cid in _STREAMS:
        raise _MobileSyncError(409, "conversation is generating, try again after it finishes")
    if (db.execute("SELECT 1 FROM attachments WHERE conv_id=? LIMIT 1", (cid,)).fetchone()
            or db.execute("SELECT 1 FROM compactions WHERE conv_id=? LIMIT 1", (cid,)).fetchone()):
        raise _MobileSyncError(422, "attachment and compaction records are outside plain-text sync")
    count, total = db.execute(
        "SELECT count(*), coalesce(sum(length(CAST(content AS BLOB))), 0)"
        " FROM messages WHERE conv_id=?", (cid,)
    ).fetchone()
    if count > _MOBILE_SYNC_MAX_MESSAGES or total > _MOBILE_SYNC_MAX_TOTAL:
        raise _MobileSyncError(413, "conversation exceeds the sync limit")
    rows = db.execute(
        "SELECT role, content, stopped, compacted_at,"
        " attachments IS NOT NULL AND attachments NOT IN ('', '[]', 'null'),"
        " tool_calls IS NOT NULL AND tool_calls NOT IN ('', '[]', 'null')"
        " FROM messages WHERE conv_id=? ORDER BY ts, rowid", (cid,)
    )
    messages = []
    for role, text, stopped, compacted_at, attached, tools in rows:
        if stopped or compacted_at is not None or attached or tools:
            raise _MobileSyncError(422, "this history contains records outside plain-text sync")
        messages.append({"role": role, "text": text})
    _mobile_sync_validate(messages)
    revision = hashlib.sha256(json.dumps(messages, separators=(",", ":")).encode()).hexdigest()
    return {"id": cid, "title": title or "New Chat", "revision": revision, "messages": messages}


def _mobile_sync_append(db, cid, username, body):
    append = body.get("append")
    base = body.get("base")
    if not isinstance(append, list) or not append:
        raise _MobileSyncError(400, "append must contain at least one complete turn")
    _mobile_sync_validate(append)
    row = db.execute(
        "SELECT id, title FROM conversations WHERE id=? AND user_id=?", (cid, username)
    ).fetchone()
    now = time.time()
    if row is None:
        if base is not None or db.execute("SELECT 1 FROM conversations WHERE id=?", (cid,)).fetchone():
            raise _MobileSyncError(404, "conversation not found")
        title = body.get("title")
        if not isinstance(title, str) or not title.strip() or len(title) > 200 or "\x00" in title:
            raise _MobileSyncError(400, "invalid title")
        try:
            title.encode("utf-8")
        except UnicodeEncodeError:
            raise _MobileSyncError(400, "invalid title") from None
        db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id)"
                   " VALUES (?,?,?,?,?)", (cid, title, now, now, username))
    else:
        snapshot = _mobile_sync_snapshot(db, row)
        if base != snapshot["revision"]:
            raise _MobileSyncError(409, "conversation changed, refresh and retry")
        _mobile_sync_validate(snapshot["messages"] + append)
    # Preserve order even for rows imported with timestamps in the future.
    latest = db.execute("SELECT max(ts) FROM messages WHERE conv_id=?", (cid,)).fetchone()[0]
    stamp = max(now, latest if latest is not None else now)
    db.executemany(
        "INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)",
        ((str(uuid.uuid4()), cid, m["role"], m["text"], stamp) for m in append),
    )
    db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))
    return {"count": db.execute("SELECT count(*) FROM messages WHERE conv_id=?", (cid,)).fetchone()[0]}


# A chat travels as pieces named by their SHA-256. Each side sends only the pieces
# the other one lacks, so a long chat costs little after its first sync, and an
# interrupted transfer continues where it stopped. No limit applies to the length of
# a chat; free disk space is what bounds it.
_MOBILE_PIECE = 1024 * 1024
_MOBILE_PIECE_MIN = 32 * 1024
_MOBILE_BATCH = 9 * 1024 * 1024
_MOBILE_MANIFEST_CAP = 64 * 1024 * 1024
_MOBILE_JSON_CAP = 1024 * 1024 * 1024   # Decoded text of one chat; protects server memory.
_MOBILE_FREE_SPACE = 256 * 1024 * 1024
_MOBILE_RECORD = re.compile(rb'\{"id":"')
_mobile_gc_at = {}


def _mobile_pieces_db():
    # Kept outside the conversation database, which is copied whole before an update.
    path = STATE / "mobile_sync.db"
    fresh = not path.exists()
    if fresh:
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
    db = sqlite3.connect(path, timeout=30)
    if fresh:
        db.execute("PRAGMA auto_vacuum=INCREMENTAL")
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("PRAGMA secure_delete=ON")
    db.execute("CREATE TABLE IF NOT EXISTS pieces(username TEXT NOT NULL, hash TEXT NOT NULL,"
               " ts REAL NOT NULL, data BLOB NOT NULL, PRIMARY KEY(username, hash))")
    return db


def _mobile_need_space(size):
    if shutil.disk_usage(STATE).free - size < _MOBILE_FREE_SPACE:
        raise _MobileSyncError(507, "the NOIR server does not have enough free disk space")


def _mobile_split(name, source):
    if not name.endswith(".json"):
        yield from iter(lambda: source.read(_MOBILE_PIECE), b"")
        return
    # Cut before records chosen by content, so one new message changes one piece.
    data = source.read()
    start = 0
    while start < len(data):
        end = min(start + _MOBILE_PIECE, len(data))
        for match in _MOBILE_RECORD.finditer(data, start + _MOBILE_PIECE_MIN, end):
            if zlib.crc32(data[match.start():match.start() + 64]) & 3 == 0:
                end = match.start()
                break
        yield data[start:end]
        start = end


def _mobile_put(pieces, username, data):
    name = hashlib.sha256(data).hexdigest()
    pieces.execute("INSERT INTO pieces(username, hash, ts, data) VALUES(?,?,?,?)"
                   " ON CONFLICT(username, hash) DO UPDATE SET ts=excluded.ts",
                   (username, name, time.time(), zlib.compress(data, 1)))
    return [name, len(data)]


def _mobile_store(pieces, username, name, source):
    return {"name": name, "pieces": [_mobile_put(pieces, username, data) for data in _mobile_split(name, source)]}


def _mobile_unpack(frame):
    inflater = zlib.decompressobj()
    data = inflater.decompress(frame, _MOBILE_PIECE + 1)
    if not data or len(data) > _MOBILE_PIECE or not inflater.eof or inflater.unused_data:
        raise ValueError("invalid sync piece")
    return data


def _mobile_missing(pieces, username, names):
    found = set()
    names = list(names)
    now = time.time()
    for at in range(0, len(names), 500):
        group = names[at:at + 500]
        marks = ",".join("?" * len(group))
        found.update(row[0] for row in pieces.execute(
            "SELECT hash FROM pieces WHERE username=? AND hash IN (%s)" % marks, [username] + group))
        # A planned piece must outlive the cleanup until its chat is committed.
        pieces.execute("UPDATE pieces SET ts=? WHERE username=? AND hash IN (%s)" % marks, [now, username] + group)
    return [name for name in names if name not in found]


def _mobile_gc(username=None, grace=86400.0):
    """Delete pieces that no saved chat uses. The grace period protects running transfers."""
    try:
        with contextlib.closing(_mobile_pieces_db()) as pieces, contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
            owners = [username] if username else [r[0] for r in pieces.execute("SELECT DISTINCT username FROM pieces")]
            for owner in owners:
                live = set()
                for (payload,) in db.execute(
                        "SELECT a.payload FROM mobile_sync_archives a JOIN conversations c ON c.id=a.conv_id"
                        " WHERE c.user_id=?", (owner,)):
                    live.update(piece[0] for member in json.loads(zlib.decompress(payload))
                                for piece in member["pieces"])
                stale = [r[0] for r in pieces.execute("SELECT hash FROM pieces WHERE username=? AND ts<=?",
                                                      (owner, time.time() - grace)) if r[0] not in live]
                pieces.executemany("DELETE FROM pieces WHERE username=? AND hash=?", [(owner, h) for h in stale])
                pieces.commit()
                _mobile_gc_at[owner] = time.time()
            pieces.execute("PRAGMA incremental_vacuum").fetchall()
    except (sqlite3.Error, OSError, ValueError, zlib.error) as err:
        log.warning("Mobile sync cleanup failed: %s", err)


class _MobileArchive:
    """The part of the ZipFile interface that the importer uses, read from stored pieces."""

    def __init__(self, username, members):
        self.username, self.members = username, members
        self.parts = {member["name"]: member["pieces"] for member in members}
        self.db = _mobile_pieces_db()
        self.staged = {}

    def close(self):
        self.db.close()

    def namelist(self):
        return [member["name"] for member in self.members]

    def size(self, name):
        return sum(size for _, size in self.parts[name])

    def chunks(self, name):
        for piece, size in self.parts[name]:
            row = self.db.execute("SELECT data FROM pieces WHERE username=? AND hash=?",
                                  (self.username, piece)).fetchone()
            data = _mobile_unpack(row[0]) if row else b""
            if len(data) != size:
                raise _MobileSyncError(409, "some pieces of this chat are missing; sync again")
            yield data

    def read(self, name):
        if self.size(name) > _MOBILE_JSON_CAP:
            raise _MobileSyncError(413, "the text of this chat is larger than 1 GiB")
        return b"".join(self.chunks(name))

    def extract(self, name, target):
        ready = self.staged.pop(name, None)
        if ready is not None:
            shutil.move(ready, target)
            return
        with open(target, "wb") as output:
            for data in self.chunks(name):
                output.write(data)

    def stage(self, folder, names):
        # Copy media before the database is locked, so other chats are not held up.
        for number, name in enumerate(names):
            path = os.path.join(folder, str(number))
            self.extract(name, path)
            self.staged[name] = path


def _mobile_members(value):
    if not isinstance(value, list) or not value:
        raise ValueError("invalid sync manifest")
    for member in value:
        if (not isinstance(member, dict) or set(member) != {"name", "pieces"}
                or not isinstance(member["name"], str) or not isinstance(member["pieces"], list)
                or any(not isinstance(piece, list) or len(piece) != 2 or not isinstance(piece[0], str)
                       or not re.fullmatch(r"[0-9a-f]{64}", piece[0]) or type(piece[1]) is not int
                       or not 0 < piece[1] <= _MOBILE_PIECE for piece in member["pieces"])):
            raise ValueError("invalid sync manifest")
    return value


def _mobile_archive_state(db, username, cid, generation=None):
    row = db.execute("SELECT title, model_override FROM conversations WHERE id=? AND user_id=?",
                     (cid, username)).fetchone()
    if row is None:
        return None
    messages = db.execute(
        "SELECT id, role, content, ts, attachments, reasoning, tool_calls, blocks, stopped"
        " FROM messages WHERE conv_id=? ORDER BY ts, rowid", (cid,),
    )
    def digest(value):
        return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()
    marks = [[m[0], digest(tuple(m))] for m in messages]
    compactions = db.execute("SELECT id, summary, msg_count, ts FROM compactions WHERE conv_id=? ORDER BY id",
                             (cid,)).fetchall()
    sidecar = db.execute("SELECT generation, projection FROM mobile_sync_archives WHERE conv_id=?",
                         (cid,)).fetchone()
    # An empty generation means that Android has only downloaded this chat so far.
    marker = generation or (sidecar[0] or None if sidecar is not None else None)
    revision = digest([tuple(row), marks, [tuple(c) for c in compactions], marker])
    return revision, marks, tuple(row), sidecar


# mobile_sync_archives.projection, as JSON:
#   marks the message rows that the saved archive describes, in order
#   sources for each row, the digest of the Android message it was made from, or null
#   synced the revision that the saved archive describes
#   accepted the revision created by the last upload; merged tells if it added web changes
#   known for each revision a phone may hold: [row count, title, last visible message ID]
def _mobile_saved(db, cid):
    row = db.execute("SELECT projection, payload FROM mobile_sync_archives WHERE conv_id=?", (cid,)).fetchone()
    if row is None:
        return None, None
    return json.loads(row[0]), json.loads(zlib.decompress(row[1]))


def _mobile_save(db, cid, generation, info, members):
    db.execute("INSERT INTO mobile_sync_archives(conv_id,generation,projection,payload) VALUES(?,?,?,?)"
               " ON CONFLICT(conv_id) DO UPDATE SET generation=excluded.generation,"
               " projection=excluded.projection,payload=excluded.payload",
               (cid, generation, json.dumps(info), zlib.compress(json.dumps(members).encode())))


def _mobile_replace_projection(db, username, sync):
    cid = sync["id"]
    if cid in _STREAMS:
        raise _MobileSyncError(409, "wait for the NOIR response to finish before syncing")
    current = _mobile_archive_state(db, username, cid)
    if (None if current is None else current[0]) != sync["base"]:
        raise _MobileSyncError(409, "this chat changed on NOIR during the sync; sync again")
    if current is None and db.execute("SELECT 1 FROM conversations WHERE id=?", (cid,)).fetchone():
        raise _MobileSyncError(404, "conversation not found")
    return current


def _mobile_source(archive, inline, plan):
    role, content, message, items, tools, reasoning = plan[:6]
    media = [[archive.parts[entry] if entry in archive.parts else hashlib.sha256(inline[entry]).hexdigest(),
              name, mime, kind] for entry, _, name, mime, _, kind in items]
    value = [role, content, message.get("timestamp"), message.get("status") == "STOPPED", tools, reasoning, media]
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()


def _mobile_trim_projection(db, username, sync, current, sources):
    """Delete the rows that the upload changed. Unchanged leading rows and new web rows stay.

    Returns (kept row count, time of the last kept row, latest time for a new row, files to delete)."""
    cid = sync["id"]
    if current is None:
        return 0, 0.0, None, []
    marks = current[1]
    limit = len(marks) - len(sync["web"])
    info, _ = _mobile_saved(db, cid)
    keep = 0
    if info is not None:
        for old, now, before, after in zip(info["marks"], marks[:limit], info["sources"], sources):
            if old != now or before != after:
                break
            keep += 1
    directory = (UPLOADS_DIR / cid).resolve()
    if directory.parent != UPLOADS_DIR.resolve():
        raise _MobileSyncError(404, "conversation not found")
    rows = [(mark[0],) for mark in marks[keep:limit]]
    db.executemany("DELETE FROM msg_vec WHERE message_id=?", rows)
    db.executemany("DELETE FROM messages WHERE id=?", rows)
    used = set()
    times = {}
    for mid, ts, attached in db.execute("SELECT id, ts, attachments FROM messages WHERE conv_id=?", (cid,)):
        times[mid] = ts
        used.update(item.get("id") for item in json.loads(attached or "[]") if isinstance(item, dict))
    retired, files = [], set()
    for aid, owner, size, stored, source in db.execute(
            "SELECT id, user_id, size, stored_name, source FROM attachments WHERE conv_id=?", (cid,)).fetchall():
        if aid in used:
            files.add(stored)
            continue
        if source != "sync":
            _quota_release(db, owner or username, size)
        db.execute("DELETE FROM attachments WHERE id=?", (aid,))
        retired.append(stored)
    targets = [(directory / stored).resolve() for stored in retired if stored not in files]
    before = times[marks[limit][0]] - 0.001 if sync["web"] else None
    return keep, times[marks[keep - 1][0]] if keep else 0.0, before, [t for t in targets if t.parent == directory]


def _mobile_finalize_archive(db, sync, sources):
    cid = sync["id"]
    revision, marks, row, _ = _mobile_archive_state(db, sync["username"], cid, sync["operation"])
    own = len(marks) - len(sync["web"])
    if own != len(sources):
        raise ValueError("the saved chat does not match the upload")
    sync["revision"] = revision
    info = {"marks": marks, "sources": sources + [None] * len(sync["web"]),
            "accepted": revision, "synced": revision, "merged": sync["merged"],
            "known": {revision: [len(marks), row[0], sync["tail"]],
                      # What the phone holds until it has fetched a merged result.
                      sync["operation"]: [own, sync["phone_title"], sync["phone_tail"]]}}
    _mobile_save(db, cid, sync["operation"], info, sync["members"])


def _mobile_check_archive(archive):
    names = archive.namelist()
    if len(set(names)) != len(names):
        raise ValueError("duplicate member in conversation sync archive")
    allowed = ("conv/items/", "media/images/", "media/videos/", "media/drafts/", "media/files/")
    fixed = {"manifest.json", "conv/index.json", "conv/tasks.json"}
    for name in names:
        if ((name not in fixed and not name.startswith(allowed)) or chr(92) in name
                or any(segment in ("", ".", "..") for segment in name.split("/"))):
            raise ValueError("invalid member in conversation sync archive")
    manifest = json.loads(archive.read("manifest.json"))
    if (not isinstance(manifest, dict) or manifest.get("agora_export_version") not in (5, 6)
            or manifest.get("categories") != ["conversations"] or manifest.get("has_api_keys")):
        raise ValueError("sync requires a conversation-only Agora archive")
    return manifest["agora_export_version"]


def _mobile_graph(archive, cid):
    conversations = list(_native_agora_records(archive))
    if len(conversations) != 1 or conversations[0][0]["id"] != cid:
        raise ValueError("sync archive must contain the linked conversation only")
    conversation, messages = conversations[0]
    _validate_agora_messages(cid, messages)
    active = _agora_visible_history(conversation, messages)
    return str(conversation.get("title") or "Imported conversation")[:200], active[-1]["id"] if active else None


def _mobile_native(username, cid, message_ids=None):
    path, stats, _ = _build_cairn_export(username, only_id=cid, message_ids=message_ids)
    if stats["missing_files"]:
        Path(path).unlink(missing_ok=True)
        raise _MobileSyncError(409, "Some NOIR chat media is missing. Both copies were kept.")
    return path


def _mobile_store_native(username, cid):
    path = _mobile_native(username, cid)
    try:
        with zipfile.ZipFile(path) as web, contextlib.closing(_mobile_pieces_db()) as pieces:
            _mobile_need_space(sum(item.file_size for item in web.infolist()))
            members = []
            for name in web.namelist():
                with web.open(name) as source:
                    members.append(_mobile_store(pieces, username, name, source))
                pieces.commit()
            messages = json.loads(web.read("conversations.json"))["messages"]
    finally:
        Path(path).unlink(missing_ok=True)
    return members, messages[-1]["id"] if messages else None


def _mobile_overlay(username, cid, archive, new_ids, title):
    """Add NOIR's new native turns to the last selected branch without dropping other branches."""
    native = _mobile_native(username, cid, set(new_ids))
    try:
        with zipfile.ZipFile(native) as web, contextlib.closing(_mobile_pieces_db()) as pieces:
            index = json.loads(archive.read("conv/index.json"))
            entry = index["conversations"][0]["entry"]
            graph = json.loads(archive.read(entry))
            webgraph = json.loads(web.read("conversations.json"))
            conversation = graph["conversations"][0]
            conversation["title"] = title
            conversation["lastUpdated"] = max(conversation.get("lastUpdated", 0),
                                              max((m.get("timestamp", 0) for m in graph["messages"]), default=0))
            active = _agora_visible_history(conversation, graph["messages"])
            previous = active[-1] if active else None
            parent = previous.get("id") if previous else None
            if new_ids:
                incoming = webgraph["messages"]
                if {m["id"] for m in incoming} != set(new_ids):
                    raise _MobileSyncError(412, "NOIR added records that cannot be merged. Both copies were kept.")
                if {m["id"] for m in graph["messages"]} & set(new_ids):
                    raise _MobileSyncError(412, "Both copies contain the same new message. Both copies were kept.")
                previous_run = previous.get("runId") if previous else None
                selected_messages = json.loads(conversation.get("selectedBranchesJson") or "{}")
                selected_runs = json.loads(conversation.get("selectedRunBranchesJson") or "{}")
                scoped_runs = {m["runId"] for m in incoming}
                # A NOIR run ID is stable for its first native message. If an assistant
                # arrives after its already-synced question, fork a fresh archive run ID.
                replacements = {rid: str(uuid.uuid5(uuid.NAMESPACE_URL, "noir-rich:" + next(
                    m["id"] for m in incoming if m["runId"] == rid))) for rid in scoped_runs}
                for run in webgraph["runs"]:
                    if run["id"] not in scoped_runs:
                        continue
                    run = dict(run, id=replacements[run["id"]], parentRunId=previous_run)
                    selected_runs[str(previous_run) if previous_run else "null"] = run["id"]
                    previous_run = run["id"]
                    graph.setdefault("runs", []).append(run)
                counts = {}
                for message in incoming:
                    rid = replacements[message["runId"]]
                    message.update(parentId=parent, runId=rid, runSequence=counts.get(rid, 0))
                    counts[rid] = message["runSequence"] + 1
                    selected_messages[str(parent) if parent else "null"] = message["id"]
                    parent = message["id"]
                    graph["messages"].append(message)
                conversation["selectedBranchesJson"] = json.dumps(selected_messages)
                conversation["selectedRunBranchesJson"] = json.dumps(selected_runs)
                conversation["lastUpdated"] = max(conversation["lastUpdated"], incoming[-1]["timestamp"])
            graph["compactions"] = webgraph.get("compactions", [])
            extra = [name for name in web.namelist() if name.startswith("media/") and name not in archive.parts]
            index["conversations"][0]["mediaEntries"] = sorted(
                set(index["conversations"][0].get("mediaEntries", [])) | set(extra))
            _mobile_need_space(sum(web.getinfo(name).file_size for name in extra))
            members = [member for member in archive.members if member["name"] not in (entry, "conv/index.json")]
            for name in extra:
                with web.open(name) as source:
                    members.append(_mobile_store(pieces, username, name, source))
            for name, value in ((entry, graph), ("conv/index.json", index)):
                data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "surrogatepass")
                members.append(_mobile_store(pieces, username, name, io.BytesIO(data)))
            pieces.commit()
        return members, parent
    finally:
        Path(native).unlink(missing_ok=True)


_MOBILE_EDITED = "NOIR edited older history. Both copies were kept."


def _mobile_download(username, cid, native):
    """Bring the saved archive up to date with the web chat. Returns (revision, members)."""
    if cid in _STREAMS:
        raise _MobileSyncError(409, "wait for the NOIR response to finish before syncing")
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        db.execute("BEGIN")
        state = _mobile_archive_state(db, username, cid)
        if state is None:
            raise _MobileSyncError(404, "conversation not found")
        info, members = _mobile_saved(db, cid)
    revision, marks, row, sidecar = state
    rich = members is not None and any(m["name"] == "conv/index.json" for m in members)
    if members is not None and not native:
        with contextlib.closing(_mobile_pieces_db()) as pieces:
            intact = not _mobile_missing(pieces, username, {p[0] for m in members for p in m["pieces"]})
            pieces.commit()
        if intact and info["synced"] == revision:
            return revision, members
        if rich and not intact:
            raise _MobileSyncError(412, "NOIR's saved copy of this chat is incomplete. Both copies were kept.")
    if rich and not native:
        count = len(info["marks"])
        if marks[:count] != info["marks"]:
            raise _MobileSyncError(412, _MOBILE_EDITED)
        with contextlib.closing(_MobileArchive(username, members)) as archive:
            members, tail = _mobile_overlay(username, cid, archive, [m[0] for m in marks[count:]], row[0])
        sources = info["sources"] + [None] * (len(marks) - count)
    else:
        members, tail = _mobile_store_native(username, cid)
        sources = [None] * len(marks)
    info = info or {"accepted": None, "merged": False, "known": {}}
    # Only revisions whose rows still lead this history can be merged later.
    known = {key: value for key, value in list(info["known"].items())[-50:]
             if marks[:value[0]] == info["marks"][:value[0]]}
    known[revision] = [len(marks), row[0], tail]
    info.update(marks=marks, sources=sources, synced=revision, known=known)
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        db.execute("BEGIN IMMEDIATE")
        latest = _mobile_archive_state(db, username, cid)
        if latest is None or latest[0] != revision:
            raise _MobileSyncError(409, "the chat changed while it was being prepared; sync again")
        _mobile_save(db, cid, sidecar[0] if sidecar else "", info, members)
        db.commit()
    return revision, members


def _mobile_commit(username, cid, members, base, operation):
    """Save an upload. Changes made on NOIR since base are merged when they do not conflict."""
    folder = None
    archive = _MobileArchive(username, members)
    try:
        if _mobile_missing(archive.db, username, {p[0] for m in members for p in m["pieces"]}):
            raise _MobileSyncError(409, "some pieces of this chat are missing; sync again")
        archive.db.commit()
        version = _mobile_check_archive(archive)
        title, tail = _mobile_graph(archive, cid)
        with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
            db.execute("BEGIN")
            state = _mobile_archive_state(db, username, cid)
            info, saved = _mobile_saved(db, cid)
        current = state[0] if state else None
        sync = {"id": cid, "base": current, "username": username, "operation": operation, "web": set(),
                "merged": False, "tail": tail, "phone_tail": tail, "phone_title": title}
        if base != current:
            point = info["known"].get(base) if info and base else None
            if state is None or point is None:
                raise _MobileSyncError(412, "This chat changed on both Android and NOIR. Both copies were kept.")
            count, old_title, old_tail = point
            if state[1][:count] != info["marks"][:count]:
                raise _MobileSyncError(412, _MOBILE_EDITED)
            web = [mark[0] for mark in state[1][count:]]
            if web and tail != old_tail:
                raise _MobileSyncError(412, "This chat continued on both Android and NOIR. Both copies were kept.")
            merged_title = state[2][0] if title == old_title else title
            if web or merged_title != title:
                merged, sync["tail"] = _mobile_overlay(username, cid, archive, web, merged_title)
                archive.close()
                archive = _MobileArchive(username, merged)
                sync.update(web=set(web), merged=True)
        sync["members"] = archive.members
        before = {json.dumps(m["pieces"]) for m in saved or []}
        fresh = [m["name"] for m in archive.members
                 if m["name"].startswith("media/") and json.dumps(m["pieces"]) not in before]
        _mobile_need_space(2 * sum(archive.size(name) for name in fresh))
        folder = tempfile.mkdtemp(prefix="noir-sync-", dir=STATE)
        archive.stage(folder, fresh)
        _import_cairn_archive(archive, username, False, version=version, sync=sync)
    finally:
        archive.close()
        if folder is not None:
            shutil.rmtree(folder, ignore_errors=True)
    if time.time() - _mobile_gc_at.get(username, 0) > 3600:
        _mobile_gc(username)
    return {"revision": sync["revision"], "merged": sync["merged"]}


def _mobile_send(handler, data, mime, headers=()):
    handler.send_response(200)
    handler.send_header("Content-Type", mime)
    handler.send_header("Content-Length", str(len(data)))
    for name, value in headers:
        handler.send_header(name, value)
    handler.end_headers()
    handler.wfile.write(data)


def _mobile_piece_names(handler, limit):
    body = handler._json_object_body(_MOBILE_BATCH)
    if body is None:
        return None
    names = body.get("pieces")
    if (not isinstance(names, list) or len(names) > limit
            or any(not isinstance(name, str) or not re.fullmatch(r"[0-9a-f]{64}", name) for name in names)):
        raise ValueError("invalid piece list")
    return names


def _mobile_pieces_handler(handler, username, action):
    with contextlib.closing(_mobile_pieces_db()) as pieces:
        if action == "plan":
            names = _mobile_piece_names(handler, 100000)
            if names is not None:
                missing = _mobile_missing(pieces, username, names)
                pieces.commit()
                handler._json(200, {"missing": missing})
        elif action == "fetch":
            names = _mobile_piece_names(handler, 256)
            if names is None:
                return
            frames = []
            for name in names:
                row = pieces.execute("SELECT data FROM pieces WHERE username=? AND hash=?", (username, name)).fetchone()
                if row is None:
                    raise _MobileSyncError(409, "some pieces of this chat are missing; sync again")
                frames.append(len(row[0]).to_bytes(4, "big") + row[0])
                if sum(map(len, frames)) > _MOBILE_BATCH:
                    raise _MobileSyncError(413, "too many pieces in one request")
            _mobile_send(handler, b"".join(frames), "application/octet-stream")
        elif action == "store":
            body = handler._read_body(_MOBILE_BATCH)
            if body is None:
                return
            _mobile_need_space(len(body))
            at = count = 0
            while at < len(body):
                size = int.from_bytes(body[at:at + 4], "big")
                frame = body[at + 4:at + 4 + size]
                if len(frame) != size or not size:
                    raise ValueError("truncated sync piece")
                _mobile_put(pieces, username, _mobile_unpack(frame))
                at += 4 + size
                count += 1
            pieces.commit()
            handler._json(200, {"stored": count})
        else:
            raise _MobileSyncError(404, "unknown mobile sync route")


def _mobile_archive_handler(handler, username, path, query, write):
    try:
        if path.startswith("/pieces"):
            if not write:
                raise _MobileSyncError(404, "unknown mobile sync route")
            _mobile_pieces_handler(handler, username, path[len("/pieces/"):])
            return
        cid = query.get("id", "")
        if not _valid_conv_id(cid):
            raise _MobileSyncError(400, "invalid conversation id")
        if write:
            base = handler.headers.get("X-Noir-Sync-Base", "")
            operation = handler.headers.get("X-Noir-Sync-Operation", "")
            if base != "new" and not re.fullmatch(r"[0-9a-f]{64}|[0-9a-f]{32}", base):
                raise _MobileSyncError(400, "a sync revision is required")
            if not re.fullmatch(r"[0-9a-f]{32}", operation):
                raise _MobileSyncError(400, "a valid sync operation is required")
            body = handler._json_object_body(_MOBILE_MANIFEST_CAP)
            if body is not None:
                handler._json(200, _mobile_commit(username, cid, _mobile_members(body.get("members")),
                                                  None if base == "new" else base, operation))
        elif query.get("peek") == "1":
            with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
                db.execute("BEGIN")
                state = _mobile_archive_state(db, username, cid)
            if state is None:
                raise _MobileSyncError(404, "conversation not found")
            info = json.loads(state[3][1]) if state[3] else {}
            # A phone that lost the reply to its upload recognises it here. merged tells
            # that NOIR has more than the phone sent, now or already at that time.
            handler._json(200, {"revision": state[0], "operation": state[3][0] or None if state[3] else None,
                                "merged": bool(info) and (info["merged"] or info["accepted"] != state[0])})
        else:
            revision, members = _mobile_download(username, cid, query.get("native") == "1")
            _mobile_send(handler, json.dumps({"members": members}).encode(), "application/json",
                         [("ETag", '"' + revision + '"')])
    except _MobileSyncError as err:
        handler._json(err.status, {"error": str(err)})
    except (ValueError, KeyError, TypeError, zlib.error):
        handler._json(400, {"error": "invalid conversation sync archive"})


_MOBILE_LIBRARY_CAP = 24 * 1024 * 1024
# What the user can leave out of the sync with the app. The choice itself is the same on both sides. The app keeps to it, because
# only the app starts a sync: if the server left something out of its answers, that would look as if it had been deleted.
_SYNC_PARTS = ("chats", "memories", "prompts", "skills", "settings", "profile", "tasks", "face")


def _sync_off(username):
    return [p for p in _SYNC_PARTS if p in get_setting("sync_off", "", username).split(",")]


def _sync_off_text(parts):
    """What to save for a list of parts, or None if it is not one. A newer app may know more of them."""
    return ",".join(p for p in _SYNC_PARTS if p in parts) if isinstance(parts, list) and all(isinstance(p, str) for p in parts) else None


def _sync_off_handler(handler, username, write):
    if write:
        body = handler._json_object_body(4096)
        if body is None:
            return
        text = _sync_off_text(body.get("off"))
        if text is None:
            return handler._json(400, {"error": "invalid choice"})
        set_setting("sync_off", text, username)
    handler._json(200, {"off": _sync_off(username)})


_MOBILE_LIBRARY_SETTINGS = {"compaction_prompt": COMPACT_PROMPT_CAP, "face": 400}


def _mobile_files(directory, find, kind, cap, total_cap):
    """The files of a library as entries. [find] gives the only path that a name may have."""
    entries, total, descriptions = {}, 0, _mem_meta_read(directory)
    for path in directory.glob("*.md"):
        if path.is_symlink() or not path.is_file() or chr(92) in path.name or find(path.name) != path:
            continue
        data = path.read_bytes()
        total += len(data)
        if total > total_cap or len(data) > cap or len(entries) >= 2048:
            raise _MobileSyncError(413, "%s library exceeds sync limits" % kind)
        entries[kind + ":" + path.name] = {"text": data.decode("utf-8"), "label": descriptions.get(path.name, "")}
    return entries


def _mobile_library_snapshot(db, username, directory, skills=None, face=False):
    """[skills] is the folder with the skills if the app asks for them, [face] whether it asks for the look of the face. An older app would take an entry that it does not know for
    one that the user deleted on the phone."""
    entries = _mobile_files(directory, lambda name: _memory_file_path(name, username), "memory", MEMORY_FILE_CAP, MEMORY_TOTAL_CAP)
    if skills is not None:
        entries.update(_mobile_files(skills, lambda name: _skill_file_path(name, username), "skill", SKILL_FILE_CAP, SKILL_TOTAL_CAP))
    for pid, name, body in db.execute("SELECT id,name,body FROM prompts WHERE username=?", (username,)):
        entries["prompt:" + pid] = {"label": name, "text": body}
    for key, value in db.execute("SELECT key,value FROM settings WHERE username=?", (username,)):
        if key == "face":
            value = face and _face_text(value) or ""
        if key in _MOBILE_LIBRARY_SETTINGS and value.strip():
            entries["setting:" + key] = {"label": "", "text": value}
    revision = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    return revision, entries


def _mobile_library_validate(username, changes, current, skills=None, face=False):
    updated = current.copy()
    for key, value in changes.items():
        kind, _, name = key.partition(":")
        if (kind == "memory" and (chr(92) in name or any(ord(c) < 32 for c in name)
                                   or _memory_file_path(name, username) is None)
                or kind == "skill" and (skills is None or chr(92) in name or any(ord(c) < 32 for c in name)
                                        or _skill_file_path(name, username) is None)
                or kind == "prompt" and not _valid_conv_id(name)
                or kind == "setting" and (name not in _MOBILE_LIBRARY_SETTINGS or name == "face" and not face)
                or kind not in ("memory", "skill", "prompt", "setting")):
            raise _MobileSyncError(400, "invalid library entry identity")
        if value is None:
            updated.pop(key, None)
            continue
        if (not isinstance(value, dict) or set(value) != {"text", "label"}
                or any(not isinstance(v, str) for v in value.values())):
            raise _MobileSyncError(400, "invalid library entry")
        label, body = value["label"], value["text"]
        if kind == "memory":
            if len(label) > DESC_MAX or len(body.encode()) > MEMORY_FILE_CAP:
                raise _MobileSyncError(413, "memory text or description exceeds the sync limit")
        elif kind == "skill":
            if len(label) > DESC_MAX or len(body.encode()) > SKILL_FILE_CAP:
                raise _MobileSyncError(413, "the skill %s is too long for NOIR" % name)
        elif kind == "setting":
            if label or not body.strip() or len(body.encode()) > _MOBILE_LIBRARY_SETTINGS[name] or name == "face" and _face_text(body) != body:
                raise _MobileSyncError(400, "invalid portable setting")
        elif (not label.strip() or not body.strip() or len(label) > 120 or len(body) > USER_PERSONA_CAP
              or any((ord(c) < 32 and c not in "\n\t") or ord(c) == 127 for c in label + body)):
            raise _MobileSyncError(400, "prompt title or text exceeds library limits")
        updated[key] = value
    if sum(k.startswith("prompt:") for k in updated) > 20:
        raise _MobileSyncError(413, "prompt library is full (20 max)")
    memory = [v for k, v in updated.items() if k.startswith("memory:")]
    if len(memory) > 2048 or sum(len(v["text"].encode()) for v in memory) > MEMORY_TOTAL_CAP:
        raise _MobileSyncError(413, "account memory exceeds the sync limit")
    skill_texts = [v["text"] for k, v in updated.items() if k.startswith("skill:")]
    if len(skill_texts) > 2048 or sum(len(t.encode()) for t in skill_texts) > SKILL_TOTAL_CAP:
        raise _MobileSyncError(413, "the skills exceed the sync limit")


def _mobile_library_apply(db, username, directory, changes, skills=None):
    originals = {}
    folders = {"memory": directory, "skill": skills}
    descriptions = {kind: _mem_meta_read(folder) for kind, folder in folders.items() if folder is not None}
    touched = {}    # kind -> {file name: whether it is new, None if it is gone}
    now = time.time()

    def write(path, data):
        originals[path] = path.read_bytes() if path.exists() else None
        if data is None:
            path.unlink(missing_ok=True)
        else:
            _write_whole(path, data)

    try:
        for key, value in changes.items():
            kind, _, name = key.partition(":")
            if kind == "setting":
                if value is None:
                    db.execute("DELETE FROM settings WHERE username=? AND key=?", (username, name))
                else:
                    db.execute("INSERT OR REPLACE INTO settings(username,key,value) VALUES(?,?,?)",
                               (username, name, value["text"]))
                continue
            if kind == "prompt":
                if value is None:
                    db.execute("DELETE FROM prompts WHERE id=? AND username=?", (name, username))
                else:
                    row = db.execute("SELECT username FROM prompts WHERE id=?", (name,)).fetchone()
                    if row is not None and row[0] != username:
                        raise _MobileSyncError(409, "prompt identity collision")
                    db.execute("INSERT INTO prompts(id,username,name,body,created,updated) VALUES(?,?,?,?,?,?)"
                               " ON CONFLICT(id) DO UPDATE SET name=excluded.name,body=excluded.body,updated=excluded.updated",
                               (name, username, value["label"], value["text"], now, now))
                continue
            folder = folders[kind]
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            path = folder / name
            if path.is_symlink():
                raise _MobileSyncError(409, "a %s name is already in use" % kind)
            touched.setdefault(kind, {})[name] = None if value is None else not path.exists()
            write(path, value["text"].encode() if value is not None else None)
            if value is not None and value["label"]:
                descriptions[kind][name] = value["label"]
            else:
                descriptions[kind].pop(name, None)
        for kind in touched:
            meta = folders[kind] / "memory_meta.json"
            if meta.is_symlink():
                raise _MobileSyncError(409, "the %s catalog cannot be updated" % kind)
            write(meta, json.dumps(descriptions[kind], sort_keys=True).encode())
        chosen = _skills_selected(username) if "skill" in touched else None
        if chosen is not None:      # a new skill is on, as if it was saved here
            write(_skills_sel_path(username), json.dumps({"selected": sorted(
                {n for n in chosen if touched["skill"].get(n, False) is not None} | {n for n, new in touched["skill"].items() if new})}).encode())
        db.commit()
    except Exception:
        for path, data in reversed(list(originals.items())):
            if data is None:
                path.unlink(missing_ok=True)
            else:
                _write_whole(path, data)
        raise


def _mobile_library_handler(handler, username, write, with_skills=False, with_face=False):
    body = handler._json_object_body(_MOBILE_LIBRARY_CAP) if write else None
    if write and body is None:
        return
    directory = _user_memory_dir(username)
    skills = _user_skills_dir(username) if with_skills else None
    try:
        if directory is None or directory.is_symlink() or with_skills and (skills is None or skills.is_symlink()):
            raise _MobileSyncError(403, "memory namespace is unavailable")
        with _MEMORY_LOCK, _SKILLS_LOCK, sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            revision, entries = _mobile_library_snapshot(db, username, directory, skills, with_face)
            if write:
                if body.get("base") != revision:
                    raise _MobileSyncError(409, "the NOIR account library changed; retry sync")
                changes = body.get("changes")
                if not isinstance(changes, dict) or len(changes) > 4096:
                    raise _MobileSyncError(400, "invalid library changes")
                _mobile_library_validate(username, changes, entries, skills, with_face)
                _mobile_library_apply(db, username, directory, changes, skills)
        if write:
            _sp_clear_principal(username)
        handler._json(200, {"ok": True} if write else {"revision": revision, "entries": entries, "skills": with_skills, "skill_bytes": SKILL_FILE_CAP, "face": with_face})
    except _MobileSyncError as err:
        handler._json(err.status, {"error": str(err)})
    except (UnicodeError, OSError):
        log.exception("Mobile account library transfer failed")
        handler._json(409, {"error": "NOIR could not read or update the account library"})


def _mobile_sync_proxy_for_all():
    """The owner turned app sync through a TLS proxy on this machine on for every account."""
    return str(get_setting("mobile_sync_proxy", "", DAEMON_OWNER) or "") == "1"


def _mobile_sync_proxy_allowed(username):
    """Off by default, because the proxy can read what is synced. Each account decides for its own data."""
    return _mobile_sync_proxy_for_all() or str(get_setting("mobile_sync_proxy_own", "", username) or "") == "1"


def _mobile_sync_proxy_api(handler):
    """POST /api/tls/app: turn app sync through the proxy on or off for the own account."""
    user = handler._need_user()
    if user is None:
        return
    if user["role"] == "guest" or _is_share_principal(user["username"]):
        handler._json(403, {"error": "app sync requires a regular account"})
        return
    body = handler._json_object_body(4096)
    if body is None:
        return
    if not isinstance(body.get("allow"), bool):
        handler._json(400, {"error": "allow must be true or false"})
        return
    set_setting("mobile_sync_proxy_own", "1" if body["allow"] else "", user["username"])
    handler._json(200, {"ok": True, "own": body["allow"]})


def _mobile_sync_from_proxy(handler):
    """True only for a request that a proxy on this machine received over HTTPS.

    A loopback peer alone proves nothing, and neither does the header: anyone on the
    network can send it. So both are needed, and the header must be there exactly once."""
    return (not TLS_SERVED
            and handler.client_address[0] in ("127.0.0.1", "::1", "::ffff:127.0.0.1")
            and bool(handler.headers.get("X-Forwarded-For"))
            and [v.strip().lower() for v in handler.headers.get_all("X-Forwarded-Proto") or []] == ["https"])
