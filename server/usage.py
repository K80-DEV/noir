# Models to choose from, cost and limits. A part of NOIR: noir.py says how the parts belong together.

# full provider catalog, searched server-side
# Providers like Featherless list ~22,000 model ids. The old handler shipped
# the first 200 and called it a day; now NOIR caches the FULL id list per
# user+provider+key and /api/models answers either the first page (no q - the
# old contract) or the top matches of a type-to-find query (?q=, optionally
# ?provider= to search another configured provider's catalog). Keys never
# leave the settings rows; the fingerprint below is cache hygiene only.
_MODEL_LIST_TTL = 3600    # seconds a cached catalog stays fresh
_MODEL_PAGE = 200         # ids returned with no q (unchanged old behavior)
_MODEL_SEARCH_CAP = 50    # ids returned per search
_MODEL_Q_MAX = 80         # bound on the search query itself
_model_cat_lock = threading.Lock()
_model_cat = {}  # (user, provider, base, keyfp) -> [ts, names]

def _models_fetch_ids(mc):
    """All model ids of a provider. Raises on any transport/HTTP error."""
    mreq = urllib.request.Request(mc["base"] + "/models", headers=model_headers(mc))
    with _provider_urlopen(mc, mreq, timeout=30) as mresp:
        mdata = json.loads(_p1h_read(mresp, _P1H_PROVIDER_BODY_CAP, "model list"))
    return [m.get("id") for m in (mdata.get("data") or []) if m.get("id")]

def _model_catalog(username, provider=""):
    """(names, err, stale). A fresh cache answers with NO provider call. A
    failed refresh over a stale entry serves the stale list (stale=True tells
    the truth), so type-to-find keeps working through provider hiccups."""
    mc, me = model_config(username, {"provider": provider} if provider else None)
    if mc is None:
        return None, me, False
    fp = hashlib.sha256((mc["key"] + "\0" + mc["base"]).encode("utf-8", "replace")).hexdigest()[:16]
    ck = (mc["username"], mc["provider"], mc["base"], fp)
    now = time.time()
    with _model_cat_lock:
        ent = _model_cat.get(ck)
        if ent and now - ent[0] < _MODEL_LIST_TTL:
            return ent[1], None, False
    try:
        names = _models_fetch_ids(mc)
    except Exception as e:
        if ent:
            return ent[1], None, True
        if isinstance(e, urllib.error.HTTPError):
            try:
                detail = e.read(200).decode("utf-8", "replace").strip()
            except Exception:
                detail = ""
            if detail[:1] == "<":  # an error page for browsers says nothing useful here
                detail = {401: "the provider did not accept the API key", 403: "the provider refused access",
                          404: "this address has no model list"}.get(e.code, "the provider answered with an error page")
            return None, "upstream HTTP %s: %s" % (e.code, detail), False
        why = getattr(e, "reason", e)
        return None, "no answer from this address: %s" % (getattr(why, "strerror", None) or why), False
    with _model_cat_lock:
        _model_cat[ck] = [now, names]
        if len(_model_cat) > 64:  # tiny hygiene: evict oldest first
            for _k in sorted(_model_cat, key=lambda k: _model_cat[k][0])[:-32]:
                _model_cat.pop(_k, None)
    return names, None, False

def _model_qfilter(names, q, cap):
    """AND-match of up to 6 whitespace tokens, case-insensitive substring."""
    toks = [t for t in q.split() if t][:6]
    if not toks:
        return names[:cap]
    return [n for n in names if all(t in n.lower() for t in toks)][:cap]

def _model_error_reason(e, cfg):
    """What the model server itself said about a request it refused ("this model does not support video"),
    as " - reason", or "". Bounded, one line, and never with the key."""
    if not isinstance(e, urllib.error.HTTPError):
        return ""
    try:
        raw = e.read(4096).decode("utf-8", "replace")
    except Exception:
        return ""
    try:
        found = json.loads(raw)
        if isinstance(found, list) and found:
            found = found[0]
        for key in ("error", "message", "detail"):
            if isinstance(found, dict) and found.get(key):
                found = found[key]
        text = found if isinstance(found, str) else json.dumps(found)
    except Exception:
        text = "" if raw.lstrip().startswith("<") else raw
    if cfg.get("key") and cfg["key"] != "no-key":
        text = text.replace(cfg["key"], "[key]")
    text = " ".join(text.split())[:400]
    return " - " + text if text else ""

def build_model_request(cfg, payload):
    """urllib Request for cfg: OAI-compat gets the user's params merged in;
    Anthropic gets a converted body. The shared file key is NOT consulted
    here. extra_params = the user's custom JSON (reserved keys are
    filtered at save time and, defensively, again here).
    Raises SpendingLimit when the paying account has reached its limit."""
    _spend_gate(cfg, payload.get("model"))
    payload = dict(payload)
    side = payload.pop("side_job", False)
    if cfg["native"]:
        data = json.dumps(_anthropic_body(payload)).encode()
        return urllib.request.Request(cfg["base"] + "/messages", data=data, headers=model_headers(cfg))
    body = {k: v for k, v in payload.items() if k != "extra_params"}
    for k, v in (payload.get("extra_params") or {}).items():
        if k not in RESERVED_MODEL_KEYS:
            body[k] = v
    for k, v in _sv_extra(cfg, side).items():       # what the user wrote counts more
        body[k] = {**v, **body[k]} if isinstance(v, dict) and isinstance(body.get(k), dict) else body.get(k, v)
    data = json.dumps(body).encode()
    return urllib.request.Request(cfg["base"] + "/chat/completions", data=data, headers=model_headers(cfg))


# ── What a request cost, and how much of it the provider had in its cache ───
_USAGE_REFUSED = set()   # addresses that refuse to be asked for usage figures
_CACHE_LOCK = threading.Lock()
_CACHE_LAST = {}         # chat -> the shape of its last request: hashes, in memory only
_CACHE_TIMES = re.compile(r"\d{4}-\d{2}-\d{2}( (Mon|Tue|Wed|Thu|Fri|Sat|Sun)\b)?|\d{1,2}:\d{2}(:\d{2})?")
CACHE_LOW = 0.5          # below this share, say why


def _open_model(cfg, payload, timeout=300):
    """Opens a chat request and asks for the usage figures. Some servers refuse the question: those are asked without."""
    ask = not cfg["native"] and cfg["base"] not in _USAGE_REFUSED
    if ask:
        try:
            return _provider_urlopen(cfg, build_model_request(
                cfg, dict(payload, stream_options={"include_usage": True})), timeout=timeout)
        except urllib.error.HTTPError as e:
            if e.code not in (400, 422):
                raise
            e.close()
    resp = _provider_urlopen(cfg, build_model_request(cfg, payload), timeout=timeout)
    if ask:
        _USAGE_REFUSED.add(cfg["base"])
    return resp


def _usage_read(told, before=None):
    """The figures of one request, whatever the provider calls them: {"in", "cached", "out"}. None = not reported."""
    out = dict(before or {"in": None, "cached": None, "out": None})
    if not isinstance(told, dict):
        return before

    def num(value):
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    details = told.get("prompt_tokens_details")
    if num(told.get("input_tokens")) is not None and num(told.get("prompt_tokens")) is None:   # Anthropic
        read, wrote = num(told.get("cache_read_input_tokens")), num(told.get("cache_creation_input_tokens"))
        out["in"], out["cached"] = told["input_tokens"] + (read or 0) + (wrote or 0), read
    elif num(told.get("prompt_tokens")) is not None:
        out["in"] = told["prompt_tokens"]
        found = num(details.get("cached_tokens")) if isinstance(details, dict) else None
        out["cached"] = num(told.get("prompt_cache_hit_tokens")) if found is None else found
    for key in ("completion_tokens", "output_tokens"):
        if num(told.get(key)) is not None:
            out["out"] = told[key]
    more = told.get("completion_tokens_details")
    if isinstance(more, dict) and num(more.get("reasoning_tokens")):
        out["thought"] = more["reasoning_tokens"]
    if out["cached"] is not None and out["cached"] > (out["in"] or 0):
        out["cached"] = None
    return out


def _cache_part(message):
    text = json.dumps([message.get("content"), message.get("tool_calls")], ensure_ascii=False)
    return (message.get("role"), bool(message.get("tool_calls")), hash(text), hash(_CACHE_TIMES.sub("", text)))


def _cache_why(conv_id, cfg, payload, use, now=None):
    """Compares a request with the one before it in the same chat. A provider reuses only what is the same from the very
    start, so the first difference tells why it did not. "" = enough was cached, or nothing is known."""
    if not conv_id:
        return ""
    now = {"model": (cfg["base"], payload.get("model")), "tools": hash(json.dumps(payload.get("tools") or [])),
           "parts": [_cache_part(m) for m in payload["messages"]], "at": now or time.time()}
    with _CACHE_LOCK:
        last = _CACHE_LAST.pop(conv_id, None)
        _CACHE_LAST[conv_id] = now
        while len(_CACHE_LAST) > 64:
            _CACHE_LAST.pop(next(iter(_CACHE_LAST)))
    if not use or not use["in"] or use["cached"] is None or use["cached"] >= use["in"] * CACHE_LOW:
        return ""
    if last is None:
        return "" if any(p[0] == "assistant" for p in now["parts"]) else "first"
    if last["model"] != now["model"]:
        return "model"
    if last["tools"] != now["tools"]:
        return "tools"
    for i, old in enumerate(last["parts"]):
        new = now["parts"][i] if i < len(now["parts"]) else None
        if new == old:
            continue
        if new and new[3] == old[3] and new[:2] == old[:2]:
            return "time"
        if old[0] == "system":
            return "prompt"
        return "steps" if old[1] or old[0] == "tool" else "history"
    if use["in"] < 1024:
        return "short"
    return "pause" if now["at"] - last["at"] > 300 else "provider"


_SPEED_READ, _SPEED_WRITE = 1000, 0.3       # less new text, or a burst all at once, says nothing about the speed


def _usage_speed(total, use, model, asked, first, last, hidden):
    """Adds what one request says about the speed of the model to its reply: tokens and seconds of reading and of writing.
    Only new text counts as read, because what comes from the cache needs almost no time.
    tn and ts are the requests and their time to first token: the user waits for hidden thinking, too."""
    if total is None or not use or first is None or first <= asked:
        return
    fresh = (use["in"] or 0) - (use["cached"] or 0)
    read = (fresh, first - asked) if fresh >= _SPEED_READ and not hidden else (0, 0)
    write = (use["out"], last - first) if use["out"] and last - first >= _SPEED_WRITE and not hidden else (0, 0)
    speed = total.get("speed") or {}
    if speed.get("model") != model:             # another one took over
        speed = {"model": model, "rn": 0, "rs": 0, "wn": 0, "ws": 0, "tn": 0, "ts": 0}
    for key, value in zip(("rn", "rs", "wn", "ws", "tn", "ts"), read + write + (1, first - asked)):
        speed[key] = round(speed[key] + value, 3)
    if read[0] and use["cached"] is None:
        speed["guess"] = 1                      # the provider does not say what it had in its cache
    total["speed"] = dict(speed, at=int(last))


def _usage_add(total, use, why, username, cfg, model):
    """Adds one request to its reply (total) and to the day of its account."""
    if not use or use["in"] is None:
        return
    if total is not None:
        for key in ("in", "out"):
            total[key] = total.get(key, 0) + (use[key] or 0)
        # Input whose provider says nothing about its cache is not counted as "nothing cached".
        if use["cached"] is not None:
            total["told"] = total.get("told", 0) + use["in"]
            total["cached"] = total.get("cached", 0) + use["cached"]
        if why and not total.get("why"):
            total["why"] = why
    if not username:
        return
    told = use["in"] if use["cached"] is not None else 0
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            db.execute("INSERT INTO usage_days VALUES (?,?,?,?,1,?,?,?,?) ON CONFLICT (username, day, provider, model) DO UPDATE SET"
                       " requests=requests+1, input=input+excluded.input, told=told+excluded.told,"
                       " cached=cached+excluded.cached, output=output+excluded.output",
                       (username, _f18_local(_f18_dt.now(), username).strftime("%Y-%m-%d"), cfg.get("provider") or "", model or "",
                        use["in"], told, use["cached"] or 0, use["out"] or 0))
    except sqlite3.Error:
        log.exception("usage could not be written down")


# ── Spending limits (off until someone turns them on) ───────────────────────
# Providers report tokens, not money, so the prices are the ones the user enters. A model without a price, for example a
# local one or one with a flat rate, counts nothing and goes on when the limit is reached.
_PRICE_NUMBERS = {"in": (float, 0, 100000, True), "out": (float, 0, 100000, True), "cached": (float, 0, 100000, False)}
_SPEND_NEAR = 0.8


class SpendingLimit(Exception):
    """The limit is reached. The text is for the user."""


def _spend_parse(raw):
    """Settings from the page or the database -> (clean dict, "") or (None, what is wrong)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "{}")
        except ValueError:
            return None, "not valid JSON"
    if not isinstance(raw, dict):
        return None, "must be an object"
    out = {"on": raw.get("on") is True, "stop": raw.get("stop") is not False, "day": None, "month": None}
    for key in ("day", "month"):
        if raw.get(key) in (None, ""):
            continue
        try:
            out[key] = float(raw[key])
            if isinstance(raw[key], bool) or not 0 < out[key] <= 1000000:
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            return None, "an amount must be a number above 0"
    out["prices"], why = _model_rules(raw.get("prices") or [], _PRICE_NUMBERS)
    if why:
        return None, "prices: " + why
    if out["on"] and not (out["day"] or out["month"]):
        return None, "enter an amount for a day or a month first"
    return out, ""


def _spend_rules(payer):
    return _spend_parse(get_setting("spending", "", payer) or "{}")[0] or _spend_parse("{}")[0]


def _spend_cost(prices, row):
    """What one line of usage cost, or None without a price."""
    price = _model_rule(prices, row["provider"], row["model"])
    if not price:
        return None
    cached = min(row["cached"], row["input"])
    return ((row["input"] - cached) * price["in"] + cached * price.get("cached", price["in"]) + row["output"] * price["out"]) / 1e6


def _spend_accounts(payer):
    """Accounts whose requests use this account's API keys: its guest links, and for the owner the family."""
    names = {payer}
    try:
        with _reg_db() as db:
            names.update(r[0] for r in db.execute("SELECT principal FROM shares WHERE owner=?", (payer,)))
            if payer == DAEMON_OWNER:
                names.update(r[0] for r in db.execute("SELECT username FROM users WHERE family=1"))
    except sqlite3.Error:
        log.exception("spending: could not read the accounts")
    return sorted(names)


def _spend_now(payer):
    """{"day", "month": spent so far, "unpriced": models without a price this month} for one paying account."""
    rules, today, out = _spend_rules(payer), _f18_local(_f18_dt.now(), payer).strftime("%Y-%m-%d"), {"day": 0.0, "month": 0.0}
    names, unpriced = _spend_accounts(payer), set()
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        db.row_factory = sqlite3.Row
        for i in range(0, len(names), 500):
            part = names[i:i + 500]
            for row in db.execute("SELECT provider, model, day, SUM(input) input, SUM(cached) cached, SUM(output) output FROM usage_days"
                                  " WHERE day>=? AND username IN (%s) GROUP BY provider, model, day" % ",".join("?" * len(part)),
                                  [today[:8] + "01"] + part):
                cost = _spend_cost(rules["prices"], row)
                if cost is None:
                    if row["provider"] != "ollama":
                        unpriced.add(row["model"])
                    continue
                out["month"] += cost
                if row["day"] >= today:
                    out["day"] += cost
    out["unpriced"] = sorted(unpriced)[:20]
    return out


def _spend_state(payer):
    """None while the limits are off, else ("" / "near" / "over", sentence for the user, stops)."""
    rules = _spend_rules(payer)
    if not rules["on"]:
        return None
    spent = _spend_now(payer)
    for level, share in (("over", 1), ("near", _SPEND_NEAR)):
        for key, name in (("day", "Today's"), ("month", "This month's")):
            if rules[key] and spent[key] >= rules[key] * share:
                return level, "%s spending limit is %s: %.2f of %.2f." % (
                    name, "reached" if level == "over" else "nearly reached", spent[key], rules[key]), rules["stop"]
    return "", "", rules["stop"]


def _spend_gate(cfg, model):
    """Every paid request to a chat model passes here before it goes out."""
    payer = cfg.get("username")
    rules = _spend_rules(payer) if payer else {"on": False}
    if not rules["on"] or not rules["stop"]:
        return
    price = _model_rule(rules["prices"], cfg.get("provider"), model)
    if not price or not (price["in"] or price["out"]):
        return
    state = _spend_state(payer)
    if state and state[0] == "over":
        raise SpendingLimit(state[1] + " NOIR stopped here. Change it in Settings, AI model, Spending limits, or use a model without a price.")


def _usage_note(cfg, model, told):
    """Counts a request outside of a reply: chat titles, compaction and /v1."""
    use = _usage_read(told)
    if use:
        _usage_add(None, use, None, cfg.get("username"), cfg, model)


def _usage_of_chat(conv_id):
    """{"told", "cached"} over all replies of a chat whose provider reports its cache."""
    sums = {"told": 0, "cached": 0}
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        for (raw,) in db.execute("SELECT usage FROM messages WHERE conv_id=? AND usage IS NOT NULL", (conv_id,)):
            try:
                use = json.loads(raw)
                for key in sums:
                    sums[key] += int(use.get(key) or 0)
            except (ValueError, TypeError, AttributeError):
                continue
    return sums


def _usage_days(username, days):
    since = (_f18_local(_f18_dt.now(), username) - _f18_td(days=days - 1)).strftime("%Y-%m-%d")
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        db.row_factory = sqlite3.Row
        return [dict(r) for r in db.execute(
            "SELECT provider, model, SUM(requests) requests, SUM(input) input, SUM(told) told, SUM(cached) cached,"
            " SUM(output) output FROM usage_days WHERE username=? AND day>=? GROUP BY provider, model"
            " ORDER BY SUM(input) DESC", (username, since))]
