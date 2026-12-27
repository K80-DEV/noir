# Export of chats. A part of NOIR: noir.py says how the parts belong together.

EXPORT_SECRET_NAMES = ("v1_token", "opnsense_key")
EXPORT_MAX_BYTES = 3 * 1024 * 1024 * 1024  # what the importer accepts (IMPORT_RAW_TOTAL_MAX)
IMPORT_MAX_BYTES = 64 * 1024 * 1024   # decoded archive cap (K80's real .agora = 38 MB)
IMPORT_BODY_MAX = 90 * 1024 * 1024    # hard JSON body cap (64 MB decodes to ~86 MB b64)
# PATCH28/U19: raw streaming door ceilings. K80's real .agora WITH MEDIA is
# 634 MB on the wire: conversations.json alone declares 761 MB uncompressed,
# 512 members, 431 MB of it photo/video media. The declared-size caps below
# guard THIS door only; the JSON door keeps its old 64/400 pair untouched.
IMPORT_RAW_MAX = 4 * 1024 * 1024 * 1024        # raw body upload ceiling
IMPORT_RAW_MEMBER_MAX = 1024 * 1024 * 1024     # declared size of ONE member
IMPORT_RAW_TOTAL_MAX = 3 * 1024 * 1024 * 1024  # declared expansion, all members

def _json_span(s, i):
    """S4f7: s[i] is '{' or '['; return index of its matching close.
    String/escape aware. -1 if unbalanced."""
    open_ch = s[i]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    instr = False
    esc = False
    j = i
    n = len(s)
    while j < n:
        c = s[j]
        if instr:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                instr = False
        else:
            if c == '"':
                instr = True
            elif c == open_ch:
                depth += 1
            elif c == close_ch:
                depth -= 1
                if depth == 0:
                    return j
        j += 1
    return -1

def _json_elem_end(s, j):
    """S4f7: s[j] starts a JSON value; return index just past its end."""
    n = len(s)
    c = s[j]
    if c in "{[":
        e = _json_span(s, j)
        if e < 0:
            raise ValueError("unbalanced JSON")
        return e + 1
    if c == '"':
        k = j + 1
        esc = False
        while k < n:
            if esc:
                esc = False
            elif s[k] == "\\":
                esc = True
            elif s[k] == '"':
                return k + 1
            k += 1
        raise ValueError("unterminated JSON string")
    k = j
    while k < n and s[k] not in ",]}":
        k += 1
    if k == j:
        raise ValueError("empty JSON value")
    return k

def _iter_json_array(s, start):
    """S4f7: s[start] must be '['; yield each top-level element as text."""
    if s[start] != "[":
        raise ValueError("expected '['")
    # P1-I/B08 (round-9 audit): the old loop skipped commas ANYWHERE, so
    # "[1,,2]", "[,1]" and "[1 2]" parsed as arrays of loose garbage. Now a
    # comma must separate elements, none may be empty, and no trailing comma
    # is tolerated. The contract is unchanged for callers: ValueError only.
    j = start + 1
    n = len(s)
    first = True
    while True:
        while j < n and s[j] in " \t\r\n":
            j += 1
        if j >= n:
            raise ValueError("unterminated JSON array")
        if s[j] == "]":
            if first:
                return
            raise ValueError("trailing comma in JSON array")
        e = _json_elem_end(s, j)   # empty slots (',' or ':' here) raise inside
        yield s[j:e]
        j = e
        while j < n and s[j] in " \t\r\n":
            j += 1
        if j >= n:
            raise ValueError("unterminated JSON array")
        if s[j] == ",":
            j += 1
            first = False
            continue
        if s[j] == "]":
            return
        raise ValueError("expected ',' between JSON array elements")

def _iter_json_doc(s):
    """S4f7: s must be a JSON object; yield (key, value_text) top-level pairs.
    P1-E/K: raises ValueError (never IndexError) on empty input - the contract
    every per-element loop beside it already relies on.
    P1-E/L: accepts BOM/whitespace-prefixed valid JSON like real exporters and
    text editors emit; rejecting it failed whole valid archives with a 500."""
    s = s.lstrip("\ufeff \t\r\n")
    if not s or s[0] != "{":
        raise ValueError("expected JSON object")
    end = _json_span(s, 0)
    if end < 0:
        raise ValueError("unbalanced JSON object")
    if s[end + 1:].strip():  # end is the INDEX of the closing brace (_json_span returns it; _json_elem_end does e+1), not one past
        raise ValueError("trailing data after JSON object")  # P1-E/M: the doc walker accepted garbage after a valid prefix while json.loads rejects it - two readers disagreeing about the same bytes is the round-2/4.6 class all over again. Inner values are already strict json.loads; the top level was the only loose seam. Fail-closed; trailing WHITESPACE stays tolerated like the stdlib.
    body = s[1:end]
    j = 0
    n = len(body)
    first = True
    while j < n:
        while j < n and body[j] in " \t\r\n":
            j += 1
        if j >= n:
            break
        if first:
            first = False
        else:
            if body[j] != ",":
                raise ValueError("expected ',' between JSON members")  # P1-E/N: the inter-member skip used to swallow commas OPTIONALLY - {"a":1 "b":2} and {"a":1,,} parsed here while json.loads rejects them. Two readers, one document, different truths = the M class one level down. Structural comma now required; trailing comma rejected like the stdlib.
            j += 1
            while j < n and body[j] in " \t\r\n":
                j += 1
            if j >= n:
                raise ValueError("trailing comma in JSON object")  # P1-E/N
        if body[j] != '"':
            raise ValueError("expected JSON key")
        e = _json_elem_end(body, j)
        key = json.loads(body[j:e])
        j = e
        while j < n and body[j] in " \t\r\n":
            j += 1
        if j >= n or body[j] != ":":
            raise ValueError("expected ':'")
        j += 1
        while j < n and body[j] in " \t\r\n":
            j += 1
        if j >= n:
            raise ValueError("missing JSON value")
        e2 = _json_elem_end(body, j)
        yield key, body[j:e2]
        j = e2

def _export_tmp_sweep():
    """V20/T-B21 (0.6x): export temps are unlinked by their handler, but a
    crashed build used to leave cairn-export-*.tmp litter in BASE - live
    conversation data on disk with no owner view. Nothing serving can predate
    boot, so any such file at boot is trash."""
    try:
        for f in BASE.glob("cairn-export-*.tmp"):
            try:
                f.unlink()
                log.info("T-B21: swept stale export temp %s", f.name)
            except OSError:
                pass
    except OSError:
        pass

def _build_cairn_export(username, only_id=None, message_ids=None):
    """S4f7: build the .cairn archive for one user's account.
    Returns (tmp_path, stats, filename). Caller unlinks tmp_path."""
    now = time.time()
    convs = []
    with sqlite3.connect(DB_PATH) as db:
        db.row_factory = sqlite3.Row
        convs = [dict(r) for r in db.execute(
            "SELECT id, title, created_at, updated_at FROM conversations WHERE user_id=?"
            + (" AND id=?" if only_id is not None else "") + " ORDER BY updated_at",
            (username, only_id) if only_id is not None else (username,))]
    ids = [c["id"] for c in convs]
    msgs = []
    atts = {}
    comps = []
    if ids:
        # V20/T-B21 (0.6x): IN-lists chunked to <=500 placeholders per query.
        # The old single-shot build hit SQLite variable limits on older builds
        # and dragged every row of every conversation through one statement.
        # msgs order is irrelevant (grouped + sorted per conv below), atts is
        # a dict, comps get their global ts order restored after the merge.
        with sqlite3.connect(DB_PATH) as db:
            db.row_factory = sqlite3.Row
            for _i in range(0, len(ids), 500):
                _chunk = ids[_i:_i + 500]
                q = ",".join("?" * len(_chunk))
                msgs.extend(dict(r) for r in db.execute(
                    "SELECT id, conv_id, role, content, tool_calls, ts, attachments, reasoning, stopped "
                    "FROM messages WHERE conv_id IN (%s)" % q, _chunk))
                for r in db.execute(
                    "SELECT id, conv_id, name, stored_name, mime, size, kind FROM attachments WHERE conv_id IN (%s)" % q, _chunk):
                    atts[r["id"]] = dict(r)
                comps.extend(dict(r) for r in db.execute(
                    "SELECT conv_id, summary, msg_count, ts FROM compactions WHERE conv_id IN (%s) ORDER BY ts" % q, _chunk))
        comps.sort(key=lambda r: r["ts"] or 0)
    if message_ids is not None:
        msgs = [m for m in msgs if m["id"] in message_ids]
    settings = {}
    if only_id is not None and not convs:
        raise _MobileSyncError(404, "conversation not found")
    mem_ns = {}
    sp_text = ""
    if only_id is None:
        with sqlite3.connect(DB_PATH) as db:
            for r in db.execute("SELECT key, value FROM settings WHERE username=?", (username,)):
                if str(r[0]).startswith(EXPORT_SECRET_PREFIXES) or str(r[0]) in EXPORT_SECRET_NAMES:
                    continue  # write-only secrets never leave the house
                v = r[1]
                try:
                    settings[str(r[0])] = json.loads(v)
                except Exception:
                    settings[str(r[0])] = v
        # P1-A/H2 (audit 2026-09-22) + R7a: the instance system prompt is the
        # OWNER's identity layer and ships ONLY in the owner's export. Memory is
        # now namespaced per principal (S21 Tier 3): every export carries the
        # exporter's own namespace (their data - it used to be silently absent,
        # which S15 calls a lie by omission), and the owner's export carries
        # every namespace in the instance.
        _export_owner = (username == DAEMON_OWNER)
        sp_text = SYSTEM_PROMPT_PATH.read_text() if (_export_owner and SYSTEM_PROMPT_PATH.exists()) else ""
        # R7a: mem_ns = namespace -> [file names]. Owner export: every
        # namespace (full instance). Everyone else: their own, nothing else.
        # Nested archive shape memories/memory_db/<ns>/<name>.md means a merged
        # export can never collide and the importer knows where each file lands.
        def _r7_scan(nd, ns):
            names = [f.name for f in sorted(nd.glob("*.md"))]
            if names:
                mem_ns[ns] = names
        if _export_owner:
            if MEMORY_DIR.exists():
                for nd in sorted(MEMORY_DIR.iterdir()):
                    if nd.is_dir() and _user_memory_dir(nd.name) is not None:
                        _r7_scan(nd, nd.name)
        else:
            _my_md = _user_memory_dir(username)
            if _my_md is not None and _my_md.exists():
                _r7_scan(_my_md, username)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(now)) + ".000000Z"
    fname = "Noir_export_%s.cairn" % time.strftime("%Y-%m-%d", time.gmtime(now))
    # V20/T-B21 (0.6x): the temp is created O_WRONLY|O_CREAT|O_EXCL at 0600
    # BEFORE a single byte is written. The archive carries every conversation,
    # memory file and non-secret setting of this account: under the old
    # zipfile path it inherited the process umask (0644) and sat in BASE
    # world-readable for as long as the build took.
    tmp = str(BASE / ("cairn-export-%s.tmp" % uuid.uuid4().hex[:12]))
    _tmp_fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    stats = {"conversations": len(convs), "messages": 0, "attachments": 0, "missing_files": 0}
    conv_objs = []
    run_objs = []
    msg_objs = []
    media = {}
    for c in convs:
        conv_objs.append({
            "id": c["id"], "title": c["title"] or "New Chat",
            "lastUpdated": int((c["updated_at"] or now) * 1000),
            "selectedBranchesJson": None, "systemPromptId": None, "modelId": None,
            "taskId": None, "origin": "user", "graduated": False,
            "selectedRunBranchesJson": None, "draftText": "", "draftAttachments": None,
            "conversationSettings": None,
        })
    msgs_by_conv = {}
    for m in msgs:
        if m["role"] in ("user", "assistant"):
            msgs_by_conv.setdefault(m["conv_id"], []).append(m)
    for c in convs:
        clist = sorted(msgs_by_conv.get(c["id"], []), key=lambda m: m["ts"] or 0)
        if not clist:
            continue
        previous_run = None
        previous_message = None
        run_id = None
        seq = 0
        for m in clist:
            timestamp = int((m["ts"] or now) * 1000)
            if run_id is None or m["role"] == "user":
                run_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "cairn-run:" + c["id"] + ":" + m["id"]))
                run = {"id": run_id, "conversationId": c["id"], "parentRunId": previous_run,
                       "status": "STOPPED", "startedAt": timestamp, "lastCheckpointAt": timestamp,
                       "endedAt": timestamp, "endReason": "PROCESS_RECOVERED", "currentPass": 0,
                       "legacyAmbiguous": False}
                run_objs.append(run)
                previous_run = run_id
                seq = 0
            run.update(lastCheckpointAt=timestamp, endedAt=timestamp)
            if m["role"] == "assistant":
                if m.get("stopped"):
                    run.update(status="STOPPED", endReason="USER_STOPPED")
                else:
                    run.update(status="COMPLETED", endReason="MODEL_COMPLETED")
            items = []
            images = []
            if m.get("attachments"):
                try:
                    rows = json.loads(m["attachments"]) or []
                except Exception:
                    rows = []
                for a in rows:
                    row = atts.get(a.get("id") or "")
                    if not row:
                        continue
                    kind = row.get("kind") or "binary"
                    if kind not in ("image", "video", "file", "pdf"):
                        kind = "file"
                    folder = {"image": "images", "video": "videos"}.get(kind, "files")
                    entry = "media/%s/%s_%s" % (folder, row["id"], _safe_upload_name(row["name"] or "file"))
                    fpath = UPLOADS_DIR / row["conv_id"] / row["stored_name"]
                    if fpath.is_file():
                        media[entry] = fpath
                    else:
                        stats["missing_files"] += 1
                    item = {"type": kind, "file_name": row.get("name") or "file",
                            "mime_type": row.get("mime"), "file_size": row.get("size"),
                            "cairn_entry": entry}
                    if fpath.is_file():
                        if kind == "image":
                            item["image_index"] = len(images)
                            item["imageArtifacts"] = [
                                {"path": entry, "mimeType": row.get("mime") or "application/octet-stream",
                                 "sizeBytes": row.get("size") or 0}]
                            images.append(entry)
                        elif kind == "video":
                            item["originalUri"] = entry
                            if a.get("full_video") is True:
                                # The length is not stored; 2 Mbit/s is what the app encodes at most.
                                item["full_video_ms"] = max(1000, int(row.get("size") or 0) // 250)
                        elif kind == "file" and (row.get("mime") or "").startswith("text/") and fpath.stat().st_size <= 1024 * 1024:
                            item["text_content"] = fpath.read_text(encoding="utf-8", errors="replace")
                    else:
                        item["unavailable"] = True
                    items.append(item)
                    stats["attachments"] += 1
            msg_objs.append({
                "id": m["id"], "conversationId": m["conv_id"], "parentId": previous_message,
                "text": m.get("content") or "",
                "images": images,
                "thoughts": m.get("reasoning") or None,
                "thoughtTitle": None, "tokenCount": 0,
                "inputTokenCount": None, "outputTokenCount": None,
                "status": "STOPPED" if m.get("stopped") else "SUCCESS",
                "participant": "USER" if m["role"] == "user" else "MODEL",
                "timestamp": timestamp,
                "modelName": None,
                "toolCallJson": m.get("tool_calls") or None,
                "attachmentMeta": json.dumps({"items": items}, ensure_ascii=False) if items else None,
                "runId": run_id,
                "runSequence": seq,
                "consumedAtPass": 0 if m["role"] == "user" else None,
            })
            previous_message = m["id"]
            stats["messages"] += 1
            seq += 1
    comp_objs = [{"conv_id": k["conv_id"], "summary": k["summary"],
                  "msg_count": k["msg_count"], "ts": k["ts"]} for k in comps]
    conv_json = ("{\"conversations\":[" + ",".join(json.dumps(o, ensure_ascii=False) for o in conv_objs) +
                 "],\"runs\":[" + ",".join(json.dumps(o, ensure_ascii=False) for o in run_objs) +
                 "],\"messages\":[" + ",".join(json.dumps(o, ensure_ascii=False) for o in msg_objs) +
                 "],\"tasks\":[],\"loops\":[]"
                 ",\"compactions\":[" + ",".join(json.dumps(o, ensure_ascii=False) for o in comp_objs) + "]}")
    sp_id = str(uuid.uuid5(uuid.NAMESPACE_URL, "cairn-sp:" + INSTANCE_SLUG))
    sp_entry = {"id": sp_id, "title": "Noir " + INSTANCE_SLUG,
                "systemItems": [{"id": "cairn-main", "type": "CUSTOM", "value": sp_text}],
                "userItems": [], "assistantItems": []}
    # PATCH49/U32 (K80 bench #4): the prompts table is now the source of
    # truth - export EVERY prompt for this account, not just the synthesized
    # legacy entry. Shape matches what the u21 importer reads (id/title/
    # systemItems). Synthesized entry stays as the empty-table fallback so a
    # fresh box's persona still travels.
    sp_list = []
    if only_id is None:
        try:
            with sqlite3.connect(DB_PATH) as _pdb49:
                _pdb49.row_factory = sqlite3.Row
                for _pr49 in _pdb49.execute(
                        "SELECT id, name, body FROM prompts WHERE username=? ORDER BY updated",
                        (username,)).fetchall():
                    sp_list.append({"id": str(_pr49["id"]), "title": str(_pr49["name"])[:120],
                                    "systemItems": [{"id": "cairn-body", "type": "CUSTOM",
                                                     "value": str(_pr49["body"] or "")}],
                                    "userItems": [], "assistantItems": []})
        except Exception:
            sp_list = []
        if not sp_list:
            sp_list = [sp_entry]
    with os.fdopen(_tmp_fd, "wb") as _tmp_fh, zipfile.ZipFile(_tmp_fh, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps({
            "agora_export_version": NOIR_EXPORT_VERSION,
            "app_version": "NOIR v" + VERSION,
            "exported_at": stamp,
            "categories": ["conversations"] if only_id is not None else
                          ["conversations", "memories", "system_prompts", "settings"],
            "has_api_keys": False,
        }))
        z.writestr("conversations.json", conv_json)
        for entry, fpath in media.items():
            z.write(str(fpath), entry, zipfile.ZIP_STORED if only_id is not None else None)
        if only_id is None:
            for ns in mem_ns:
                for name in mem_ns[ns]:
                    z.write(str(MEMORY_DIR / ns / name), "memories/memory_db/%s/%s" % (ns, name))
            z.writestr("memories/memory_db/memory_meta.json", json.dumps(
                {("%s/%s" % (ns, n2)): "" for ns in mem_ns for n2 in mem_ns[ns]}))
            z.writestr("system_prompts.json", json.dumps(sp_list, ensure_ascii=False))  # PATCH49/U32
            z.writestr("settings.json", json.dumps(settings, ensure_ascii=False))
    # V20/T-B21: hard ceiling. An archive over EXPORT_MAX_BYTES is deleted
    # here so the caller never streams it; the handler surfaces a plain error.
    _sz = os.path.getsize(tmp)
    if only_id is None and _sz > EXPORT_MAX_BYTES:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise RuntimeError("export too large (%d bytes; cap %d)" % (_sz, EXPORT_MAX_BYTES))
    return tmp, stats, fname

_AGORA_Btypes = ("tool", "thought", "answer", "error", "transcription")
def _agora_fidelity(m, role, version=4):
    # U20 (patch29): translate one Agora v4 message into NOIR-native parts.
    # Returns (skip_row, tool_calls_json, reasoning, extra_text).
    # - skip_row: USER rows with runSequence>0 are agent-loop machinery
    #   (tool stuffing / result echoes), NOT human turns - UNLESS the row
    #   carries attachments (a real mid-run attach). Verified against the
    #   real 634MB export: 2,385 seq0 USER rows (zero JSON), 19,306 seq>0
    #   (17,821 JSON + 1,485 echoes like "Appended to active memory.").
    # - tool_calls: Agora blocks {type:tool, toolName, toolArgs, toolResult,
    #   toolProgress} -> NOIR client chips {name, arguments, result, s};
    #   s = thinking-session index (patch16 cards). NOIR-exported archives
    #   already hold chip shape -> pass through UNCHANGED (round-trip safe).
    # - reasoning: Agora thought blocks -> patch16 _rsep-joined timeline.
    # - extra: error/transcription blocks fold into visible, FTS-searchable text.
    # - v5+: queued and mid-run human messages also carry runSequence>0, so
    #   position says nothing there. Agora marks its own protocol rows by ID.
    if role == "user" and (m.get("runSequence") or 0) > 0:
        machinery = version < 5 or str(m.get("id") or "").startswith(("tool_", "result_"))
        if machinery and not m.get("attachmentMeta") and not m.get("images"):
            return True, None, None, ""
    tc_raw = m.get("toolCallJson")
    reason = m.get("thoughts")
    extra = ""
    tc_out = tc_raw
    if tc_raw:
        blocks = None
        try:
            j = json.loads(tc_raw)
            if isinstance(j, list) and j and all(isinstance(b, dict) for b in j):
                if any(b.get("type") in _AGORA_Btypes for b in j):
                    blocks = j
        except Exception:
            blocks = None
        if blocks is not None:
            tools = []
            thoughts = []
            for b in blocks:
                bt = b.get("type")
                if bt == "tool":
                    tools.append({"name": str(b.get("toolName") or "tool"),
                                  "arguments": str(b.get("toolArgs") or ""),
                                  "result": str(b.get("toolResult") or b.get("toolProgress") or ""),
                                  "s": max(len(thoughts) - 1, 0)})
                elif bt == "thought":
                    thoughts.append(str(b.get("content") or ""))
                elif bt == "error":
                    extra += ("\n" if extra else "") + "\u26a0 " + str(b.get("content") or "")
                elif bt == "transcription":
                    extra += ("\n" if extra else "") + "[transcription] " + str(b.get("content") or "")
            tc_out = json.dumps(tools) if tools else None
            if thoughts:
                _rj = chr(10) + chr(10) + chr(8280) * 3 + chr(10) + chr(10)
                reason = _rj.join(t for t in thoughts if t.strip()) or None
    return False, tc_out, reason, extra
