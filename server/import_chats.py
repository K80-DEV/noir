# Import: NOIR, Agora, ChatGPT, Claude. A part of NOIR: noir.py says how the parts belong together.

# ───, the owner "make the GUI as identical as possible,
# including secrets import"): the perfect-mirror extras behind the EXISTING
# doors. Design rules, learned the hard way on the CLI mirror chain:
# chats/memory/settings were native already; what the door could NOT carry
#   was skills (skill_db/ walked past the memory_db-only loop), the prompts
#   library (only sps[0] ever landed — and sps[0] is NOT the active prompt in
#   a real export), Agora-NAMED settings (the safe-allowlist compares NOIR
#   names, so an .agora settings.json matched nothing), and api_keys.json
# Secrets ride their OWN flag, principal-only, sealed with the box's own
#   CV1 vault machinery. Existing model keys and seals are NEVER clobbered;
#   a differing imported key is sealed aside for comparison instead.
# Reports carry names, lengths, and 8-hex fingerprints. Never values.
_IMP21_S_MAP = {  # agora_key -> (cairn_key, transform-or-None)
    "contextCompactPrompt":           ("compaction_prompt", None),
    "contextCompactRetainCount":      ("compact_keep_recent", None),
    "contextCompactThresholdPercent": ("compaction_threshold", "_pct"),
    "contextCompactMedia":            ("compaction_media", "_media"),
    "contextTokenBudget":             ("context_budget", None),
    "titleGenerationPrompt":          ("title_prompt", None),
    "defaultMaxTokens":               ("max_tokens", None),
    "defaultTemperature":             ("temperature", None),
    "defaultTopP":                    ("top_p", None),
    "webSearchProvider":              ("search_provider", None),
    "webSearchNumResults":            ("search_n", None),
}
def _imp21_pct(v):
    return ("%g" % (float(v) / 100.0))
def _imp21_media(v):
    """The app keeps one switch per kind; what is missing there is at its default."""
    v = v if isinstance(v, dict) else json.loads(v)
    switches = v.get("switches") or {}
    return ",".join(k for k in COMPACT_MEDIA_KINDS if switches.get(k, k in COMPACT_MEDIA_DEFAULT)) or "none"
def _imp21_items_of(p, key):
    v = p.get(key) or []
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except Exception:
            v = [v]
    if isinstance(v, dict):
        v = [v]
    return v
def _imp21_flat_item(it):
    if isinstance(it, str):
        return it
    if isinstance(it, dict):
        for k in ("text", "content", "body", "value", "prompt", "message"):
            v = it.get(k)
            if isinstance(v, str) and v.strip():
                return v
        return json.dumps(it, ensure_ascii=False, indent=1)
    return str(it)
def _imp21_active_id(zf):
    try:
        if "settings.json" not in zf.namelist():
            return ""
        st = json.loads(zf.read("settings.json"))
        if isinstance(st, list):
            st = st[0] if st else {}
        if not isinstance(st, dict):
            return ""
        return str(st.get("activeSystemPromptId") or "")
    except Exception:
        return ""
def _imp21_identity_extras(zf, username, stats):
    """restore_identity branch: skills + selection + prompts library + active."""
    st = {"skills_written": 0, "skills_identical": 0, "skills_conflict_kept": 0,
          "skills_refused": 0, "skills_selection": "n/a",
          "prompts": [], "active_prompt": "untouched"}
    try:
        names = zf.namelist()
        skill_entries = [n for n in names
                         if n.startswith("memories/skill_db/") and n.endswith(".md")
                         and "/" in n[len("memories/skill_db/"):]]
        skill_entries = [n for n in names
                         if n.startswith("memories/skill_db/") and n.endswith(".md")]
        for n in skill_entries:
            base = n.rsplit("/", 1)[-1]
            p = _skill_file_path(base, username)
            if p is None:
                st["skills_refused"] += 1
                continue
            # Promised the skill ceilings "at every write
            # site"; this one was missed. Size is checked on the DECLARED
            # member size first, so an oversized member is never inflated.
            try:
                if zf.getinfo(n).file_size > SKILL_FILE_CAP:
                    st["skills_refused"] += 1
                    continue
            except KeyError:
                st["skills_refused"] += 1
                continue
            data = zf.read(n)
            if len(data) > SKILL_FILE_CAP or (
                    not p.exists() and _store_total_bytes(p.parent) + len(data) > SKILL_TOTAL_CAP):
                st["skills_refused"] += 1
                continue
            if p.exists():
                try:
                    same = (p.read_bytes() == data)
                except Exception:
                    same = False
                if same:
                    st["skills_identical"] += 1
                else:
                    st["skills_conflict_kept"] += 1   # never clobber a live skill
                continue
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.parent.chmod(0o700)
                tmp = p.with_suffix(".md.tmp")
                tmp.write_bytes(data)
                tmp.chmod(0o600)
                tmp.replace(p)
                st["skills_written"] += 1
            except OSError:
                st["skills_refused"] += 1
        if skill_entries:
            if _skills_selected(username) is None:   # no explicit choice recorded
                alln = sorted(n.rsplit("/", 1)[-1] for n in skill_entries)
                st["skills_selection"] = ("write:%d" % len(alln)) if _skills_set_selected(username, alln) else "FAILED"
            else:
                st["skills_selection"] = "exists-kept"
        if "system_prompts.json" in names:
            sps = json.loads(zf.read("system_prompts.json"))
            if isinstance(sps, dict):
                sps = [sps]
            now = time.time()
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                for p21 in sps:
                    if not isinstance(p21, dict):
                        continue
                    pid = str(p21.get("id") or "").strip()
                    nm = _noir_names(str(p21.get("title") or "untitled"))[:120]
                    if not pid:
                        st["prompts"].append({"name": nm, "state": "no-id-skip"})
                        continue
                    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", pid):
                        # Archive ids are FOREIGN text and became the
                        # primary key verbatim; the Settings prompt library
                        # then built HTML attributes from them. Native ids are
                        # uuid4 and Agora's are UUIDs - anything else is not a
                        # prompt id (the client escapes them too now).
                        st["prompts"].append({"name": nm, "state": "bad-id-skip"})
                        continue
                    if db.execute("SELECT 1 FROM prompts WHERE id=?", (pid,)).fetchone():
                        st["prompts"].append({"id": pid[:8], "name": nm, "state": "exists-skip"})
                    else:
                        parts = []
                        for sec, key in (("SYSTEM", "systemItems"), ("USER", "userItems"),
                                         ("ASSISTANT", "assistantItems")):
                            txt = "\n\n".join(_imp21_flat_item(i) for i in _imp21_items_of(p21, key) if i)
                            if txt.strip():
                                parts.append("=== %s ===\n%s" % (sec, txt))
                        body = _noir_names("\n\n".join(parts))
                        if not body.strip():
                            st["prompts"].append({"id": pid[:8], "name": nm, "state": "empty-skip"})
                            continue
                        db.execute("INSERT OR IGNORE INTO prompts (id,username,name,body,created,updated)"
                                   " VALUES (?,?,?,?,?,?)", (pid, username, nm, body, now, now))
                        st["prompts"].append({"id": pid[:8], "name": nm, "state": "insert", "chars": len(body)})
            aid = _imp21_active_id(zf)
            if aid:
                try:
                    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                        hit = db.execute("SELECT 1 FROM prompts WHERE id=? AND username=?", (aid, username)).fetchone()
                    if hit and (get_setting("active_prompt", "", username) or "").strip():
                        st["active_prompt"] = "exists-keep:" + (get_setting("active_prompt", "", username) or "")[:8]
                    elif hit:
                        set_setting("active_prompt", aid, username)
                        st["active_prompt"] = "set:" + aid[:8]
                    else:
                        st["active_prompt"] = "active-id-not-in-library"
                except sqlite3.Error:
                    st["active_prompt"] = "db-error"
    except Exception:
        log.exception("identity extras failed")
        st["error"] = "see log"
    stats["u21"] = st
def _imp21_settings_translate(zf, username, stats):
    """restore branch: Agora-NAMED settings keys translated into the allowlist.
    (The native settings restore compares raw archive keys against NOIR names,
    so a real .agora settings.json matched nothing .) Keep-existing:
    a translated key that NOIR already holds is never overwritten; the live
    value wins and the archive value ships in the report (truncated)."""
    st = []
    try:
        if "settings.json" not in zf.namelist():
            stats["u21_settings_translated"] = st
            return
        s2 = json.loads(zf.read("settings.json"))
        if isinstance(s2, list):
            s2 = s2[0] if s2 else {}
        if not isinstance(s2, dict):
            stats["u21_settings_translated"] = st
            return
        changed = []
        for ak, (ck, tx) in _IMP21_S_MAP.items():
            if ak not in s2 or s2[ak] is None or ck not in _NOIR_SAFE_SETTINGS:
                continue
            raw = s2[ak]
            try:
                val = _imp21_pct(raw) if tx == "_pct" else _imp21_media(raw) if tx == "_media" else (raw if isinstance(raw, str) else str(raw))
            except (TypeError, ValueError):
                continue
            if not val.strip():
                continue
            if ck in _NOIR_NAMED_SETTINGS:
                val = _noir_names(val)
            cur = (get_setting(ck, "", username) or "").strip()
            if not cur:
                set_setting(ck, val, username)
                st.append({"agora": ak, "cairn": ck, "state": "port", "value": val[:60]})
                changed.append(ck)
            elif cur == val.strip():
                st.append({"agora": ak, "cairn": ck, "state": "already-equal"})
            else:
                st.append({"agora": ak, "cairn": ck, "state": "keep-existing",
                           "cairn_val": cur[:40], "agora_val": val[:40]})
        if changed:
            log.warning("import by %s TRANSLATED-RESTORED SETTINGS KEYS: %s", username, ", ".join(sorted(changed)))
    except Exception:
        log.exception("settings translation failed")
    stats["u21_settings_translated"] = st
def _imp21_secrets(zf, username, stats):
    """import_secrets door: api_keys.json ->
    model_key_<prov> settings rows + CV1 vault seals. NEVER clobbers a live
    key or seal; values never appear in stats, responses, or logs. Names and
    fingerprints match the proven CLI chain for cross-audit."""
    st = {"api_keys": "no-api_keys-entry-in-zip", "keys": [], "sealed": 0, "master": "n/a"}
    stats["u21_secrets"] = st
    try:
        if "api_keys.json" not in zf.namelist():
            return
        ak = json.loads(zf.read("api_keys.json"))
        if not isinstance(ak, dict):
            st["api_keys"] = "unexpected-shape"
            return
        st["api_keys"] = "imported"
        try:
            master = _vault_master_key()
        except Exception:
            master = None
        st["master"] = "present" if master else "unavailable-deferred"
        def _fp21(v):
            import hashlib as _hl
            return _hl.sha256((v or "").encode("utf-8", "replace")).hexdigest()[:8]
        def seal(name, value):
            vb = str(value).encode("utf-8")
            try:
                with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                    # Older imports used the name with agora-. Do not save the same secret twice.
                    if db.execute("SELECT 1 FROM vault WHERE username=? AND name IN (?,?)",
                                  (username, name, name.replace("noir-import-", "agora-import-", 1))).fetchone():
                        st["keys"].append({"name": name, "state": "vault-exists-skip"})
                        return
                    if master is None:
                        st["keys"].append({"name": name, "state": "DEFERRED-no-vault-key", "fp": _fp21(vb.decode("utf-8", "replace"))})
                        return
                    blob = vault_encrypt(master, username, name, vb)
                    if vault_decrypt(master, username, name, blob) != vb:
                        st["keys"].append({"name": name, "state": "ROUNDTRIP-FAIL-skipped"})
                        return
                    db.execute("INSERT INTO vault (username,name,vtype,blob,bytes,updated) VALUES (?,?,?,?,?,?)",
                               (username, name, "secret", blob, len(vb), time.time()))
                    db.commit()
                st["keys"].append({"name": name, "state": "sealed+verified", "bytes": len(vb), "fp": _fp21(vb.decode("utf-8", "replace"))})
                st["sealed"] += 1
            except Exception:
                log.exception("vault seal failed for %s", name)
                st["keys"].append({"name": name, "state": "error"})
        for e in (ak.get("apiKeys") or []):
            if not isinstance(e, dict) or not e.get("key"):
                continue
            prov = str(e.get("provider") or "provider").lower()
            keyname = "model_key_" + re.sub(r"[^a-z0-9]+", "_", prov)
            v = str(e["key"]).strip()
            cur = (get_setting(keyname, "", username) or "").strip()
            if cur and cur == v:
                st["keys"].append({"name": keyname, "state": "already-set-identical", "fp": _fp21(v)})
            elif cur:
                st["keys"].append({"name": keyname, "state": "keep-existing-never-clobber",
                                   "cur_len": len(cur), "agora_len": len(v)})
                seal("noir-import-" + re.sub(r"[^a-z0-9]+", "_", prov) + "-key", v)
            else:
                set_setting(keyname, v, username)
                st["keys"].append({"name": keyname, "state": "port-to-settings-row", "len": len(v), "fp": _fp21(v)})
        for eid, val in (ak.get("embeddingApiKeys") or {}).items():
            if val:
                seal("noir-import-embed-" + str(eid)[:8], val)
        devnames = {}
        try:
            s2 = json.loads(zf.read("settings.json"))
            if isinstance(s2, list):
                s2 = s2[0] if s2 else {}
            for d in (s2.get("shellDevices") or []):
                if isinstance(d, dict) and d.get("id"):
                    devnames[d["id"]] = d.get("name") or str(d["id"])[:8]
        except Exception:
            pass
        for did, cfg in (ak.get("shellDevices") or {}).items():
            if not isinstance(cfg, dict):
                continue
            dn = re.sub(r"[^A-Za-z0-9._-]+", "-", str(devnames.get(did, did)))[:48].strip("-")
            for fld in ("sshPassword", "apiKey", "token"):
                val = cfg.get(fld)
                if val:
                    seal("noir-import-dev-%s-%s" % (dn, fld.lower()), val)
        if st["sealed"]:
            log.warning("import by %s sealed %d vault entries from archive (values never logged)", username, st["sealed"])
    except Exception:
        log.exception("secrets import failed")
        st["api_keys"] = "error-see-log"

# Run-order restamp. Agora merged answer rows carry the turn's
# START timestamp; per-tool card rows carry later ones. NOIR has no run
# column and renders ORDER BY ts, so imported merged answers landed ABOVE
# their own cards. This restamps merged rows (assistant, tool_calls set,
# non-empty text) to just after the last STRUCTURAL row (user row or pure
# card row) of their turn -- turn boundaries are user rows, row order is the
# import's ts-sorted insert order. NOIR-native single-row turns never
# qualify (their own ts is the structural max, so `ts < maxts` is false) and
# re-runs are no-ops. Companion standalone: /root/ops-backup/p40-restamp.py
_P40_SQL = (
    "WITH ord AS ("
    "  SELECT rowid AS rid, conv_id, ts, role, tool_calls, content,"
    "         SUM(CASE WHEN role='user' THEN 1 ELSE 0 END)"
    "           OVER (PARTITION BY conv_id ORDER BY rowid) AS turn"
    "  FROM messages WHERE rowid > ?),"
    " win AS (SELECT conv_id, turn, MAX(ts) AS maxts FROM ord"
    "       WHERE role='user' OR (tool_calls IS NOT NULL"
    "         AND (content IS NULL OR trim(content)=''))"
    "       GROUP BY conv_id, turn),"
    " cand AS ("
    "  SELECT o.rid AS rid, o.conv_id AS conv_id, o.ts AS oldts, w.maxts AS maxts,"
    "         ROW_NUMBER() OVER (PARTITION BY o.conv_id, o.turn ORDER BY o.rid) AS k"
    "  FROM ord o JOIN win w ON w.conv_id=o.conv_id AND w.turn=o.turn"
    "  WHERE o.role='assistant' AND o.tool_calls IS NOT NULL"
    "    AND o.content IS NOT NULL AND trim(o.content) <> '' AND o.ts < w.maxts)"
    " SELECT rid, conv_id, oldts, maxts, k FROM cand"
)


def _p40_run_order_fix(db, stats, before_import_rowid):
    n = 0
    for _rid, _conv, _oldts, _maxts, _k in db.execute(_P40_SQL, (before_import_rowid,)).fetchall():
        db.execute("UPDATE messages SET ts=? WHERE rowid=?", (_maxts + _k * 0.001, _rid))
        n += 1
    stats["run_order_fixed"] = n


def _native_agora_records(zf):
    """Agora v5/v6 store each Room conversation graph in a ZIP member."""
    def read(name):
        try:
            result = json.loads(zf.read(name))
        except (KeyError, UnicodeError, ValueError, zipfile.BadZipFile) as err:
            raise ValueError("invalid or missing Agora conversation member: " + name) from err
        if not isinstance(result, dict):
            raise ValueError("Agora conversation member must be an object: " + name)
        return result

    if "conv/index.json" not in zf.namelist():
        manifest = read("manifest.json")
        if "conversations" not in (manifest.get("categories") or []):
            return
        raise ValueError("Agora conversation index is missing")
    entries = read("conv/index.json").get("conversations")
    if not isinstance(entries, list):
        raise ValueError("invalid Agora conversation index")
    seen = set()
    for entry in entries:
        cid = entry.get("id") if isinstance(entry, dict) else None
        if not isinstance(cid, str) or not cid or len(cid) > 256 or cid in seen:
            raise ValueError("invalid or duplicate Agora conversation ID")
        seen.add(cid)
        try:
            name = "conv/items/" + cid.encode("utf-8").hex() + ".json"
        except UnicodeEncodeError as err:
            raise ValueError("Agora conversation ID is not valid Unicode") from err
        if entry.get("entry") != name:
            raise ValueError("Agora conversation path does not match its ID")
        record = read(name)
        conversations, messages = record.get("conversations"), record.get("messages", [])
        if (not isinstance(conversations, list) or len(conversations) != 1
                or not isinstance(conversations[0], dict) or conversations[0].get("id") != cid
                or not isinstance(messages, list)):
            raise ValueError("invalid Agora conversation or message list")
        yield conversations[0], messages


def _validate_agora_messages(cid, messages):
    ids = set()
    for msg in messages:
        if (not isinstance(msg, dict) or msg.get("conversationId") != cid
                or not isinstance(msg.get("id"), str) or not msg["id"] or msg["id"] in ids
                or not isinstance(msg.get("text", ""), str)
                or type(msg.get("timestamp", 0)) not in (int, float)
                or not 0 <= msg.get("timestamp", 0) <= 253402300799999
                or type(msg.get("runSequence", 0)) not in (int, type(None))
                or msg.get("parentId") is not None and not isinstance(msg["parentId"], str)
                or not isinstance(msg.get("images", []), list)
                or any(not isinstance(path, str) for path in msg.get("images", []))):
            raise ValueError("invalid Agora message in conversation " + cid)
        ids.add(msg["id"])


def _agora_visible_history(conversation, messages):
    """NOIR histories are linear. Follow the selected child at each Agora branch."""
    if not messages:
        return messages
    try:
        choices = json.loads(conversation.get("selectedBranchesJson") or "{}")
    except (TypeError, ValueError):
        choices = {}
    if not isinstance(choices, dict):
        choices = {}
    ids = {msg["id"] for msg in messages}
    children = {}
    for msg in messages:
        parent = msg.get("parentId")
        if parent is not None and parent not in ids:
            raise ValueError("Agora message parent is missing")
        children.setdefault(parent, []).append(msg)
    # Reject cycles, including a disconnected loop outside the selected branch.
    reachable = set()
    pending = list(children.get(None, []))
    while pending:
        msg = pending.pop()
        reachable.add(msg["id"])
        pending.extend(children.get(msg["id"], []))
    if reachable != ids:
        raise ValueError("Agora conversation has cyclic message ancestry")
    selected = []
    parent = None
    while parent in children:
        options = children[parent]
        chosen = choices.get(parent if parent is not None else "null")
        message = next((m for m in options if m["id"] == chosen), None)
        if message is None:
            message = max(options, key=lambda m: (m.get("timestamp") or 0, m["id"]))
        selected.append(message)
        parent = message["id"]
    return selected


def _agora_room_records(snapshot):
    """Project a self-contained Android Room snapshot into ordinary chat rows."""
    db = sqlite3.connect(":memory:")
    try:
        if not hasattr(db, "deserialize"):
            raise ValueError("SQLite snapshot import is unavailable; export an .agora backup")
        # Room runs in WAL mode, and the file keeps that flag after a checkpoint.
        # An in-memory database cannot open a WAL file, so select the rollback
        # format in this private copy. Bytes 18 and 19 are the format versions.
        if snapshot[18:20] == b"\x02\x02":
            snapshot = snapshot[:18] + b"\x01\x01" + snapshot[20:]
        db.deserialize(snapshot)
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        tables = {row[1] for row in db.execute("PRAGMA table_list")
                  if row[0] == "main" and row[2] == "table"}
        if not {"conversations", "messages"}.issubset(tables):
            raise ValueError("SQLite file is not an Agora conversation database")
        db.row_factory = sqlite3.Row
        conversations = db.execute(
            "SELECT id, title, selectedBranchesJson FROM conversations LIMIT 5001"
        ).fetchall()
        if len(conversations) > 5000:
            raise ValueError("SQLite snapshot has too many conversations; export an .agora backup")
        total = 0
        for conversation in conversations:
            rows = db.execute(
                "SELECT id, conversationId, parentId, text, thoughts, participant, status, timestamp,"
                " toolCallJson, attachmentMeta, runSequence FROM messages"
                " WHERE conversationId=? LIMIT 50001", (conversation["id"],)
            ).fetchall()
            total += len(rows)
            if total > 50000:
                raise ValueError("SQLite snapshot has too many messages; export an .agora backup")
            messages = [dict(row) for row in rows]
            # A database does not carry the files referenced by Android's paths.
            # Preserve only archive-safe inline text, never resolve device paths.
            for message in messages:
                try:
                    metadata = json.loads(message["attachmentMeta"] or "{}")
                except (TypeError, ValueError):
                    metadata = {}
                items = metadata.get("items") if isinstance(metadata, dict) else []
                inline = [item for item in (items if isinstance(items, list) else []) if isinstance(item, dict)
                          and item.get("type") == "file" and isinstance(item.get("text_content"), str)]
                message["attachmentMeta"] = json.dumps({"items": inline}) if inline else None
            yield dict(conversation), messages
    except sqlite3.Error as err:
        raise ValueError("invalid Agora SQLite snapshot; use a complete snapshot or .agora backup") from err
    finally:
        db.close()


def _import_cairn_archive(zf, username, restore, restore_identity=False, import_secrets=False,
                          version=None, native_records=None, sync=None):
    """Import a .noir/.cairn/.agora archive (manifest v1..6) into username's account.
    Returns (stats, restored). Conversation ids are always new UUIDs (re-import
    = explicit duplicate); FTS stays in sync via the F6 triggers."""
    stats = {"conversations": 0, "messages": 0, "attachments": 0, "mech_skipped": 0}
    names = set(zf.namelist()) if zf is not None else set()
    conv_ids = {}
    msg_list = []
    comp_list = []
    msgs_by_conv = {}
    if version is None:
        version = int(json.loads(zf.read("manifest.json")).get("agora_export_version", 4)) if "manifest.json" in names else 4
    if version >= 5:
        restore = restore_identity = import_secrets = False
        stats["branches_messages_omitted"] = 0
        records = native_records if native_records is not None else _native_agora_records(zf)
        for conversation, messages in records:
            cid = conversation["id"]
            conv_ids[cid] = conversation
            _validate_agora_messages(cid, messages)
            active = _agora_visible_history(conversation, messages)
            stats["branches_messages_omitted"] += len(messages) - len(active)
            msgs_by_conv[cid] = active
    else:
        raw = zf.read("conversations.json").decode("utf-8", "replace")
        seen_top = set()   # _iter_json_doc yields EVERY
        # occurrence of a duplicate top-level key while json.loads keeps only the last
        # two readers, one document, different truths. An archive like this is
        # malformed by intent, not accident: fail closed.
        for key, val in _iter_json_doc(raw):
            if key in seen_top:
                raise ValueError("duplicate top-level key %r in conversations.json" % key)
            seen_top.add(key)
            if key == "conversations":
                for elem in _iter_json_array(val, 0):
                    o = json.loads(elem)
                    if o.get("id"):
                        conv_ids[str(o["id"])] = o
            elif key == "messages":
                for elem in _iter_json_array(val, 0):
                    msg_list.append(json.loads(elem))
            elif key == "compactions":
                for elem in _iter_json_array(val, 0):
                    comp_list.append(json.loads(elem))
        msgs_by_conv = {}
        for m in msg_list:
            cid = str(m.get("conversationId") or "")
            if cid in conv_ids:
                msgs_by_conv.setdefault(cid, []).append(m)
    now = time.time()
    # A tiny archive used to multiply on disk -
    # every message reference to the SAME zip entry re-read it and wrote
    # another file (output = refs x entry size, unbounded by the archive).
    # Now: read each distinct entry AT MOST once (handler caps bound the
    # distinct declared total to <=400 MB), write ONE file per conversation
    # per entry (the uploads/<cid> layout contract), reserve the quota for
    # the planned output BEFORE any write, and commit the whole archive in
    # ONE transaction so a mid-import failure leaves NOTHING behind.
    _entry_bytes = {}
    _written = []
    retired_files = []
    _db = sqlite3.connect(DB_PATH, timeout=DB_WAIT)
    try:
        # ONE transaction for the whole archive - begin once here,
        # commit once after the loop; any failure rolls back every row and
        # unlinks every staged file (no partial imports).
        _db.execute("BEGIN IMMEDIATE")
        if sync is not None:
            if set(conv_ids) != {sync["id"]}:
                raise ValueError("sync archive must contain the linked conversation only")
            sync_state = _mobile_replace_projection(_db, username, sync)
        before_import_rowid = _db.execute("SELECT coalesce(max(rowid), 0) FROM messages").fetchone()[0]
        for cid, conv in conv_ids.items():
            clist = msgs_by_conv.get(cid, [])
            if version < 5:
                clist = sorted(clist, key=lambda m: m.get("timestamp") or 0)
            new_cid = sync["id"] if sync is not None else str(uuid.uuid4())
            title = str(conv.get("title") or "Imported conversation")[:200]
            first_ts = min([(m.get("timestamp") or now * 1000) / 1000.0 for m in clist], default=now)
            last_ts = max([(m.get("timestamp") or now * 1000) / 1000.0 for m in clist], default=now)
            if version >= 5:
                # A phone clock can run ahead of this one. A synced row dated in
                # the future would sort after the next web message.
                first_ts, last_ts = min(first_ts, now), min(last_ts, now)
            # A5 plan phase: resolve + read (deduped) + size every attachment
            # BEFORE the first INSERT, so the quota charge covers the real
            # output of this conversation and the write phase cannot fail on
            # an unreadable member after rows exist.
            cdir = UPLOADS_DIR / new_cid
            mplans = []
            _conv_total = 0
            _conv_files = {}
            for m in clist:
                if sync is not None and m["id"] in sync["web"]:
                    continue   # Written on NOIR since the last sync; its row stays as it is.
                role = "user" if m.get("participant") == "USER" else "assistant"
                content = m.get("text") or ""
                # Agora fidelity transform (see _agora_fidelity).
                _u20_skip, _u20_tc, _u20_reason, _u20_extra = _agora_fidelity(m, role, version)
                if _u20_skip:
                    stats["mech_skipped"] += 1
                    continue
                if _u20_extra:
                    content = (content + "\n\n" + _u20_extra).strip() if content else _u20_extra

                # Attachment-carrying USER rows whose text is
                # a bare JSON object with a 'type' key are Agora tool-argument
                # echoes, not human turns - blank the text, keep the attach.
                if role == "user" and content.lstrip().startswith("{"):
                    try:
                        _u20b = json.loads(content)
                    except Exception:
                        _u20b = None
                    if (isinstance(_u20b, dict) and "type" in _u20b
                            and (m.get("attachmentMeta") or m.get("images"))):
                        content = ""
                items = []
                am = m.get("attachmentMeta")
                if am:
                    try:
                        items = (json.loads(am) or {}).get("items") or []
                    except Exception:
                        items = []
                img_queue = [e for e in (m.get("images") or []) if e in names]
                _mitems = []
                _full_videos = set()   # Whole videos attached on the website. Clips from the app keep their snapshots here.
                for it in items:
                    if not isinstance(it, dict):
                        continue
                    entry = it.get("cairn_entry")
                    if version >= 5 and it.get("type") == "video":
                        uri = it.get("originalUri")
                        if isinstance(uri, str) and uri.startswith("media/videos/"):
                            entry = uri
                    if version >= 5 and it.get("type") == "image":
                        ix = it.get("image_index")
                        images = m.get("images") or []
                        if type(ix) is int and 0 <= ix < len(images):
                            entry = images[ix]
                    if not entry and it.get("type") == "image" and img_queue:
                        entry = img_queue.pop(0)
                    if not entry or entry not in names:
                        continue
                    if sync is not None:
                        _esize = zf.size(entry)   # A synced chat can hold more media than fits in memory.
                    else:
                        if entry not in _entry_bytes:
                            _entry_bytes[entry] = zf.read(entry)
                        _esize = len(_entry_bytes[entry])
                    name = _safe_upload_name(str(it.get("file_name") or "file"))  # Was dir-strip-only; CR/LF/quote reached the header sink
                    # The quota budget accrues PER REFERENCE (the report's
                    # cumulative decoded-output budget) - boot hygiene recomputes
                    # user_quota as SUM(a.size) over rows, so the charge must
                    # match the row ledger, not the on-disk dedupe.
                    _conv_total += _esize
                    if entry not in _conv_files:
                        _conv_files[entry] = (entry, uuid.uuid4().hex[:8] + "_" + name, name)
                    _ent, stored, name = _conv_files[entry]
                    kind = it.get("type") or "file"
                    if kind not in ("image", "video", "file", "pdf"):
                        kind = "file"
                    if kind == "file" and _classify_attachment(name, it.get("mime_type")) == "text":
                        kind = "text"   # The model reads text attachments; Android calls every file "file".
                    if kind == "video" and it.get("full_video_ms") and it.get("image_index") is None:
                        _full_videos.add(stored)
                    _mitems.append((_ent, stored, name, it.get("mime_type"), _esize, kind))
                # .agora media
                # parity. CLI mirror chain (agora_media.py) landed 527 rows from
                # the Oct-5 export; this door landed 252. Classifier-proven: the
                # fidelity skip kills NO media rows; 204 images ride 7 gallery
                # msgs whose attachmentMeta carries no image items (img_queue
                # never drained), and 71 file items carry inline text_content
                # rather than zip entries. Drain + inline now close the gap.
                # .noir round-trips are immune: export emits images[] == the
                # cairn_entry paths, and every queue entry already attached in
                # THIS message is skipped below; .noir items carry no
                # text_content key at all.
                import mimetypes as _p37_mt  # stdlib-local; top import block untouched
                _p37_used = set(_x[0] for _x in _mitems)
                for _p37e in img_queue:
                    if _p37e in _p37_used:
                        continue
                    if sync is not None:
                        _esize = zf.size(_p37e)
                    else:
                        if _p37e not in _entry_bytes:
                            _entry_bytes[_p37e] = zf.read(_p37e)
                        _esize = len(_entry_bytes[_p37e])
                    # Charge per REFERENCE (row ledger), like the native path.
                    _conv_total += _esize
                    if _p37e not in _conv_files:
                        _p37n = _safe_upload_name(_p37e.rsplit("/", 1)[-1])
                        _conv_files[_p37e] = (_p37e, uuid.uuid4().hex[:8] + "_" + _p37n, _p37n)
                    _ent, stored, name = _conv_files[_p37e]
                    _mitems.append((_ent, stored, name,
                                    _p37_mt.guess_type(name)[0] or "application/octet-stream",
                                    _esize, "image"))
                for _p37i, _p37it in enumerate(items):
                    if not isinstance(_p37it, dict) or _p37it.get("type") != "file":
                        continue
                    if _p37it.get("cairn_entry") in names:
                        continue  # native .noir ref already attached by the items path; inline is fallback, never a duplicate
                    _p37t = _p37it.get("text_content")
                    if not isinstance(_p37t, str) or not _p37t:
                        continue
                    _p37b = _p37t.encode("utf-8")
                    _p37n = _safe_upload_name(str(
                        _p37it.get("file_name")
                        or ("attachment_%s.txt" % str(m.get("id") or "file")[:8])))
                    _p37k = "inline:%s:%d" % (m.get("id"), _p37i)
                    _entry_bytes[_p37k] = _p37b
                    _conv_total += len(_p37b)
                    _conv_files[_p37k] = (_p37k, uuid.uuid4().hex[:8] + "_" + _p37n, _p37n)
                    _ent, stored, name = _conv_files[_p37k]
                    _p37m = _p37it.get("mime_type") or _p37_mt.guess_type(_p37n)[0] or "application/octet-stream"
                    if _p37m == "image/svg+xml":
                        _p37m = "application/octet-stream"  # mirror cairn upload downgrade
                    _mitems.append((_ent, stored, name, _p37m, len(_p37b), "text"))
                mplans.append((role, content, m, _mitems, _u20_tc, _u20_reason, _full_videos))
            latest_ts = now
            if sync is None:
                _quota_reserve(_db, username, _conv_total)   # rides the single archive txn
            else:
                # The upload quota is for web uploads. A backed-up chat has no size limit.
                sync_sources = [_mobile_source(zf, _entry_bytes, plan) for plan in mplans]
                sync_keep, kept_ts, web_ts, retired_files = _mobile_trim_projection(
                    _db, username, sync, sync_state, sync_sources)
                mplans = mplans[sync_keep:]
                first_ts = max(first_ts, kept_ts)
                if web_ts is not None:
                    latest_ts = min(now, web_ts)
                    if mplans and latest_ts < first_ts:
                        raise _MobileSyncError(412, "The message times conflict. Both copies were kept.")
            if sync is None or sync["base"] is None:
                _db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)",
                            (new_cid, title, first_ts, last_ts, username))
            else:
                _db.execute("UPDATE conversations SET title=?, updated_at=? WHERE id=? AND user_id=?",
                            (title, last_ts, new_cid, username))
            previous_ts = first_ts
            for (role, content, m, _mitems, _u20_tc, _u20_reason, _full_videos) in mplans:
                att_list = []
                for (_ent, stored, name, mime, size, kind) in _mitems:
                    if stored not in [a["stored_name"] for a in att_list]:
                        if not cdir.exists():
                            cdir.mkdir(parents=True, exist_ok=True)
                        fp = cdir / stored
                        _written.append(fp)
                        if _ent in _entry_bytes:
                            fp.write_bytes(_entry_bytes[_ent])
                        else:
                            zf.extract(_ent, fp)
                        _p1i_owner_only_file(fp)
                    att_id = str(uuid.uuid4())
                    _db.execute("INSERT INTO attachments (id, conv_id, name, stored_name, mime, size, source, kind, ts, user_id) VALUES (?,?,?,?,?,?,?,?,?,?)",
                               (att_id, new_cid, name, stored, mime, size, "file" if sync is None else "sync",
                                kind, now, username))
                    att_list.append({"id": att_id, "name": name, "stored_name": stored,
                                     "mime": mime, "size": size, "kind": kind,
                                     **({"full_video": True} if stored in _full_videos else {})})
                    stats["attachments"] += 1
                timestamp = (m.get("timestamp") or now * 1000) / 1000.0
                if version >= 5:
                    # A later edit can have a newer timestamp than its child.
                    # Keep the selected ancestry order in NOIR's linear transcript.
                    timestamp = min(max(timestamp, previous_ts), latest_ts)
                    previous_ts = timestamp
                _db.execute("INSERT INTO messages (id, conv_id, role, content, tool_calls, ts, attachments, reasoning, stopped) VALUES (?,?,?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()), new_cid, role,
                            content or ("(attachment)" if _mitems else ""),
                            _u20_tc,
                            timestamp,
                            json.dumps(att_list) if att_list else None,
                            _u20_reason,
                            1 if m.get("status") == "STOPPED" else 0))
                stats["messages"] += 1
            for k2 in comp_list:
                if str(k2.get("conv_id") or "") == cid:
                    _db.execute("INSERT INTO compactions (id, conv_id, summary, msg_count, ts) VALUES (?,?,?,?,?)",
                               (str(uuid.uuid4()), new_cid, str(k2.get("summary") or ""),
                                int(k2.get("msg_count") or 0), float(k2.get("ts") or now)))
            stats["conversations"] += 1
        if sync is not None:
            _mobile_finalize_archive(_db, sync, sync_sources)
        if version < 5:
            _p40_run_order_fix(_db, stats, before_import_rowid)  # Legacy archives sort by timestamp.
        _db.commit()   # ONE publish - all conversations or none
    except BaseException:
        try:
            _db.rollback()
        except sqlite3.Error:
            pass
        for _fp in _written:
            try:
                _fp.unlink(missing_ok=True)
            except OSError:
                pass
        raise
    finally:
        _db.close()
    for retired in retired_files:
        try:
            retired.unlink(missing_ok=True)
        except OSError:
            log.warning("Could not clean a retired mobile sync file")
    restored = False
    _changed_keys = []
    _identity_written = False
    if restore_identity and version < 5:
        # The identity layer (memory files + system
        # prompt) shapes EVERY future turn of the owner's agent, and the
        # .noir importer's entire purpose is ingesting FOREIGN archives.
        # Writing identity now takes its OWN explicit flag (UI: separate
        # FULL TRUST checkbox + confirm), decoupled from settings restore.
        # Memory files - R7a namespace-aware restore (identity writes stay
        # behind the handler's full-trust identity checkbox). New archives
        # carry memories/memory_db/<namespace>/<name>.md; pre-R7a archives are
        # flat and land in the DAEMON OWNER's namespace (they came from the
        # one global pool only the owner could ever write). Unsafe namespaces
        # and names are refused LOUD.
        _r7_refused = 0
        try:
            about = json.loads(zf.read("memories/memory_db/memory_meta.json"))
        except (KeyError, ValueError):
            about = None
        for n3 in zf.namelist():
            if n3.startswith("memories/memory_db/") and n3.endswith(".md"):
                rel = n3[len("memories/memory_db/"):]
                seg = rel.split("/")
                if len(seg) == 2:
                    ns, mname = seg
                elif len(seg) == 1:
                    ns, mname = DAEMON_OWNER, seg[0]
                else:
                    _r7_refused += 1
                    log.warning("import: refused memory entry %s (path depth)", n3)
                    continue
                p = _memory_file_path(mname, ns)
                if p is None:
                    _r7_refused += 1
                    log.warning("import: refused memory entry %s (unsafe namespace or name)", n3)
                    continue
                # Declared size first (never inflate an oversized
                # member), and the per-principal TOTAL ceiling this
                # write site was missing.
                try:
                    if zf.getinfo(n3).file_size > MEMORY_FILE_CAP:
                        _r7_refused += 1
                        log.warning("import: refused memory entry %s (declared size over cap)", n3)
                        continue
                except KeyError:
                    _r7_refused += 1
                    continue
                data = zf.read(n3)
                if len(data) > MEMORY_FILE_CAP:
                    _r7_refused += 1
                    log.warning("import: refused memory entry %s (%d bytes over cap)", n3, len(data))
                    continue
                if _store_total_bytes(p.parent, exclude=p.name) + len(data) > MEMORY_TOTAL_CAP:
                    _r7_refused += 1
                    log.warning("import: refused memory entry %s (namespace would exceed the %d-byte total ceiling)", n3, MEMORY_TOTAL_CAP)
                    continue
                with _MEMORY_LOCK:
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.parent.chmod(0o700)
                    _write_whole(p, data)
                    said = about.get(rel) if isinstance(about, dict) else None
                    if isinstance(said, str) and said.strip():
                        _mem_meta_write(p.parent, {**_mem_meta_read(p.parent), mname: said.strip()[:DESC_MAX]})
                _identity_written = True
        if _r7_refused:
            log.warning("import: %d memory entr(y/ies) refused - see warnings above", _r7_refused)
        reload_identity()
        if "system_prompts.json" in names:
            try:
                sps = json.loads(zf.read("system_prompts.json"))
                if isinstance(sps, list) and sps:
                    # Fix: honor the archive's OWN active pointer. In a real
                    # export sps[0] is the OLDER library entry (this box's sps[0]
                    # was the agent v1.1 while the active prompt was Mara1.2) — the
                    # old code woke the wrong instance.
                    _pick21 = sps[0]
                    _aid21 = _imp21_active_id(zf)
                    if _aid21:
                        for _p21 in sps:
                            if isinstance(_p21, dict) and str(_p21.get("id") or "") == _aid21:
                                _pick21 = _p21
                                break
                    texts = [str(it.get("value")) for it in (_pick21.get("systemItems") or [])
                             if isinstance(it, dict) and it.get("type") == "CUSTOM" and it.get("value")]
                    new_sp = _noir_names("\n\n".join(texts))
                    if new_sp:
                        if SYSTEM_PROMPT_PATH.exists():
                            bak = SYSTEM_PROMPT_PATH.with_name("system_prompt.md.bak-s4f7-import-" + time.strftime("%Y%m%d-%H%M%S", time.gmtime()))
                            bak.write_bytes(SYSTEM_PROMPT_PATH.read_bytes())
                        tmp2 = SYSTEM_PROMPT_PATH.with_suffix(".tmp")
                        tmp2.write_text(new_sp)
                        os.replace(tmp2, SYSTEM_PROMPT_PATH)
                        reload_identity()
                        restored = True
                        _identity_written = True
            except Exception:
                log.exception("import: system prompt restore failed")
    if restore:
        # Settings restore keeps its own flag (safe keys only -
        # _NOIR_SAFE_SETTINGS). No longer coupled to identity writes.
        if "settings.json" in names:
            try:
                s2 = json.loads(zf.read("settings.json"))
                if isinstance(s2, dict):
                    for k3, v2 in s2.items():
                        if str(k3).startswith(EXPORT_SECRET_PREFIXES) or str(k3) in EXPORT_SECRET_NAMES:
                            continue
                        # Positive allowlist. The old
                        # rule - "everything not secret-prefixed" - let an
                        # imported archive rewrite v1_token or repoint
                        # model_custom. Restore may touch known-safe keys only.
                        if str(k3) not in _NOIR_SAFE_SETTINGS:
                            continue
                        v2 = v2 if isinstance(v2, str) else json.dumps(v2)
                        set_setting(str(k3), _noir_names(v2) if k3 in _NOIR_NAMED_SETTINGS else v2, username)
                        _changed_keys.append(str(k3))
                    restored = True
            except Exception:
                log.exception("import: settings restore failed")
    if _changed_keys:
        # An import that DID move settings
        # leaves a named trail - every key, at WARN, and in the response.
        log.warning("cairn import by %s CHANGED SETTINGS KEYS: %s",
                    username, ", ".join(sorted(_changed_keys)))
    stats["settings_keys_changed"] = sorted(_changed_keys)
    stats["identity_restored"] = _identity_written
    # Perfect-mirror extras behind the SAME gates (handler 403s
    # any of these flags for non-principals). Order: identity -> settings
    # translation -> secrets.
    if restore_identity:
        _imp21_identity_extras(zf, username, stats)
    if restore:
        _imp21_settings_translate(zf, username, stats)
    if import_secrets and version < 5:
        _imp21_secrets(zf, username, stats)
    return stats, restored

def _import_chatgpt(convs, username):
    """Import ChatGPT-export conversations (mapping tree flattened root->leaf)."""
    stats = {"conversations": 0, "messages": 0, "attachments": 0}
    now = time.time()
    _plan = []
    for conv in convs:
        if not isinstance(conv, dict) or "mapping" not in conv:
            continue
        mapping = conv.get("mapping") if isinstance(conv.get("mapping"), dict) else {}
        path = []
        seen = set()
        nid = conv.get("current_node")
        while nid and nid in mapping and nid not in seen:
            seen.add(nid)
            node = mapping[nid]
            if not isinstance(node, dict):
                break
            path.append(node)
            nid = node.get("parent")
        path.reverse()
        rows = []
        thinking, ts = [], None     # a thought is a message of its own there and belongs to the answer after it
        only_thought = lambda: rows.append(("assistant", "[import note: this answer has only its thinking in the export]", "\n\n".join(thinking), ts, 1))
        for node in path:
            msg = node.get("message")
            if not isinstance(msg, dict):
                continue
            role = (msg.get("author") or {}).get("role") or ""
            if role not in ("user", "assistant"):
                continue
            # Three crashes lived in these six lines. (1) a string
            # content fell through to content_obj.get below; (2) multimodal
            # parts are dicts with NO "text" key (image_asset_pointer...), so
            # the join saw None and raised TypeError - any ChatGPT export with
            # one image in it died as a 500 "import failed"; (3) a non-string
            # "content"/"thoughts" value reached the sqlite bind. Text-bearing
            # parts are kept, everything else is skipped, nothing raises.
            content_obj = msg.get("content") or {}
            if isinstance(content_obj, str):
                text = content_obj
                content_obj = {}
            elif not isinstance(content_obj, dict):
                text = ""
                content_obj = {}
            else:
                parts = content_obj.get("parts")
                texts = []
                for p in (parts if isinstance(parts, list) else []):
                    if isinstance(p, str):
                        texts.append(p)
                    elif isinstance(p, dict) and isinstance(p.get("text"), str):
                        texts.append(p["text"])
                _ct = content_obj.get("text")
                text = (_ct if isinstance(_ct, str) and _ct else "".join(texts)) or ""
            pictures = sum(isinstance(p, dict) and "asset_pointer" in str(p) for p in content_obj.get("parts") or []) if isinstance(content_obj.get("parts"), list) else 0
            if pictures:
                text = (text + "\n\n[import note: %d picture(s) or file(s) not included]" % pictures).strip()
                stats["attachments"] += pictures
            _th = content_obj.get("thoughts")
            thoughts = [str(t.get("content") or t.get("summary") or "")
                        for t in (_th if isinstance(_th, list) else []) if isinstance(t, dict)]
            _rc = content_obj.get("content") if content_obj.get("content_type") != "reasoning_recap" else None   # "Thought for 5 s"
            reasoning = (_rc if isinstance(_rc, str) and _rc else None) or ("".join(thoughts) if any(thoughts) else None)
            md = msg.get("metadata") if isinstance(msg.get("metadata"), dict) else {}
            before = ts
            try:
                ts = float(msg.get("create_time") or before or conv.get("create_time") or now)
            except (TypeError, ValueError):
                ts = before or now   # Junk timestamps degrade, not a 500
            if before is not None and ts <= before:      # chats are read by time, and this order is the right one
                ts = before + 0.001
            if role == "user" and thinking:
                only_thought()
                thinking = []
            if reasoning:
                thinking.append(reasoning)
            if not text.strip():
                continue
            stopped = 1 if md.get("is_complete") is False else 0
            rows.append((role, text, "\n\n".join(thinking) or None, ts, stopped))
            thinking = []
        if thinking:
            only_thought()
        if not rows:
            continue
        title = str(conv.get("title") or rows[0][1][:50] or "Imported conversation")[:200]
        _plan.append((title, rows))
    # ONE transaction for the whole archive (the .noir door already
    # works this way, A5/V10). The old per-conversation commit meant a crash
    # on conversation #40 left #1-39 imported behind a 500 - and the natural
    # retry duplicated them.
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        for title, rows in _plan:
            new_cid = str(uuid.uuid4())
            db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)",
                       (new_cid, title, rows[0][3], rows[-1][3], username))
            for role, text, reasoning, ts, stopped in rows:
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts, reasoning, stopped) VALUES (?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()), new_cid, role, text, ts, reasoning, stopped))
                stats["messages"] += 1
            stats["conversations"] += 1
    return stats

def _import_claude(convs, username):
    """Import Claude-export conversations (chat_messages; attachments are
    metadata-only in Claude exports - a note is appended so nothing vanishes silently)."""
    stats = {"conversations": 0, "messages": 0, "attachments": 0}
    now = time.time()
    _plan = []
    for conv in convs:
        if not isinstance(conv, dict) or "chat_messages" not in conv:
            continue
        raw_msgs = [m for m in (conv.get("chat_messages") or []) if isinstance(m, dict)]
        raw_msgs.sort(key=lambda m: str(m.get("created_at") or ""))
        rows = []
        for m in raw_msgs:
            sender = str(m.get("sender") or "").lower()
            if sender == "human":   # what Claude's exports call the user
                sender = "user"
            if sender not in ("user", "assistant"):
                continue
            # Same type discipline as the ChatGPT door - a non-list
            # "content" or a non-string "text" must not reach iteration/sqlite.
            _cl = m.get("content") if isinstance(m.get("content"), list) else []
            text = m.get("text") if isinstance(m.get("text"), str) else ""
            if not text:
                text = "".join(str(c.get("text")) for c in _cl if isinstance(c, dict) and c.get("text"))
            thinking = "".join(str(c.get("thinking")) for c in _cl if isinstance(c, dict) and c.get("thinking")) or None
            anames = [str(a.get("file_name") or "") for a in (m.get("attachments") or []) if isinstance(a, dict) and a.get("file_name")]
            anames += [str(f.get("file_name") or "") for f in (m.get("files") or []) if isinstance(f, dict) and f.get("file_name")]
            anames = [x for x in anames if x]
            if anames:
                text = (text + "\n\n[import note: attachments not included in source export: " + ", ".join(anames[:8]) + "]").strip()
                stats["attachments"] += len(anames)
            ts = now
            ca = str(m.get("created_at") or "")
            if ca:
                try:
                    ts = datetime.fromisoformat(ca.replace("Z", "+00:00")).timestamp()
                except Exception:
                    ts = now
            if rows and ts <= rows[-1][3]:       # chats are read by time, and this order is the right one
                ts = rows[-1][3] + 0.001
            if text.strip() or thinking:
                rows.append((sender, text or "[import note: this answer has only its thinking in the export]", thinking, ts))
        if not rows:
            continue
        title = str(conv.get("name") or conv.get("summary") or "Imported conversation")[:200]
        _plan.append((title, rows))
    # One transaction for the whole archive (see _import_chatgpt).
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        for title, rows in _plan:
            new_cid = str(uuid.uuid4())
            db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)",
                       (new_cid, title, rows[0][3], rows[-1][3], username))
            for role, text, reasoning, ts in rows:
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts, reasoning, stopped) VALUES (?,?,?,?,?,?,?)",
                           (str(uuid.uuid4()), new_cid, role, text, ts, reasoning, 0))
                stats["messages"] += 1
            stats["conversations"] += 1
    return stats
