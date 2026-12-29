# Settings, the database, and the page to sign in. A part of NOIR: noir.py says how the parts belong together.

# ─── Settings ────────────────────────────────────────────────────────────────
def get_setting(key, default=None, username=None):
    # P3.3 settings are per-user. username=None means "no user context"
    # (daemon-internal reads that must not pick up any user's row).
    if username is None:
        return default
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            row = db.execute("SELECT value FROM settings WHERE username=? AND key=?", (username, key)).fetchone()
    except Exception:
        return default
    if row and str(row[0]).startswith("CV1.") and _keys_secret(key):
        text = _keys_unseal(username, key, row[0])
        return default if text is None else text
    return row[0] if row else default

def set_setting(key, value, username):
    value = _keys_store(username, key, value)
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        db.execute("INSERT OR REPLACE INTO settings (username, key, value) VALUES (?,?,?)", (username, key, value))
        db.commit()

# ─── SQLite ──────────────────────────────────────────────────────────────────
def _add_col(db, table, col, decl):
    """F25-mig: ALTER ADD COLUMN that treats duplicate-column as success.
    Two daemons booting at the same moment on a fresh DB both see the
    pre-migration schema; the loser's ALTER used to raise and kill init_db
    (process death at startup). The race IS the migration completing -
    return False so callers skip one-time side effects."""
    try:
        db.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, decl))
        return True
    except Exception as _e:
        if "duplicate column" in str(_e).lower():
            return False
        raise
# Prompts that come from Agora get the names that NOIR uses. The Android app follows the same
# rule. "Agora" is also Portuguese for "now", so Portuguese text only gets the tags. Paths,
# links, file names and the separate Agora Desktop app keep their names. Chats are never changed.
_AGORA_TAG = re.compile(r"agora_(user_message|runtime_context|compact_control)")
_AGORA_NAME = re.compile(r"(?<![A-Za-z0-9_/.:@-])Agora(?![A-Za-z0-9_/]|\.[A-Za-z0-9_]| Desktop)")
_PORTUGUESE = re.compile(r"(?<![a-zà-ú])(não|você|vocês|uma|são|é)(?![a-zà-ú])")
_NOIR_NAMED_SETTINGS = ("compaction_prompt", "title_prompt", "custom_instructions")


def _noir_names(text):
    text = _AGORA_TAG.sub(r"noir_\1", text)
    return text if _PORTUGUESE.search(text.lower()) else _AGORA_NAME.sub("NOIR", text)


def _noir_names_migrate(db):
    """Once per server: rename in the prompts that are already stored."""
    if db.execute("SELECT 1 FROM settings WHERE username=? AND key='noir_names_applied'", (DAEMON_OWNER,)).fetchone():
        return
    for pid, name, body in db.execute("SELECT id,name,body FROM prompts").fetchall():
        new = _noir_names(name), _noir_names(body)
        if new != (name, body):
            db.execute("UPDATE prompts SET name=?,body=? WHERE id=?", (*new, pid))
    marks = ",".join("?" * len(_NOIR_NAMED_SETTINGS))
    for user, key, value in db.execute("SELECT username,key,value FROM settings WHERE key IN (%s)" % marks,
                                       _NOIR_NAMED_SETTINGS).fetchall():
        if value and _noir_names(value) != value:
            db.execute("UPDATE settings SET value=? WHERE username=? AND key=?", (_noir_names(value), user, key))
    if SYSTEM_PROMPT_PATH.is_file() and not SYSTEM_PROMPT_PATH.is_symlink():
        old = SYSTEM_PROMPT_PATH.read_bytes()
        try:
            new = _noir_names(old.decode("utf-8")).encode("utf-8")
        except UnicodeDecodeError:
            new = old
        if new != old:
            SYSTEM_PROMPT_PATH.with_name("system_prompt.md.bak-before-noir-names").write_bytes(old)
            tmp = SYSTEM_PROMPT_PATH.with_suffix(".tmp")
            tmp.write_bytes(new)
            os.replace(tmp, SYSTEM_PROMPT_PATH)
            _SP_CACHE.clear()
            globals()["SYSTEM_PROMPT"] = load_system_prompt()
    db.execute("INSERT OR REPLACE INTO settings(username,key,value) VALUES(?,'noir_names_applied','1')", (DAEMON_OWNER,))


def init_db():
    # Write-ahead log: reading goes on while somebody writes. The setting stays in the file. The database of the
    # accounts keeps the old way, because servers of different system users can share it.
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        try:
            db.execute("PRAGMA journal_mode=WAL")
        except sqlite3.OperationalError as failure:
            log.warning("the database stays in its old mode: %s", failure)
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY,
            title TEXT DEFAULT 'New Chat',
            created_at REAL,
            updated_at REAL,
            user_id TEXT
        );
        CREATE TABLE IF NOT EXISTS mobile_sync_archives (
            conv_id TEXT PRIMARY KEY,
            generation TEXT NOT NULL,
            projection TEXT NOT NULL,
            payload BLOB NOT NULL
        );
        -- The first sync preview stored a ZIP here; the phone sends those chats again.
        DELETE FROM mobile_sync_archives WHERE substr(payload, 1, 2) = X'504B';
        CREATE TRIGGER IF NOT EXISTS mobile_sync_archive_cleanup AFTER DELETE ON conversations
        BEGIN
            DELETE FROM mobile_sync_archives WHERE conv_id=OLD.id;
        END;
        CREATE TABLE IF NOT EXISTS messages (
            id TEXT PRIMARY KEY,
            conv_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            tool_calls TEXT,
            blocks TEXT,
            ts REAL NOT NULL,
            FOREIGN KEY (conv_id) REFERENCES conversations(id)
        );
        CREATE TABLE IF NOT EXISTS settings (
            username TEXT NOT NULL,
            key TEXT NOT NULL,
            value TEXT,
            PRIMARY KEY (username, key)
        );
        CREATE TABLE IF NOT EXISTS compactions (
            id TEXT PRIMARY KEY,
            conv_id TEXT NOT NULL,
            summary TEXT NOT NULL,
            msg_count INTEGER NOT NULL,
            ts REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conv_id, ts);
        CREATE TABLE IF NOT EXISTS attachments (
            id TEXT PRIMARY KEY,
            conv_id TEXT NOT NULL,
            name TEXT NOT NULL,
            stored_name TEXT NOT NULL,
            mime TEXT,
            size INTEGER NOT NULL,
            source TEXT DEFAULT 'file',
            kind TEXT DEFAULT 'binary',
            ts REAL NOT NULL,
            user_id TEXT,
            guest_id TEXT,
            pending_until REAL
        );
        CREATE INDEX IF NOT EXISTS idx_attachments_conv ON attachments(conv_id);
        CREATE TABLE IF NOT EXISTS conv_folders (
            conv_id TEXT NOT NULL,
            folder TEXT NOT NULL,
            user_id TEXT,
            ts REAL NOT NULL,
            PRIMARY KEY (conv_id, folder)
        );
        CREATE TABLE IF NOT EXISTS user_quota (
            username TEXT PRIMARY KEY,
            used_bytes INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS vault (
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            vtype TEXT DEFAULT 'secret',
            blob TEXT NOT NULL,
            bytes INTEGER NOT NULL,
            updated REAL NOT NULL,
            PRIMARY KEY (username, name)
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            owner TEXT NOT NULL,
            name TEXT NOT NULL,
            cron TEXT NOT NULL,
            prompt TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            conv_id TEXT,
            last_fire TEXT,
            last_result TEXT,
            last_ts REAL,
            created_at REAL
        );
        CREATE INDEX IF NOT EXISTS tasks_owner ON tasks(owner);
        CREATE TABLE IF NOT EXISTS prompts (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            name TEXT NOT NULL,
            body TEXT NOT NULL,
            created REAL NOT NULL,
            updated REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS prompts_user ON prompts(username);
        CREATE TABLE IF NOT EXISTS msg_vec (
            message_id TEXT PRIMARY KEY,
            username TEXT NOT NULL,
            conv_id TEXT NOT NULL,
            model TEXT NOT NULL,
            dim INTEGER NOT NULL,
            vec BLOB NOT NULL,
            ts REAL NOT NULL
        );
        CREATE INDEX IF NOT EXISTS msg_vec_user ON msg_vec(username, model);
        """)
        # One-time P2 migration: compaction tracking column (older DBs lack it)
        cols = {r[1] for r in db.execute("PRAGMA table_info(messages)")}
        if "compacted_at" not in cols:
            if _add_col(db, "messages", "compacted_at", "REAL"):
                log.info("DB migration: added messages.compacted_at")
        # msg_vec was born with
        # message_id INTEGER PRIMARY KEY but messages.id is TEXT (UUID).
        # SQLite treats INTEGER PK as rowid alias (implicit NOT NULL), so
        # every UUID embed insert coerced to NULL and failed -> semantic
        # recall dead on any DB created before this patch. msg_vec is a
        # pure cache (embed top-up rebuilds it), so heal-in-place is safe:
        # drop the old-shape table and recreate with the correct TEXT PK
        # in the same init pass. Already-correct DBs: zero-op.
        _mv40 = {r[1]: r[2] for r in db.execute("PRAGMA table_info(msg_vec)")}
        if _mv40 and str(_mv40.get("message_id", "")).upper() == "INTEGER":
            db.execute("DROP TABLE IF EXISTS msg_vec")
            db.execute("""
                CREATE TABLE msg_vec (
                    message_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL,
                    conv_id TEXT NOT NULL,
                    model TEXT NOT NULL,
                    dim INTEGER NOT NULL,
                    vec BLOB NOT NULL,
                    ts REAL NOT NULL
                )""")
            db.execute("CREATE INDEX IF NOT EXISTS msg_vec_user ON msg_vec(username, model)")
            log.info("DB migration: msg_vec rebuilt with TEXT message_id")
        # One-time P3.2 migration: attachment metadata column (older DBs lack it)
        if "attachments" not in cols:
            if _add_col(db, "messages", "attachments", "TEXT"):
                log.info("DB migration: added messages.attachments")
        # One-time P3.6a migration: reasoning capture column (older DBs lack it)
        if "reasoning" not in cols:
            if _add_col(db, "messages", "reasoning", "TEXT"):
                log.info("DB migration: added messages.reasoning")
        # One-time P3.6e migration: incomplete-generation flag
        if "stopped" not in cols:
            if _add_col(db, "messages", "stopped", "INTEGER DEFAULT 0"):
                log.info("DB migration: added messages.stopped")
        # One-time migration: chronological turn blocks (by design
        # NOIR keeps every Agora feature). JSON list of blocks -
        # {"k":"t"/"r","x":...} text/think, {"k":"x","i":n} tool_log index.
        # NULL = legacy shape; the renderer falls back to the old layout.
        if "blocks" not in cols:
            if _add_col(db, "messages", "blocks", "TEXT"):
                log.info("DB migration: added messages.blocks")
        if "usage" not in cols:   # JSON of _usage_add: what the provider counted for this reply
            _add_col(db, "messages", "usage", "TEXT")
        db.execute("CREATE TABLE IF NOT EXISTS usage_days (username TEXT NOT NULL, day TEXT NOT NULL, provider TEXT NOT NULL,"
                   " model TEXT NOT NULL, requests INTEGER NOT NULL, input INTEGER NOT NULL, told INTEGER NOT NULL,"
                   " cached INTEGER NOT NULL, output INTEGER NOT NULL, PRIMARY KEY (username, day, provider, model))")
        _gr_tables(db)
        _lg_tables(db)
        _steps_table(db)
        _ck_tables(db)
        # One-time P3.3 S2 migration: per-user ownership (backfill to owner)
        ccols = {r[1] for r in db.execute("PRAGMA table_info(conversations)")}
        if "user_id" not in ccols:
            if _add_col(db, "conversations", "user_id", "TEXT"):
                log.info("DB migration: added conversations.user_id")
        db.execute("UPDATE conversations SET user_id=? WHERE user_id IS NULL", (DAEMON_OWNER,))
        # Per-chat model override. JSON object
        # {"provider": id?, "model": id?} - NEVER a key. NULL = user settings rule.
        if "model_override" not in ccols:
            if _add_col(db, "conversations", "model_override", "TEXT"):
                log.info("DB migration: added conversations.model_override")
        # Per-visit guest identity stamp for share conversations.
        # NULL = legacy or non-guest thread. Consent model lives in
        # Handler._guest_can_conv; here we only grow the column.
        if "guest_id" not in ccols:
            if _add_col(db, "conversations", "guest_id", "TEXT"):
                log.info("DB migration: added conversations.guest_id (C03)")
        # U3, the owner "everything else needs to be there"):
        # per-conversation system notes (header menu -> System prompt).
        # Projection-time only, appended to the system prompt by
        # build_api_messages. NULL/'' = prompt byte-identical to pre-U3.
        if "sys_extra" not in ccols:
            if _add_col(db, "conversations", "sys_extra", "TEXT"):
                log.info("DB migration: added conversations.sys_extra (U3)")
        # The guest-scoped list filters (user_id, guest_id) then
        # orders by updated_at - give that plan an index instead of a scan.
        # (Coordinates planned conversations(user_id, updated_at).)
        db.execute("CREATE INDEX IF NOT EXISTS idx_conversations_user_guest ON conversations (user_id, guest_id, updated_at)")
        # Uploader identity + pending lifecycle on attachments.
        # user_id/guest_id record WHO uploaded (per-visit for share guests);
        # pending_until marks a reservation whose file write never finalized
        # (boot hygiene expires those and recomputes quota from disk truth).
        acols = {r[1] for r in db.execute("PRAGMA table_info(attachments)")}
        if "user_id" not in acols:
            if _add_col(db, "attachments", "user_id", "TEXT"):
                log.info("DB migration: added attachments.user_id (V15)")
        if "guest_id" not in acols:
            if _add_col(db, "attachments", "guest_id", "TEXT"):
                log.info("DB migration: added attachments.guest_id (V15)")
        if "pending_until" not in acols:
            if _add_col(db, "attachments", "pending_until", "REAL"):
                log.info("DB migration: added attachments.pending_until (V15)")
        if "folder" not in acols:
            if _add_col(db, "attachments", "folder", "TEXT NOT NULL DEFAULT ''"):
                log.info("DB migration: added attachments.folder (patch34)")
        scols = {r[1] for r in db.execute("PRAGMA table_info(settings)")}
        if "username" not in scols:
            db.execute("CREATE TABLE IF NOT EXISTS settings_new (username TEXT NOT NULL, key TEXT NOT NULL, value TEXT, PRIMARY KEY (username, key))")
            db.execute("INSERT OR IGNORE INTO settings_new (username, key, value) SELECT ?, key, value FROM settings", (DAEMON_OWNER,))
            db.execute("DROP TABLE settings")
            db.execute("ALTER TABLE settings_new RENAME TO settings")
            log.info("DB migration: settings table is now per-user (rows moved to %s)", DAEMON_OWNER)
        # FTS5 full-text index over messages (external content table).
        # Triggers keep it in sync on every message insert/delete, so app
        # code can never desync it. Compaction only MARKS rows
        # (compacted_at) and never deletes them, so compacted history
        # stays recallable: compaction is context management, not erasure.
        fts_exists = db.execute(
            "SELECT name FROM sqlite_master WHERE name='messages_fts'").fetchone()
        if not fts_exists:
            try:
                db.execute("CREATE VIRTUAL TABLE messages_fts USING fts5("
                           "conv_id, role, content, "
                           "content='messages', content_rowid='rowid')")
                db.execute("CREATE TRIGGER messages_fts_ai AFTER INSERT ON messages BEGIN "
                           "INSERT INTO messages_fts(rowid, conv_id, role, content) "
                           "VALUES (NEW.rowid, NEW.conv_id, NEW.role, NEW.content); END;")
                db.execute("CREATE TRIGGER messages_fts_ad AFTER DELETE ON messages BEGIN "
                           "INSERT INTO messages_fts(messages_fts, rowid, conv_id, role, content) "
                           "VALUES ('delete', OLD.rowid, OLD.conv_id, OLD.role, OLD.content); END;")
                db.execute("INSERT INTO messages_fts(messages_fts) VALUES ('rebuild')")
                log.info("S4f6: FTS5 index created and backfilled (%d messages)",
                         db.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
            except Exception as e:
                log.error("S4f6: FTS5 index creation failed - recall degrades to clean errors: %s", e)
        _v15_upload_hygiene(db)   # Expire unfinished upload reservations, recompute quota
        _noir_names_migrate(db)
        db.commit()

# ─── API Key ─────────────────────────────────────────────────────────────────
# The short NOIR intro on the sign-in page and the chat. It is off in the markup and
# switched on by its own script, so it cannot cover a page whose script did not run.
NOIR_SPLASH = _web("splash.html")

WEB_UI_AUTH_TMPL = _web("signin.html")
WEB_UI_AUTH_TMPL = WEB_UI_AUTH_TMPL.replace("\n<body>\n", "\n<body>\n" + NOIR_SPLASH, 1)
