# GET requests. A part of NOIR: noir.py says how the parts belong together.

class _GetRoutes:
    def do_GET(self):
        if self._door_bounce():
            return
        path = self._clean_route()
        if path.startswith(_MOBILE_SYNC_PATH + "/"):
            _mobile_sync_handler(self, path)
            return
        # Share pages. /shares = management (any signed-in
        # principal; the API scopes rows), /share/<id> = the guest door.
        if path == "/shares":
            if not self._auth_user():
                self._redirect_login()
                return
            self._html(200, WEB_UI_SHARES.replace("__NOIR_VER__", NOIR_VERSION_LINE))
            return
        if path == "/groups":
            if not self._auth_user():
                self._redirect_login()
                return
            self._html(200, WEB_UI_GROUPS.replace("__NOIR_VER__", NOIR_VERSION_LINE))
            return
        if path == "/translate":
            if not self._auth_user():
                self._redirect_login()
                return
            self._html(200, WEB_UI_TRANSLATE)
            return
        if path == "/profile":
            if not self._auth_user():
                self._redirect_login()
                return
            self._html(200, WEB_UI_PROFILE)
            return
        if path == "/notebook":
            if not self._auth_user():
                self._redirect_login()
                return
            self._html(200, WEB_UI_NOTEBOOK)
            return
        if path == "/meetings":
            if not self._auth_user():
                self._redirect_login()
                return
            self._html(200, WEB_UI_MEETINGS.replace("__NOIR_VER__", NOIR_VERSION_LINE))
            return
        if path == "/share" or path.startswith("/share/"):
            _share_route_get(self, path)
            return
        if path == "/setup":
            # First-boot wizard: served while NO ACTIVE OWNER exists
            # (R9-B4: a pending signup must never weld the front door shut).
            # Non-loopback first boot also requires the one-time journal token
            # so the first stranger on the wire cannot claim the box.
            if _f19_no_owner():
                if not _f19_setup_token_ok(_f19_token_from_req(self), self):
                    self._json(403, {"error": "The setup token is missing. Open /setup on the server itself, or open /setup?t=<token> with the one-time token from the log of the server (also in state/setup-token)"})
                    return
                h_page = _f19_setup_page()
                if h_page is None:
                    self._html(503, "<h1>Setup temporarily unavailable</h1>")
                else:
                    self._html(200, h_page)
            else:
                if self._auth_user():
                    self.send_response(302); self.send_header("Location", self._ui_base); self.end_headers()
                else:
                    self._redirect_login()
            return
        if path == "" or path == "/":
            # P3.3 the house has a locked door now - no session, no room.
            if not self._auth_user():
                # Nobody lives here yet = no ACTIVE OWNER (a
                # pending signup never moves the front door).
                if _f19_no_owner():
                    self.send_response(302)
                    self.send_header("Location", self._ui_base + "setup")
                    self.end_headers()
                    return
                self._redirect_login()
                return
            if _f20_welcome_gate(self):
                return
            self._html(200, WEB_UI_CHAT.replace("__NOIR_VER__", NOIR_VERSION_LINE))
        elif path == "/vault-key":
            # 0.7a lockbox page. Owner-only: this is where the master key
            # lives; a resident must never see the plumbing of their own cage.
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._redirect_login()
                return
            if u["role"] != "owner":
                self._json(403, {"error": "owner only"})
                return
            self._html(200, WEB_UI_LOCKBOX)
        elif path == "/api/vault-key/status":
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            if u["role"] != "owner":
                self._json(403, {"error": "owner only"})
                return
            self._json(200, dict(_vault_lockbox_state(), keys=_keys_state()))
        elif path == "/settings":
            if not self._auth_user():
                self._redirect_login()
                return
            self._html(200, WEB_UI_SETTINGS.replace("__NOIR_VER__", NOIR_VERSION_LINE))
        elif path.split("?")[0] == "/help" or path.split("?")[0].startswith("/help/"):
            # Help Center. SCAR: path keeps its query string (rstrip("/")
            # does not strip it), so match on the split form; _help_route
            # re-derives its own stripped path. Session gate lives inside it.
            _help_route(self)
        elif path == "/login":
            # P3.3 the landing page is for anonymous eyes. A user with a
            # session cookie gets redirected to their own agent's door.
            u = self._auth_user()
            _door = _p1h_pub_slug(u["slug"]) if u else ""
            if _door and "app" not in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query):   # the app wants a fresh sign-in
                self.send_response(302)
                self.send_header("Location", self._ui_base)  # Own door IS the base
                self.end_headers()
                return
            self._html(200, web_ui_auth("login", _signups() != "closed"))
        elif path == "/signup":
            if _signups() == "closed":
                self._redirect_login()
                return
            self._html(200, web_ui_auth("signup"))
        elif path.startswith("/oauth/callback"):
            # One front-desk callback for all users; state routes to who started it.
            u = self._auth_user()
            if not u or u["status"] != "active":
                self.send_response(302)
                self.send_header("Location", self._ui_base + "login")
                self.end_headers()
                return
            params = dict(_nc_up.parse_qsl(_nc_up.urlsplit(self.path).query))
            msg = google_oauth_callback(u["username"], params)
            log_event(u["username"], "oauth.step", provider="google", step="callback")
            self._html(200, "<h3>" + html_mod.escape(msg) + "</h3><p>You can close this tab now.</p>")
        elif path.split("?")[0] == "/api/logs":
            # scar: do_GET keeps the query string inside `path` (rstrip only
            # strips slashes) - exact == would 404 on ?limit=...
            _logs_route_get(self)
        elif path == "/api/logs/catalog":
            _logs_route_catalog(self)
        elif path == "/api/logs/download":
            _logs_route_download(self)
        elif path.split("?")[0] == "/api/ledger-status":
            # T8 honest status surface: staged disclosure like
            # /health — anonymous only learns that it works (counts and times would
            # tell when somebody is at home); signed-in users get the full shape. Wordless by
            # design: counts + methodology, never conversation content.
            try:
                import sys as _s
                _ld = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger")
                if _ld not in _s.path:
                    _s.path.insert(0, _ld)
                import ledger as _lg
                _full = bool(self._auth_user())
                self._json(200, _lg.full_status(full=True) if _full else {"ledger": {"ok": True}})
            except Exception as _e:
                self._json(200, {"error": "ledger status unavailable: %r" % (_e,)})
        elif path == "/api/shares":  # My shares, self-only
            _shares_api_get(self)
        elif path == "/api/share-approvals":  # My shares\' inbox, self-only
            _share_approvals_api_get(self)
        elif path == "/api/share-memories":  # My shares\' memories, self-only
            _share_memories_api_get(self)
        elif path == "/v1/models":
            if self._v1_authorized():
                model = get_setting("model", DEFAULT_MODEL, DAEMON_OWNER) or DEFAULT_MODEL
                self._json(200, {"object": "list", "data": [
                    {"id": model, "object": "model", "created": 0, "owned_by": "noir"}
                ]})
        elif path == "/api/me":
            u = self._auth_user()
            if u:
                self._json(200, {"authenticated": True, "username": u["username"], "role": u["role"],
                                 "status": u["status"], "slug": _p1h_pub_slug(u["slug"]), "agent_name": u["agent_name"],
                                 "notice": (_ha_problem() or _f20_problem() or _f22_problem()) if u["role"] == "owner" else None})
            else:
                self._json(200, {"authenticated": False})
        elif path.startswith("/api/face/"):
            _face_page(self, path[len("/api/face/"):])
        elif path == "/api/avatar":
            self._handle_avatar_get()
        elif path == "/api/approvals":
            # SEC1: the approval queue is the owner's front
            # desk - it provisions agents (fleet power). Owner only.
            u = self._auth_user()
            if not u or u["role"] != "owner" or u["status"] != "active":
                self._json(403, {"error": "owner only"})
                return
            with _reg_db() as db:
                rows = db.execute(
                    "SELECT u.id, u.username, u.display_name, u.agent_name, u.slug, u.created_at,"
                    " u.family, i.kind AS invite_kind, i.note AS invite_note"
                    " FROM users u LEFT JOIN invites i ON i.id = u.invite_id"
                    " WHERE u.status='pending' ORDER BY u.created_at").fetchall()
            self._json(200, [dict(r) for r in rows])
        elif path == "/api/invites":
            # 0.6l: the invite ledger. Codes are 128-bit secrets, so this list
            # is OWNER-ONLY (the owner has to be able to send the code).
            u = self._auth_user()
            if not u or u["role"] != "owner" or u["status"] != "active":
                self._json(403, {"error": "owner only"})
                return
            with _reg_db() as db:
                rows = db.execute("SELECT id, code, kind, role, note, created_by, created_at,"
                                  " expires_at, max_uses, uses, revoked FROM invites"
                                  " ORDER BY created_at DESC").fetchall()
            out_list = []
            for r in rows:
                d = dict(r)
                d["status"] = ("revoked" if d["revoked"]
                               else "expired" if (d["expires_at"] or 0) < time.time()
                               else "used" if d["uses"] >= d["max_uses"] else "open")
                out_list.append(d)
            self._json(200, out_list)
        elif path == "/api/groups" or path.startswith("/api/groups/"):
            u = self._need_user()
            if u:
                _gr_get(self, u, path[len("/api/groups/"):], dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)))
        elif path == "/api/voices":
            u = self._need_user()
            if u and _is_share_principal(u["username"]):
                self._json(403, {"error": "Guests cannot choose voices."})
            elif u:
                asked = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
                self._json(200, _say_view(u["username"], asked.get("service") or "", (asked.get("model") or "").strip()[:200]))
        elif path == "/api/translator/view":
            u = self._need_user()
            if u:
                self._json(403, {"error": "Guests cannot use the translator."}) if _is_share_principal(u["username"]) else self._json(200, _tl_view(u["username"]))
        elif path == "/api/server-check":
            u = self._need_user()
            if u:
                self._json(200, _sv_view(u["username"]))
        elif path == "/api/chat-kinds":
            u = self._need_user()
            if u:
                _ck_api(self, u["username"])
        elif path == "/api/profile":
            u = self._need_user()
            if u:
                _pf_api(self, u["username"])
        elif path == "/api/notebook":
            u = self._need_user()
            if u:
                view = _lg_view(u["username"], dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query)).get("conv") or "")
                self._json(200 if view else 404, view or {"error": "This chat was not found."})
        elif path == "/api/meetings" or path.startswith("/api/meetings/"):
            u = self._need_user()
            if u:
                _mt_route_get(self, u, path[len("/api/meetings/"):])
        elif path == "/api/account/signin":
            u = self._need_user()
            if u:
                self._json(200, _si_state(self, u))
        elif path == "/api/ha/status":
            _ha_route_get(self)
        elif path == "/api/update/status":
            _f20_route_status(self)
        elif path == "/update/console":
            _f20_route_console(self)
        elif path == "/update/welcome":
            _f20_route_welcome(self)
        elif path == "/health":
            # Health reflects the owner's resolved BYOK state.
            # Anonymous gets LIVENESS ONLY. Version/sha/
            # model/key/pid ride only for a signed-in active user - the
            # settings page needs them, strangers do not.
            # The detail blob carries the OWNER's
            # model/provider/key state, build sha and pid - owner role only.
            # Signed-in non-owners (users, share guests) get liveness only.
            _hu = self._auth_user()
            if not (_hu and _hu["status"] == "active" and _hu["role"] == "owner"):
                self._json(200, {"status": "ok"})
                return
            key_ok = model_config(DAEMON_OWNER)[1] is None
            self._json(200, {
                "status": "ok",
                "version": VERSION,
                "build_series": BUILD_SERIES,
                "build_name": BUILD_NAME,
                "build_sha": DAEMON_BUILD_SHA,
                "model": get_setting("model", DEFAULT_MODEL, DAEMON_OWNER),
                "model_provider": get_setting("model_provider", "featherless", DAEMON_OWNER) or "featherless",
                "key_configured": key_ok,
                "identity_chars": len(SYSTEM_PROMPT),
                "uptime_s": time.time() - START_TIME,
                "pid": os.getpid(),
            })
        elif path.startswith("/static/"):
            # Serve the agent's face (and any future static assets) from BASE/static/
            name = os.path.basename(path)
            if name and re.fullmatch(r"[A-Za-z0-9._-]+\.(png|jpe?g|webp)", name, re.IGNORECASE):
                fpath = STATIC_DIR / name
                if fpath.is_file():
                    ct = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                          "webp": "image/webp"}[fpath.suffix.lower().lstrip(".")]
                    body = fpath.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", ct)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "public, max-age=86400")
                    self.end_headers()
                    self.wfile.write(body)
                    return
            self._json(404, {"error": "not found"})
        elif path == "/api/search":
            # full-text search over
            # the caller's OWN message bodies. Agora has message search; the
            # drawer box only filtered titles in JS. Scoping MIRRORS the list
            # route on purpose: a share principal without history
            # consent only sees its own visit's threads; fail-closed when the
            # session carries no guest stamp. LIKE is SQLite-default ASCII
            # case-insensitive; backslash, % and _ are stripped from the
            # query so user input can never inject wildcards. 50-hit cap,
            # snippets windowed server-side. XSS-safe rendering client-side.
            u = self._need_user()
            if not u:
                return
            _q35 = dict(_nc_up.parse_qsl(_nc_up.urlsplit(self.path).query)).get("q") or ""
            _q35 = _q35.replace("\\", " ").replace("%", " ").replace("_", " ").strip()[:64]
            if len(_q35) < 2:
                self._json(200, {"q": _q35, "hits": []})
                return
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                sql35 = ("SELECT m.id, m.conv_id, m.role, m.ts, substr(m.content,1,8000),"
                         " cv.title FROM messages m JOIN conversations cv ON cv.id=m.conv_id"
                         " WHERE cv.user_id=?")
                args35 = [u["username"]]
                if _is_share_principal(u["username"]) and not _share_history_allowed(u["username"]):
                    g35 = self._sess_guest_id()
                    if g35 is None:
                        self._json(200, {"q": _q35, "hits": []})
                        return
                    sql35 += " AND cv.guest_id=?"
                    args35.append(g35)
                sql35 += " AND m.content LIKE ? ORDER BY m.ts DESC LIMIT 50"
                args35.append("%" + _q35 + "%")
                rows35 = db.execute(sql35, tuple(args35)).fetchall()
            ql35 = _q35.lower()
            hits35 = []
            for r in rows35:
                body35 = r[4] or ""
                i35 = body35.lower().find(ql35)
                if i35 < 0:
                    i35 = 0
                st35 = max(0, i35 - 90)
                en35 = min(len(body35), i35 + len(_q35) + 90)
                snip35 = ("…" if st35 else "") + body35[st35:en35] + ("…" if en35 < len(body35) else "")
                hits35.append({"mid": r[0], "conv_id": r[1], "role": r[2], "ts": r[3],
                               "title": r[5] or "New chat", "snippet": snip35})
            self._json(200, {"q": _q35, "hits": hits35})
        elif path == "/api/conversations":
            u = self._need_user()
            if not u:
                return
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                db.row_factory = sqlite3.Row
                # model_override rides along so the composer label renders.
                # The history box. replaced the old
                # "most recent one" slice with REAL per-guest isolation:
                # allow_history=0 (default) => a guest lists ONLY threads
                # minted during its own visit; legacy NULL-stamp threads stay
                # sealed until the sharer opens the group room. history=1 =>
                # full list, group-room consent.
                # Threads stay in the DB either way (merge-back review canon).
                # Guest isolation happens IN SQL - filter by the
                # session's visit stamp FIRST, LIMIT after. The old shape
                # took the principal's top-100 and filtered in Python, so 100
                # newer threads from other guests evicted an older thread from
                # its own list (availability/correctness; per-read authorization
                # downstream was never the issue). Fail closed: a share session
                # with no mintable guest id lists nothing.
                # guest_id is internal visit linkage - it is never
                # selected and never serialized on this route (the old comment
                # claimed clients read it; they never did).
                query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
                limit = _p1i_bint(query.get("limit"), 1, 1000000, 100)
                offset = _p1i_bint(query.get("offset"), 0, 10 ** 9, 0)
                where, values = "user_id=?", [u["username"]]
                if _is_share_principal(u["username"]) and not _share_history_allowed(u["username"]):
                    where += " AND guest_id=?"   # never matches when there is no guest id
                    values.append(self._sess_guest_id())
                if query.get("q"):
                    # lower of SQLite only knows ASCII.
                    db.create_function("lower_all", 1, lambda title: (title or "New chat").lower())
                    where += " AND instr(lower_all(title), ?)"
                    values.append(query["q"].strip().lower()[:200])
                where += _ck_sql(query.get("kind"), "conversations")
                rows = db.execute(
                    "SELECT id, title, created_at, updated_at, model_override, EXISTS (SELECT 1 FROM chat_kinds k"
                    " WHERE k.user_id=conversations.user_id AND k.conv_id=conversations.id AND k.assistant=1) AS assistant"
                    " FROM conversations WHERE " + where +
                    " ORDER BY updated_at DESC, id LIMIT ? OFFSET ?", (*values, limit, offset)).fetchall()
                self._json(200, [dict(r) for r in rows])
        elif path.startswith("/api/stream/"):
            u = self._need_user()
            if not u:
                return
            cid = path[len("/api/stream/"):]
            if not self._conv_owner(cid, u["username"]):
                self._json(404, {"error": "not found"})
                return
            self._handle_stream_reattach(cid, u["username"])
        elif path.startswith("/api/conversations/") and path.endswith("/messages"):
            u = self._need_user()
            if not u:
                return
            conv_id = path[len("/api/conversations/"):-len("/messages")]
            if not self._conv_owner(conv_id, u["username"]):
                self._json(404, {"error": "not found"})
                return
            # OPT-IN pagination. ?limit=N pages
            # the tail of the transcript; NO limit = exact legacy full array
            # (export/share mini-chat parses it raw). Cursor "ts|rowid" ties
            # broken by rowid because import-era identical-ts rows are real.
            _q47 = dict(_nc_up.parse_qsl(_nc_up.urlsplit(self.path).query))
            _lim47 = 0
            try:
                if _q47.get("limit"):
                    _lim47 = max(1, min(2000, int(_q47["limit"])))
            except Exception:
                _lim47 = 0
            _cur47 = _q47.get("before") or ""
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                db.row_factory = sqlite3.Row
                _more47 = False
                _tot47 = 0
                if _lim47:
                    _w47 = "conv_id=? AND role IN ('user','assistant')"
                    _a47 = [conv_id]
                    if _cur47 and "|" in _cur47:
                        try:
                            _cts47, _crd47 = _cur47.rsplit("|", 1)
                            _a47 += [float(_cts47), float(_cts47), int(_crd47)]
                            _w47 += " AND (ts < ? OR (ts = ? AND rowid < ?))"
                        except Exception:
                            pass  # junk cursor = first page, never a 500
                    rows = db.execute(
                        "SELECT rowid AS _rid47, role, content, ts, attachments, reasoning, tool_calls, blocks, stopped, usage, compacted_at "
                        "FROM messages WHERE " + _w47 + " ORDER BY ts DESC, rowid DESC LIMIT ?",
                        _a47 + [_lim47 + 1]
                    ).fetchall()
                    _more47 = len(rows) > _lim47
                    rows = list(rows)[:_lim47][::-1]
                    _tot47 = db.execute(
                        "SELECT count(1) FROM messages WHERE conv_id=? AND role IN ('user','assistant')",
                        (conv_id,)).fetchone()[0]
                else:
                    rows = db.execute(
                        "SELECT role, content, ts, attachments, reasoning, tool_calls, blocks, stopped, usage, compacted_at FROM messages WHERE conv_id=? AND role IN ('user','assistant') ORDER BY ts, rowid",
                        (conv_id,)
                    ).fetchall()
                out = []
                for r in rows:
                    d = dict(r)
                    d.pop("_rid47", None)  # Internal, never served
                    if d.get("attachments"):
                        try:
                            d["attachments"] = json.loads(d["attachments"])
                        except Exception:
                            d["attachments"] = None
                    else:
                        d["attachments"] = None
                    if d.get("tool_calls"):
                        try:
                            d["tool_calls"] = json.loads(d["tool_calls"])
                        except Exception:
                            d["tool_calls"] = None
                    else:
                        d["tool_calls"] = None
                    if d.get("blocks"):
                        try:
                            d["blocks"] = json.loads(d["blocks"])
                        except Exception:
                            d["blocks"] = None
                    else:
                        d["blocks"] = None
                    if not d.get("reasoning"):
                        d["reasoning"] = None
                    try:
                        d["usage"] = json.loads(d.get("usage") or "null")
                    except ValueError:
                        d["usage"] = None
                    out.append(d)
                if _lim47:
                    _old47 = None
                    if _more47 and len(rows):
                        _old47 = "%s|%d" % (rows[0]["ts"], rows[0]["_rid47"])
                    self._json(200, {"messages": out, "older": _old47,
                                     "has_more": _more47, "total": _tot47})
                else:
                    self._json(200, out)
        elif path == "/api/usage":   # what the providers counted for this account, by model
            u = self._need_user()
            if not u:
                return
            asked = dict(_nc_up.parse_qsl(_nc_up.urlsplit(self.path).query)).get("days") or ""
            days = min(max(int(asked), 1), 366) if asked.isdecimal() and len(asked) < 5 else 30
            prices = _spend_rules(u["username"])["prices"]
            self._json(200, {"days": days, "models": [dict(m, cost=_spend_cost(prices, m)) for m in _usage_days(u["username"], days)]})
        elif path == "/api/ctx":  # Honest numbers for the top-bar context meter
            # What the NEXT request would actually carry: effective system
            # prompt (identity + memory + persona + skills, same estimator
            # the settings page uses) + latest compaction handoff + every
            # uncompacted row (same row filter as the chat path). Read-only,
            # owner-only, never calls a model. Agora-style "X / Y" meter +
            # the exact point where compaction fires.
            u = self._need_user()
            if not u:
                return
            # .get on a dict returns a STRING;
            # `or [""])[0]` tail sliced it to one char and 404'd every valid
            # conv. Take the string as-is.
            _cid25 = dict(_nc_up.parse_qsl(_nc_up.urlsplit(self.path).query)).get("conv") or ""
            if not _cid25 or not self._conv_owner(_cid25, u["username"]):
                self._json(404, {"error": "not found"})
                return
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                _rows25 = db.execute(
                    "SELECT role, content FROM messages WHERE conv_id=? AND role IN ('user','assistant') "
                    "AND compacted_at IS NULL AND length(trim(content)) > 0 ORDER BY ts, rowid",
                    (_cid25,)).fetchall()
                _sum25 = db.execute(
                    "SELECT summary FROM compactions WHERE conv_id=? ORDER BY ts DESC LIMIT 1",
                    (_cid25,)).fetchone()
            _m25 = [{"role": r[0], "content": r[1]} for r in _rows25]
            if _sum25 and _sum25[0]:
                _m25.insert(0, {"role": "system", "content": _sum25[0]})
            # The BADGE is context
            # usage only — compaction handoff + live uncompacted rows, the
            # same rows the next request actually carries from history. The
            # system prompt is a separate field (tooltip), never folded into
            # the badge; request_est/trigger_left keep the real trigger
            # visible since compaction compares BOTH to compact_at.
            _conv25 = messages_token_count(_m25)
            _prompt25 = _est_prompt_tokens(u["username"])
            _b25 = ctx_budget(u["username"], _model_of_chat(u["username"], _cid25))
            _thr25 = compaction_threshold_for(u["username"])
            _at25 = int(_b25 * _thr25)
            # A fold in flight rides the same paint lane. The
            # job belongs to whoever kicked it; strangers see nothing.
            with _U28_LOCK:
                _j28 = dict(_U28_JOBS.get(_cid25) or {})
            if _j28.get("username") != u["username"]:
                _j28 = {}
            self._json(200, {"est_tokens": _conv25, "prompt_tokens": _prompt25,
                             "request_est": _conv25 + _prompt25,
                             "context_budget": _b25, "compact_at": _at25,
                             "trigger_left": _at25 - _conv25 - _prompt25,
                             "threshold": _thr25,
                             "has_summary": bool(_sum25 and _sum25[0]),
                             "cache": _usage_of_chat(_cid25),
                             "compact_job": (_j28 or None)})
        elif path == "/api/settings":
            u = self._need_user()
            if not u:
                return
            sp = get_setting("search_provider", "duckduckgo_lite", u["username"]) or "duckduckgo_lite"
            # Model BYOK state — keys are presence booleans, never values
            spm = get_setting("model_provider", "featherless", u["username"]) or "featherless"
            _v1tok = (get_setting("v1_token", "", DAEMON_OWNER) or "").strip()
            self._json(200, {
                "model": get_setting("model", DEFAULT_MODEL, u["username"]),
                "model_provider": spm,
                "providers_off": _providers_off(_family_source(u["username"])[0]),
                "model_key_set": bool(get_setting("model_key_" + spm, None, u["username"]) or ""),
                "model_key_locked": _keys_locked(u["username"], "model_key_" + spm),
                "signups": _signups() if u["username"] == DAEMON_OWNER else None,
                "v1_token_set": bool(_v1tok or ""),  # Presence (owner's lock)
                # presence + strength ONLY, never the value: pre-0.6w tokens were
                # stored with no length floor, so say whether to rotate one
                # Length + strength are the OWNER's business only.
                # Every signed-in resident used to read the exact length of
                # the owner-level /v1 token here (presence stays visible).
                "v1_token_len": len(_v1tok) if u["username"] == DAEMON_OWNER else 0,
                "v1_token_weak": (bool(_v1tok) and len(_v1tok) < 32) if u["username"] == DAEMON_OWNER else False,
                "model_custom": get_setting("model_custom", "", u["username"]) or "",
                "model_limits": _model_limits(u["username"]),
                "spending": dict(_spend_rules(u["username"]), now=_spend_now(u["username"])),
                "saved_models": _saved_models(u["username"]),  # Ids only, never keys
                "custom_instructions": get_setting("custom_instructions", "", u["username"]) or "",
                "active_prompt": get_setting("active_prompt", "", u["username"]) or "",
                "embed_model": get_setting("embed_model", "", u["username"]) or "",
                "embed_provider": get_setting("embed_provider", "", u["username"]) or "",
                "embed_base": get_setting("embed_base", "", u["username"]) or "",
                "embed_keys": [p for p in EMBED_PROVIDER_IDS if get_setting(
                    "model_key_embed" if p in ("custom", "ollama") else "model_key_" + p, "", u["username"])],
                "conv_search": get_setting("conv_search", "keyword", u["username"]) or "keyword",
                "conv_sim_min": get_setting("conv_sim_min", "0.50", u["username"]) or "0.50",
                "mcp_servers": get_setting("mcp_servers", "", u["username"]) or "",
                # Tool toggles (this tier's tool universe + this
                # user's disabled set - remove-only, never grants) and tool
                # notes (rendered after the auto tool list in the prompt).
                "available_tools": sorted(_tool_base_set()),
                "tools_disabled": _tools_disabled_list(u["username"]),
                "tool_notes": get_setting("tool_notes", "", u["username"]) or "",
                # Avatar presence (the face itself is served by /api/avatar).
                "has_avatar": any((AVATAR_DIR / (u["username"] + "." + e)).is_file() for e in AVATAR_EXTS),
                # -> compaction settings (individual). Blank = the house
                # original (the verbatim prompt is a code constant) / 0.80.
                "compaction_prompt": get_setting("compaction_prompt", "", u["username"]) or "",
                "compaction_threshold": get_setting("compaction_threshold", "", u["username"]) or "",
                "compaction_media": sorted(compact_media_for(u["username"])),
                "compaction_model": json.loads(get_setting("compaction_model", "", u["username"]) or "{}"),
                "compaction_backups": _task_saved_refs(get_setting("compaction_backups", "", u["username"])),
                "notebook": _lg_options(u["username"]),
                "web_face": get_setting("web_face", "", u["username"]) == "on",
                "sync_off": _sync_off(u["username"]),
                "face": {**_face_settings(u["username"]), **{k: _face_version(u["username"], k) for k in _FACE_FILES}},
                "warm_up": get_setting("warm_up", "", u["username"]) == "on",
                # Blank when unconfigured (UI shows blank = the
                # provider's default); the "always the house default" read
                # is retired on the settings page.
                "temperature": get_setting("temperature", "", u["username"]) or "",
                "max_tokens": get_setting("max_tokens", "", u["username"]) or "",
                "top_p": get_setting("top_p", "", u["username"]) or "",
                "keep_going": get_setting("keep_going", "on", u["username"]) != "off",
                "model_params": get_setting("model_params", "", u["username"]) or "",
                "theme": get_setting("theme", "neon", u["username"]),
               "title_gen": get_setting("title_gen", "on", u["username"]),
                "title_prompt": get_setting("title_prompt", "", u["username"]) or "",
                # Media generation config - values + key presence, never the key.
                "mediagen": {"image_mode": get_setting("imagegen_mode", "off", u["username"]),
                             "image_kind": get_setting("imagegen_kind", "openai", u["username"]),
                             "image_model": get_setting("imagegen_model", "", u["username"]),
                             "image_size": get_setting("imagegen_size", "1024x1024", u["username"]),
                             "image_base": get_setting("imagegen_base", "", u["username"]),
                             "image_cf_account": get_setting("imagegen_cf_account", "", u["username"]),
                             "audio_mode": get_setting("audiogen_mode", "off", u["username"]),
                             "audio_model": get_setting("audiogen_model", "", u["username"]),
                             "audio_voice": get_setting("audiogen_voice", "", u["username"]),
                             "audio_base": get_setting("audiogen_base", "", u["username"]),
                             "services": {m: [{"id": k, "title": v[0], "models": list(v[-1]), "ready": bool(_service_key(u["username"], k, v[0])[0]),
                                               "voices": {n: _say_voices(n) for n in v[-1]} if m == "audiogen" else {}} for k, v in _f17_services(m).items()]
                                          for m in ("imagegen", "audiogen")},
                             "media_key_set": bool(get_setting("model_key_media", "", u["username"])),
                             "media_max_mb": get_setting("mediagen_max_mb", "25", DAEMON_OWNER),
                             "media_max_owner": u["username"] == DAEMON_OWNER},
                # Connector presence for the connection surface -
                # names and booleans only, never values.
                "connectors": {"google": google_connection_status(u["username"]),
                              "microsoft": ms_connection_status(u["username"]),
                              "github": github_connection_status(u["username"]),
                              "homeassistant": ha_connection_status(u["username"]),
                              "opnsense": opnsense_connection_status(u["username"]),
                              # Nextcloud joins the presence census (names
                              # and booleans only, same contract as the others)
                              # plus the values the settings card pre-fills - all
                              # the caller's OWN non-secret settings.
                              "nextcloud": {"url_set": bool((get_setting("nc_url", "", u["username"]) or "").strip()),
                                            "user_set": bool((get_setting("nc_user", "", u["username"]) or "").strip()),
                                            "apppw_sealed": _vault_peek_exists(u["username"], NC_APPPW_NAME)},
                              "oauth_redirect_uri": _google_redirect_uri(),
                              "config": {"nc_url": get_setting("nc_url", "", u["username"]) or "",
                                         "nc_user": get_setting("nc_user", "", u["username"]) or "",
                                         "ha_url": get_setting("ha_url", "", u["username"]) or "",
                                         "opnsense_url": get_setting("opnsense_url", "", u["username"]) or "",
                                         "opnsense_key": get_setting("opnsense_key", "", u["username"]) or "",
                                         "google_client_id": get_setting("google_client_id", "", u["username"]) or "",
                                         "ms_client_id": get_setting("ms_client_id", "", u["username"]) or ""}},
                "logs": _logs_status_dict(u["username"]),
                "context_budget": ctx_budget(u["username"]),
                # est. size of what the prompt actually ships (seed +
                # memory + custom instructions) — the budget warning compares
                # against this; F3's prompt counter reuses the same number.
                "est_prompt_tokens": _est_prompt_tokens(u["username"]),
                "search_provider": sp,
                "search_n": get_setting("search_n", SEARCH_N_DEFAULT, u["username"]) or SEARCH_N_DEFAULT,
                "search_key_set": bool(get_setting("search_key_" + sp, None, u["username"]) or ""),
                "search_custom": get_setting("search_custom", "", u["username"]) or "",
                "version": VERSION,
                "build_series": BUILD_SERIES,
                "build_name": BUILD_NAME,
                "build_sha": DAEMON_BUILD_SHA,
            })
        elif path == "/api/users":
            # Active user list for the role surface. a/o, and
            # row-filtered: owner sees all; admin sees users
            # + the owner row + self - no cross-admin visibility.
            # Suspended rows stay LISTED (with their status) so
            # the owner can see and RESTORE broken accounts; the role endpoint
            # already refuses to edit non-active rows.
            u = self._auth_user()
            if not u or u["role"] not in ("admin", "owner") or u["status"] != "active":
                self._json(403, {"error": "admin only"})
                return
            with _reg_db() as db:
                rows = db.execute("SELECT id, username, display_name, agent_name, slug, role, status, created_at FROM users WHERE status IN ('active','suspended') ORDER BY created_at").fetchall()
            if u["role"] != "owner":
                rows = [r for r in rows if r["role"] in ("user", "owner") or r["id"] == u["id"]]
            # Share principals are infrastructure, not residents -
            # they never appear in any human user list.
            rows = [r for r in rows if r["role"] != "guest"]
            with _reg_db() as db:
                second = {x[0].lower() for x in db.execute("SELECT username FROM second_step WHERE enabled=1 UNION SELECT username FROM passkeys")}
            self._json(200, [dict(r, **({"second_step": True} if u["role"] == "owner" and r["username"].lower() in second else {})) for r in rows])
        elif path == "/api/tls":
            # Connection/TLS status. Owner-only (Q3 family: transport
            # config and cert paths are the owner's machine-level business).
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            if u["role"] != "owner":
                self._json(403, {"error": "owner only"})
                return
            self._json(200, _tls_status())
        elif path == "/api/tls/ca.crt":
            # The local CA public half, for devices that must trust it.
            # Any active account may download: a CA certificate is a public
            # artifact (the private half never leaves state/tls/). Anon refused.
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            _r4p = str(TLS_DIR / "ca.crt")
            if not os.path.exists(_r4p):
                self._json(404, {"error": "no local CA yet - generate one in Settings > Connection & TLS"})
                return
            with open(_r4p, "rb") as _r4f:
                _r4b = _r4f.read()
            self.send_response(200)
            self.send_header("Content-Type", "application/x-x509-ca-cert")
            self.send_header("Content-Length", str(len(_r4b)))
            self.send_header("Content-Disposition", 'attachment; filename="cairn-local-ca.crt"')  # static name
            self.end_headers()
            self.wfile.write(_r4b)
        elif path in ("/api/tls/app", "/api/tls/app.crt"):
            # The certificate that the NOIR app pins. Every visitor of an HTTPS
            # socket receives it in the handshake, so it is no secret.
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            # An account's own prefix exists only after sign-in, so the app's address must not contain it.
            own = "/" + str(u["slug"] or "") + "/"
            drop = own if own != "/" + (_instance_principal() or "") + "/" \
                and _p1i_clean_path(self.path).startswith(own) else ""
            if path == "/api/tls/app" and not TLS_SERVED:
                # The proxy holds the certificate, so there is none to show here.
                self._json(200, {"ready": _mobile_sync_proxy_allowed(u["username"]), "problem": None, "fingerprint": None,
                                 "proxy": True, "everyone": _mobile_sync_proxy_for_all(), "drop": drop})
                return
            cert, problem = _tls_app_cert()
            if path == "/api/tls/app":
                self._json(200, {"ready": problem is None, "problem": problem,
                                 "fingerprint": _tls_fingerprint(cert) if cert else None, "drop": drop})
                return
            if problem:
                self._json(409, {"error": problem})
                return
            data = cert.encode("ascii")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", 'attachment; filename="noir-app.crt"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
        elif path == "/api/setup/tiers":
            # Tier walkthrough catalog for the wizard's Personality step.
            # READ-ONLY: writes go through the EXISTING owner endpoints, so this adds
            # no new write surface. Owner-only because previews carry Tier-0/1 text,
            # which is owner-invisible-to-others by Q1. Stays available after setup
            # (harmless: owner-scoped reads of the owner's own files).
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            if u["role"] != "owner":
                self._json(403, {"error": "owner only"})
                return
            _t0 = ""
            try:
                if TIER0_PATH.exists():
                    _t0 = TIER0_PATH.read_text()
            except Exception:
                _t0 = ""
            _t1 = ""
            try:
                if SYSTEM_PROMPT_PATH.exists():
                    _t1 = SYSTEM_PROMPT_PATH.read_text()
            except Exception:
                _t1 = ""
            # same substitution the wire projection makes: preview must
            # show the literal agent name, never the placeholder.
            _an = _registry_agent_name(u["username"]) or u["username"]
            if "Your name is your agent_name." in _t1:
                _t1 = _t1.replace("Your name is your agent_name.", "Your name is " + _an + ".")
            self._json(200, {"agent_name": _an, "tiers": [
                {"key": "tier0", "title": "Basic rules",
                 "blurb": "Rules for every answer on this server, for everybody who uses it. Most people leave this empty. Write no secrets here: your agent reads the text in every chat, and somebody can ask it what it says.",
                 "default": _t0, "cap": 65536},
                {"key": "tier1", "title": "Who your agent is",
                 "blurb": "The character of your agent. Its name is in there already.",
                 "default": _t1, "cap": 65536},
                {"key": "tier2", "title": "How it should work with you",
                 "blurb": "For example how long answers should be, or what matters to you. It gives your agent no new permissions. Guests of a shared chat can ask for it, so write no secrets here.",
                 "default": (get_setting("custom_instructions", "", u["username"]) or ""), "cap": 32768},
                {"key": "tier3", "title": "Memory",
                 "blurb": "Nothing to write. Your agent remembers things from your chats. You can read and change them in Settings.",
                 "writable": False},
            ]})
        elif path == "/api/tier0":
            # Constitution reader. OWNER ONLY. optional
            # ?scope=personal reads the owner's OWN tier0; default scope
            # reads the instance (global) constitution. Authenticated
            # non-owner = 403 either way (everyone may know Tier 0 exists,
            # only the owner may ever read its text).
            u = self._auth_user()
            if not u or u["status"] != "active":
                self._json(401, {"error": "authentication required"})
                return
            if u["role"] != "owner":
                self._json(403, {"error": "owner only"})
                return
            _scope = dict(_nc_up.parse_qsl(_nc_up.urlsplit(self.path).query)).get("scope", "global")  # house query pattern (no self._query exists)
            _tpath = _tier0_write_target(u["username"], _scope) if _scope == "personal" else TIER0_PATH
            if _tpath is None:
                self._json(400, {"error": "bad scope"})
                return
            _t0 = ""
            try:
                if _tpath.exists():
                    _t0 = _tpath.read_text()
            except Exception:
                _t0 = ""
            _ppristine = _tpath.with_name(_tpath.name + ".pristine")
            self._json(200, {"text": _t0, "exists": bool(_t0), "chars": len(_t0),
                             "scope": "personal" if _tpath != TIER0_PATH else "global",
                             "personal_exists": (IDENTITY / (TIER0_PERSONAL_FMT % DAEMON_OWNER)).exists(),
                             "pristine_exists": _ppristine.exists()})
        elif path == "/api/system_prompt":
            # System prompt editor surface. a/o role AND instance
            # ownership: on the owner instance only the owner.
            u = self._auth_user()
            if not u or u["role"] not in ("admin", "owner") or u["status"] != "active":
                self._json(403, {"error": "admin only"})
                return
            # Scope FIRST, instance gate SECOND - and the gate guards
            # only the GLOBAL base. A Tier-1 copy is the actor's own file
            # (admins own their copy; the owner's Tier 1 IS the global
            # base), so _instance_access - which fails closed for admins
            # on unset/owner principals - must not shadow the copy path.
            # Owner behavior is unchanged: owners always pass the gate.
            _scope = "global"
            _scope_user = None
            _as = None
            _qs = (self.path.split("?", 1)[1] if "?" in self.path else "")
            for _qq in _qs.split("&"):
                if _qq.startswith("as="):
                    _as = _qq[3:][:40]
            if _as and u["role"] == "owner" and _as != DAEMON_OWNER:
                _scope, _scope_user = "copy", _as
            elif u["role"] != "owner":
                _scope, _scope_user = "copy", u["username"]
            if _scope == "global" and not _instance_access(u, _instance_principal()):
                self._json(403, {"error": "forbidden - not your instance (the owner's instance is owner-only)"})
                return
            _tf = _tier1_file(_scope_user) if _scope == "copy" else SYSTEM_PROMPT_PATH
            _pf = _tier1_pristine_file(_scope_user) if _scope == "copy" else SYSTEM_PROMPT_PRISTINE
            text = _tf.read_text() if (_tf and _tf.exists()) else ""
            pristine_chars = None
            if _pf is not None and _pf.exists():
                pristine_chars = len(_pf.read_text())
            self._json(200, {
                "text": text,
                "chars": len(text),
                "est_tokens": len(text) // 4,
                "effective_est_tokens": _est_prompt_tokens(u["username"]),
                "context_budget": ctx_budget(u["username"], _model_of_chat(u["username"], None)),
                "pristine": {"exists": (_pf is not None and _pf.exists()), "chars": pristine_chars},
                "history": _sp_history_list(_sp_hist_bucket(_scope, _scope_user)),  # Own bucket only
                "scope": _scope, "scope_user": _scope_user,
                "tier0": {"exists": TIER0_PATH.exists(),
                          "chars": (len(TIER0_PATH.read_text()) if TIER0_PATH.exists() else 0)},
            })
        elif path == "/api/models":
            # Tail: list the provider's model ids with the user's saved
            # key (GET {base}/models). The UI keeps a paste fallback.
            # Providers like Featherless list ~22k
            # ids. The full list is cached server-side (TTL below); ?q=
            # searches ALL of it (bounded answer), ?provider= switches which
            # configured provider is searched. No q keeps the old first-page
            # contract and the 503/502 shapes exactly.
            u = self._need_user()
            if not u:
                return
            _bq = dict(_nc_up.parse_qsl(_nc_up.urlsplit(self.path).query))  # house query pattern
            _mq = (_bq.get("q") or "").strip().lower()[:_MODEL_Q_MAX]
            _mp = (_bq.get("provider") or "").strip().lower()[:32]
            names, merr, stale = _model_catalog(u["username"], _mp)
            if names is None:
                if merr.startswith("upstream HTTP") or merr.startswith("could not list"):
                    self._json(502, {"error": merr, "models": []})
                else:
                    self._json(503, {"error": merr, "models": []})
                return
            hits = _model_qfilter(names, _mq, _MODEL_SEARCH_CAP if _mq else _MODEL_PAGE)
            out = {"models": hits, "total": len(names)}
            if _mq:
                out["matched"] = len(hits)
            if stale:
                out["stale"] = True
            self._json(200, out)
        elif path == "/api/vault":
            self._handle_vault_get()
        elif path == "/api/backup/download":
            _f22_api_download(self)
        elif path == "/api/backup/auto":
            _f22_api_auto(self)
        elif path == "/api/links":
            _links_api(self)
        elif path == "/api/vaultwarden":
            _vw_api(self)
        elif path == "/api/connections" or path.startswith("/api/connections/"):
            _cx_api(self, path[17:])
        elif path == "/api/backup/auto/file":
            _f22_api_auto_file(self)
        elif path == "/api/sandbox":
            _box_page(self)
        elif path == "/api/phone-backups" or path.startswith("/api/phone-backups/"):
            _pb_page(self, path[18:].lstrip("/"), False)
        elif path == "/api/push":
            _push_api(self)
        elif path == "/api/cmd-approvals":
            # The owner's credential-approval inbox (Settings card).
            # NOT /api/approvals - that is the SEC1 signup queue, different door.
            ua = self._auth_user()
            if not ua:
                self._json(401, {"error": "authentication required"})
                return
            if ua["status"] != "active" or ua["role"] == "guest":
                self._json(403, {"error": "not for this account"})
                return
            # The Android app passes the IDs it already shows and waits here for a change,
            # so it learns of a request at once without asking every few seconds.
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            known = set((query.get("known") or [""])[0].split(",")) - {""}
            try:
                wait = min(max(int((query.get("wait") or ["0"])[0]), 0), _APPROVAL_WAIT_MAX)
            except ValueError:
                wait = 0
            until = time.monotonic() + wait
            waited = False
            while True:
                _ap = _pending_approvals(ua)
                if {a["id"] for a in _ap} != known or time.monotonic() >= until:
                    break
                waited = True
                time.sleep(0.5)
            if waited:   # the session may have ended or changed role meanwhile
                ua = self._auth_user()
                if not ua:
                    self._json(401, {"error": "authentication required"})
                    return
                _ap = _pending_approvals(ua)
            self._json(200, {"approvals": _ap, "allow_all": _commands_allowed(ua["username"]),
                             "can_allow_all": SHELL_APPROVAL != "always" and ua["role"] in ("owner", "admin")})
        elif path == "/api/tasks":
            _f18_api_get(self)
        elif path == "/api/loops":
            _u44_api_get(self)
        elif path == "/api/memory":
            u = self._need_user()
            if not u:
                return
            # Every principal lists
            # THEIR OWN memory namespace. Listing was owner-gated only because
            # memory was ONE global pool; with per-principal directories every
            # account has its own and there is no route to anyone else's.
            files = []
            md = _user_memory_dir(u["username"])
            if md is not None and md.exists():
                for f in sorted(md.glob("*.md")):
                    files.append({"name": f.name, "size": f.stat().st_size})
            self._json(200, files)
        elif path.startswith("/api/memory/"):
            u = self._need_user()
            if not u:
                return
            # Read YOUR OWN namespace only (foreign names 404 through
            # _memory_file_path scoping - no existence oracle).
            fname = urllib.parse.unquote(path[len("/api/memory/"):])
            # Basename-only validation. The old join accepted ../
            # shapes - this route serves memory files, not the filesystem.
            fpath = _memory_file_path(fname, u["username"])
            if fpath is not None and fpath.exists():
                self._json(200, {"name": fname, "content": fpath.read_text()})
            else:
                self._json(404, {"error": "not found"})
        elif path == "/api/skills":
            # List MY skills + which are selected. No share gate needed:
            # the namespace helper scopes everything to the caller.
            u = self._need_user()
            if not u:
                return
            code, payload = _u47_list_core(u)
            self._json(code, payload)
        elif path.startswith("/api/skills/"):
            u = self._need_user()
            if not u:
                return
            fname = urllib.parse.unquote(path[len("/api/skills/"):])
            code, payload = _u47_read_core(u, fname)
            self._json(code, payload)
        elif path == "/manifest.webmanifest":
            # PWA identity is per-base - an installed /alice/ clone must
            # not collide with the same box's /bob/ one.
            # the installed app carries the registry
            # agent name; an anonymous fetch keeps the product name. Parse/re-dump
            # so the name can never break the JSON.
            _mu = self._auth_user()
            _mn = ''
            try:
                if _mu:
                    _mn = _mu["agent_name"] or ''
            except (IndexError, KeyError, TypeError):
                _mn = ''
            _mmap = json.loads(MANIFEST_WEB.replace("/noir/", self._ui_base))
            if _mn:
                _mmap["name"] = _mn
                _mmap["short_name"] = _mn
                _mmap["description"] = "Your own AI: chats, memory and tools on your server."
            self._raw(200, json.dumps(_mmap), "application/manifest+json")
        elif path == "/sw.js":
            self._raw(200, SERVICE_WORKER, "application/javascript")
        elif path == "/api/export/all":
            self._handle_export_all()
        elif path.startswith("/api/attachments/"):
            u = self._need_user()
            if not u:
                return
            self._handle_attachment_get(urllib.parse.unquote(path[len("/api/attachments/"):]), u["username"])
        elif path.startswith("/api/conversations/") and "/export" in path:
            u = self._need_user()
            if not u:
                return
            self._handle_export(self.path, u["username"])   # the query holds the format
        else:
            self._json(404, {"error": "not found"})
