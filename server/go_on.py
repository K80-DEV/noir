# ── Work that goes on after a restart ───────────────────────────────────────
# An update, the restart button or "systemctl restart" can come in the middle of an answer. Each turn of the AI therefore keeps
# a record of itself. Before the restart all of them stop at the next safe place, the records go into a file, and
# the new process takes the file and goes on there: tools that have already run do not run again.
# The file is removed before anything goes on. So a turn that brings the process down is not tried a second time.

_GO_FILE = STATE / "go-on.json"
_GO_WAIT = 20            # seconds for tools that run right now; what takes longer is reported to the AI as not known
_GO_WAIT_END = 8         # when the machine is shut down or the service is stopped
_GO_OLD = 12 * 3600      # after that nobody waits for the answer any more
_GO_RAN = ("NOIR was restarted while this ran, so the result is not known. It may have happened, completely or partly, or may still "
           "be running. Check that first, and do it again only if it did not happen.")
_GO_NOT = "Not done: NOIR was restarted before this began. Call it again if it is still needed."
_GO_CUT = ("[NOIR, not the user: NOIR was restarted while you wrote this. Go on exactly where you stopped, in the middle of the word if "
           "needed. If you were about to use a tool, call it now. Repeat nothing, and do not mention this.]")
_go_live = []            # the records of the turns that run now
_go_lock = Lock()
_go_over = Event()       # set when a restart did not happen after all
_go_end = [False]        # True: the process ends, nobody waits for it


class _GoEnd(SystemExit):
    """Ends a thread whose work is in the file. Not an Exception, so nothing records the turn as failed."""


def _go_new(kind, conv_id, username, cancel, files=None, usage=None, **facts):
    """The record of a turn. agent_loop keeps it up to date."""
    live = {"kind": kind, "conv": conv_id, "user": username, "cancel": cancel, "files": [] if files is None else files,
            "usage": {} if usage is None else usage, "facts": facts, "messages": None, "asked": 0, "tools": [], "reasoning": [],
            "kept": [], "now": [], "turn": {}, "running": None, "rec": None, "down": False, "done": False, "still": Event()}
    with _go_lock:
        _go_live.append(live)
    return live


def _go_gone(live):
    """The turn is over and what came out is stored."""
    live["still"].set()
    with _go_lock:
        if live in _go_live:
            _go_live.remove(live)


def _go_mend(live):
    """Makes a record whole that was cut off anywhere, so that a model can go on with it."""
    messages, now = live["messages"], "".join(live["now"])
    live["now"] = []
    answered = {m.get("tool_call_id") for m in messages if m.get("role") == "tool"}
    number = live["tools"][-1].get("s", 0) if live["tools"] else 0
    for m in list(messages):
        for call in m.get("tool_calls") or []:
            if call["id"] in answered:
                continue
            said = _GO_RAN if call["id"] == live["running"] else _GO_NOT
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": said})
            live["tools"].append({"name": call["function"]["name"], "arguments": call["function"]["arguments"][:4000], "result": said, "s": number})
    live["running"] = None
    if now.strip():
        live["kept"].append(now)
        messages += [{"role": "assistant", "content": now}, {"role": "user", "content": _GO_CUT}]
    else:
        # Thoughts that led to nothing yet: they are thought again.
        while live["reasoning"] and live["reasoning"][-1] != _THOUGHT_SEP:
            live["reasoning"].pop()
        if messages and messages[-1].get("role") == "tool":
            live["kept"][:] = []
    rec = live["rec"]
    if rec is not None:
        with _SSE_LOCK:
            _go_mend_view(rec, live["tools"], now)


def _go_mend_view(rec, tools, now):
    """The same for what the page shows: one card for each tool, in the same order as in the record."""
    blocks = [b for b in rec["blocks"] if b.get("k") != "x" or 0 <= b.get("i", -1) < len(tools)]
    shown = {b["i"] for b in blocks if b.get("k") == "x"}
    if not now.strip():
        while blocks and blocks[-1].get("k") == "r":
            blocks.pop()
    blocks += [{"k": "x", "i": i} for i in range(len(tools)) if i not in shown]
    rec["tools"] = [{"name": t["name"], "arguments": t["arguments"], "result": t["result"]} for t in tools]
    rec["blocks"], rec["bmap"] = blocks, {}
    rec["content"] = [b["x"] for b in blocks if b.get("k") == "t"]
    rec["reasoning"] = [b["x"] for b in blocks if b.get("k") == "r"]


def agent_loop(messages, model_cfg, send_event, cancel=None, live=None, **more):
    """A turn of the AI, see _agent_turn. With a record (live) it survives a restart of NOIR."""
    if live is None:
        return _agent_turn(messages, model_cfg, send_event, cancel, **more)
    live["messages"], cancel = messages, live["cancel"]

    def tell(kind, data):
        if not (live["down"] and kind in ("stopped", "error")):
            send_event(kind, data)
    while True:
        out, failure = None, None
        try:
            out = _agent_turn(messages, model_cfg, tell, cancel, live=live, **more)
        except Exception as problem:
            if not live["down"]:
                raise
            failure = problem
        if not live["down"] or live["done"]:
            _slow_after(live, cancel is not None and cancel.is_set())
            return out
        if failure is not None:
            log.info("a turn was cut off by the restart: %s", type(failure).__name__)
        send_event("restart", {"message": "NOIR is restarting. The answer goes on in a moment."})
        live["still"].set()
        _go_over.wait()
        if _go_end[0]:
            raise _GoEnd()
        # The restart failed, so it goes on here.
        _go_mend(live)
        live["down"] = False
        live["still"].clear()
        cancel.clear()


def _go_text(live):
    """The record as it goes into the file."""
    rec = live["rec"]
    return json.dumps({"at": time.time(), "outside": bool(live["turn"].get("outside")),
                       "blocks": [dict(b) for b in rec["blocks"]] if rec else None, "cards": [dict(t) for t in rec["tools"]] if rec else None,
                       "said": _long_said.get(live["facts"]["loop"]["id"]) if live["kind"] == "loop" else None,
                       **{k: live[k] for k in ("kind", "conv", "user", "files", "usage", "facts", "messages", "asked", "tools",
                                               "reasoning", "kept", "now", "running")}})


def _go_save(wait=_GO_WAIT, end=False):
    """Right before a restart: every turn stops at a safe place and is written down. Nothing new begins from here on.
    end=True: this process does not start a new one itself. Returns how many turns go on later."""
    _f20_hold.set()
    _go_over.clear()
    with _go_lock:
        turns = [live for live in _go_live if not live["cancel"].is_set()]      # what the user stopped just now stays stopped
        for live in turns:
            live["down"] = True
            live["cancel"].set()
    limit = time.monotonic() + wait
    for live in turns:
        live["still"].wait(max(0, limit - time.monotonic()))
    with _go_lock:
        turns = [live for live in turns if live in _go_live and not live["done"]]
    texts = []
    for live in turns:
        for attempt in range(5):
            try:
                texts.append(_go_text(live))
                break
            except RuntimeError:         # a tool that still runs has just changed it
                time.sleep(0.05)
            except (TypeError, ValueError):
                log.exception("a turn cannot go on after the restart")
                break
    old = _f20_jread(_GO_FILE, [])       # the version before did not get to these
    texts = [json.dumps(r) for r in (old if isinstance(old, list) else [])] + texts
    if texts:
        try:
            tmp = _GO_FILE.with_name(_GO_FILE.name + ".tmp")
            with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
                f.write("[" + ",".join(texts) + "]")
            os.replace(tmp, _GO_FILE)
        except OSError:
            log.exception("the running work could not be written down")
    if turns:
        log.info("%d running turn(s) go on after the restart", len(turns))
    if end:
        _go_end[0] = True
        _go_over.set()
    return len(turns)


def _go_failed():
    """The restart did not happen: everything goes on in this process."""
    _GO_FILE.unlink(missing_ok=True)
    _f20_hold.clear()
    _go_over.set()


def _go_exec(source):
    """Starts NOIR again in the same process."""
    _go_save()
    try:
        os.execv(sys.executable, [sys.executable, str(source)] + list(sys.argv[1:]))
    except BaseException:
        _go_failed()
        raise


def _go_start():
    """At the start, before the first request: takes over what the process before was doing."""
    saved = _f20_jread(_GO_FILE, None)
    _GO_FILE.unlink(missing_ok=True)
    if not isinstance(saved, list) or _ha_on() and not _ha_active():
        return
    for r in saved:
        try:
            work = {"chat": _go_chat, "task": _go_task, "loop": _go_loop}[r["kind"]](r)
            if work is not None:
                Thread(target=_go_run, args=(r, work), daemon=True, name="go-on").start()
        except Exception:
            log.exception("a turn from before the restart was not taken over")


def _go_run(r, work):
    try:
        log_event(r["user"], "chat.go_on", what=r["kind"], tool_calls=len(r["tools"]))
        work()
    except Exception:
        log.exception("a turn did not go on after the restart")


def _go_back(r, cancel):
    """A record from the file as one that runs again."""
    live = _go_new(r["kind"], r["conv"], r["user"], cancel, r["files"], r["usage"], **r["facts"])
    live.update({k: r[k] for k in ("messages", "asked", "tools", "reasoning", "kept", "now", "running")}, turn={"outside": r["outside"]})
    return live


def _go_chat(r):
    """An answer in a chat. The page finds it as if it had never stopped."""
    name, conv, facts = r["user"], r["conv"], r["facts"]
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        row = db.execute("SELECT user_id FROM conversations WHERE id=?", (conv,)).fetchone()
    user = registry_get_user(name)
    if row is None or row[0] != name or not user or user["status"] != "active":
        return None
    if _is_share_principal(name):
        share = share_get_by_principal(name)
        if share is None or not _share_alive(share):
            return None
    rec = _p1i_reserve_stream(conv, name)
    if rec is None:
        return None
    rec["blocks"], rec["tools"] = r["blocks"] or [], r["cards"] or []
    cancel = rec["cancel"] = _CANCEL_EVENTS[conv] = Event()
    live = _go_back(r, cancel)
    live["rec"] = rec
    if live["messages"] is not None:
        _go_mend(live)

    def work():
        try:
            time.sleep(1)                 # the page comes back first
            cfg, problem = model_config(name, override=_f21_conv_override(conv))
            if time.time() - r["at"] > _GO_OLD:
                cfg, problem = None, "NOIR was off for a long time, so this answer did not go on."
            if cfg is None:
                _p1i_dispatch(rec, ("error", {"message": problem}))
                _go_keep(live)
                return
            allowed = allow_tools_for(dict(user))
            # Only what this turn was allowed before, and is allowed now.
            _chat_answer(live, lambda kind, data: _p1i_dispatch(rec, (kind, data)), cfg, allowed,
                         effective_tool_names(name) & frozenset(facts["names"]))
        finally:
            _CANCEL_EVENTS.pop(conv, None)
            _go_gone(live)
            _close_stream_rec(conv)
    return work


def _go_keep(live):
    """It cannot go on. What was written stays in the chat, marked as cut off."""
    text = "".join(live["kept"])
    if text:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            db.execute("INSERT INTO messages (id, conv_id, role, content, tool_calls, stopped, ts) VALUES (?,?,'assistant',?,?,1,?)",
                       (str(uuid.uuid4()), live["conv"], text, json.dumps(live["tools"]) if live["tools"] else None, time.time()))


def _go_task(r):
    """A scheduled task: the same run, not a second one."""
    t, stamp, m_epoch, token = (r["facts"][k] for k in ("task", "stamp", "due", "token"))
    if token is not None:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            if db.execute("UPDATE tasks SET lease_until=? WHERE id=? AND lease_token=?",
                          (time.time() + F18_LEASE_SECS, t["id"], token)).rowcount != 1:
                return None
    with _f18_inflight_lock:
        _f18_inflight[t["id"]] = True
    live = _go_back(r, Event())
    if live["messages"] is not None:
        _go_mend(live)
    return lambda: _f18_worker(t, stamp, m_epoch, token, live)


def _go_loop(r):
    """A cycle of a loop or a step of a long task."""
    L = r["facts"]["loop"]
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _u44_ensure(db)
        if db.execute("UPDATE loops SET lease_until=? WHERE id=? AND lease_token=? AND status='active'",
                      (time.time() + U44_LEASE_SECS, L["id"], L["lease_token"])).rowcount != 1:
            return None
    with _u44_inflight_lock:
        _u44_inflight.add(L["id"])
    live = _go_back(r, Event())
    live["rec"] = {"content": [], "reasoning": [], "tools": r["cards"] or [], "listeners": [], "owner": L["owner"], "full": False,
                   "blocks": r["blocks"] or [], "bmap": {}}
    if live["messages"] is not None:
        _go_mend(live)
    if not L.get("goal"):
        return lambda: _u44_run(L, live)
    _long_cancel[L["id"]] = live["cancel"]
    if r["said"]:
        _long_said[L["id"]] = r["said"]
    return lambda: _long_run(L, live)


LOG_CATALOG["chat.go_on"] = ("verbose", "info", "Something that was running went on after a restart", "what, tool_calls")
