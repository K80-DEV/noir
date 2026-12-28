# Model providers. A part of NOIR: noir.py says how the parts belong together.

# ───: model provider BYOK ───────────────────────────
# ONE resolver, ONE OpenAI-compat adapter, ONE small Anthropic-native adapter.
# The shared file key is no longer the default path: provider + write-only key
# live in per-user settings. No key configured = clean 503 + a pointer to
# Settings (web = error card, /v1 = OAI-style JSON). MODEL != PRIVILEGE: tier
# tool gating is untouched by this layer.
#
# Wire formats:
#   OAI-compat (featherless, openai, openrouter, gemini, groq, mistral,
#   together, chutes, deepseek, qwen, opencode, custom): POST {base}/chat/completions, Bearer auth, OAI SSE.
#   Anthropic (native): POST {base}/messages, x-api-key + anthropic-version,
#   Anthropic SSE converted to OAI-shaped chunks on the way in, so the
#   daemon's battle-tested OAI processing loop is shared, unbranched.
#
# Custom provider = an OpenAI-compatible base URL chosen by the user in
# Settings (http/https only, checked at use time). That URL is typed by an
# authenticated user, not by the model — it is user config, so (unlike
# web_fetch) no SSRF private-range guard is applied. Self-hosted endpoints
# (Ollama, LM Studio) are a supported use case.
#
# get_api_key / KEY_PATH stay defined but unused by the model path — the
# file stays on disk as a documented ROLLBACK seam (revert the daemon and it
# works again; wiping the file is the owner's call).

MODEL_PROVIDERS = (
    ("featherless", "Featherless", "https://api.featherless.ai/v1", False),
    ("openai", "OpenAI", "https://api.openai.com/v1", False),
    ("openrouter", "OpenRouter", "https://openrouter.ai/api/v1", False),
    ("gemini", "Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", False),
    ("anthropic", "Anthropic", "https://api.anthropic.com/v1", True),
    ("groq", "Groq", "https://api.groq.com/openai/v1", False),
    ("mistral", "Mistral", "https://api.mistral.ai/v1", False),
    ("together", "Together", "https://api.together.xyz/v1", False),
    ("chutes", "Chutes", "https://llm.chutes.ai/v1", False),
    ("deepseek", "DeepSeek", "https://api.deepseek.com", False),
    ("qwen", "Qwen", "https://dashscope-intl.aliyuncs.com/compatible-mode/v1", False),
    ("opencode", "OpenCode Go", "https://opencode.ai/zen/go/v1", False),
    ("ollama", "Ollama (local)", "http://127.0.0.1:11434/v1", False),
    ("custom", "Custom", "", False),
)
MODEL_PROVIDER_IDS = tuple(p[0] for p in MODEL_PROVIDERS)


def _providers_off(username):
    """The providers an account has turned off. Their keys and addresses are kept, but nothing is sent to them."""
    try:
        off = json.loads(get_setting("providers_off", "", username) or "[]")
    except ValueError:
        return []
    return [p for p in off if p in MODEL_PROVIDER_IDS] if isinstance(off, list) else []


def _provider_choices(username):
    """What a page offers. One that is off stays in the list, or a page could not show where it is still chosen."""
    off = _providers_off(_family_source(username)[0])
    return [{"id": p[0], "name": p[1] + (" (off)" if p[0] in off else "")} for p in MODEL_PROVIDERS]


def _service_key(username, provider, title):
    """(key, None), or ("", why not), for what else uses the key of a model provider: pictures, speech, listening."""
    source = _family_source(username)[0]
    if provider in _providers_off(source):
        return "", "%s is turned off in the settings" % title
    key = str(get_setting("model_key_" + provider, "", source) or "")
    return key, None if key else "there is no API key for %s" % title
EMBED_PROVIDER_IDS = tuple(p[0] for p in MODEL_PROVIDERS if not p[3] and p[0] not in ("deepseek", "opencode"))  # these have no embeddings
MODEL_KEY_PROVIDERS = tuple(p[0] for p in MODEL_PROVIDERS)  # every provider needs a key

# Per-user model shortcuts ("saved models").
# The chat model bar and the Settings Model card both read this list;
# free-text model ids STAY valid everywhere (a 22k-model Featherless
# catalog cannot be a bare <select>) - shortcuts just save typing
# 64-char ids on a phone. Stored as ONE JSON row in the per-user
# settings table: [{"provider": "<id>", "model": "<id>", "label": "..."}]
# Model ids and provider ids are not secret. Deliberately NOT on
# _NOIR_SAFE_SETTINGS yet: a .noir import carrying someone else's
# shortcut list is harmless but pointless until the owner rules she wants
# shortcuts to travel between boxes.
_SAVED_MODELS_MAX = 40
_SAVED_MODEL_ID_RE = re.compile(r"[A-Za-z0-9._:/\-\u00a1-\uffff]{1,256}")
def _saved_models_parse(raw):
    # All-or-nothing contract: a bad SHAPE is an error the
    # caller must surface as a 400 - never a half-applied list.
    # Returns (clean_list, "") or (None, "reason").
    if raw is None or str(raw).strip() == "":
        return [], ""
    try:
        data = json.loads(str(raw))
    except Exception:
        return None, "saved_models is not valid JSON"
    if not isinstance(data, list):
        return None, "saved_models must be a list"
    if len(data) > _SAVED_MODELS_MAX:
        return None, "too many saved models (max %d)" % _SAVED_MODELS_MAX
    out, seen = [], set()
    for i, it in enumerate(data):
        if not isinstance(it, dict):
            return None, "saved_models[%d] is not an object" % i
        prov = str(it.get("provider") or "").strip()
        mdl = str(it.get("model") or "").strip()
        if prov not in MODEL_PROVIDER_IDS:
            return None, "saved_models[%d] has an unknown provider" % i
        if not _SAVED_MODEL_ID_RE.fullmatch(mdl):
            return None, ("saved_models[%d] has a bad model id (1-256 chars, "
                          "no spaces or control characters)") % i
        label = str(it.get("label") or "").strip()[:64]
        k = (prov, mdl.lower())
        if k in seen:
            continue
        seen.add(k)
        out.append({"provider": prov, "model": mdl, "label": label})
    return out, ""
def _saved_models(username):
    # Read path: hand-edited junk in the DB degrades to empty, never 500s.
    lst, err = _saved_models_parse(get_setting("saved_models", "", username) or "")
    return [] if err else (lst or [])
# The 128K floor / 1M cap on context_budget are RETIRED (the owner
# 10:34/11:36 — any model, even local, no matter the size). No floor, no
# ceiling; the settings page warns when the window is smaller than the
# prompt instead. The constants go with the two clamps that used them.
# Custom model parameters — size cap + reserved keys. The reserved
# keys have their own fields (or would break the daemon's own streaming /
# tool plumbing); rejected at save time, re-filtered at request time.
MODEL_PARAMS_MAX = 4096
RESERVED_MODEL_KEYS = frozenset((
    "model", "messages", "stream", "tools", "tool_choice",
    "temperature", "max_tokens", "top_p", "extra_params"))


def _model_rules(raw, numbers):
    """A list of rules for one model or for a whole provider (model ""), each with the given numbers.
    numbers: {name: (type, smallest, largest, needed)}. Returns (list, "") or (None, what is wrong)."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except ValueError:
            return None, "not valid JSON"
    if not isinstance(raw, list) or len(raw) > 200:
        return None, "must be a list of at most 200 entries"
    out, seen = [], set()
    for it in raw:
        prov, mdl = (str(it.get("provider") or ""), str(it.get("model") or "").strip()) if isinstance(it, dict) else ("", "")
        if prov not in MODEL_PROVIDER_IDS or mdl and not _SAVED_MODEL_ID_RE.fullmatch(mdl):
            return None, "unknown provider or a model name that cannot be right: " + (mdl or prov or "?")[:80]
        name = mdl or [p[1] for p in MODEL_PROVIDERS if p[0] == prov][0]
        if (prov, mdl.lower()) in seen:
            return None, name + " is there twice"
        seen.add((prov, mdl.lower()))
        rule = {"provider": prov, "model": mdl}
        for key, (kind, low, high, needed) in numbers.items():
            if it.get(key) in (None, "") and not needed:
                continue
            try:
                rule[key] = kind(it.get(key))
                if isinstance(it.get(key), bool) or not low <= rule[key] <= high:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                return None, "a number is missing or not possible for " + name
        out.append(rule)
    return out, ""


def _model_rule(rules, provider, model):
    """The rule for exactly this model, else the one for its provider, else None."""
    mine = [r for r in rules if r["provider"] == provider]
    name = str(model or "").lower()
    return next((r for r in mine if r["model"].lower() == name and name), None) or next((r for r in mine if not r["model"]), None)


_LIMIT_NUMBERS = {"tokens": (int, 1, 1000000000, True)}


def _model_limits(username):
    return _model_rules(get_setting("model_limits", "", username) or "[]", _LIMIT_NUMBERS)[0] or []


def _model_of_chat(username, conv_id):
    """Provider and model that the next message in this chat goes to (model_config without the keys)."""
    payer = _family_source(username)[0]
    own = _f21_conv_override(conv_id) or {}
    return {"provider": own.get("provider") or get_setting("model_provider", "featherless", payer) or "featherless",
            "model": own.get("model") or get_setting("model", DEFAULT_MODEL, payer), "username": payer}


def ctx_budget(username, cfg=None):
    """Per-user context window (default CONTEXT_BUDGET). no floor, no
    ceiling — any model, even local, no matter the size. Only structural
    guard: positive; 0/negative falls back to the default, never through.
    With cfg, a limit for that model or its provider comes first."""
    if cfg:
        for who in dict.fromkeys((username, cfg.get("username"))):
            rule = who and _model_rule(_model_limits(who), cfg.get("provider"), cfg.get("model"))
            if rule:
                return rule["tokens"]
    v = get_setting("context_budget", None, username)
    try:
        v = int(v)
    except (TypeError, ValueError):
        return CONTEXT_BUDGET
    return v if v >= 1 else CONTEXT_BUDGET


# ───: resolve ONCE, dial ───
# the IP you vetted. Every SSRF gate in this file answers "may this URL be
# dialed" from its own getaddrinfo; urllib then resolved AGAIN when the
# connection was made - a TTL-0 attacker record can answer PUBLIC at the
# check and 127.0.0.1 at the connect (the docstring itself called this
# documented imperfection). These handlers close the window where it is
# actually exploited: inside the connection. One resolution, every answer
# vetted, dial vetted IPs in order, while SNI, Host and certificate
# STAY on the original hostname (the discipline _web_request already keeps
# for web_fetch). Policies:
#   "public" - every answer must be is_global (mirrors _custom_base_blocked
#              and _f17_guard_base; internal hostnames refused)
#   "lan_ok" - RFC1918 allowed, internal-RESERVED still refused (the
#              updater's owner LAN dev mode; _f20_guard keeps its posture)
#   "any" - owner's own custom base: the local-Ollama door stays open
#              the win is the single vetted resolution; the
#              metadata-block ranges are refused under EVERY policy
# Fail closed everywhere: no answers, garbage or policy-missing answers
# raise before a socket opens. No proxy tunnels on these doors.
import http.client as _p1j_hc
import ipaddress as _p1j_ip
import socket as _p1j_sock
def _p1j_vet(host, port, policy):
    h = (host or "").strip("[]").lower()
    if not h:
        raise urllib.error.URLError("pinned connect: empty host")
    if policy != "any" and (h == "localhost" or h.endswith(
            (".local", ".internal", ".localhost", ".home.arpa"))):
        raise urllib.error.URLError("pinned connect: internal hostname refused")
    try:
        infos = _p1j_sock.getaddrinfo(h, port)
    except Exception:
        raise urllib.error.URLError("pinned connect: " + h + " does not resolve (fail closed)")
    # Keep EVERY answer in resolver order (getaddrinfo RFC 6724
    # preference) and dedupe WITHOUT sorting - lexicographic order can put a
    # dead IPv6 literal ahead of a live IPv4. The list IS the contract:
    # connect walks it until one address dials.
    ans = []
    for _i in infos:
        _a = _i[4][0]
        if _a not in ans:
            ans.append(_a)
    if not ans:
        raise urllib.error.URLError("pinned connect: " + h + " resolves to nothing")
    for a in ans:
        try:
            ip = _p1j_ip.ip_address(a)
        except ValueError:
            raise urllib.error.URLError("pinned connect: unparsable DNS answer")
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            raise urllib.error.URLError("pinned connect: internal-reserved address")
        if policy == "public" and not ip.is_global:
            raise urllib.error.URLError("pinned connect: non-public DNS answer")
    return ans  # Every vetted answer, resolver order (list)
_P1J_CONN_CACHE = {}
# The socket each thread's in-flight provider call is riding, so a
# cancel can actually interrupt it. The P3.6c kill switch used to call
# resp.close from the watchdog thread - but the response's BufferedReader
# holds its lock for as long as the agent thread is blocked in a read, so
# that close simply WAITED for the read it was meant to interrupt. Measured
# on the stub provider: Stop during a silent 20 s prefill took effect at
# second 20, on the first turn and on every later one. (Stop mid-answer
# worked only because the chunk loop re-checks the event between tokens.)
# shutdown on the socket is the one cross-thread call that wakes a blocked
# recv. Weak values: an entry disappears with its socket, nothing to sweep.
import weakref as _b7_weakref
_P1J_LIVE = _b7_weakref.WeakValueDictionary()   # thread ident -> live provider socket
def _p1j_abort_thread_call(tid):
    """Wake thread `tid` out of a blocked provider connect/read by shutting
    its socket down at the TCP layer. True when a live socket was signalled.
    The base-class shutdown is used on purpose: SSLSocket.shutdown first
    drops its SSL object, which the blocked reader is still standing on."""
    try:
        _s = _P1J_LIVE.get(tid)
    except Exception:
        _s = None
    if _s is None:
        return False
    try:
        _p1j_sock.socket.shutdown(_s, _p1j_sock.SHUT_RDWR)
    except Exception:
        return False   # already closed - nothing was blocked on it
    return True
def _p1j_conn_class(base_cls, policy):
    key = (base_cls, policy)
    cls = _P1J_CONN_CACHE.get(key)
    if cls is not None:
        return cls
    is_https = issubclass(base_cls, _p1j_hc.HTTPSConnection)
    class _P1JPinned(base_cls):
        def connect(self):
            if getattr(self, "_tunnel_host", None):
                # (v-report): a tunnel means the PROXY picks the ultimate
                # destination and _p1j_vet never sees that choice. The old
                # branch deferred to base-class connect under a "none
                # configured" assumption - the moment the environment hands
                # us a proxy, that assumption IS the bypass. Refuse instead:
                # these doors are direct-only. If a proxy is ever genuinely
                # needed, implement a vetted-proxy handler that checks the
                # ultimate destination and blocks private/link-local (the
                # Alternative) - do NOT re-open this branch.
                raise urllib.error.URLError("proxy tunnel disallowed by IP policy")
            port = self.port if self.port is not None else (443 if is_https else 80)
            # Walk every vetted answer in resolver order until one
            # connects - a dead first address must not fail the whole call.
            sock = None
            last = None
            for ip in _p1j_vet(self.host, port, policy):
                try:
                    sock = _p1j_sock.create_connection((ip, port), self.timeout,
                                                       self.source_address)
                    break
                except OSError as e:
                    last = e
            if sock is None:
                raise last or OSError("pinned connect: no address connected")
            if is_https:
                # cert + SNI stay on the ORIGINAL hostname: pinning the IP
                # must NEVER mean pinning around the certificate
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
            else:
                self.sock = sock
            try:
                _P1J_LIVE[_p1b_threading.get_ident()] = self.sock
            except Exception:
                pass
    _P1J_CONN_CACHE[key] = _P1JPinned
    return _P1JPinned
class _P1J_HTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, policy="public"):
        self._p1j_policy = policy
        urllib.request.HTTPHandler.__init__(self)
    def http_open(self, req):
        return self.do_open(_p1j_conn_class(_p1j_hc.HTTPConnection, self._p1j_policy), req)
class _P1J_HTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, policy="public"):
        self._p1j_policy = policy
        urllib.request.HTTPSHandler.__init__(self)
    def https_open(self, req):
        return self.do_open(_p1j_conn_class(_p1j_hc.HTTPSConnection, self._p1j_policy),
                            req, context=self._context)
def _p1j_build_opener(redirect_guard, policy):
    # mirrors build_opener's defaults with the plain HTTP/HTTPS handlers
    # swapped for the pinned pair (dispatch order: first handler with
    # {scheme}_open wins - a bare build_opener would keep the default
    # unpinned handlers ahead of ours).
    op = urllib.request.OpenerDirector()
    # EMPTY proxy map. An env-honoring ProxyHandler hands the dial to
    # the proxy, which then re-resolves the destination on ITS terms -
    # outside every policy above. Direct-only, same posture the NC door
    # took (CPython never even registers an empty ProxyHandler, so
    # nothing in the chain consults the environment).
    for _h in (urllib.request.ProxyHandler({}), urllib.request.UnknownHandler(),
               redirect_guard, _P1J_HTTPHandler(policy), _P1J_HTTPSHandler(policy),
               urllib.request.HTTPDefaultErrorHandler(),
               urllib.request.HTTPErrorProcessor()):
        op.add_handler(_h)
    return op
def _custom_base_blocked(base):
    """A NON-owner custom model endpoint may
    only live on the public internet. This is the structural kill-shot for
    the audited chain model_custom -> http://127.0.0.1:8470/v1 (a user
    riding the daemon owner's key and identity through a self-addressed
    request). The OWNER is exempt - a local Ollama on loopback is the front
    door of the whole BYOK-at-home idea. Known imperfection (documented,
    P2): DNS can flip between this check and the provider call; full
    pinning of chat traffic is a bigger surgery. Returns reason or None."""
    import ipaddress as _cip
    import socket as _csock
    try:
        _chost = (urllib.parse.urlsplit(str(base)).hostname or "").strip("[]").lower()
    except Exception:
        return "unparseable endpoint"
    if not _chost:
        return "endpoint has no hostname"
    if _chost == "localhost" or _chost.endswith((".local", ".internal", ".localhost", ".home.arpa")):
        return "internal hostname"
    try:
        _cip.ip_address(_chost)
        _cips = [_chost]  # IP literal: the answer is already in hand
    except ValueError:
        try:
            _cips = [i[4][0] for i in _csock.getaddrinfo(_chost, None)]
        except Exception:
            # Addendum: FAIL CLOSED. The old "the call
            # fails on its own" reasoning was a TOCTOU door - a name that does
            # not resolve at the check may resolve to 127.0.0.1 at the call.
            return "endpoint does not resolve"
    if not _cips:
        return "endpoint resolves to nothing"
    for _cs in _cips:
        try:
            if not _cip.ip_address(_cs).is_global:
                return "endpoint resolves to a private/internal address"
        except ValueError:
            return "endpoint resolves to garbage"
    return None
