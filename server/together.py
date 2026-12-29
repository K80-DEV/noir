# Lookups that run at the same time, begin early and go on in the background. A part of NOIR: noir.py says how the parts belong together.
# Most of the time of an answer is waiting. So whatever only looks something up runs side by side, begins while the model still
# writes the next call, and if it takes long, the model goes on without it. What changes something waits for its turn, as ever.

_READ_TOOLS = frozenset((
    "read_file", "glob_files", "grep_files", "list_shell_jobs", "get_shell_job", "web_search", "web_fetch", "recall", "look_back",
    "read_more", "list_conversations", "read_conversation", "vault_list", "list_loops", "list_tasks", "list_skill_files",
    "read_skill_file", "ocr_image", "transcribe_audio", "mcp_search_tools"))
_TOGETHER_MOST = 6          # at the same time in one round
_SLOW_MOST = 4              # in the background of one chat
_SLOW_KEPT = 64
_SLOW_WAIT = 50             # seconds that read_more waits
_SLOW_LIMIT = 600           # seconds after which nobody waits any more
_SLOW, _SLOW_LOCK = collections.OrderedDict(), Lock()      # id -> _Lookup; only in memory
_SLOW_CAME = {}             # chat -> when a result came by itself; the page looks at it


class _Lookup:
    """One run of a tool in a thread of its own. Nothing can end a thread, but a lookup changes nothing."""

    def __init__(self, name, args, username, conv_id):
        self.name, self.args, self.user, self.conv = name, args, username, conv_id
        self.id, self.begun, self.done_at, self.told = "w" + uuid.uuid4().hex[:8], time.time(), None, False
        self.value, self.failure, self.over = None, None, Event()
        Thread(target=self._run, name="lookup", daemon=True).start()

    def _run(self):
        try:
            self.value = execute_tool(self.name, self.args, self.user, conv_id=self.conv)
        except BaseException as problem:
            self.failure = problem
        self.done_at = time.time()
        self.over.set()

    def result(self):
        if self.failure is not None:
            raise self.failure
        return self.value

    def about(self):
        first = next((str(v).strip().split("\n")[0] for k, v in self.args.items() if not k.startswith("_") and isinstance(v, (str, int)) and str(v).strip()), "")
        return self.name + (' "%s"' % first[:80] if first else "")


def _reads_only(name, args, username):
    """Whether this call changes nothing and sends nothing. When in doubt, no."""
    if name in _READ_TOOLS:
        return True
    if name in COMMAND_TOOLS:
        return False
    action = str(args.get("action") or "").strip().lower()
    if name == "memory":
        return action in ("", "list", "read")
    if name == "profile":
        return action == "read"
    if name.startswith("mcp__"):
        parts = name.split("__")
        return len(parts) == 3 and (parts[1], parts[2]) not in _MCP_CHANGES and any(d["name"] == parts[1] and d.get("together") for d in _mcp_servers_for(username))
    c = _cx_get(username, name) if name in _cx_tool_names(username) else None
    if c is None:
        return False
    if action == "find":
        return True
    try:
        call, mode = _cx_resolve(c, args, username)
    except _cx()[1].ConnectorError:
        return False
    return call.kind == "r" and mode == "allow"


def _lookup_begin(call, username, conv_id, messages, turn):
    """Starts a call that only looks something up. None if it has to wait for its turn, for example for a question to the user."""
    if call["args"] is None or call["wrong"] or not _reads_only(call["name"], call["args"], username) or not _b19_still_allowed(username, call["name"]):
        return None
    args = dict(call["args"])
    if call["name"] == "web_fetch" and _link_gate(args, username, conv_id, messages, turn, None, None, quiet=True) is not None:
        return None
    if call["name"] in _cx_tool_names(username) and _cx_gate(call["name"], args, username, conv_id, turn, None, None) is not None:
        return None
    return _Lookup(call["name"], args, username, conv_id)


def _lookups_early(written, running, names, defs, username, conv_id, messages, turn):
    """While the model writes: begins what is written completely, up to the first call that could change something."""
    order = sorted(written)
    for place, idx in enumerate(order):
        if idx in running:
            if running[idx] is None:
                return
            continue
        if len(written[idx]["arguments"]) > 4000:       # no lookup is that long, and the text of a file is not checked with every piece
            return
        text = written[idx]["arguments"].strip()
        # Nothing can follow the last bracket. An empty object may only be how a provider begins.
        if len(running) >= _TOGETHER_MOST or not text.endswith("}") or len(text) < 3 and place == len(order) - 1:
            return
        try:
            if not isinstance(json.loads(text), dict):
                return
        except ValueError:
            return
        call = _calls_read([dict(written[idx])], names, defs)[0]
        # A call that fails or is written once more must not reach another server twice.
        running[idx] = None if call["name"].startswith("mcp__") or call["name"] == "read_more" or call["name"] not in names else \
            _lookup_begin(call, username, conv_id, messages, turn)
        if running[idx] is None:
            return


def _lookups_start(calls, first, username, conv_id, messages, turn, running):
    """Everything from here to the next call that has to wait for its turn runs now."""
    for n in range(first, min(len(calls), first + _TOGETHER_MOST)):
        if calls[n]["args"] is None or not _reads_only(calls[n]["name"], calls[n]["args"], username):
            break
        if n > first and n not in running:
            begun = _lookup_begin(calls[n], username, conv_id, messages, turn)
            if begun is not None:
                running[n] = begun


def _pace(before, asked, first, last, use, characters):
    """How fast the model reads and writes right now: seconds for one token of each, and what one more round would take.
    Measured with every request and never stored, because a server that is busy now may be free in a minute."""
    before = before or {"read": 0.0, "write": 0.0}
    if first is None:
        return dict(before, round=before.get("round", 15.0))
    use = use or {}
    wait, prompt, cached = max(first - asked, 0.001), use.get("in") or 0, use.get("cached") or 0
    read, wrote = max(prompt - cached, 1) if prompt else 0, use.get("out") or characters // 4

    def mixed(old, new):        # the newest counts most
        return old if new <= 0 else new if old <= 0 else (old + 2 * new) / 3
    out = {"write": mixed(before["write"], (last - first) / wrote if wrote > 1 else 0),
           # The time until the first word is also the way there and the queue. Little text says little about reading.
           "read": mixed(before["read"], wait / read if read >= 200 else 0)}
    again = 200 if not prompt or cached else prompt + 200           # without a cache it reads everything again
    out["round"] = (out["read"] * again if out["read"] else wait) + out["write"] * min(max(wrote, 60), 800)
    return out


def _lookups_wait(running, cancel, pace):
    """Until all are done, or going on without the rest is better. One more round costs time, too: a slow model waits longer
    for a result than a fast one."""
    cost = (pace or {}).get("round", 15.0)
    others, alone = min(max(cost, 5.0), 45.0), min(max(3 * cost, 20.0), 90.0)
    begun, came, seen = time.time(), None, 0
    while not (cancel is not None and cancel.is_set()):
        done = sum(1 for r in running if r.over.is_set())
        if done > seen:
            seen, came = done, time.time()
        now = time.time()
        if done == len(running) or came is not None and now - came >= others or now - begun >= alone:
            return
        next(r for r in running if not r.over.is_set()).over.wait(0.05)


def _slow_put(run):
    """The model goes on without this one. None if too many are running already."""
    with _SLOW_LOCK:
        if sum(1 for r in _SLOW.values() if r.user == run.user and r.conv == run.conv and not r.over.is_set()) >= _SLOW_MOST:
            return None
        for key in [k for k, r in _SLOW.items() if r.over.is_set()][:max(0, len(_SLOW) - _SLOW_KEPT)]:
            del _SLOW[key]
        _SLOW[run.id] = run
    return ("Still running, id %s. Go on with what you have. read_more(id=\"%s\") waits for the result. If you answer without it, say what is "
            "missing; the result then comes to the chat by itself." % (run.id, run.id))


def _slow_of(username, conv_id):
    with _SLOW_LOCK:
        return [r for r in _SLOW.values() if r.user == username and r.conv == conv_id]


def _slow_find(args, username, conv_id):
    wanted = str((args or {}).get("id") or "").strip()
    return next((r for r in _slow_of(username, conv_id) if r.id == wanted), None)


def _slow_open(run, username, conv_id, cancel=None):
    """read_more for something that is still running."""
    run.told, until = True, time.time() + _SLOW_WAIT
    while not run.over.wait(0.2):
        if time.time() > until or cancel is not None and cancel.is_set():
            run.told = run.over.is_set()
            return "Still running for %d seconds. Do something else first, or answer: the result then comes to the chat by itself." % (time.time() - run.begun)
    try:
        return run.result()
    except Exception as problem:
        return "Error: %s" % problem


def _slow_news(username, conv_id):
    """Said once, with the result of another tool."""
    done = [r for r in _slow_of(username, conv_id) if r.over.is_set() and not r.told]
    for r in done:
        r.told = True
    return "".join('\n[NOIR: %s is done: read_more(id="%s")]' % (r.about(), r.id) for r in done)


def _slow_list(username, conv_id):
    rows = ["%s: %s, %s" % (r.id, r.about(), "done" if r.over.is_set() else "still running") for r in _slow_of(username, conv_id)]
    with _MORE_LOCK:
        rows += ["%s: %d characters, begins with %r" % (k, len(m["text"]), m["text"].strip()[:80]) for k, m in _MORE.items()
                 if m["username"] == username and m["conv"] == conv_id]
    return "\n".join(rows) or "Nothing is running, and no long results are kept."


def _slow_after(live, stopped):
    """After an answer: what nobody asked for comes to the chat when it is done. Stopped, or where nobody waits: it is forgotten."""
    username, conv_id = live["user"], live["conv"]
    mine = [r for r in _slow_of(username, conv_id) if not r.told]
    if not mine:
        return
    if stopped or live["kind"] not in ("chat", "loop") or not username or _is_share_principal(username):
        with _SLOW_LOCK:
            for r in mine:
                _SLOW.pop(r.id, None)
        return
    Thread(target=_slow_watch, args=(live, username, conv_id), name="lookups", daemon=True).start()


def _slow_watch(live, username, conv_id):
    live["still"].wait(600)
    until = time.time() + _SLOW_LIMIT
    while time.time() < until:
        with _go_lock:
            if any(other["conv"] == conv_id for other in _go_live):
                return          # another answer has begun: it gets to know, or its end does this again
        mine = [r for r in _slow_of(username, conv_id) if not r.told]
        if not mine or _ha_on() and not _ha_active():
            return
        done = [r for r in mine if r.over.is_set()]
        if done:
            for r in done:
                r.told = True
            _u44_cycle({"id": "late-" + uuid.uuid4().hex[:8], "owner": username, "conv_id": conv_id, "cycles_done": 1, "max_cycles": 1, "late": True,
                        "prompt": "\n".join('%s (read_more id="%s")' % (r.about(), r.id) for r in done)
                                  + "\n\nThis is done now. Open it, and then finish in a few words what you could not say before."})
            _SLOW_CAME[conv_id] = time.time()
            while len(_SLOW_CAME) > 200:
                _SLOW_CAME.pop(next(iter(_SLOW_CAME)))
            return              # the end of that answer looks after the rest
        time.sleep(1)


LOG_CATALOG["chat.lookup.slow"] = ("verbose", "info", "A lookup took long and went on in the background", "tool")
