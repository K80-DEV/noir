# Two servers: taking changes in and merging. A part of NOIR: noir.py says how the parts belong together.

# --- Different versions ---
# During an update the two servers have different databases for a while.
#  * New columns and tables: the older server leaves out what it does not know. When it gets them, the
#    other one notes those tables again (_ha_op_schema), so they are copied once more, complete.
#  * Anything else (renamed, removed, another meaning): raise HA_DATA by one and add a function to
#    _HA_UP. The newer server translates what the older one sends. The older one gets nothing until it
#    is updated; the log keeps everything for it. tests/test_ha.py fails if this was forgotten.
HA_DATA = 1
_HA_UP = {}       # {old number: function(database, table, key, row) -> list of (table, key, row)}


def _ha_translate(data, name, changes):
    for number in range(data, HA_DATA):
        out = []
        for seq, table, key, ts, row in changes:
            out += [[seq, t, k, ts, r] for t, k, r in _HA_UP[number](name, table, key, row)]
        changes = out
    return changes


def _ha_again(db, table, key):
    """Sends all rows once more, except those that are on the list with a real change already."""
    _ha_mark(db, table, key, "WHERE %s NOT IN (SELECT key FROM ha_log WHERE tbl=?)" % _ha_keys(key), (table,), 0)


def _ha_op_schema(name, tables, data):
    """The other server tells what it can store. Rows with something that it could not store before go there again."""
    if data > HA_DATA:
        return {}
    with _ha_db(name) as db:       # tables that the other server has not made yet: some are made at their first use
        lacking = {t: db.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (t,)).fetchone()[0]
                   for t in _ha_tables(name, db) if t not in tables} if data == HA_DATA else {}
    with _ha_write(name) as db:
        before = json.loads(_ha_get(db, "peer_tables") or "null")
        if data == HA_DATA:
            for table, (columns, key) in _ha_tables(name, db).items():
                if before is not None and set(tables.get(table, ())) & set(columns) - set(before["tables"].get(table, ())):
                    _ha_again(db, table, key)
            if before is not None and before.get("older"):     # it got nothing from here until its update
                for table, (_, key) in _ha_tables(name, db).items():
                    _ha_again(db, table, key)
            _ha_put_state(db, "peer_tables", json.dumps({"tables": tables, "data": data}))
        else:
            _ha_put_state(db, "peer_tables", json.dumps({"tables": tables, "data": data, "older": True}))
    return lacking


def _ha_tell_schema(known=None, after=None):
    """Runs on both servers after every start and after every change of a table, before they ask for rows."""
    build = lambda: [_ha.boot, _ha.peer_boot, *(_ha.tables[n][0] for n in _HA_DBS), _ha.peer.get("schema")]
    for name in _HA_DBS:
        with _ha_db(name) as db:
            _ha_tables(name, db)
            first = _ha_get(db, "columns") is None
        if first:              # nothing is known about earlier columns; from now on it is
            _ha_settled(name)
    if _ha.schema.get("told") == build():
        return
    if known:
        # Says what has arrived here. Otherwise the other server takes it for something that is still to be sent,
        # and does not send it once more.
        _ha_call("pull", timeout=25, after=after, gens=known, wait=0)
    for name in _HA_DBS:
        for _ in range(2):
            with _ha_db(name) as db:
                tables = {t: c for t, (c, _) in _ha_tables(name, db).items()}
            lacking = _ha_call("schema", timeout=60, name=name, tables=tables, data=HA_DATA)[0]
            if not lacking:
                break
            with _ha_write(name) as db:
                for table, text in lacking.items():
                    if re.match(r"CREATE TABLE\b", text) and table not in _ha_tables(name, db):
                        db.execute(text)
            _ha_track(name)
    if _ha.peer.get("data") == HA_DATA and _ha.cfg.get("mixed") and _ha.peer.get("version") == VERSION:
        # Rows that came from the older version missed the steps that a start does for old rows.
        init_db()
        init_registry()
        _ha.cfg["mixed"] = False
        _ha_save()
    elif _ha.peer.get("version") not in (None, VERSION) and not _ha.cfg.get("mixed"):
        _ha.cfg["mixed"] = True
        _ha_save()
    _ha.schema["told"] = build()
    _ha.settling = dict.fromkeys(_HA_DBS)


# --- Taking changes in ---

def _ha_store(db, table, info, key, row, force):
    """Writes one row as the other server has it. With force, a row in its way (a name that must be unique) goes."""
    columns, names = info
    ident = json.loads(key)
    where = " AND ".join('"%s" IS ?' % k for k in names)
    if row is None:
        db.execute('DELETE FROM "%s" WHERE %s' % (table, where), ident)
        return
    use = {c: row[c] for c in columns if c in row}
    old = _ha_row(db, table, info, key)
    kind = "OR REPLACE " if force else ""
    if table == "messages" and (old is None or any(old[c] != use.get(c, old[c]) for c in ("conv_id", "role", "content"))):
        # The search index follows only new and deleted messages. The order of messages with the same time is their rowid.
        if old:
            db.execute("DELETE FROM messages WHERE id=?", ident)
            use = {**{c: old[c] for c in columns}, **use}
        rowid = old["rowid"] if old else row.get("rowid")
        if rowid is not None and db.execute("SELECT 1 FROM messages WHERE rowid=?", (rowid,)).fetchone():
            rowid = None
        use = {**use, "rowid": rowid}
        old = None
    if old is None:
        db.execute('INSERT %sINTO "%s"(%s) VALUES(%s)' % (kind, table, ",".join('"%s"' % c for c in use), ",".join("?" * len(use))),
                   list(use.values()))
    else:
        change = {c: v for c, v in use.items() if old[c] != v}
        if change:
            db.execute('UPDATE %s"%s" SET %s WHERE %s' % (kind, table, ",".join('"%s"=?' % c for c in change), where),
                       [*change.values(), *ident])


def _ha_apply(name, part, lead):
    """Takes in what the other server sent, together with the number up to which it is now known here."""
    changes = _ha_translate(part.get("data", HA_DATA), name, part["changes"])
    files, place = {}, []
    if name == "c":
        with _ha_db("c") as db:
            for _, table, key, _, row in changes:
                if table != "file":
                    continue
                path = json.loads(key)[0]
                skip = db.execute("SELECT 1 FROM ha_log WHERE tbl='file' AND key=?", (key,)).fetchone() if not lead else None
                if row is not None and not skip:
                    files[path] = _ha_fetch(path, row)
    identity = False
    try:
        with _ha.files_lock, _ha_write(name, applying=True) as db:
            if _ha.files is None and name == "c":
                _ha.files = {p: (s, m) for p, s, m in db.execute("SELECT path,size,mtime FROM ha_files")}
            tables, full = _ha_tables(name, db), _ha_get(db, "full") is not None
            young = _ha_young(name, db)
            for _, table, key, ts, row in changes:
                if table != "file" and table not in tables:
                    continue
                if full:
                    db.execute("INSERT OR IGNORE INTO ha_seen(tbl,key) VALUES(?,?)", (table, key))
                own = db.execute("SELECT ts FROM ha_log WHERE tbl=? AND key=?", (table, key)).fetchone()
                if own and not ts and own[0]:
                    # Only sent once more, and this one here is a real change. But it knows nothing of new columns.
                    here = _ha_row(db, table, tables[table], key) if row and table in young else None
                    row = here and _ha_decode(row)
                    fill = {c: row[c] for c, default in young[table].items() if here[c] == default and c in row} if here else {}
                    if fill:
                        _ha_store(db, table, tables[table], key, fill, False)
                    continue
                if own and not own[0]:
                    own = None         # the other way round
                held = lead and db.execute("SELECT v FROM ha_held WHERE tbl=? AND key=?", (table, key)).fetchone()
                if table == "file":
                    path = json.loads(key)[0]
                    if held and held[0] and path in files:      # it belongs to the second chat that was made of this one
                        _ha_quiet(db, False)
                        if files[path] or _ha_path(path).exists():
                            source = files.pop(path) or _ha_path(path)
                            goal = _ha_path(held[0])
                            goal.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(source, goal)
                            _ha_know(db, held[0])
                            _ha_log_file(db, held[0], ts)
                            _ha_log_file(db, path, ts)       # the other server must not keep it in the first chat
                        _ha_quiet(db, True)
                    elif held or own and not lead:
                        pass
                    elif own:
                        identity |= _ha_file_conflict(db, path, own[0], ts, row, files)
                    elif row is None or files.get(path):
                        _ha_place(db, path, files.pop(path, None))
                        identity |= path.startswith("identity/")
                    else:
                        _ha_know(db, path)
                    continue
                if held or own and not lead:
                    continue
                row = _ha_decode(row)
                if own:
                    _ha_conflict(db, table, tables[table], key, own[0], ts, row)
                    continue
                try:
                    _ha_store(db, table, tables[table], key, row, not lead)
                except sqlite3.IntegrityError:
                    _ha_note(db, table, key, row, "Left out, because something here has the same name", "active", row)
            _ha_put_state(db, "cursor", part["next"])
    finally:
        for left in files.values():
            if left:
                with contextlib.suppress(OSError):
                    os.unlink(left)
    if identity:
        reload_identity()


# --- When both servers changed the same thing ---

_HA_LABEL = {"settings": "Setting", "prompts": "Saved prompt", "vault": "Secret", "tasks": "Scheduled task"}
_HA_NOISE = ("last_fire", "last_result", "last_ts", "last_fire_utc", "lease_until", "lease_token", "last_model", "updated_at")


def _ha_who(db, table, row):
    row = row or {}
    if row.get("username") or row.get("owner") or row.get("user_id"):
        return row.get("username") or row.get("owner") or row.get("user_id")
    if row.get("conv_id"):
        found = db.execute("SELECT user_id FROM conversations WHERE id=?", (row["conv_id"],)).fetchone()
        return found[0] if found else ""
    return ""


def _ha_note(db, table, key, row, label, kept, other):
    """A line in the report. [other] is the version that did not count, so the user can still choose it."""
    note = str(uuid.uuid4())
    who = _ha_who(db, table, row) if table != "users" else ""
    _ha_quiet(db, False)
    db.execute("INSERT INTO ha_conflicts(id,split,ts,username,tbl,key,label,kept,other,state) VALUES(?,?,?,?,?,?,?,?,?,?)",
               (note, _ha_get(db, "split") or "", time.time(), who or "", table, key, label[:200], kept,
                json.dumps(_ha_encode(other)), "open" if kept in ("mine", "theirs") else "told"))
    _ha_quiet(db, True)
    return note


def _ha_conflict(db, table, info, key, mine_ts, ts, theirs):
    mine = _ha_row(db, table, info, key)
    plain = lambda row, leave=(): row and {k: v for k, v in row.items() if k not in leave and k != "rowid"}
    if plain(mine) == plain(theirs):
        return
    newer = theirs if ts > mine_ts else mine
    ask = ""
    if table in ("sessions", "invites", "shares", "push_devices", "share_approvals", "passkeys", "recovery_codes",
                 "groups", "group_invites", "group_members", "group_seats"):
        # Access: taking it away on either server counts.
        if mine is None or theirs is None:
            out = None
        else:
            out = dict(newer)
            if out.get("state") and "out" in (mine["state"], theirs["state"]):       # removed from a group on either server
                out["state"] = "out"
            for name, pick in (("open", min), ("internet", min), ("muted", max), ("enabled", min), ("revoked", max), ("uses", min if table == "group_invites" else max), ("expires_at", min), ("allow_tools", min),
                               ("allow_memory", min), ("allow_history", min)):
                values = [x[name] for x in (mine, theirs) if x.get(name) is not None]
                if values:
                    out[name] = pick(values)
    elif table == "users":
        if mine is None or theirs is None:
            out = None
        else:
            out = dict(newer)
            order = ("guest", "user", "admin", "owner")
            out["role"] = min(mine["role"], theirs["role"], key=lambda r: order.index(r) if r in order else 0)
            out["status"] = next((s for s in (mine["status"], theirs["status"]) if s != "active"), "active")
    elif table == "second_step":           # it stays on when it is on anywhere
        out = max((x for x in (newer, mine, theirs) if x), key=lambda x: x["enabled"])
        if mine and theirs:
            out = dict(out, last_step=max(mine["last_step"], theirs["last_step"]))
    elif table == "usage_days" and mine and theirs:
        base = db.execute("SELECT v FROM ha_held WHERE tbl='usage' AND key=?", (key,)).fetchone()
        base = json.loads(base[0]) if base else {}
        out = {k: mine[k] + v - base.get(k, 0) if isinstance(v, int) else v for k, v in theirs.items()}
    elif table == "mobile_sync_archives":
        out = mine
    elif table == "group_messages" and mine and theirs:        # both hosted for a while and gave the same number: the second one follows at the end
        out = mine
        last = db.execute("SELECT max(seq) FROM group_messages WHERE group_id=?", (mine["group_id"],)).fetchone()[0]
        _ha_quiet(db, False)
        db.execute("INSERT OR IGNORE INTO group_messages SELECT group_id,?,at,member,kind,name,ai_of,text,nonce FROM (SELECT ? AS group_id, ? AS at, ? AS member,"
                   " ? AS kind, ? AS name, ? AS ai_of, ? AS text, ? AS nonce)", (last + 1, *(theirs[k] for k in ("group_id", "at", "member", "kind", "name", "ai_of", "text", "nonce"))))
        _ha_quiet(db, True)
    elif table == "conversations" and mine and theirs:
        out = dict(newer, updated_at=max(mine["updated_at"] or 0, theirs["updated_at"] or 0))
    elif mine is None or theirs is None:
        out = mine or theirs              # deleted on one side, changed on the other: it stays
        ask = " was deleted on one server and changed on the other"
    else:
        out = newer
        if plain(mine, _HA_NOISE) != plain(theirs, _HA_NOISE):
            ask = " was changed on both servers"
    if ask and table in _HA_LABEL:
        name = (out.get("name") or out.get("key") or "")[:80]
        _ha_note(db, table, key, out, "%s “%s”%s" % (_HA_LABEL[table], name, ask), "theirs" if out is theirs else "mine",
                 mine if out is theirs else theirs)
    if out is not mine:
        _ha_quiet(db, False)      # the result goes to the other server as well
        try:
            _ha_store(db, table, info, key, out, False)
        except sqlite3.IntegrityError:
            log.warning("HA: a row of %s could not be merged", table)
        _ha_quiet(db, True)


def _ha_file_conflict(db, path, mine_ts, ts, row, files):
    """Both servers changed one file. Returns True when the file here changed."""
    target, theirs = _ha_path(path), files.get(path)
    if row is None and not target.exists() or row is not None and theirs is None:
        return False          # the same on both
    who = path.split("/")[2] if path.startswith("identity/") and path.count("/") > 2 else ""
    label = "The file “%s”" % path.partition("/")[2]
    with contextlib.suppress(ValueError, OSError, UnicodeDecodeError):
        if path.endswith(".json") and theirs and target.exists():
            pair = [json.loads(target.read_text(encoding="utf-8")), json.loads(Path(theirs).read_text(encoding="utf-8"))]
            if all(isinstance(x, dict) for x in pair):       # notes of NOIR about files, one entry for each
                pair = pair if ts > mine_ts else pair[::-1]
                Path(theirs).write_text(json.dumps({**pair[0], **pair[1]}, sort_keys=True), encoding="utf-8")
                _ha_place(db, path, files.pop(path))
                _ha_log_file(db, path, max(ts, mine_ts))
                return True
    other, use = None, False
    if row is None:
        label += " was deleted on one server and changed on the other"
    elif not target.exists():
        label, use = label + " was deleted on one server and changed on the other", True
    else:
        label, use = label + " was changed on both servers", ts > mine_ts
        HA_KEPT.mkdir(mode=0o700, exist_ok=True)
        other = str(uuid.uuid4())
        shutil.copyfile(target if use else theirs, HA_KEPT / other)
        os.chmod(HA_KEPT / other, 0o600)
    if use:
        _ha_place(db, path, files.pop(path))
        _ha_log_file(db, path, ts)
    key = json.dumps([path], ensure_ascii=False)
    _ha_note(db, "file", key, {"username": who}, label, "theirs" if use else "mine", {"kept": other})
    return use


def _ha_choose(note, username, owner, swap):
    """The user's decision about one line of the report: keep it as it is, or take the other version."""
    with _ha.files_lock, _ha_write("c") as db:
        row = db.execute("SELECT username,tbl,key,other FROM ha_conflicts WHERE id=? AND state='open'", (note,)).fetchone()
        if row is None or row[0] != username and not (owner and not row[0]):
            raise _HaError("this was decided already")
        _, table, key, other = row
        other = _ha_decode(json.loads(other))
        if swap and table == "file":
            path = json.loads(key)[0]
            if _ha.files is None:
                raise _HaError("NOIR is still starting")
            if other and other["kept"]:
                kept = HA_KEPT / Path(other["kept"]).name
                if not kept.exists():
                    raise _HaError("the other version is on the other server; decide there")
                HA_TMP.mkdir(mode=0o700, exist_ok=True)
                part = HA_TMP / other["kept"]
                shutil.copyfile(kept, part)
                _ha_place(db, path, str(part))
            else:
                _ha_place(db, path, None)
            _ha_log_file(db, path, time.time())
        elif swap:
            _ha_store(db, table, _ha_tables("c", db)[table], key, other, False)
        db.execute("UPDATE ha_conflicts SET state='done' WHERE id=?", (note,))
    reload_identity()


# --- Merging after both servers were active, or after one failed before it had sent everything ---

def _ha_digest():
    """Which chats were changed here: {chat: [still there, [new messages]]}."""
    chats = {}
    with _ha_db("c") as db:
        db.execute("BEGIN")
        for key, chat in db.execute("SELECT l.key, c.id FROM ha_log l LEFT JOIN conversations c ON l.key=json_array(c.id)"
                                    " WHERE l.tbl='conversations'"):
            chats[json.loads(key)[0]] = [chat is not None, []]
        for op, mid, chat in db.execute("SELECT l.op, m.id, m.conv_id FROM ha_log l JOIN messages m ON l.key=json_array(m.id)"
                                        " WHERE l.tbl='messages'"):
            entry = chats.setdefault(chat, [True, []])
            if op == "i":
                entry[1].append(mid)
        counts = dict(db.execute("SELECT tbl, count(*) FROM ha_log GROUP BY tbl").fetchall())
        db.execute("COMMIT")
    return {"tops": _ha_tops(), "chats": chats, "counts": counts}


def _ha_op_chat(chat):
    """Everything of one chat."""
    out = []
    with _ha_db("c") as db:
        db.execute("BEGIN")
        tables = _ha_tables("c", db)
        for table in _HA_CHAT:
            where = "id" if table == "conversations" else "conv_id"
            order = " ORDER BY ts, rowid" if table == "messages" else ""
            for (key,) in db.execute('SELECT %s FROM "%s" WHERE %s=?%s' % (_ha_keys(tables[table][1]), table, where, order), (chat,)).fetchall():
                out.append([table, key, _ha_encode(_ha_row(db, table, tables[table], key))])
        db.execute("COMMIT")
    return {"data": HA_DATA, "rows": out}


def _ha_chat_there(chat):
    answer = _ha_call("chat", timeout=60, chat=chat)[0]
    rows = _ha_translate(answer["data"], "c", [[0, t, k, 0, r] for t, k, r in answer["rows"]])
    return [(t, k, _ha_decode(r)) for _, t, k, _, r in rows]


def _ha_merge():
    """Runs on the active server while the other one waits with what it saved alone."""
    _ha.busy = "merging"
    _ha_snapshot("before-merge")
    _ha_scan(True)
    theirs = _ha_call("digest", timeout=60)[0]
    mine = _ha_digest()
    split = hashlib.sha256(json.dumps([theirs["tops"], _ha.cfg["peer"]["id"]]).encode()).hexdigest()[:16]
    twice, restored, fetch = 0, 0, []
    for chat in set(mine["chats"]) & set(theirs["chats"]):
        here, new_here = mine["chats"][chat]
        there, new_there = theirs["chats"][chat]
        if not here and not there:
            continue
        rows = _ha_chat_there(chat) if there else []
        with _ha.files_lock, _ha_write("c") as db:
            tables = _ha_tables("c", db)
            _ha_put_state(db, "split", split)
            hold = lambda t, k, v="": db.execute("INSERT OR REPLACE INTO ha_held(tbl,key,v) VALUES(?,?,?)", (t, k, v))
            title = next((r["title"] for t, _, r in rows if t == "conversations"), None)
            if here and not there:
                for table in _HA_CHAT:
                    where = "WHERE id=?" if table == "conversations" else "WHERE conv_id=?"
                    _ha_mark(db, table, tables[table][1], where, (chat,))
                    for (key,) in db.execute("SELECT %s FROM \"%s\" %s" % (_ha_keys(tables[table][1]), table, where), (chat,)).fetchall():
                        hold(table, key)
                for (path,) in db.execute("SELECT path FROM ha_files WHERE substr(path,1,?)=?",
                                          (len(chat) + 9, "uploads/%s/" % chat)).fetchall():
                    _ha_log_file(db, path, time.time())
                    hold("file", json.dumps([path], ensure_ascii=False))
                title = db.execute("SELECT title FROM conversations WHERE id=?", (chat,)).fetchone()[0]
            elif there and not here:
                for table, key, row in rows:
                    _ha_store(db, table, tables[table], key, row, False)
                    if table == "attachments":
                        fetch.append("uploads/%s/%s" % (chat, row["stored_name"]))
            elif new_here and new_there:
                twice += _ha_two_chats(db, tables, chat, rows, hold, title)
                continue
            else:
                continue
            restored += 1
            _ha_quiet(db, True)
            _ha_note(db, "conversations", json.dumps([chat]), {"conv_id": chat},
                     "The chat “%s” was deleted on one server and continued on the other. It was kept." % (title or ""), "both", None)
            _ha_quiet(db, False)
    for path in fetch:
        with contextlib.suppress(_HaError):
            row = _ha_call("stat", path=path)[0]
            name = row and _ha_fetch(path, row)
            if name:
                with _ha.files_lock, _ha_write("c") as db:
                    _ha_place(db, path, name)
                    _ha_log_file(db, path, time.time())
    for name in _HA_DBS:
        while True:
            with _ha_db(name) as db:
                cursor = int(_ha_get(db, "cursor", 0))
            if cursor >= theirs["tops"][name]:
                break
            part = _ha_call("changes", timeout=120, name=name, after=cursor)[0]
            _ha_apply(name, part, True)
    summary = {"servers": [_ha.cfg["name"], _ha_peer_name()], "twice": twice, "restored": restored,
               "chats": [len(mine["chats"]), len(theirs["chats"])],
               "messages": [sum(len(c[1]) for c in x["chats"].values()) for x in (mine, theirs)],
               "signins": [x["counts"].get("sessions", 0) for x in (mine, theirs)], "tasks": [x["counts"].get("task_runs", 0) for x in (mine, theirs)]}
    with _ha_write("c") as db:
        summary["questions"] = db.execute("SELECT count(*) FROM ha_conflicts WHERE split=? AND state='open'", (split,)).fetchone()[0]
        if any(summary["messages"]) or summary["questions"] or summary["chats"][1]:
            db.execute("INSERT OR REPLACE INTO ha_splits(id,ended,summary) VALUES(?,?,?)", (split, time.time(), json.dumps(summary)))
        db.execute("DELETE FROM ha_held")
        _ha_put_state(db, "split", None)
        _ha_count_uploads(db)
    _ha_call("merged", timeout=30, tops=theirs["tops"])
    log.info("HA: merged %s", summary)
    log_event(_f20_owner_name(), "ha.merge", chats=summary["chats"][1], twice=twice, questions=summary["questions"])
    _ha.busy = ""


def _ha_two_chats(db, tables, chat, rows, hold, title):
    """A chat that went on in both places: what the other server added becomes a chat of its own, with the shared part before it."""
    space = uuid.uuid5(uuid.NAMESPACE_OID, "noir-ha:%s:%s" % (_ha.cfg["peer"]["id"], chat))
    other = str(space)
    new = {(t, k) for t, k, _ in rows if t in ("messages", "attachments", "compactions")
           and _ha_row(db, t, tables[t], k) is None}
    for table, key in new:
        hold(table, key)
    if not new or db.execute("SELECT 1 FROM conversations WHERE id=?", (other,)).fetchone():
        return 0              # a merge that broke off has done it
    names, folder = {}, UPLOADS_DIR / chat
    for table, key, row in rows:
        if table != "attachments":
            continue
        fresh = (table, key) in new
        names[row["id"]] = row["id"] if fresh else str(uuid.uuid5(space, row["id"]))
        path = "uploads/%s/%s" % (chat, row["stored_name"])
        goal = "uploads/%s/%s" % (other, row["stored_name"])
        if fresh:
            hold("file", json.dumps([path], ensure_ascii=False), goal)
        elif (folder / row["stored_name"]).is_file():
            _ha_path(goal).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / row["stored_name"], _ha_path(goal))
            _ha_know(db, goal)
            _ha_log_file(db, goal, time.time())
        _ha_store(db, table, tables[table], json.dumps([names[row["id"]]]), dict(row, id=names[row["id"]], conv_id=other), False)
    for table, key, row in rows:
        if table == "conversations":
            row = dict(row, id=other, title="%s (%s)" % ((title or "Chat")[:80], _ha_peer_name()))
        elif table in ("messages", "compactions"):
            row = dict(row, conv_id=other, id=row["id"] if (table, key) in new else str(uuid.uuid5(space, row["id"])))
            row.pop("rowid", None)
            if row.get("attachments"):
                with contextlib.suppress(ValueError, TypeError, AttributeError):
                    row["attachments"] = json.dumps([dict(a, id=names.get(a.get("id"), a.get("id"))) for a in json.loads(row["attachments"])])
        else:
            continue
        _ha_store(db, table, tables[table], json.dumps([row["id"]]), row, False)
    _ha_quiet(db, True)
    _ha_note(db, "conversations", json.dumps([other]), {"conv_id": other},
             "The chat “%s” went on on both servers. What %s added is now a chat of its own." % (title or "", _ha_peer_name()), "both", None)
    _ha_quiet(db, False)
    return 1


def _ha_count_uploads(db):
    """The used space per account is counted anew, because it is not copied."""
    db.execute("DELETE FROM user_quota")
    db.execute("INSERT INTO user_quota(username, used_bytes) SELECT COALESCE(a.user_id, c.user_id), SUM(a.size) FROM attachments a"
               " LEFT JOIN conversations c ON c.id=a.conv_id WHERE COALESCE(a.user_id, c.user_id) IS NOT NULL"
               " AND COALESCE(a.source,'')!='sync' GROUP BY COALESCE(a.user_id, c.user_id)")
    db.execute("INSERT OR REPLACE INTO user_quota(username, used_bytes) SELECT ?, COALESCE(SUM(size),0) FROM attachments"
               " WHERE COALESCE(source,'')!='sync'", (_QUOTA_GLOBAL,))


def _ha_snapshot(why):
    """A copy of both databases and of the memories, before anything can go wrong with them."""
    folder = _F20_BACKUPS / ("ha-%s-%s" % (time.strftime("%Y%m%d-%H%M%S"), why))
    try:
        need = sum(os.path.getsize(path()) for path in _HA_DBS.values()) + 64 * 1024 * 1024
        if shutil.disk_usage(BASE).free < 2 * need:
            raise OSError("not enough free disk space")
        folder.mkdir(parents=True, mode=0o700, exist_ok=True)
        for name, file in (("u", "users.db"), ("c", "conversations.db")):
            with _ha_db(name) as db, contextlib.closing(sqlite3.connect(str(folder / file))) as copy:
                db.backup(copy)
            os.chmod(folder / file, 0o600)
            _ha_forget(folder / file)
        shutil.copytree(IDENTITY, folder / "identity", dirs_exist_ok=True, symlinks=True)
        old = sorted(_F20_BACKUPS.glob("ha-*"), key=lambda p: p.stat().st_mtime)[:-6]
        for path in old:
            shutil.rmtree(path, ignore_errors=True)
    except (OSError, sqlite3.Error) as err:
        log.warning("HA: no snapshot (%s)", err)
        _ha.error = "The snapshot “%s” could not be made: %s" % (why, err)
