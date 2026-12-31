# Scheduled tasks. A part of NOIR: noir.py says how the parts belong together.

# ─── Scheduled Tasks ─────────────────────────────────────────────
# Cron for the daemon, because "check the logs every morning" should not
# be a human job.
# One tick thread, 5-field stdlib matcher, per-task conversation, real
# agent turns with the owner's model and the owner's tools. The scheduler
# thread owns its imports — the core binds Event/Lock/Thread but never
# bound the threading module, and blocks that "reuse" that assumption get
# burned (see the F4 scar, which is old enough to vote by now).
import threading as _f18_threading  # noqa: E402  (the scar, respected)
from datetime import datetime as _f18_dt, timedelta as _f18_td  # noqa: E402
from datetime import timezone as _f18_ti  # noqa: E402
try:
    from zoneinfo import ZoneInfo as _f18_zi  # noqa: E402  (F23: per-user time zones)
except Exception:
    _f18_zi = None  # ancient stdlib / missing zoneinfo: everyone gets system-local
from concurrent.futures import ThreadPoolExecutor as _f18_Pool  # noqa: E402  (V16)

F18_TICK_SECONDS = 20
F18_MAX_TASKS = 100
F18_RESULT_CHARS = 400
F18_CATCHUP_CAP = 120          # minutes; a VM suspend must not cause a firehose
F18_MAX_PARALLEL = 4           # Bounded worker pool for model calls
TASK_AGAIN = (2, 30, 120)      # seconds before the last model goes on with work that it could not finish
F18_LEASE_SECS = 900           # Fire lease; report sketched 600, agent loops with tool chains legitimately exceed 10 min — expiry is recoverable either way
_f18_pool = None               # ThreadPoolExecutor, created in _f18_start
_f18_inflight = {}             # task_id -> True while a worker owns it
_f18_inflight_lock = _f18_threading.Lock()
_f18_migrated = False          # Column migration once per process
_f18_last_min = None           # minute latch, owned by the scheduler thread
_f18_kept = [""]               # what the file already says
def _f18_zone(username):
    """The user's IANA zone from settings ("" / bad name = system-
    local, i.e. None). A typo degrades to system-local with one log line -
    it must never stop the scheduler. Settings POST validates properly;
    this is the belt under the belt."""
    z = (get_setting("timezone", "", username) or "").strip()
    if not z or _f18_zi is None:
        return None
    try:
        return _f18_zi(z)
    except Exception:
        log.warning("unknown timezone %r for %s - using system-local", z, username)
        return None
def _f18_local(dt_naive, username):
    """Interpret dt_naive as SYSTEM-LOCAL wall time and return the same
    instant in the user's zone (naive, ready for cron match + stamping).
    No zone set = returned unchanged - v1 behavior preserved exactly.
    DST rides on zoneinfo: spring-forward minutes are never produced, and
    fall-back minutes repeat once (the minute latch eats the repeat)."""
    z = _f18_zone(username)
    if z is None:
        return dt_naive
    try:
        return dt_naive.astimezone(_f18_ti.utc).astimezone(z).replace(tzinfo=None)
    except Exception:
        return dt_naive


def _f18_wall_to_epoch(stamp_str, username):
    """Backfill: interpret legacy 'YYYY-MM-DDTHH:MM' (owner wall time)
    as a UTC epoch. Best effort: owner zone first (fold=0), then system
    local. None = unparseable (that task's latch simply starts fresh)."""
    try:
        w = _f18_dt.strptime(stamp_str, "%Y-%m-%dT%H:%M")
    except Exception:
        return None
    z = _f18_zone(username)
    try:
        if z is not None:
            return w.replace(tzinfo=z, fold=0).timestamp()
        return w.astimezone().timestamp()
    except Exception:
        return None


def _f18_wall_info(m_utc, username):
    """For a UTC-aware minute instant, return (owner-naive wall minute,
    occurrence, gap). occurrence is 'second' when this wall minute already
    happened one real hour ago (fall-back repeat), 'first' when it will
    repeat in an hour, else 'normal'. gap=True when the owner's zone
    SPRING-FORWARDED during the last real hour (the wall-minus-1h phantom
    minute was skipped). Zone-free owners: normal, no gap."""
    z = _f18_zone(username)
    w_a = m_utc.astimezone(z) if z is not None else m_utc.astimezone()
    w = w_a.replace(tzinfo=None)
    if z is None:
        return w, "normal", False
    try:
        prev = (m_utc - _f18_td(hours=1)).astimezone(z)
        nxt = (m_utc + _f18_td(hours=1)).astimezone(z)
    except Exception:
        return w, "normal", False
    occ = "normal"
    if prev.replace(tzinfo=None) == w:
        occ = "second"
    elif nxt.replace(tzinfo=None) == w:
        occ = "first"
    gap = (w_a.utcoffset() - prev.utcoffset() == _f18_td(hours=1))
    return w, occ, gap


def _f18_eligible(t, m_utc):
    """The wall minute (naive dt) DUE for task t at UTC instant m_utc,
    honoring the task's explicit DST policies; None = not due.
    dst_missing 'skip' (default): nonexistent minutes never fire — exactly
    the old implicit behavior. 'move': a minute skipped by spring-forward
    fires at the first real minute after the gap.
    dst_repeat 'first' (default): a fall-back-repeated minute fires on its
    first occurrence only — the old latch ate the repeat. 'second': only
    the repeat. 'both': both occurrences."""
    w, occ, gap = _f18_wall_info(m_utc, t["owner"])
    if t.get("run_at"):
        late = m_utc.timestamp() - t["run_at"]
        # After that time the phone has stepped in, and may not have been able to say so.
        limit = TASK_ONCE_LATE if t.get("runs_on") != "server_phone" else (t.get("wait_minutes") or 15) * 60 - 1
        return w if t.get("last_fire_utc") is None and 0 <= late <= limit else None
    if _f18_cron_match(t["cron"], w):
        rp = (t.get("dst_repeat") or "first")
        if rp == "first" and occ == "second":
            return None
        if rp == "second" and occ == "first":
            return None
        return w
    if gap and (t.get("dst_missing") or "skip") == "move":
        ph = w - _f18_td(hours=1)
        if _f18_cron_match(t["cron"], ph):
            return ph
    return None


def _f18_ensure_tasks(db):
    db.execute("CREATE TABLE IF NOT EXISTS tasks ("
               "id TEXT PRIMARY KEY, owner TEXT NOT NULL, name TEXT NOT NULL,"
               "cron TEXT NOT NULL, prompt TEXT NOT NULL,"
               "enabled INTEGER NOT NULL DEFAULT 1, conv_id TEXT,"
               "last_fire TEXT, last_result TEXT, last_ts REAL, created_at REAL)")
    db.execute("CREATE INDEX IF NOT EXISTS tasks_owner ON tasks(owner)")
    global _f18_migrated
    if _f18_migrated:
        return
    # UTC latch + fire lease + explicit DST policy. Once per process —
    # _add_col ALTERs take the write lock, they must not ride every tick.
    # Defaults byte-preserve the effective pre-V16 behavior (spring-forward
    # skip; fall-back fires first occurrence only).
    try:
        _add_col(db, "tasks", "last_fire_utc", "REAL")
        _add_col(db, "tasks", "lease_until", "REAL")
        _add_col(db, "tasks", "lease_token", "TEXT")
        _add_col(db, "tasks", "dst_missing", "TEXT NOT NULL DEFAULT 'skip'")
        _add_col(db, "tasks", "dst_repeat", "TEXT NOT NULL DEFAULT 'first'")
        # Tasks shared with the app, each with its own model and backups. The defaults keep an older task as it was.
        for _col, _type in (("model", "TEXT"), ("backups", "TEXT"), ("runs_on", "TEXT NOT NULL DEFAULT 'server'"),
                            ("run_at", "REAL"), ("wait_minutes", "INTEGER NOT NULL DEFAULT 15"), ("device", "TEXT"),
                            ("last_model", "TEXT"), ("updated_at", "REAL"), ("ha", "TEXT")):
            _add_col(db, "tasks", _col, _type)
        db.execute("CREATE TABLE IF NOT EXISTS task_runs (task TEXT NOT NULL, due REAL NOT NULL, by TEXT NOT NULL,"
                   " state TEXT NOT NULL, tools INTEGER NOT NULL DEFAULT 0, started REAL, finished REAL, result TEXT,"
                   " model TEXT, PRIMARY KEY(task, due))")
        db.commit()
        _f18_migrated = True
    except Exception:
        db.rollback()
        log.exception("V16 column migration failed; scheduler cannot claim safely (tick errors are logged and retried)")
        return
    # one-time backfill: legacy wall-string latch -> UTC epoch, best effort.
    try:
        rows = db.execute("SELECT id, owner, last_fire FROM tasks "
                          "WHERE last_fire_utc IS NULL AND last_fire IS NOT NULL").fetchall()
        for _rid, _own, _lf in rows:
            _ep = _f18_wall_to_epoch(_lf, _own)
            if _ep is not None:
                db.execute("UPDATE tasks SET last_fire_utc=? WHERE id=?", (_ep, _rid))
        if rows:
            db.commit()
    except Exception:
        db.rollback()


# ── Models of a task, and who runs it ────────────────────────────────────
TASK_BACKUPS_MAX = 8
TASK_PROMPT_MAX = 16000
TASK_RUNS_ON = ("server", "phone", "server_phone")
TASK_ONCE_LATE = 86400     # a one-time task that was missed by more than this does not run any more
def _task_refs(raw):
    """[{"provider", "model"}] from JSON, or ValueError. An empty provider means the account's usual one."""
    if isinstance(raw, str):
        raw = json.loads(raw) if raw.strip() else []
    if not isinstance(raw, list) or len(raw) > TASK_BACKUPS_MAX:
        raise ValueError("at most %d backup models" % TASK_BACKUPS_MAX)
    out = []
    for ref in raw:
        if not isinstance(ref, dict):
            raise ValueError("a model must have a provider and a model name")
        provider, model = str(ref.get("provider") or "").strip(), str(ref.get("model") or "").strip()
        if provider and provider not in MODEL_PROVIDER_IDS:
            raise ValueError("unknown provider " + provider[:40])
        if not model or len(model) > 200 or any(ord(ch) < 32 or ord(ch) == 127 for ch in model):
            raise ValueError("a model must have a name of 1-200 characters")
        if {"provider": provider, "model": model} not in out:
            out.append({"provider": provider, "model": model})
    return out
def _task_saved_refs(raw):
    try:
        return _task_refs(raw)
    except (ValueError, TypeError):
        return []
def _task_backups(t):
    """The task's own backups, or the account's default list when it has none of its own. An empty list means none."""
    raw = t.get("backups")
    return _task_saved_refs(raw if raw is not None else get_setting("task_backups", "", t["owner"]))
def _model_is_local(cfg):
    """True when the model runs on this machine, the LAN or a VPN. A name that cannot be looked up counts as local for
    the providers that are meant for own machines: then nothing leaves the house unasked."""
    host = urllib.parse.urlsplit(cfg["base"]).hostname or ""
    try:
        ips = {a[4][0] for a in _nc_sock.getaddrinfo(host, None, type=_nc_sock.SOCK_STREAM)}
        return bool(ips) and all(_mcp_local_address(ip) for ip in ips)
    except (OSError, ValueError, UnicodeError):
        return cfg["provider"] in ("custom", "ollama")
def _task_models(t):
    """[(label, cfg or None, why not)], the main model first, each model once."""
    out, seen = [], set()
    main = _task_saved_refs("[%s]" % t["model"]) if t.get("model") else []
    for ref in (main or [None]) + _task_backups(t):
        cfg, err = model_config(t["owner"], override=ref)
        key = (cfg["provider"], cfg["model"]) if cfg else ((ref or {}).get("provider"), (ref or {}).get("model"))
        if key in seen:
            continue
        seen.add(key)
        out.append(("%s / %s" % (cfg["name"], cfg["model"]) if cfg else (ref or {}).get("model") or "usual model", cfg, err))
    return out
def _task_leaves_home(t):
    """True when the main model is local and a backup is not."""
    models = [cfg for _, cfg, _ in _task_models(t) if cfg]
    return len(models) > 1 and _model_is_local(models[0]) and any(not _model_is_local(c) for c in models[1:])
def _close_open_calls(messages):
    """A model that failed halfway can leave tool calls without a result, or an empty answer."""
    while messages and messages[-1].get("role") == "assistant" and not messages[-1].get("tool_calls") \
            and not messages[-1].get("content"):
        messages.pop()
    answered = {m.get("tool_call_id") for m in messages if m.get("role") == "tool"}
    for m in list(messages):
        for call in m.get("tool_calls") or []:
            if call["id"] not in answered:
                messages.append({"role": "tool", "tool_call_id": call["id"],
                                 "content": "Interrupted before a result came back. Check first whether it already happened."})
def _task_agent(t, messages, models, errs, between=lambda: None, live=None, **turn):
    """agent_loop with backups. When a model cannot be reached, refuses, stops halfway or says nothing, the next one goes
    on with the same messages, so tools that have already run do not run again.
    Returns (text, tool_log, label of the model that answered, [what went wrong before])."""
    tool_log, failed, first = [] if live is None else live["tools"], [], next((cfg for _, cfg, _ in models if cfg), None)
    asked = get_setting("task_cloud_backups", "", t["owner"]) == "1"
    models, pauses = list(models), list(TASK_AGAIN)
    for i, (label, cfg, why) in enumerate(models):
        if cfg is None:
            failed.append("%s: %s" % (label, why))
            continue
        if cfg is not first and not asked and _model_is_local(first) and not _model_is_local(cfg):
            failed.append(label + ": not allowed to take over from a local model yet")
            continue
        between()
        _close_open_calls(messages)
        if live is not None and i:
            live["kept"], live["reasoning"] = [], []     # each model writes its own answer
        try:
            text, _, _ = agent_loop(messages, cfg, live=live, username=t["owner"], tool_log=tool_log, own_params=i == 0, **turn)
        except Exception as e:
            if getattr(e, "from_tool", False):
                raise
            text = ""
            why = str(e) if isinstance(e, SpendingLimit) else "HTTP %d%s" % (e.code, _model_error_reason(e, cfg)) if isinstance(e, urllib.error.HTTPError) else \
                "no answer in time" if isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError) else \
                "the answer broke off" if "broke off" in str(e) else \
                "not reachable" if isinstance(e, (urllib.error.URLError, ConnectionError)) else \
                "%s: %s" % (type(e).__name__, str(e)[:120])
            log.warning("Task %s: %s failed: %s", t["id"], label, why)
        else:
            why = "empty reply"
        if text or errs:
            return text, tool_log, label, failed
        failed.append("%s: %s" % (label, why))
        if i == len(models) - 1 and tool_log and pauses and get_setting("keep_going", "on", t["owner"]) != "off" and "spending limit" not in why:
            # Work that has begun is not left half done. The same model reads what is there and goes on.
            stop = (live or {}).get("cancel") or Event()
            if not stop.wait(pauses.pop(0)):
                models.append((label, cfg, None))
    return "", tool_log, None, failed
def _task_claim(db, task, due, by):
    """One run of one task at one minute belongs to whoever asks first. Another may take it over only if it failed
    before it did anything. Returns (yours, what is known about the run)."""
    row = db.execute("SELECT by, state, tools, result, model FROM task_runs WHERE task=? AND due=?", (task, due)).fetchone()
    if row and not (row[1] == "failed" and not row[2]):
        return False, {"by": row[0], "state": row[1], "result": row[3], "model": row[4]}
    db.execute("INSERT OR REPLACE INTO task_runs (task, due, by, state, started) VALUES (?,?,?,'running',?)",
               (task, due, by, time.time()))
    db.execute("DELETE FROM task_runs WHERE task=? AND due NOT IN"
               " (SELECT due FROM task_runs WHERE task=? ORDER BY due DESC LIMIT 100)", (task, task))
    return True, {"by": by, "state": "running", "result": None, "model": None}
def _task_finish(db, task, due, by, ok, tools, result, model):
    return db.execute("UPDATE task_runs SET state=?, tools=?, finished=?, result=?, model=? WHERE task=? AND due=? AND by=?",
                      ("ok" if ok else "failed", int(tools), time.time(), (result or "")[:F18_RESULT_CHARS],
                       (model or "")[:200] or None, task, due, by)).rowcount == 1
def _server_zone_name():
    """The IANA name of this machine's time zone, or "" when it cannot be told."""
    name = os.environ.get("TZ", "").lstrip(":")
    if not name:
        name = os.path.realpath("/etc/localtime").partition("/zoneinfo/")[2]
    try:
        return name if name and _f18_zi and _f18_zi(name) else ""
    except Exception:
        return ""


def _f18_cron_field(spec, lo, hi):
    """One cron field -> set of ints, or None if invalid.
    Supports: * N A-B */n A-B/n comma lists. No MON/JAN names in v1."""
    if not isinstance(spec, str) or not spec or len(spec) > 256:
        return None   # Bound the comma list too
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            return None
        step = 1
        if "/" in part:
            part, _, s = part.partition("/")
            if not s.isdigit():
                return None
            step = int(s)
            if step < 1:
                return None
        part = part.strip()
        if part == "*":
            a, b = lo, hi
        elif "-" in part:
            x, _, y = part.partition("-")
            if not (x.isdigit() and y.isdigit()):
                return None
            a, b = int(x), int(y)
        elif part.isdigit():
            a = b = int(part)
        else:
            return None
        if a > b or a < lo or b > hi:
            return None   # Int is arbitrary
                          # precision; range would expand b-a iterations
                          # before the lo<=v<=hi filter could discard them.
                          # Out-of-range bounds are typos anyway -> reject.
        for v in range(a, b + 1, step):
            if lo <= v <= hi:
                out.add(v)
    return out or None


def _f18_cron_parse(expr):
    """5-field cron -> (mins, hours, doms, mons, dows, dom_star, dow_star) or None.
    dow: 0-7 accepted, 7 normalizes to 0 (both Sunday)."""
    fields = (expr or "").split()
    if len(fields) != 5:
        return None
    mins = _f18_cron_field(fields[0], 0, 59)
    hours = _f18_cron_field(fields[1], 0, 23)
    doms = _f18_cron_field(fields[2], 1, 31)
    mons = _f18_cron_field(fields[3], 1, 12)
    dows = _f18_cron_field(fields[4], 0, 7)
    if None in (mins, hours, doms, mons, dows):
        return None
    dows = {0 if d == 7 else d for d in dows}
    return (mins, hours, doms, mons, dows, fields[2] == "*", fields[4] == "*")


def _f18_cron_match(expr, dt):
    """True if dt (naive local datetime) matches the cron expression.
    Vixie rule, because the 1970s got there first and everyone half-remembers
    it wrong: when BOTH day-of-month and day-of-week are restricted, a day
    matches if EITHER matches. If only one is restricted, that one decides."""
    p = _f18_cron_parse(expr)
    if p is None:
        return False
    mins, hours, doms, mons, dows, dom_star, dow_star = p
    if dt.minute not in mins or dt.hour not in hours or dt.month not in mons:
        return False
    dom_ok = dt.day in doms
    dow_ok = ((dt.weekday() + 1) % 7) in dows  # python Mon=0 -> cron Sun=0
    if dom_star and dow_star:
        return True
    if dom_star:
        return dow_ok
    if dow_star:
        return dom_ok
    return dom_ok or dow_ok


def _task_next_run(t):
    """When the schedule starts this task next, in epoch seconds, or None. A display value: around a clock change
    it may be an hour off, and what counts is _f18_eligible."""
    now = time.time()
    if not t.get("enabled"):
        return None
    if t.get("run_at"):
        return t["run_at"] if t["run_at"] > now else None
    p = _f18_cron_parse(t.get("cron"))
    if p is None:
        return None
    mins, hours, doms, mons, dows, dom_star, dow_star = p
    z = _f18_zone(t["owner"])
    today = _f18_dt.fromtimestamp(now, z).replace(tzinfo=None, hour=0, minute=0, second=0, microsecond=0)
    for ahead in range(366 * 4 + 1):      # February 29 can be that far away
        day = today + _f18_td(days=ahead)
        dom_ok, dow_ok = day.day in doms, (day.weekday() + 1) % 7 in dows
        if day.month not in mons or not (dom_ok and dow_ok if dom_star or dow_star else dom_ok or dow_ok):
            continue
        for hour in sorted(hours):
            for minute in sorted(mins):
                at = day.replace(hour=hour, minute=minute)
                at = (at.replace(tzinfo=z) if z else at).timestamp()
                if at > now:
                    return at
    return None


def _f18_task_turn(t, between=None, live=None):
    """One fire of one task, as a real agent turn in the task's own
    conversation. Returns (ok, result_str, conv_id). NEVER raises — every
    failure lands in result_str so the scheduler loop survives."""
    owner = t["owner"]
    conv_id = t.get("conv_id") or ""
    name = t["name"]
    now = time.time()
    live = live or _go_new("task", conv_id, owner, Event(), own=True)
    again = live["facts"].get("put")        # it began before a restart: its request is in the chat already
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            row = db.execute("SELECT id FROM conversations WHERE id=? AND user_id=?",
                             (conv_id, owner)).fetchone() if conv_id else None
            if row is None:
                conv_id = str(uuid.uuid4())
                db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)",
                           (conv_id, "Task: " + name[:40], now, now, owner))
            label = "[Scheduled \u00b7 %s \u00b7 %s]\n\n%s" % (
                name, _f18_local(_f18_dt.now(), owner).strftime("%Y-%m-%d %H:%M"), t["prompt"] + _ha_task_note(t))
            if not again:
                db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,?,?,?)",
                           (str(uuid.uuid4()), conv_id, "user", label, now))
            db.row_factory = sqlite3.Row
            history = db.execute(
                "SELECT id, role, content, attachments, stopped FROM messages "
                "WHERE conv_id=? AND role IN ('user','assistant') AND compacted_at IS NULL AND length(trim(content)) > 0 ORDER BY ts, rowid",
                (conv_id,)).fetchall()
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conv_id))
            db.commit()
        live["conv"], live["facts"]["put"], t["conv_id"] = conv_id, True, conv_id
        models = _task_models(t)
        cfg = next((c for _, c, _ in models if c), None)
        if cfg is None:
            return False, "model unavailable: " + (models[0][2] or "?"), conv_id
        # The task runs at its CREATOR's privilege via
        # the same fence chat uses. An admin's task on an owner instance
        # is brain-only; a vanished principal fails closed (no row = no
        # tools). Scheduled turns never mint power the creator lacks.
        _tu = registry_get_user(owner)
        # "row exists" is not "account is active" -
        # a DEPROVISIONED admin is not a vanished principal, they are a fired
        # one. Tools (and by the tick gate below, the whole turn) require an
        # ACTIVE account, same bar as the interactive _need_user path.
        _tallow = (bool(_tu) and _tu["status"] == "active"
                   and allow_tools_for(dict(_tu)))
        tools = effective_tool_names(owner) if _tallow else frozenset()
        msgs = live["messages"]
        if msgs is None:
            msgs = build_api_messages(conv_id, history, cfg, username=owner, tool_names=tools, tools_allowed=_tallow)
        errs = []

        def _sink(ev_type, data):
            if ev_type == "error":
                errs.append(str(data)[:200])
        files, usage = live["files"], live["usage"]
        text, tool_log, used, failed = _task_agent(
            t, msgs, models, errs, between or (lambda: None), live, send_event=_sink, allow_tools=_tallow, tool_names=tools,
            conv_id=conv_id, files_sink=files, usage=usage)
        t["last_model"], t["tools"] = used, len(tool_log)
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            if text:
                db.execute(
                    "INSERT INTO messages (id, conv_id, role, content, reasoning, tool_calls, stopped, ts, attachments, usage) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (str(uuid.uuid4()), conv_id, "assistant", text, None,
                     json.dumps(tool_log) if tool_log else None, 0, time.time(),
                     json.dumps(files) if files else None, json.dumps(usage) if usage else None))
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (time.time(), conv_id))
            db.commit()
        res = "ok" if text else "no model answered: " + "; ".join(failed)
        if errs:
            res = "model error: " + errs[0]
        elif text and failed:
            res = "ok with backup %s (%s)" % (used, "; ".join(failed))
        if tool_log:
            res += " | tools: " + ",".join((x.get("name") or "?") for x in tool_log)[:120]
        return (bool(text) and not errs), res[:F18_RESULT_CHARS], conv_id
    except Exception as e:
        log.exception("task fire failed")
        return False, "crashed: " + type(e).__name__ + ": " + str(e)[:180], conv_id
    finally:
        if live["facts"].get("own"):
            _go_gone(live)


def _task_due(t, m_epoch):
    """The minute that names this run. A one-time task that starts late keeps the minute it was planned for."""
    return t["run_at"] // 60 * 60.0 if t.get("run_at") else m_epoch
def _f18_run_task(t, stamp, m_epoch=None, lease_token=None, live=None):
    """Fire + record (runs in the worker pool, NOT in the tick
    connection). The tick already latched + leased this fire (claim before
    effect), so a crash after the model call cannot refire the same due
    minute — the idempotency unit is (task_id, floored due UTC minute).
    Recording is lease-token-guarded: a worker that outlived its lease
    never clobbers a newer fire's state. m_epoch=None keeps the legacy
    direct-call shape (no lease bookkeeping)."""
    t0 = time.time()
    ok = False
    conv_id = t.get("conv_id") or ""
    # Re-check the account between claim and effect — an account
    # paused in that window releases the fire without any model call.
    _tou = registry_get_user(t["owner"])
    if not _tou or _tou["status"] != "active":
        result = "held: account not active"
    else:
        def _longer():
            # Each model gets the whole lease.
            if lease_token is not None:
                with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                    db.execute("UPDATE tasks SET lease_until=? WHERE id=? AND lease_token=?",
                               (time.time() + F18_LEASE_SECS, t["id"], lease_token))
        live = live or _go_new("task", conv_id, t["owner"], Event(), task=t, stamp=stamp, due=m_epoch, token=lease_token)
        ok, result, conv_id = _f18_task_turn(t, _longer, live)
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            db.execute("UPDATE tasks SET last_model=?, enabled=CASE WHEN run_at IS NULL OR run_at IS NOT ? THEN enabled ELSE 0 END"
                       " WHERE id=?", (t.get("last_model"), t.get("run_at") if m_epoch is not None else -1, t["id"]))
            if m_epoch is not None:
                _task_finish(db, t["id"], _task_due(t, m_epoch), "server", ok, t.get("tools") or 0, result, t.get("last_model"))
            if lease_token is None:
                db.execute("UPDATE tasks SET conv_id=?, last_fire=?, last_result=?, last_ts=? WHERE id=?",
                           (conv_id, stamp, result, time.time(), t["id"]))
            else:
                db.execute("UPDATE tasks SET conv_id=?, last_fire=?, last_result=?, last_ts=?,"
                           " lease_until=NULL, lease_token=NULL WHERE id=? AND lease_token=?",
                           (conv_id, stamp, result, time.time(), t["id"], lease_token))
            db.commit()
    except Exception:
        log.exception("failed to record task outcome")
    if live is not None:
        _go_gone(live)
    try:
        log_event(t["owner"], "task.fire", task_id=t["id"], name=t["name"],
                  ok=1 if ok else 0, duration_ms=int((time.time() - t0) * 1000))
    except Exception:
        pass
    return {"id": t["id"], "ok": ok, "result": result, "conv_id": conv_id, "stamp": stamp}


def _f18_worker(t, stamp, m_epoch, lease_token, live=None):
    """Pool entry point. Owns the in-flight slot for the whole run."""
    try:
        _f18_run_task(t, stamp, m_epoch, lease_token, live)
    except Exception:
        log.exception("worker failed for task %r", t.get("id"))
    finally:
        with _f18_inflight_lock:
            _f18_inflight.pop(t["id"], None)


def _f18_tick(now=None):
    """One scheduler pass. Due instants are UTC minutes; per-task wall
    conversion + the task's explicit DST policy decide eligibility. Each due
    fire is CLAIMED in one short BEGIN IMMEDIATE transaction (latch + lease
    written BEFORE any model work), then handed to a bounded worker pool —
    a slow model call never blocks the tick thread, another task, or a later
    tick. Returns fire records ('pending' = handed to the pool; without a
    pool — tests/boot-before-arm — fires run serially, still claim-latched)."""
    global _f18_last_min
    now_dt = now or _f18_dt.now(_f18_ti.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.astimezone()   # naive operator/test input = system local
    now_dt = now_dt.astimezone(_f18_ti.utc).replace(second=0, microsecond=0)
    if _f18_last_min is None:
        _f18_last_min = now_dt - _f18_td(minutes=1)
    gap = int((now_dt - _f18_last_min).total_seconds() // 60)
    if gap <= 0:
        return []
    if gap > F18_CATCHUP_CAP:
        log.warning("%d-minute gap (suspend?), firing only the current minute", gap)
        _f18_last_min = now_dt - _f18_td(minutes=1)
        gap = 1
    fired, begun = [], set()
    now_e = time.time()
    _cols = ("id", "owner", "name", "cron", "prompt", "enabled", "conv_id",
             "last_fire", "last_result", "last_ts", "created_at",
             "last_fire_utc", "lease_until", "lease_token", "dst_missing", "dst_repeat",
             "model", "backups", "runs_on", "run_at", "wait_minutes", "ha")
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _f18_ensure_tasks(db)
        # Fairness under the 8-per-minute claim cap: oldest latch first,
        # never-fired (NULL) tops the queue (SQLite ASC puts NULL first) -
        # without this an always-due 9th task would starve forever.
        rows = [dict(zip(_cols, r)) for r in db.execute(
            "SELECT id, owner, name, cron, prompt, enabled, conv_id,"
            " last_fire, last_result, last_ts, created_at,"
            " last_fire_utc, lease_until, lease_token, dst_missing, dst_repeat,"
            " model, backups, runs_on, run_at, wait_minutes, ha"
            " FROM tasks WHERE enabled=1 AND runs_on!='phone' ORDER BY last_fire_utc ASC").fetchall()]
        if db.execute("UPDATE tasks SET enabled=0, last_result='missed: NOIR was off at that time' WHERE enabled=1"
                      " AND runs_on!='phone' AND run_at<? AND last_fire_utc IS NULL",
                      (now_dt.timestamp() - TASK_ONCE_LATE,)).rowcount:
            db.commit()
    for back in range(gap - 1, -1, -1):
        m = now_dt - _f18_td(minutes=back)
        m_epoch = m.timestamp()
        due = []
        for t in rows:
            if t["id"] in begun:
                continue       # what was missed several times is made up for once
            with _f18_inflight_lock:
                if t["id"] in _f18_inflight:
                    continue   # a live run of THIS task suppresses refire (lease is the crash twin)
            # Kept: a task belongs to an ACCOUNT;
            # when that account is not active its agent stops talking to
            # model providers entirely.
            _tou = registry_get_user(t["owner"])
            if not _tou or _tou["status"] != "active":
                if t["owner"] not in _f18_skip_logged:
                    _f18_skip_logged.add(t["owner"])
                    log.warning("tasks held - %r is not an active account", t["owner"])
                continue
            if (t["last_fire_utc"] or 0) >= m_epoch:
                continue       # UTC latch: this due minute is spent; a crash cannot refire it
            if t["lease_until"] and t["lease_until"] > now_e:
                continue       # a worker (or a recently-crashed one) still holds the lease
            lm = _f18_eligible(t, m)
            if lm is None:
                if not _ha_was_missed(t["id"]):
                    continue   # cron silent, or the DST policy holds this instant
                lm = _f18_local(m, t["owner"])
            elif not _ha_task_now(t):
                continue       # after a failure of the other server, or only meant for one
            due.append((t, lm))
        token = str(uuid.uuid4())
        claimed = []
        # A few at a time, so that no other writer has to wait for long. All of them have their turn in this minute.
        for some in [due[at:at + 8] for at in range(0, len(due), 8)]:
            part = []
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                try:
                    db.execute("BEGIN IMMEDIATE")
                    for (t, lm) in some:
                        if not _task_claim(db, t["id"], _task_due(t, m_epoch), "server")[0]:
                            # The phone has already run it.
                            db.execute("UPDATE tasks SET last_fire_utc=? WHERE id=?", (m_epoch, t["id"]))
                            continue
                        cur = db.execute(
                            "UPDATE tasks SET last_fire_utc=?, lease_until=?, lease_token=?"
                            " WHERE id=? AND enabled=1"
                            " AND (lease_until IS NULL OR lease_until<=?)"
                            " AND (last_fire_utc IS NULL OR last_fire_utc<?)",
                            (m_epoch, now_e + F18_LEASE_SECS, token, t["id"], now_e, m_epoch))
                        if cur.rowcount == 1:
                            part.append((t, lm))
                    db.commit()
                    claimed += part
                except Exception:
                    db.rollback()
                    log.exception("claim txn failed (minute skipped; future minutes retry)")
        for (t, lm) in claimed:
            begun.add(t["id"])
            lstamp = lm.strftime("%Y-%m-%dT%H:%M")  # owner wall stamp — UI contract unchanged
            if _f18_pool is None:
                fired.append(_f18_run_task(t, lstamp, m_epoch, token))  # pool-less: serial, still claim-latched
                continue
            with _f18_inflight_lock:
                if t["id"] in _f18_inflight:
                    continue
                _f18_inflight[t["id"]] = True
            try:
                _f18_pool.submit(_f18_worker, dict(t), lstamp, m_epoch, token)
            except Exception:
                with _f18_inflight_lock:
                    _f18_inflight.pop(t["id"], None)
                log.exception("submit failed; lease expires, minute stays spent (recoverable)")
            fired.append({"id": t["id"], "stamp": lstamp, "pending": True})
    _f18_last_min = now_dt
    return fired


def _f18_minute_file():
    # Beside the database and not in it: with two servers, each has its own.
    return STATE / "tasks-minute"


def _f18_remember():
    """Writes down up to which minute the tasks were looked at."""
    if _f18_last_min is None:
        return
    text, place = str(int(_f18_last_min.timestamp())), _f18_minute_file()
    if text != _f18_kept[0]:
        part = place.with_suffix(".part")
        part.write_text(text)
        os.replace(part, place)
        _f18_kept[0] = text


def _f18_recall():
    """After a restart: goes on where the server stopped, so that nothing is lost that was due meanwhile."""
    global _f18_last_min
    try:
        then = _f18_dt.fromtimestamp(int(_f18_minute_file().read_text()), _f18_ti.utc)
    except (OSError, ValueError, OverflowError):
        return
    if _f18_last_min is None and then <= _f18_dt.now(_f18_ti.utc):
        _f18_last_min = then


def _f18_loop():
    after = time.monotonic() + F18_TICK_SECONDS
    while True:
        if _loop_wake.wait(F18_TICK_SECONDS):      # a step of a long task is over, and the next one may begin
            _loop_wake.clear()
            try:
                if _ha_runs_jobs():
                    _u44_tick()
            except Exception:
                log.exception("loop tick failed (continuing)")
            if time.monotonic() < after:
                continue
        after = time.monotonic() + F18_TICK_SECONDS
        try:
            _ha_standby_tasks()
            if _ha_runs_jobs():
                _f18_tick()
                _f18_remember()
        except Exception:
            log.exception("scheduler tick failed (continuing)")
        try:
            _f22_auto_tick()
        except Exception:
            log.exception("automatic backup tick failed (continuing)")
        try:
            _away_tick()
        except Exception:
            log.exception("backup copy tick failed (continuing)")
        try:
            _f20_auto_tick()
        except Exception:
            log.exception("update tick failed (continuing)")
        if not _ha_runs_jobs():
            continue
        try:
            _u44_tick()  # Conversation loops (own fence, same thread)
        except Exception:
            log.exception("loop tick failed (continuing)")
        try:
            _p1c_session_purge()  # Hourly, self-gated, idempotent
        except Exception:
            log.debug("session purge skipped", exc_info=True)


def _f18_start():
    """Armed from main. A scheduler that cannot start must never kill boot."""
    global _f18_pool
    try:
        if _f18_pool is None:
            _f18_pool = _f18_Pool(max_workers=F18_MAX_PARALLEL, thread_name_prefix="f18-task")
        _f18_recall()
        _f18_threading.Thread(target=_f18_loop, daemon=True, name="f18-scheduler").start()
        log.info("scheduler armed (tick %ss, host tz %s, per-user zones %s)",
                 F18_TICK_SECONDS, time.strftime("%Z") or "local",
                 "on" if _f18_zi else "unavailable (zoneinfo missing)")
        _u44_start(_f18_pool)  # Loops share this thread + pool
    except Exception:
        log.exception("scheduler failed to start - tasks will NOT fire")
        # The hourly session purge rides this
        # thread. Sessions still expire lazily at check time (absolute +
        # idle caps are enforced in code), but the table-level sweep stops -
        # say so out loud instead of letting it be invisible.
        log.warning("session purge degraded: hourly sweep will not run (lazy expiry still enforced)")


# ── API (route elifs call these with the handler) ────────────────────────
def _f18_guard(h):
    """admin/owner only — task MANAGEMENT is not a user-tier surface (same
    fence as shell/send_file/media). Execution is fenced per-creator by
    allow_tools_for: on the owner instance an admin’s task runs
    brain-only. Anonymous gets 401 like every other door; wrong tier 403."""
    u = h._auth_user()
    if not u:
        h._json(401, {"error": "sign in required"})
        return None
    if u["role"] not in ("admin", "owner") or u["status"] != "active":
        h._json(403, {"error": "scheduled tasks are admin/owner only"})
        return None
    return u


def _f18_api_get(h):
    # Thin adapter over _u46_list_core - same codes/messages.
    u = _f18_guard(h)
    if u is None:
        return
    code, payload = _u46_list_core(u)
    h._json(code, payload)
def _f18_api_post(h):
    # Thin adapter over _u46_post_core - same codes/messages.
    u = _f18_guard(h)
    if u is None:
        return
    body = h._json_object_body()
    if body is None:
        return
    code, payload = _u46_post_core(u, body)
    h._json(code, payload)
def _f18_api_delete(h):
    # Thin adapter over _u46_delete_core - same codes/messages.
    u = _f18_guard(h)
    if u is None:
        return
    body = h._json_object_body()
    if body is None:
        return
    code, payload = _u46_delete_core(u, body.get("id"))
    h._json(code, payload)
