# Tools for tasks and skills. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# U46 (PATCH63, K80 blanket parity greenlight 2026-10-09): agents can manage
# their OWN scheduled tasks. Agora ships create_task / list_tasks / delete_task
# in its AutomationToolProvider; NOIR had the F18 UI + REST but the agent
# could only reach them by curling itself. Same discipline as U45: the proven
# F18 validation now lives in PURE CORES below (identical codes and messages —
# REST handlers became thin adapters), and three agent tools ride those cores.
# The fence is F18's own admin/owner-active rule, mirrored from _f18_guard via
# the registry; share principals never receive these names (grants predate
# them) and would fail the role gate anyway. list_tasks carries tz_display +
# now_local so a cron written by the agent lands in the owner's wall clock.
def _u46_list_core(u):
    """Pure core (U46): exact _f18_api_get body, payload instead of h._json.
    u is the user dict _f18_guard already approved (REST) or the registry
    row the task-tool gate approved (agent) — one validation source, no drift."""
    with sqlite3.connect(DB_PATH) as db:
        db.row_factory = sqlite3.Row
        _f18_ensure_tasks(db)
        rows = db.execute("SELECT * FROM tasks WHERE owner=? ORDER BY created_at",
                          (u["username"],)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["last_result"] = (d["last_result"] or "")[:200]
        d.pop("lease_token", None)
        with _f18_inflight_lock:
            d["running"] = d["id"] in _f18_inflight
        d["model"] = (_task_saved_refs("[%s]" % d["model"]) or [None])[0] if d["model"] else None
        d["next_run"] = _task_next_run(d)
        d["ha"] = _ha_options(d)
        d["backups"] = None if d["backups"] is None else _task_saved_refs(d["backups"])
        out.append(d)
    zn = (get_setting("timezone", "", u["username"]) or "").strip()
    z = _f18_zone(u["username"])
    nowl = _f18_dt.now(z) if z else _f18_dt.now()
    tz_disp = ((zn + " (" + nowl.strftime("%Z") + ")") if z
               else "system-local (" + (time.strftime("%Z") or "?") + ")")
    return 200, {"tasks": out, "ha": _ha_on(), "tz": zn, "tz_display": tz_disp, "zone": zn or _server_zone_name(),
                 "backups": _task_saved_refs(get_setting("task_backups", "", u["username"])),
                 "providers": [{"id": p[0], "name": p[1]} for p in MODEL_PROVIDERS],
                 "now_local": nowl.strftime("%Y-%m-%d %H:%M %Z").strip()}
def _u46_post_core(u, body):
    """Pure core (U46): exact _f18_api_post validations + writes, in the
    original order, returning (code, payload) instead of answering HTTP."""
    name = str(body.get("name") or "").strip()[:60]
    cron = str(body.get("cron") or "").strip()
    prompt = str(body.get("prompt") or "").strip()
    tid = str(body.get("id") or "").strip()
    enabled = 1 if body.get("enabled", 1) in (1, True, "1", "on", "true") else 0
    dm = str(body.get("dst_missing") or "").strip().lower() or None   # V16
    dr = str(body.get("dst_repeat") or "").strip().lower() or None    # V16
    if dm is not None and dm not in ("skip", "move"):
        return 400, {"error": "dst_missing must be 'skip' or 'move'"}
    if dr is not None and dr not in ("first", "second", "both"):
        return 400, {"error": "dst_repeat must be 'first', 'second' or 'both'"}
    if not name:
        return 400, {"error": "name required (1-60 chars)"}
    try:
        more = _task_fields(body)
    except ValueError as err:
        return 400, {"error": str(err)}
    if more.get("run_at"):
        cron = ""
    elif not cron and body.get("manual") is True:      # runs only when someone starts it
        enabled = 0
    elif _f18_cron_parse(cron) is None:
        return 400, {"error": "cron must be 5 space-separated fields "
                                "(minute hour day-of-month month day-of-week); "
                                "numbers, ranges, comma lists, and */n steps only"}
    if not prompt or len(prompt) > TASK_PROMPT_MAX:
        return 400, {"error": "prompt required (1-%d chars)" % TASK_PROMPT_MAX}
    new_id = str(body.get("new_id") or "").strip()     # the app names its own tasks, so sending one twice adds it once
    if new_id and not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", new_id):
        return 400, {"error": "invalid task id"}
    with sqlite3.connect(DB_PATH) as db:
        _f18_ensure_tasks(db)
        if new_id:
            there = db.execute("SELECT owner FROM tasks WHERE id=?", (new_id,)).fetchone()
            if there and there[0] != u["username"]:
                return 400, {"error": "invalid task id"}
            tid = new_id if there else ""
        if tid:
            row = db.execute("SELECT id, dst_missing, dst_repeat, updated_at, run_at, model, backups FROM tasks WHERE id=? AND owner=?",
                             (tid, u["username"],)).fetchone()
            if row is None:
                return 404, {"error": "task not found"}
            if "base" in body and body["base"] != row[3]:
                return 409, {"error": "this task was changed somewhere else in the meantime"}
            if more.get("run_at") and more["run_at"] != row[4]:
                more["last_fire_utc"] = None    # a new time: it may run again
            dm = dm if dm is not None else (row[1] or "skip")     # V16: absent key = keep existing
            dr = dr if dr is not None else (row[2] or "first")    # V16
        ask = _task_cloud_question(u, body, {"model": row[5], "backups": row[6], **more} if tid else more)
        if ask:
            return ask
        if not tid:
            n = db.execute("SELECT COUNT(*) FROM tasks WHERE owner=?",
                           (u["username"],)).fetchone()[0]
            if n >= F18_MAX_TASKS:
                return 400, {"error": "task cap is %d" % F18_MAX_TASKS}
            tid = new_id or str(uuid.uuid4())
            db.execute("INSERT INTO tasks (id, owner, name, cron, prompt, enabled, created_at, dst_missing, dst_repeat) VALUES (?,?,?,?,?,?,?,?,?)",
                       (tid, u["username"], name, cron, prompt, enabled, time.time(),
                        dm or "skip", dr or "first"))  # V16 defaults = old implicit behavior
        else:
            db.execute("UPDATE tasks SET name=?, cron=?, prompt=?, enabled=?, dst_missing=?, dst_repeat=? WHERE id=? AND owner=?",
                       (name, cron, prompt, enabled, dm, dr, tid, u["username"]))  # P1-F/N2: match the delete path
        more["updated_at"] = time.time()
        db.execute("UPDATE tasks SET %s WHERE id=? AND owner=?" % ", ".join(k + "=?" for k in more),   # our own names
                   (*more.values(), tid, u["username"]))
        db.commit()
    log_event(u["username"], "task.save", task_id=tid, name=name, cron=cron)
    return 200, {"ok": True, "id": tid, "updated_at": more["updated_at"]}
def _task_fields(body):
    """The columns that the app and the website share. A field that is not sent stays as it is."""
    out = {}
    if "run_at" in body:
        at = body["run_at"]
        if at is not None and (type(at) not in (int, float) or not 0 < at < 1e11):
            raise ValueError("run_at must be a time in seconds")
        out["run_at"] = float(at) if at else None
        if at:
            out["cron"] = ""
    if "model" in body:
        out["model"] = json.dumps(_task_refs([body["model"]])[0]) if body["model"] else None
    if "backups" in body:
        out["backups"] = None if body["backups"] is None else json.dumps(_task_refs(body["backups"]))
    if "runs_on" in body:
        if body["runs_on"] not in TASK_RUNS_ON:
            raise ValueError("runs_on must be server, phone or server_phone")
        out["runs_on"] = body["runs_on"]
    if "ha" in body:
        out["ha"] = _ha_check_options(body["ha"])
    if "device" in body:
        out["device"] = " ".join(str(body["device"] or "").split())[:60] or None
    if "wait_minutes" in body:
        if type(body["wait_minutes"]) is not int or not 1 <= body["wait_minutes"] <= 720:
            raise ValueError("wait_minutes must be between 1 and 720")
        out["wait_minutes"] = body["wait_minutes"]
    return out
def _task_cloud_question(u, body, task):
    """Asks once per account before a cloud model may take over from a local one."""
    if get_setting("task_cloud_backups", "", u["username"]) == "1":
        return None
    if not _task_leaves_home({"owner": u["username"], **task}):
        return None
    if body.get("cloud_ok") is True:
        with sqlite3.connect(DB_PATH) as db:
            db.execute("INSERT OR REPLACE INTO settings (username, key, value) VALUES (?,'task_cloud_backups','1')",
                       (u["username"],))
        return None
    return 409, {"error": "The usual model runs locally and a backup runs in the cloud. If the backup takes over, the task"
                          " and everything it has read so far is sent to that provider.", "confirm": "cloud_ok"}
def _task_defaults_core(u, body):
    """The backups for every task that has none of its own."""
    try:
        refs = _task_refs(body.get("backups"))
    except (ValueError, TypeError) as err:
        return 400, {"error": str(err)}
    ask = _task_cloud_question(u, body, {"backups": json.dumps(refs)})
    if ask:
        return ask
    set_setting("task_backups", json.dumps(refs), u["username"])
    return 200, {"ok": True}
def _task_run_now(u, tid, ha_test=False):
    """Runs a task once, outside its schedule."""
    cols = "id, owner, name, prompt, conv_id, model, backups, runs_on, run_at"
    with sqlite3.connect(DB_PATH) as db:
        _f18_ensure_tasks(db)
        row = db.execute("SELECT %s FROM tasks WHERE id=? AND owner=?" % cols, (str(tid or ""), u["username"])).fetchone()
    if row is None:
        return 404, {"error": "task not found"}
    t = dict(zip(cols.split(", "), row), ha_test=ha_test)
    if t["runs_on"] == "phone":
        return 409, {"error": "this task runs only on the phone"}
    with _f18_inflight_lock:
        if t["id"] in _f18_inflight:
            return 409, {"error": "this task is already running"}
        _f18_inflight[t["id"]] = True
    stamp = _f18_local(_f18_dt.now(_f18_ti.utc), u["username"]).strftime("%Y-%m-%dT%H:%M")
    threading.Thread(target=_f18_worker, args=(t, stamp, None, None), daemon=True).start()
    return 200, {"ok": True}
def _task_run_core(u, action, body):
    """The app asks before it runs a shared task (claim) and says how it went (finish)."""
    tid, due, device = str(body.get("id") or ""), body.get("due"), " ".join(str(body.get("device") or "").split())[:60]
    if type(due) not in (int, float) or due % 60 or not device or device == "server":
        return 400, {"error": "a run needs a device and the minute it was due"}
    if not -300 <= time.time() - due <= 7 * 86400:
        return 400, {"error": "that minute is too long ago or still to come"}
    with sqlite3.connect(DB_PATH, timeout=30) as db:
        _f18_ensure_tasks(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute("SELECT runs_on, last_ts FROM tasks WHERE id=? AND owner=?", (tid, u["username"])).fetchone()
        if row is None:
            return 404, {"error": "task not found"}
        if row[0] == "server":
            return 409, {"error": "this task runs only on the server"}
        yours, run = _task_claim(db, tid, float(due), device)
        if action == "finish":
            yours = yours or run["by"] == device and run["state"] == "running"
            if yours:
                ok, result, model = body.get("ok") is True, str(body.get("result") or ""), str(body.get("model") or "")
                tools = body.get("tools") if type(body.get("tools")) is int else 0
                _task_finish(db, tid, float(due), device, ok, tools, result, model)
                if (row[1] or 0) <= due:
                    db.execute("UPDATE tasks SET last_ts=?, last_fire=?, last_result=?, last_model=? WHERE id=?",
                               (time.time(), _f18_local(_f18_dt.fromtimestamp(due), u["username"]).strftime("%Y-%m-%dT%H:%M"),
                                ("%s | on %s" % (result or ("ok" if ok else "failed"), device))[:F18_RESULT_CHARS],
                                model[:200] or None, tid))
                    db.execute("UPDATE tasks SET enabled=0 WHERE id=? AND run_at IS NOT NULL AND run_at<?", (tid, due + 60))
        db.commit()
    return 200, {"yours": yours, **run}
def _u46_delete_core(u, tid):
    """Pure core (U46): exact _f18_api_delete body; frees the V16 in-flight
    slot on success. Owner-fenced DELETE — same statement the REST lane uses."""
    tid = str(tid or "").strip()
    if not tid:
        return 400, {"error": "id required"}
    with sqlite3.connect(DB_PATH) as db:
        _f18_ensure_tasks(db)
        cur = db.execute("DELETE FROM tasks WHERE id=? AND owner=?", (tid, u["username"]))
        db.commit()
        if cur.rowcount == 0:
            return 404, {"error": "task not found"}
        db.execute("DELETE FROM task_runs WHERE task=?", (tid,))
        db.commit()
    with _f18_inflight_lock:
        _f18_inflight.pop(tid, None)   # V16: deleted task frees its slot
    return 200, {"ok": True}   # the task's conversation stays — history is sacred
def _u46_json(payload):
    return json.dumps(payload, separators=(",", ":"))
def _u46_err(code, payload):
    return "Error (HTTP %d): %s" % (code, (payload or {}).get("error", "failed"))
def _u46_user_gate(username):
    """Mirror of _f18_guard for principals with no HTTP request: same rules,
    same message, same direction — deny by default. Returns (u, None) or
    (None, error-string). Registry read is the same one _auth_user rides."""
    if not username:
        return None, "Error: task tools need a signed-in principal"
    try:
        u = registry_get_user(username)
    except Exception:
        return None, "Error: user registry unavailable"
    if u is None or (u["role"] or "") not in ("admin", "owner") or (u["status"] or "") != "active":
        return None, "Error (HTTP 403): scheduled tasks are admin/owner only"
    return u, None
def _u46_resolve_task(u, id_or_name):
    """delete_task takes Agora's id_or_name. Ids are exact owner-matched; a
    name must be unique among the owner's tasks or we refuse to guess."""
    tid = str(id_or_name or "").strip()
    if not tid:
        return None, "Error: id_or_name required (task id or exact name)"
    with sqlite3.connect(DB_PATH) as db:
        _f18_ensure_tasks(db)
        if db.execute("SELECT 1 FROM tasks WHERE id=? AND owner=?",
                      (tid, u["username"])).fetchone():
            return tid, None
        rows = db.execute("SELECT id FROM tasks WHERE owner=? AND name=?",
                          (u["username"], tid)).fetchall()
    if len(rows) == 1:
        return rows[0][0], None
    if len(rows) > 1:
        return None, ("Error: %d tasks share that name — delete by id "
                      "(list_tasks shows ids)" % len(rows))
    return None, "Error (HTTP 404): task not found"
def _task_named_model(text):
    """"provider/model" for a provider that NOIR knows, else a model of the usual provider."""
    provider, _, model = text.partition("/")
    if model and provider.lower() in MODEL_PROVIDER_IDS:
        return {"provider": provider.lower(), "model": model}
    return {"provider": "", "model": text}
def _u46_task_tool(name, args, username):
    """Agent tool front for the F18 task surface (Agora parity). Every failure
    returns a clean string — the turn survives, the fence stays shut."""
    u, err = _u46_user_gate(username)
    if u is None:
        return err
    args = args if isinstance(args, dict) else {}
    if name == "create_task":
        wanted = {}
        if str(args.get("model") or "").strip():
            wanted["model"] = _task_named_model(str(args["model"]).strip())
        if isinstance(args.get("backup_models"), list):
            wanted["backups"] = [_task_named_model(str(m).strip()) for m in args["backup_models"]]
        code, payload = _u46_post_core(u, {
            "name": args.get("name"), "cron": args.get("cron"),
            "prompt": args.get("prompt"), "enabled": args.get("enabled", 1), **wanted})
    elif name == "list_tasks":
        code, payload = _u46_list_core(u)
    elif name == "delete_task":
        tid, err = _u46_resolve_task(u, args.get("id_or_name"))
        if err:
            return err
        code, payload = _u46_delete_core(u, tid)
    else:
        return "Error: unknown task tool " + str(name)
    if code >= 400:
        return _u46_err(code, payload)
    return _u46_json(payload)
# U47-BEGIN (PATCH64: agent skill-file tools - Agora parity, K80 2026-10-09)
# ---------------------------------------------------------------------------
# U47: the B-15 skills plane behind the agent door. Same core discipline as
# U45/U46: every fence lives in PURE CORES (_u47_*_core) returning (code,
# payload); the REST handlers are thin adapters and the agent tool front
# rides the exact same validation (basename rules, per-file cap, R11-03
# total ceiling, selection bookkeeping, reload_identity). One set of
# fences, no REST-vs-agent drift, by construction.
# Agora semantics mirrored from SkillToolProvider.kt + SkillManager.kt
# (read 2026-10-09): create refuses existing names; patch requires a
# NON-EMPTY, UNIQUE old_string; rename refuses existing targets and a
# same-name rename is a no-op; success strings are "Created X" / "Updated X"
# / "Deleted X" / "No changes made.". NOIR deviations, owned and documented
# (not hidden): skill files carry NO separate description metadata - the
# catalog line agents see is DERIVED from each file's first content line, so
# create's "description" arg is accepted-and-noted (U46 model-param
# precedent) and edit operation "describe" explains instead of pretending.
# Errors with a REST counterpart ride _u47_err (the U46 HTTP-shaped error
# strings); Agora-only semantics get plain Agora-worded errors.
_u47_json = _u46_json
_u47_err = _u46_err
U47_READ_MAX_NAMES = 10  # NOIR context-budget habit: one read reads <= 10


def _u47_list_core(u):
    """REST GET /api/skills parity: my files + my selection. Pure given u."""
    who = u["username"]
    sel = _skills_selected(who)
    files = _skills_list(who)
    names = set(f["name"] for f in files)
    # AUDIT/B9: "selected" is a list of NAMES. With no selection file yet
    # (= everything selected) this returned the file DICTS, so the Settings
    # card's selected.indexOf(name) matched nothing and drew every box
    # unticked while every skill was in fact riding the prompt.
    sel = [f["name"] for f in files] if sel is None else [n for n in sel if n in names]
    return 200, {"files": files, "selected": sel}


def _u47_read_core(u, fname):
    """REST GET /api/skills/<name> parity: basename fence + 64000-char slice.
    An invalid name and a missing file answer alike (the fence never leaks
    which one it was), same as the handler this core came from."""
    fpath = _skill_file_path(fname, u["username"])
    if fpath is not None and fpath.exists():
        return 200, {"name": fname, "content": fpath.read_text()[:64000]}
    return 404, {"error": "not found"}


def _u47_delete_core(u, name):
    """B-15 delete: unlink, prune selection, reload. REST-identical strings."""
    who = u["username"]
    p = _skill_file_path(name, who)
    if not p:
        return 400, {"error": "invalid skill file name (basename only, must end in .md)"}
    if not p.exists():
        return 404, {"error": "not found"}
    with _SKILLS_LOCK:
        p.unlink()
    sel = _skills_selected(who)
    if sel is not None and name in sel:
        _skills_set_selected(who, [n for n in sel if n != name])
    reload_identity()
    return 200, {"ok": True, "deleted": name}


def _u47_save_core(u, name, content):
    """B-15 save (upsert): name fence, per-file cap, R11-03 total ceiling,
    0600 write, brand-new skills auto-enable, reload_identity. Every message
    and every byte of logic lifted from _handle_skills_post unchanged."""
    who = u["username"]
    p = _skill_file_path(name, who)
    if not p:
        return 400, {"error": "invalid skill file name (basename only, must end in .md)"}
    if content is None:
        return 400, {"error": "provide content (or action: delete / select)"}
    content = str(content)
    size = len(content.encode("utf-8"))
    if size > SKILL_FILE_CAP:
        return 400, {"error": "skill files are capped at %d bytes (got %d) - trim and retry" % (SKILL_FILE_CAP, size)}
    existed = p.exists()
    with _SKILLS_LOCK:
        # R11-03 (M26): per-principal total ceiling across all skills.
        if _store_total_bytes(p.parent, exclude=p.name) + size > SKILL_TOTAL_CAP:
            return 413, {"error": "skill store would exceed %d bytes total for this account - delete or trim other skills first" % SKILL_TOTAL_CAP}
        p.parent.mkdir(parents=True, exist_ok=True)
        p.parent.chmod(0o700)
        p.write_text(content)
        p.chmod(0o600)
    sel = _skills_selected(who)
    sel = [f["name"] for f in _skills_list(who)] if sel is None else sel
    if not existed:
        sel.append(name)  # a brand-new skill starts enabled
    _skills_set_selected(who, sel)
    reload_identity()
    return 200, {"ok": True, "name": name, "size": size}


def _u47_select_core(u, want):
    """B-15 select: foreign/ghost names dropped (unchanged REST rule)."""
    who = u["username"]
    allnames = set(f["name"] for f in _skills_list(who))
    if not isinstance(want, list):
        return 400, {"error": "selected must be a list of skill file names"}
    chosen = [str(x) for x in want if str(x) in allnames]  # foreign/ghost names dropped
    _skills_set_selected(who, chosen)
    reload_identity()
    return 200, {"ok": True, "selected": sorted(chosen)}


def _u47_post_core(u, body):
    """REST POST /api/skills parity. Original action order preserved exactly:
    select branch, then name fence, then delete, then content check, then
    save. The outer except is the handler's own (log + 500 string)."""
    try:
        act = str(body.get("action") or "save")
        if act == "select":
            return _u47_select_core(u, body.get("selected"))
        name = str(body.get("name") or "").strip()
        if not _skill_file_path(name, u["username"]):
            return 400, {"error": "invalid skill file name (basename only, must end in .md)"}
        if act == "delete":
            return _u47_delete_core(u, name)
        if body.get("content") is None:
            return 400, {"error": "provide content (or action: delete / select)"}
        return _u47_save_core(u, name, str(body["content"]))
    except Exception as e:
        log.exception("B-15: skills POST failed")
        return 500, {"error": "skill operation failed: %s" % e}


def _u47_user_gate(username):
    """Mirror of the REST skills fence (_need_user) for principals with no
    HTTP request: an ACTIVE registry account, and NEVER a share clone (B-15:
    share clones never get the skills plane - _skills_block_for already
    refuses them the injection). Deny by default; a registry that throws is
    a denial, not a pass. Wider than the U46 task gate on purpose: the REST
    door this mirrors was always open to every signed-in principal for their
    OWN namespace, so no privilege is gained through the agent door."""
    if not username:
        return None, "Error: skill tools need a signed-in principal"
    try:
        u = registry_get_user(username)
    except Exception:
        return None, "Error: user registry unavailable"
    if u is None or (u["status"] or "") != "active":
        return None, "Error (HTTP 403): skill tools need an active signed-in account"
    if str(u["username"]).startswith("share-"):
        return None, "Error: skill tools are not available inside share clones"
    return u, None


def _u47_desc(p):
    """NOIR's catalog line, DERIVED (no sidecar metadata): the first content
    line of the file, heading hashes off, 120 chars. Honest fallbacks beat
    invented summaries."""
    try:
        head = p.read_text(errors="replace")[:4096]
    except Exception:
        return "(unreadable)"
    for line in head.splitlines():
        t = line.strip().lstrip("#").strip()
        if t:
            return t[:120]
    return "(no description in file)"


def _u47_rename_core(u, old_name, new_name):
    """Agent-side rename (no REST counterpart - the UI never renamed skills).
    Agora rules: target must not exist (refuse, never clobber); same name is
    a no-op. NOIR adds what Agora can't: the bytes move THROUGH the save
    core so the cap/total fences always bite, and the old file's SELECTION
    STATE travels with it (a disabled skill stays disabled after rename -
    renames must not smuggle a skill into the injected context)."""
    who = u["username"]
    src = _skill_file_path(old_name, who)
    if not src or not src.exists():
        return 404, {"error": "not found"}
    dst = _skill_file_path(new_name, who)
    if not dst:
        return 400, {"error": "invalid skill file name (basename only, must end in .md)"}
    if dst.name == src.name:
        return 200, {"ok": True, "renamed": src.name, "noop": True}
    if dst.exists():
        return 409, {"error": "Target file already exists: %s" % new_name}
    try:
        content = src.read_text()
    except Exception:
        return 500, {"error": "could not read %s" % old_name}
    before = _skills_selected(who)
    was_sel = before is None or old_name in before
    code, payload = _u47_save_core(u, new_name, content)
    if code >= 400:
        return code, payload
    with _SKILLS_LOCK:
        try:
            src.unlink()
        except OSError:
            pass
    after = _skills_selected(who)
    if after is not None:
        fixed = [n for n in after if n not in (old_name, new_name)]
        if was_sel:
            fixed.append(new_name)
        _skills_set_selected(who, fixed)
    reload_identity()
    return 200, {"ok": True, "renamed": new_name}


def _u47_edit_tool(u, args, arg):
    """edit_skill_file: replace/patch/rename/describe (Agora's operation
    set). Every op requires the file to exist (Agora editFile rule) and every
    write rides _u47_save_core, so no edit path escapes a fence."""
    fname = arg("name").strip()
    code, payload = _u47_read_core(u, fname)
    if code >= 400:
        return _u47_err(code, payload)
    cur = payload["content"]
    op = arg("operation").strip().lower()
    if op == "replace":
        code, payload = _u47_save_core(u, fname, arg("content"))
        if code >= 400:
            return _u47_err(code, payload)
        return "Updated %s" % fname
    if op == "patch":
        old = arg("old_string")
        if not old:
            return "Error: patch requires a non-empty old_string."
        hits = cur.count(old)
        if hits == 0:
            return "Error: old_string not found in %s" % fname
        if hits > 1:
            return "Error: old_string matches %d times in %s; it must be unique" % (hits, fname)
        code, payload = _u47_save_core(u, fname, cur.replace(old, arg("new_string"), 1))
        if code >= 400:
            return _u47_err(code, payload)
        return "Updated %s" % fname
    if op == "rename":
        nn = arg("new_name").strip()
        if not nn:
            return "Error: rename requires a non-blank new_name."
        code, payload = _u47_rename_core(u, fname, nn)
        if code >= 400:
            return _u47_err(code, payload)
        return "No changes made." if payload.get("noop") else "Updated %s" % payload["renamed"]
    if op == "describe":
        # Schema honesty (U46 model-param precedent): NOIR stores no
        # description sidecar, so we say so instead of faking success.
        return ("note: NOIR skill files carry no separate description metadata "
                "and nothing was changed; the catalog line agents see is derived "
                "from the file's first content line - use operation patch (or "
                "replace) to edit that line itself.")
    return "Error: operation must be replace, patch, rename, or describe."


def _u47_skill_tool(name, args, username):
    """Agent tool front for the B-15 skills surface (Agora parity). Every
    failure returns a clean string - the turn survives, the fence stays shut."""
    u, err = _u47_user_gate(username)
    if u is None:
        return err
    args = args if isinstance(args, dict) else {}

    def arg(key):
        v = args.get(key)
        if v is None:
            return ""
        return v if isinstance(v, str) else str(v)

    if name == "list_skill_files":
        code, payload = _u47_list_core(u)
        if code >= 400:
            return _u47_err(code, payload)
        d = _user_skills_dir(u["username"])
        out = [{"name": f["name"], "size": f["size"],
                "description": _u47_desc(d / f["name"]) if d else ""}
               for f in payload["files"]]
        return _u47_json({"files": out})
    if name == "read_skill_file":
        ns = args.get("names")
        names = []
        if isinstance(ns, list):
            names = [str(x).strip() for x in ns
                     if x is not None and not isinstance(x, (dict, list)) and str(x).strip()]
        if not names and arg("name").strip():
            names = [arg("name").strip()]
        if not names:
            return "Error: Provide name or names."
        clipped = names[U47_READ_MAX_NAMES:]
        names = names[:U47_READ_MAX_NAMES]
        parts = []
        for fn in names:
            code, payload = _u47_read_core(u, fn)
            body = _u47_err(code, payload) if code >= 400 else payload["content"]
            parts.append("--- %s ---\n%s" % (fn, body) if len(names) > 1 else body)
        if clipped:
            parts.append("(not read this call, only first %d names honored: %s)"
                         % (U47_READ_MAX_NAMES, ", ".join(clipped)))
        return "\n\n".join(parts)
    if name == "create_skill_file":
        fname = arg("name").strip()
        if not _skill_file_path(fname, u["username"]):
            return _u47_err(400, {"error": "invalid skill file name (basename only, must end in .md)"})
        if args.get("content") is None:
            return "Error: content required."
        if _skill_file_path(fname, u["username"]).exists():
            # Agora rule: create never clobbers; use edit replace to rewrite.
            return "Error: File already exists: %s" % fname
        code, payload = _u47_save_core(u, fname, arg("content"))
        if code >= 400:
            return _u47_err(code, payload)
        out = "Created %s" % fname
        if arg("description").strip():
            out += (" (note: NOIR skill files carry no separate description "
                    "metadata; the catalog line is derived from the file's "
                    "first content line)")
        return out
    if name == "edit_skill_file":
        return _u47_edit_tool(u, args, arg)
    if name == "delete_skill_file":
        code, payload = _u47_delete_core(u, arg("name").strip())
        if code >= 400:
            return _u47_err(code, payload)
        return "Deleted %s" % payload["deleted"]
    return "Error: unknown skill tool " + str(name)
# U47-END

# U44-BEGIN  (PATCH61: conversation loops — Agora parity, K80 2026-10-08)
