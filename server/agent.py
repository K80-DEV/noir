# The agent loop. A part of NOIR: noir.py says how the parts belong together.

# ─── Agent Loop (with tool calling, live streaming, visible reasoning) ───────
_SSE_LOCK = Lock()
# SSE comment heartbeat. First-token silence on a cold
# provider (local prefill = up to minutes of dead air) let mobile/browser
# clients abandon /api/chat before any data arrived. Comment lines are
# invisible to every SSE parser in the house (client recon: a
# line starting with ':' falls through the dispatcher untouched) and to any
# spec-compliant EventSource. Comments are connection bytes ONLY: never
# recorded, never replayed on re-attach. honored: the pinger touches no
# global lock - only its own connection's write lock.
SSE_PING_SECONDS = 12.0


def _p26_pinger(wfile, wlock, stop):
    while not stop.wait(SSE_PING_SECONDS):
        try:
            with wlock:
                wfile.write(b": ping" + chr(10).encode() * 2)
                wfile.flush()
        except Exception:
            return  # connection gone; the owning handler will notice too

KEEP_GOING_CUT = 12        # how often in a row one turn goes on after the output limit without getting any further
KEEP_GOING_PART = 200      # characters; less than this is not worth a request of its own
KEEP_GOING_SAID = 1        # how often in a row the AI is reminded that it only announced something
_DONE_WORD = "[done]"
# What it is about to do has to be work, and the verb has to be right there. "I'll be right here", "Let's do it!" or "I'll keep a seat
# warm for the build" ends an answer like any other sentence.
_GOES_ON = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|now|next|first|then|alright|great|perfect|good|right|so|and|also|but)\b[\s,:;.!-]*)*(?:"
    r"(?:let me|let['\u2019]s|i['\u2019]ll|i will|time to|(?:i['\u2019]m|i am) (?:now )?going to)(?:\s+(?:now|just|also|first|then|next|quickly|quick|actually|carefully|go (?:ahead and|and)|start by|try to|(?:take|have|do|run) an?(?:other)?|closer|second|full|fresh))*\s+"
    r"(?:check|look(?! (?:forward|after))|inspect|examin|investigat|analy[sz]|review|verif|test|run\b|start|launch|search|find\b|fetch|download|upload|install|read\b|open|creat|write|updat|fix|edit|chang|add\b|remov|delet|move\b|cop(?:y|ie)|renam|build|compil|deploy|configur|set up|continu|proceed|pull|grab|query|list\b|scan|sort|convert|generat|calculat|send|save\b|call the|use the|go (?:through|over)|dig|gather|try|get (?:started|that|the|it|on it)|do (?:that|this|it) (?:now|next|first))"
    r"|(?:i['\u2019]m|i am) (?:now )?(?:checking|running|starting|looking(?! (?:forward|after))|reading|creating|writing|updating|fixing)\b|moving on\b|proceeding\b|continuing\b)", re.I)
_GOES_ON_OTHER = re.compile(
    r"^\W*(?:(?:ok(?:ay)?|now|next|first|then|alright|great|perfect|good|right|so|and|also|but)\b[\s,:;.!-]*)*(?:(?:jetzt |nun |als n\u00e4chstes )?(?:ich werde|werde ich|lass mich|ich (?:pr\u00fcfe|schaue|starte|mache|lese|schreibe))\b"
    r"|(?:ahora )?(?:voy a|d\u00e9jame|vamos a)\b|(?:maintenant,? )?(?:je vais|laisse[zs]?-moi)\b|(?:agora )?(?:vou|deixe?-me|deixa eu)\b|(?:adesso |ora )?(?:vado a|lasciami|procedo)\b)", re.I)
# In these languages the verb can come at the end.
_WORK_OTHER = re.compile(
    r"\b(?:pr\u00fcf|schau|les[et]|lies|schreib|such|\u00f6ffn|\u00e4nder|erstell|behe|install|f\u00fchr|mache? (?:das|es|mich|weiter)|seh"
    r"|revis|busc|le(?:er|o)\b|escrib|abr|cre[ao]|corr|ejecut|empez|comprob|mir[ao]"
    r"|v\u00e9rif|regard|cherch|lire|\u00e9cri|ouvr|cr\u00e9|lanc|ex\u00e9cut|commenc"
    r"|verific|procur|l(?:er|endo)\b|escrev|execut|come\u00e7|controll|cerc|legg|scriv|apr[io]|esegu|inizi)", re.I)
# Where nothing is being worked on. "I'll get the blankets" or "I'll check on you later" is no work.
_CLEAR_WORK = re.compile(
    r"\b(?:check|inspect|examin|investigat|analy[sz]|review|verif|test|run(?:ning)? (?:the|a|an|it|that|this|these|those|some|all)\b|search|look|fetch|download|upload|install|updat|fix|edit|delet|renam|build|compil|deploy|configur|set up|continu|proceed|query|scan|convert|calculat|moving on|get started|start (?:with|by)|write|writing|draft|creat|generat|call the|use the)", re.I)
_TO_SOMEBODY = re.compile(r"\b(?:check|look|test|fix|build|writ|draft|creat|updat|review|search)\w*(?:\s+(?:at|on|in on|after|to))?\s+(?:you|us|me|him|her)\b(?!r)", re.I)
_TO_SOMEBODY_OTHER = re.compile(r"\b(?:dir|dich|euch|uns|te|ti|vous|toi|voc[\u00ea]|nos|tu)\b", re.I)
# For these, the text itself can be what is still missing.
_WRITES = re.compile(r"\b(?:write|writing|draft|creat|generat|continu|proceed|moving on|calculat|convert|schreib|erstell|mache? weiter|escrib|\u00e9cri|escrev|scriv)", re.I)
_WAITS = re.compile(
    r"\?|\b(?:if you|when you|once you|whenever|as soon as you|after you|unless|let me know|tell me|your (?:reply|answer|go|ok|approval|call)|wait(?:ing)? (?:for|until)|be here|remember|"
    r"keep (?:that|this|it) in mind|wenn du|sobald du|falls|sag (?:mir )?bescheid|si (?:quieres|me|tu|vous)|cuando|quand|quando|se (?:quiser|vuoi))\b", re.I)


def _last_sentence(text):
    last = re.split(r"\n\s*\n|\n(?=\s*(?:[-*\u2022#]|\d+[.)]))", text.rstrip())[-1].strip()
    return re.split(r"(?<=[.!?\u3002\uff01\uff1f])\s+", last)[-1].strip(" *_`")


def _only_announced(text, working=True):
    """True if an answer ends with something the AI is about to do, although it called no tool for it.
    Where nothing is being worked on, it has to be clearly work. The same rules as in the app."""
    text = (text or "").rstrip()
    if not text or text.endswith("```"):
        return False
    sentence = _last_sentence(text)
    if _WAITS.search(sentence):
        return False
    return (sentence.endswith((":", "\uff1a"))
            or bool(_GOES_ON.match(sentence)) and (working or bool(_CLEAR_WORK.search(sentence)) and not _TO_SOMEBODY.search(sentence))
            or bool(_GOES_ON_OTHER.match(sentence) and _WORK_OTHER.search(sentence)) and (working or not _TO_SOMEBODY_OTHER.search(sentence)))


def _promises_text(text):
    """True if what comes after it can be meant for the user, and not only a tool call."""
    sentence = _last_sentence(text)
    return sentence.endswith((":", "\uff1a")) or bool(_WRITES.search(sentence))


_LIMIT_WORD = (r"(?:output|token|response|message|context|length|space|turn|step|reply|answer)s?(?:[ -](?:output|token|length|size|context|window|space))?[ -]"
               r"(?:budget|limit|constraint|allowance|capacity|window)s?")
_ENDS_FOR_ROOM = re.compile(
    r"\b(?:i|i['\u2019]m|i['\u2019]ve|i['\u2019]ll|my|this (?:turn|response|reply|message|step|session))\b[^.!?\n]{0,80}(?:"
    r"(?:reach|hit|ran out|run(?:ning)? (?:out|low|short)|exceed|exhaust|us(?:ed|ing) up|close to|near|due to|because of|given|out of|low on)[^.!?\n]{0,40}\b" + _LIMIT_WORD +
    r"|\b" + _LIMIT_WORD + r"[^.!?\n]{0,40}\b(?:reach|hit|exceed|exhaust|used up|running (?:out|low)|nearly|almost|spent))"
    r"|\b(?:due to|because of|given) (?:the |my )?" + _LIMIT_WORD + r"\b[^.!?\n]{0,60}\b(?:i|continue|stop|pause)\b"
    r"|\bich\b[^.!?\n]{0,80}\b(?:ausgabe|token|kontext|antwort)[- ]?(?:budget|limit|grenze|l\u00e4nge)", re.I)


_STOPS = re.compile(r"\b(?:continue|stop|pause|pick (?:it|this|that) up|(?:next|new) (?:message|turn|response|reply|session)|remaining|weiter|h\u00f6re|pausier)", re.I)
_NOT_FULL = re.compile(r"\b(?:nowhere|no longer|never|nothing|not|far|\w+n['\u2019]t)\b(?:\s+\w+){0,2}?\s+(?:near|close|from|hit|reach|run|ran|exceed|out)\b", re.I)


def _ends_for_room(text, working=True):
    """True if an answer ends because the AI thinks that it has no room left. Many chats are about limits, so where nothing is
    being worked on, it also has to say that it stops. The same rules as in the app."""
    text = (text or "").rstrip()
    end = text[-500:]
    found = None if text.endswith("```") else _ENDS_FOR_ROOM.search(end)
    return bool(found) and not _NOT_FULL.search(found.group()) and (working or bool(_STOPS.search(end[found.start():])))


def _repeats(before, part):
    """True if most of part was written before. A model that is stuck writes the same without end."""
    text = before + part
    starts = range(len(before), len(text) - 39, max(40, len(part) // 40))
    return len(starts) >= 4 and 10 * sum(text.find(text[i:i + 40]) < i for i in starts) >= 7 * len(starts)


def _turn_tokens(messages):
    """With what the AI wrote into its tool calls, such as whole files. It fills the context like any other text."""
    return messages_token_count(messages) + sum(estimate_tokens(c["function"].get("arguments") or "") for m in messages for c in m.get("tool_calls") or [])


def _drop_rounds(messages, start, keep=2):
    """The last resort when a turn does not fit any more: its old tool rounds go, except a list of what was called.
    Nothing before start is touched. True if something went."""
    rounds = [i for i in range(start, len(messages)) if messages[i].get("tool_calls")]
    if len(rounds) < keep + 2:
        return False
    first, edge = rounds[0], rounds[-keep]
    calls = ["%s %s" % (c["function"]["name"], (c["function"].get("arguments") or "")[:120])
             for m in messages[first:edge] for c in m.get("tool_calls") or []]
    head = messages[first]
    head["tool_calls"] = head["tool_calls"][:1]
    result = next(m for m in messages[first:edge] if m.get("tool_call_id") == head["tool_calls"][0]["id"])
    listed = [m["content"].partition(_DROPPED)[2].strip() for m in messages[first:edge]
              if m.get("role") == "tool" and str(m.get("content")).startswith(_DROPPED)]
    result["content"] = _DROPPED + "\n" + "\n".join(listed + calls)[-6000:]
    messages[first:edge] = [head, result]
    return True


_DROPPED = ("[NOIR removed the older steps of this turn to make room. They are done; do not start again. Look at the files or the state "
            "if you need details. What was called, oldest first:]")


def _says_again(before, text):
    """True if text brings nothing new after what was written before: only _DONE_WORD, or mostly the same once more."""
    if text.strip(" \t\r\n*_`.!").lower() in ("", _DONE_WORD, "done"):
        return True
    old, new = (re.sub(r"\W+", "", t.lower()) for t in (before, text))
    if len(new) < 5:
        return new in old
    pieces = {new[i:i + 5] for i in range(len(new) - 4)}
    return 2 * sum(p in old for p in pieces) >= len(pieces)


def _starts_over(before, text):
    """True if text begins like before did, instead of going on where that ended."""
    new = re.sub(r"\W+", "", text.lower())[:200]
    old = re.sub(r"\W+", "", before.lower())[:len(new) * 3 // 2]
    if min(len(new), len(old)) < 60:
        return False
    pieces = [new[i:i + 8] for i in range(len(new) - 7)]
    return 10 * sum(p in old for p in pieces) >= 6 * len(pieces)


def _keep_going_note(why, cut_tool=False):
    if why == "said":
        return ("[NOIR, not the user: Your turn is about to end because you called no tool, but you wrote that you would go on. "
                "Do it now by calling the tool. If nothing is left to do, or you need the user first, answer only %s.]" % _DONE_WORD)
    if why == "room":
        return ("[NOIR, not the user: You wrote that you stop because of a limit. There is no limit for the whole work: when an answer "
                "gets too long, NOIR lets you go on by itself, and old steps are shortened. So go on now by calling the next tool, until "
                "everything is finished. If nothing is left to do, or you need the user first, answer only %s.]" % _DONE_WORD)
    if why == "empty":
        return ("[NOIR, not the user: You ended your turn without writing an answer. Go on with the work if something is left, "
                "or write the answer now.]")
    if cut_tool:
        return ("[NOIR, not the user: You reached the output limit in the middle of a tool call, so it was not run. "
                "Do the same in smaller pieces, for example write a long file in several parts.]")
    return ("[NOIR, not the user: You reached the output limit. Go on exactly where you stopped, in the middle of the word if needed. "
            "Repeat nothing, and do not mention this.]")


def _shorten_tool_results(messages, keep=6):
    """Makes room within a turn: old results and long arguments shrink, the newest stay whole. True if something shrank."""
    tools = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    edge = tools[-keep] if len(tools) > keep else 0
    changed = False
    for m in messages[:edge]:
        text = m.get("content")
        if m.get("role") == "tool" and isinstance(text, str) and len(text) > 700:
            m["content"] = text[:500] + "\n[NOIR shortened this older result to save space. Call the tool again if you need all of it.]"
            changed = True
        for call in m.get("tool_calls") or []:
            if len(call["function"].get("arguments") or "") > 2000:
                call["function"]["arguments"] = json.dumps({"_shortened": call["function"]["arguments"][:300]})
                changed = True
    return changed


# What the model gets to see -------------------------------------------------
# Every character costs reading time, and on a server at home it is the user who waits. So a long result is cut in the
# middle and the rest stays within reach, and what comes back wrong from the model is repaired or explained instead of refused.
_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_TERMINAL_TOOLS = frozenset(("execute_shell", "sandbox_run", "ssh_run", "run_with_secret", "get_shell_job", "wait_for_job"))
_MORE_MAX, _MORE_BYTES = 300, 64 * 1024 * 1024
_MORE, _MORE_LOCK = collections.OrderedDict(), Lock()      # id -> what did not fit; only in memory, gone after a restart


def _tidy(text):
    """The output of a terminal without colours, without the steps of a progress bar and without the same line again and again."""
    out, again = [], 0
    for line in _ANSI.sub("", text).split("\n"):
        if "\r" in line:
            line = next((part for part in reversed(line.split("\r")) if part.strip()), "")
        line = line.rstrip()
        if out and line and line == out[-1]:
            again += 1
            continue
        if again:
            out.append("[the same line %d more times]" % again if again > 1 else out[-1])
            again = 0
        out.append(line)
    if again:
        out.append("[the same line %d more times]" % again if again > 1 else out[-1])
    return "\n".join(out)


def _fit(text, most, username=None, conv_id=None, outside=False, more=True):
    """A result that is too long keeps its beginning and its end, where errors stand. read_more opens the rest."""
    if len(text) <= most:
        return text
    head, tail = most * 2 // 3, most // 4
    line = text.rfind("\n", head // 2, head)
    head = line + 1 if line > 0 else head
    start = len(text) - tail
    line = text.find("\n", start, start + tail // 2)
    start = line + 1 if line > 0 else start
    if not more:
        return "%s\n[NOIR left out %d of %d characters here]\n%s" % (text[:head], start - head, len(text), text[start:])
    key = "r" + uuid.uuid4().hex[:8]
    with _MORE_LOCK:
        _MORE[key] = {"username": username, "conv": conv_id, "text": text[:_MORE_BYTES // 8], "outside": outside}
        while len(_MORE) > _MORE_MAX or len(_MORE) > 1 and sum(len(m["text"]) for m in _MORE.values()) > _MORE_BYTES:
            _MORE.popitem(last=False)
    return "%s\n[NOIR left out %d of %d characters here. read_more(id=\"%s\", offset=%d) goes on, read_more(id=\"%s\", find=\"word\") searches.]\n%s" % (
        text[:head], start - head, len(text), key, head, key, text[start:])


def _more_of(args, username, conv_id):
    with _MORE_LOCK:
        kept = _MORE.get(str((args or {}).get("id") or "").strip())
    # Somebody else's result is as unknown as one that is gone.
    return kept if kept and kept["username"] == username and kept["conv"] == conv_id else None


def _tool_read_more(args, username=None, conv_id=None):
    if not str(args.get("id") or "").strip():
        return _slow_list(username, conv_id)
    slow = _slow_find(args, username, conv_id)
    if slow is not None:
        return _slow_open(slow, username, conv_id)
    kept = _more_of(args, username, conv_id)
    if kept is None:
        return "Error: this result is no longer kept. Call the tool again that gave it."
    text, find = kept["text"], str(args.get("find") or "")
    if find:
        rows, at = [], text.lower().find(find.lower())
        while at >= 0 and len(rows) < 30:
            a, b = text.rfind("\n", 0, at) + 1, text.find("\n", at)
            b = len(text) if b < 0 else b
            rows.append("%d: %s" % (a, text[max(a, at - 200):min(b, at + 200)]))
            at = text.lower().find(find.lower(), b)
        return "\n".join(rows + (["(more lines have it - search for something rarer)"] if at >= 0 else [])) or "Nothing in it contains %r." % find
    offset = _p1i_bint(args.get("offset"), 0, 10 ** 9, 0)
    piece = text[offset:offset + _result_max(username, conv_id) - 200]
    if not piece:
        return "That is the end: it has %d characters." % len(text)
    end = offset + len(piece)
    return piece + ("\n[%d of %d characters. Go on with offset=%d.]" % (end, len(text), end) if end < len(text) else "\n[the end]")


def _result_max(username, conv_id=None):
    return _lg_options(username, conv_id)["result"] if username else _LG_DEFAULT["result"]


def _args_read(text):
    """The arguments of a call as a dict, also if the JSON has one of the usual small mistakes. None if it cannot be read."""
    text = (text or "").strip()
    if not text:
        return {}
    if text.startswith("```"):
        text = re.sub(r"^```\w*\s*|\s*```$", "", text)
    for attempt in (lambda: json.loads(text, strict=False),
                    lambda: json.loads(re.sub(r",(\s*[}\]])", r"\1", text), strict=False) if '"' in text else None,
                    lambda: ast.literal_eval(text) if len(text) < 100000 else None):
        try:
            value = attempt()
            if isinstance(value, str):       # an object that was packed into a string
                value = json.loads(value, strict=False)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            continue
        if isinstance(value, dict):
            return value
    return None


_ARG_NAMES = {"path": ("file_path", "filepath", "filename", "file"), "command": ("cmd", "script"), "query": ("q", "search", "search_query"),
              "old_string": ("old_str", "old_text"), "new_string": ("new_str", "new_text"), "content": ("contents", "file_text"),
              "pattern": ("regex",), "url": ("link", "uri"), "workdir": ("cwd",)}


def _args_fit(args, schema):
    """Puts arguments under the names and into the types the tool knows. Returns what still is missing, or None."""
    fields = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(fields, dict) or not fields:
        return None
    for name in fields:
        if name not in args:
            other = next((o for o in _ARG_NAMES.get(name, ()) if o in args and o not in fields), None)
            if other:
                args[name] = args.pop(other)
    for name, value in list(args.items()):
        kind = fields[name].get("type") if isinstance(fields.get(name), dict) else None
        if not isinstance(value, str) or not isinstance(kind, str) or kind == "string":
            continue
        try:
            if kind == "boolean" and value.strip().lower() in ("true", "false"):
                args[name] = value.strip().lower() == "true"
            elif kind == "integer":
                args[name] = int(value)
            elif kind == "number":
                args[name] = float(value)
            elif kind in ("array", "object") and isinstance(json.loads(value), list if kind == "array" else dict):
                args[name] = json.loads(value)
        except ValueError:
            pass
    need = [n for n in schema.get("required") or [] if isinstance(n, str) and args.get(n) is None]
    if not need:
        return None
    return "Error: not run, because %s missing. It takes: %s. Send the whole call again." % (
        ", ".join(need) + (" is" if len(need) == 1 else " are"),
        ", ".join("%s%s (%s)" % (n, "" if n in (schema.get("required") or []) else ", optional",
                                 (f.get("type") if isinstance(f, dict) else None) or "any") for n, f in list(fields.items())[:20]))


def _tool_meant(name, names):
    """The tool a slightly wrong name stands for, or None. Whether it may run is decided later, as for every call."""
    def plain(n):
        return re.sub(r"^(functions?|tools?|default_api|noir)[.:/]+", "", str(n).strip()).replace("-", "_").lower()
    if name in names:
        return name
    same = [n for n in names if plain(n) == plain(name)]
    return same[0] if len(same) == 1 else None


def _tool_unknown(name, names):
    close = difflib.get_close_matches(str(name).lower(), sorted(names), 3, 0.5)
    return ("DENIED: there is no tool %r here, or it is switched off." % str(name)[:80]) + (" Similar: %s." % ", ".join(close) if close else "")


_MCP_DIRECT_MAX = 8000      # characters of definitions; with more than that, the model looks tools up instead
_MCP_LOOKUP = (("mcp_search_tools", "Find tools on the servers the user connected%s. Shows their exact names and what they take. Search before you say that something is not possible.",
                {"query": {"type": "string", "description": "Words for what you want to do. Empty: all of them"},
                 "offset": {"type": "integer", "description": "Skip this many"}}, []),
               ("mcp_call_tool", "Call a tool that mcp_search_tools found.",
                {"tool": {"type": "string", "description": "Its exact name"}, "arguments": {"type": "object", "description": "What it takes"}}, ["tool", "arguments"]))


def _mcp_many(username):
    """Whether this user's servers have so many tools that listing them all with every message would be a waste."""
    return len(json.dumps(_mcp_defs(username))) > _MCP_DIRECT_MAX


def _mcp_offer(username):
    """What the model is told about this user's MCP tools: all of them, or how to look them up."""
    defs = _mcp_defs(username)
    if len(json.dumps(defs)) <= _MCP_DIRECT_MAX:
        return defs
    count = collections.Counter(d["function"]["name"].split("__")[1] for d in defs)
    about = " (%s)" % ", ".join("%s: %d tools" % c for c in sorted(count.items()))
    return [{"type": "function", "function": {"name": n, "description": d % about if "%s" in d else d,
             "parameters": {"type": "object", "properties": p, "required": r}}} for n, d, p, r in _MCP_LOOKUP]


def _tool_mcp_search(args, username):
    words, rows = [w for w in re.split(r"\W+|_", str(args.get("query") or "").lower()) if w], []
    for n, d in enumerate(_mcp_defs(username)):
        f = d["function"]
        name, about, rest = f["name"].lower(), f["description"].lower(), json.dumps(f["parameters"]).lower()
        points = sum(4 * (w in name) + 2 * (w in about) + (w in rest) for w in words)
        if points or not words:
            rows.append((-points, n, f))
    rows.sort(key=lambda r: r[:2])
    offset = _p1i_bint(args.get("offset"), 0, 10 ** 6, 0)
    if not rows[offset:]:
        return "Nothing found. Try other words, or an empty query for the whole list."
    out, room = [], _result_max(username) - 300
    for _, _, f in rows[offset:offset + (8 if words else 60)]:
        line = "%s - %s" % (f["name"], f["description"]) + ("\n  takes: " + json.dumps(f["parameters"], ensure_ascii=False) if words else "")
        if out and sum(map(len, out)) + len(line) > room:
            break
        out.append(line)
    left = len(rows) - offset - len(out)
    return "\n".join(out) + ("\n(%d more: offset=%d)" % (left, offset + len(out)) if left > 0 else "")


def _calls_read(calls, names, defs):
    """What the model asks for, ready to run: name, arguments (None: unreadable) and what is wrong with them. Repairs what
    would make the next request fail: a server that writes the call into its prompt refuses arguments that are not JSON."""
    out = []
    for call in calls:
        name, args = _tool_meant(call["name"], names) or call["name"], _args_read(call["arguments"])
        try:
            strict = isinstance(json.loads(call["arguments"] or "{}"), dict)
        except ValueError:
            strict = False
        if not strict:
            call["arguments"] = json.dumps(args if args is not None else {"unreadable": call["arguments"][:300]}, ensure_ascii=False)
        if name == "mcp_call_tool" and name in names and args is not None and args.get("tool"):
            inner = args.get("arguments") if args.get("arguments") is not None else {}
            args = inner if isinstance(inner, dict) else _args_read(inner) if isinstance(inner, str) else None
            wanted = str(_args_read(call["arguments"])["tool"])
            name = _tool_meant(wanted, names) or wanted
        wrong = None if args is None or name not in names else _args_fit(args, defs.get(name) or {})
        out.append({"id": call["id"], "name": name, "args": args, "wrong": wrong,
                    "arguments": call["arguments"] if name != "mcp_call_tool" and name == call["name"] else json.dumps(args, ensure_ascii=False) if args is not None else call["arguments"]})
    return out


# Earlier answers with the steps that led to them. Without them the model does not know what it has already looked at, and
# a server that keeps what it has read finds a different chat than the one it knows.
def _steps_table(db):
    db.execute("CREATE TABLE IF NOT EXISTS turn_steps (message_id TEXT PRIMARY KEY, conv_id TEXT NOT NULL, service TEXT NOT NULL, steps TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_turn_steps ON turn_steps(conv_id)")
    db.execute("CREATE TRIGGER IF NOT EXISTS turn_steps_cleanup AFTER DELETE ON messages BEGIN DELETE FROM turn_steps WHERE message_id=OLD.id; END")
    db.execute("CREATE TRIGGER IF NOT EXISTS turn_steps_cleanup_chat AFTER DELETE ON conversations BEGIN DELETE FROM turn_steps WHERE conv_id=OLD.id; END")


def _steps_service(cfg):
    return "%s|%s" % (cfg.get("provider"), cfg.get("base"))


def _steps_wanted(username, conv_id, cfg):
    """Whether earlier steps go along. As a rule only to a server of one's own, because elsewhere they cost money."""
    if not username or not conv_id or not cfg or _is_share_principal(username):
        return False
    choice = _lg_options(username, conv_id)["steps"]
    # Anthropic and Gemini want signatures back that belong to one answer only.
    return cfg.get("provider") not in ("anthropic", "gemini") and (choice == "always" or choice == "own" and _sv_plan(cfg, username)["on"])


def _steps_done(messages):
    """The messages of a turn up to its last result. A call without a result would make the next request fail."""
    done, open_calls, good = [], set(), 0
    for m in messages:
        done.append(m)
        if m.get("role") == "assistant":
            if open_calls:
                break
            open_calls = {c["id"] for c in m.get("tool_calls") or []}
        elif m.get("role") == "tool":
            open_calls.discard(m.get("tool_call_id"))
            good = len(done) if not open_calls else good
    return done[:good]


def _steps_save(db, message_id, conv_id, username, cfg, turn):
    try:
        steps = _steps_done(turn) if _steps_wanted(username, conv_id, cfg) else []
        if not steps:
            return
        steps = json.loads(json.dumps(steps))
        for newest in (6, 2, 0):
            if len(json.dumps(steps)) > 200000:
                _shorten_tool_results(steps, newest)
        if len(json.dumps(steps)) <= 400000:
            db.execute("INSERT OR REPLACE INTO turn_steps (message_id, conv_id, service, steps) VALUES (?,?,?,?)",
                       (message_id, conv_id, _steps_service(cfg), json.dumps(steps, ensure_ascii=False)))
    except Exception:
        log.exception("The steps of an answer were not kept, conv %s", conv_id)


def _steps_load(conv_id, ids, cfg, username, room):
    """message id -> its steps, for the newest answers that fit into room (tokens). When it gets full, half of them go at
    once: if one went with every answer, the beginning of the chat would change each time and be read again."""
    if not _steps_wanted(username, conv_id, cfg):
        return {}
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        rows = dict(db.execute("SELECT message_id, steps FROM turn_steps WHERE conv_id=? AND service=?", (conv_id, _steps_service(cfg))).fetchall())
    keep, size = collections.OrderedDict(), 0
    for mid in ids:
        if mid in rows:
            keep[mid] = estimate_tokens(rows[mid])
            size += keep[mid]
            if size > room:
                while keep and size > room // 2:
                    size -= keep.popitem(last=False)[1]
    thinking = cfg.get("provider") == "deepseek" or _sv_plan(cfg, username)["thinking"]
    out = {}
    for mid in keep:
        out[mid] = json.loads(rows[mid])
        if not thinking:
            for m in out[mid]:
                m.pop("reasoning_content", None)
    return out


def _agent_turn(messages: list, model_cfg: dict, send_event, cancel=None, username=None, allow_tools=True, tool_names=frozenset(), conv_id=None, files_sink=None, tool_log=None, own_params=True, usage=None, gate=None, warm=False, live=None):
    """
    Run the agent loop: send to model, execute tools, loop until final text.
    send_event(type, data) is called for each SSE event to send to the client.
    LIVE STREAMING: reasoning deltas → `reasoning` events, content deltas →
    `message` events, as they arrive from the model (no end-of-response
    buffering). Tool-call fragments are accumulated; if the turn ends with
    tool_calls they are executed and the loop continues.
    Returns the final assistant text.
    A caller that wants to go on with another model after a failure passes its own tool_log: with it and messages it has
    everything that is already done. own_params=False leaves out the extra parameters written for the usual model.
    gate replaces the usual questions before a tool runs (group chats have their own).
    live is the record of this turn, kept up to date here, with which it can go on after a restart (see go_on.py).
    """
    # model_cfg["model"] is the single source of truth (it carries the
    # per-chat override). Before it always equalled the settings row, so
    # re-reading settings here was harmless redundancy; now it would silently
    # discard the override. Fallback keeps the old behavior for any caller
    # whose cfg lacks the key.
    model = (model_cfg or {}).get("model") or get_setting("model", DEFAULT_MODEL, username)
    # Params are per-user and OPTIONAL. Blank/missing = omitted from
    # the request = the provider's own default (the owner reset semantics,
    # "reset should make the value completely blank").
    temperature = max_tokens = top_p = None
    _t = get_setting("temperature", "", username)
    if _t not in (None, ""):
        try:
            temperature = float(_t)
        except (TypeError, ValueError):
            log.warning("temperature setting %r is not a number - ignoring", _t)
    _m = get_setting("max_tokens", "", username)
    if _m not in (None, ""):
        try:
            max_tokens = int(_m)
        except (TypeError, ValueError):
            log.warning("max_tokens setting %r is not an integer - ignoring", _m)
    _p = get_setting("top_p", "", username)
    if _p not in (None, ""):
        try:
            top_p = float(_p)
        except (TypeError, ValueError):
            log.warning("top_p setting %r is not a number - ignoring", _p)
    extra_params = {}
    _ep = get_setting("model_params", "", username)
    if _ep and own_params:
        try:
            _parsed = json.loads(_ep)
            if isinstance(_parsed, dict):
                extra_params = {k: v for k, v in _parsed.items() if k not in RESERVED_MODEL_KEYS}
        except Exception as e:
            log.warning("model_params setting is not valid JSON - ignoring: %s", e)

    started = time.time()
    live = live if live is not None else {"turn": {}, "kept": [], "reasoning": []}
    approval_turn = live["turn"]
    first_token = {"done": False}
    _loop_done = {"v": False}   # Set ONLY by the finally below
    _agent_tid = _p1b_threading.get_ident()   # Whose provider socket Stop may shut

    def send_heartbeat(_n=0):
        """'Still alive' pings while waiting on the first token (long prefill
        with the full identity in-context can take 20-60s on the Pi).
        P3.6c: also the kill-switch watchdog — if stop is requested while the
        main thread is blocked in a provider read, close the upstream socket
        so the blocked read unwinds.
        The watchdog half used to die with the status half at the
        FIRST token of the FIRST iteration. Every later provider wait (the
        prefill after a tool round - minutes on a local model) then had no
        watchdog at all: Stop set the event and nothing happened until the
        provider spoke or the 300 s socket timeout fired. The thread now
        lives for the whole loop and polls once a second; the "thinking"
        status events keep their old contract exactly (every 5 s, only until
        the first token). And it now interrupts for real: see _P1J_LIVE -
        the old resp.close blocked behind the very read it was aimed at."""
        _tick = 0
        while not _loop_done["v"]:
            time.sleep(1)
            _tick += 1
            if _loop_done["v"]:
                return
            if cancel is not None and cancel.is_set():
                _p1j_abort_thread_call(_agent_tid)
            if _tick % 5 == 0 and not first_token["done"]:
                send_event("status", {"phase": "thinking", "elapsed": int(time.time() - started)})

    hb = Thread(target=send_heartbeat, daemon=True)
    hb.start()
    try:

        def _mark_first():
            if not first_token["done"]:
                first_token["done"] = True

        final_text = ""
        kept = live["kept"]   # what was written before the turn went on by itself
        cuts = reminders = fresh = 0      # fresh: the last round that brought something new
        begin = len(messages)
        hold = None           # what is written after a reminder, until it is clear that it says something new
        may_start_over = False   # after the output limit some models begin their whole answer anew
        only_calls = False    # after this reminder a tool call is what counts; another answer would only be a second one

        def let_out():
            nonlocal hold, only_calls
            text, hold = hold, None
            if may_start_over:
                before = "".join(kept)
                if _starts_over(before, text):
                    text = text.partition(before[-40:])[2]     # only what comes after the place where the limit was is new
                    only_calls = not text
                if text:
                    full_content.append(text)
                    send_event("message", {"content": text})
                return
            if not only_calls and not _says_again("".join(kept), text):
                full_content.append("\n\n" + text.lstrip())
                send_event("message", {"content": full_content[-1]})
        keep_going = get_setting("keep_going", "on", username) != "off"
        reasoning_acc = live["reasoning"]
        backups = tool_log is not None
        tool_log = tool_log if backups else live.setdefault("tools", [])
        # thinking-timeline parity. _rsep marks a
        # reasoning-session boundary in the stored column (appended after each
        # tool round); tseq numbers tool_log entries with the session that
        # preceded them. The client splits on _rsep to render one thinking
        # card per session, interleaved with tool rows - in stream order AND
        # on reload. Legacy rows carry no marker and render the old way.
        tseq = tool_log[-1].get("s", 0) + 1 if tool_log else 0
        _rsep = _THOUGHT_SEP
        defs = {}             # what the offered tools take
        pace = None           # how fast the model reads and writes right now
        seen = {}             # (tool, arguments) -> what came out and how often
        own_server = bool(username) and _sv_plan(model_cfg, username)["on"]
        resp_ref = {}
        # Provider-stream byte budgets.
        # timeout=300 is a PER-READ socket timeout, not a total - a provider
        # that drips stays connected forever while the accumulators grow. A
        # hostile or broken stream must fail the turn with a message, never
        # OOM the box. Counts are UTF-8 bytes of what the stream delivers.
        _p1g_c = [0, 0]  # content bytes, reasoning bytes (the BYTE budgets
                         # stay cumulative across the turn on purpose: 10 MB
                         # total is as pathological as 10 MB in one stream)
        _p1g_turn = [0]  # Whole-turn tool-call ceiling counter

        def _next_line(response, cancelled):
            """One streamed line at a time. If the kill-switch watchdog closed
            the socket while we were blocked in prefill, next raises — that
            exception only counts as a stop, never as a real failure."""
            try:
                return next(response)
            except StopIteration:
                return None
            except Exception:
                if cancelled is None or not cancelled.is_set():
                    raise
                return None
        for iteration in itertools.count():
            # Work that gets further has no end here. Only a turn that goes in circles for this long has.
            if iteration - (fresh if keep_going else 0) >= MAX_TOOL_ITERATIONS:
                break
            if cancel is not None and cancel.is_set():
                break
            # CTXGUARD-20261022 (the owner CDT, full autonomy; ported into the
            # audited lineage by the agent - this fix lived only on the
            # prod lineage and the audited build would have regressed it): the
            # per-turn compaction trigger in build_api_messages only sees
            # TURN-START history, and history replays as content only. Inside
            # THIS loop every tool result rides every following request (up to
            # 50,000 chars each, MAX_TOOL_ITERATIONS deep) and nothing guarded
            # it: an agent turn could walk past the model window and die on a
            # raw provider error (the owner: "it would completely break on the local
            # agent once it hits limit" - correct, evidence-confirmed).
            # Graceful exit mirrors the max-iterations pattern: visible
            # message + persisted scar text; never a silent truncate.
            # Limit = the SAME line the meter calls compact_at
            # (ctx_budget * compaction_threshold) - one dial for both, and
            # deliberately conservative because //4 char-estimation
            # UNDER-reads JSON/code payloads (the agent's bread) by up to ~20%.
            # iteration>0 only: turn 0 is governed by the (now wire-honest)
            # turn-start trigger; refusing a plain chat on identity size alone
            # would be a worse failure than the one we fix.
            if username is not None and iteration > 0:
                _cg_est = _turn_tokens(messages)
                _cg_lim = int(ctx_budget(username, model_cfg) * compaction_threshold_for(username))
                for newest in (6, 3, 1) if keep_going else ():
                    # Down to 3/4 of the limit, so that this does not happen (and empty the provider's cache) every round.
                    if _cg_est > (_cg_lim if newest == 6 else _cg_lim * 3 // 4) and _shorten_tool_results(messages, newest):
                        log.info("CTXGUARD: shortened old tool results for conv %s at iteration %d (est %d > %d)",
                                 conv_id or "?", iteration, _cg_est, _cg_lim)
                        _cg_est = _turn_tokens(messages)
                if _cg_est > _cg_lim and keep_going and _drop_rounds(messages, begin):
                    log.info("CTXGUARD: removed old steps for conv %s at iteration %d", conv_id or "?", iteration)
                    _cg_est = _turn_tokens(messages)
                if _cg_est > _cg_lim:
                    log.info("CTXGUARD: ended agent turn for conv %s at iteration %d (est %d > %d)",
                             conv_id or "?", iteration, _cg_est, _cg_lim)
                    first_token["done"] = True
                    hb.join(timeout=0)
                    send_event("status", {"phase": "Context budget reached - wrapping this turn."})
                    return ((final_text + "\n\n" if final_text else "")
                            + "[Context budget reached during tool work - stopped before overflow. "
                              "Say 'continue' to pick this back up.]"), "".join(reasoning_acc), tool_log
            # Build API request (params present only when configured;
            # extra_params is consumed by the provider layer, never sent raw).
            payload = {
                "model": model,
                "messages": messages,
                "stream": True,
            }
            if temperature is not None:
                payload["temperature"] = temperature
            if max_tokens is not None and cuts < 2:      # it gets nowhere within the user's own limit
                payload["max_tokens"] = max_tokens
            if top_p is not None:
                payload["top_p"] = top_p
            payload["extra_params"] = extra_params
            log.info("model request: model=%s temperature=%s top_p=%s max_tokens=%s extra=%s",
                     model,
                     "unset" if temperature is None else temperature,
                     "unset" if top_p is None else top_p,
                     "unset" if max_tokens is None else max_tokens,
                     json.dumps(extra_params)[:200] if extra_params else "none")
            # P3.3 agent power = owner power. Non-admins get chat, no tools.
            # P3.3 the instance tier filters what is offered (user tier =
            # web_search + web_fetch only); the dispatch guard enforces the same set.
            if allow_tools and iteration - (fresh if keep_going else 0) < MAX_TOOL_ITERATIONS - 1:
                offered = [t for t in TOOLS if tool_names is None or t["function"]["name"] in tool_names]
                if tool_names is not None and SHARE_ASK_NAME in tool_names:
                    # The ask pseudo-tool rides OUTSIDE the TOOLS tier
                    # universe on purpose - it grants nothing and belongs to no
                    # real principal. It is only ever in tool_names for a live,
                    # present share clone (see _share_effective_tools).
                    offered = offered + [SHARE_ASK_SCHEMA]
                # This principal's MCP tools ride the same
                # offered payload. tool_names already contains them (see
                # effective_tool_names) so the dispatch guard agrees; the
                # defs are re-validated at call time either way.
                if tool_names is not None and username:
                    offered = offered + _mcp_offer(username) + _cx_offer(username, tool_names)
                if offered:
                    payload["tools"] = offered
                    payload["tool_choice"] = "auto"
                    defs = {t["function"]["name"]: t["function"].get("parameters") for t in offered}
                    if "mcp_call_tool" in defs:
                        defs.update((t["function"]["name"], t["function"]["parameters"]) for t in _mcp_defs(username))

            # The provider layer builds the request (URL + auth + native
            # body conversion). The shared file key is not consulted.
            use = None
            if warm:        # the same request, only without an answer, so that the own server has read everything
                payload.update(stream=False, max_tokens=1)
                with _provider_urlopen(model_cfg, build_model_request(model_cfg, payload), timeout=600) as resp:
                    _p1h_read(resp, _P1H_PROVIDER_BODY_CAP, "warm-up")
                return "", "", []

            # Parse streaming response — forward tokens as they arrive
            full_content = live["now"] = []
            thought_from = len(reasoning_acc)
            tool_calls_acc = {}  # index → {id, name, arguments}
            _p1g_argb = {}  # Per-tool-call argument bytes
            _p1g_tc = [0]   # Per-STREAM distinct tool-call count
            _p1g_tsent = {}  # last preview length emitted per tool-call idx (tool_args stream)
            finish_reason = None
            ended = False
            side = gate is None and bool(username)      # lookups may run side by side
            begun, asked_at, first_at, characters, thinks = {}, time.time(), None, 0, False

            try:
                _b7_resp = _open_model(model_cfg, payload)
            except Exception:
                # Stop pressed before the provider sent a single
                # header - the watchdog shut the socket and the open failed.
                # That is the stop the person asked for, not "Chat failed".
                if cancel is not None and cancel.is_set():
                    break
                if isinstance(sys.exc_info()[1], SpendingLimit) and iteration > 0:      # keep what is there
                    return ((final_text + "\n\n" if final_text else "") + "[%s]" % sys.exc_info()[1]), "".join(reasoning_acc), tool_log
                if kept and not backups:      # the first part is a good answer already
                    send_event("status", {"phase": "The model did not go on after the output limit."})
                    return "".join(kept), "".join(reasoning_acc), tool_log
                raise
            with _b7_resp as resp:
                resp_ref["r"] = resp
                # Both wire formats feed the one proven OAI-shaped chunk
                # loop below (Anthropic SSE is converted to OAI chunks on the
                # way in, so the delta handling never branches).
                def _s4e_lines():
                    return _next_line(resp, cancel)
                if model_cfg["native"]:
                    chunk_iter = iter_anthropic_chunks(_line_iter(resp, _s4e_lines))
                else:
                    chunk_iter = _iter_oai_chunks(resp, _s4e_lines)
                for chunk in _end_signs_out(chunk_iter):
                    ended = ended or chunk.get("done") is True
                    if chunk.get("usage"):
                        use = _usage_read(chunk["usage"], use)
                    choices = chunk.get("choices", [])
                    if not choices:
                        continue
                    delta = choices[0].get("delta", {})
                    if first_at is None and any(delta.get(k) for k in ("content", "reasoning_content", "reasoning", "tool_calls")):
                        first_at = time.time()
                    characters += len(delta.get("content") or "") + len(delta.get("reasoning_content") or delta.get("reasoning") or "")
                    finish_reason = choices[0].get("finish_reason", finish_reason)

                    # Reasoning (chain of thought) - stream it; the owner wants to see it
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning") or ""
                    if reasoning:
                        thinks = True
                        _p1g_c[1] += len(reasoning.encode("utf-8", "ignore"))
                        if _p1g_c[1] > 10485760:
                            raise RuntimeError("provider response exceeded the 10 MB reasoning byte budget")
                        _mark_first()
                        reasoning_acc.append(reasoning)
                        # What it thinks about the reminder has a card of its own, "Loose ends".
                        send_event("reasoning", {"content": reasoning, **({"loose": True} if hold is not None and not may_start_over else {})})

                    # Content — stream it live
                    if delta.get("content"):
                        _p1g_c[0] += len(delta["content"].encode("utf-8", "ignore"))
                        if _p1g_c[0] > 10485760:
                            raise RuntimeError("provider response exceeded the 10 MB content byte budget")
                        _mark_first()
                        piece = delta["content"]
                        if hold is not None:
                            hold += piece
                            if not only_calls and len(hold) > 240 and not (_starts_over if may_start_over else _says_again)("".join(kept), hold):
                                let_out()
                        else:
                            full_content.append(piece)
                            send_event("message", {"content": piece})

                    # Accumulate tool calls (only complete fragments, so nothing
                    # is sent to the client until the turn actually ends on them)
                    if delta.get("tool_calls"):
                        _mark_first()
                        only_calls = False
                        if hold is not None:
                            let_out()
                        for tc in delta["tool_calls"]:
                            idx = tc.get("index", 0)
                            if idx not in tool_calls_acc:
                                _p1g_tc[0] += 1
                                if _p1g_tc[0] > 64:
                                    raise RuntimeError("provider stream exceeded 64 distinct tool-call indexes")
                                _p1g_turn[0] += 1  # Separate, explicit
                                if _p1g_turn[0] > 200:
                                    raise RuntimeError("turn exceeded 200 tool calls across all iterations")
                                tool_calls_acc[idx] = {"id": "", "name": "", "arguments": ""}
                                _p1g_argb[idx] = 0
                            if tc.get("id"):
                                tool_calls_acc[idx]["id"] = tc["id"]
                            if tc.get("function", {}).get("name"):
                                tool_calls_acc[idx]["name"] = tc["function"]["name"]
                            if tc.get("function", {}).get("arguments"):
                                _p1g_argb[idx] = _p1g_argb.get(idx, 0) + len(tc["function"]["arguments"].encode("utf-8", "ignore"))
                                if _p1g_argb[idx] > 2097152:
                                    raise RuntimeError("provider tool-call arguments exceeded the 2 MB byte budget")
                                tool_calls_acc[idx]["arguments"] += tc["function"]["arguments"]
                                # iter4 (same as in the app): stream an arg preview while args grow.
                                # Same allow_tools gate as final execution; preview is capped
                                # exactly like the final tool_call payload so no extra bytes leak.
                                if allow_tools and tool_calls_acc[idx]["name"]:
                                    _ta_prev = tool_calls_acc[idx]["arguments"][:4000]
                                    if len(_ta_prev) - _p1g_tsent.get(idx, 0) >= 64:
                                        _p1g_tsent[idx] = len(_ta_prev)
                                        send_event("tool_args", {"idx": idx, "name": tool_calls_acc[idx]["name"], "arguments": _ta_prev})
                        if side and allow_tools:
                            _lookups_early(tool_calls_acc, begun, tool_names if tool_names is not None else frozenset(defs), defs,
                                           username, conv_id, messages, approval_turn)

            pace = _pace(pace, asked_at, first_at, time.time(), use, characters)
            _usage_speed(usage, use, model, asked_at, first_at, time.time(), bool(use and use.get("thought")) and not thinks)
            _usage_add(usage, use, _cache_why(conv_id, model_cfg, payload, use), username, model_cfg, model)

            if cancel is not None and cancel.is_set():
                send_event("stopped", {})
                return "".join(kept + full_content), "".join(reasoning_acc), tool_log

            if backups and not ended and not finish_reason:
                raise ConnectionError("the answer broke off")

            if hold is not None:
                let_out()
            # Check if model wants to call tools
            # Some providers end a tool turn with "stop"/None; only a
            # truncated or filtered turn is NOT a tool turn.
            if allow_tools and tool_calls_acc and finish_reason not in ("length", "content_filter"):
                # Execute each tool call
                ordered = [tool_calls_acc[i] for i in sorted(tool_calls_acc)]
                names = tool_names if tool_names is not None else frozenset(defs)
                ready, early, waited = _calls_read(ordered, names, defs), {}, set()
                early = {n: begun[idx] for n, idx in enumerate(sorted(tool_calls_acc)) if begun.get(idx) is not None
                         and begun[idx].name == ready[n]["name"] and {k: v for k, v in begun[idx].args.items() if k[0] != "_"} == ready[n]["args"]}
                messages.append({"role": "assistant", "content": "".join(full_content) or None, "tool_calls": [
                    {
                        "id": tc["id"],
                        "type": "function",
                        "function": {"name": tc["name"], "arguments": tc["arguments"]}
                    }
                    for tc in ordered
                ]})
                live["now"] = []
                # The model planned its next steps in this thinking. Without it, it has to start over after every result, and a
                # server that keeps what it has read finds something else than what it wrote. Other services may refuse the field.
                thought = "".join(reasoning_acc[thought_from:])
                if thought.strip() and (own_server or model_cfg.get("provider") == "deepseek"):
                    messages[-1]["reasoning_content"] = thought

                for nth, (idx, tc) in enumerate(zip(sorted(tool_calls_acc), ready)):
                    if cancel is not None and cancel.is_set():
                        send_event("stopped", {})
                        return "".join(full_content), "".join(reasoning_acc), tool_log
                    # Names that were never in this turn's set (model
                    # hallucination, a disabled tool) get the ordinary DENIED
                    # result below - they are not revocations and must not end
                    # the turn or write a false "revoked-mid-turn" audit row.
                    # Revocation is enforced LIVE at every side-effecting
                    # dispatch - the turn-start set above is only a snapshot. A
                    # break, role change, share disable, presence timeout or
                    # grant removal landing mid-turn stops the turn HERE, before
                    # the tool runs. _b19_still_allowed fails closed.
                    if (username and (tool_names is None or tc["name"] in tool_names)
                            and not _b19_still_allowed(username, tc["name"])):
                        log_event(username, "tool.call.denied", tool=tc["name"],
                                  iteration=iteration, reason="revoked-mid-turn")
                        first_token["done"] = True
                        hb.join(timeout=0)
                        send_event("error", {"message": "The access was taken away during this answer. The tool was not used, and the answer ended."})
                        return "".join(full_content), "".join(reasoning_acc), tool_log
                    # P3.3 dispatch guard - the tier filter is enforced here,
                    # not just in the offered payload (defense in depth).
                    if tool_names is not None and tc["name"] not in tool_names:
                        result = _tool_unknown(tc["name"], tool_names)
                        log.warning("  Tool %s denied (tier filter or disabled)", tc["name"])
                        log_event(username, "tool.call.denied", tool=tc["name"], iteration=iteration)
                        tool_log.append({"name": tc["name"], "arguments": tc["arguments"][:4000], "result": result, "s": tseq})
                        send_event("tool_result", {"name": tc["name"], "result": result})
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
                        continue
                    # Notify client of tool call
                    send_event("tool_call", {"idx": idx, "name": tc["name"], "arguments": tc["arguments"][:4000]})
                    log.info("  Tool: %s", tc["name"])
                    _f4_t0 = time.time()
                    _f24_pre = len(files_sink) if files_sink is not None else 0
                    # Malformed argument JSON is the MODEL's
                    # mistake - answer it as a tool error it can correct,
                    # never abort the whole turn with the parser's text.
                    _r10_args = tc["args"]
                    if _r10_args is None or tc["wrong"]:
                        result = tc["wrong"] or "Error: the arguments for this call were not a valid JSON object - resend the call with well-formed JSON arguments."
                        tool_log.append({"name": tc["name"], "arguments": tc["arguments"][:4000], "result": result, "s": tseq})
                        send_event("tool_result", {"name": tc["name"], "result": result})
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})
                        continue
                    if gate is not None:
                        refusal = gate(tc["name"], _r10_args, approval_turn, messages)
                    else:
                        refusal = _command_gate(tc["name"], _r10_args, username, conv_id, approval_turn, cancel, send_event)
                    if gate is None and username and tc["name"] in _cx_tool_names(username):
                        refusal = _cx_gate(tc["name"], _r10_args, username, conv_id, approval_turn, cancel, send_event)
                    if gate is None and tc["name"] == "profile":
                        refusal = _profile_gate("profile", _r10_args, username, conv_id, approval_turn, cancel, send_event)
                    if gate is None and tc["name"] == "web_fetch":
                        refusal = _link_gate(_r10_args, username, conv_id, messages, approval_turn, cancel, send_event)
                    if cancel is not None and cancel.is_set():
                        send_event("stopped", {})
                        return "".join(full_content), "".join(reasoning_acc), tool_log
                    if refusal is None and username and not _b19_still_allowed(username, tc["name"]):
                        refusal = "Error: this tool was turned off while the request waited."
                    if refusal is not None:
                        tool_log.append({"name": tc["name"], "arguments": tc["arguments"][:4000], "result": refusal, "s": tseq})
                        send_event("tool_result", {"name": tc["name"], "result": refusal})
                        messages.append({"role": "tool", "tool_call_id": tc["id"], "content": refusal})
                        continue
                    # Before the call: a tool that fails can still return outside text.
                    approval_turn["outside"] = approval_turn.get("outside") or _reads_outside(tc["name"], _r10_args, username)
                    try:
                        reads = side and nth not in waited and _reads_only(tc["name"], _r10_args, username)
                        live["running"] = tc["id"]
                        if reads:
                            if nth not in early:
                                early[nth] = _Lookup(tc["name"], dict(_r10_args), username, conv_id)
                            _lookups_start(ready, nth, username, conv_id, messages, approval_turn, early)
                            _lookups_wait(list(early.values()), cancel, pace)
                            waited.update(early)
                            if cancel is not None and cancel.is_set():
                                send_event("stopped", {})
                                return "".join(full_content), "".join(reasoning_acc), tool_log
                        run, late = early.pop(nth, None), None
                        if run is not None and not run.over.is_set() and conv_id and "read_more" in names and tc["name"] != "read_more":
                            late = _slow_put(run)
                        if late is not None:
                            log_event(username, "chat.lookup.slow", tool=tc["name"])
                            result = late
                        elif run is not None:
                            while not run.over.wait(0.1):
                                if cancel is not None and cancel.is_set():
                                    send_event("stopped", {})
                                    return "".join(full_content), "".join(reasoning_acc), tool_log
                            result = run.result()
                        else:
                            result = execute_tool(tc["name"], _r10_args, username, conv_id=conv_id, files_sink=files_sink)
                    except Exception as _f4e:
                        log_event(username, "tool.call.error", tool=tc["name"],
                                  error_class=type(_f4e).__name__,
                                  duration_ms=int((time.time() - _f4_t0) * 1000))
                        _f4e.from_tool = True   # not the model's fault: another model would not help
                        raise
                    log_event(username, "tool.call.ok", tool=tc["name"],
                              duration_ms=int((time.time() - _f4_t0) * 1000),
                              result_bytes=len(result.encode("utf-8", "replace")),
                              iteration=iteration)
                    _r10_args.pop("_call", None)
                    cap = 8000 if tc["name"] == "read_file" else 2000
                    tool_log.append({"name": tc["name"], "arguments": tc["arguments"][:4000], "result": result[:cap], "s": tseq})
                    # Notify client of tool result
                    _f24_payload = {"name": tc["name"], "result": result[:cap]}
                    # (same as in the app): per-call file attribution for
                    # ANY tool that grew the turn's files_sink (F24 covered
                    # send_file only; generated media arrived via `done` and its
                    # tool sheet never knew). The same dict rides the persisted
                    # tool_log row ("file") so history reloads rebuild previews.
                    if files_sink is not None and len(files_sink) > _f24_pre:
                        _f24_f = files_sink[-1]
                        _u43_f = {"id": _f24_f["id"], "name": _f24_f["name"],
                                  "size": _f24_f["size"], "kind": _f24_f["kind"]}
                        _f24_payload["sent_file"] = _u43_f
                        if tool_log and tool_log[-1].get("name") == tc["name"]:
                            tool_log[-1]["file"] = _u43_f
                    send_event("tool_result", _f24_payload)
                    # Add tool result to messages
                    if tc["name"] in _TERMINAL_TOOLS:
                        result = _tidy(result)
                    same = (tc["name"], json.dumps(_r10_args, sort_keys=True, default=str))
                    came, often = seen.get(same, (None, 0))
                    often = often + 1 if came == hash(result) else 1
                    seen[same] = hash(result), often
                    if keep_going and often == 1:
                        fresh, _p1g_turn[0] = iteration, 0
                    result = _fit(result, _result_max(username, conv_id), username, conv_id,
                                  _reads_outside(tc["name"], _r10_args, username), "read_more" in names)
                    if often >= 3 and tc["name"] not in ("wait_for_job", "get_shell_job", "phone_look"):
                        result += "\n[NOIR: the same call gave the same result %d times in this turn. Do something else, or tell the user what is in the way.]" % often
                    if side and conv_id:
                        result += _slow_news(username, conv_id)
                    messages.append({"role": "tool", "tool_call_id": tc["id"], "content": result})

                final_text = "".join(full_content)
                # this round ended in tool calls; close its thinking
                # session so the stored column carries the boundary. Skip when
                # no reasoning exists at all (thinking off / none streamed).
                if reasoning_acc:
                    reasoning_acc.append(_rsep)
                tseq += 1
                kept, reminders, cuts = [], 0, 0
                live["kept"] = kept
                continue  # Next iteration: send tool results back to model

            # No tool calls. Either this is the answer, or the AI was cut off or stopped halfway.
            part, why = "".join(full_content), None
            if keep_going and iteration - fresh < MAX_TOOL_ITERATIONS - 1:
                if only_calls and not tool_calls_acc:
                    pass              # it called no tool after the reminder, so that was the answer
                elif finish_reason == "length":
                    why = "length" if cuts < KEEP_GOING_CUT else None
                    if tool_calls_acc or len(part) < KEEP_GOING_PART:
                        cuts += 1
                    else:
                        cuts = cuts + KEEP_GOING_CUT // 3 if _repeats("".join(kept), part) else 0
                elif "tools" in payload and finish_reason != "content_filter" and reminders < KEEP_GOING_SAID:
                    working = bool(tool_log) or live.get("kind") in ("task", "loop")
                    why = "said" if _only_announced(part, working) else "room" if _ends_for_room(part, working) else \
                        "empty" if (tool_log or reasoning_acc) and not (kept or part.strip()) else None
                    reminders += why is not None
                    only_calls = why == "said" and not working and not _promises_text(part) or why == "room" and not _ends_for_room(part, False)
            if why:
                if part:
                    kept.append(part)
                    messages.append({"role": "assistant", "content": part})
                messages.append({"role": "user", "content": _keep_going_note(why, bool(tool_calls_acc))})
                may_start_over = why == "length" and bool(part.strip()) and not tool_calls_acc and not (tool_log or live.get("kind") in ("task", "loop"))
                hold = "" if why in ("said", "room") or may_start_over else None
                log.info("  the turn goes on (%s), conv %s", why, conv_id or "?")
                log_event(username, "chat.keep_going", reason=why)
                continue
            final_text = "".join(kept) + part
            messages.append({"role": "assistant", "content": final_text})
            live["done"] = True
            first_token["done"] = True
            hb.join(timeout=0)
            return final_text, "".join(reasoning_acc), tool_log

        if cancel is not None and cancel.is_set():
            first_token["done"] = True
            hb.join(timeout=0)
            send_event("stopped", {})
            return "".join(kept) or final_text, "".join(reasoning_acc), tool_log

        # Max iterations reached
        first_token["done"] = True
        hb.join(timeout=0)
        send_event("error", {"message": "Max tool iterations reached"})
        return "[Max tool iterations reached]", "".join(reasoning_acc), tool_log
    finally:
        # The heartbeat thread must retire on EVERY escape path.
        # Exceptions from the provider call, network, the byte
        # budgets, or tool-arg json.loads used to escape BEFORE the
        # terminal teardown sites ran, leaking a 5-second-ping thread
        # per failed turn (~1,440/day for a failing scheduled task).
        # This finally is idempotent with the terminal sites' own
        # teardown (done flag + join(timeout=0), same contract).
        first_token["done"] = True
        _loop_done["v"] = True   # Retires the watchdog (<= 1 s)
        hb.join(timeout=0)
