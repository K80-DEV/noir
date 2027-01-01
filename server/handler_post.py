# POST requests. A part of NOIR: noir.py says how the parts belong together.

class _PostRoutes:
    def do_POST(self):
        if self._door_bounce():
            return
        path = self._clean_route()
        # Same-origin belt for POST. SameSite=Lax already hides
        # cookies from cross-site POSTs; this is the second latch. A client
        # that SENDS Origin must match our Host; CLI/apps that omit Origin
        # pass (they cannot be CSRF'd from a web page). IPv4 hostnames only -
        # bare IPv6-literal access is not a supported shape.
        _o = (self.headers.get("Origin") or "").strip()
        if _o:
            # Canonical compare - scheme must be http(s), hostname AND
            # effective port must match. The old latch compared hostnames
            # only, so a page at http://127.0.0.1:1234 could POST to
            # 127.0.0.1:8470. When Host carries no port, a default Origin
            # port (80/443) is same-origin; a Host WITH a port must match
            # exactly. Scheme is deliberately NOT compared to transport
            # truth: TLS-terminating proxies forward plain HTTP with or
            # without X-Forwarded-Proto, and scheme-vs-config belongs with
            # the configured-public-origin work, not bolted on blind.
            try:
                _ou = urllib.parse.urlsplit(_o)
                _oh = (_ou.hostname or "").lower()
                _os = (_ou.scheme or "").lower()
                _op = _ou.port or (443 if _os == "https" else 80)
            except Exception:
                _oh = _os = ""
                _op = -1
            _host = self.headers.get("Host") or ""
            _hh = _host.rsplit(":", 1)[0].lower()
            try:
                _ok_port = (_op == int(_host.rsplit(":", 1)[1]))
            except Exception:
                _ok_port = (_op in (80, 443))
            if (not _oh or _os not in ("http", "https")
                    or _oh != _hh or not _ok_port):
                self._json(403, {"error": "cross-origin request refused"})
                return
        if path.startswith(_MOBILE_SYNC_PATH + "/"):
            _mobile_sync_handler(self, path, write=True)
            return
        if path == "/api/share/login":  # S06 guest door (rate-limited inside)
            _share_login(self)
            return
        if path == "/api/shares":  # S06 share management (actions inside)
            _shares_api_post(self)
            return
        if path == "/api/shares/presence":  # Presence beacon (sharer side)
            _share_presence_post(self)
            return
        if path == "/api/share-approvals":  # Inbox decisions
            _share_approvals_api_post(self)
            return
        if path == "/api/share-memories":  # Memory review actions
            _share_memories_api_post(self)
            return
        if path == "/api/setup/owner":
            # The wizard's one API. Everything lives in _f19_setup_owner:
            # rate limit, risk-ack SHA check, field rules, and the
            # BEGIN IMMEDIATE zero-registry weld re-check.
            _f19_setup_owner(self)
            return
        if path in ("/api/vault-key/gen-box", "/api/vault-key/gen-usb",
                    "/api/vault-key/check", "/api/vault-key/skip", "/api/vault-key/keys"):
            # These shipped in do_GET by mistake; both lockbox JS
            # callers POST them (they write). GET now 404s, as it should.
            u = _lockbox_owner(self)
            if not u:
                return
            if path == "/api/vault-key/gen-box":
                _lockbox_gen_box(self, u)
            elif path == "/api/vault-key/gen-usb":
                _lockbox_gen_usb(self, u)
            elif path == "/api/vault-key/check":
                _lockbox_check(self, u)
            elif path == "/api/vault-key/keys":
                _keys_switch(self, u)
            else:
                _lockbox_skip(self, u)
            return
        if path.startswith("/api/ha/"):
            _ha_route_post(self, path)
            return
        if path.startswith("/api/update/"):
            # Owner-only updater API; per-route checks live in the block.
            _f20_route_post(self, path)
            return
        if path == "/api/chat":
            self._handle_chat()
        elif path.startswith("/api/conversations/") and path.endswith("/title"):
            self._handle_conv_title(path[len("/api/conversations/"):-len("/title")])
        elif path.startswith("/api/conversations/") and path.endswith("/delete"):
            self._handle_conv_delete(path[len("/api/conversations/"):-len("/delete")])
        elif path == "/api/memory":
            self._handle_memory_post()
        elif path == "/api/skills":
            self._handle_skills_post()
        elif path == "/api/vault":
            self._handle_vault_post()
        elif path == "/api/vault/delete":
            self._handle_vault_delete()
        elif path == "/api/push":
            body = self._json_object_body(4096)
            if body is not None:
                _push_api(self, body)
        elif path == "/api/connections":
            body = self._json_object_body(65536)
            if body is not None:
                _cx_api(self, "", body)
        elif path == "/api/cmd-approvals":
            # Approve OR deny - deny is as loud as approve.
            ua = self._auth_user()
            if not ua:
                self._json(401, {"error": "authentication required"})
                return
            if ua["status"] != "active" or ua["role"] == "guest":
                self._json(403, {"error": "not for this account"})
                return
            ab = self._read_body(65536)
            if ab is None:
                return
            try:
                ab = json.loads(ab)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(ab, dict):
                self._json(400, {"error": "JSON body must be an object"})
                return
            if ab.get("action") == "allow_all":
                if ua["role"] not in ("owner", "admin"):
                    self._json(403, {"error": "owner only"})
                    return
                on = ab.get("on")
                if not isinstance(on, bool):
                    self._json(400, {"error": "on must be true or false"})
                    return
                if on and SHELL_APPROVAL == "always":
                    self._json(409, {"error": "This server is set to ask about every command."})
                    return
                set_setting(_ALLOW_COMMANDS_KEY, "1" if on else "0", ua["username"])
                log_event(ua["username"], "credshell.approval.mode", allow_all=on)
                self._json(200, {"ok": True, "allow_all": on})
                return
            aid_s = str(ab.get("id") or "")
            act = str(ab.get("action") or "")
            decided = ""
            tool_nm = ""
            with _APPROVAL_LOCK:
                p = _APPROVALS.get(aid_s)
                if p and not _approval_visible(ua, p):
                    p = None
                if p:
                    tool_nm = p.get("tool", "")
                    if act == "approve" or (act == "approve_site" and p.get("site")) or (act == "approve_minutes" and p.get("lasting")):
                        p["minutes"] = act == "approve_minutes"
                        if act == "approve_site":
                            sites = _link_sites(p["user"])
                            if p["site"] not in sites and len(sites) < _LINK_SITES_MAX:
                                set_setting(_LINK_SITES_KEY, json.dumps(sites + [p["site"]]), p["user"])
                        p["approved"] = True
                        decided = "approve"
                    elif act == "deny":
                        _APPROVALS.pop(aid_s, None)
                        p["denied"] = True
                        decided = "deny"   # deny SUCCEEDS loud: 200 + journal, not a fake 409
            if not decided:
                if p is None:
                    self._json(409, {"error": "no such pending approval (expired or already used)"})
                else:
                    self._json(400, {"error": "action must be approve or deny"})
                return
            log_event(ua["username"], "credshell.approval.decided",
                      decision=decided, approval=aid_s, tool=tool_nm)
            self._json(200, {"ok": True, "decision": decided})
        elif path == "/api/tasks":
            _f18_api_post(self)
        elif path == "/api/tasks/run":
            u = _f18_guard(self)
            body = self._json_object_body() if u else None
            if body is not None:
                self._json(*_task_run_now(u, body.get("id"), body.get("ha_test") is True))
        elif path == "/api/tasks/defaults":
            u = _f18_guard(self)
            body = self._json_object_body() if u else None
            if body is not None:
                self._json(*_task_defaults_core(u, body))
        elif path == "/api/tasks/delete":
            _f18_api_delete(self)
        elif path == "/api/loops/start":
            _u44_api_start(self)
        elif path == "/api/backup/export":
            _f22_api_export(self)
        elif path == "/api/backup/verify":
            _f22_api_verify(self)
        elif path == "/api/backup/import":
            _f22_api_import(self)
        elif path == "/api/backup/auto":
            _f22_api_auto_save(self)
        elif path == "/api/links":
            _link_body = self._json_object_body(65536)
            if _link_body is not None:
                _links_api(self, _link_body)
        elif path == "/api/vaultwarden":
            _vw_body = self._json_object_body(16384)
            if _vw_body is not None:
                _vw_api(self, _vw_body)
        elif path == "/api/sandbox":
            _box_body = self._json_object_body(4096)
            if _box_body is not None:
                _box_page(self, _box_body)
        elif path.startswith("/api/phone-backups/"):
            _pb_page(self, path[19:], True)
        elif path == "/api/backup/away":
            _away_api(self)
        elif path == "/api/backup/auto/run":
            _f22_api_auto_run(self)
        elif path == "/api/backup/auto/delete":
            _f22_api_auto_delete(self)
        elif path == "/api/backup/restore":
            _f22_api_restore(self)
        elif path.startswith("/api/face/"):
            _face_page(self, path[len("/api/face/"):], True)
        elif path == "/api/avatar":
            self._handle_avatar_post()
        elif path == "/api/avatar/reset":
            self._handle_avatar_reset()
        elif path == "/api/compact":  # Manual context fold
            u = self._need_user()
            if not u:
                return
            body = self._json_object_body()
            if body is None:
                return
            _cid28 = str(body.get("conv") or "").strip()
            if not _cid28 or not self._conv_owner(_cid28, u["username"]):
                self._json(404, {"error": "not found"})
                return
            with _U28_LOCK:
                _prev28 = _U28_JOBS.get(_cid28)
                if _prev28 and _prev28.get("state") == "running":
                    self._json(409, {"error": "a compaction is already running for this chat"})
                    return
                _job28 = {"state": "running", "detail": "starting...", "ts": time.time(),
                          "username": u["username"]}
                _U28_JOBS[_cid28] = _job28
            _p1b_threading.Thread(target=_u28_compact_worker,
                                  args=(_cid28, u["username"], _job28), daemon=True).start()
            self._json(202, {"ok": True})
        elif path == "/api/import":
            self._handle_import()
        elif path == "/api/settings":
            u = self._need_user()
            if not u:
                return
            body = self._json_object_body()
            if body is None:
                return
            # Validate-ALL-fields-first. The
            # old route committed each setting as it went, so a late 400
            # (tools_disabled shape, a compaction range, an owner gate)
            # left the earlier fields ALREADY WRITTEN. Now every field
            # validates + normalizes into `muts` (key, value, owner) and
            # `seals` (vault ops), and NOTHING reaches the store until the
            # single apply block at the end: seals first (their shape error
            # is still a plain 400 with the settings table untouched), then
            # ONE transaction for every staged row. The str coercion
            # set_setting applied is preserved where the apply runs.
            muts = []
            seals = []
            _tv23_purge = False
            _tv23_gate = False
            _tv23_embed_wipe = False
            def _tv23_pend(_key, _def):
                # Read a setting through the pending overlay: a value
                # staged earlier in THIS request wins over the stored one
                # (the old code wrote-then-read for the provider lookups
                # below; this preserves that ordering exactly).
                for _mk, _mv, _mu in reversed(muts):
                    if _mk == _key and _mu == u["username"]:
                        return _mv
                return get_setting(_key, _def, u["username"])
            # Compaction gates run BEFORE any settings write so a
            # refusal can never leave a partial write behind. (the owner
            # ): individual level - an active account is the only
            # precondition; rows are self-scoped by u["username"] and the
            # summarizer runs on that user's own model + key. The status
            # check inside the compaction block below stays as depth.
            if any(k in body for k in ("compaction_prompt", "compaction_threshold", "compaction_media", "compaction_model", "compaction_backups", "notebook")):
                if u["status"] != "active":
                    self._json(403, {"error": "account is not active"})
                    return
            # Theme is a closed set. The picker is a <select> but the
            # POST is a public door; an unvalidated string must not reach the
            # settings table (it lands in data-theme via the user's own echo
            # on every page). Unknown values normalize to neon rather than
            # 400, so a stale client can never wedge an unrelated save.
            THEME_IDS = ("neon", "den", "ember", "goblin", "oled",
                         "miku", "cyberpunk", "dendra", "paper", "moon")
            if "theme" in body:
                muts.append(("theme", body["theme"] if body["theme"] in THEME_IDS else "neon", u["username"]))
            if "model" in body:
                # The default-model id was the one free-text field
                # stored with NO validation at all - any JSON type, any length
                # up to the 24 MB body cap, control characters included (it is
                # echoed into the "model request: model=%s" log line on every
                # turn = log forgery). Same shape rule the per-chat override
                # already enforces; blank still means "provider default".
                _mdl7 = body["model"]
                if _mdl7 is None:
                    _mdl7 = ""
                if not isinstance(_mdl7, str):
                    self._json(400, {"error": "model must be a string"}); return
                _mdl7 = _mdl7.strip()
                if len(_mdl7) > 256 or any(ord(ch) < 32 or ord(ch) == 127 for ch in _mdl7):
                    self._json(400, {"error": "model id too long (256 char cap) or contains control characters"}); return
                muts.append(("model", _mdl7, u["username"]))
            # Write-only keys and endpoint/config strings get honest
            # ceilings too (they were bounded only by the request body cap).
            for _k7, _cap7 in (("model_key", 8192), ("media_key", 8192), ("search_key", 8192),
                               ("model_custom", 2048), ("search_custom", 32768),
                               ("embed_base", 2048), ("embed_key", 8192)):
                if _k7 in body and body[_k7] is not None and len(str(body[_k7])) > _cap7:
                    self._json(400, {"error": "%s too long (%d character cap)" % (_k7, _cap7)}); return
            # Per-user auto-title toggle, normalized to on/off (only a
            # literal "off" means off - a garbage value cannot disable titles
            # by accident and cannot smuggle anything else into settings).
            if "title_gen" in body:
                muts.append(("title_gen", "off" if str(body["title_gen"]).lower() == "off" else "on", u["username"]))
            # Custom title prompt. One short instruction; control chars
            # rejected outright (it ships as a system message), blank = default.
            if "title_prompt" in body:
                _tp12 = re.sub(r"[^\S\n]+|[\x00-\x08\x0e-\x1f\x7f]", " ", str(body["title_prompt"] or "")).strip()
                muts.append(("title_prompt", _tp12, u["username"]))
            # Told, not cut. A longer text that is saved already, for example from an import, must not block the other settings.
            for _k7, _cap7 in (("title_prompt", 2000), ("custom_instructions", USER_PERSONA_CAP), ("tool_notes", TOOL_NOTES_CAP)):
                if len(str(body.get(_k7) or "").strip()) > _cap7 and str(body[_k7]) != get_setting(_k7, "", u["username"]):
                    self._json(400, {"error": "%s too long (%d character cap)" % (_k7, _cap7)}); return
            if "sync_off" in body:
                _off = _sync_off_text(body["sync_off"])
                if _off is None:
                    self._json(400, {"error": "invalid choice"}); return
                muts.append(("sync_off", _off, u["username"]))
            if "face" in body:
                _look = _face_changed(u["username"], body["face"])
                if _look is None:
                    self._json(400, {"error": "unknown face"}); return
                muts.append(("face", _look, u["username"]))
            for _sw in ("web_face", "warm_up"):
                if _sw in body:
                    muts.append((_sw, "on" if body[_sw] is True else "", u["username"]))
            # Media generation config (design: f17-media-gen-design). Closed
            # sets for modes/kinds; base URLs SSRF-gated HERE and again at call
            # time; media_key is write-only - only a non-empty POST overwrites it
            # and it is never echoed back by any GET. The transport cap is an
            # owner-only knob on the owner row (the owner: "owner system admin settings
            # instead of hard coding") - same shape as oauth_redirect_base.
            for _f17k in ("imagegen_mode", "audiogen_mode"):
                if _f17k in body:
                    _f17v = str(body[_f17k] or "").strip().lower()
                    muts.append((_f17k, _f17v if _f17v in ("current", "custom") or _f17v in _f17_services(_f17k[:-5]) else "off", u["username"]))
            if "imagegen_kind" in body:
                muts.append(("imagegen_kind", "cloudflare" if str(body["imagegen_kind"] or "").strip().lower() == "cloudflare" else "openai", u["username"]))
            for _f17k in ("imagegen_model", "audiogen_model"):
                if _f17k in body:
                    _f17v = str(body[_f17k] or "").strip()
                    if len(_f17v) > 200:
                        self._json(400, {"error": _f17k + " too long (200 char cap)"}); return
                    muts.append((_f17k, _f17v, u["username"]))
            if "imagegen_size" in body:
                _f17v = str(body["imagegen_size"] or "").strip()
                if not re.fullmatch(r"\d{2,5}x\d{2,5}", _f17v):
                    _f17v = "1024x1024"
                muts.append(("imagegen_size", _f17v, u["username"]))
            if "audiogen_voice" in body:
                _f17v = str(body["audiogen_voice"] or "").strip()
                if not re.fullmatch(r"[A-Za-z0-9_.:/ -]{1,80}", _f17v):
                    _f17v = ""
                muts.append(("audiogen_voice", _f17v, u["username"]))
            for _f17k in ("imagegen_base", "audiogen_base"):
                if _f17k in body:
                    _f17v = str(body[_f17k] or "").strip().rstrip("/")
                    if _f17v:
                        _f17e = _f17_guard_base(_f17v)
                        if _f17e:
                            self._json(400, {"error": _f17k + " rejected: " + _f17e}); return
                    muts.append((_f17k, _f17v, u["username"]))
            if "imagegen_cf_account" in body:
                _f17v = str(body["imagegen_cf_account"] or "").strip().lower()
                if _f17v and not re.fullmatch(r"[0-9a-f]{32}", _f17v):
                    self._json(400, {"error": "Cloudflare account id must be 32 hex chars"}); return
                muts.append(("imagegen_cf_account", _f17v, u["username"]))
            if str(body.get("media_key") or ""):
                muts.append(("model_key_media", str(body["media_key"]), u["username"]))
            if "signups" in body:
                if u["username"] != DAEMON_OWNER:
                    self._json(403, {"error": "signups is an owner setting - owner only"}); return
                if body["signups"] not in SIGNUPS:
                    self._json(400, {"error": "signups must be open, invite or closed"}); return
                muts.append(("signups", body["signups"], u["username"]))
            if "v1_token" in body:
                # Write-only token that locks the /v1 door. Owner
                # only; "" clears it (endpoint falls back to session-only).
                # GET returns presence only, never the value.
                if u["username"] != DAEMON_OWNER:
                    self._json(403, {"error": "v1_token is an owner setting - owner only"}); return
                _vt = str(body["v1_token"] or "").strip()
                if _vt and (len(_vt) < 32 or not re.fullmatch(r"[\x21-\x7e]+", _vt)):
                    # this token is owner-level access; a short or exotic-char
                    # token is a liability, so refuse it at the door
                    self._json(400, {"error": "v1_token must be at least 32 printable "
                        "characters (ASCII, no spaces) - or send empty to clear it"}); return
                muts.append(("v1_token", _vt, u["username"]))
            if "mediagen_max_mb" in body:
                if u["username"] != DAEMON_OWNER:
                    self._json(403, {"error": "mediagen_max_mb is an owner setting - owner only"}); return
                try:
                    _f17v = int(str(body["mediagen_max_mb"]).strip())
                except (TypeError, ValueError):
                    self._json(400, {"error": "mediagen_max_mb must be whole MB (1-512)"}); return
                if not 1 <= _f17v <= 512:
                    self._json(400, {"error": "mediagen_max_mb out of range (1-512 MB)"}); return
                muts.append(("mediagen_max_mb", _f17v, DAEMON_OWNER))
            # Per-user timezone (IANA name, blank = system-local). Validated
            # against the system zone table; every user gets THEIR clock, no more,
            # no less. Cron matching and display both ride it.
            if "timezone" in body:
                v = str(body["timezone"] or "").strip()
                if v:
                    if _f18_zi is None:
                        self._json(503, {"error": "timezone support unavailable on this install"})
                        return
                    try:
                        _f18_zi(v)
                    except Exception:
                        self._json(400, {"error": "unknown timezone - use an IANA name like America/Chicago (blank = system-local)"})
                        return
                muts.append(("timezone", v, u["username"]))
            # Connector config. google_client_id is a public OAuth
            # identifier (per-user); oauth_redirect_base is app-level (owner
            # only) and must be a bare https URL. Secrets never travel here.
            if "google_client_id" in body:
                v = str(body["google_client_id"] or "").strip()
                if v and (len(v) > 256 or not re.fullmatch(r"[A-Za-z0-9._@-]+", v)):
                    self._json(400, {"error": "google_client_id looks malformed (expected a Google OAuth client id)"})
                    return
                muts.append(("google_client_id", v, u["username"]))
            if "oauth_redirect_base" in body:
                if u["username"] != DAEMON_OWNER:
                    self._json(403, {"error": "oauth_redirect_base is an app-level setting - owner only"})
                    return
                v = str(body["oauth_redirect_base"] or "").strip()
                if v:
                    _ru = _nc_up.urlsplit(v)
                    if _ru.scheme != "https" or not _ru.netloc or _ru.query or _ru.fragment:
                        self._json(400, {"error": "oauth_redirect_base must be an https:// URL without query/fragment (blank = NOIR default)"})
                        return
                muts.append(("oauth_redirect_base", v.rstrip("/"), u["username"]))
            if "ms_client_id" in body:
                v = str(body["ms_client_id"] or "").strip()
                if v and not re.fullmatch(r"[0-9a-fA-F-]{8,64}", v):
                    self._json(400, {"error": "ms_client_id looks malformed (expected an Entra application/client id)"})
                    return
                muts.append(("ms_client_id", v, u["username"]))
            # A key was entered for one address. If that changes without a new key, the key goes,
            # so that a stolen browser session cannot send it somewhere else.
            for _akey, _ckey, _ckind in (("ha_url", "ha_token", "ha"), ("nc_url", "nc_app_password", "nc"),
                                         ("opnsense_url", "opnsense_secret", "opnsense")):
                if _akey in body and _ckey not in body and str(body[_akey] or "").strip().rstrip("/") != \
                        (get_setting(_akey, "", u["username"]) or "").strip().rstrip("/"):
                    seals.append((_ckind, ""))
            # Static-token connectors. Secret keys seal STRAIGHT into
            # the vault (never stored as settings, never echoed); empty value
            # clears the vault entry. URL/key settings are not secrets.
            for _ckind, _ckey in (("github", "github_token"), ("ha", "ha_token"),
                                  ("opnsense", "opnsense_secret"),
                                  ("nc", "nc_app_password"),
                                  ("googsecret", "google_client_secret")):
                if _ckey in body:
                    # Sealing is a WRITE - stage it. The apply block
                    # runs seals BEFORE the settings transaction, so the
                    # malformed-token 400 lands with zero settings rows
                    # touched. (Two tokens in one request, the first good
                    # and the second malformed, can still leave the first
                    # sealed - strictly better than sealing mid-route while
                    # later fields could 400 the request.)
                    seals.append((_ckind, str(body[_ckey] or "")))
            if "ha_url" in body:
                v = str(body["ha_url"] or "").strip()
                if v:
                    _cv, _err = _cst_url_ok(v, "ha_url")
                    if _err:
                        self._json(400, {"error": _err})
                        return
                    v = _cv
                muts.append(("ha_url", v, u["username"]))
            if "nc_url" in body:
                v = str(body["nc_url"] or "").strip()
                if v:
                    _cv, _err = _cst_url_ok(v, "nc_url")
                    if _err:
                        self._json(400, {"error": _err})
                        return
                    v = _cv
                muts.append(("nc_url", v, u["username"]))
            if "nc_user" in body:
                # This value lands inside the WebDAV path, so no
                # spaces, slashes, or control characters - one plain token.
                v = str(body["nc_user"] or "").strip()
                if v and (len(v) > 128 or not re.fullmatch(r"[A-Za-z0-9._@\'\-\u00a1-\uffff]+", v)):
                    self._json(400, {"error": "nc_user looks malformed (expected the Nextcloud username: no spaces or slashes)"})
                    return
                muts.append(("nc_user", v, u["username"]))
            if "saved_models" in body:
                # Full-list replacement. muts are applied AFTER every
                # validation pass, so this 400 aborts the whole write
                # (all-or-nothing, same contract as the connector fields).
                _raw = body["saved_models"]
                _sm, _smerr = _saved_models_parse(_raw if isinstance(_raw, str) else json.dumps(_raw))
                if _smerr:
                    self._json(400, {"error": _smerr})
                    return
                muts.append(("saved_models", json.dumps(_sm), u["username"]))
            for key, parse in (("model_limits", lambda raw: _model_rules(raw, _LIMIT_NUMBERS)), ("spending", _spend_parse)):
                if key in body:
                    v, _err = parse(body[key])
                    if _err:
                        self._json(400, {"error": ("Context limits: " if key == "model_limits" else "Spending limits: ") + _err})
                        return
                    muts.append((key, json.dumps(v), u["username"]))
            if "opnsense_url" in body:
                v = str(body["opnsense_url"] or "").strip()
                if v:
                    _cv, _err = _cst_url_ok(v, "opnsense_url")
                    if _err:
                        self._json(400, {"error": _err})
                        return
                    v = _cv
                muts.append(("opnsense_url", v, u["username"]))
            if "opnsense_key" in body:
                v = str(body["opnsense_key"] or "").strip()
                if v and not re.fullmatch(r"[A-Za-z0-9+/]{16,128}", v):
                    self._json(400, {"error": "opnsense_key looks malformed (expected the API key, no spaces)"})
                    return
                muts.append(("opnsense_key", v, u["username"]))
            # Instance logs master switch + retention. Opt-in default off;
            # off = purge (data follows the choice, never outlives it - the UI
            # confirms with a "download first?" step before sending off).
            if "logs_level" in body:
                v = str(body["logs_level"] or "off").strip().lower()
                if v not in LOG_LEVEL_RANK:
                    self._json(400, {"error": "logs_level must be off, basic, or verbose"})
                    return
                _lv_prev = _logs_level(u["username"])
                muts.append(("logs_level", v, u["username"]))
                # Purge + gate are side effects of the WRITE; they
                # ride the apply block, so a late 400 can never purge the
                # logs of a request that never landed. _lv_prev is read
                # now (nothing else in this request can move logs_level).
                if v == "off" and _lv_prev != "off":
                    _tv23_purge = True
                _tv23_gate = True
            if "logs_retention" in body:
                v = str(body["logs_retention"] or "").strip().lower()
                if v and v not in LOG_RETENTION_S:
                    self._json(400, {"error": "logs_retention must be one of 1h, 6h, 12h, 24h, 48h"})
                    return
                muts.append(("logs_retention", v or "24h", u["username"]))
            # Model parameters. Blank = cleared = omitted from the
            # request = provider default. Values validated; bad input is a
            # 400 and nothing is written for that key.
            if "temperature" in body:
                v = str(body["temperature"] or "").strip()
                if v:
                    try:
                        if not (0 <= float(v) <= 2):
                            raise ValueError
                    except (TypeError, ValueError):
                        self._json(400, {"error": "temperature must be a number between 0 and 2"})
                        return
                muts.append(("temperature", v, u["username"]))
            if "max_tokens" in body:
                v = str(body["max_tokens"] or "").strip()
                if v:
                    try:
                        if not (1 <= int(v)):
                            raise ValueError
                    except (TypeError, ValueError):
                        self._json(400, {"error": "max_tokens must be a positive integer (no ceiling - small local models included)"})
                        return
                muts.append(("max_tokens", v, u["username"]))
            if "keep_going" in body:
                muts.append(("keep_going", "on" if body["keep_going"] in (True, "on", "1") else "off", u["username"]))
            if "top_p" in body:
                v = str(body["top_p"] or "").strip()
                if v:
                    try:
                        if not (0 < float(v) <= 1):
                            raise ValueError
                    except (TypeError, ValueError):
                        self._json(400, {"error": "top_p must be a number between 0 and 1"})
                        return
                muts.append(("top_p", v, u["username"]))
            if "model_params" in body:
                v = str(body["model_params"] or "").strip()
                if v:
                    if len(v) > MODEL_PARAMS_MAX:
                        self._json(400, {"error": "custom parameters too large (max 4KB)"})
                        return
                    try:
                        _jp = json.loads(v)
                    except Exception:
                        self._json(400, {"error": "custom parameters must be valid JSON"})
                        return
                    if not isinstance(_jp, dict):
                        self._json(400, {"error": "custom parameters must be a JSON object"})
                        return
                    _bad = sorted(set(_jp) & RESERVED_MODEL_KEYS)
                    if _bad:
                        self._json(400, {"error": "reserved keys (use their own fields): " + ", ".join(_bad)})
                        return
                muts.append(("model_params", v, u["username"]))
            # Web search settings. Provider from the fixed list; n clamped
            # 1-20; the key is write-only ("" clears) and stored per provider;
            # the custom config is stored raw and validated at use time by the
            # webtools layer (its errors are the user-facing contract).
            if "search_provider" in body:
                sp2 = str(body["search_provider"] or "").strip()
                muts.append(("search_provider", sp2 if sp2 in SEARCH_PROVIDER_IDS else "duckduckgo_lite", u["username"]))
            if "search_n" in body:
                try:
                    muts.append(("search_n", str(min(max(int(body["search_n"]), 1), SEARCH_N_MAX)), u["username"]))
                except (TypeError, ValueError):
                    pass
            if "search_key" in body:
                # Overlay read - a search_provider STAGED earlier in
                # THIS request lands in the same txn, so the key must follow
                # the staged provider (old code read it post-write; same
                # result, preserved exactly).
                kprov = _tv23_pend("search_provider", "duckduckgo_lite") or "duckduckgo_lite"
                if kprov in SEARCH_KEY_PROVIDERS:
                    muts.append(("search_key_" + kprov, str(body["search_key"] or ""), u["username"]))
            if "search_custom" in body:
                muts.append(("search_custom", str(body["search_custom"] or ""), u["username"]))
            # Model BYOK. Provider from the fixed list; the key is
            # write-only per provider ("" clears); model_custom = base URL
            # (plain URL or {"base_url": ...}); context_budget clamped.
            if "model_provider" in body:
                mp2 = str(body["model_provider"] or "").strip()
                muts.append(("model_provider", mp2 if mp2 in MODEL_PROVIDER_IDS else "featherless", u["username"]))
            if "providers_off" in body:
                off = body["providers_off"]
                if not isinstance(off, list) or any(p not in MODEL_PROVIDER_IDS for p in off):
                    self._json(400, {"error": "providers_off must be a list of known providers"})
                    return
                muts.append(("providers_off", json.dumps([p for p in MODEL_PROVIDER_IDS if p in off]) if off else "", u["username"]))
            if "model_key" in body:
                # Overlay read, same contract as search_key above.
                kprov = _tv23_pend("model_provider", "featherless") or "featherless"
                if kprov in MODEL_KEY_PROVIDERS:
                    muts.append(("model_key_" + kprov, str(body["model_key"] or ""), u["username"]))
            if "model_custom" in body:
                muts.append(("model_custom", str(body["model_custom"] or "").strip(), u["username"]))
            if "context_budget" in body:
                try:
                    cb = int(body["context_budget"])
                    # No floor, no ceiling (the owner - any
                    # model, even local, no matter the size). Only
                    # structural guard: positive (0 would divide the
                    # compaction math). Anything positive is honored.
                    if cb < 1:
                        raise ValueError
                    muts.append(("context_budget", str(cb), u["username"]))
                except (TypeError, ValueError):
                    pass
            # Per-user custom instructions (clamped to the persona budget)
            if "custom_instructions" in body:
                muts.append(("custom_instructions",
                             str(body["custom_instructions"] or ""), u["username"]))
            # Conversation memory (semantic recall) settings. Changing
            # embed_model invalidates every cached vector (dims/space differ),
            # so the cache is wiped for that user on any model change.
            if "embed_model" in body:
                _em11 = str(body["embed_model"] or "").strip()[:200]
                if any(ord(ch) < 32 or ord(ch) == 127 for ch in _em11):
                    _em11 = ""
                if _em11 != (get_setting("embed_model", "", u["username"]) or ""):
                    # The cache wipe is a side effect of the WRITE,
                    # so it rides the apply block. It used to
                    # run right here, mid-validation - a later 400 left the
                    # vectors gone for a setting that never changed.
                    _tv23_embed_wipe = True
                muts.append(("embed_model", _em11, u["username"]))
            # Embeddings may come from another provider than the chat. The same
            # model name elsewhere need not mean the same vectors, so a change
            # starts a new index too.
            _ep = str(body.get("embed_provider", get_setting("embed_provider", "", u["username"])) or "").strip()
            if _ep not in EMBED_PROVIDER_IDS:
                _ep = ""
            if "embed_provider" in body:
                if _ep != (get_setting("embed_provider", "", u["username"]) or ""):
                    _tv23_embed_wipe = True
                muts.append(("embed_provider", _ep, u["username"]))
            if "embed_base" in body and _ep in ("custom", "ollama"):
                _eb = str(body["embed_base"] or "").strip().rstrip("/")
                if _eb or _ep == "custom":
                    if not re.fullmatch(r"https?://[\x21-\x7e]+", _eb):
                        self._json(400, {"error": "the address of the embedding provider must begin with http:// or https://"}); return
                    _ebad = _custom_base_blocked(_eb) if u["username"] != DAEMON_OWNER else None
                    if _ebad:
                        self._json(400, {"error": "address refused (" + _ebad + "). Accounts other than the owner use public addresses."}); return
                _eold = get_setting("embed_base", "", u["username"]) or ""
                if _eb != _eold:
                    _tv23_embed_wipe = True
                    if urllib.parse.urlsplit(_eb)[:2] != urllib.parse.urlsplit(_eold)[:2]:
                        # A key never follows to another server by itself.
                        muts.append(("model_key_embed", "", u["username"]))
                muts.append(("embed_base", _eb, u["username"]))
            if body.get("embed_key"):
                _ek = str(body["embed_key"]).strip()
                if not re.fullmatch(r"[\x21-\x7e]+", _ek):
                    self._json(400, {"error": "the embedding key contains characters that do not belong in a key"}); return
                if _ep:
                    muts.append(("model_key_embed" if _ep in ("custom", "ollama") else "model_key_" + _ep, _ek, u["username"]))
            if "conv_search" in body:
                muts.append(("conv_search",
                             "semantic" if str(body["conv_search"] or "").strip().lower() == "semantic" else "keyword",
                             u["username"]))
            if "conv_sim_min" in body:
                try:
                    _sm11 = min(0.95, max(0.0, float(body["conv_sim_min"])))
                except (TypeError, ValueError):
                    _sm11 = 0.50
                muts.append(("conv_sim_min", "%.2f" % _sm11, u["username"]))
            # MCP server defs. Role-fenced (owner/admin):
            # these execute on THIS box with NOIR's own permissions, so
            # this is the one setting whose save path carries an
            # execution-privilege check, mirroring _mcp_servers_for at call
            # time. A save that does not actually change the defs passes
            # silently (the client ships every field on every save).
            if "mcp_servers" in body:
                _ms22, _me22 = _mcp_valid_servers(body.get("mcp_servers"))
                if _ms22 is None:
                    self._json(400, {"error": _me22})
                    return
                _cur22, _ce22 = _mcp_valid_servers(get_setting("mcp_servers", "", u["username"]))
                if _cur22 is None:
                    _cur22 = []
                if _ms22 != _cur22:
                    if (u["role"] or "") not in ("owner", "admin"):
                        self._json(403, {"error": "forbidden - mcp servers are owner/admin only (they can run with this box's permissions)"})
                        return
                    _sj22 = json.dumps(_ms22)
                    if len(_sj22) > MCP_SETTING_CAP:
                        self._json(400, {"error": "mcp_servers too large after cleanup (max %d characters)" % MCP_SETTING_CAP})
                        return
                    _MCP_TOOL_CACHE.pop(u["username"], None)
                    log.info("%s updated mcp_servers (%d servers)", u["username"], len(_ms22))
                    muts.append(("mcp_servers", _sj22, u["username"]))
            # Tool notes - standing guidance about the tools, rendered
            # in the prompt right after the auto tool list. Clamped like
            # custom_instructions; text in this field can never grant
            # capabilities (tool authority is daemon-enforced).
            if "tool_notes" in body:
                muts.append(("tool_notes",
                             str(body["tool_notes"] or ""), u["username"]))
            # Tool toggles - remove-only, never grants. The list is
            # re-intersected with the tier base before storing, so a
            # hand-crafted request can only disable, never enable.
            if "tools_disabled" in body:
                _td = body["tools_disabled"]
                if isinstance(_td, str):
                    try:
                        _td = json.loads(_td)
                    except Exception:
                        _td = None
                if not isinstance(_td, list):
                    self._json(400, {"error": "tools_disabled must be a JSON list of tool names"})
                    return
                muts.append(("tools_disabled",
                             json.dumps(sorted(set(str(n) for n in _td if isinstance(n, str)) & set(_tool_base_set()))),
                             u["username"]))
            # -> compaction settings are
            # INDIVIDUAL level. Every active principal steers their own
            # handoff prompt/threshold; rows land under u["username"] so
            # this is self-scoped by construction, and the compaction call
            # already runs on that user's own model config + key (their
            # budget, their summary). Supersedes the older a/o-only ruling.
            if any(k in body for k in ("compaction_prompt", "compaction_threshold", "compaction_media", "compaction_model", "compaction_backups", "notebook")):
                if u["status"] != "active":
                    self._json(403, {"error": "account is not active"})
                    return
                if "compaction_prompt" in body:
                    cp = str(body["compaction_prompt"] or "")
                    if len(cp.encode("utf-8")) > COMPACT_PROMPT_CAP:
                        self._json(400, {"error": "compaction_prompt exceeds 32KB"})
                        return
                    muts.append(("compaction_prompt", cp, u["username"]))
                if "compaction_threshold" in body:
                    ct = str(body["compaction_threshold"] or "").strip()
                    if ct:
                        try:
                            if not (0.3 <= float(ct) <= 0.95):
                                raise ValueError
                        except (TypeError, ValueError):
                            self._json(400, {"error": "compaction_threshold must be a number between 0.3 and 0.95 (blank = 0.8)"})
                            return
                    muts.append(("compaction_threshold", ct, u["username"]))
                if "compaction_media" in body:
                    cm = body["compaction_media"]
                    cm = compact_media_clean(",".join(map(str, cm)) or "none" if isinstance(cm, list) else cm)
                    if cm is None:
                        self._json(400, {"error": "compaction_media must be a list of pictures, videos and files"})
                        return
                    muts.append(("compaction_media", cm, u["username"]))
                if "compaction_model" in body:
                    cm = body["compaction_model"] or {}
                    if not (isinstance(cm, dict) and isinstance(cm.get("model") or "", str) and len(cm.get("model") or "") <= 200
                            and (cm.get("provider") or "") in ("",) + tuple(MODEL_PROVIDER_IDS)):
                        self._json(400, {"error": "compaction_model needs a known provider and a model"})
                        return
                    cm = {k: cm[k].strip() for k in ("provider", "model") if cm.get(k)} if (cm.get("model") or "").strip() else {}
                    muts.append(("compaction_model", json.dumps(cm) if cm else "", u["username"]))
                if "compaction_backups" in body:
                    try:
                        refs = _task_refs(body["compaction_backups"] or [])
                    except (ValueError, TypeError) as err:
                        self._json(400, {"error": str(err)})
                        return
                    if refs and get_setting("compaction_cloud_backups", "", u["username"]) != "1":
                        chosen = _tv23_pend("compaction_model", "")
                        if body.get("cloud_ok") is True:
                            muts.append(("compaction_cloud_backups", "1", u["username"]))
                        elif _compaction_leaves_home(u["username"], json.loads(chosen or "{}"), refs):
                            self._json(409, {"error": "The model that sums up runs locally and a backup runs in the cloud. If the backup takes over,"
                                                      " the older part of the chat is sent to that provider.", "confirm": "cloud_ok"})
                            return
                    muts.append(("compaction_backups", json.dumps(refs) if refs else "", u["username"]))
                if "notebook" in body:
                    nb = _lg_clean(body["notebook"], _lg_options(u["username"])) if body["notebook"] else {}
                    if nb is None:
                        self._json(400, {"error": "these settings for the notebook are not valid"})
                        return
                    muts.append(("notebook", json.dumps(nb) if nb else "", u["username"]))
            # The SINGLE commit point. Vault seals run first (a
            # malformed seal 400s with zero settings rows touched), then
            # every staged setting lands in ONE transaction - the str
            # coercion set_setting used is preserved on each row. A txn
            # failure AFTER seals landed is a disk-level event; it is
            # reported (500) and the settings table rolled back whole.
            for _ckind, _cval in seals:
                try:
                    _msg, _err = _cst_seal(u["username"], _ckind, _cval)
                except RuntimeError as _se:
                    # Sealed vault = the same honest 503 the vault
                    # card gives, not a 500 "internal error". Nothing staged
                    # in `muts` has been written yet.
                    self._json(503, {"error": str(_se)})
                    return
                if _err:
                    self._json(400, {"error": _err})
                    return
            if muts:
                try:
                    muts = [(_k, _keys_store(_un, _k, _v), _un) for _k, _v, _un in muts]
                    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                        db.execute("BEGIN IMMEDIATE")
                        for _k, _v, _un in muts:
                            db.execute("INSERT OR REPLACE INTO settings (username, key, value) VALUES (?,?,?)",
                                       (_un, _k, str(_v)))
                        db.commit()
                except Exception:
                    self._json(500, {"error": "settings write failed"})
                    return
            if _tv23_embed_wipe:
                try:
                    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                        db.execute("DELETE FROM msg_vec WHERE username=?", (u["username"],))
                        db.commit()
                    log.info("%s embed_model changed - vector cache cleared", u["username"])
                except sqlite3.Error:
                    log.warning("vector cache clear failed for %s (stale rows are filtered by model id)", u["username"])
            if ("embed_model" in body or "conv_search" in body) and _embed_conf(u["username"]) \
                    and get_setting("conv_search", "keyword", u["username"]) == "semantic":
                _embed_fill(u["username"])
            if _tv23_purge:
                _logs_purge(u["username"])
            if _tv23_gate:
                _logs_file_gate()
            log_event(u["username"], "settings.change",
                      keys=",".join(sorted(str(k) for k in body.keys()))[:180])
            self._json(200, {"ok": True, "tools_disabled": _tools_disabled_list(u["username"])})
        elif path == "/api/upload":
            self._handle_upload()
        elif path == "/api/cairnfiles":
            # per-chat file space for the Chat files drawer.
            self._handle_cairnfiles()
        elif path == "/api/attachments/stop-video":
            # Later turns send a file note instead of the clip, for a model that refused it.
            u = self._need_user()
            if not u:
                return
            body = self._json_object_body(4096)
            if body is None:
                return
            self._handle_stop_video(u["username"], str(body.get("id") or ""))
        elif path == "/api/conv/model":
            # Per-chat provider/model override.
            # {"conversation_id": id, "provider": id|"", "model": str|""} -
            # both blank clears. Never accepts a key: this row rides in every
            # conversation list export, keys stay in settings rows.
            u = self._need_user()
            if not u:
                return
            raw = self._read_body()
            if raw is None:
                return
            try:
                body = json.loads(raw)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "invalid JSON body"})
                return
            cid_in = body.get("conversation_id", "")
            if not isinstance(cid_in, str) or not _valid_conv_id(cid_in):
                self._json(400, {"error": "invalid conversation_id"})
                return
            prov_in = body.get("provider", "")
            mdl_in = body.get("model", "")
            if prov_in is None:
                prov_in = ""
            if mdl_in is None:
                mdl_in = ""
            if not isinstance(prov_in, str) or not isinstance(mdl_in, str):
                self._json(400, {"error": "provider and model must be strings"})
                return
            if prov_in and prov_in not in MODEL_PROVIDER_IDS:
                self._json(400, {"error": "unknown provider"})
                return
            mdl_in = mdl_in.strip()[:200]
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in mdl_in):
                self._json(400, {"error": "model id contains control characters"})
                return
            payload = None
            if prov_in or mdl_in:
                payload = json.dumps({"provider": prov_in or None,
                                      "model": mdl_in or None})
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT user_id FROM conversations WHERE id=?",
                                 (cid_in,)).fetchone()
                if row is None:
                    ts = time.time()
                    db.execute(
                        "INSERT INTO conversations (id, title, created_at, updated_at, user_id, model_override) VALUES (?,?,?,?,?,?)",
                        (cid_in, "(model override)", ts, ts, u["username"], payload))
                elif row[0] != u["username"]:
                    db.execute("COMMIT")
                    self._json(404, {"error": "not found"})
                    return
                else:
                    db.execute("UPDATE conversations SET model_override=? WHERE id=?",
                               (payload, cid_in))
                db.commit()
            self._json(200, {"conversation_id": cid_in, "model_override": payload})
        elif path == "/api/mcp":
            # Probe the SAVED mcp_servers defs for the
            # settings card. Nothing executes from the request body - only
            # what is already saved (role-checked at save AND inside
            # _mcp_servers_for). Per-server ok/count/tools/error.
            u = self._need_user()
            if not u:
                return
            raw = self._read_body()
            if raw is None:
                return
            out22 = []
            for defn in _mcp_servers_for(u["username"]):
                tools22, err22 = _mcp_session(defn, MCP_TIMEOUT_INIT, _mcp_list_work)
                names22 = []
                for t in (tools22 or []):
                    if isinstance(t, dict):
                        names22.append(str(t.get("name") or "")[:64])
                out22.append({"name": defn["name"], "ok": not err22,
                              "count": len(tools22 or []), "tools": names22[:48],
                              "error": (err22 or "")[:200]})
            self._json(200, {"servers": out22})
        elif path == "/api/embed":
            # Semantic-recall cache controls for the settings
            # card. action=status -> counts; action=cache -> build a batch;
            # action=recache -> wipe then build a batch. All per-user; all
            # silent-fail with a message, never a stack trace.
            u = self._need_user()
            if not u:
                return
            raw = self._read_body()
            if raw is None:
                return
            try:
                body = json.loads(raw)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "invalid JSON body"})
                return
            who = u["username"]
            act = body.get("action", "status")
            if act in ("local", "pull"):
                # What the Ollama at this address has, and one of the offered models into it.
                oconf, why = _embed_ollama(who, str(body.get("base") or ""))
                if oconf is None:
                    self._json(400, {"error": why})
                    return
                if act == "pull":
                    if body.get("model") not in [m[0] for m in EMBED_LOCAL]:
                        self._json(400, {"error": "this model is not on the list"})
                        return
                    _embed_pull(who, oconf, body["model"])
                try:
                    have, why = _embed_installed(oconf), ""
                except Exception as e:
                    log.info("%s Ollama not reachable: %.140s", who, str(e))
                    have, why = [], "Ollama does not answer there."
                self._json(200, {"installed": have, "offered": EMBED_LOCAL, "pull": _embed_pulls.get(who), "problem": why})
                return
            conf = _embed_conf(who)
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                total11 = db.execute(
                    "SELECT COUNT(*) FROM messages m JOIN conversations c ON c.id=m.conv_id "
                    "WHERE c.user_id=? AND m.role IN ('user','assistant') "
                    "AND length(trim(m.content)) > 0", (who,)).fetchone()[0]
                if act == "recache":
                    db.execute("DELETE FROM msg_vec WHERE username=?", (who,))
                    db.commit()
            if not conf:
                self._json(200, {"enabled": False, "model": "", "cached": 0, "total": total11})
                return
            if act in ("cache", "recache"):
                _embed_fill(who)
            job = _embed_jobs.get(who) or {}
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                cached11 = db.execute("SELECT COUNT(*) FROM msg_vec WHERE username=? AND model=?",
                                      (who, conf["model"])).fetchone()[0]
            self._json(200, {"enabled": True, "model": conf["model"], "cached": cached11, "total": total11,
                             "running": bool(job.get("running")), "error": job.get("error") or ""})
            return
        elif path == "/api/prompts":
            # Named persona prompt library (Agora-inspired,
            # By design). POST {} reads the list + active id;
            # action=get {id} fetches one body for the editor; action=save
            # creates/updates {id?, name, body}; action=activate switches the
            # projected persona prompt (id '' = back to the inline custom
            # instructions textarea); action=delete removes a row and
            # deactivates it if it was active. Only _user_persona_block reads
            # this table - nothing else in the daemon changes. Caps mirror
            # the persona cap; 20 rows per user.
            u = self._need_user()
            if not u:
                return
            raw = self._read_body()
            if raw is None:
                return
            try:
                body = json.loads(raw)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "invalid JSON body"})
                return
            who = u["username"]
            act = body.get("action", "")
            if act == "save":
                pid_in = body.get("id", "")
                name_in = body.get("name", "")
                text_in = body.get("body", "")
                if not isinstance(pid_in, str) or not isinstance(name_in, str) or not isinstance(text_in, str):
                    self._json(400, {"error": "id/name/body must be strings"})
                    return
                name_in = name_in.strip()[:120]
                text_in = text_in.strip()
                if len(text_in) > USER_PERSONA_CAP:
                    self._json(400, {"error": "too long (%d character cap)" % USER_PERSONA_CAP})
                    return
                if not name_in:
                    self._json(400, {"error": "name is required"})
                    return
                if not text_in:
                    self._json(400, {"error": "body is required"})
                    return
                if any((ord(ch) < 32 and ch != chr(10) and ch != chr(9)) or ord(ch) == 127 for ch in text_in + name_in):
                    self._json(400, {"error": "text contains control characters"})
                    return
                now = time.time()
                with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                    if pid_in:
                        if not db.execute("SELECT id FROM prompts WHERE id=? AND username=?",
                                          (pid_in, who)).fetchone():
                            self._json(404, {"error": "not found"})
                            return
                        db.execute("UPDATE prompts SET name=?, body=?, updated=? WHERE id=? AND username=?",
                                   (name_in, text_in, now, pid_in, who))
                    else:
                        n = db.execute("SELECT COUNT(*) FROM prompts WHERE username=?", (who,)).fetchone()[0]
                        if n >= 20:
                            self._json(400, {"error": "prompt library is full (20 max)"})
                            return
                        pid_in = str(uuid.uuid4())
                        db.execute("INSERT INTO prompts (id, username, name, body, created, updated) VALUES (?,?,?,?,?,?)",
                                   (pid_in, who, name_in, text_in, now, now))
                    db.commit()
                log.info("U9: %s saved prompt %.60s (%d chars)", who, name_in, len(text_in))
                self._json(200, {"ok": True, "id": pid_in})
                return
            if act == "get":
                pid_in = body.get("id", "")
                with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                    row = db.execute("SELECT name, body FROM prompts WHERE id=? AND username=?",
                                     (str(pid_in), who)).fetchone()
                if not row:
                    self._json(404, {"error": "not found"})
                    return
                self._json(200, {"name": row[0], "body": row[1]})
                return
            if act == "activate":
                pid_in = body.get("id", "")
                if not isinstance(pid_in, str):
                    self._json(400, {"error": "id must be a string"})
                    return
                pid_in = pid_in.strip()
                if pid_in:
                    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                        if not db.execute("SELECT id FROM prompts WHERE id=? AND username=?",
                                          (pid_in, who)).fetchone():
                            self._json(404, {"error": "not found"})
                            return
                set_setting("active_prompt", pid_in, who)
                log.info("U9: %s activated prompt %s", who, pid_in or "(inline)")
                self._json(200, {"ok": True, "active": pid_in})
                return
            if act == "delete":
                pid_in = body.get("id", "")
                if not isinstance(pid_in, str) or not pid_in.strip():
                    self._json(400, {"error": "id is required"})
                    return
                pid_in = pid_in.strip()
                with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                    cur = db.execute("DELETE FROM prompts WHERE id=? AND username=?", (pid_in, who))
                    db.commit()
                    gone = cur.rowcount > 0
                if gone and (get_setting("active_prompt", "", who) or "").strip() == pid_in:
                    set_setting("active_prompt", "", who)
                self._json(200, {"ok": True, "deleted": gone})
                return
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                rows = db.execute("SELECT id, name, length(body), updated FROM prompts WHERE username=? ORDER BY updated DESC",
                                  (who,)).fetchall()
            self._json(200, {
                "items": [{"id": r[0], "name": r[1], "chars": r[2], "updated": r[3]} for r in rows],
                "active": (get_setting("active_prompt", "", who) or ""),
            })
        elif path == "/api/conv/sysprompt":
            # Per-conversation system notes. POST with
            # {"conversation_id": id} reads the current text; adding "text"
            # writes it ('' clears). Ownership enforced; clamped to 8000 chars;
            # control characters other than tab/newline are rejected.
            u = self._need_user()
            if not u:
                return
            raw = self._read_body()
            if raw is None:
                return
            try:
                body = json.loads(raw)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "invalid JSON body"})
                return
            cid_in = body.get("conversation_id", "")
            if not isinstance(cid_in, str) or not _valid_conv_id(cid_in):
                self._json(400, {"error": "invalid conversation_id"})
                return
            if not self._conv_owner(cid_in, u["username"]):
                self._json(404, {"error": "not found"})
                return
            if "text" not in body:
                with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                    row = db.execute("SELECT sys_extra FROM conversations WHERE id=?", (cid_in,)).fetchone()
                self._json(200, {"text": (row[0] if row and row[0] else "")})
                return
            txt_in = body["text"]
            if txt_in is None:
                txt_in = ""
            if not isinstance(txt_in, str):
                self._json(400, {"error": "text must be a string"})
                return
            txt_in = txt_in.strip()
            if len(txt_in) > 8000:
                self._json(400, {"error": "too long (8000 character cap)"})
                return
            if any((ord(ch) < 32 and ch != chr(10) and ch != chr(9)) or ord(ch) == 127 for ch in txt_in):
                self._json(400, {"error": "text contains control characters"})
                return
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                db.execute("UPDATE conversations SET sys_extra=? WHERE id=? AND user_id=?",
                           (txt_in, cid_in, u["username"]))
                db.commit()
            log.info("U3: %s set conversation notes for %s (%d chars)", u["username"], cid_in, len(txt_in))
            self._json(200, {"ok": True, "length": len(txt_in)})
        elif path == "/api/conv/fork":
            # Fork = copy THIS conversation into a brand-new one
            # for the same user. New conv id, new message ids, duplicated
            # attachment rows AND files (the fork survives deleting the
            # original - files are copied, so quota doubles for that content;
            # same trade the import archive makes). Deliberately NOT copied:
            # compactions (the fork shows full history; if it overruns the
            # budget, normal compaction runs on its next message) and
            # model_override (account defaults rule the fork).
            u = self._need_user()
            if not u:
                return
            raw = self._read_body()
            if raw is None:
                return
            try:
                body = json.loads(raw)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "invalid JSON body"})
                return
            cid_in = body.get("conversation_id", "")
            if not isinstance(cid_in, str) or not _valid_conv_id(cid_in):
                self._json(400, {"error": "invalid conversation_id"})
                return
            if not self._conv_owner(cid_in, u["username"]):
                self._json(404, {"error": "not found"})
                return
            new_cid = str(uuid.uuid4())
            now = time.time()
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                db.execute("BEGIN IMMEDIATE")
                crow = db.execute("SELECT title, sys_extra FROM conversations WHERE id=? AND user_id=?",
                                  (cid_in, u["username"])).fetchone()
                if not crow:
                    self._json(404, {"error": "not found"})
                    return
                title = (str(crow[0] or "New Chat") + " (fork)")[:120]
                # A fork DUPLICATES every attachment (rows here,
                # bytes in the copytree below) and never touched the
                # ledger - fork a 250 MB chat ten times and the "256 MB per
                # account" quota had 2.5 GB behind it (any signed-in account,
                # until the next boot recompute noticed). The copy is charged
                # like the upload it is, inside this same transaction.
                _fk_atts = db.execute(
                    "SELECT id, name, stored_name, mime, size, source, kind, ts, folder FROM attachments WHERE conv_id=?",
                    (cid_in,)).fetchall()
                _fk_bytes = sum(int(_r[4] or 0) for _r in _fk_atts)
                if _fk_bytes:
                    try:
                        _quota_reserve(db, u["username"], _fk_bytes)
                    except QuotaExceeded as _fk_qe:
                        db.rollback()
                        self._json(507, {"error": "The chat was not copied, because there is not enough space for its files: " + str(_fk_qe)})
                        return
                db.execute(
                    "INSERT INTO conversations (id, title, created_at, updated_at, user_id, model_override, guest_id, sys_extra) VALUES (?,?,?,?,?,?,?,?)",
                    (new_cid, title, now, now, u["username"], None, None, crow[1] or ""))
                id_map = {}
                for ar in _fk_atts:
                    aid = str(uuid.uuid4())
                    id_map[str(ar[0])] = aid
                    db.execute(
                        "INSERT INTO attachments (id, conv_id, name, stored_name, mime, size, source, kind, ts, user_id, folder) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (aid, new_cid, ar[1], ar[2], ar[3], ar[4], ar[5], ar[6], ar[7], u["username"], ar[8]))
                for mr in db.execute(
                        "SELECT role, content, tool_calls, ts, attachments, reasoning, stopped, blocks, usage FROM messages WHERE conv_id=? ORDER BY ts, rowid",  # U37a2;: + blocks
                        (cid_in,)).fetchall():
                    att_col = mr[4]
                    if att_col and id_map:
                        try:
                            alist = json.loads(att_col)
                            if isinstance(alist, list):
                                for a in alist:
                                    if isinstance(a, dict) and str(a.get("id", "")) in id_map:
                                        a["id"] = id_map[str(a.get("id", ""))]
                                att_col = json.dumps(alist)
                        except Exception:
                            pass  # unreadable manifest rides along untouched
                    db.execute(
                        "INSERT INTO messages (id, conv_id, role, content, tool_calls, ts, attachments, reasoning, stopped, compacted_at, blocks, usage) VALUES (?,?,?,?,?,?,?,?,?,NULL,?,?)",
                        (str(uuid.uuid4()), new_cid, mr[0], mr[1], mr[2], mr[3], att_col, mr[5], mr[6], mr[7], mr[8]))
                db.commit()
            try:
                src_dir = UPLOADS_DIR / cid_in
                if src_dir.is_dir():
                    shutil.copytree(src_dir, UPLOADS_DIR / new_cid)
            except Exception:
                log.warning("U4: fork %s: attachment file copy failed (chips/inline degrade to missing)", new_cid)
            log.info("U4: %s forked %s -> %s", u["username"], cid_in, new_cid)
            self._json(200, {"ok": True, "conversation_id": new_cid, "title": title})
        elif path == "/api/stop":
            self._handle_stop()
        elif path == "/api/account/password":
            # Self-service change. Verify old -> set new ->
            # sessions_delete_all (inside registry_set_password), then re-issue
            # THIS device's session so changing your password does not log you
            # out of the device you are typing on.
            u = self._auth_user()
            if not u:
                self._json(401, {"error": "sign in first"})
                return
            if (u["role"] or "") == "guest" or str(u["slug"] or "").startswith("share-"):
                # 0.6t N4 fence: The password of a shared link is changed under Shares.
                self._json(403, {"error": "The password of a shared link is changed under Shares"})
                return
            if u["status"] != "active":
                self._json(403, {"error": "account is " + str(u["status"])})
                return
            if not _rate_allow("pwchg|" + str(u["id"]), 5, 1):
                self._json(429, {"error": "too many attempts - slow down"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                body = json.loads(body) if isinstance(body, (str, bytes)) else body
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "JSON body must be an object"})
                return
            old = str(body.get("old") or "")
            new = str(body.get("new") or "")
            if not hmac.compare_digest(_hash_pw(old, u["salt"]), u["pw_hash"]):
                log_event(u["username"], "auth.password.change.failure", reason="bad_old_password")
                self._json(403, {"error": "current password is wrong"})
                return
            err = _pw_policy(new)
            if err:
                self._json(400, {"error": err})
                return
            registry_set_password(u["id"], new)
            tok = session_create(u["username"], u["slug"], u["id"])
            log_event(u["username"], "auth.password.change")
            self._json(200, {"ok": True}, cookie=_login_with_device(self, tok, registry_get_by_id(u["id"])))
        elif path == "/api/login":
            # Brute-force nozzle. 20 burst, refills 12/min
            # per source - far beyond a human retyping, under a script.
            if not _rate_allow("login|" + _client_ip(self), 20, 12):
                self._json(429, {"error": "too many login attempts - slow down"})
                return
            body = self._json_object_body(STRANGER_BODY_CAP)
            if body is None:
                return
            # The helper keeps the auth door honest -
            # parse failures and non-object bodies are 400, never a crash.
            # Credentials must be STRINGS before they
            # reach PBKDF2/registry. A non-string against a REAL user used
            # to crash _hash_pw (no response on the wire); against a
            # phantom the dummy path swallowed it. This gate runs BEFORE
            # any lookup, so it is not a username oracle.
            if not isinstance(body.get("username", ""), str) or \
                    not isinstance(body.get("password", ""), str):
                self._json(400, {"error": "username and password must be strings"})
                return
            failures = _login_bucket(self, body.get("username", ""))
            if not _rate_allow(*failures, peek=True):
                if _logs_user_exists(body.get("username", "")):
                    log_event(body["username"], "auth.login.failure", reason="too_many")
                self._json(429, {"error": "too many wrong passwords for this account - wait a few minutes, "
                                          "or sign in on a device that you used before"})
                return
            u = registry_authenticate(body.get("username", ""), body.get("password", ""))
            if not u:
                _rate_allow(*failures)
                # Record the failure under the attempted account's own log,
                # but only if that account exists (no junk rows for strangers;
                # the stranger's target still sees the attempt in their logs).
                _att = re.sub(r"[^a-zA-Z0-9-]", "", str(body.get("username") or ""))[:48]
                if _att and _logs_user_exists(_att):
                    log_event(_att, "auth.login.failure", reason="bad_password")
                self._json(401, {"error": "invalid username or password"})
                return
            # 0.6t registry password login
            # NEVER hands out sessions to share principals (or any guest-role
            # row). The share nozzle is the ONLY door a clone authenticates
            # through - a slug/role fence here keeps it that way even if a
            # future migration changes what authenticate may return.
            if (u["role"] or "") == "guest" or str(u["slug"] or "").startswith("share-"):
                if _logs_user_exists(u["username"]):
                    log_event(u["username"], "auth.login.failure", reason="share_principal")
                self._json(403, {"error": "This account belongs to a shared link. Open that link to sign in"})
                return
            if u["status"] != "active":
                log_event(u["username"], "auth.login.failure", reason=u["status"])
                self._json(403, {"error": "account is pending admin approval" if u["status"] == "pending" else "account is " + u["status"]})
                return
            if not _si_app_wish(self, body) or _si_second(self, u, body):
                return
            # "redirect" in the answer is a path that this server serves for sure.
            _si_finish(self, u, "password")
        elif path.startswith("/api/groups/"):
            u = self._need_user()
            body = self._json_object_body() if u else None
            if body is not None:
                _gr_post(self, u, path[len("/api/groups/"):], body)
        elif path == "/api/warm":
            u = self._need_user()
            body = self._json_object_body() if u else None
            if body is not None:
                self._json(200, {"started": _warm_up(u["username"], str(body.get("conv") or ""), allow_tools_for(u))})
        elif path == "/api/server-check":
            u = self._need_user()
            body = self._json_object_body() if u else None
            if body is not None:
                error = _sv_change(u["username"], body)
                self._json(400 if error else 200, {"error": error} if error else _sv_view(u["username"]))
        elif path == "/api/chat-kinds":
            u = self._need_user()
            body = self._json_object_body() if u else None
            if body is not None:
                _ck_api(self, u["username"], body)
        elif path == "/api/profile":
            u = self._need_user()
            body = self._json_object_body(2 * _PF_BYTES) if u else None
            if body is not None:
                _pf_api(self, u["username"], body)
        elif path == "/api/notebook":
            u = self._need_user()
            body = self._json_object_body() if u else None
            if body is not None:
                error = _lg_change(u["username"], str(body.get("conv") or ""), body)
                self._json(400 if error else 200, {"error": error} if error else _lg_view(u["username"], str(body.get("conv") or "")))
        elif path.startswith("/api/meetings/"):
            u = self._need_user()
            if u:
                _mt_route_post(self, u, path[len("/api/meetings/"):], dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)))
            else:
                self.close_connection = True        # the sound was not read
        elif path.startswith("/api/translator/"):
            u = self._need_user()
            if u:
                _tl_post(self, u, path[len("/api/translator/"):], dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)))
            else:
                self.close_connection = True
        elif path.startswith("/api/login/"):
            _si_login_post(self, path[len("/api/login/"):])
        elif path.startswith("/api/account/signin/"):
            _si_account_post(self, path[len("/api/account/signin/"):])
        elif path == "/api/signup":
            # Signup spam is how pending queues die. 6 burst, 2/min.
            if not _rate_allow("signup|" + _client_ip(self), 6, 2):
                self._json(429, {"error": "too many signup attempts - slow down"})
                return
            if _f19_no_owner():
                # Signup cannot precede the owner. On a fresh box the
                # ONLY account-creation path is /setup (one claim, token-gated
                # on non-loopback binds). Pre-fix, one anonymous signup here
                # welded the wizard shut and the box was unclaimable via UI.
                self._json(409, {"error": "this instance has no owner yet - finish /setup first"})
                return
            if _signups() == "closed":
                self._json(403, {"error": "this server takes no new accounts"})
                return
            try:
                body = self._read_body(STRANGER_BODY_CAP)
                if body is None:
                    return
                try:
                    body = json.loads(body)
                except Exception:
                    self._json(400, {"error": "invalid JSON body"})
                    return
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                # (same door class as login): 400, not 500.
                self._json(400, {"error": "JSON body must be an object"})
                return
            # These four values all flow into regexes and
            # crypto; a number used to raise AttributeError (crash, no
            # answer) instead of 400 like every other shape violation.
            for _sf in ("username", "password", "display_name", "agent_name", "invite"):  # Invite joined the gate (a numeric invite was a 500)
                if _sf in body and not isinstance(body[_sf], str):
                    self._json(400, {"error": _sf + " must be a string"})
                    return
            username = (body.get("username") or "").strip()
            # display_name flows into the system-prompt persona and
            # used to accept anything up to the body cap. 64 clean characters.
            display_name = re.sub(r"[\x00-\x1f\x7f]", "",
                                  (body.get("display_name") or username).strip())[:64]
            agent_name = (body.get("agent_name") or "").strip()
            # P3.3 door URL is the agent name - derived, not user-picked
            slug = re.sub(r"[^a-z0-9]+", "-", agent_name.lower()).strip("-")
            password = body.get("password") or ""
            if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{2,31}", username):
                self._json(400, {"error": "username: 3-32 chars, letters/digits/hyphen, no leading hyphen"})
                return
            if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,30}", slug):
                self._json(400, {"error": "The name of the agent needs 2 to 31 lowercase letters, digits or hyphens"})
                return
            if _slug_reserved(slug):
                self._json(400, {"error": "This name cannot be used, because /%s/ is an address of NOIR itself. Choose another name" % slug})
                return
            if len(password) < 14:
                # 14 chars for new accounts.
                # Existing accounts keep working - a mass password purge is
                # its own outage, and PBKDF2-600k still backs them.
                self._json(400, {"error": "password: minimum 14 characters"})
                return
            if not agent_name or len(agent_name) > 32:
                self._json(400, {"error": "agent name: 1-32 characters required"})
                return
            # 0.6l invite-to-instance: an optional code tags the pending row.
            # The front desk still opens the door (owner approval unchanged) -
            # the invite records WHOSE INVITE it was and what it grants.
            invite_row = None
            inv_code = (body.get("invite") or "").strip().lower()
            if inv_code:
                if not re.fullmatch(r"[0-9a-f]{32}", inv_code):
                    self._json(400, {"error": "invite code not recognized"})
                    return
                with _reg_db() as db:
                    invite_row = db.execute("SELECT * FROM invites WHERE code=?", (inv_code,)).fetchone()
                if invite_row and (invite_row["revoked"] or invite_row["uses"] >= invite_row["max_uses"]
                                   or (invite_row["expires_at"] and invite_row["expires_at"] <= time.time())):
                    invite_row = None
                if invite_row is None:
                    # ONE uniform refusal for wrong/expired/used/revoked - the
                    # response shape is not an invite-enumeration oracle.
                    self._json(400, {"error": "invite code not recognized"})
                    return
            elif _signups() == "invite":      # before the names are compared: strangers do not learn which exist
                self._json(403, {"error": "this server takes new accounts only with an invite code"})
                return
            with _reg_db() as db:
                waiting = db.execute("SELECT count(*) FROM users WHERE status='pending'").fetchone()[0]
            if invite_row is None and waiting >= SIGNUPS_WAITING_MAX:
                self._json(429, {"error": "too many people are waiting for approval - try again later"})
                return
            with _reg_db() as db:
                taken = db.execute("SELECT 1 FROM users WHERE username=? OR slug=?", (username, slug)).fetchone()
            if taken:
                self._json(409, {"error": "This user name or agent name is already taken"})
                return
            if invite_row is not None:
                # Atomic claim: two simultaneous signups cannot spend one code.
                with _reg_db() as db:
                    _cur = db.execute(
                        "UPDATE invites SET uses = uses + 1 WHERE id=? AND revoked=0 AND uses < max_uses"
                        " AND (expires_at IS NULL OR expires_at > ?)",
                        (invite_row["id"], time.time()))
                if _cur.rowcount != 1:
                    invite_row = None
                    self._json(400, {"error": "invite code not recognized"})
                    return
            _fam = 1 if (invite_row is not None and invite_row["kind"] == "family") else 0
            registry_create_user(username, password, display_name, agent_name, slug, role="user", status="pending",
                                 family=_fam, invite_id=(invite_row["id"] if invite_row is not None else None))
            if invite_row is not None:
                log_event(username, "invite.redeemed", kind=invite_row["kind"])
            log_event(username, "auth.signup")
            self._json(200, {"ok": True, "status": "pending", "invited": invite_row is not None,
                             "message": ("Your invitation was accepted. The owner still has to approve your account")
                                         if invite_row is not None else "Your account was created. An administrator has to approve it"})
        elif path == "/api/invites":
            # 0.6l invite-to-instance: owner-created
            # entry tickets for this instance. Redeeming one tags the pending
            # signup; the front-desk approval stays the owner's call.
            u = self._auth_user()
            if not u or u["role"] != "owner" or u["status"] != "active":
                self._json(403, {"error": "owner only"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                try:
                    body = json.loads(body)
                except Exception:
                    self._json(400, {"error": "invalid JSON body"})
                    return
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "JSON body must be an object"})
                return
            action = body.get("action")
            if action == "create":
                kind = body.get("kind") if body.get("kind") in ("resident", "family") else "resident"
                role = body.get("role") if body.get("role") in ("user", "admin") else "user"
                try:
                    days = int(body.get("days") if body.get("days") is not None else 7)
                except Exception:
                    self._json(400, {"error": "days must be a number"})
                    return
                if not (1 <= days <= 365):
                    self._json(400, {"error": "days: 1-365"})
                    return
                note = re.sub(r"[\x00-\x1f\x7f]", "", (body.get("note") or "").strip())[:120]
                code = os.urandom(16).hex()
                iid = str(uuid.uuid4())
                now = time.time()
                with _reg_db() as db:
                    db.execute(
                        "INSERT INTO invites (id, code, kind, role, note, created_by, created_at,"
                        " expires_at, max_uses, uses, revoked) VALUES (?,?,?,?,?,?,?,?,1,0,0)",
                        (iid, code, kind, role, note, u["username"], now, now + days * 86400))
                log_event(u["username"], "invite.create", kind=kind, role=role)
                self._json(200, {"ok": True, "id": iid, "code": code, "kind": kind,
                                 "role": role, "expires_in_days": days, "note": note})
            elif action in ("revoke", "delete"):
                iid = body.get("id") or ""
                if not re.fullmatch(r"[a-f0-9-]{36}", iid):
                    self._json(400, {"error": "invalid invite id"})
                    return
                with _reg_db() as db:
                    if action == "revoke":
                        cur = db.execute("UPDATE invites SET revoked=1 WHERE id=?", (iid,))
                    else:
                        cur = db.execute("DELETE FROM invites WHERE id=?", (iid,))
                    rc = cur.rowcount
                if rc != 1:
                    self._json(404, {"error": "invite not found"})
                    return
                log_event(u["username"], "invite.revoke")
                self._json(200, {"ok": True, "action": action})
            else:
                self._json(400, {"error": "action must be create, revoke, or delete"})
        elif path == "/api/logs/purge":
            _logs_route_purge(self)
        elif path == "/api/logout":
            m = re.search(r"(?:^|;\s*)cairn-session=([a-z0-9-]+)", self.headers.get("Cookie", ""))  # Anchored - a junk cookie whose VALUE contains cairn-session= no longer wins
            if m:
                _lgu = self._auth_user()
                if _lgu:
                    log_event(_lgu["username"], "auth.logout")
                session_delete(m.group(1))
            self._json(200, {"ok": True}, cookie=_clear_cookie(self._cookie_secure()))
        elif path == "/api/logout-all":
            u = self._auth_user()
            if u:
                sessions_delete_all(u["username"])
                rotate_user_id(u["username"])
            self._json(200, {"ok": True}, cookie=_clear_cookie(self._cookie_secure()))
        elif path.startswith("/api/approvals/"):
            # SEC2: approving/rejecting provisions agents.
            # Owner only - no admin touches the front desk.
            u = self._auth_user()
            if not u or u["role"] != "owner" or u["status"] != "active":
                self._json(403, {"error": "owner only"})
                return
            uid = path[len("/api/approvals/"):]
            if not re.fullmatch(r"[a-f0-9-]{8,64}", uid):
                self._json(400, {"error": "invalid approval id"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                try:
                    body = json.loads(body)
                except Exception:
                    self._json(400, {"error": "invalid JSON body"})
                    return
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                # List/number bodies crashed here.
                self._json(400, {"error": "JSON body must be an object"})
                return
            target = registry_get_by_id(uid)
            if not target or target["status"] != "pending":
                self._json(404, {"error": "pending approval not found"})
                return
            decision = body.get("decision")
            if decision == "approve":
                role = body.get("role") if body.get("role") in ("user", "admin") else "user"
                # Sets up the instance of this person: the row in the registry, the route, the service
                # and a first test. The role "owner" can never be given here.
                slug = target["slug"] or ""
                # Re-validate slug shape. Signup enforces
                # this, but the restore path can replace the registry
                # wholesale, and an argv starting with '-' is an option to the
                # provision script. this fence now guards EVERY activation
                # path - a malformed slug never gets activated either.
                if slug and not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,30}", slug):
                    log.error("approval: %s has a malformed slug - refusing to provision or activate", target["username"])
                    self._json(409, {"error": "The stored name of the agent is not valid. The account stays pending"})
                    return
                # A community install has no host
                # provision script and no other activation path existed - the
                # old code 502'd (sudo present) or 500'd (sudo absent) and the
                # row stayed pending forever. Community residents ARE registry
                # accounts in this one daemon: activate in-daemon, one registry
                # transaction. Managed hosts keep the script; sudo path below
                # is untouched for them.
                if not os.path.isfile(_provision_script_path()):
                    registry_set_status(uid, "active", role)
                    log.info("approval: %s approved IN-DAEMON as %s by %s (no host provision script)",
                             target["username"], role, u["username"])
                    self._json(200, {"ok": True, "username": target["username"], "role": role,
                                     "slug": _p1h_pub_slug(target["slug"]),
                                     "activated": "in-daemon"})
                    return
                if not slug:
                    # This branch used to answer
                    # ok:true while the row stayed PENDING - nothing could
                    # have happened, because the provision script takes the
                    # slug as argv. Managed host: honest refusal, stay pending.
                    log.error("approval: %s has no slug - cannot run host provision script; left pending",
                              target["username"])
                    self._json(409, {"error": "The account has no agent name, so it cannot be set up. It stays pending"})
                    return
                try:
                    rc = subprocess.run(["sudo", _provision_script_path(), slug, role], capture_output=True, text=True, timeout=300)
                except subprocess.TimeoutExpired:
                    log.error("approval: provision timed out for %s (%s)", target["username"], slug)
                    self._json(504, {"error": "provisioning timed out; account left pending, retry from the queue"})
                    return
                except FileNotFoundError:
                    # Sudo itself missing used to escape this handler as
                    # a raw 500. Script is PRESENT but unexecutable - managed
                    # posture: honest 502, row stays pending, never a silent
                    # in-daemon fallback on a managed host.
                    log.error("approval: sudo missing - provision script cannot run for %s (%s)",
                              target["username"], slug)
                    self._json(502, {"error": "provisioning cannot run (sudo not found); account left pending"})
                    return
                if rc.returncode != 0:
                    # The response used to be ok:true no matter what.
                    # Activation is the provision script's job - if it failed,
                    # the row is still pending and the owner deserves to know.
                    tail = (rc.stderr or rc.stdout or "").strip()[-300:]
                    log.error("approval: provision FAILED rc=%s for %s as %s by %s: %s",
                              rc.returncode, target["username"], role, u["username"], tail)
                    self._json(502, {"error": "provisioning failed (rc=%s); account left pending" % rc.returncode,
                                     "detail": tail})
                    return
                log.info("approval: %s approved as %s by %s; provision rc=0", target["username"], role, u["username"])
                self._json(200, {"ok": True, "username": target["username"], "role": role, "slug": _p1h_pub_slug(target["slug"])})
            elif decision == "reject":
                registry_set_status(uid, "rejected")
                log.info("approval: %s rejected by %s", target["username"], u["username"])
                self._json(200, {"ok": True, "rejected": target["username"]})
            else:
                self._json(400, {"error": "decision must be approve or reject"})
        elif path == "/api/tls/app":
            _mobile_sync_proxy_api(self)
        elif path == "/api/tls":
            # Owner-only transport control. Actions: mode | app-proxy | generate |
            # save-cert | restart. ACME is deliberately NOT one of them (the owner
            # hard rule): this daemon never talks to certificate authorities.
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            if u["role"] != "owner":
                self._json(403, {"error": "owner only"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                try:
                    body = json.loads(body)
                except Exception:
                    self._json(400, {"error": "invalid JSON body"})
                    return
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                # List/number bodies crashed here.
                self._json(400, {"error": "JSON body must be an object"})
                return
            action = body.get("action")
            if action == "mode":
                m = str(body.get("mode") or "").strip().lower()
                if m not in TLS_MODES:
                    self._json(400, {"error": "mode must be proxy, local, or external"})
                    return
                set_setting("tls_mode", m, DAEMON_OWNER)
                self._json(200, {"ok": True, "mode": m, "restart_required": True,
                                 "env_lock": os.environ.get("NOIR_TLS_MODE", "").strip() or None})
            elif action == "app-proxy":
                if not isinstance(body.get("allow"), bool):
                    self._json(400, {"error": "allow must be true or false"})
                    return
                set_setting("mobile_sync_proxy", "1" if body["allow"] else "", DAEMON_OWNER)
                self._json(200, {"ok": True, "app_proxy": body["allow"]})
            elif action == "generate":
                try:
                    res = _tls_generate(str(body.get("san") or ""))
                except RuntimeError as e:
                    self._json(400, {"error": str(e)})
                    return
                except Exception as e:
                    self._json(500, {"error": "generation failed: " + type(e).__name__})
                    return
                self._json(200, {"ok": True, "ca_created": res["ca_created"], "sans": res["sans"],
                                 "note": ("local CA created (kept for future reissues)" if res["ca_created"]
                                          else "existing local CA reused - the CA never rotates silently")})
            elif action == "save-cert":
                cert = str(body.get("cert") or "").strip()
                key = str(body.get("key") or "").strip()
                _oldc, _oldk = _tls_ext_paths()
                if not cert and not key:
                    self._json(400, {"error": "nothing to save - both fields are empty"})
                    return
                # key field is write-only (never echoed back): leaving it empty
                # keeps the stored pair if the cert path is unchanged.
                if not key and cert and cert == _oldc and _oldk:
                    key = _oldk
                if not cert or not key:
                    self._json(400, {"error": "both a certificate and a key path are required (the key field is write-only; retype it with the cert if unsure)"})
                    return
                # Validate the PAIR before storing anything: never accept a path
                # that would boot the daemon into a dead TLS listener.
                err = _tls_validate_pair(cert, key)
                if err:
                    self._json(400, {"error": err})
                    return
                set_setting("tls_cert_path", cert, DAEMON_OWNER)
                set_setting("tls_key_path", key, DAEMON_OWNER)
                if _tls_mode() != "external":
                    set_setting("tls_mode", "external", DAEMON_OWNER)
                self._json(200, {"ok": True, "mode": "external", "restart_required": True,
                                 "note": "pair validated and saved; mode set to external - restart to serve it"})
            elif action == "restart":
                # Same re-exec trick the updater uses: same PID, systemd
                # keeps the unit; sessions live in the DB so browsers survive.
                self._json(200, {"ok": True, "restarting": True})
                try:
                    self.wfile.flush()
                except Exception:
                    pass
                try:
                    _go_exec(os.path.abspath(__file__))
                except Exception:
                    pass  # client already has its 200; the worst case is "restart manually"
                return
            else:
                self._json(400, {"error": "action must be mode, app-proxy, generate, save-cert, or restart"})
        elif path == "/api/tier0":
            # The constitution. OWNER ONLY. body
            # may carry scope="personal" to write the owner's OWN tier0
            # (binds only the owner); default scope writes the instance
            # constitution. Both reload_identity through _tier_commit.
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            if u["role"] != "owner":
                self._json(403, {"error": "owner only"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                try:
                    body = json.loads(body)
                except Exception:
                    self._json(400, {"error": "invalid JSON body"})
                    return
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                # List/number bodies crashed here.
                self._json(400, {"error": "JSON body must be an object"})
                return
            # Scope resolution. Unknown scope = 400, never a silent global write.
            _scope = body.get("scope") or "global"
            if _scope not in ("global", "personal"):
                self._json(400, {"error": "scope must be global or personal"})
                return
            _tpath = _tier0_write_target(u["username"], _scope)
            if _tpath is None:
                self._json(400, {"error": "The basic rules cannot be saved here"})
                return
            _ppristine = _tpath.with_name(_tpath.name + ".pristine")
            action = body.get("action")
            if action == "save":
                text = body.get("text")
                if not isinstance(text, str) or not text.strip():
                    self._json(400, {"error": "The text is empty."})
                    return
                if len(text.encode("utf-8")) > TIER0_MAX_BYTES:
                    self._json(413, {"error": "The basic rules can have at most 64 KB"})
                    return
                try:
                    _tier_commit(_tpath, text, "tier0 save" + ("" if _tpath == TIER0_PATH else " (personal)"), u["username"], pristine_src=_ppristine)
                except Exception:
                    self._json(500, {"error": "The basic rules could not be saved. The log of the server says why"})
                    return
                self._json(200, {"ok": True, "chars": len(text), "scope": _scope})
            elif action == "reset":
                if not _ppristine.exists():
                    self._json(404, {"error": "There is no original version to go back to"})
                    return
                try:
                    _tier_commit(_tpath, _ppristine.read_text(), "tier0 reset" + ("" if _tpath == TIER0_PATH else " (personal)"), u["username"])
                except Exception:
                    self._json(500, {"error": "The basic rules could not be reset. The log of the server says why"})
                    return
                self._json(200, {"ok": True, "restored": "pristine"})
            else:
                self._json(400, {"error": "action must be save or reset"})
        elif path == "/api/system_prompt":
            # Save | reset. a/o role AND instance ownership.
            # The instance gate moved BELOW scope resolution - it
            # guards the GLOBAL base only; a Tier-1 copy is the actor's
            # own file and needs no instance permission.
            u = self._auth_user()
            if not u or u["role"] not in ("admin", "owner") or u["status"] != "active":
                self._json(403, {"error": "admin only"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                try:
                    body = json.loads(body)
                except Exception:
                    self._json(400, {"error": "invalid JSON body"})
                    return
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                # List/number bodies crashed here.
                self._json(400, {"error": "JSON body must be an object"})
                return
            # Same scope contract as GET; writes land on the copy that
            # the actor is allowed to own, never somewhere else.
            _scope = "global"
            _scope_user = None
            _as = body.get("as") if isinstance(body.get("as"), str) else None
            if _as and u["role"] == "owner" and _as != DAEMON_OWNER:
                _scope, _scope_user = "copy", _as[:40]
            elif u["role"] != "owner":
                _scope, _scope_user = "copy", u["username"]
            if _scope == "global" and not _instance_access(u, _instance_principal()):
                self._json(403, {"error": "forbidden - not your instance (the owner's instance is owner-only)"})
                return
            _tf = _tier1_target(_scope_user) if _scope == "copy" else SYSTEM_PROMPT_PATH
            _pf = _tier1_pristine_file(_scope_user) if _scope == "copy" else SYSTEM_PROMPT_PRISTINE
            action = body.get("action")
            if action == "save":
                text = body.get("text")
                if not isinstance(text, str) or not text.strip():
                    self._json(400, {"error": "text is empty - a blank prompt is never useful; reset if you broke it"})
                    return
                if len(text.encode("utf-8")) > SP_MAX_BYTES:
                    self._json(413, {"error": "The system prompt can have at most 8 MB"})
                    return
                try:
                    if _scope == "copy":
                        _tier_commit(_tf, text, "tier1 copy save", u["username"], pristine_src=_pf)
                    else:
                        _sp_commit(text, "save", u["username"])
                except Exception:
                    self._json(500, {"error": "Not saved. The log of the server says why"})
                    return
                self._json(200, {"ok": True, "chars": len(text), "scope": _scope, "scope_user": _scope_user, "history": _sp_history_list(_sp_hist_bucket(_scope, _scope_user))})
            elif action == "reset":
                version = body.get("version") or "pristine"
                text = None
                if version == "pristine":
                    _rp = _pf if _scope == "copy" else SYSTEM_PROMPT_PRISTINE
                    if _rp is not None and _rp.exists():
                        text = _rp.read_text()
                else:
                    _hb = _sp_hist_bucket(_scope, _scope_user)  # Reset can only pull the caller's OWN bucket
                    for h in _sp_history_list(_hb):
                        if version == h["sha"] or version == h["sha8"] or h["sha"].startswith(version):
                            text = (_hb / ("%s-%s-%s.md" % (h["ts"], h["sha8"], h["note"]))).read_text()
                            break
                if text is None:
                    self._json(404, {"error": "version not found: " + str(version)[:32]})
                    return
                try:
                    if _scope == "copy":
                        _tier_commit(_tf, text, "tier1 copy reset", u["username"], pristine_src=_pf)
                    else:
                        _sp_commit(text, "reset:" + str(version)[:32], u["username"])
                except Exception:
                    self._json(500, {"error": "Not reset. The log of the server says why"})
                    return
                self._json(200, {"ok": True, "chars": len(text), "restored": version, "scope": _scope, "scope_user": _scope_user, "history": _sp_history_list(_sp_hist_bucket(_scope, _scope_user))})
            else:
                self._json(400, {"error": "action must be save or reset"})
        elif path.startswith("/api/users/") and path.endswith("/break"):
            # ACCOUNT BREAK: one motion for
            # "this persons account is the problem" - suspend status, kill all
            # sessions, kill-switch every share of theirs (immediate halt).
            # Matrix mirrors the role endpoint: owner breaks any active
            # non-owner; admin breaks user rows; the owner row is NOT
            # breakable through the UI (no self-lockout; recovery is operator
            # CLI). Restore is owner-only. "suspended" is distinct from
            # "deprovisioned" (which implies wiped state); the login path
            # already refuses every non-active status with 403 (verified
            # 0.6t: status gate fires after the guest-principal fence).
            u = self._auth_user()
            if not u or u["role"] not in ("admin", "owner") or u["status"] != "active":
                self._json(403, {"error": "admin only"})
                return
            m = re.fullmatch(r"/api/users/([a-f0-9-]{8,64})/break", path)
            if not m:
                self._json(404, {"error": "not found"})
                return
            target = registry_get_by_id(m.group(1))
            if not target or (target["role"] or "") == "guest":
                self._json(404, {"error": "not found"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                if isinstance(body, (str, bytes)):
                    body = json.loads(body)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                self._json(400, {"error": "JSON body must be an object"})
                return
            action = body.get("action") or "break"
            if action == "restore":
                if u["role"] != "owner":
                    self._json(403, {"error": "owner only"})
                    return
                if target["status"] != "suspended":
                    self._json(400, {"error": "user is not suspended"})
                    return
                registry_set_status(target["id"], "active")
                log_event(u["username"], "user.unsuspend", target=target["username"])
                self._json(200, {"ok": True, "status": "active"})
                return
            if action != "break":
                self._json(400, {"error": "action must be break or restore"})
                return
            if (target["role"] or "") == "owner":
                self._json(400, {"error": "The owner account cannot be suspended"})
                return
            if target["role"] == "admin" and u["role"] != "owner":
                self._json(403, {"error": "Only the owner can suspend an administrator"})
                return
            if target["status"] != "active":
                self._json(400, {"error": "user is not active"})
                return
            if target["id"] == u["id"]:
                # Self-break is nobody's lever: an admin who suspends their own
                # account just opens a recovery ticket for the owner. Not in
                # The owner's break matrix; refused explicitly.
                self._json(400, {"error": "You cannot suspend your own account"})
                return
            registry_set_status(target["id"], "suspended")
            sessions_delete_all(target["username"])
            with _reg_db() as db:
                rows = db.execute("SELECT * FROM shares WHERE owner=?", (target["username"],)).fetchall()
            n = 0
            principals = []
            for r in rows:
                shx = dict(r)
                principals.append(shx["principal"])
                if shx["enabled"]:
                    share_set_enabled(shx, False)
                    n += 1
            # The break also kills the target's OWN in-flight
            # runs. sessions_delete_all fences new requests; a turn already
            # in flight only stops via its cancel event.
            principals.append(target["username"])
            cancelled = _cancel_runs_for(principals)
            log_event(u["username"], "user.break", target=target["username"],
                      shares_disabled=n, cancelled=cancelled)
            self._json(200, {"ok": True, "status": "suspended",
                             "shares_disabled": n, "cancelled_runs": cancelled})
        elif path.startswith("/api/users/") and path.endswith("/second-step-reset"):
            u = self._auth_user()
            if not u or u["role"] != "owner" or u["status"] != "active":
                self._json(403, {"error": "owner only"})
                return
            target = registry_get_by_id(path.split("/")[3])
            if not target or target["role"] in ("guest", "owner"):
                self._json(404, {"error": "not found (for the owner: --reset-second-step on the server)"})
                return
            _si_reset(target["username"])
            sessions_delete_all(target["username"])
            log_event(u["username"], "user.second.reset", target=target["username"])
            self._json(200, {"ok": True, "username": target["username"]})
        elif path.startswith("/api/users/") and path.endswith("/password-reset"):
            # Owner reset - issues a one-time temporary
            # password and wipes the target's sessions (logout-all inside
            # registry_set_password). The owner row itself is UI-immutable
            # (same canon as break/role); a locked-out owner recovers via the
            # --reset-password CLI. No status precondition: resetting a
            # suspended account is harmless (login still fences non-active).
            u = self._auth_user()
            if not u or u["role"] != "owner" or u["status"] != "active":
                self._json(403, {"error": "owner only"})
                return
            m = re.fullmatch(r"/api/users/([a-f0-9-]{8,64})/password-reset", path)
            if not m:
                self._json(404, {"error": "not found"})
                return
            target = registry_get_by_id(m.group(1))
            if not target or (target["role"] or "") == "guest":
                self._json(404, {"error": "not found"})
                return
            if (target["role"] or "") == "owner":
                self._json(400, {"error": "The password of the owner is reset on the server itself: noir.py --reset-password"})
                return
            temp = os.urandom(12).hex()
            registry_set_password(target["id"], temp)
            log_event(u["username"], "user.password.reset", target=target["username"])
            self._json(200, {"ok": True, "temp_password": temp, "username": target["username"]})
        elif path.startswith("/api/users/"):
            # Role change = logout of ALL
            # devices. Matrix: owner changes any active non-owner row;
            # admin changes user rows + self-demotion only; owner row
            # immutable; no self-promotion.
            u = self._auth_user()
            if not u or u["role"] not in ("admin", "owner") or u["status"] != "active":
                self._json(403, {"error": "admin only"})
                return
            m = re.fullmatch(r"/api/users/([a-f0-9-]{8,64})/role", path)
            if not m:
                self._json(404, {"error": "not found"})
                return
            try:
                body = self._read_body()
                if body is None:
                    return
                try:
                    body = json.loads(body)
                except Exception:
                    self._json(400, {"error": "invalid JSON body"})
                    return
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            if not isinstance(body, dict):
                # List/number bodies crashed here.
                self._json(400, {"error": "JSON body must be an object"})
                return
            target = registry_get_by_id(m.group(1))
            if not target:
                self._json(404, {"error": "user not found"})
                return
            if target["role"] == "guest":
                # Guest rows are managed by the shares surface only.
                self._json(404, {"error": "not found"})
                return
            if target["role"] == "owner":
                self._json(400, {"error": "The role of the owner cannot be changed"})
                return
            if target["status"] != "active":
                self._json(400, {"error": "user is not active"})
                return
            new_role = body.get("role")
            if new_role not in ("user", "admin"):
                self._json(400, {"error": "role must be user or admin"})
                return
            if new_role == target["role"]:
                self._json(400, {"error": "no change - already " + target["role"]})
                return
            if u["role"] == "admin":
                # Triage
                # marked A2/M6 FALSE POSITIVE and that verdict was WRONG. The
                # old elif fired only when the target was NOT a plain user -
                # so an admin promoting a plain user fell straight through to
                # registry_set_role(new_role="admin"). Standing policy (the owner,
                # triage Q6): admins are owner-appointments ONLY. An admin may
                # make exactly one role edit here: demote themselves to user.
                if not (m.group(1) == u["id"] and target["role"] == "admin"
                        and new_role == "user"):
                    self._json(403, {"error": "Only the owner gives roles. You can only make yourself a normal user"})
                    return
            old_role = target["role"]
            registry_set_role(m.group(1), new_role)
            # Role change executes a log out of ALL devices: passport
            # reissue + session wipe (same machinery as logout-all). The
            # registry + sessions table are house-wide shared, so the wipe
            # lands on every instance - no stale cookie/role survives the
            # change.
            sessions_delete_all(target["username"])
            rotate_user_id(target["username"])
            # A role change kills the target's in-flight runs too
            # (sessions are already wiped; the running turn needs the event).
            cancelled = _cancel_runs_for([target["username"]])
            log_event(u["username"], "user.role", target=target["username"],
                      role=new_role, cancelled=cancelled)
            log.info("role change: %s %s -> %s by %s (ALL sessions invalidated)",
                     target["username"], old_role, new_role, u["username"])
            self._json(200, {"ok": True, "username": target["username"],
                             "role": new_role, "previous_role": old_role,
                             "sessions_invalidated": True,
                             "cancelled_runs": cancelled})
        elif path == "/v1/chat/completions":
            self._handle_openai_compat()
        else:
            self._json(404, {"error": "not found"})
