# Vaultwarden and Bitwarden. A part of NOIR: noir.py says how the parts belong together.

# --- Vaultwarden and Bitwarden ------------------------------------------------
# Entries that somebody shares with an account made for NOIR. The official command-line tool "bw" logs in
# and decrypts, because newer accounts use a newer encryption. NOIR only ever reads. The tool keeps its
# API key readable in its folder, so that folder is in memory only. The key that opens the entries stays in
# this process and is forgotten after a while. What the AI gets are names; a value goes the way of vault_use.
_VW_KEY = "vaultwarden"            # address, and the id of this "device" so that a restart is not a new one
_VW_LOGIN = "vaultwarden-login"    # vault entry; no tool can use it
_VW_PREFIX = "vaultwarden:"
_VW_IDLE = 600
_VW_SESSIONS = {}                  # account -> _VwSession
_VW_LOCK = _g_thr.Lock()
_VW_DIR = re.compile(r"noir-vw-(\d+)-")


def _vw_tool():
    return os.environ.get("NOIR_BW") or _cs_sh.which("bw")


def _vw_problem(err):
    """What went wrong, in words. The tool prints no secrets; still, only its first line gets out."""
    for pattern, text in (
            (r"rate limit|too many", "Vaultwarden refuses logins for a moment because there were too many. Try again in a minute."),
            (r"client_id or client_secret|invalid.client|incorrect.*client", "The client_id or client_secret is wrong."),
            (r"decryption operation failed|invalid master password", "The master password is wrong."),
            (r"certificate|self.signed|CERT_", "The certificate of that address is not trusted by this server. See the help, Vaultwarden."),
            (r"ECONNREFUSED|ENOTFOUND|ETIMEDOUT|EAI_AGAIN|EHOSTUNREACH|ENETUNREACH|ECONNRESET", "That address cannot be reached from this server."),
            (r"Unable to fetch ServerConfig", "There is no Vaultwarden at that address.")):
        if re.search(pattern, err, re.I):
            return text
    lines = [line.strip() for line in err.splitlines() if line.strip()]
    return "The bw tool said: " + (lines[0][:200] if lines else "nothing")


def _vw_run(address, folder, args, timeout=60, **extra):
    """(exit code, output, errors) of the bw tool."""
    tool = _vw_tool()
    if not tool:
        raise RuntimeError("The Bitwarden command-line tool (bw) is not installed on this server. INSTALL.md, part 8d, has the command.")
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "LD_LIBRARY_PATH", "NODE_EXTRA_CA_CERTS")}
    if not _nc_ur.proxy_bypass_environment(_nc_up.urlsplit(address).hostname or ""):     # the tool does not know no_proxy
        env.update((k, v) for k, v in os.environ.items() if k.lower() in ("https_proxy", "http_proxy"))
    # The tool brings its own list of certificate authorities. An own one that the system trusts should count too.
    if "NODE_EXTRA_CA_CERTS" not in env and os.path.isfile("/etc/ssl/certs/ca-certificates.crt"):
        env["NODE_EXTRA_CA_CERTS"] = "/etc/ssl/certs/ca-certificates.crt"
    env.update(extra, HOME=folder, BITWARDENCLI_APPDATA_DIR=folder, BW_NOINTERACTION="true", LANG="C.UTF-8")
    try:
        r = _cs_sp.run([tool] + list(args), env=env, cwd=folder, stdin=_cs_sp.DEVNULL, capture_output=True, timeout=timeout)
    except _cs_sp.TimeoutExpired:
        raise RuntimeError("The bw tool did not answer in time.")
    except OSError as e:
        raise RuntimeError("The bw tool does not start (%s)." % type(e).__name__)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


class _VwSession:
    """One login. [login] has id, secret and password."""

    def __init__(self, address, app, login):
        self.address, self.app, self.login = address, app, login
        self.lock = _g_thr.RLock()
        self.folder = self.key = self.timer = None
        self.wait, self.why = 0, ""

    def close(self):
        with self.lock:
            self.lock_again()
            if self.folder:
                _cs_sh.rmtree(self.folder, ignore_errors=True)
            self.folder = None

    def lock_again(self):
        with self.lock:
            self.key = None
            if self.timer:
                self.timer.cancel()
            self.timer = None

    def _open(self):
        if not self.key:
            if time.time() < self.wait:      # the server blocks accounts that try too often
                raise RuntimeError(self.why)
            try:
                login = self.login()
                if not self.folder:
                    folder = _cs_tf.mkdtemp(prefix="noir-vw-%d-" % os.getpid(), dir="/dev/shm")
                    try:
                        with open(os.path.join(folder, "data.json"), "w") as f:
                            json.dump({"stateVersion": 87, "global_applicationId_appId": self.app, "global_environment_environment":
                                       {"region": "Self-hosted", "urls": {"base": self.address}}}, f)
                        code, _, err = _vw_run(self.address, folder, ("login", "--apikey"), BW_CLIENTID=login["id"], BW_CLIENTSECRET=login["secret"])
                        if code:
                            raise RuntimeError(_vw_problem(err))
                    except BaseException:
                        _cs_sh.rmtree(folder, ignore_errors=True)
                        raise
                    self.folder = folder
                code, key, err = _vw_run(self.address, self.folder, ("unlock", "--passwordenv", "BW_PASSWORD", "--raw"), BW_PASSWORD=login["password"])
                if code or not key.strip():
                    raise RuntimeError(_vw_problem(err))
                self.key = key.strip()
            except OSError:
                raise RuntimeError("There is no room in memory (/dev/shm) for the login.")
            except RuntimeError as e:
                self.wait, self.why = time.time() + 20, str(e)
                raise
        if self.timer:
            self.timer.cancel()
        self.timer = _g_thr.Timer(_VW_IDLE, self.lock_again)
        self.timer.daemon = True
        self.timer.start()

    def items(self):
        """Everything that this account may see, freshly fetched. Holds the values: never hand it on."""
        with self.lock:
            for last in (False, True):
                self._open()
                code, _, err = _vw_run(self.address, self.folder, ("sync",), BW_SESSION=self.key)
                gone = re.search("not logged in|is locked", err, re.I)
                if code and not gone:
                    # Vaultwarden may be what has to be repaired, so what was fetched before still counts.
                    log.warning("  Vaultwarden: no fresh copy (%s)", _vw_problem(err))
                if not gone:
                    code, out, err = _vw_run(self.address, self.folder, ("list", "items"), BW_SESSION=self.key)
                    if not code:
                        try:
                            return [i for i in json.loads(out) if isinstance(i, dict) and str(i.get("name") or "").strip()]
                        except (ValueError, TypeError):
                            raise RuntimeError("The bw tool answered something unexpected.")
                    gone = re.search("not logged in|is locked", err, re.I)
                if last or not gone:
                    raise RuntimeError(_vw_problem(err))
                self.close()


def _vw_config(username):
    try:
        config = json.loads(get_setting(_VW_KEY, "", username) or "{}")
        return config if config.get("address") and config.get("app") else None
    except (ValueError, AttributeError):
        return None


def _vw_session(username, tried=None):
    """The login of this account. [tried]: one that has just worked, to go on with."""
    config = _vw_config(username)
    if not config or not _vault_peek_exists(username, _VW_LOGIN):
        raise RuntimeError("Vaultwarden is not connected (Settings, Passwords & approvals)")

    with sqlite3.connect(DB_PATH) as db:
        made = db.execute("SELECT updated FROM vault WHERE username=? AND name=?", (username, _VW_LOGIN)).fetchone()
    with _VW_LOCK:
        old = _VW_SESSIONS.get(username)
        if tried:
            session = tried
        elif old and (old.address, old.app, old.made) == (config["address"], config["app"], made):
            return old
        else:
            session = _VwSession(config["address"], config["app"], None)

        def login():
            box = []
            vault_use(username, _VW_LOGIN, lambda text: box.append(json.loads(text)))
            return box[0]
        if old:
            old.close()
        session.login, session.made = login, made
        _VW_SESSIONS[username] = session
        return session


def _vw_names(items):
    """[(the name to use, entry)]. Where two have the same name, the user name tells them apart."""
    count = {}
    for item in items:
        name = item["name"].strip()
        count[name] = count.get(name, 0) + 1
    result = []
    for item in sorted(items, key=lambda i: i["name"].strip().lower()):
        name = item["name"].strip()
        user = str((item.get("login") or {}).get("username") or "")
        result.append(("%s (%s)" % (name, user) if count[name] > 1 and user else name, item))
    return result


def _vw_value(items, wanted):
    """The value for "NAME" or "NAME#FIELD"."""
    names = _vw_names(items)
    hits, field = [i for n, i in names if n == wanted.strip()], ""
    if not hits and "#" in wanted:
        base, field = (part.strip() for part in wanted.rsplit("#", 1))
        hits = [i for n, i in names if n == base]
    if not hits:
        raise RuntimeError("there is no such entry in Vaultwarden. vault_list shows the names")
    if len(hits) > 1:
        raise RuntimeError("several entries in Vaultwarden have this name. The user has to rename one")
    item = hits[0]
    if item.get("reprompt"):
        raise RuntimeError("this entry asks for the master password each time, so it is only for people")
    own = [f for f in item.get("fields") or [] if isinstance(f, dict) and f.get("name") == field and f.get("type") in (0, 1)]
    login, kind = item.get("login") or {}, item.get("type")
    if field.lower() in ("totp", "otp", "code"):
        raise RuntimeError("NOIR does not use one-time codes from Vaultwarden. Ask the user for the code")
    if own:
        value = own[0].get("value")
    elif field.lower() == "notes" or not field and kind == 2:
        value = item.get("notes")
    elif field.lower() == "password" or not field and kind == 1:
        value = login.get("password")
    elif field.lower() == "username":
        raise RuntimeError("the user name is no secret: vault_list shows it, so write it into the command")
    elif not field and kind == 5:
        value = (item.get("sshKey") or {}).get("privateKey")
    else:
        raise RuntimeError("this entry has no such field" if field else "say which field, as in NAME#FIELD")
    if not isinstance(value, str) or not value:
        raise RuntimeError("this is empty, or it was shared with hidden passwords")
    return value


def _vw_use(username, wanted, use_fn):
    """vault_use for an entry in Vaultwarden, with the same leak guard."""
    try:
        value = _vw_value(_vw_session(username).items(), wanted)
    except RuntimeError as e:
        raise RuntimeError("%s%s: %s" % (_VW_PREFIX, wanted, e))
    result = use_fn(value)
    if isinstance(result, str) and value in result:
        raise RuntimeError("refused: use_fn result contained the vault secret (leak-guard)")
    return result


def _vw_shown(username):
    """What anybody may know: names, user names, addresses, names of own fields. No values, no notes."""
    kinds = {1: "login", 2: "note", 3: "card", 4: "identity", 5: "SSH key"}
    shown = []
    for name, item in _vw_names(_vw_session(username).items()):
        login = item.get("login") or {}
        shown.append({
            "name": name[:200], "kind": kinds.get(item.get("type"), "entry"), "user": str(login.get("username") or "")[:200],
            "address": str(next((u.get("uri") for u in login.get("uris") or [] if isinstance(u, dict) and u.get("uri")), ""))[:200],
            "fields": [str(f["name"])[:80] for f in item.get("fields") or [] if isinstance(f, dict) and f.get("name") and f.get("type") in (0, 1)][:20],
            "people_only": bool(item.get("reprompt"))})
    return shown


def _vw_lines(username):
    """For vault_list."""
    if not _vw_config(username):
        return []
    try:
        shown = _vw_shown(username)
    except RuntimeError as e:
        return ["Vaultwarden: " + str(e)]
    lines = ["From Vaultwarden (use the quoted name in the same places; #FIELD at its end takes another field):"]
    for s in shown[:300]:
        if s["people_only"]:
            continue
        lines.append("  %r [%s]%s%s%s" % (_VW_PREFIX + s["name"], s["kind"], " user name %r" % s["user"] if s["user"] else "",
                                          " for %s" % s["address"] if s["address"] else "",
                                          " fields: " + ", ".join("%r" % f for f in s["fields"]) if s["fields"] else ""))
    return lines if len(lines) > 1 else ["Vaultwarden: nothing is shared with NOIR yet."]


def _vw_clean():
    """At the start: folders of a NOIR that ended without tidying up."""
    try:
        names = os.listdir("/dev/shm")
    except OSError:
        return
    for name in names:
        hit = _VW_DIR.match(name)
        path = os.path.join("/dev/shm", name)
        try:
            if hit and os.lstat(path).st_uid == os.getuid() and (int(hit[1]) == os.getpid() or not os.path.exists("/proc/" + hit[1])):
                _cs_sh.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def _vw_address(text):
    text = str(text or "").strip().rstrip("/")
    try:
        parts = _nc_up.urlsplit(text if "://" in text else "https://" + text)
        near = parts.hostname in ("localhost", "127.0.0.1", "::1")
        if parts.hostname and not parts.username and not parts.query and not parts.fragment and (parts.scheme == "https" or parts.scheme == "http" and near):
            parts.port
            return parts.geturl()
    except ValueError:
        pass
    raise RuntimeError("The address has to look like https://vault.example.com")


def _vw_api(h, body=None):
    """GET and POST /api/vaultwarden. Only for the owner, like the tools that use secrets."""
    u = h._auth_user()
    if not u or u["status"] != "active" or u["role"] != "owner":
        h._json(403 if u else 401, {"error": "only for the owner"})
        return
    name, reply = u["username"], {}
    try:
        action = (body or {}).get("action")
        if action == "connect":
            old, address = _vw_config(name), _vw_address(body.get("address"))
            login = {k: str(body.get(k) or "") for k in ("id", "secret", "password")}
            login["id"], login["secret"] = login["id"].strip(), login["secret"].strip()
            if not all(login.values()):
                raise RuntimeError("client_id, client_secret and the master password are needed.")
            if not re.fullmatch(r"user\.[0-9a-fA-F-]{36}", login["id"]):
                raise RuntimeError("The client_id starts with user. and comes from Settings, Security, Keys, View API key.")
            app = old["app"] if old and old["address"] == address else str(uuid.uuid4())
            trial = _VwSession(address, app, lambda: login)
            try:
                trial.items()                       # nothing is saved that does not work
                _vault_seal(name, _VW_LOGIN, "secret", json.dumps(login))
                set_setting(_VW_KEY, json.dumps({"address": address, "app": app}), name)
                _vw_session(name, trial)
            except BaseException:
                trial.close()
                raise
            log_event(name, "vaultwarden.connected")
        elif action == "disconnect":
            with _VW_LOCK:
                session = _VW_SESSIONS.pop(name, None)
            if session:
                session.close()
            with sqlite3.connect(DB_PATH) as db:
                db.execute("DELETE FROM vault WHERE username=? AND name=?", (name, _VW_LOGIN))
                db.commit()
            set_setting(_VW_KEY, "", name)
            log_event(name, "vaultwarden.disconnected")
        elif body is not None and action != "look":
            raise RuntimeError("unknown action")
        config = _vw_config(name)
        reply = {"tool": bool(_vw_tool()), "connected": bool(config and _vault_peek_exists(name, _VW_LOGIN)), "address": (config or {}).get("address", "")}
        if reply["connected"] and action in ("connect", "look"):
            reply["entries"] = _vw_shown(name)
    except RuntimeError as e:
        h._json(400, {"error": str(e)})
        return
    h._json(200, reply)


# P1I-BEGIN  (Round-9 audit slice P1-I: S01-gate S03 S04 S05 S08 S09 S14 S15 S17 S21 + B02 B03 B04 B05 B08 B11; S20 ships its file-mode hardening ONLY - settings vault-seal DEFERRED, see CHANGES-P1I.md)
