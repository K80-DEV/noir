# Test and reading ahead for a server of one's own. A part of NOIR: noir.py says how the parts belong together.

# ── A server of one's own: a test that finds out what it remembers, and what NOIR does because of it ──
_SV_LOCK = threading.Lock()
_SV_RUN = {}                # user -> {"step", "error"}
_SV_THINGS = ("lamp", "table", "clock", "chair", "mirror", "carpet", "shelf", "vase", "piano", "bench")
_SV_COLOURS = ("blue", "green", "red", "yellow", "white", "black", "brown", "grey")
_SV_TOOLS = [{"type": "function", "function": {"name": "read_note", "description": "Reads one of the user's notes. Not needed for lists in the chat.",
              "parameters": {"type": "object", "properties": {"name": {"type": "string", "description": "Name of the note"}}, "required": ["name"]}}}]


def _sv_home(address):
    """True for this computer, a home network or a VPN. A name counts only if it cannot be on the internet."""
    try:
        host = (urllib.parse.urlsplit(address).hostname or "").lower()
    except ValueError:
        return False
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return bool(host) and ("." not in host or host.endswith((".local", ".lan", ".home.arpa", ".internal", ".ts.net")))
    return ip.is_loopback or ip.is_link_local or ip.is_private and not ip.is_unspecified or ip.version == 4 and ip in ipaddress.ip_network("100.64.0.0/10")


def _sv_state(username):
    try:
        state = json.loads(get_setting("server_tuning", "", username) or "{}")
        return state if isinstance(state, dict) else {}
    except ValueError:
        return {}


def _sv_save(username, address, **new):
    with _SV_LOCK:
        state = _sv_state(username)
        state[address] = dict(state.pop(address, None) or {}, **new)
        set_setting("server_tuning", json.dumps(dict(list(state.items())[-20:])), username)


# What the user can choose for a server. "own" = the user picks from _SV_PICKS.
_SV_ENGINES = ("auto", "strata", "llama", "api", "own", "off")
_SV_PICKS = ("steady", "thinking", "ahead", "side")


def _sv_engine(mine):
    """The choice. Up to 0.8.7.7 there was only a switch."""
    if mine.get("engine") in _SV_ENGINES:
        return mine["engine"]
    return "off" if mine.get("auto") is False else "auto"


def _sv_plan(cfg, username):
    """on = NOIR adapts to this server. ahead = it reads while the user types. thinking = earlier thinking goes back.
    side = titles and the like leave what it remembers alone. runs = the engine, if it is known: strata or llama."""
    out = {"on": False, "check": None, "ahead": False, "thinking": False, "side": False, "engine": "auto", "runs": None}
    if not cfg or cfg.get("provider") not in ("ollama", "custom") or not username:
        return out
    # Whoever chats with the key of somebody else gets what that one chose.
    mine = _sv_state(username).get(cfg.get("base")) or _sv_state(cfg.get("username") or username).get(cfg.get("base")) or {}
    check, chosen, engine = mine.get("check"), get_setting("warm_up", "", username) == "on", _sv_engine(mine)
    runs = engine if engine in ("strata", "llama") else (check or {}).get("engine")
    out.update(engine=engine, runs=runs, check=check)
    if engine in ("off", "api"):
        return out
    if engine == "own":
        picks = mine.get("picks") or []
        out.update(on="steady" in picks, ahead="ahead" in picks, thinking="thinking" in picks, side="side" in picks)
        return out
    out["on"] = engine != "auto" or mine.get("auto") is True or _sv_home(cfg.get("base") or "")
    out["side"] = out["on"] and runs == "strata"
    chosen = chosen or engine != "auto"          # both of them remember a chat, unless a test says otherwise
    if out["on"] and check:
        out["thinking"] = not check["keeps"] and check["keeps_with_thinking"]
        out["ahead"] = check["keeps"] or out["thinking"]
    else:
        out["ahead"] = out["on"] and chosen
    return out


def _sv_extra(cfg, side=False):
    """What goes along with a request, because the engine understands it. side = nothing will continue this request."""
    plan = _sv_plan(cfg, cfg.get("username"))
    out = {}
    if side and plan["side"] and plan["runs"] != "llama":
        out["strata_checkpoint"] = False         # the chat stays in the memory of the server
    if plan["thinking"] and plan["runs"]:
        out["chat_template_kwargs"] = dict(_SV_KEEP)
    if plan["on"] and plan["runs"] == "llama":
        out["cache_prompt"] = True
    return out


# Some chat templates drop the thinking of earlier answers, unless they are told to keep it. The names differ.
_SV_KEEP = {"preserve_thinking": True, "preserve_reasoning": True}


def _sv_who(cfg):
    """Which engine answers there: strata, llama or None."""
    root = re.sub(r"/v1/?$", "", cfg["base"])
    for path in ("/props", "/v1/models"):
        try:
            with _provider_urlopen(cfg, urllib.request.Request(root + path, headers=model_headers(cfg)), timeout=10) as resp:
                told = json.loads(resp.read(1000000))
        except (OSError, ValueError, http.client.HTTPException):
            continue
        if not isinstance(told, dict):
            continue
        models = [m for m in told.get("data") or [] if isinstance(m, dict)]
        if str(told.get("build_info") or "").startswith("Strata") or any(m.get("owned_by") == "strata" for m in models):
            return "strata"
        if any(m.get("owned_by") == "llamacpp" for m in models) or path == "/props" and told.get("build_info") and "default_generation_settings" in told:
            return "llama"
    return None


def _sv_thoughts(conv_id, cfg, username):
    """The thinking of earlier answers, if the server needs it to recognise the chat. Answers with tool calls look different anyway."""
    if not _sv_plan(cfg, username)["thinking"]:
        return {}
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        return dict(db.execute("SELECT id, reasoning FROM messages WHERE conv_id=? AND role='assistant' AND compacted_at IS NULL"
                               " AND (tool_calls IS NULL OR id IN (SELECT message_id FROM turn_steps))"
                               " AND length(trim(coalesce(reasoning,''))) > 0", (conv_id,)).fetchall())


def _sv_ask(cfg, messages, tokens, tools=True, on_first=None, keep=False):
    """One request. Returns the time to the first word, what was written, and the figures of the server."""
    payload = {"model": cfg["model"], "messages": [{"role": "system", "content": "You are a helpful assistant."}] + messages, "stream": True, "max_tokens": tokens}
    if tools:
        payload.update(tools=_SV_TOOLS, tool_choice="auto")
    if keep:
        payload["chat_template_kwargs"] = dict(_SV_KEEP)
    start, first, last, count, use, text, thought = time.monotonic(), None, 0, 0, None, [], []
    with _open_model(cfg, payload, timeout=600) as resp:
        for chunk in _iter_oai_chunks(resp, lambda: next(resp, None)):
            if chunk.get("error"):
                raise RuntimeError(str(chunk["error"])[:300])
            if chunk.get("usage"):
                use = _usage_read(chunk["usage"], use)
            delta = ((chunk.get("choices") or [{}])[0]).get("delta") or {}
            thinks, says = delta.get("reasoning_content") or delta.get("reasoning") or "", delta.get("content") or ""
            if thinks or says or delta.get("tool_calls"):
                last, count = time.monotonic(), count + 1
                thought.append(thinks)
                text.append(says)
                if first is None:
                    first = last
                    if on_first:
                        on_first()
    end = time.monotonic()
    use = use or {"in": None, "cached": None, "out": None}
    return {"wait": max(0.001, (first or end) - start), "text": "".join(text), "thought": "".join(thought), "in": use["in"], "cached": use["cached"],
            "out": use["out"] or count, "writes": last - first if first else 0, "at": first or end, "end": end}


def _sv_quick(later, first):
    # Some servers report 0 although they do reuse it, so the clock may say yes as well.
    return bool(later["cached"] is not None and later["in"] and later["cached"] * 2 >= later["in"]) or later["wait"] * 2 < first["wait"]


def _sv_check(cfg, step=lambda text: None):
    """Sends invented text only. The same steps as in the Android app."""
    pick, engine = random.Random(), _sv_who(cfg)

    def user(text):
        return {"role": "user", "content": text}

    def pair(lines, thinking=False, tools=True):
        """A long text and a question, then the answer and one more question, as in a real chat."""
        book = "".join("%d. The %s %s costs %d coins and stands in room %d.\n" % (
            pick.randrange(10000), pick.choice(_SV_COLOURS), pick.choice(_SV_THINGS), pick.randrange(900), pick.randrange(99)) for _ in range(lines))
        start = [user(book + "\nIn one sentence: what is this list about?")]
        keep = bool(thinking and engine)
        first = _sv_ask(cfg, start, 120, tools, keep=keep)
        answer = {"role": "assistant", "content": first["text"].strip() or "It is a list of things and their prices."}
        if thinking and first["thought"]:
            answer["reasoning_content"] = first["thought"]
        request = start + [answer, user("Thank you. Which thing comes first?")]
        step("Asking a second question…")
        later = _sv_ask(cfg, request, 8, tools, keep=keep)
        return {"first": first, "later": later, "request": request, "keep": keep, "keeps": _sv_quick(later, first), "size": len(book) // 4}

    step("Waking the model…")
    _sv_ask(cfg, [user("Say hello.")], 8)       # a server may have to load the model first
    step("Reading a long text…")
    normal = pair(150)
    if normal["first"]["wait"] < 0.8 and normal["later"]["cached"] is None:
        normal = pair(600)
    lines, thinking, bare, sometimes = 150 if normal["size"] < 5000 else 600, None, None, False
    if not normal["keeps"]:
        step("Looking for the reason…")
        if normal["first"]["thought"].strip():
            thinking = pair(lines, thinking=True)
        if not (thinking and thinking["keeps"]):
            bare = pair(lines, tools=False)
        if not any(p and p["keeps"] for p in (thinking, bare)):
            # With two slots, for example one on each card, a chat may land on the one that does not know it.
            sometimes = any(_sv_quick(_sv_ask(cfg, normal["request"], 8), normal["first"]) for _ in range(3))
    good, after = next((p for p in (normal, thinking) if p and p["keeps"]), None), False
    if good:
        step("Asking something else in between…")
        _sv_ask(cfg, [user("Name one colour. %d" % pick.randrange(100000))], 8, tools=False)
        after = _sv_quick(_sv_ask(cfg, good["request"], 8, keep=good["keep"]), good["first"])
    step("Asking two things at once…")
    begun, long = threading.Event(), {}

    def count():
        try:
            long.update(_sv_ask(cfg, [user("Count from 1 to 200, with a comma between the numbers.")], 160, tools=False, on_first=begun.set))
        except Exception as err:
            long["error"] = err
        finally:
            begun.set()
    other = threading.Thread(target=count, name="server-check", daemon=True)
    other.start()
    begun.wait(600)
    short = _sv_ask(cfg, [user("Say yes.")], 4, tools=False)
    other.join(600)
    if "end" not in long:
        raise long.get("error") or RuntimeError("no answer")
    first = normal["first"]
    return {"at": int(time.time()), "model": cfg["model"], "engine": engine, "tokens": first["in"] or normal["size"], "first": round(first["wait"], 3),
            "next": round(normal["later"]["wait"], 3), "keeps": normal["keeps"], "keeps_with_thinking": bool(thinking and thinking["keeps"]),
            "keeps_without_tools": bool(bare and bare["keeps"]), "keeps_sometimes": sometimes, "keeps_after_other": after,
            "together": short["at"] < long["end"], "writes": round((first["out"] - 1) / first["writes"], 1) if first["writes"] > 0 and first["out"] >= 8 else None}


def _sv_found(plan):
    """The result in plain sentences."""
    c = plan["check"]
    if not c:
        return []

    def number(value):
        return "%.1f" % value if value < 10 else "%d" % value
    out = ["Tested with %s: it reads about %d and writes about %s tokens per second." % (c["model"], c["tokens"] / max(c["first"], 0.001), number(c["writes"]) if c["writes"] else "?")]
    if c.get("engine"):
        out.append("It is %s." % {"strata": "Strata", "llama": "llama.cpp"}[c["engine"]])
    if c["keeps"]:
        out.append("It remembers the chat: %s s for the first answer, %s s for the next one." % (number(c["first"]), number(c["next"])))
    elif c["keeps_with_thinking"]:
        out.append("It remembers the chat only if it gets its earlier thinking back. " + ("NOIR now does that." if plan["thinking"] else "NOIR does that when the optimisation is on."))
    elif c["keeps_without_tools"]:
        out.append("It remembers the chat only without tools. That is a limit of the server. An update of it may help, or switching tools off if you do not need them.")
    elif c["keeps_sometimes"]:
        out.append("It remembers the chat only now and then. It has several slots, for example one on each graphics card, and does not always pick the one that knows "
                   "the chat. Start it with a single slot (parallel 1) so that both cards work on the same chat.")
    else:
        out.append("It reads the whole chat again every time: %s s, then %s s. Look for a prompt or prefix cache in the settings of the server." % (number(c["first"]), number(c["next"])))
    if (c["keeps"] or c["keeps_with_thinking"]) and not c["keeps_after_other"]:
        out.append("It forgets the chat when something else is asked in between. More slots, a larger cache or another server for small jobs help.")
    out.append("It answers several requests at the same time." if c["together"] else "It answers one request after the other.")
    if not plan["on"] and plan.get("engine", "auto") == "auto":
        out.append("Is this your own server? Then choose its engine above.")
    return out


def _sv_view(username):
    cfg, _ = model_config(username)
    own, plan = bool(cfg and cfg["provider"] in ("ollama", "custom")), _sv_plan(cfg, username)
    run = _SV_RUN.get(username) or {}
    mine = _sv_state(username).get(cfg["base"]) or {} if own else {}
    now = [name for name, on in (("steady", plan["on"]), ("thinking", plan["thinking"]), ("ahead", plan["ahead"]), ("side", plan["side"])) if on]
    return {"own": own, "on": plan["on"], "engine": plan["engine"], "picks": mine.get("picks") or [], "now": now, "found": _sv_found(plan), "step": run.get("step"), "error": run.get("error")}


def _sv_change(username, body):
    """Switches the optimisation, or starts the test. Returns what is wrong, or None."""
    cfg, why = model_config(username)
    if _is_share_principal(username):
        return "Guests cannot do this."
    if cfg is None or cfg["provider"] not in ("ollama", "custom"):
        return why or "This is only for a server of your own. Save it as Ollama or Custom first."
    plan = _sv_plan(cfg, username)
    if "engine" in body or "picks" in body:
        engine, picks = body.get("engine"), body.get("picks")
        if engine not in _SV_ENGINES or picks is not None and (not isinstance(picks, list) or any(x not in _SV_PICKS for x in picks)):
            return "Choose one of the offered optimisations."
        new = {} if picks is None else {"picks": [x for x in _SV_PICKS if x in picks]}
        if engine == "auto":
            new["auto"] = None          # the address decides again
        elif engine == "own" and picks is None and not (_sv_state(username).get(cfg["base"]) or {}).get("picks"):
            new["picks"] = [x for x, on in (("steady", plan["on"]), ("thinking", plan["thinking"]), ("ahead", plan["ahead"]), ("side", plan["side"])) if on]
        _sv_save(username, cfg["base"], engine=engine, **new)
    if body.get("test") is not True:
        return None
    with _SV_LOCK:
        if (_SV_RUN.get(username) or {}).get("step"):
            return "The test is already running."
        run = _SV_RUN[username] = {"step": "Waking the model…", "error": None}

    def test():
        try:
            found = _sv_check(cfg, lambda text: run.update(step=text))
            _sv_save(username, cfg["base"], check=found)
        except urllib.error.HTTPError as err:
            run["error"] = "The server refused the test (HTTP %d)%s" % (err.code, _model_error_reason(err, cfg))
        except Exception as err:
            log.info("server check: %s", type(err).__name__)
            run["error"] = "The test did not work: %s" % (str(err)[:200] or type(err).__name__)
        finally:
            run["step"] = None
    threading.Thread(target=test, name="server-check", daemon=True).start()
    return None


HELP_INDEX.append(("own-server", "Your own model server", "Strata, llama.cpp, Ollama and others: a test, and what makes them faster"))
HELP_BODIES["own-server"] = """
<p>Before a model answers, its server has to read the whole chat. Good servers remember what they have read, so with every new message they read only what was added. When that does not work, long chats become slow.</p>
<h2>The test</h2>
<p>Choose your server under <b>Settings &rarr; AI model</b>, save it, and click <b>Test my server</b>. NOIR sends an invented list several times and measures the time to the first word. Nothing from your chats is used. It takes about ten times as long as your server needs to read a few pages. Best while nobody else is using it.</p>
<h2>Which engine</h2>
<ul>
<li><b>Automatic:</b> addresses at home or in a VPN count as your own server, everything else as a paid service. The test also finds out whether it is Strata or llama.cpp.</li>
<li><b>Strata:</b> NOIR reads ahead while you type. Titles, summaries and translations tell Strata not to remember them (<code>strata_checkpoint</code>), so your chat stays in its memory. When thinking goes back, Strata is told to keep it.</li>
<li><b>llama.cpp:</b> the same, but it has no such switch for side jobs. Give it a second slot or a larger <code>--cache-ram</code> if titles push the chat out. Also right for servers built on it, such as LM Studio.</li>
<li><b>API:</b> for paid services, also behind a proxy at home such as LiteLLM. NOIR never reads ahead and sends no earlier steps, because every word costs money.</li>
<li><b>Custom:</b> you choose each optimisation yourself.</li>
<li><b>Off:</b> none of them.</li>
</ul>
<h2>What NOIR then does by itself</h2>
<ul>
<li><b>It remembers the chat:</b> NOIR lets it read ahead while you type.</li>
<li><b>Only with its earlier thinking:</b> some engines cannot go back within what they have read. NOIR then sends the thinking of earlier answers along, so that nothing has changed.</li>
<li><b>It does not remember it:</b> NOIR does not read ahead, because the server would do everything twice.</li>
</ul>
<p>If your own server has a public address, choose its engine yourself. Test again after you have changed the engine or the model.</p>
<h2>What you can do</h2>
<ul>
<li><b>Two graphics cards:</b> let both work on one model with a single slot. With one slot per card, a chat can land on the card that does not know it, and everything is read again. Two slots are good if several people write at the same time and the server sends each chat to the slot that knows it.</li>
<li><b>It forgets the chat after other questions:</b> titles and summaries push it out. Choose another model or server for them, or give yours more slots or a larger cache.</li>
<li><b>Only without tools:</b> look for an update of the server.</li>
<li><b>It reads everything every time:</b> look in its settings for a prompt or prefix cache.</li>
</ul>
<h2>Finding the fastest settings</h2>
<p><code>tools/tune_server.py</code> comes with NOIR. It starts your own server command again and again with other settings, measures reading and writing, and writes the fastest command to a start script. It is made for one card and for several different cards that are not linked. Stop your normal server first. For llama.cpp it knows by itself what to try:</p>
<pre>python3 tools/tune_server.py -- ./llama-server -m model.gguf -c 65536</pre>
<p>For Strata, give it your run config. It tries the settings for several cards that Strata leaves off, such as where the model is cut between them, and writes a new config. Yours stays as it is, and nothing in Strata is changed, so updates do no harm:</p>
<pre>python3 tools/tune_server.py --strata strata-qwen4.json --folder STRATA/terminal</pre>
<p>For other servers, name what to try. Without <code>--try</code> it shows which options your version has:</p>
<pre>python3 tools/tune_server.py --try "NAME: --option 1 | --option 2" -- ./server --port {port}</pre>
"""


# ── Reading ahead: the user's own model server reads the chat while the user is still typing ──
_WARM = {}                  # chat -> the last message that was read
_WARM_LOCK = threading.Lock()


def _warm_up(username, conv_id, allow_tools):
    """True if it started. Only for servers that cost nothing per word."""
    if not _valid_conv_id(conv_id):
        return False
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        db.row_factory = sqlite3.Row
        if db.execute("SELECT 1 FROM conversations WHERE id=? AND user_id=?", (conv_id, username)).fetchone() is None:
            return False
        rows = db.execute("SELECT id, role, content, attachments, stopped FROM messages WHERE conv_id=? AND role IN ('user','assistant')"
                          " AND compacted_at IS NULL AND length(trim(content)) > 0 ORDER BY ts, rowid", (conv_id,)).fetchall()
    cfg, _ = model_config(username, override=_f21_conv_override(conv_id))
    if cfg is None or not rows or conv_id in _STREAMS or not _sv_plan(cfg, username)["ahead"]:
        return False
    if messages_token_count([dict(r) for r in rows]) + _est_prompt_tokens(username) > ctx_budget(username, cfg) * compaction_threshold_for(username):
        return False        # it is summed up first, which changes everything
    with _WARM_LOCK:
        if _WARM.get(conv_id) == rows[-1]["id"]:
            return False
        _WARM[conv_id] = rows[-1]["id"]
        while len(_WARM) > 200:
            _WARM.pop(next(iter(_WARM)))

    def run():
        try:
            tools = effective_tool_names(username)
            messages = build_api_messages(conv_id, rows, cfg, username=username, tool_names=tools, tools_allowed=allow_tools)
            agent_loop(messages, cfg, lambda *a: None, username=username, allow_tools=allow_tools, tool_names=tools, conv_id=conv_id, warm=True)
        except Exception as err:
            log.info("reading ahead did not work: %s", type(err).__name__)
    threading.Thread(target=run, name="warm-up", daemon=True).start()
    return True
