# Loops and long tasks. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# Conversation LOOPS. An owner starts a loop on ONE conversation; every
# interval the daemon posts a labeled turn INTO THAT CONVERSATION and runs it
# as a real agent turn. NOT
# tasks: those are cron/minute-latched and admin/owner-managed; loops are
# epoch-interval (10s..7d), conversation-scoped, and owner-of-the-chat run
# them. The tick rides the f18-scheduler thread (one daemon thread, already
# fenced); cycles run on the worker pool — the lease fences a busy loop,
# so the pools may be shared. Claim-before-effect: the claim advances
# next_fire + cycles_done + takes the lease, so a crash cannot refire a
# cycle, and a lost result only expires the lease (the cycle stays spent —
# identical philosophy to ).
U44_MIN_INTERVAL = 10          # seconds (spec floor)
U44_MAX_INTERVAL = 604800      # seconds = 7 days (spec ceiling)
U44_MAX_CYCLES = 100           # per-loop sanity ceiling (matches the client)
U44_MAX_LOOPS = 20             # active loops per account
U44_LEASE_SECS = 1800          # one agent turn with a tool chain can be long
U44_PROMPT_CHARS = 4000        # same prompt budget as a scheduled task
import threading as _u44_threading  # block owns its import
_u44_pool = None               # armed = _f18_pool; None = serial (unit tests)
_u44_inflight = set()
_u44_inflight_lock = _u44_threading.Lock()

def _u44_ensure(db):
    """Idempotent create (every call, like _f18_ensure_tasks' first line —
    no ALTER migrations here, so no module flag is needed; IF NOT EXISTS +
    IF NOT EXISTS indexes are cheap and crash-safe)."""
    db.execute("""CREATE TABLE IF NOT EXISTS loops (
        id TEXT PRIMARY KEY, owner TEXT NOT NULL, conv_id TEXT NOT NULL,
        prompt TEXT NOT NULL DEFAULT '', interval_secs INTEGER NOT NULL,
        max_cycles INTEGER NOT NULL, cycles_done INTEGER NOT NULL DEFAULT 0,
        next_fire REAL NOT NULL, status TEXT NOT NULL DEFAULT 'active',
        created_at REAL NOT NULL, last_fire REAL, last_result TEXT,
        lease_until REAL, lease_token TEXT)""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS loops_one_active_per_conv"
               " ON loops(conv_id) WHERE status='active'")
    db.execute("CREATE INDEX IF NOT EXISTS loops_tick ON loops(status, next_fire)")
    have = {row[1] for row in db.execute("PRAGMA table_info(loops)")}
    for name, kind in (("goal", "TEXT"), ("notes", "TEXT"), ("ends", "REAL"), ("fails", "INTEGER"), ("idle", "INTEGER"), ("why", "TEXT")):
        if name not in have:
            db.execute("ALTER TABLE loops ADD COLUMN %s %s" % (name, kind))

# Long tasks -----------------------------------------------------------------
# A loop with a goal: one step follows the other until the AI says that it is done. One answer has
# an end (the output limit, a full context, a restart); a step ends there and the next one goes on
# from the notes that the AI keeps in the row, outside of the chat.
LONG_STEPS_MAX = 1000          # until the user is asked whether it should go on; without a limit it goes on until it is finished
LONG_STEPS_ALL = 1000000       # stands for "no limit" in the table
LONG_HOURS_MAX = 24 * 30
LONG_PER_ACCOUNT = 5
LONG_GOAL_CHARS = 20000
LONG_NOTES_CHARS = 12000
_LONG_RETRY = (60, 300, 900, 1800, 3600)      # after a step that failed, in seconds
_LONG_IDLE = 3                 # steps in a row without a tool and without new notes
_long_cancel = {}              # loop id -> Event of the step that runs
_long_said = {}                # loop id -> what the AI reported in the step that runs
_loop_wake = _u44_threading.Event()


def _long_end(username, conv_id, status, steps, why):
    log_event(username, "longtask.end", conv_id=conv_id, status=status, steps=steps)
    _push_long(username, conv_id, status, why)


def _long_text(L):
    """What the AI reads with every step. It is not kept in the chat."""
    left = max(0.0, (L["ends"] or 0) - time.time()) / 3600
    return ("\n\n[NOIR: This is step %d%s of a long task%s. You work alone, the user may be away. "
            "After your answer the next step starts by itself, so you do not have to finish now. "
            "A full answer or a full chat does not end the task: NOIR goes on by itself. Never stop or ask to go on because of a length, token or output limit.\n"
            "- Work on the task with your tools. Do not only announce what you will do.\n"
            "- Call long_task with status \"working\" and your notes whenever something is finished, and before a step gets long: what is done, "
            "what is left, where files are, what did not work. Older parts of this chat may be missing later; the notes are always there.\n"
            "- Call long_task with status \"done\" only when everything is finished and you have checked it. Then write the result for the user.\n"
            "- Call long_task with status \"blocked\" if only the user can help, and say what you need.\n"
            "- If you have to wait for something, call it with status \"working\" and wait_minutes.\n"
            "The task:\n%s\n\nYour notes so far:\n%s]"
            % (L["cycles_done"], "" if L["max_cycles"] >= LONG_STEPS_ALL else " of at most %d" % L["max_cycles"],
               "" if not L["ends"] else "; %d hours left" % left if left >= 2 else "; %d minutes left" % (left * 60),
               L["goal"], (L["notes"] or "").strip() or "(none yet)"))


def _long_tool(args, username, conv_id):
    """long_task: start, working, done or blocked."""
    if not username or _is_share_principal(username):
        return "Error: long tasks need a signed-in account."
    args = args if isinstance(args, dict) else {}
    status, text = str(args.get("status") or "").strip().lower(), str(args.get("notes") or "").strip()
    conv = str(conv_id or "").strip()
    if not conv:
        return "Error: a long task needs a chat."
    if status == "start":
        code, said = _long_start(username, {"conv_id": conv, "goal": args.get("goal"), "max_steps": args.get("max_steps"),
                                            "hours": args.get("hours"), "notes": text})
        return "Error: " + said["error"] if code >= 400 else \
            "Started. Now end your turn with one short sentence; the first step begins right after it."
    if status not in ("working", "done", "blocked"):
        return "Error: status must be start, working, done or blocked."
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _u44_ensure(db)
        row = db.execute("SELECT id, notes FROM loops WHERE conv_id=? AND owner=? AND status='active' AND goal IS NOT NULL",
                         (conv, username)).fetchone()
        if row is None:
            return "Error: no long task runs in this chat. Start one with status \"start\" and a goal."
        if text:
            if len(text) > LONG_NOTES_CHARS:
                return "Error: the notes are too long (%d characters, at most %d). Keep long material in a file and note its path." % (len(text), LONG_NOTES_CHARS)
            db.execute("UPDATE loops SET notes=? WHERE id=?", (text, row[0]))
    said = {"status": status, "why": text, "noted": bool(text) and text != row[1]}
    wait = args.get("wait_minutes")
    if status == "working" and isinstance(wait, (int, float)) and wait > 0:
        said["wait"] = min(float(wait), 7 * 1440) * 60
    if row[0] in _long_cancel:               # a step runs; it counts when the step ends
        before = _long_said.get(row[0]) or {}
        _long_said[row[0]] = {**said, "noted": said["noted"] or before.get("noted", False)}
    elif status != "working":                # said in a normal answer between two steps
        _long_close(row[0], status, text or "", username, conv)
    return {"working": "Noted." + (" The next step starts in %d minutes, so end your turn now." % (said["wait"] / 60) if said.get("wait") else " Go on."),
            "done": "Noted. Write the result for the user now.", "blocked": "Noted. Tell the user now what you need."}[status]


def _long_close(lid, status, why, username, conv):
    status = "done" if status == "done" else "paused"
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        got = db.execute("UPDATE loops SET status=?, why=?, next_fire=0, lease_until=NULL WHERE id=? AND status='active'",
                         (status, why[:1000], lid))
        steps = db.execute("SELECT cycles_done FROM loops WHERE id=?", (lid,)).fetchone()
    if got.rowcount:
        _long_end(username, conv, status, steps[0], why)


def _long_number(value, most):
    """0: no limit."""
    if value in (None, "", 0):
        return 0
    value = int(value)
    if not 1 <= value <= most:
        raise ValueError
    return value


def _long_start(username, body):
    """Starts a long task, or continues one that waits. Returns (http code, payload)."""
    conv, goal = str(body.get("conv_id") or "").strip(), str(body.get("goal") or "").strip()
    try:
        steps, hours = _long_number(body.get("max_steps"), LONG_STEPS_MAX), _long_number(body.get("hours"), LONG_HOURS_MAX)
    except (TypeError, ValueError, OverflowError):
        return 400, {"error": "max_steps must be between 1 and %d, and hours between 1 and %d" % (LONG_STEPS_MAX, LONG_HOURS_MAX)}
    now = time.time()
    ends = now + 3600 * hours if hours else 0
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _u44_ensure(db)
        row = db.execute("SELECT user_id FROM conversations WHERE id=?", (conv,)).fetchone()
        if row is None or row[0] != username:
            return 404, {"error": "conversation not found"}
        waits = None
        if body.get("again"):
            waits = db.execute("SELECT id FROM loops WHERE conv_id=? AND owner=? AND goal IS NOT NULL AND status='paused'"
                               " ORDER BY created_at DESC LIMIT 1", (conv, username)).fetchone()
            if waits is None:
                return 404, {"error": "no long task waits in this chat"}
        elif not goal or len(goal) > LONG_GOAL_CHARS:
            return 400, {"error": "describe the task (at most %d characters)" % LONG_GOAL_CHARS}
        if db.execute("SELECT 1 FROM loops WHERE conv_id=? AND status='active'", (conv,)).fetchone():
            return 409, {"error": "a loop or a long task runs in this chat already - stop it first"}
        if db.execute("SELECT COUNT(*) FROM loops WHERE owner=? AND status='active' AND goal IS NOT NULL", (username,)).fetchone()[0] >= LONG_PER_ACCOUNT:
            return 409, {"error": "at most %d long tasks run at the same time" % LONG_PER_ACCOUNT}
        try:
            if waits:
                lid = waits[0]
                db.execute("UPDATE loops SET status='active', next_fire=?, max_cycles=CASE WHEN ?=0 THEN %d ELSE cycles_done+? END, ends=?, fails=0, idle=0, why=NULL,"
                           " lease_until=NULL WHERE id=?" % LONG_STEPS_ALL, (now, steps, steps, ends, lid))
            else:
                lid = str(uuid.uuid4())
                db.execute("UPDATE loops SET status='stopped' WHERE conv_id=? AND goal IS NOT NULL AND status='paused'", (conv,))
                db.execute("INSERT INTO loops (id, owner, conv_id, prompt, interval_secs, max_cycles, cycles_done, next_fire, status,"
                           " created_at, goal, notes, ends, fails, idle) VALUES (?,?,?,'',?,?,0,?,'active',?,?,?,?,0,0)",
                           (lid, username, conv, U44_MIN_INTERVAL, steps or LONG_STEPS_ALL, now, now, goal, str(body.get("notes") or "")[:LONG_NOTES_CHARS], ends))
        except sqlite3.IntegrityError:
            return 409, {"error": "a loop or a long task runs in this chat already - stop it first"}
    log_event(username, "longtask.start", conv_id=conv, max_steps=steps, hours=hours)
    _loop_wake.set()
    return 200, {"ok": True, "id": lid}


def _long_after(L, ok, res):
    """What follows on a step: the next one, a pause or the end."""
    said, now = _long_said.pop(L["id"], None) or {}, time.time()
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM loops WHERE id=? AND lease_token=? AND status='active'", (L["id"], L["lease_token"])).fetchone()
        if row is None:
            return                            # stopped, or another server took over
        fails = 0 if ok else 1 if "| tools:" in (res or "") else (row["fails"] or 0) + 1
        idle = 0 if not ok or said.get("noted") or said.get("wait") or "| tools:" in (res or "") else (row["idle"] or 0) + 1
        status, why, after = "active", None, now
        if said.get("status") in ("done", "blocked"):
            status, why = "done" if said["status"] == "done" else "paused", said["why"]
        elif (res or "").startswith("conversation is gone"):
            status, why = "stopped", res
        elif not ok and "spending limit is reached" in (res or ""):
            status, why = "paused", res
        elif fails > len(_LONG_RETRY):
            status, why = "paused", "The model did not answer %d times in a row: %s" % (fails, res)
        elif idle >= _LONG_IDLE:
            status, why = "paused", "Nothing happened in the last %d steps." % idle
        elif row["cycles_done"] >= row["max_cycles"]:
            status, why = "paused", "%d steps are used up." % row["cycles_done"]
        elif row["ends"] and now >= row["ends"]:
            status, why = "paused", "The time for this task is over."
        elif not ok:
            after = now + _LONG_RETRY[fails - 1]
        else:
            after = now + said.get("wait", 0)
        db.execute("UPDATE loops SET last_fire=?, last_result=?, lease_until=NULL, status=?, why=?, next_fire=?, fails=?, idle=? WHERE id=?",
                   (now, (res or "")[:400] + ("" if ok else " [error]"), status, (why or "")[:1000] or None,
                    after if status == "active" else 0, fails, idle, L["id"]))
    if status in ("done", "paused"):
        _long_end(L["owner"], L["conv_id"], status, row["cycles_done"], why or "")
    elif after == now:
        _loop_wake.set()


def _long_run(L, live=None):
    try:
        ok, res = _u44_cycle(L, live)
    except Exception:
        log.exception("long task: a step failed")
        ok, res = False, "worker crashed"
    finally:
        _long_cancel.pop(L["id"], None)
    try:
        _long_after(L, ok, res)
    except Exception:
        log.exception("long task: a step was not recorded")     # the lease ends by itself, then it goes on
    finally:
        with _u44_inflight_lock:
            _u44_inflight.discard(L["id"])
        _loop_wake.set()


def _long_boot():
    """After a restart the step that was cut off is not waited for."""
    if _ha_on() and not _ha_active():
        return
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _u44_ensure(db)
        db.execute("UPDATE loops SET lease_until=NULL, next_fire=MIN(next_fire, ?) WHERE goal IS NOT NULL AND status='active' AND lease_until IS NOT NULL",
                   (time.time() + 20,))


def _long_working():
    """True while a long task runs that began less than a day ago."""
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            _u44_ensure(db)
            return db.execute("SELECT 1 FROM loops WHERE goal IS NOT NULL AND status='active' AND created_at>?",
                              (time.time() - _F20_JOB_AGE,)).fetchone() is not None
    except sqlite3.Error:
        return False

def _u44_record(loop_id, lease_token, ok, res, when=None):
    """Record a finished cycle. lease-token discipline: the update rides
    the claim's token, so a record that lands after the lease expired can
    never stomp a newer fire's state. A LANDED record releases the lease —
    the lease means 'a worker may still be running', not 'wait until expiry'
    (a 10-second loop must not be fenced out of its own next cycle). Auto-
    close at max_cycles OR on a terminal error ('conversation is gone' can
    never succeed on retry). 'stopped' is NEVER written (user intent beats
    a late cycle result — the whole record is dropped)."""
    close = 1 if (res or "").startswith("conversation is gone") else 0
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            _u44_ensure(db)
            db.execute(
                "UPDATE loops SET last_fire=?, last_result=?, lease_until=NULL,"
                " status=CASE WHEN status='active' AND (cycles_done>=max_cycles OR ?)"
                " THEN 'done' ELSE status END"
                " WHERE id=? AND lease_token=? AND status!='stopped'",
                (when or time.time(),
                 (res or "")[:400] + ("" if ok else " [error]"),
                 close, loop_id, lease_token))
            db.commit()
    except Exception:
        log.exception("cycle record failed (loop %s; lease expiry self-heals)", loop_id)

def _u44_cycle(L, live=None):
    """One loop cycle = a real agent turn IN THE LOOP'S CONVERSATION. Returns
    (ok, result_str). NEVER raises. Unlike _f18_task_turn the conversation
    MUST exist (a loop is bound to a chat, it never silently spawns one) and
    the turn carries blocks. Label carries the cycle number as posted, so
    history shows exactly which cycle spoke."""
    owner = L["owner"]; conv_id = L["conv_id"]
    # claim-before-fire already advanced cycles_done, so the row value at
    # run time IS the cycle number being posted (never N+1).
    cyc = max(1, int(L["cycles_done"] or 1)); mx = L["max_cycles"]
    now = time.time()
    live = live or _go_new("loop", conv_id, owner, _long_cancel.get(L["id"]) or Event(), loop=dict(L))
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            row = db.execute("SELECT id FROM conversations WHERE id=? AND user_id=?",
                             (conv_id, owner)).fetchone()
            if row is None:
                return False, "conversation is gone - loop closed"
            if L.get("goal"):
                label = "[Long task \u00b7 step %d]\n\n%s" % (cyc, L["goal"] if cyc == 1 else "Go on.")
            elif L.get("late"):
                label = "[Done in the background]\n\n" + L["prompt"]
            else:
                label = "[Loop \u00b7 cycle %d/%d]\n\n%s" % (cyc, mx, (L["prompt"] or "Continue."))
            if not live["facts"].get("put"):       # else it began before a restart
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)",
                           (str(uuid.uuid4()), conv_id, "user", label, now))
            db.row_factory = sqlite3.Row
            history = db.execute(
                "SELECT id, role, content, attachments, stopped FROM messages "
                "WHERE conv_id=? AND role IN ('user','assistant') AND compacted_at IS NULL "
                "AND length(trim(content)) > 0 ORDER BY ts, rowid",
                (conv_id,)).fetchall()
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conv_id))
            db.commit()
        live["facts"]["put"] = True
        cfg, err = model_config(owner, override=_f21_conv_override(conv_id))
        if cfg is None:
            return False, "model unavailable: " + (err or "?")
        # Same fences as a scheduled task: the cycle runs
        # at the OWNER's privilege on an ACTIVE account, or it talks to no
        # tools at all. A loop never mints power its owner lacks.
        _tu = registry_get_user(owner)
        _allow = (bool(_tu) and _tu["status"] == "active" and allow_tools_for(dict(_tu)))
        tools = effective_tool_names(owner) if _allow else frozenset()
        msgs, begins = live["messages"], live["messages"] is None
        if begins:
            msgs = build_api_messages(conv_id, history, cfg, username=owner, tool_names=tools, tools_allowed=_allow)
            live["asked"] = len(msgs)
        if begins and L.get("goal"):
            for m in reversed(msgs):
                if m.get("role") == "user":
                    if isinstance(m.get("content"), list):
                        m["content"] = m["content"] + [{"type": "text", "text": _long_text(L)}]
                    else:
                        m["content"] = str(m.get("content") or "") + _long_text(L)
                    break
        errs = []
        def _sink(ev_type, data):
            if ev_type == "error":
                errs.append(str(data)[:200])
        # Recorder: hand-built rec (never registered in _STREAMS — v1
        # loops do not live-stream, the pill polls) so the cycle persists
        # real chronology. Dispatch still takes _SSE_LOCK = correct.
        rec = live["rec"] = live["rec"] or {"content": [], "reasoning": [], "tools": [], "listeners": [],
                                            "owner": owner, "full": False, "blocks": [], "bmap": {}}
        files, usage, asked, answer = live["files"], live["usage"], live["asked"], str(uuid.uuid4())
        text, reasoning, tool_log = agent_loop(
            msgs, cfg, lambda et, da: (_sink(et, da), _p1i_dispatch(rec, (et, da))), live=live, username=owner, allow_tools=_allow, tool_names=tools,
            conv_id=conv_id, files_sink=files, usage=usage)
        blocks_json = None
        try:
            _bl = []
            for _b in (rec.get("blocks") or []):
                if _b.get("k") in ("t", "r"):
                    if _b.get("x"):
                        _bl.append(dict(_b))
                elif _b.get("k") == "x" and 0 <= _b.get("i", -1) < len(tool_log):
                    _bl.append({"k": "x", "i": _b["i"]})
            if any(_b.get("k") == "x" for _b in _bl):
                blocks_json = json.dumps(_bl)
        except Exception:
            blocks_json = None
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            if text or L.get("goal") and tool_log:
                db.execute(
                    "INSERT INTO messages (id, conv_id, role, content, reasoning,"
                    " tool_calls, blocks, stopped, ts, attachments, usage)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (answer, conv_id, "assistant", text or "(This step ended without a text.)", reasoning or None,
                     json.dumps(tool_log) if tool_log else None, blocks_json,
                     0, time.time(), json.dumps(files) if files else None,
                     json.dumps(usage) if usage else None))
                if tool_log:
                    _steps_save(db, answer, conv_id, owner, cfg, msgs[asked:])
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (time.time(), conv_id))
            db.commit()
        if not text and not (L.get("goal") and tool_log):
            return False, ("model error: " + errs[0]) if errs else "empty reply"
        res = "ok | " + str(messages_token_count(msgs)) + " tok"
        if errs:
            res += " | model error: " + errs[0]
        if tool_log:
            res += " | tools: " + ",".join((x.get("name") or "?") for x in tool_log)[:120]
        return True, res[:400]
    except SpendingLimit as e:
        return False, str(e)
    except Exception as e:
        log.exception("loop cycle failed")
        # A step that did something before it failed was not for nothing.
        return False, "crashed: " + type(e).__name__ + ": " + str(e)[:180] + (" | tools: yes" if L.get("goal") and live and live["tools"] else "")
    finally:
        _go_gone(live)

def _u44_run(L, live=None):
    """One cycle of a loop, with its place in the list of running ones."""
    try:
        ok, res = _u44_cycle(L, live)
    except Exception:
        log.exception("cycle worker failed")
        ok, res = False, "worker crashed"
    finally:
        with _u44_inflight_lock:
            _u44_inflight.discard(L["id"])
    _u44_record(L["id"], L["lease_token"], ok, res)


def _u44_tick(now=None):
    """Fire due loop cycles (claim before effect). Returns fired descriptors
    ('pending' = handed to the pool). Every active loop with cycles left is
    claimed at most once per instant; the lease holds while a cycle runs."""
    now_e = time.time() if now is None else float(now)
    due = []
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _u44_ensure(db)
        cols = ("id", "owner", "name", "conv_id", "prompt", "interval_secs",
                "max_cycles", "cycles_done", "next_fire", "status", "created_at", "goal", "notes", "ends")
        rows = [dict(zip(cols, r)) for r in db.execute(
            "SELECT id, owner, '', conv_id, prompt, interval_secs, max_cycles,"
            " cycles_done, next_fire, status, created_at, goal, notes, ends FROM loops"
            " WHERE status='active' AND next_fire<=? ORDER BY next_fire LIMIT 16",
            (now_e,)).fetchall()]
        for L in rows:
            if L["goal"] and (L["conv_id"] in _CANCEL_EVENTS or _f20_wants.is_set() and L["created_at"] <= now_e - _F20_JOB_AGE):
                continue       # the user talks to the AI in this chat, or an update waits for the gap between two steps
            if L["goal"] and L["cycles_done"] >= L["max_cycles"]:
                _long_close(L["id"], "paused", "%d steps are used up." % L["cycles_done"], L["owner"], L["conv_id"])
                continue
            if L["cycles_done"] >= L["max_cycles"]:
                # closed bookkeeping (a crash between record and close must
                # not strand a 'done' loop as 'active')
                db.execute("UPDATE loops SET status='done',"
                           " next_fire=0, lease_until=NULL WHERE id=? AND status='active'",
                           (L["id"],))
                db.commit()
                continue
            with _u44_inflight_lock:
                if L["id"] in _u44_inflight:
                    continue   # a live cycle of THIS loop suppresses refire
            _tou = registry_get_user(L["owner"])
            if not _tou or _tou["status"] != "active":
                continue       # A non-active account's agent stops talking
            token = str(uuid.uuid4())
            iv = max(int(L["interval_secs"] or U44_MIN_INTERVAL), U44_MIN_INTERVAL)
            cur = db.execute(
                "UPDATE loops SET next_fire=?, lease_until=?, lease_token=?,"
                " cycles_done=cycles_done+1"
                " WHERE id=? AND status='active' AND next_fire<=?"
                " AND cycles_done<max_cycles"
                " AND (lease_until IS NULL OR lease_until<=?)",
                (now_e + iv, now_e + U44_LEASE_SECS, token,
                 L["id"], now_e, now_e))
            db.commit()
            if cur.rowcount != 1:
                continue
            L["cycles_done"] += 1
            L["lease_token"] = token
            due.append(L)
    fired = []
    for L in due:
        if L["goal"]:
            with _u44_inflight_lock:
                if L["id"] in _u44_inflight:
                    continue
                _u44_inflight.add(L["id"])
            _long_cancel[L["id"]] = _u44_threading.Event()
            _long_said.pop(L["id"], None)
            if _u44_pool is None:
                _long_run(L)
            else:                  # not in the pool: a step can take long, and scheduled tasks need their places
                _u44_threading.Thread(target=_long_run, args=(L,), daemon=True, name="long-task").start()
            fired.append({"id": L["id"], "cycles_done": L["cycles_done"], "pending": _u44_pool is not None})
            continue
        if _u44_pool is None:
            ok, res = _u44_cycle(L)
            _u44_record(L["id"], L["lease_token"], ok, res)
            fired.append({"id": L["id"], "cycles_done": L["cycles_done"], "ok": ok})
            continue
        with _u44_inflight_lock:
            if L["id"] in _u44_inflight:
                continue
            _u44_inflight.add(L["id"])
        try:
            _u44_pool.submit(_u44_run, L)
            fired.append({"id": L["id"], "cycles_done": L["cycles_done"], "pending": True})
        except Exception:
            with _u44_inflight_lock:
                _u44_inflight.discard(L["id"])
            log.exception("submit failed; lease expires, cycle stays spent (recoverable)")
    return fired

def _u44_start(pool):
    """Called from _f18_start on the success path ONLY: loops ride the
    f18-scheduler thread, so if that thread dies loops die with it and say
    so — no half-armed engine."""
    global _u44_pool
    _u44_pool = pool
    try:
        _long_boot()
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            _u44_ensure(db)
            db.commit()
        log.info("loop scheduler armed (tick rides f18-scheduler,"
                 " pool=%s)", "shared-f18" if pool is not None else "serial")
    except Exception:
        _u44_pool = None
        log.exception("loops failed to arm - loops will NOT fire (tasks unaffected)")

# ── API (route elifs call these with the handler) ────────────────────────
def _u44_guard(h):
    """Loops are NOT the admin/owner task surface: any signed-in ACTIVE user
    who OWNS the conversation runs them (a loop acts as that user, on their
    model and tools — a guest or a stranger gets 403). The conversation gate
    lives in start; get/stop filter by owner."""
    u = h._auth_user()
    if not u or u["status"] != "active":
        h._json(401, {"error": "sign in required"})
        return None
    return u

def _u44_api_get(h):
    # Thin adapter over _u45_get_core - same codes/messages.
    u = _u44_guard(h)
    if u is None:
        return
    conv = (h._qs("conv") or "").strip() if hasattr(h, "_qs") else ""
    if not conv:
        try:
            import urllib.parse as _up
            conv = (_up.parse_qs(_up.urlparse(h.path).query).get("conv") or [""])[0].strip()
        except Exception:
            conv = ""
    code, payload = _u45_get_core(u["username"], conv)
    h._json(code, payload)
def _u44_api_start(h):
    # Thin adapter over the cores - same codes/messages.
    u = _u44_guard(h)
    if u is None:
        return
    body = h._json_object_body()
    if body is None:
        return
    action = str(body.get("action") or "start").strip().lower()
    if action == "long":
        code, payload = _long_start(u["username"], body)
    elif action == "stop":
        code, payload = _u45_stop_core(u["username"], body.get("conv_id"))
    else:
        code, payload = _u45_start_core(u["username"], body)
    h._json(code, payload)
# ---------------------------------------------------------------------------
# Tools with which the agent starts, stops and lists its own loops. The checks are the plain functions
# below, and the REST handlers use the same ones: start_loop / stop_loop / list_loops.
# Fences unchanged: loop owner = conversation user_id = the principal running
# the turn (share principals fail that match by construction); the cycle then
# runs on the conversation owner's model/tools via the same scheduler tick.
# conv_id defaults to the conversation the turn came from - the agent loops
# ITSELF by default, never a stranger's chat.
def _u45_start_core(username, body):
    """Pure core: validation + fences + insert. Returns (http_code, payload).
    Messages are byte-for-byte the ones the REST API has always returned."""
    conv = str((body or {}).get("conv_id") or "").strip()
    if not conv:
        return 400, {"error": "conv_id required"}
    try:
        iv = int((body or {}).get("interval_secs"))
    except (TypeError, ValueError):
        return 400, {"error": "interval_secs must be a whole number of seconds"}
    try:
        mc = int((body or {}).get("max_cycles", 10))
    except (TypeError, ValueError):
        return 400, {"error": "max_cycles must be a whole number"}
    prompt = str((body or {}).get("prompt") or "").strip() or "Continue."
    if not (U44_MIN_INTERVAL <= iv <= U44_MAX_INTERVAL):
        return 400, {"error": "interval_secs must be between %d and %d" % (U44_MIN_INTERVAL, U44_MAX_INTERVAL)}
    if not (1 <= mc <= U44_MAX_CYCLES):
        return 400, {"error": "max_cycles must be between 1 and %d" % U44_MAX_CYCLES}
    if len(prompt) > U44_PROMPT_CHARS:
        return 400, {"error": "prompt too long (max %d chars)" % U44_PROMPT_CHARS}
    now_e = time.time()
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _u44_ensure(db)
        crow = db.execute("SELECT user_id FROM conversations WHERE id=?", (conv,)).fetchone()
        if crow is None:
            return 404, {"error": "conversation not found"}
        if crow[0] != username:
            return 403, {"error": "loops run on the conversation owner's model and tools - only they may start one"}
        nrow = db.execute("SELECT COUNT(*) FROM loops WHERE conv_id=? AND status='active'",
                          (conv,)).fetchone()
        if nrow and nrow[0] > 0:
            return 409, {"error": "this chat is already looping - stop it first"}
        mrow = db.execute("SELECT COUNT(*) FROM loops WHERE owner=? AND status='active'",
                          (username,)).fetchone()
        if mrow and mrow[0] >= U44_MAX_LOOPS:
            return 400, {"error": "loop cap is %d" % U44_MAX_LOOPS}
        lid = str(uuid.uuid4())
        try:
            db.execute(
                "INSERT INTO loops (id, owner, conv_id, prompt, interval_secs,"
                " max_cycles, cycles_done, next_fire, status, created_at)"
                " VALUES (?,?,?,?,?,?,0,?,'active',?)",
                (lid, username, conv, prompt, iv, mc, now_e + iv, now_e))
            db.commit()
        except sqlite3.IntegrityError:
            # the one-active-per-chat partial index beat us to it (double-
            # tap race) - the count check above just lost a coin flip.
            return 409, {"error": "this chat is already looping - stop it first"}
    log_event(username, "loop.start", conv_id=conv, interval_secs=iv, max_cycles=mc)
    return 200, {"ok": True, "id": lid}
def _u45_stop_core(username, conv):
    conv = str(conv or "").strip()
    if not conv:
        return 400, {"error": "conv_id required"}
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _u44_ensure(db)
        ids = [row[0] for row in db.execute("SELECT id FROM loops WHERE conv_id=? AND owner=? AND goal IS NOT NULL"
                                            " AND status IN ('active','paused')", (conv, username))]
        cur = db.execute(
            "UPDATE loops SET status='stopped', next_fire=0, lease_until=NULL"
            " WHERE conv_id=? AND owner=? AND (status='active' OR status='paused' AND goal IS NOT NULL)",
            (conv, username))
        db.commit()
    for lid in ids:
        if lid in _long_cancel:
            _long_cancel[lid].set()          # also ends the step that runs
    if cur.rowcount == 0:
        return 404, {"error": "no active loop on this conversation"}
    log_event(username, "loop.stop", conv_id=conv)
    return 200, {"ok": True, "stopped": cur.rowcount}
def _u45_get_core(username, conv):
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        db.row_factory = sqlite3.Row
        _u44_ensure(db)
        rows = db.execute(
            "SELECT id, owner, conv_id, prompt, interval_secs, max_cycles,"
            " cycles_done, next_fire, status, created_at, last_fire, last_result, goal, notes, ends, why"
            " FROM loops WHERE conv_id=? AND owner=?"
            " ORDER BY created_at DESC LIMIT 5", (conv, username)).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["last_result"] = (d["last_result"] or "")[:200]
        d["prompt"] = (d["prompt"] or "")[:200]
        d["running"] = d["id"] in _u44_inflight
        out.append(d)
    return 200, {"loops": out, "now": time.time(), "came": _SLOW_CAME.get(conv, 0)}
def _u45_loop_tool(name, args, username, conv_id):
    """Agent tool front for the engine (same as in the app). Every failure
    returns a clean string - the turn survives, the fence stays shut."""
    if not username:
        return "Error: loop tools need a signed-in principal"
    args = args if isinstance(args, dict) else {}
    conv = str(args.get("conv_id") or conv_id or "").strip()
    if not conv:
        return "Error: no conversation to loop - pass conv_id or call from a chat"
    if name == "start_loop":
        code, payload = _u45_start_core(username, {
            "conv_id": conv,
            "interval_secs": args.get("interval_secs"),
            "max_cycles": args.get("max_cycles", 10),
            "prompt": args.get("prompt") or ""})
    elif name == "stop_loop":
        code, payload = _u45_stop_core(username, conv)
    else:
        code, payload = _u45_get_core(username, conv)
    if code >= 400:
        return "Error (HTTP %d): %s" % (code, payload.get("error", "failed"))
    return json.dumps(payload, separators=(",", ":"))
