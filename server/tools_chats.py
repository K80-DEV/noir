# Reading other chats. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# CONVERSATION BROWSING PARITY (Agora RagToolProvider).
# recall = search; these two close the drill-down gap Agora has and NOIR
# lacked: list_conversations (paged browse, newest-first) and
# read_conversation (paged linear transcript, user/assistant only).
# Rulings, plainly:
#  (1) SHARE CLONES DO NOT GET THESE IN v1. The share tool floor
#      (_share_safe_set) stays exactly {web_search, web_fetch, memory,
#      recall}, so live shares are untouched BY CONSTRUCTION - and both
#      tools fail closed on a share principal anyway (belt AND suspenders).
#      A follow-up can widen the floor behind explicit per-share grants.
#  (2) recall keeps its snippet format (the 6000-char house cap stays) but
#      its lines now carry "id=<conv id>" so search -> read chains exactly
#      like Agora's windowed search. Window expansion itself is the owned
#      deviation: the chain returns the same data in one extra turn.
#  (3) Everything NOIR-capped: per-message and per-page char ceilings
#      protect the context window; Agora returns raw text. Owned deviation.
#  (4) Ordering is (ts, rowid) - NOIR conversations are linear; Agora's
#      branch-topology walk has no NOIR analog and was NOT reimplemented.
# ---------------------------------------------------------------------------
def _page_offset(raw):
    try:
        off = int(raw)
    except (TypeError, ValueError):
        off = 0
    return max(0, off)
def _tool_list_conversations(args: dict, username=None, conv_id=None) -> str:
    if not username:
        return "Error: no user context for list_conversations."
    if _is_share_principal(username):
        return "Error: conversation browsing is not available on share clones."
    return _ck_grouped(args, username, conv_id, lambda kind: _list_chats(args, username, kind))


def _list_chats(args, username, kind):
    order = str(args.get("order") or "desc").strip().lower()
    desc = 0 if order == "asc" else 1
    try:
        limit = _p1i_bint(args.get("limit"), 1, LISTCONV_MAX_LIMIT, LISTCONV_DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = LISTCONV_DEFAULT_LIMIT
    offset = _page_offset(args.get("offset"))
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        total = db.execute("SELECT count(*) FROM conversations c WHERE c.user_id=?" + _ck_sql(kind),
                           (username,)).fetchone()[0]
        rows = db.execute(
            "SELECT c.id, c.title, c.updated_at FROM conversations c WHERE c.user_id=?" + _ck_sql(kind) +
            " ORDER BY c.updated_at %s, c.id LIMIT ? OFFSET ?" % ("DESC" if desc else "ASC"),
            (username, limit, offset)).fetchall()
    if not rows:
        return "Conversations: %d total - nothing to show at offset %d." % (total, offset), bool(total)
    lines = ["Conversations: %d total, showing %d-%d (%s):" % (
        total, offset + 1, offset + len(rows),
        "newest first" if desc else "oldest first")]
    for i, (cid, title, upd) in enumerate(rows, 1):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(upd)) if upd else "?"
        lines.append("%d. [%s] %r id=%s" % (offset + i, when, (title or "New chat")[:80], cid))
    lines.append("has_more=%s - read the full exchange with read_conversation(conversation_id=...)."
                 % ("yes" if offset + len(rows) < total else "no"))
    return "\n".join(lines), True


def _tool_read_conversation(args: dict, username=None) -> str:
    if not username:
        return "Error: no user context for read_conversation."
    if _is_share_principal(username):
        return "Error: conversation browsing is not available on share clones."
    cid = str(args.get("conversation_id") or "").strip()
    if not cid or len(cid) > 100:
        return "Error: conversation_id required (from recall or list_conversations)."
    try:
        limit = _p1i_bint(args.get("limit"), 1, READCONV_MAX_LIMIT, READCONV_DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = READCONV_DEFAULT_LIMIT
    offset = _page_offset(args.get("offset"))
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        crow = db.execute("SELECT title FROM conversations WHERE id=? AND user_id=?",
                          (cid, username)).fetchone()
        if crow is None:
            return "Error: conversation %r not found (or not yours)." % cid[:64]
        total = db.execute(
            "SELECT count(*) FROM messages WHERE conv_id=? AND role IN ('user','assistant')",
            (cid,)).fetchone()[0]
        rows = db.execute(
            "SELECT role, content, ts, compacted_at FROM messages "
            "WHERE conv_id=? AND role IN ('user','assistant') "
            "ORDER BY ts, rowid LIMIT ? OFFSET ?", (cid, limit, offset)).fetchall()
    lines = ["Conversation %r (id=%s): %d messages, showing %d-%d:" % (
        (crow[0] or "New chat")[:80], cid, total,
        offset + 1 if rows else 0, offset + len(rows) if rows else 0)]
    used = 0
    cut = False
    next_off = offset + len(rows)
    for i, (role, content, ts, compacted) in enumerate(rows, 1):
        when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)) if ts else "?"
        mark = " (older - compacted)" if compacted else ""
        body = (content or "").strip()
        if len(body) > READCONV_MSG_CAP:
            body = body[:READCONV_MSG_CAP] + " [...message truncated]"
        line = "%d. [%s] %s%s: %s" % (offset + i, when, role, mark, body)
        lines.append(line)
        used += len(line)
        if used > READCONV_PAGE_CAP:
            lines.append("(page truncated at %d chars - continue with offset=%d)"
                         % (READCONV_PAGE_CAP, offset + i))
            cut = True
            next_off = offset + i
            break
    lines.append("has_more=%s - next page offset=%d."
                 % ("yes" if ((cut and next_off < total) or offset + len(rows) < total)
                    else "no", next_off))
    return "\n".join(lines)
