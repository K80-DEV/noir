# Which addresses NOIR may talk to. A part of NOIR: noir.py says how the parts belong together.

# ─── P1-C: round-2 audit remediation helpers (2026-09-22) ───────────────────
# The round-2 external audit caught what pass-1, AUDIT A, AUDIT B and my own
# P1-B patch all missed. These helpers back findings F2, F6, F9, F11 and N7;
# finding-side comments in the patched code name each scar. Do NOT "clean up"
# a guard below without reading its comment - they are all load-bearing.
# ─────────────────────────────────────────────────────────────────────────────

class _P1cRedirectGuard(urllib.request.HTTPRedirectHandler):
    """F2: urllib follows redirects by default and only strips content-
    length/content-type between hosts - Authorization rides along, and a
    "public" custom model endpoint can bounce the daemon's next request into
    loopback/LAN/metadata space. web_fetch got DNS pinning; the model path
    carries the API key, so it gets the same respect: non-owner custom
    endpoints re-run the P1-A wall on every hop, and credentials never cross
    a host boundary on a redirect - owner included."""

    def __init__(self, check=None, same_origin=False):
        self._check = check
        # P1-H/V (round-6 audit): a configuration-time validator (host
        # fence, private-allowed base policy) answers "may this URL be
        # configured", NOT "may this redirect be followed". "HA lives at
        # 192.0.2.50" is legitimate config; "HA just told you to go read
        # 192.0.2.1" is lateral movement. When same_origin is set, every
        # hop must land on the origin of the hop that produced it - chained,
        # that pins the whole redirect sequence to the configured origin.
        self._same_origin = same_origin
        urllib.request.HTTPRedirectHandler.__init__(self)

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self._same_origin:
            _so_o = urllib.parse.urlsplit(req.full_url)
            _so_n = urllib.parse.urlsplit(newurl)
            if ((_so_o.scheme, (_so_o.hostname or "").lower(), _so_o.port) !=
                    (_so_n.scheme, (_so_n.hostname or "").lower(), _so_n.port)):
                raise urllib.error.HTTPError(
                    newurl, 403, "redirect refused (leaves configured origin)",
                    headers, fp)
        if self._check is not None and self._check(newurl):
            raise urllib.error.HTTPError(newurl, 403,
                                         "redirect refused (private endpoint)",
                                         headers, fp)
        newreq = urllib.request.HTTPRedirectHandler.redirect_request(
            self, req, fp, code, msg, headers, newurl)
        if newreq is not None:
            try:
                # P1-D/E (round-3 audit, PROVEN): hostname-only comparison
                # KEPT the key across https->http downgrades (plaintext BYOK
                # on the wire) and across port changes on the same host.
                # Compare the full origin; strip on ANY difference. Implicit
                # vs explicit default port strips too - safe direction, no
                # real provider hops ports or schemes with a key attached.
                _oo = urllib.parse.urlsplit(req.full_url)
                _nn = urllib.parse.urlsplit(newurl)
                if ((_oo.scheme, (_oo.hostname or "").lower(), _oo.port) !=
                        (_nn.scheme, (_nn.hostname or "").lower(), _nn.port)):
                    for _h in ("Authorization", "x-api-key", "Cookie"):
                        try:
                            newreq.remove_header(_h)
                        except Exception:
                            pass
            except Exception:
                pass
        return newreq


def _provider_urlopen(cfg, req, timeout=300):
    """The ONE provider-call door: guard-wired urlopen. The owner keeps the
    intentional local-Ollama door (no per-hop wall on their own bases), but
    even the owner never carries credentials across hosts on a redirect.
    There is deliberately NO fallback path to a bare urlopen - if the guard
    plumbing ever explodes, the call fails, it does not go out unguarded."""
    _check = None
    if cfg.get("username") != DAEMON_OWNER:
        # R10-05: EVERY non-owner door gets the public wall and public DNS
        # pinning - not only "custom". "ollama" takes the same user-typed base
        # and was dialed under the owner's "any" policy, so DNS rebinding or a
        # redirect landed a resident on loopback/LAN. Hosted providers are
        # public, so this costs them nothing.
        _check = _custom_base_blocked
    # P1-J/H09: pinned connection (owner's intentional local door keeps its
    # key - policy "any" still vettes internal-RESERVED). The P1-A docstring's
    # "documented imperfection" line is hereby retired.
    _pol = "any" if _check is None else "public"
    _opener = _p1j_build_opener(_P1cRedirectGuard(_check), _pol)
    return _opener.open(req, timeout=timeout)
# ── P1-G/S + P1-G/R (round-5 audit): credentialed-call redirect fences ──
# Findings S and R: nine vault-key-carrying calls used bare urlopen; the
# stock handler forwards Authorization on every hop. Two doors, same class
# as _provider_urlopen above; every connector and the media POST route
# through one of them - there is no fallback to bare urlopen by design.
# NOTE: these call _P1cRedirectGuard defined ABOVE them in this slice, and
# the validators defined far below in their connector blocks - both resolve
# at CALL time, so file order does not matter (module fully loaded before
# serve_forever). Do not "fix" the ordering.
_P1G_CST_OPENER = None
def _cst_opener():
    """Shared guarded door for OAuth + static-token connectors.
    P1-H/V+N2 (round-6 audit): same-origin redirects replace the old reuse
    of configuration-time posture, and the id(check) cache (note N2 - id()
    recycles after GC) is gone with it. One door, one policy. Vendor hosts
    do not relocate; a vendor endpoint that 302s you off-origin IS the
    attack, not the vendor. The credential strip (below, in the guard)
    stays as defence in depth rather than the load-bearing wall."""
    global _P1G_CST_OPENER
    if _P1G_CST_OPENER is None:
        _P1G_CST_OPENER = urllib.request.build_opener(
            _P1cRedirectGuard(same_origin=True))  # P1-H/V
    return _P1G_CST_OPENER
_P1G_F17_OPENER = None
def _f17_post_opener():
    """P1-G/R: the media/audio generation POST carries the media key (or
    the chat provider key in current mode) - it gets the same per-hop wall
    as the chat provider. The old code fenced the credential-less download
    and left THIS hop bare; finding R, fenced backwards."""
    global _P1G_F17_OPENER
    if _P1G_F17_OPENER is None:
        _P1G_F17_OPENER = _p1j_build_opener(
            _P1cRedirectGuard(_f17_guard_base), "public")  # P1-J/H09
    return _P1G_F17_OPENER


# F11: positive allowlist for the .cairn settings import. Restorable =
# non-secret per-user settings: UI prefs, model selection (endpoint choice is
# fine - keys are not stored here, and the redirect guard fences misuse),
# public client ids, connector URLs. Everything secret-shaped or daemon-
# privileged is simply NOT on this list: model_key_*, search_key_*,
# model_key_media, v1_token, oauth_redirect_base, opnsense_key.
_NOIR_SAFE_SETTINGS = frozenset({
    "active_prompt",
    "audiogen_mode", "audiogen_model", "audiogen_voice",
    "embed_model", "conv_search", "conv_sim_min",
    "mcp_servers",
    "compaction_prompt", "compaction_threshold", "compaction_media", "compaction_model", "notebook", "web_face", "warm_up", "context_budget", "model_limits",
    "custom_instructions", "google_client_id",
    "imagegen_cf_account", "imagegen_kind", "imagegen_mode",
    "imagegen_model", "imagegen_size", "logs_level", "logs_retention",
    "max_tokens", "mediagen_max_mb", "model", "model_params",
    "ms_client_id",
    "search_n", "search_provider", "temperature", "theme",
    "timezone", "title_gen", "title_prompt", "tool_notes", "tools_disabled", "top_p", "keep_going",
})
# P1-D/B1 (round-3 audit): DESTINATION keys are OFF this list - ha_url,
# opnsense_url, model_custom, model_provider, imagegen_base, audiogen_base,
# search_custom removed. The F11 reasoning ("keys are not stored here") was
# half right: the keys are not STORED there, they are SENT there on the next
# call, so a foreign .cairn archive that repointed a destination would
# receive our vault-sealed or BYOK credentials on the wire. Endpoint choice is
# a deliberate act in Settings, never a side effect of an import.
# (search_custom is Mara's addition to the auditor's list: its {{api_key}}
# template ships search keys to whatever URL the setting names. nc_url and
# nc_user left the list as well when Nextcloud was allowed on the internet.)

# F6: a password attempt against a MISSING username must burn the same
# PBKDF2-600k iterations a real row costs - otherwise response time is a
# username oracle (and free CPU for the attacker, paid by us, on every real
# username guess). Salt is per-boot random; the derived hash never matters.
_P1C_DUMMY_SALT = os.urandom(16).hex()

# F7: once-per-owner warning so a held task does not log-spam every minute.
_f18_skip_logged = set()

# N7: sessions used to die only lazily, on access - expired rows for users
# who never come back piled up forever. Purge piggybacks the F18 loop, hourly.
_p1c_last_purge = [0.0]


def _p1c_session_purge():
    _now = time.time()
    if _now - _p1c_last_purge[0] < 3600:
        return 0
    _p1c_last_purge[0] = _now
    with _reg_db() as db:
        cur = db.execute(
            "DELETE FROM sessions WHERE (expires_at IS NOT NULL AND expires_at < ?)"
            " OR (last_seen IS NOT NULL AND last_seen < ?)",
            (_now, _now - SESSION_IDLE_MAX))
        db.commit()
        n = cur.rowcount
    if n:
        log.info("P1-C/N7: purged %d dead session row(s)", n)
    return n


_P1C_NET_INSTALLED = False  # P1-D/N6: installing twice would double-wrap
def _p1c_install_dispatch_safety():
    """F9 (general): an unhandled exception inside do_GET/do_POST used to die
    in the handler thread with NO response and a dangling connection. Wrap
    dispatch: log it, emit 500 ONLY if no response was started yet
    (end_headers marks the point of no return - a second response on a
    started connection is exactly the keep-alive desync F1 fixed), and always
    close the socket after so nothing hangs. Module-level wrap instead of
    indenting two 600-line methods: smallest patch that cannot miss a branch."""
    global _P1C_NET_INSTALLED
    if _P1C_NET_INSTALLED:  # P1-D/N6: a second install would nest wrappers
        return
    _P1C_NET_INSTALLED = True
    def _wrap(_name):
        _orig = getattr(MaraHandler, _name)

        def _wrapped(self, _f=_orig, _n=_name):
            # P1-D/C (round-3 audit, PROVEN): BaseHTTPRequestHandler reuses
            # ONE handler instance for every request on a keep-alive
            # connection. _resp_started was set in end_headers and never
            # reset - after the first response the net was DEAD for the rest
            # of the connection, swallowing every later crash with no reply:
            # exactly the dangling client F9 exists to prevent. This wrapper
            # runs exactly once per request, so reset here.
            self._resp_started = False
            try:
                _f(self)
            except Exception as _b15_e:
                try:
                    if isinstance(_b15_e, (BrokenPipeError, ConnectionResetError, ConnectionAbortedError)):
                        # AUDIT/B15: the peer hung up while we were writing to
                        # it (closed tab, phone left wifi, curl ^C). That is
                        # weather, not a crash - it used to be logged as an
                        # "unhandled exception" with a 20-line traceback, which
                        # buries the real ones. One INFO line; the 500 attempt
                        # and the close below are unchanged.
                        log.info("%s: connection dropped mid-request (%s) - %s", _n,
                                 str(getattr(self, "requestline", ""))[:120], type(_b15_e).__name__)
                    else:
                        log.exception("%s unhandled exception (%s)", _n,
                                      str(getattr(self, "requestline", ""))[:120])
                except Exception:
                    pass
                if not getattr(self, "_resp_started", False):
                    try:
                        # P1-D/D1 (round-3 audit): a crash AFTER send_response
                        # but BEFORE end_headers leaves a half-built header
                        # block in _headers_buffer; _json would append a SECOND
                        # status line into it - the F1 shape reintroduced by
                        # the F9 fix itself. Discard the partial block, then
                        # respond cleanly.
                        self._headers_buffer = []
                        self._json(500, {"error": "internal error"})
                    except Exception:
                        pass
                self.close_connection = True

        _wrapped.__name__ = _name
        setattr(MaraHandler, _name, _wrapped)

    for _name in ("do_GET", "do_POST", "do_OPTIONS"):  # P1-D/N2: consistency, three-line handler but no exceptions
        _wrap(_name)

def _family_source(username):
    """0.6l (K80 S21 design 2026-09-23): a family member's chat traffic rides
    the OWNER's BYOK - their requests pay the owner's keys and endpoint so
    their prompts never touch a stranger's provider. Returns
    (settings_username, rides_owner). Any read failure degrades to
    self-reliance (own settings), never accidentally to the owner's purse."""
    if username == DAEMON_OWNER:
        return username, False
    try:
        u = registry_get_user(username)
    except Exception:
        return username, False
    if u is None:
        return username, False
    if _is_share_principal(username):
        # S06 (0.6q): a share rides the SHARER's provider + keys (K80:
        # "API calls are the person sharing API and model as well as tiers."
        # Keys are NEVER copied into the share namespace - custody stays
        # in the sharer's write-only rows (same pattern as family above).
        # Dead share -> self-reliance (which has no keys -> clean 503).
        _sh = share_get_by_principal(username)
        if _sh is not None and _share_alive(_sh):
            return _sh["owner"], True
        return username, False
    try:
        fam = ("family" in u.keys()) and int(u["family"] or 0) == 1
    except Exception:
        fam = False
    if not fam:
        return username, False
    if u["status"] != "active":
        return username, False
    return DAEMON_OWNER, True

def model_config(username, override=None):
    """S4e's single resolver: provider + key + model id from per-user settings.

    Returns (cfg, err). cfg is None (with an actionable err) when no key is
    configured for the selected provider — the 503 contract.
    F21: optional per-conversation override {"provider": id, "model": id};
    it changes WHICH provider/model resolves, never where keys come from."""
    src_user, _rides = _family_source(username)
    username = src_user  # 0.6l: a family row resolves provider/base/key/model
                         # as the owner's own settings. The door is then the
                         # OWNER's door end to end - the P1-A/Q2 custom-base
                         # guard stays owner-exempt because the base string is
                         # owner-chosen, not family-chosen. Keys are never
                         # duplicated for this; they live only in the owner's
                         # write-only settings rows.
    prov = get_setting("model_provider", "featherless", username) or "featherless"
    if prov not in MODEL_PROVIDER_IDS:
        prov = "featherless"
    # F21: conversation-level override wins over settings. Validated here too
    # (belt and suspenders - _f21_conv_override validates on READ as well).
    _f21_model = None
    if isinstance(override, dict):
        _f21_p = override.get("provider")
        if isinstance(_f21_p, str) and _f21_p in MODEL_PROVIDER_IDS:
            prov = _f21_p
        _f21_m = override.get("model")
        if isinstance(_f21_m, str) and _f21_m.strip():
            _f21_model = _f21_m.strip()[:200]
    meta = [p for p in MODEL_PROVIDERS if p[0] == prov][0]
    name, base, native = meta[1], meta[2], meta[3]
    if prov in ("custom", "ollama"):
        # Ollama (local): Custom's sibling with a working default base, so a
        # same-box Ollama needs zero typing; an edited Base URL (LAN model
        # box) overrides. Custom keeps its "you must paste a URL" rule.
        raw = (get_setting("model_custom", "", username) or "").strip()
        parsed = ""
        if raw:
            if raw.startswith("{"):
                try:
                    parsed = str(json.loads(raw).get("base_url") or "").strip()
                except Exception:
                    parsed = ""
            else:
                parsed = raw
        if prov == "custom":
            base = parsed
        elif parsed:
            base = parsed
        if not base:
            return None, ("Custom model endpoint not configured — open Settings, pick Custom, "
                          "and paste the OpenAI-compatible base URL")
        if username != DAEMON_OWNER:
            # P1-A/Q2 (K80 ruling 2026-09-22): non-owners get public
            # endpoints only - see _custom_base_blocked. This now covers the
            # ollama default (loopback) too: the local door stays owner-only.
            _cberr = _custom_base_blocked(base)
            if _cberr:
                return None, (name + " endpoint refused (" + _cberr +
                              "). Non-owner accounts use public endpoints; "
                              "the local-model door belongs to the owner.")
    key = get_setting("model_key_" + prov, "", username) or ""
    if not key and prov in ("custom", "ollama"):
        # F19/QoL (K80 2026-09-22, shipped 0.6g): local OpenAI-compatible
        # servers (Ollama & friends) ignore Authorization, but the whole
        # header pipeline needs a non-empty value. Owner keeps the local
        # door; non-owners were refused loopback bases upstream anyway.
        key = "no-key"
    if not key:
        return None, name + " API key not configured — open Settings, pick Model, and paste your key"
    if not (base.startswith("https://") or base.startswith("http://")):
        return None, "Model endpoint must be an http(s) URL — that is the only door"
    return {"provider": prov, "name": name, "base": base.rstrip("/"), "key": key,
            "model": _f21_model or get_setting("model", DEFAULT_MODEL, username),
            "username": username,  # P1-C/F2: the redirect guard needs to know whose door this is
            "native": native, "rides_owner": _rides}, None


def model_headers(cfg):
    if cfg["native"]:
        return {"Content-Type": "application/json", "x-api-key": cfg["key"],
                "anthropic-version": "2023-06-01",
                "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
    return {"Content-Type": "application/json", "Authorization": "Bearer " + cfg["key"],
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
