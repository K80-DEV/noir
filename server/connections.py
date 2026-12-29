# The connections, see the folder connectors. A part of NOIR: noir.py says how the parts belong together.

# Connections --------------------------------------------------------------
# What a service can do is in the folder "connectors" next to this file: one JSON file per service,
# engine.py turns actions into requests, net.py sends them. Here is what belongs to the accounts:
# the saved connections, their secrets in the vault, what the user allows, and the questions.
# Everybody has their own; nobody, not even the owner, sees or decides those of others.
_CX_KEY = "connections"   # not in _NOIR_SAFE_SETTINGS: an import cannot allow anything
_CX_MAX = 100
_CX_MINUTES = 15
_CX_SAVING = _p1b_threading.RLock()
_CX_SESSIONS = {}         # (account, connection) -> (what it was made with, login of a service)
_CX_GRANTED = {}          # (account, chat, connection, action) -> until when it needs no question
_CX_LOADED = {}
# These six existed before the catalogue and keep their places: kind for _cst_seal, address, user.
_CX_OLD = {
    "github": (GH_TOKEN_NAME, "", ""), "homeassistant": (HA_TOKEN_NAME, "ha_url", ""),
    "nextcloud": (NC_APPPW_NAME, "nc_url", "nc_user"), "opnsense": (OPN_SECRET_NAME, "opnsense_url", "opnsense_key"),
    "google": (GOOGLE_SECRET_NAME, "", "google_client_id"), "microsoft": ("", "", "ms_client_id")}
_CX_REFRESH = {"google": GOOGLE_REFRESH_NAME, "microsoft": MS_REFRESH_NAME}
_CX_OLD_TOOLS = {
    "github": ("github_repos", "github_notifications", "github_runs"), "homeassistant": ("ha_states", "ha_state"),
    "nextcloud": ("nextcloud_list", "nextcloud_read"), "opnsense": ("opnsense_status", "opnsense_services"),
    "google": ("gmail_search", "gmail_read", "calendar_today", "drive_list"),
    "microsoft": ("outlook_search", "outlook_read", "ms_calendar_today", "onedrive_list")}


# A released file carries the folder "connectors" in this line, because an update brings only one file.
# "--pack-release FILE" fills it. In the source it stays empty, and the folder next to this file counts.
_CX_BUNDLE = ""


def _cx_folder():
    if not _CX_BUNDLE:
        return os.path.join(os.path.dirname(os.path.abspath(__file__)), "connectors")
    data = base64.b64decode(_CX_BUNDLE)
    folder = STATE / ("connectors-" + hashlib.sha256(data).hexdigest()[:16])
    if not folder.is_dir():
        part = Path(tempfile.mkdtemp(prefix=".connectors-", dir=STATE))
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as packed:
                for name in packed.namelist():
                    if not re.fullmatch(r"[A-Za-z0-9_]+\.(json|py)", name):
                        raise RuntimeError("unexpected file in the packed connectors")
                    (part / name).write_bytes(packed.read(name))
            with contextlib.suppress(OSError):   # another thread was faster
                part.rename(folder)
        finally:
            shutil.rmtree(part, ignore_errors=True)
        for old in STATE.glob("connectors-*"):
            if old != folder:
                shutil.rmtree(old, ignore_errors=True)
    return str(folder)


def _one_file():
    """NOIR as one file: the parts instead of their list, and the pages as text inside the code."""
    source = Path(__file__).read_text(encoding="utf-8")
    begin, end = "\n# --- The parts ---\n", "\n# --- End of the parts ---\n"
    if source.count(begin) != 1 or source.count(end) != 1:
        raise SystemExit("this file is packed already; use the source")

    def page(found):
        text = Path(_part_file("web", found[1])).read_bytes().decode("utf-8")
        code = text.replace("\\", "\\\\").replace("\r", "\\r")
        if '"""' in code or code.endswith('"'):
            code = code.replace('"', '\\"')
        code = '"""' + code + '"""'
        if ast.literal_eval(code) != text:
            raise SystemExit("the page %s cannot be packed" % found[1])
        return "_web_text(" + code

    parts = [re.sub(r'\b_web\("([a-z_]+\.html)"', page, Path(_part_file(name + ".py")).read_text(encoding="utf-8"))
             for name in _PARTS]
    return source.split(begin)[0] + "\n" + "\n\n".join(parts) + source.split(end)[1]


def _pack_release(target):
    """Writes NOIR as one file, with the connectors inside. That file is what gets signed and published."""
    source, line = _one_file(), '\n_CX_BUNDLE = ""\n'
    if source.count(line) != 1:
        raise SystemExit("the line for the connectors is missing")
    folder = Path(__file__).resolve().parent / "connectors"
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for path in sorted(folder.iterdir()):
            if path.suffix in (".json", ".py"):   # a fixed date: the same source gives the same file
                z.writestr(zipfile.ZipInfo(path.name, (1980, 1, 1, 0, 0, 0)), path.read_bytes(), zipfile.ZIP_DEFLATED, 9)
    out = source.replace(line, '\n_CX_BUNDLE = "%s"\n' % base64.b64encode(packed.getvalue()).decode()).encode("utf-8")
    Path(target).write_bytes(out)
    print("%s: version %s, %d bytes, sha256 %s" % (target, VERSION, len(out), hashlib.sha256(out).hexdigest()))
    return 0


def _cx():
    """(catalogue, engine, net). RuntimeError if the folder is missing or belongs to another version."""
    if "all" not in _CX_LOADED:
        import importlib.util
        folder = _cx_folder()
        parts = []
        for name in ("engine", "net", "mail", "away"):
            path = os.path.join(folder, name + ".py")
            if not os.path.isfile(path):
                raise RuntimeError("the folder connectors is missing next to %s" % os.path.basename(__file__))
            spec = importlib.util.spec_from_file_location("noir_connectors_" + name, path)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            parts.append(module)
        parts[2].net = parts[3].net = parts[1]
        _CX_LOADED["mail"], _CX_LOADED["away"] = parts[2], parts[3]
        _CX_LOADED["all"] = (parts[0].Catalogue(folder), parts[0], parts[1])
    return _CX_LOADED["all"]


def _cx_mail():
    _cx()
    return _CX_LOADED["mail"]


def _cx_away():
    _cx()
    return _CX_LOADED["away"]


def _cx_saved(username):
    try:
        saved = json.loads(get_setting(_CX_KEY, "", username) or "{}")
        return {k: v for k, v in saved.items() if isinstance(v, dict) and re.fullmatch(r"[a-z0-9]+(_[2-9])?", k)}
    except (ValueError, AttributeError):
        log.warning("the connections of %s cannot be read", username)
        return {}


def _cx_vault_name(cid):
    return _CX_OLD[cid][0] if cid in _CX_OLD else "connect-" + cid.replace("_", "-")


def _cx_signs_in(service):
    """"google" or "microsoft" if the service wants a sign-in there instead of a key, else None."""
    return _cx()[0].services.get(service, {}).get("oauth")


def _cx_refresh_name(cid):
    return _CX_REFRESH.get(cid) or _cx_vault_name(cid) + "-refresh"


def _cx_client(username, cid, kind):
    """The registration to sign in with, if this connection has none of its own: (client ID, secret or None).
    First what the user entered for another connection of the same company, then the one that came with NOIR."""
    for c in _cx_list(username):
        if c["id"] != cid and c["user"] and _cx_signs_in(c["service"]) == kind:
            return c["user"], _google_client_secret(username, c["id"]) if kind == "google" else None
    # Google sends the browser back to the address of this server, so a registration for everybody cannot exist there.
    return ("", None) if kind == "google" else (str(_cx()[0].index.get("sign_in", {}).get(kind, {}).get("id") or ""), None)


def _cx_signed_in(username, cid, scope):
    """After a sign-in: what was allowed, and whose account it is. The account is only for show."""
    _cx_change(username, cid, scope=scope)
    account, _problem = _cx_problem(username, cid)
    _cx_change(username, cid, account=account or "")


def _cx_list(username):
    """The connections of one account, without secrets."""
    catalogue, engine, _net = _cx()
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        sealed = {r[0] for r in db.execute("SELECT name FROM vault WHERE username=?", (username,))}
    saved, out = _cx_saved(username), []
    for cid in list(_CX_OLD) + sorted(set(saved) - set(_CX_OLD)):
        about, service = saved.get(cid, {}), cid.split("_")[0]
        if service not in catalogue.services:
            continue
        what = catalogue.services[service]
        if cid in _CX_OLD:
            _name, address, user = _CX_OLD[cid]
            address = (get_setting(address, "", username) or "").strip().rstrip("/") if address else ""
            user = (get_setting(user, "", username) or "").strip() if user else ""
        else:
            address, user = str(about.get("address") or ""), str(about.get("user") or "")
        secret = _cx_vault_name(cid) in sealed
        ready = _cx_refresh_name(cid) in sealed if what.get("oauth") else all((
            address or not what.get("address"), user or not what.get("user") or "user" in what.get("optional", ()),
            secret or not what.get("secret") or "secret" in what.get("optional", ())))
        if not (ready or secret or address or user or about):
            continue
        enabled = about.get("enabled")
        if enabled is None:   # a tool that was switched off before the catalogue existed
            try:
                off = set(json.loads(get_setting("tools_disabled", "[]", username) or "[]"))
            except (ValueError, TypeError):
                off = set()
            enabled = not off & set(_CX_OLD_TOOLS.get(cid, ()))
        out.append({"id": cid, "service": service, "title": what["title"], "label": str(about.get("label") or ""),
                    "address": address, "user": user, "has_secret": secret, "ready": bool(ready), "enabled": bool(enabled),
                    "permissions": engine.permissions(about.get("permissions")), "account": str(about.get("account") or ""),
                    "certificate": str(about.get("certificate") or ""), "scope": str(about.get("scope") or "")})
    return out


def _cx_get(username, cid):
    return next((c for c in _cx_list(username) if c["id"] == cid), None)


def _cx_change(username, cid, **fields):
    """Saves something about a connection; None as the only value forgets it."""
    with _CX_SAVING:
        saved = _cx_saved(username)
        if fields.get("gone"):
            saved.pop(cid, None)
        else:
            saved[cid] = {**saved.get(cid, {}), **fields}
        set_setting(_CX_KEY, json.dumps(saved, ensure_ascii=False, sort_keys=True), username)
        _CX_SESSIONS.pop((username, cid), None)


def _cx_allowed(username):
    """Connections are for the owner and admins of a server that offers them tools at all."""
    if not username or not TOOLS_ENABLED or TIER_TOOLS.get(TIER, TIER_TOOLS["user"]) is not None or _is_share_principal(username):
        return False
    u = registry_get_user(username)
    return u is not None and (u["status"] or "") == "active" and allow_tools_for(u)


def _cx_active(username):
    try:
        return [c for c in _cx_list(username) if c["ready"] and c["enabled"]] if _cx_allowed(username) else []
    except Exception as e:
        log.warning("connections are not available: %s", e)
        return []


def _cx_tool_names(username):
    return frozenset(c["id"] for c in _cx_active(username))


def _cx_offer(username, names):
    out = []
    for c in _cx_active(username):
        if c["id"] in names:
            catalogue, engine, _net = _cx()
            label = c["label"] or (c["address"] if c["id"] != c["service"] else "")
            out.append(engine.tool(catalogue.service(c["service"]), c["id"], c["permissions"], label))
    return out


def _cx_resolve(c, args, username=None):
    """What the model asks for and whether the user allows it: (call, allow, ask or off)."""
    catalogue, engine, _net = _cx()
    service = catalogue.service(c["service"])
    given = engine.arguments(args.get("args"))
    # Only for this one mail. The words of the sign-off come from the user's own page otherwise.
    wanted = given.pop("signoff", None) if str(args.get("action") or "").endswith(("send", "reply")) else None
    call = engine.resolve(service, args.get("action"), given, args.get("text"))
    if username:
        call = _sn_call(username, c, call, engine, wanted)
    return call, engine.allowed(c["permissions"], call.kind, call.area)


def _cx_gate(name, args, username, conv_id, turn, cancel, send_event, asked=False):
    """None if the call may run, else the answer for the model. What was approved is kept in the arguments."""
    args.pop("_call", None)
    c = _cx_get(username, name)
    if c is None:
        return "Error: this service is not connected any more."
    engine = _cx()[1]
    if str(args.get("action") or "") == "find":
        return None
    try:
        call, mode = _cx_resolve(c, args, username)
    except engine.ConnectorError as e:
        return str(e)
    if mode == "off":
        return engine.refusal(call)
    if mode == "ask" and not asked:
        what = "%s %s" % (call.method, call.path) if call.action == "request" else call.action
        key = (username, conv_id, name, what)
        lasting = call.kind in "rws"
        if not (lasting and _CX_GRANTED.get(key, 0) > time.time()):
            if turn.get("refused"):
                return "Error: not done. The user did not approve an earlier request in this turn. Do not retry."
            title = c["title"] + (" (%s)" % c["label"] if c["label"] else "")
            decision = {}
            problem = _ask_user("connector", "%s\n%s\n%s" % (title, engine.KIND_NAMES[call.kind], call.preview().partition(": ")[2]),
                                username, conv_id, cancel, send_event, decision=decision, service=title, lasting=lasting)
            if problem is not None:
                turn["refused"] = True
                return "Error: not done. %s Do not retry and do not try another way to do the same thing." % problem
            if lasting and decision.get("minutes"):
                now = time.time()
                for k in [k for k, v in _CX_GRANTED.items() if v < now]:
                    _CX_GRANTED.pop(k, None)
                _CX_GRANTED[key] = now + 60 * _CX_MINUTES
    args["_call"] = call
    return None


def _cx_runner(username, c, secret, zone=None):
    catalogue, engine, net = _cx()
    service = catalogue.service(c["service"])
    entry = {"address": c["address"], "user": c["user"], "secret": secret or ""}
    if service.data.get("oauth"):
        entry["user"] = ""
    made = hashlib.sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()
    with _CX_SAVING:
        if _CX_SESSIONS.get((username, c["id"]), ("",))[0] != made:
            _CX_SESSIONS[(username, c["id"])] = (made, {})
        session = _CX_SESSIONS[(username, c["id"])][1]
    pin = (get_setting("nc_ip_pin", "", username) or "").strip() if c["id"] == "nextcloud" else ""
    holder = {}

    def fail(e):
        if e.kind == "certificate":
            return engine.ConnectorError("Error: %s: %s. The user can check and trust it under Settings, Connectors." % (c["title"], e))
        return engine.ConnectorError("Error: %s: %s." % (c["title"], e))

    def origin(url):
        p = urllib.parse.urlsplit(url)
        return p.scheme.replace("ws", "http"), p.hostname, p.port

    def ours(url):
        return origin(url) in {origin(u) for u in [holder["runner"]._base(raw=True)] + list(service.data.get("hosts", {}).values())}

    def send(method, url, headers, body):
        own = ours(url)
        try:
            return net.request(method, url, headers, body, trusted=c["certificate"] if own else "", pin=pin if own else "", outside=not own)
        except net.NetError as e:
            raise fail(e)

    def ws(url, token, message):
        try:
            return net.home_assistant(url, token, message, trusted=c["certificate"], pin=pin)
        except net.NetError as e:
            raise fail(e)

    zone = zone or _cx_zone(username)

    def mail(message):
        box = _cx_mail()
        try:
            return box.Box(entry, c["certificate"], datetime.now().astimezone(), zone).run(message)
        except net.NetError as e:
            raise fail(e)
        except box.MailError as e:
            raise engine.ConnectorError("Error: %s: %s." % (c["title"], e))

    holder["runner"] = engine.Runner(service, entry, send, session, ws, zone=zone, mail=mail)
    return holder["runner"]


def _cx_with_secret(username, c, work):
    """Runs work(secret). RuntimeError if the vault is locked or the sign-in ended."""
    kind = _cx_signs_in(c["service"])
    if kind:
        return work((google_access_token if kind == "google" else ms_access_token)(username, c["id"]))
    if not c["has_secret"]:
        return work("")
    box = []
    vault_use(username, _cx_vault_name(c["id"]), lambda secret: box.append(work(secret)))
    return box[0]


def _cx_execute(name, args, username):
    """Runs what _cx_gate let through. Without its mark only what needs no question runs."""
    c = _cx_get(username, name)
    if c is None or not c["ready"] or not c["enabled"] or not _cx_allowed(username):
        return "Error: this service is not connected."
    catalogue, engine, _net = _cx()
    try:
        if str(args.get("action") or "") == "find":
            return catalogue.service(c["service"]).find(args.get("text") or engine.arguments(args.get("args")).get("words"))
        call, mode = _cx_resolve(c, args, username)
        approved = args.pop("_call", None)
        if mode == "off":
            return engine.refusal(call)
        if mode == "ask" and approved is None:
            return "Error: not done. This needs the user's approval."
        done = _cx_with_secret(username, c, lambda secret: _cx_runner(username, c, secret).run(approved or call, args.get("fields")))
        log_event(username, "connector.done", service=c["service"], action=call.action[:80], kind=call.kind)
        return done
    except engine.ConnectorError as e:
        return str(e)
    except RuntimeError as e:
        return "Error: %s: %s" % (c["title"], e)


def _cx_store(username, cid, address, user, secret, **about):
    """Saves the fields of a connection. secret None keeps the saved one."""
    if cid in _CX_OLD:
        name, address_key, user_key = _CX_OLD[cid]
        if address_key:
            set_setting(address_key, address, username)
        if user_key:
            set_setting(user_key, user, username)
    else:
        name = _cx_vault_name(cid)
        about = {"address": address, "user": user, **about}
    if secret and name:
        _vault_seal(username, name, "api_key", secret)
    _cx_change(username, cid, **about)


def _cx_fields(catalogue, net, service, address, user, secret):
    """Checks what was typed. Returns the clean fields or raises ValueError with a sentence for people."""
    what = catalogue.services.get(service)
    if what is None:
        raise ValueError("NOIR does not know this service")
    optional = what.get("optional", ())
    address, user = str(address or "").strip(), str(user or "").strip()
    secret = None if secret is None else str(secret).strip()
    if what.get("mail") and not str(address):
        pass   # the servers are looked up when the user saves it
    elif what.get("address"):
        try:
            address = _cx_mail().address(address) if what.get("mail") else net.address(address)
            if address.startswith("http:"):   # a name may lead anywhere
                p = urllib.parse.urlsplit(address)
                net.dial(p.hostname, p.port or 80, False)
        except net.NetError as e:
            raise ValueError(str(e))
    else:
        address = ""
    if not what.get("user"):
        user = ""
    for value, name, limit in ((user, "user", 500), (secret or "", "secret", 8192)):
        if len(value) > limit or re.search(r"[\x00-\x1f\x7f]", value):
            raise ValueError("%s is not valid" % (what.get(name) or name))
    if what.get("user") and not user and "user" not in optional:
        raise ValueError("%s is missing" % what["user"])
    return address, user, secret


def _cx_zone(username):
    try:
        import zoneinfo
        return zoneinfo.ZoneInfo(get_setting("timezone", "", username) or "")
    except Exception:
        return None


def _cx_problem(username, cid):
    """Tries a connection. Returns (whose it is, None) or (None, what is wrong)."""
    _catalogue, engine, _net = _cx()
    c = _cx_get(username, cid)
    if c is None or not c["ready"]:
        return None, "something is missing"
    try:
        return _cx_with_secret(username, c, lambda secret: engine.check(_cx_runner(username, c, secret))), None
    except (engine.ConnectorError, RuntimeError) as e:
        return None, str(e).replace("Error: ", "", 1)


def _cx_api(h, part, body=None):
    """/api/connections: every account for itself."""
    u = h._auth_user()
    if not u or u["status"] != "active" or not _cx_allowed(u["username"]):
        h._json(403 if u else 401, {"error": "Connectors are for the owner and admins." if u else "sign in first"})
        return
    name = u["username"]
    try:
        catalogue, engine, net = _cx()
    except (RuntimeError, OSError, ValueError) as e:
        h._json(503, {"error": "Connectors do not work: %s. Copy the whole folder connectors next to NOIR." % e})
        return
    if part == "catalogue" and body is None:
        h._json(200, {k: v for k, v in catalogue.index.items() if k not in ("common", "sign_in")})
        return
    if part == "actions" and body is None:
        q = urllib.parse.parse_qs(urllib.parse.urlparse(h.path).query)
        try:
            service = catalogue.service((q.get("service") or [""])[0])
        except engine.ConnectorError as e:
            h._json(404, {"error": str(e)})
            return
        area = (q.get("area") or [""])[0]
        h._json(200, {"actions": [{"name": o.name, "kind": o.kind, "about": service.main.get(o.name) or (o.spec or {}).get("d", "")}
                                  for o in service.ops.values() if o.area == area]})
        return
    if part:
        h._json(404, {"error": "not found"})
        return
    if body is not None:
        reply = _cx_change_api(name, body, catalogue, engine, net)
        if reply is not None:
            h._json(*reply)
            return
    google = _google_redirect_uri()
    def known(kind):   # whether a sign-in needs no client ID any more
        try: return bool(_cx_client(name, "", kind)[0])
        except RuntimeError: return False
    h._json(200, {"connections": _cx_list(name), "locked": not VAULT_CRYPTO_OK or _vault_master_key() is None,
                  "google_redirect": google, "microsoft_flow": ms_flow_status(name),
                  "sign_in": {kind: known(kind) for kind in ("google", "microsoft")}})


def _cx_change_api(name, body, catalogue, engine, net):
    """(status, answer) if there is something to say, else None: the list is the answer."""
    op, cid = str(body.get("op") or ""), str(body.get("id") or "")
    c = _cx_get(name, cid) if cid else None
    if op == "save":
        service = c["service"] if c else str(body.get("service") or "")
        try:
            address, user, secret = _cx_fields(catalogue, net, service, body.get("address"), body.get("user"), body.get("secret"))
        except ValueError as e:
            return 400, {"error": str(e)}
        what = catalogue.services[service]
        if what.get("mail") and not address:
            try:
                address = _cx_mail().find(user, catalogue.index["mail"])
            except (_cx_mail().MailError, net.NetError) as e:
                return 400, {"error": "%s." % str(e).rstrip(".")}
        if secret == "" and (c is None or "secret" not in what.get("optional", ())):
            secret = None
        if what.get("secret") and not secret and not (c and c["has_secret"]) and "secret" not in what.get("optional", ()):
            return 400, {"error": "%s is missing" % what["secret"]}
        if c and c["has_secret"] and not secret and address != c["address"] and what.get("address"):
            return 400, {"error": "Enter %s again, because the address changed." % what["secret"]}
        with _CX_SAVING:
            if c is None:
                have = {x["id"] for x in _cx_list(name)}
                cid = next((i for i in [service] + ["%s_%d" % (service, n) for n in range(2, 10)] if i not in have), "")
                if not cid or cid != service and service in _CX_REFRESH or len(have) >= _CX_MAX:
                    return 409, {"error": "There cannot be another connection of this kind."}
            trusted = c["certificate"] if c and c["address"] == address else ""
            if what.get("mail") or address.startswith("https://"):
                p = urllib.parse.urlsplit("//" + address.split(",")[0] if what.get("mail") else address)
                pin = (get_setting("nc_ip_pin", "", name) or "").strip() if cid == "nextcloud" else ""
                try:
                    seen = _cx_certificate(net, address, pin)
                    if seen is None:
                        trusted = ""
                    elif body.get("certificate") == seen:
                        trusted = seen
                    elif trusted != seen:
                        return 409, {"certificate": seen, "host": p.hostname, "changed": bool(trusted)}
                except (net.NetError, ValueError) as e:
                    if not body.get("force"):
                        return 502, {"error": str(e), "can_save": True}
            old = _cx_backup(name, cid)
            try:
                _cx_store(name, cid, address, user, secret, label=str(body.get("label") or "").strip()[:60], certificate=trusted,
                          enabled=c["enabled"] if c else True)
                if secret == "" and c and c["has_secret"]:
                    _cst_unseal(name, _cx_vault_name(cid))
            except RuntimeError as e:
                _cx_restore(name, cid, old)
                return 409, {"error": str(e)}
        if what.get("oauth"):
            return None
        account, problem = _cx_problem(name, cid)
        if problem and not body.get("force"):
            _cx_restore(name, cid, old)
            return 502, {"error": problem, "can_save": True}
        _cx_change(name, cid, account=account or "")
        log_event(name, "connector.saved", service=service)
        return None
    if c is None:
        return 404, {"error": "This connection does not exist."}
    if op == "enable" and isinstance(body.get("on"), bool):
        _cx_change(name, cid, enabled=body["on"])
    elif op == "permissions" and isinstance(body.get("permissions"), dict):
        _cx_change(name, cid, permissions=engine.permissions(body["permissions"]))
        log_event(name, "connector.permissions", service=c["service"])
    elif op == "try":
        account, problem = _cx_problem(name, cid)
        if problem:
            return 502, {"error": problem}
        _cx_change(name, cid, account=account or "")
    elif op == "remove":
        for entry in (_cx_vault_name(cid), _cx_refresh_name(cid) if _cx_signs_in(c["service"]) else ""):
            if entry:
                _cst_unseal(name, entry)
        _g_token_cache.pop((name, cid), None)
        _ms_token_cache.pop((name, cid), None)
        with _ms_flows_lock:   # a sign-in that is still waiting must not bring it back
            if _ms_flows.get(name, {}).get("conn") == cid:
                _ms_flows.pop(name)
        for key in _CX_OLD.get(cid, ("", "", ""))[1:]:
            if key:
                set_setting(key, "", name)
        _cx_change(name, cid, gone=True)
        log_event(name, "connector.removed", service=c["service"])
    elif op == "sign_in" and _cx_signs_in(c["service"]):
        scope = str(body.get("scope") or "")
        if scope not in ("read", "full", "work") or scope == "work" and c["service"] != "microsoft":
            return 400, {"error": "unknown scope"}
        kind = _cx_signs_in(c["service"])
        if not c["user"]:   # kept with the connection, because its access belongs to this registration
            try:
                client, secret = _cx_client(name, cid, kind)
                if client:
                    _cx_store(name, cid, "", client, secret)
            except RuntimeError as e:
                return 409, {"error": str(e)}
        if kind == "google":
            url, problem = google_connect_url(name, scope, cid)
            return (400, {"error": problem.replace("Error: ", "", 1)}) if problem else (200, {"open": url})
        shown, problem = ms_start_device_flow(name, scope, cid)
        if problem:
            return 400, {"error": problem.replace("Error: ", "", 1)}
    else:
        return 400, {"error": "unknown request"}
    return None


def _cx_certificate(net, address, pin=""):
    """None if this machine trusts the certificate by itself, else its fingerprint."""
    if "://" not in address:
        return _cx_mail().certificate(address)
    p = urllib.parse.urlsplit(address)
    try:
        _parts, sock = net._connect(address, "", pin)
        sock.close()
        return None
    except net.NetError as e:
        if e.kind != "certificate":
            raise
    return net.certificate(p.hostname, p.port or 443, pin)


def _cx_backup(username, cid):
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        row = db.execute("SELECT * FROM vault WHERE username=? AND name=?", (username, _cx_vault_name(cid))).fetchone()
    keys = [k for k in _CX_OLD.get(cid, ("", "", ""))[1:] if k]
    return row, {k: get_setting(k, "", username) or "" for k in keys}, _cx_saved(username).get(cid)


def _cx_restore(username, cid, old):
    row, settings, about = old
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db, db:
        db.execute("DELETE FROM vault WHERE username=? AND name=?", (username, _cx_vault_name(cid)))
        if row:
            db.execute("INSERT INTO vault VALUES (%s)" % ",".join("?" * len(row)), row)
    for key, value in settings.items():
        set_setting(key, value, username)
    with _CX_SAVING:
        saved = _cx_saved(username)
        saved.pop(cid, None)
        if about is not None:
            saved[cid] = about
        set_setting(_CX_KEY, json.dumps(saved, ensure_ascii=False, sort_keys=True), username)
        _CX_SESSIONS.pop((username, cid), None)


# staged restore ------------------------------------------------
# Swapping live databases and files between the requests of a running server could leave half of the
# old state and half of the new one. So the request only checks the backup and lays it ready: the
# encrypted file lands under state/ with a small manifest, and nothing else is touched. The command
# line applies it (server stopped, REPLACE typed, snapshot taken), or a
# process that the website's restore starts in place of the daemon (_f22_boot).
# Staged files are STILL fully encrypted (CBK1); the stage
# buys no plaintext to any attacker - only the password opens it.
STAGE_DIR = STATE / "backup-staging"

def _p1i_stage_sidecar(manifest, owner_name, nbytes):
    import json as _j
    side = STAGE_DIR / "staged.json"
    body = _j.dumps({
        "staged_ts": int(_p1i_time.time()),
        "staged_by": owner_name,
        "bytes": nbytes,
        "created": manifest.get("created"),
        "src_version": manifest.get("src_version"),
        "src_sha": manifest.get("src_sha"),
        "uploads": bool(manifest.get("uploads")),
        "vault_resealed": manifest.get("vault_resealed"),
        "parts": len(manifest.get("parts") or []),
        "skipped_files": (manifest.get("skipped_files") or [])[:200],
        "skipped_truncated": len(manifest.get("skipped_files") or []) > 200,
        "apply": "run: python3 " + SELF_NAME + " --import-staged  (daemon STOPPED first)",
    }, indent=1)
    with open(side, "w", encoding="utf-8") as fh:
        fh.write(body)
    _p1i_owner_only_file(side)
    return str(side)

# Encoding-aware command screening for run_with_secret ------
# The old leak guard was an honest substring check on OUTPUT and the help page
# admitted base64 defeats it "by construction". Screening the COMMAND (before
# it ever runs) is different: we know the secret's bytes, so we can list the
# cheap transpositions a command might carry verbatim - base64 (std/urlsafe,
# raw and padded), hex, base32, reverse - and refuse a command that embeds
# any of them. The command may still reference the secret by its ENV VAR;
# that is the tool's whole purpose. This closes the S01 "the guard is a
# string match" loud half; the quiet half (hashes, char-by-char reconstruction)
# stays exactly as honest as the help page already says.
def _p1i_encodings(secret):
    out = set()
    try:
        raw = secret.encode("utf-8") if isinstance(secret, str) else bytes(secret)
    except Exception:
        return out
    if not raw:
        return out
    cands = [raw]
    if len(raw) > 16:
        cands.append(raw[:16])
    for b in cands:
        try:
            out.add(b.decode("utf-8", "replace"))   # the plain form itself
            out.add(_p1i_b64.b64encode(b).decode("ascii"))
            out.add(_p1i_b64.b64encode(b).decode("ascii").rstrip("="))
            out.add(_p1i_b64.urlsafe_b64encode(b).decode("ascii"))
            out.add(_p1i_b64.urlsafe_b64encode(b).decode("ascii").rstrip("="))
            out.add(b.hex())
            out.add(b.hex().upper())
            out.add(_p1i_b64.b32encode(b).decode("ascii"))
            out.add(_p1i_b64.b32encode(b).decode("ascii").rstrip("="))
            out.add(b[::-1].decode("utf-8", "replace"))
        except Exception:
            continue
    out.discard("")
    return {s for s in out if len(s) >= 8}

def _p1i_cmd_says_secret(command, secret):
    for form in _p1i_encodings(secret):
        if form in command:
            return True
    return False

