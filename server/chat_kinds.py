# Which chats belong to the phone's assistant. Quick questions to the assistant are many and short, so they have a list
# of their own and a search of their own. A chat without an entry here is an ordinary one. The app and the web share the
# entries: each has the time of its last change, and the newest wins.

_CK_MOST = 20000          # Entries in one request
_CK_DAYS = (0, 7, 30, 90, 365)
_CK_NAMES = {"chats": "chats", "assistant": "assistant chats"}


def _ck_tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS chat_kinds (user_id TEXT NOT NULL, conv_id TEXT NOT NULL,"
               " assistant INTEGER NOT NULL, at INTEGER NOT NULL, PRIMARY KEY (user_id, conv_id))")
    db.execute("CREATE TRIGGER IF NOT EXISTS chat_kinds_cleanup AFTER DELETE ON conversations BEGIN"
               " DELETE FROM chat_kinds WHERE conv_id=OLD.id; END")


def _ck_sql(kind, chat="c"):
    """Narrows a query to one kind of chat. Everything else is every chat."""
    if kind not in _CK_NAMES:
        return ""
    return " AND %sEXISTS (SELECT 1 FROM chat_kinds k WHERE k.user_id=%s.user_id AND k.conv_id=%s.id AND k.assistant=1) " % (
        "" if kind == "assistant" else "NOT ", chat, chat)


def _ck_count(username, kind="assistant"):
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        return db.execute("SELECT count(*) FROM conversations c WHERE c.user_id=?" + _ck_sql(kind), (username,)).fetchone()[0]


def _ck_is_assistant(username, cid):
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        return bool(db.execute("SELECT 1 FROM chat_kinds WHERE user_id=? AND conv_id=? AND assistant=1", (username, cid or "")).fetchone())


def _ck_store(username, entries):
    """entries: chat -> (assistant, time in milliseconds). A phone whose clock is ahead does not win for ever."""
    now = int(time.time() * 1000)
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        db.executemany(
            "INSERT INTO chat_kinds (user_id, conv_id, assistant, at) VALUES (?,?,?,?) ON CONFLICT (user_id, conv_id) DO UPDATE"
            " SET assistant=excluded.assistant, at=excluded.at WHERE excluded.at > at OR (excluded.at = at AND excluded.assistant < assistant)",
            [(username, cid, int(bool(on)), min(int(at), now)) for cid, (on, at) in entries.items()])


def _ck_move(username, ids, assistant):
    """Moves chats by hand. Returns how many there were."""
    now = int(time.time() * 1000)
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        rows = db.execute("SELECT c.id, k.at FROM conversations c LEFT JOIN chat_kinds k ON k.user_id=c.user_id AND k.conv_id=c.id"
                          " WHERE c.user_id=?", (username,)).fetchall()
    # Two moves within one millisecond: the later one counts.
    mine = {cid: max(now, (at or 0) + 1) for cid, at in rows}
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        moved = [(username, cid, int(bool(assistant)), mine[cid]) for cid in dict.fromkeys(ids) if cid in mine]
        db.executemany("INSERT OR REPLACE INTO chat_kinds (user_id, conv_id, assistant, at) VALUES (?,?,?,?)", moved)
    return len(moved)


def _ck_written(username, cid):
    """The user wrote in this chat here, so it is an ordinary one from now on."""
    if _ck_is_assistant(username, cid):
        _ck_move(username, [cid], False)


# Deleting old ones -----------------------------------------------------------
def _ck_days(username):
    """How long assistant chats are kept, and when that was chosen. 0: for ever."""
    try:
        saved = json.loads(get_setting("assistant_chats_days", "", username) or "{}")
        return (saved["v"] if saved.get("v") in _CK_DAYS else 0), int(saved.get("t") or 0)
    except (ValueError, TypeError, AttributeError, KeyError):
        return 0, 0


def _ck_set_days(username, days, at=None):
    now = int(time.time() * 1000)
    at = now if at is None else min(at, now)
    if days in _CK_DAYS and at > _ck_days(username)[1]:
        set_setting("assistant_chats_days", json.dumps({"v": days, "t": at}), username)


def _ck_clean(username):
    days, _at = _ck_days(username)
    if not days:
        return 0
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        old = [r[0] for r in db.execute("SELECT c.id FROM conversations c WHERE c.user_id=? AND c.updated_at<?" + _ck_sql("assistant"),
                                        (username, time.time() - days * 86400))]
    gone = sum(_conv_delete(username, cid) for cid in old if cid not in _STREAMS)
    if gone:
        log.info("Deleted %d old assistant chats of %s", gone, username)
    return gone


# The web page and the app ----------------------------------------------------
def _ck_api(h, username, body=None):
    """The list of chats on the web."""
    if _is_share_principal(username):
        return h._json(403, {"error": "Guests have no assistant."})
    moved = 0
    if body is not None:
        ids = body.get("ids")
        if ids is not None:
            if not isinstance(ids, list) or len(ids) > _CK_MOST or not all(isinstance(i, str) for i in ids):
                return h._json(400, {"error": "ids must be a list of chats."})
            moved = _ck_move(username, ids, body.get("assistant") is True)
        if "days" in body:
            if type(body["days"]) is not int or body["days"] not in _CK_DAYS:
                return h._json(400, {"error": "days must be one of %s." % ", ".join(map(str, _CK_DAYS))})
            _ck_set_days(username, body["days"])
            _ck_clean(username)
    h._json(200, {"count": _ck_count(username), "days": _ck_days(username)[0], "moved": moved})


def _ck_sync(h, username, body):
    """The app sends what changed there and gets everything back."""
    new, days = body.get("kinds", {}), body.get("days")
    try:
        if not isinstance(new, dict) or len(new) > _CK_MOST:
            raise ValueError
        entries = {}
        for cid, (on, at) in new.items():
            if not _valid_conv_id(cid) or type(on) is not bool or type(at) is not int or at < 0:
                raise ValueError
            entries[cid] = (on, at)
        if days is not None:
            value, at = days
            if type(value) is not int or value not in _CK_DAYS or type(at) is not int or at < 0:
                raise ValueError
            _ck_set_days(username, value, at)
    except (ValueError, TypeError):
        return h._json(400, {"error": "invalid kinds"})
    _ck_store(username, entries)
    _ck_clean(username)
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        rows = db.execute("SELECT conv_id, assistant, at FROM chat_kinds WHERE user_id=?", (username,)).fetchall()
    h._json(200, {"kinds": {cid: [bool(on), at] for cid, on, at in rows}, "days": list(_ck_days(username))})


# Searching -------------------------------------------------------------------
def _ck_wanted(args, username, conv_id=None):
    """Which kinds a tool call is about. Models do not always use the exact word."""
    said = str(args.get("kind") or "").strip().lower()
    if re.search(r"both|all|any|every|(chats?|project).*assist|assist.*\b(and|project)", said):
        return ["chats", "assistant"]
    if said:
        return ["assistant" if re.search(r"assist|voice|phone|panel|quick", said) else "chats"]
    return ["assistant" if _ck_is_assistant(username, conv_id) else "chats"]


def _ck_grouped(args, username, conv_id, one):
    """Runs a search for each kind that was asked for, each with its own heading. one(kind) returns (text, found)."""
    if _is_share_principal(username) or not _ck_count(username):
        return one(None)[0]
    kinds = _ck_wanted(args, username, conv_id)
    parts, found = [], False
    for kind in kinds:
        text, some = one(kind)
        found = found or some
        parts.append("== %s ==\n%s" % (_CK_NAMES[kind].capitalize(), text))
    if len(kinds) == 1 and not found:
        other = "chats" if kinds[0] == "assistant" else "assistant"
        parts.append("This was only the %s. kind=%s looks in the %s." % (_CK_NAMES[kinds[0]], other, _CK_NAMES[other]))
    return "\n\n".join(parts)
