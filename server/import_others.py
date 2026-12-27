# Import: Kai and Kate. A part of NOIR: noir.py says how the parts belong together.

KAI_JSON_MAX = 256 * 1024 * 1024
_KAI_KEYS = frozenset(("soul_text", "agent_memories", "scheduled_tasks", "configured_services", "tool_overrides"))
def _is_kai_export(d):
    """A settings export of Kai 9000. Its chats are in "conversations", each with its own "messages"."""
    if not isinstance(d, dict) or "agora_export_version" in d:
        return False
    convs = d.get("conversations")
    if isinstance(convs, list) and any(isinstance(c, dict) and isinstance(c.get("messages"), list) and "createdAt" in c
                                       for c in convs):
        return True
    return "version" in d and bool(_KAI_KEYS & d.keys())
def _kai_ms(value, otherwise):
    return value / 1000.0 if type(value) in (int, float) and 0 < value < 1e14 else otherwise
def _kai_files(m):
    """[(name, mime, kind, bytes)] and how many could not be read. Older chats keep one file on the message itself."""
    files = m.get("attachments") if isinstance(m.get("attachments"), list) else []
    if not files and m.get("data"):
        files = [m]
    out, bad = [], 0
    for a in files:
        try:
            data = base64.b64decode(re.sub(r"\s", "", a["data"]), validate=True)
        except Exception:
            data = b""
        if not data:
            bad += 1
            continue
        mime = str(a.get("mimeType") or "").split(";")[0].strip().lower()
        name = _f15_safe(str(a.get("fileName") or "file"))
        if "." not in name:
            name += _f15_mt.guess_extension(mime) or ""
        mime, kind = _f15_kind_mime(name)
        out.append((name, mime, kind, data))
    return out, bad
KATE_FORMAT = "assistant-portable-export"
def _is_kate_export(d):
    return isinstance(d, dict) and d.get("format") == KATE_FORMAT
def _kate_ms(value):
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (moment if moment.tzinfo else moment.replace(tzinfo=_f22_tz.utc)).timestamp() * 1000.0
    except (ValueError, OverflowError):
        return None
def _kate_to_kai(d):
    """An export of Kate (Alexandria) in the form that _import_kai reads. Past tasks are only a note, never tasks that run."""
    if d.get("schema_version") != 1 or type(d.get("schema_version")) is not int:
        raise ValueError("this version of the Kate export is not known yet")
    def each(parent, key):
        return [x for x in parent[key] if isinstance(x, dict)] if isinstance(parent.get(key), list) else []
    def order(m):
        return m["sequence"] if type(m.get("sequence")) in (int, float) else float("inf")
    chats = []
    for c in each(d, "conversations"):
        messages = []
        for m in sorted(each(c, "messages"), key=order):
            text = m["text"] if isinstance(m.get("text"), str) else ""
            files = each(m, "attachments")
            missing = [_f15_safe(str(a.get("display_name") or "file")) for a in files if not a.get("data")]
            if missing:
                text = (text + "\n\n[import note: not in the export: %s]" % ", ".join(missing)).strip()
            messages.append({"id": m.get("id"), "role": m.get("role"), "content": text, "time": _kate_ms(m.get("created_at")),
                             "attachments": [{"data": a["data"], "mimeType": a.get("media_type"), "fileName": a.get("display_name")}
                                             for a in files if a.get("data")]})
        chats.append({"id": c.get("id"), "title": c.get("title"), "createdAt": _kate_ms(c.get("created_at")),
                      "updatedAt": _kate_ms(c.get("updated_at")), "messages": messages})
    notes = [{"key": "Note", "content": n["text"]} for n in each(d, "memory_notes") if isinstance(n.get("text"), str)]
    past = ["- %s (%s, %s)" % tuple(" ".join(str(x or "?").split())[:300] for x in (t["title"], t.get("state"), str(t.get("updated_at") or t.get("created_at") or "")[:10]))
            for t in each(d, "historical_tasks") if t.get("title")]
    if past:
        notes.append({"key": "Past tasks", "content": "From the history of the other app. Nothing here is still to be done.\n\n" + "\n".join(past)})
    return {"conversations": chats, "agent_memories": notes}
def _import_kai(d, username, identity=False, source="Kai"):
    """Import a Kai 9000 export. A second import of the same chat adds only what is new, because the IDs here follow
    from Kai's IDs. Kai keeps no time per message, so they get the time of the chat in their order."""
    stats = {"conversations": 0, "messages": 0, "attachments": 0, "files_unreadable": 0, "memories": 0}
    now = time.time()
    space = uuid.uuid5(uuid.NAMESPACE_URL, "noir:%s:%s" % (source.lower(), username))
    written = []
    db = sqlite3.connect(DB_PATH, timeout=30)
    try:
        db.execute("BEGIN IMMEDIATE")
        for conv in d.get("conversations") if isinstance(d.get("conversations"), list) else []:
            if not isinstance(conv, dict) or not isinstance(conv.get("messages"), list) or not conv.get("id"):
                continue
            cid = str(uuid.uuid5(space, str(conv["id"])))
            created = _kai_ms(conv.get("createdAt"), now)
            row = db.execute("SELECT user_id, updated_at FROM conversations WHERE id=?", (cid,)).fetchone()
            if row and row[0] != username:
                continue
            have = {x[0] for x in db.execute("SELECT id FROM messages WHERE conv_id=?", (cid,))}
            last = db.execute("SELECT MAX(ts) FROM messages WHERE conv_id=?", (cid,)).fetchone()[0]
            ts = created - 0.001 if last is None else last
            added, reasoning = 0, []
            for m in conv["messages"]:
                if not isinstance(m, dict) or m.get("role") not in ("user", "assistant"):
                    continue
                text = m["content"] if isinstance(m.get("content"), str) else ""
                if m.get("role") == "assistant":
                    if isinstance(m.get("reasoningContent"), str) and m["reasoningContent"].strip():
                        reasoning.append(m["reasoningContent"])
                    if m.get("isThinking"):
                        # What the model said before it used a tool: part of the reasoning of the answer that follows.
                        if text.strip() and text not in reasoning:
                            reasoning.append(text)
                        continue
                else:
                    reasoning = []
                mid = str(uuid.uuid5(space, "%s/%s" % (conv["id"], m.get("id"))))
                files, bad = _kai_files(m)
                if not text.strip() and not files and not bad:
                    continue
                thought, reasoning = "\n\n".join(reasoning) or None, []
                if mid in have or not m.get("id"):
                    continue
                have.add(mid)
                if bad:
                    text = (text + "\n\n[import note: %d file(s) could not be read from the export]" % bad).strip()
                    stats["files_unreadable"] += bad
                _quota_reserve(db, username, sum(len(x[3]) for x in files))
                ts = max(ts + 0.001, _kai_ms(m.get("time"), 0))
                kept = []
                for name, mime, kind, data in files:
                    aid, stored = str(uuid.uuid4()), uuid.uuid4().hex[:8] + "_" + name
                    path = _att_path(cid, stored)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    written.append(path)
                    path.write_bytes(data)
                    _p1i_owner_only_file(path)
                    db.execute("INSERT INTO attachments (id, conv_id, name, stored_name, mime, size, source, kind, ts, user_id) "
                               "VALUES (?,?,?,?,?,?,?,?,?,?)", (aid, cid, name, stored, mime, len(data), "file", kind, now, username))
                    kept.append({"id": aid, "name": name, "stored_name": stored, "mime": mime, "size": len(data), "kind": kind})
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts, attachments, reasoning, stopped) VALUES (?,?,?,?,?,?,?,0)",
                           (mid, cid, m["role"], text or "(attachment)", ts, json.dumps(kept) if kept else None, thought))
                added += 1
                stats["attachments"] += len(kept)
            if not added:
                continue
            updated = max(_kai_ms(conv.get("updatedAt"), created), ts)
            if row:
                db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (max(updated, row[1] or 0), cid))
            else:
                title = " ".join(str(conv.get("title") or "").split())[:200] or source + " chat"
                db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)",
                           (cid, title, created, updated, username))
            stats["conversations"] += 1
            stats["messages"] += added
        db.commit()
    except BaseException:
        db.rollback()
        for path in written:
            path.unlink(missing_ok=True)
        raise
    finally:
        db.close()
    stats["identity_restored"] = identity and _import_kai_identity(d, username, stats, source)
    left_out = [("scheduled tasks", d.get("scheduled_tasks")), ("MCP servers", d.get("mcp_servers")),
                ("model services and keys", d.get("instance_settings")), ("mail accounts", d.get("email_accounts"))]
    if not identity:
        left_out += [("memories", d.get("agent_memories")), ("system prompt", d.get("soul_text"))]
    stats["left_out"] = [name for name, value in left_out if value]
    return stats
def _import_kai_identity(d, username, stats, source="Kai"):
    """Kai's memories go into files of their own. Its system prompt replaces NOIR's, and the old one is kept beside it."""
    lines = []
    for m in d.get("agent_memories") if isinstance(d.get("agent_memories"), list) else []:
        if isinstance(m, dict) and str(m.get("content") or "").strip():
            title = " ".join(str(m.get("key") or "Note").split())[:200]
            lines.append("## %s\n\n%s\n\n" % (title, str(m["content"]).strip()))
    wrote = False
    folder = _user_memory_dir(username)
    if lines and folder is not None:
        head = "# Memories from %s\n\n" % source
        files, size = [[head]], 0
        for line in lines:
            line = line.encode("utf-8", "replace")[:MEMORY_FILE_CAP - 100].decode("utf-8", "ignore")
            if size + len(line.encode("utf-8")) > MEMORY_FILE_CAP - 100:
                files.append([head])
                size = 0
            files[-1].append(line)
            size += len(line.encode("utf-8"))
        with _MEMORY_LOCK:
            folder.mkdir(parents=True, exist_ok=True)
            folder.chmod(0o700)
            for i, parts in enumerate(files):
                path = folder / ("%s-memories%s.md" % (source.lower(), "-%d" % (i + 1) if i else ""))
                text = "".join(parts)
                if _store_total_bytes(folder, exclude=path.name) + len(text.encode("utf-8")) > MEMORY_TOTAL_CAP:
                    log.warning("%s import: the memory store of %s is full", source, username)
                    break
                path.write_text(text)
                path.chmod(0o600)
                stats["memories"] += len(parts) - 1
                wrote = True
    soul = d.get("soul_text")
    if isinstance(soul, str) and soul.strip():
        if SYSTEM_PROMPT_PATH.exists():
            SYSTEM_PROMPT_PATH.with_name("system_prompt.md.bak-kai-import-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime())
                                         ).write_bytes(SYSTEM_PROMPT_PATH.read_bytes())
        tmp = SYSTEM_PROMPT_PATH.with_suffix(".tmp")
        tmp.write_text(soul.strip() + "\n")
        os.replace(tmp, SYSTEM_PROMPT_PATH)
        wrote = True
    if wrote:
        reload_identity()
    return wrote


def _att_path(conv_id: str, stored_name: str) -> Path:
    return UPLOADS_DIR / conv_id / stored_name

# AUDIT/B14: every image attached anywhere in the uncompacted history is
# re-read from disk and base64-inlined into EVERY request. The token estimator
# counts an image as a flat 1,000 tokens whatever its size, so image bytes
# never trip compaction: a chat that accumulated a few video-frame sets (64
# frames a message, 15 MB a frame, 256 MB of quota) asked the daemon to build
# a several-hundred-megabyte JSON body on each turn - which no provider
# accepts and which a small box cannot even hold. This is a safety valve, not
# policy: 48 MB of raw image bytes per request by default (env-tunable, 0 =
# unlimited). The NEWEST images win; older ones degrade to an honest text
# note. Conversations under the budget build byte-identical requests.
INLINE_IMAGE_BUDGET = _env_bytes("NOIR_INLINE_IMAGE_BUDGET_BYTES", 48 * 1024 * 1024)
def _inline_image_allow(history_rows):
    """None = no limit applies (everything fits, or the valve is off); else
    the set of attachment ids that may ride inline this request."""
    if INLINE_IMAGE_BUDGET <= 0:
        return None
    allow, used, over, whole_video = set(), 0, False, False
    for h in reversed(list(history_rows)):
        try:
            if h["role"] != "user" or not h["attachments"]:
                continue
            atts = json.loads(h["attachments"])
        except Exception:
            continue
        if not isinstance(atts, list):
            continue
        for a in atts:
            if not isinstance(a, dict) or not (a.get("kind") == "image" or a.get("full_video")):
                continue
            try:
                sz = max(0, int(a.get("size") or 0))
            except (TypeError, ValueError):
                sz = 0
            if a.get("full_video") and not whole_video and sz <= FULL_VIDEO_MAX:
                whole_video = True   # the newest one always goes along, on top of the budget
                allow.add(a.get("id"))
                over = over or sz > INLINE_IMAGE_BUDGET
            elif used + sz <= INLINE_IMAGE_BUDGET:
                used += sz
                allow.add(a.get("id"))
            else:
                over = True
    return allow if over else None

def expand_attachment_parts(conv_id: str, att_json: str, user_text: str, inline_ok=None):
    """Rebuild model-facing content for a user message with attachments.
    Returns (content, text_repr). content is a plain string when there are
    no images or full videos, or an OpenAI multimodal parts list when there
    are. A video travels whole only if the user chose that when attaching it;
    a model that cannot take it answers with its own error. Missing
    files degrade to pointer/missing notes — the conversation keeps working.
    Stored user text is the raw typed message (manifest lives in the
    attachments column), so no stripping is needed here."""
    try:
        atts = json.loads(att_json)
    except Exception:
        return None, None
    if not isinstance(atts, list) or not atts:
        return None, None
    parts = []
    text_bits = []
    if user_text:
        parts.append({"type": "text", "text": user_text})
        text_bits.append(user_text)
    for a in atts:
        name = a.get("name", "file")
        mime = a.get("mime") or "application/octet-stream"
        size = a.get("size", 0)
        kind = a.get("kind", "binary")
        fpath = _att_path(conv_id, a.get("stored_name", ""))
        handled = False
        full_video = kind == "video" and a.get("full_video") is True
        _b14_skip = ((kind == "image" or full_video) and inline_ok is not None and a.get("id") not in inline_ok)
        if kind == "image" and fpath.is_file() and not _b14_skip:
            b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
            parts.append({"type": "image_url",
                          "image_url": {"url": "data:%s;base64,%s" % (mime, b64)}})
            text_bits.append("[image: %s (%s, %s B)]" % (name, mime, size))
            handled = True
        elif full_video and fpath.is_file() and not _b14_skip:
            b64 = base64.b64encode(fpath.read_bytes()).decode("ascii")
            parts.append({"type": "video_url",
                          "video_url": {"url": "data:%s;base64,%s" % (mime, b64)}})
            text_bits.append("[video: %s (%s, %s B)]" % (name, mime, size))
            handled = True
        elif kind == "text" and fpath.is_file() and 0 < size <= TEXT_INLINE_MAX:
            try:
                body = fpath.read_text(errors="replace")[:TEXT_INLINE_MAX]
            except Exception:
                body = None
            if body is not None:
                block = ("\n\n--- Attached file: %s (%s, %s B) ---\n%s\n--- end of %s ---"
                         % (name, mime, size, body, name))
                parts.append({"type": "text", "text": block})
                text_bits.append("[attached file: %s, inlined]" % name)
                handled = True
        if not handled:
            if _b14_skip and size > (FULL_VIDEO_MAX if full_video else INLINE_IMAGE_BUDGET):
                note = "\n[%s: %s (%s, %s B) — too large to show to you; stored at %s]" % (kind, name, mime, size, fpath)
            elif _b14_skip:
                note = ("\n[%s: %s (%s, %s B) — shown to you earlier in this conversation; not re-sent "
                        "this turn (inline image budget). Ask the user to attach it again if you need "
                        "to look at it once more.]" % (kind, name, mime, size))
            elif kind == "image":
                note = "\n[image: %s (%s, %s B) — file missing on disk, could not be shown]" % (name, mime, size)
            elif kind == "text" and size > TEXT_INLINE_MAX:
                note = "\n[attachment: %s (%s, %s B) — text too large to inline; stored at %s; use read_file]" % (name, mime, size, fpath)
            elif kind == "text":
                note = "\n[attachment: %s (%s, %s B) — could not be read; stored at %s]" % (name, mime, size, fpath)
            else:
                note = ("\n[attachment: %s (%s, %s B) — binary file stored at %s; "
                        "use read_file/execute_shell to inspect it]" % (name, mime, size, fpath))
            parts.append({"type": "text", "text": note})
            text_bits.append("[attachment: %s]" % name)
    has_image = any(isinstance(p, dict) and p.get("type") in ("image_url", "video_url") for p in parts)
    text_repr = "".join(text_bits)
    if not has_image:
        return ("".join(p["text"] for p in parts) if parts else None), text_repr
    return parts, text_repr
