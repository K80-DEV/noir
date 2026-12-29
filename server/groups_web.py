# Group chats: website and dynamic DNS. A part of NOIR: noir.py says how the parts belong together.

# The website and the app of this server ---

def _gr_may_host(u):
    return u["role"] in ("owner", "admin")


def _gr_list(u):
    with _gr_db() as db:
        seats = db.execute("SELECT s.*, g.open, g.owner, g.internet, g.ask_join, g.ai_limit AS most FROM group_seats s LEFT JOIN groups g ON g.id=s.group_id"
                           " AND g.owner=s.username WHERE s.username=? ORDER BY s.created_at DESC", (u["username"],)).fetchall()
    mine = _gr_port() if u["role"] == "owner" and not _gr_ready() else None
    return {"problem": _gr_ready(), "may_host": _gr_may_host(u), "name": u["display_name"] or u["username"], "ai_name": u["agent_name"] or "",
            "port": ({"port": mine["port"], "addresses": json.loads(mine["addresses"]), "places": _gr_places(mine), "listens": _gr_listener is not None, "name": _dn_view()} if mine else None),
            "groups": [{"id": s["id"], "title": s["title"], "name": s["name"], "ai_name": s["ai_name"], "state": s["state"], "hosting": s["owner"] is not None,
                        "open": bool(s["open"]) if s["owner"] is not None else None, "internet": bool(s["internet"]), "ask_join": bool(s["ask_join"]),
                        "ai_limit": s["most"], "active": s["id"] in _gr_seats, "settings": _gr_settings(json.loads(s["settings"]))} for s in seats]}


def _gr_messages(seat, after, before=None):
    with _gr_db() as db:
        rows = db.execute("SELECT message FROM group_copies WHERE seat=? AND seq>? AND seq<? ORDER BY seq DESC LIMIT 200", (seat, after, before or 1 << 60)).fetchall()
    return [json.loads(r[0]) for r in rows][::-1]


def _gr_guest(h, u):
    if (u["role"] or "") == "guest" or str(u["slug"] or "").startswith("share-"):
        h._json(403, {"error": "not for shared access"})
        return True
    return False


def _gr_get(h, u, seat, query):
    """News of one group for the page. Asking is the sign of life for the user's AI."""
    if _gr_guest(h, u):
        return None
    if not seat:
        return h._json(200, _gr_list(u))
    if seat == "prompt":           # to read before joining: this goes to the user's own model, not to the others
        return h._json(200, {"prompt": _gr_own_prompt(u["username"])})
    number = lambda key: int(query[key]) if re.fullmatch(r"\d{1,15}", query.get(key, "")) else 0
    try:
        if number("before"):
            _gr_seat(u["username"], seat, start=False)
            return h._json(200, {"messages": _gr_messages(seat, 0, number("before"))})
        found = _gr_seat(u["username"], seat)
        found.beat()
        end, after, version = time.monotonic() + min(number("wait"), _GR_POLL), number("after"), number("version")
        while True:
            with _gr_cv:
                if found.top > after or found.version != version or time.monotonic() >= end or found.over:
                    break
                _gr_cv.wait(min(1, max(0.05, end - time.monotonic())))
        return h._json(200, {**found.view(), "messages": _gr_messages(seat, after)})
    except _GrError as err:
        return h._json(404, {"error": str(err)})


def _gr_post(h, u, path, body):
    if _gr_guest(h, u):
        return None
    name = u["username"]
    try:
        first, _, action = path.partition("/")
        if first in ("create", "join", "port", "name"):
            if not _rate_allow("group-new|" + name, 10, 5):
                raise _GrError("Too many attempts. Wait a minute.")
            return h._json(200, {"create": _gr_create, "join": _gr_join, "port": _gr_set_port, "name": _dn_save}[first](u, body) or {"ok": True})
        row = _gr_seat(name, first, start=False)
        group = row["group_id"] if isinstance(row, sqlite3.Row) else None
        if group is None:
            with _gr_db() as db:
                group = db.execute("SELECT group_id FROM group_seats WHERE id=?", (first,)).fetchone()[0]
        if action in ("open", "close", "delete", "invite", "admit", "remove", "mute", "rules"):
            answer = _gr_host_action(u, group, action, body) or {"ok": True}
            if action == "delete":
                _gr_drop(first)
            return h._json(200, answer)
        if action == "forget":
            with _gr_db() as db:
                if db.execute("SELECT 1 FROM groups WHERE id=? AND owner=?", (group, name)).fetchone():
                    raise _GrError("You host this group. Delete it instead.")
            with contextlib.suppress(Exception):       # the host may be gone for good
                (row.link if isinstance(row, _GrSeat) else _GrLink(json.loads(row["addresses"]), row["fingerprint"], row["member"], row["secret"])).ask("leave")
            _gr_drop(first)
            return h._json(200, {"ok": True})
        if action == "bye":
            if first in _gr_seats:
                _gr_seats[first].beat(going=True)
            return h._json(200, {"ok": True})
        seat = _gr_seat(name, first)
        seat.beat()
        if action in ("say", "ai", "answer", "allow") and not seat.lost and seat.problem:
            with _gr_cv:
                seat.problem = ""
                seat.changed()
        if action == "say":
            nonce = body.get("nonce") if isinstance(body.get("nonce"), str) else uuid.uuid4().hex
            seat.link.ask("say", **{"as": "person", "text": body.get("text"), "nonce": nonce})
        elif action == "ai":
            with _gr_cv:
                if body.get("on") is True:
                    if not seat.ai_name:
                        raise _GrError("You joined without an AI.")
                    if not seat.ai:
                        seat.ai, seat.done, seat.problem = True, seat.top, ""
                    seat.changed()
                else:
                    seat.off()
        elif action == "answer":
            minutes = body.get("minutes")
            with _gr_cv:
                item = seat.asks.get(str(body.get("id")))
                if item is None:
                    raise _GrError("This request has ended.")
                if body.get("yes") is True and minutes is not None and not item["once"]:
                    seat.grant(item["kind"], minutes)
                item["yes"] = body.get("yes") is True
                seat.changed()
        elif action == "allow":
            seat.grant(str(body.get("kind")), body.get("minutes"))
        elif action == "stop":
            with _gr_cv:           # everything that was allowed, and what runs now
                seat.grants.clear()
                seat.asks.clear()
                if seat.cancel is not None:
                    seat.cancel.set()
                seat.changed()
        elif action == "settings":
            settings = _gr_settings(body, seat.settings)
            with _gr_db() as db:
                db.execute("UPDATE group_seats SET settings=? WHERE id=?", (json.dumps(settings), first))
            with _gr_cv:
                seat.settings = settings
                for kind in [k for k in seat.grants if k not in ("personal", "all") and not settings.get(k)]:
                    del seat.grants[kind]
                seat.changed()
        else:
            return h._json(404, {"error": "not found"})
        return h._json(200, {"ok": True})
    except _GrError as err:
        return h._json(409, {"error": str(err)})
    except OSError as err:
        return h._json(502, {"error": "No connection to the host: %s" % str(err)[:200]})


def _gr_drop(seat):
    with _gr_cv:
        found = _gr_seats.pop(seat, None)
        if found:
            found.off()
            found.over = True
    with _gr_db() as db:
        db.execute("DELETE FROM group_copies WHERE seat=?", (seat,))
        db.execute("DELETE FROM group_seats WHERE id=?", (seat,))


def _gr_own_prompt(username, personal=False):
    """The user's own instructions for the AI. Memories and skills only while personal details are allowed."""
    return (load_system_prompt(username, personal=personal) + (_user_persona_block(username) or "")).replace(
        "Your name is your agent_name.", "").strip()


def _gr_title(value):
    title = " ".join(value.split())[:80] if isinstance(value, str) else ""
    if not title or not title.isprintable():
        raise _GrError("Please enter a name for the group.")
    return title


def _gr_create(u, body):
    problem = _gr_ready()
    if problem or not _gr_may_host(u):
        raise _GrError(problem or "Only the owner and admins of this server can host groups.")
    title, name, ai = _gr_title(body.get("title")), _gr_name(body.get("name")), _gr_name(body["ai_name"]) if body.get("ai_name") else ""
    settings = _gr_settings(body.get("settings"))
    group, member, secret, mine = uuid.uuid4().hex, uuid.uuid4().hex, _gr_b64(os.urandom(32)), _gr_port()
    with _gr_db() as db:
        _gr_free(db, group, [name, ai])
        db.execute("INSERT INTO groups(id,owner,title,open,internet,created_at) VALUES(?,?,?,1,?,?)", (group, u["username"], title, int(body.get("internet") is True), time.time()))
        _gr_enter(db, group, member, secret, name, ai, "in")
    seat = _gr_sit(u["username"], group, title, name, ai, [], _gr_fingerprint(mine["cert"]), member, secret, settings, "in")
    log_event(u["username"], "group.host", action="created")
    return {"ok": True, "id": seat, "problem": _gr_listen()}


def _gr_join(u, body):
    problem = _gr_ready()
    if problem:
        raise _GrError(problem)
    invite = _gr_read_invite(body.get("link"))
    name, ai, settings = _gr_name(body.get("name")), _gr_name(body["ai_name"]) if body.get("ai_name") else "", _gr_settings(body.get("settings"))
    got = _GrLink(invite["a"], invite["f"], invite["i"], invite["s"]).ask("join", name=name, ai=ai)
    seat = _gr_sit(u["username"], str(got["group"]), str(got["title"]), name, ai, invite["a"], invite["f"], str(got["member"]), str(got["secret"]), settings, str(got["state"]))
    log_event(u["username"], "group.join")
    return {"ok": True, "id": seat, "state": got["state"]}


def _gr_set_port(u, body):
    if u["role"] != "owner":
        raise _GrError("Only the owner of this server can change this.")
    port, addresses = body.get("port"), body.get("addresses")
    if type(port) is not int or not 1024 <= port <= 65535 or not isinstance(addresses, list) or len(addresses) > 8:
        raise _GrError("The port has to be between 1024 and 65535, with up to eight addresses.")
    for a in addresses:
        try:
            _gr_address(a if isinstance(a, str) and re.search(r"[^:]:\d+$|\]:\d+$", a) else "%s:1" % ("[%s]" % a if isinstance(a, str) and a.count(":") > 1 else a))
        except ValueError:
            raise _GrError("\"%s\" is not an address." % str(a)[:80]) from None
    old = _gr_port()
    with _gr_db() as db:
        db.execute("UPDATE group_port SET port=?, addresses=?", (port, json.dumps(addresses)))
    if port != old["port"]:
        global _gr_listener
        with _gr_cv:
            if _gr_listener is not None:
                _gr_listener.shutdown()
                _gr_listener.server_close()
                _gr_listener = None
                _gr_sessions.clear()
    return {"ok": True, "problem": _gr_listen()}


def _gr_host_action(u, group, action, body):
    with _gr_db() as db:
        row = db.execute("SELECT * FROM groups WHERE id=? AND owner=?", (group, u["username"])).fetchone()
    if row is None:
        raise _GrError("You do not host this group.")
    if action in ("open", "close", "delete"):
        with _gr_db() as db:
            if action == "delete":
                for table in ("group_messages", "group_members", "group_invites"):
                    db.execute("DELETE FROM %s WHERE group_id=?" % table, (group,))
                db.execute("DELETE FROM groups WHERE id=?", (group,))
            else:
                db.execute("UPDATE groups SET open=? WHERE id=?", (int(action == "open"), group))
        if action != "open":                # cuts everybody off at once
            with _gr_db() as db:
                alive = {r[0] for r in db.execute("SELECT m.id FROM group_members m JOIN groups g ON g.id=m.group_id WHERE g.open=1 UNION SELECT i.id FROM group_invites i"
                                                  " JOIN groups g ON g.id=i.group_id WHERE g.open=1")}
            with _gr_cv:
                for old in [k for k, v in _gr_sessions.items() if v["who"] not in alive]:
                    del _gr_sessions[old]
        _gr_wake()
        log_event(u["username"], "group.host", action=action)
        return {"ok": True, "problem": _gr_listen()}
    if action == "invite":
        uses, hours = body.get("uses", 1), body.get("hours", 24)
        if type(uses) is not int or not 1 <= uses <= _GR_MEMBERS_MAX or type(hours) is not int or not 1 <= hours <= 720:
            raise _GrError("An invite can be for 1 to %d people and for up to 30 days." % _GR_MEMBERS_MAX)
        return {"link": _gr_invite(group, uses, hours)}
    if action == "admit":
        with _gr_db() as db:
            m = db.execute("SELECT * FROM group_members WHERE id=? AND group_id=? AND state='waits'", (str(body.get("member")), group)).fetchone()
            if m is None:
                raise _GrError("Nobody waits here.")
            first = db.execute("SELECT coalesce(max(seq),0) FROM group_messages WHERE group_id=?", (group,)).fetchone()[0]
            db.execute("UPDATE group_members SET state='in', first=? WHERE id=?", (first, m["id"]))
            _gr_add(db, group, m["id"], "note", m["name"], "%s joined%s." % (m["name"], " with the AI %s" % m["ai_name"] if m["ai_name"] else ""))
    elif action == "remove":
        _gr_remove(group, str(body.get("member")), "removed")
    elif action == "mute":
        with _gr_db() as db:
            db.execute("UPDATE group_members SET muted=? WHERE id=? AND group_id=?", (int(body.get("on") is True), str(body.get("member")), group))
    else:
        limit = body.get("ai_limit", row["ai_limit"])
        if type(limit) is not int or not 1 <= limit <= 50:
            raise _GrError("The number of AI messages has to be between 1 and 50.")
        with _gr_db() as db:
            db.execute("UPDATE groups SET ai_limit=?, ask_join=?, internet=?, title=? WHERE id=?", (
                limit, int(body.get("ask_join", bool(row["ask_join"])) is True), int(body.get("internet", bool(row["internet"])) is True),
                _gr_title(body.get("title", row["title"])), group))
        with _gr_cv:
            _gr_sessions.clear()           # everybody comes in again, and from the internet only if that is still allowed
    _gr_wake()
    return None


def _gr_tick():
    """Every now and then: the port after a takeover by the other server, and invites that ran out."""
    try:
        _gr_listen()
        if not _ha_on() or _ha_active():          # the waiting server changes nothing by itself
            with _gr_db() as db:
                if db.execute("SELECT 1 FROM group_invites WHERE until<?", (time.time(),)).fetchone():
                    db.execute("DELETE FROM group_invites WHERE until<?", (time.time(),))
    except Exception:
        log.exception("group chats: the port could not be looked after")


def _gr_start():
    _gr_tick()

    def loop():
        while True:
            time.sleep(20)
            _gr_tick()
    threading.Thread(target=loop, name="groups", daemon=True).start()
    threading.Thread(target=_dn_loop, name="name-update", daemon=True).start()


# A name that follows a changing address (dynamic DNS) ---
# The service sees the address the request comes from, so NOIR does not have to know its own.

_DN_SERVICES = {   # title, end of the name, request, header for the token, good answers
    "duckdns": ("DuckDNS", ".duckdns.org", lambda name, token: ("https://www.duckdns.org/update?" + urllib.parse.urlencode(
        {"domains": name[:-len(".duckdns.org")], "token": token}), {}), lambda text: text.startswith("OK")),
    "desec": ("deSEC", "", lambda name, token: ("https://update.dedyn.io/?" + urllib.parse.urlencode({"hostname": name}),
                                                {"Authorization": "Token " + token}), lambda text: text.startswith("good")),
    "dynv6": ("dynv6", "", lambda name, token: ("https://ipv4.dynv6.com/api/update?" + urllib.parse.urlencode(
        {"zone": name, "ipv4": "auto", "token": token}), {}), lambda text: True),
}
_DN_KEY, _DN_VAULT, _DN_EVERY = "name_update", "name-update", 600
_dn_state = {"at": 0.0, "ok": None, "text": "", "next": 0.0}


def _dn_get():
    try:
        return json.loads(get_setting(_DN_KEY, "", DAEMON_OWNER) or "{}")
    except ValueError:
        return {}


def _dn_run():
    """One update. The token is never in a message or in the log."""
    conf = _dn_get()
    if not conf:
        return
    title, _, request, good = _DN_SERVICES[conf["service"]]
    ok, text = False, ""

    def send(token):
        url, headers = request(conf["name"], token)
        status, _, body = _web_request(url, headers=headers, same_origin_only=True, follow=lambda to: False)
        answer = body[:200].decode("utf-8", "replace").strip()
        return status, status == 200 and good(answer)
    try:
        status, ok = vault_use(DAEMON_OWNER, _DN_VAULT, send)
        text = "%s has the current address." % title if ok else "%s refused it (HTTP %d). Check the name and the token." % (title, status)
    except WebError:
        text = "%s cannot be reached right now." % title
    except RuntimeError as err:
        text = str(err)[:200]
    if ok != _dn_state["ok"]:
        (log.info if ok else log.warning)("name update: %s", text)
    _dn_state.update(at=time.time(), ok=ok, text=text, next=time.monotonic() + (_DN_EVERY if ok else 3 * _DN_EVERY))


def _dn_loop():
    while True:
        time.sleep(15)
        try:
            if time.monotonic() >= _dn_state["next"] and (not _ha_on() or _ha_active()):
                _dn_state["next"] = time.monotonic() + _DN_EVERY
                _dn_run()
        except Exception:
            log.exception("name update failed")


def _dn_view():
    conf = _dn_get()
    return {"service": conf.get("service", ""), "name": conf.get("name", ""), "services": {k: v[0] for k, v in _DN_SERVICES.items()},
            "ok": _dn_state["ok"] if conf else None, "text": _dn_state["text"] if conf else "", "at": _dn_state["at"]}


def _dn_save(u, body):
    if u["role"] != "owner":
        raise _GrError("Only the owner of this server can change this.")
    service, name, token = body.get("service"), str(body.get("name") or "").strip().lower().rstrip("."), str(body.get("token") or "").strip()
    if not service:
        set_setting(_DN_KEY, "", DAEMON_OWNER)
        with _gr_db() as db:
            db.execute("DELETE FROM vault WHERE username=? AND name=?", (DAEMON_OWNER, _DN_VAULT))
        return _dn_view()
    if service not in _DN_SERVICES:
        raise _GrError("NOIR does not know this service.")
    end = _DN_SERVICES[service][1]
    if end and name and not name.endswith(end):
        name += end
    if not re.fullmatch(r"([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9-]{2,63}", name):
        raise _GrError("Please enter the whole name, for example my-home.duckdns.org.")
    if token and not re.fullmatch(r"[\x21-\x7e]{8,200}", token) or not token and not _vault_peek_exists(DAEMON_OWNER, _DN_VAULT):
        raise _GrError("Please enter the token from the page of the service.")
    if token:
        try:
            _vault_seal(DAEMON_OWNER, _DN_VAULT, "token", token)
        except RuntimeError as err:
            raise _GrError(str(err)) from None
    set_setting(_DN_KEY, json.dumps({"service": service, "name": name}), DAEMON_OWNER)
    _dn_run()
    return _dn_view()


LOG_CATALOG["group.host"] = ("basic", "info", "A group chat was created, opened, closed or deleted", "action")
LOG_CATALOG["group.join"] = ("basic", "info", "Somebody joined a group chat elsewhere", "")
LOG_CATALOG["group.allowed"] = ("basic", "info", "An AI was allowed something for a time in a group chat", "kind, minutes")
LOG_CATALOG["group.tool"] = ("verbose", "info", "An AI used a tool in a group chat, with the approval of its user", "tool, kind")
WEB_UI_GROUPS = _web("groups.html", HELP_CSS=HELP_CSS)
WEB_UI_PROFILE = _web("profile.html", HELP_CSS=HELP_CSS)
# end of group chats ---
