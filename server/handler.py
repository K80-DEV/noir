# The web server. A part of NOIR: noir.py says how the parts belong together.

_PAGE_SCRIPTS = collections.OrderedDict()      # page -> its part of the policy
_PAGE_SCRIPTS_LOCK = Lock()


def _page_scripts(page):
    """The scripts and buttons that a page was built with, as hashes for the Content-Security-Policy."""
    key = hashlib.sha256(page.encode()).digest()
    with _PAGE_SCRIPTS_LOCK:
        if key in _PAGE_SCRIPTS:
            _PAGE_SCRIPTS.move_to_end(key)
            return _PAGE_SCRIPTS[key]
    scripts = re.findall(r"<script(?![^>]*\ssrc=)[^>]*>(.*?)</script>", page, re.S | re.I)
    buttons = [html_mod.unescape(x[1]) for x in re.findall(r"""[\s"']on[a-z]{3,20}=(["'])(.*?)\1""", page)]
    found = sorted({"'sha256-%s'" % base64.b64encode(hashlib.sha256(x.encode()).digest()).decode() for x in scripts + buttons})
    out = "".join(" " + x for x in (["'unsafe-hashes'"] if buttons else []) + found)
    with _PAGE_SCRIPTS_LOCK:
        _PAGE_SCRIPTS[key] = out
        while len(_PAGE_SCRIPTS) > 64:
            _PAGE_SCRIPTS.popitem(last=False)
    return out


class MaraHandler(_GetRoutes, _PostRoutes, _ChatRoutes, BaseHTTPRequestHandler):
    _ui_base = "/"  # Per-request UI base; _clean_route owns it
    timeout = HEADER_TIMEOUT_S  # Header deadline. The P1
                                # 300s guard (worst legitimate single socket
                                # wait: the provider read; SSE heartbeats
                                # every 20s) now starts only ONCE a full
                                # request line + headers exist, and the
                                # header deadline re-arms on every request.
                                # Side effect by design: an idle keep-alive
                                # connection dies after 15s, not 300 -
                                # browsers reconnect transparently.
    def handle_one_request(self):
        # Re-arm the header deadline before EVERY request line, so a
        # client that sent one good request cannot dribble the next headers
        # under the extended working timeout of a keep-alive connection.
        try:
            self.connection.settimeout(HEADER_TIMEOUT_S)
        except (OSError, ValueError):
            pass
        _deadline_arm(self.connection, HEADER_TIMEOUT_S)   # Wall clock, not idle
        try:
            BaseHTTPRequestHandler.handle_one_request(self)
        finally:
            _deadline_disarm(self.connection)
    def parse_request(self):
        _tb9_ok = BaseHTTPRequestHandler.parse_request(self)
        _deadline_disarm(self.connection)  # Headers complete - header wall done
        if _tb9_ok:
            # Headers are in - real work now, back to the P1
            # 300s ceiling (provider reads, SSE waits, body transfers).
            try:
                self.connection.settimeout(300)
            except (OSError, ValueError):
                pass
        return _tb9_ok
    def log_message(self, fmt, *args):
        # (honesty-page reconciliation): request lines can carry
        # one-time credentials (?code=, oauth ?state=). Scrub values of
        # credential-shaped query params before the log ever sees them.
        _lm = fmt % args
        _lm = re.sub(r"([?&](?:code|state|token|access_token|secret|password)=)[^&\s]*",
                     r"\1[scrubbed]", _lm)
        log.info("%s %s", self.client_address[0], _lm)

    def _cookie_secure(self):
        # Secure belongs to what the browser sees: our own TLS socket, or
        # https at the front (X-Forwarded-Proto). Plain http on a LAN is a real
        # community setup - constant-Secure cookies are silently dropped there
        # and login dies without one readable console error.
        if TLS_SERVED:
            return True
        try:
            xf = (self.headers.get("X-Forwarded-Proto") or "").split(",")[0].strip().lower()
        except Exception:
            xf = ""
        return xf == "https"
    def _json(self, code, obj, cookie=None):
        body = json.dumps(obj).encode()
        if getattr(self, "_ha_write", False) and code < 400:
            _ha_confirm()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for one in [cookie] if isinstance(cookie, str) else cookie or []:
            self.send_header("Set-Cookie", one)
        self.end_headers()
        self.wfile.write(body)

    _ui_base_ok = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
    def _clean_route(self):
        """THE prefix choke point. Accepted prefixes: the
        instance's own slug (/etc/cairn/instance.conf, local truth) or the
        authenticated session's OWN registry slug. Never a header, never a
        guess - foreign/unknown prefixes stay unstripped and 404 on the
        router on purpose (negative control). No-prefix routes exactly as
        before, so direct access and prefix-stripping proxies keep working.
        The <base> value follows local truth only: matched prefix, else the
        session's own slug, else the instance slug, else "/" - every one of
        those is guaranteed servable (own/instance prefixes strip; anything
        also routes unprefixed)."""
        raw = _p1i_clean_path(self.path)
        inst = _instance_principal()
        u = self._auth_user()
        own = str(u["slug"] or "") if u else ""
        if own and not self._ui_base_ok.fullmatch(own):
            own = ""  # malformed legacy row can never reach the base tag
        strip = ""
        if inst and (raw == "/" + inst or raw.startswith("/" + inst + "/")):
            strip = inst
        elif own and (raw == "/" + own or raw.startswith("/" + own + "/")):
            strip = own
        _b = strip or own or inst
        self._ui_base = "/" + _b + "/" if _b else "/"
        # Stash the A6-stripped route; end_headers reads it to put
        # no-store on /api/* responses. self.path is raw on the wire, so
        # end_headers cannot re-derive this itself.
        self._route = raw[len(strip) + 1:] if strip else raw
        return self._route
    def _html(self, code, content):
        # ONE choke point for base injection. Templates keep the
        # historical absolute tokens; they become THIS request's base here.
        # With base "/" every replace below is byte-inert (b always ends in
        # "/"), so unprefixed deployments serve exactly yesterday's bytes.
        b = self._ui_base
        content = (content
                   .replace('<base href="/noir/">', '<base href="' + b + '">')
                   .replace('href="/update/', 'href="' + b + 'update/')
                   .replace('"/update/console"', '"' + b + 'update/console"')
                   .replace("'/update/console'", "'" + b + "update/console'")
                   .replace("'/update/welcome'", "'" + b + "update/welcome'")
                   .replace('href="/help', 'href="' + b + 'help'))
        body = content.encode()
        self._scripts = _page_scripts(content)
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _raw(self, code, content, ctype):
        body = content.encode() if isinstance(content, str) else content
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def version_string(self):
        # Never advertise the interpreter. The stock banner reads
        # "BaseHTTP/0.6 Python/3.x.y" on EVERY response - send_response and
        # the stock 501 for unimplemented methods (HEAD, PUT, ...) both call
        # this one hook. A free stack fingerprint on a public surface; the
        # house standard is neutral bytes. Product name only, no version.
        return "NOIR"

    def end_headers(self):
        # Nosniff everywhere. Uploads are served from this
        # origin; a browser must never GUESS that someone's file is script.
        self._resp_started = True  # Past this point a 500 would be a SECOND response
        self.send_header("X-Content-Type-Options", "nosniff")
        # Frame-deny + CSP + Referrer-Policy on EVERY response. The
        # Settings page is one-click approve / break / install-update - it
        # must never render inside someone else's frame. self.send_header("X-Frame-Options", "DENY")
        # Everything is fenced to this origin, and a page runs only the scripts that it was built with (see
        # _page_scripts): text of a guest, a model or a website that ends up in a page as HTML does nothing.
        # Styles stay free, because the pages set them inline everywhere.
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; script-src 'self'" + getattr(self, "_scripts", "") + "; "
                         "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
                         "media-src 'self' data: blob:; connect-src 'self'; form-action 'self'; "
                         "frame-ancestors 'none'; object-src 'none'; base-uri 'self'")
        self.send_header("Referrer-Policy", "same-origin")
        # /api responses carry live state - never cached. _route is
        # the A6-stripped route (self.path itself is never mutated); before
        # _clean_route runs (door bounce, protocol errors) it is unset and
        # the header is skipped - those responses are never /api/ JSON.
        if getattr(self, "_route", "").startswith("/api/"):
            self.send_header("Cache-Control", "no-store")
        # HSTS only when THIS socket serves TLS (same truth source as
        # _cookie_secure; behind a TLS proxy the front end owns HSTS).
        if TLS_SERVED:
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        BaseHTTPRequestHandler.end_headers(self)
    def _read_body(self, cap=None):
        # (audit: unbounded read + negative Content-Length -> read(-1)
        # = read-to-EOF hang/memory DoS). Strict parse, hard cap. Returns
        # None AFTER sending the error - caller must early-return on None.
        if cap is None:
            cap = BODY_CAP
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
        except ValueError:
            self._json(400, {"error": "bad Content-Length"})
            return None
        if length < 0:
            self._json(400, {"error": "bad Content-Length"})
            return None
        if length > cap:
            self._json(413, {"error": "body too large"})
            return None
        # The body gets a wall-clock budget too.
        _deadline_arm(self.connection, 30.0 + length / 65536.0)
        try:
            return self.rfile.read(length)
        finally:
            _deadline_disarm(self.connection)
    def _json_object_body(self, cap=None, err="invalid JSON body"):
        # The shared JSON-object body reader. Parse
        # failure -> 400 err; valid JSON that is NOT an object -> 400
        # "JSON body must be an object" (the login/cmd-approvals wording
        # reused so clients see ONE contract). Same
        # convention as _read_body: returns the dict, or None AFTER the
        # error was already sent - callers MUST early-return on None.
        raw = self._read_body(cap)
        if raw is None:
            return None
        try:
            body = json.loads(raw)
        except Exception:
            self._json(400, {"error": err})
            return None
        if not isinstance(body, dict):
            self._json(400, {"error": "JSON body must be an object"})
            return None
        return body
    def do_OPTIONS(self):
        # Wildcard CORS is dead. The UI is same-origin; /v1 phone apps
        # are server-side clients (no preflight). Old preflights now fail
        # closed at the browser, which is the honest answer for this daemon.
        self.send_response(204)
        self.end_headers()

    def _auth_user(self):
        m = re.search(r"(?:^|;\s*)cairn-session=([a-z0-9-]+)", self.headers.get("Cookie", ""))  # Anchored - a junk cookie whose VALUE contains cairn-session= no longer wins
        if not m:
            return None
        uname = session_user(m.group(1))
        if not uname:
            return None
        _gu = registry_get_user(uname)
        # The GUEST FENCE - deny by default. A role=guest
        # session reads as anonymous everywhere except the share
        # allowlist; every scoped route below keeps its own owner checks.
        if _gu is not None and (_gu["role"] or "") == "guest":
            if not _share_path_allowed(_p1i_clean_path(self.path).split("?")[0]):
                return None
        return _gu

    def _need_user(self):
        # P3.3 require an authenticated active user, else 401 the request.
        u = self._auth_user()
        if not u or u["status"] != "active":
            self._json(401, {"error": "authentication required"})
            return None
        return u

    def _sess_guest_id(self):
        # THIS request's guest identity, read off its own session
        # row. Legacy share sessions self-heal: mint
        # once, ride the row from then on. Cached per request. The cookie
        # regex is the exact anchored shape from _auth_user.
        if hasattr(self, "_c03_gid"):
            return self._c03_gid
        gid = None
        m = re.search(r"(?:^|;\s*)cairn-session=([a-z0-9-]+)", self.headers.get("Cookie", ""))
        if m:
            htok = _tok_hash(m.group(1))
            with _reg_db() as db:
                row = db.execute("SELECT guest_id FROM sessions WHERE token=?", (htok,)).fetchone()
            if row is not None:
                gid = row[0]
                if gid is None:
                    gid = os.urandom(8).hex()
                    with _reg_db() as db:
                        db.execute("UPDATE sessions SET guest_id=? WHERE token=?", (gid, htok))
        self._c03_gid = gid
        return gid
    def _guest_can_conv(self, username, conv_guest):
        # Consent model: allow_history ON =
        # GROUP ROOM, every guest of the share sees every thread - that is
        # what the box means. OFF (default) = only threads minted during THIS
        # visit. Legacy threads belong to no
        # visit: they surface ONLY in the group room, never guessed at.
        # Fail closed: no guest id, no threads. Ordinary principals: True.
        if not _is_share_principal(username):
            return True
        if _share_history_allowed(username):
            return True
        gid = self._sess_guest_id()
        return gid is not None and conv_guest == gid
    def _guest_can_destroy(self, username, conv_guest):
        # The group room is a shared room, not a demolition
        # derby. History ON grants guests visibility and join across the
        # share's threads; DELETE and STOP stay fenced to the thread's own
        # visit stamp. Legacy threads (guest_id NULL) belong to no visit - no
        # guest destroys them. The sharer/owner acts through their OWN
        # principal (the handlers route owners past the fence via
        # _owns_share_principal), so this predicate never binds them.
        # Fail closed: no session stamp, no destroy.
        if not _is_share_principal(username):
            return True
        gid = self._sess_guest_id()
        return gid is not None and conv_guest is not None and conv_guest == gid
    def _conv_owner(self, conv_id, username):
        # P3.3 True only if the conversation exists and belongs to username.
        # Inside a share principal, per-guest isolation applies too.
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            row = db.execute("SELECT user_id, guest_id FROM conversations WHERE id=?", (conv_id,)).fetchone()
        if not row or row[0] != username:
            return False
        return self._guest_can_conv(username, row[1])

    def _redirect_login(self):
        # By design: logged-out
        # users go to the ORIGIN ROOT front desk - "/login", absolute. Doors are
        # rooms, not desks; the desk has exactly one address. Topology note for
        # operators: the reverse proxy must therefore proxy /login (and the PWA
        # plumbing) at the origin root - this is the documented default install.
        self.send_response(302)
        self.send_header("Location", "/login")
        self.end_headers()

    def _door_guest_ok(self, u, want_slug):
        """B18 opened the share PAGES and the guest login through
        the door fence, but a guest who then logged in was still bounced to
        the owner's login on every API call the guest chat makes (/api/chat,
        /api/conversations/..., /api/me): a guest session's slug is its share
        principal, never the door's slug. Measured: login 200, then 302 on all
        of them - shares could not chat on any slug-tagged door (the Caddy
        shape in INSTALL, and every instance.conf host).
        A guest passes ONLY the door of the account that owns its share.
        _auth_user has already limited guests to the S06 allowlist (it
        returns None for a guest anywhere else), and every route behind this
        keeps its own share gate and user_id scoping. Fails closed."""
        try:
            if not u or (u["role"] or "") != "guest":
                return False
            _sh = share_get_by_principal(u["username"])
            if _sh is None:
                return False
            _ow = registry_get_user(_sh["owner"])
            return bool(_ow is not None and want_slug and (_ow["slug"] or "") == want_slug)
        except Exception:
            return False

    def _v1_matches_owner_door(self, path, slug):
        # These two routes perform their own owner session/bearer check. Only
        # admit them to that check at the daemon owner's configured door.
        if (self.command, path) not in (("GET", "/v1/models"), ("POST", "/v1/chat/completions")):
            return False
        owner = registry_get_user(DAEMON_OWNER)
        return bool(owner and owner["slug"] == slug and owner["role"] == "owner"
                    and owner["status"] == "active")

    def _door_bounce(self):
        # Which door a request came through: the proxy in front of NOIR tags each one with X-Cairn-Slug.
        # Only the owner of the door passes; anyone else, signed in or not, is sent to its sign-in page.
        # The sign-in and sign-up pages and their APIs stay reachable by everyone.
        door = self.headers.get("X-Cairn-Slug")
        p = self._clean_route()  # Exclusions must see the STRIPPED path
        if p in ("/login", "/signup", "/api/login", "/api/signup", "/api/logout") or p.startswith("/api/login/"):
            return False
        # Public doors must survive instance.conf. The
        # old five-route exempt set bounced share pages, the guest share login,
        # public /help, /setup and /static to the owner's login - shares
        # unusable on any multi-instance host. Each of these carries its own
        # fence downstream (S06 share gate, owner-welded /setup, public-by-
        # design help/static), so they stay reachable by everyone; everything
        # else still bounces.
        if (p == "/share" or p.startswith("/share/") or p == "/api/share/login"
                or p == "/setup" or p == "/help" or p.startswith("/help/")
                or p == _MOBILE_SYNC_PATH + "/transport" or p.startswith("/static/")):
            return False
        # Whose instance is this? LOCAL truth (/etc/cairn/instance.conf),
        # never a request header.
        # The header-absence early return that used to
        # sit ABOVE this check was the bypass - a direct (loopback or
        # proxy-misconfigured) request simply carried no slug header and walked
        # past the principal fence with any resident's cookie. Local truth now
        # governs EVERY private route; the header, when present, is only ever
        # corroboration (a disagreeing header is a lie about which door this
        # is and bounces to that door's own login, which cannot serve here).
        _trusted = _instance_principal()
        if _trusted:
            if door and door != _trusted:
                self.send_response(302)
                # The header is attacker-controlled; "/" + raw was a
                # protocol-relative open redirect (header "/host" ->
                # "//host/login"). A value that is not a door slug empties;
                # the empty form must NOT be re-prefixed ("/" + "" + "/login"
                # == "//login" - itself protocol-relative) -> plain "/login".
                _ds = _p1h_pub_slug(door)
                self.send_header("Location", ("/" + _ds + "/login") if _ds else "/login")
                self.end_headers()
                return True
            u = self._auth_user()
            if not (u and (u["slug"] == _trusted or self._door_guest_ok(u, _trusted))):
                if self._v1_matches_owner_door(p, _trusted):
                    return False
                self.send_response(302)
                self.send_header("Location", "/" + _trusted + "/login")
                self.end_headers()
                return True
            return False
        # No local instance truth (single-owner shape - today's NOIR): the
        # header, when present, stays the only available check. Absence is the
        # documented legacy pass for that shape ONLY, and only while no
        # instance.conf exists. Put an instance.conf down and absence is
        # enforced like everything else.
        if not door:
            return False
        u = self._auth_user()
        if not (u and (u["slug"] == door or self._door_guest_ok(u, door))):
            if self._v1_matches_owner_door(p, door):
                return False
            self.send_response(302)
            # Same header-derived redirect, same guard.
            _ds = _p1h_pub_slug(door)
            self.send_header("Location", ("/" + _ds + "/login") if _ds else "/login")
            self.end_headers()
            return True
        return False

    # ───: memory file save / delete (daemon owner only) ────────────────
# creds vault. Entered, encrypted, never returned. ----
    # All queries are WHERE username = session principal; no endpoint accepts
    # a username parameter, so cross-user vault reads are structurally
    # impossible. No plaintext value appears in any response, export, or log.
    def _vault_ready(self):
        # Returns True when vault ops may proceed; replies 503 otherwise.
        # Graceful degradation: chat/memory/etc keep working without the key.
        if not VAULT_CRYPTO_OK:
            self._json(503, {"error": "vault crypto library unavailable"})
            return False
        if _vault_master_key() is None:
            if _vault_lockbox_state().get("key_mismatch"):
                self._json(503, {"error": "This is not the key that your saved passwords were locked with. Put the original key back (Vault key page)"})
            else:
                self._json(503, {"error": "The vault has no key yet. Make one on the Vault key page, or add a key file as INSTALL.md describes"})
            return False
        return True

    def _handle_vault_get(self):
        u = self._need_user()
        if not u:
            return
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            rows = db.execute(
                "SELECT name, vtype, bytes, updated FROM vault WHERE username=? ORDER BY name",
                (u["username"],),
            ).fetchall()
        # Metadata ONLY. There is no code path here that reads 'blob'.
        self._json(200, {
            "crypto": VAULT_CRYPTO_OK,
            "key": _vault_master_key() is not None,
            "entries": [{"name": r[0], "type": r[1], "bytes": r[2], "updated": r[3]} for r in rows],
        })

    def _handle_vault_post(self):
        u = self._need_user()
        if not u:
            return
        if not self._vault_ready():
            return
        raw = self._read_body()
        if raw is None:
            return
        if len(raw) > 262144:
            self._json(413, {"error": "request body too large"})
            return
        try:
            body = json.loads(raw)
        except Exception:
            self._json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(body, dict):
            # List/number bodies crashed here.
            self._json(400, {"error": "JSON body must be an object"})
            return
        name = str(body.get("name") or "").strip()
        if not VAULT_NAME_RE.match(name):
            self._json(400, {"error": "invalid vault entry name (lowercase letters/digits/-/_, must start with a letter or digit, max 64 chars)"})
            return
        vtype = str(body.get("type") or "secret").strip()
        if vtype not in VAULT_TYPES:
            self._json(400, {"error": "invalid type (choose one of: " + ", ".join(VAULT_TYPES) + ")"})
            return
        value = body.get("value")
        if not isinstance(value, str) or not value:
            self._json(400, {"error": "value must be a non-empty string (use the delete endpoint to remove an entry)"})
            return
        vb = value.encode("utf-8")
        if len(vb) > VAULT_VALUE_CAP:
            self._json(400, {"error": "value exceeds vault entry cap of %d bytes" % VAULT_VALUE_CAP})
            return
        blob = vault_encrypt(_vault_master_key(), u["username"], name, vb)
        now = time.time()
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            db.execute(
                "INSERT OR REPLACE INTO vault (username, name, vtype, blob, bytes, updated) VALUES (?,?,?,?,?,?)",
                (u["username"], name, vtype, blob, len(vb), now),
            )
            db.commit()
        # Deliberate: the response carries metadata only. 'value' is never echoed.
        self._json(200, {"ok": True, "name": name, "type": vtype, "bytes": len(vb), "updated": now})

    def _handle_vault_delete(self):
        u = self._need_user()
        if not u:
            return
        raw = self._read_body()
        if raw is None:
            return
        if len(raw) > 4096:
            self._json(413, {"error": "request body too large"})
            return
        try:
            body = json.loads(raw)
        except Exception:
            self._json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(body, dict):
            # List/number bodies crashed here.
            self._json(400, {"error": "JSON body must be an object"})
            return
        name = str(body.get("name") or "").strip()
        if not VAULT_NAME_RE.match(name):
            self._json(400, {"error": "invalid vault entry name"})
            return
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            cur = db.execute("DELETE FROM vault WHERE username=? AND name=?", (u["username"], name))
            db.commit()
            n = cur.rowcount
        self._json(200, {"deleted": n})

    def _handle_skills_post(self):
        # Save / delete / select / deselect skills in MY OWN namespace.
        # Same namespace discipline as memory: the caller-verified
        # principal owns the directory; request text never picks a namespace.
        u = self._need_user()
        if not u:
            return
        try:
            body = self._read_body()
            if body is None:
                return
            body = json.loads(body)
        except Exception:
            self._json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "JSON body must be an object"})
            return
        code, payload = _u47_post_core(u, body)
        self._json(code, payload)
    def _handle_memory_post(self):
        u = self._need_user()
        if not u:
            return
        # Writes land in the CALLER's own
        # namespace - nobody can write, overwrite, or delete another
        # principal's memory through this door.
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
        name = str(body.get("name") or "").strip()
        p = _memory_file_path(name, u["username"])
        if not p:
            self._json(400, {"error": "invalid memory file name (basename only, must end in .md)"})
            return
        if body.get("delete"):
            if not p.exists():
                self._json(404, {"error": "not found"})
                return
            with _MEMORY_LOCK:
                p.unlink()
            reload_identity()
            self._json(200, {"ok": True, "deleted": name})
            return
        if body.get("content") is None:
            self._json(400, {"error": "provide content (or delete: true)"})
            return
        content = str(body["content"])
        size = len(content.encode("utf-8"))
        if size > MEMORY_FILE_CAP:
            self._json(400, {"error": "memory files are capped at %d bytes per file (got %d) - trim and retry" % (MEMORY_FILE_CAP, size)})
            return
        with _MEMORY_LOCK:
            # Enforce the per-principal total ceiling.
            _mtot = _store_total_bytes(p.parent, exclude=p.name) + size
            if _mtot > MEMORY_TOTAL_CAP:
                self._json(413, {"error": "memory store would exceed %d bytes total for this account (%d) - delete or trim other memory files first" % (MEMORY_TOTAL_CAP, _mtot)})
                return
            p.parent.mkdir(parents=True, exist_ok=True)
            p.parent.chmod(0o700)
            p.write_text(content)
            p.chmod(0o600)
        reload_identity()
        resp = {"ok": True, "name": name, "size": size}
        if size > MEMORY_FILE_WARN:
            resp["warning"] = ("file is over 32KB - it ships in the system prompt on every "
                               "request (est %d tokens). Large files leave less room for the "
                               "conversation and push older history into compaction sooner."
                               % (size // 4))
        self._json(200, resp)



