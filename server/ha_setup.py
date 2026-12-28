# Two servers: updates, connecting, settings. A part of NOIR: noir.py says how the parts belong together.

# Updates, one server after the other ---
# Server A is active. The steps:
#   check1 can B take over? Then B becomes active.
#   update1 A updates itself, starts, and passes its own test.
#   agree1 both servers agree that A works and has everything. Then A becomes active again.
#   update2 B updates itself.
#   agree2 the same check for B.
# Whoever is active leads. If something fails, the other server is still untouched or already good.

def _ha_rolling():
    rolling = _ha.cfg.get("rolling")
    return rolling if rolling and rolling["step"] not in ("done", "failed") else None


def _ha_roll(step, **more):
    with _ha.lock:
        old = _ha.cfg.get("rolling") or {}
        _ha.cfg["rolling"] = {**old, "step": step, "at": time.time(), "n": old.get("n", 0) + 1, "good": 0, "asked": None, "note": "", **more}
        _ha_save()


def _ha_roll_start(man, version):
    """Starts an update of both servers. Raises _HaError if it cannot start now."""
    if _ha_rolling():
        raise _HaError("an update of both servers is running already")
    if not _ha_active():
        raise _HaError("start the update on the active server")
    problems = _ha_problems()
    if problems:
        raise _HaError("; ".join(problems))
    _ha_roll("check1", man=man, version=version, first=_ha.cfg["node"], started=time.time())


def _ha_roll_fail(note):
    rolling = _ha.cfg["rolling"]
    log.error("HA: the update stopped at %s: %s", rolling["step"], note)
    log_event(_f20_owner_name(), "ha.update", version=rolling["version"], ok=0, step=rolling["step"])
    back = rolling["first"] != _ha.cfg["node"]
    _ha_roll("failed", note="%s %s" % (note, "The other server was not updated." if back else "The first server has the new version."), man=None)
    if back:                   # the first server runs its old version again, so it can be active again
        _ha_later(_ha_handover, 1800)


def _ha_roll_step():
    rolling = _ha_rolling()
    if not rolling or not _ha_active() or _ha.moving.locked():
        return
    step, peer = rolling["step"], _ha.peer
    if step == "check1":
        try:
            _ha_handover(1800, deep=True, rolling={**rolling, "step": "update1", "n": rolling["n"] + 1, "at": time.time()})
        except _HaError as err:
            _ha.cfg["rolling"] = dict(rolling, n=rolling["n"] + 1)
            _ha_roll("failed", note="%s could not take over: %s. Nothing was changed." % (_ha_peer_name(), err), man=None)
        return
    if step in ("update1", "update2"):
        if not rolling["asked"]:
            if not _ha_contact():
                return
            before = peer["boot"]
            try:
                _ha_call("update", man=rolling["man"], version=rolling["version"])
            except _HaError as err:
                if time.time() - rolling["at"] > 120:
                    _ha_roll_fail("%s did not start its update: %s." % (_ha_peer_name(), err))
                return
            _ha_roll(step, asked=time.time(), before=before)
        elif not _ha_contact():
            if time.time() - rolling["asked"] > 3600:
                _ha_roll_fail("%s did not come back after its update." % _ha_peer_name())
        elif peer["version"] == rolling["version"] and not peer["trial"] and peer["synced"]:
            _ha_roll("agree" + step[-1])
        elif peer["update_error"]:
            _ha_roll_fail("%s could not install %s: %s." % (peer["name"], rolling["version"], peer["update_error"]))
        elif peer["boot"] != rolling["before"] and peer["version"] != rolling["version"] and not peer["trial"] and peer["up"] > 20:
            _ha_roll_fail("Version %s did not work on %s, which went back to %s." % (rolling["version"], peer["name"], peer["version"]))
        elif time.time() - rolling["asked"] > 3600:
            _ha_roll_fail("%s was not ready one hour after its update." % peer["name"])
        return
    problems = _ha_problems(deep=rolling["good"] == 0)
    with _ha.lock:
        good = rolling["good"] = 0 if problems else rolling["good"] + 1
    if good < 3:                # three times in a row, so that a server that keeps restarting does not pass
        if time.time() - rolling["at"] > 1800:
            _ha_roll_fail("%s is not ready after its update: %s." % (_ha_peer_name(), "; ".join(problems) or "it keeps changing"))
        return
    if step == "agree1":
        if _f20_waits_for() and time.time() - rolling["at"] < 86400:
            return              # work that began on this server is finished first; meanwhile everything stays usable
        try:
            _ha_handover(1800, rolling={**rolling, "step": "update2", "n": rolling["n"] + 1, "at": time.time(), "good": 0, "asked": None})
        except _HaError as err:
            _ha.cfg["rolling"] = dict(rolling, n=rolling["n"] + 1)
            _ha_roll_fail("The updated server could not become active: %s." % err)
        return
    _ha_roll("done", man=None)
    _f20_auto_note(problem="")
    log_event(_f20_owner_name(), "ha.update", version=rolling["version"], ok=1, step="done")


def _ha_op_update(man, version):
    if _ha_active():
        raise _HaError("this server is active")
    if VERSION == version:
        return True
    _ha.update_error = ""

    def work():
        _ha.busy = "updating"
        try:
            err = _f20_stage(man=man)[0]
            pair = None
            if err is None:
                err, pair = _f20_staged()
            if err is None:
                err, info = _f20_prepare(*pair)
            if err is None:
                _f20_restart(info["stamp"])
        except Exception as problem:
            log.exception("HA: the update failed")
            err = type(problem).__name__
        _ha.busy, _ha.update_error = "", err or "it did not restart"
    _ha_th.Thread(target=work, name="ha-update", daemon=True).start()
    return True


def _ha_auto_update(man, summ):
    """An update without a click, with two servers. Returns True if this server should go ahead alone."""
    failure = _ha_failure()
    if failure and summ["security"] and time.time() - failure["since"] > 86400:
        return True            # a known hole is worse than an update without the second server
    try:
        _ha_roll_start(man, summ["version"])
    except _HaError as err:
        _f20_auto_note(problem="Version %s waits: %s." % (summ["version"], err), last_look=time.time() - _F20_EVERY + 1800)
    return False


# Connecting two servers ---

def _ha_addresses():
    found = re.findall(r"inet (\d+\.\d+\.\d+\.\d+)/", _ha_ip("-o", "-4", "addr", "show") or "")
    if not found:              # no program "ip": the address that this server uses towards others
        with contextlib.suppress(OSError), _ha_socket.socket(_ha_socket.AF_INET, _ha_socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))      # sends nothing
            found = [s.getsockname()[0]]
    return [a for a in found if not a.startswith(("127.", "169.254."))]


def _ha_clean_addresses(value):
    out = []
    for text in value if isinstance(value, list) else str(value or "").replace(",", " ").split():
        host, port = _ha_split(str(text).strip())
        if not re.fullmatch(r"[A-Za-z0-9.:_-]{1,253}", host) or not 0 < port < 65536:
            raise _HaError("“%s” is not an address" % text)
        out.append("%s:%d" % ("[%s]" % host if ":" in host else host, port))
    if not 1 <= len(out) <= 4:
        raise _HaError("one to four addresses are needed")
    return out


def _ha_new_code(name, addresses):
    """The first server makes a code. It holds a key that is good for one server and 15 minutes."""
    if _ha_on():
        raise _HaError("this server already has a second one")
    if not VAULT_CRYPTO_OK:
        raise _HaError("the Python package cryptography is missing")
    addresses, key = _ha_clean_addresses(addresses), os.urandom(32)
    _ha.pair = {"key": key, "until": time.monotonic() + _HA_PAIR_TIME, "name": name, "links": addresses}
    _ha_must_listen()
    return "NOIR-HA1-" + base64.urlsafe_b64encode(json.dumps({"k": base64.b64encode(key).decode(), "a": addresses}).encode()).decode().rstrip("=")


def _ha_must_listen():
    try:
        _ha_listen()
    except OSError as err:
        raise _HaError("cannot listen on port %d: %s" % (HA_PORT, err.strerror)) from None


def _ha_listen_loop():
    """At the start. A port that is taken must not keep NOIR from starting."""
    while True:
        try:
            _ha_listen()
            return
        except OSError as err:
            _ha.error = "The second server cannot reach this one: port %d cannot be used (%s)." % (HA_PORT, err.strerror)
            log.error("HA: %s", _ha.error)
        time.sleep(15)


def _ha_new_config(**more):
    return {"epoch": 0, "since": time.time(), "planned": True, "settings": dict(_HA_SETTINGS), "rev": 1, "offer": None, "failure": None,
            "rolling": None, **more}


def _ha_accept(args):
    """The second server came with the code."""
    pair = _ha.pair
    if args["oldest"] > HA_PROTO or args["proto"] < HA_PROTO_OLDEST or args["data"] != HA_DATA:
        return {"error": "both servers need the same version (here %s, there %s)" % (VERSION, args["version"])}
    key = pair.setdefault("final", base64.b64encode(os.urandom(32)).decode())
    mine = pair.setdefault("id", os.urandom(8).hex())
    _ha.cfg = _ha_new_config(id=mine, node=1, name=pair["name"], key=key, role="active", epoch=1,
                             peer={"id": args["id"], "name": args["name"], "links": args["links"]})
    _ha_save()
    _ha_threads()
    log_event(_f20_owner_name(), "ha.paired", name=args["name"])
    return {"key": key, "id": mine, "name": pair["name"], "settings": _ha.cfg["settings"]}


def _ha_join(code, name, addresses):
    """This server becomes the second one. Everything on it is replaced (a snapshot is made first)."""
    if _ha_on():
        raise _HaError("this server already has a second one")
    if not VAULT_CRYPTO_OK:
        raise _HaError("the Python package cryptography is missing")
    try:
        text = code.strip().removeprefix("NOIR-HA1-")
        data = json.loads(base64.urlsafe_b64decode(text + "=" * (-len(text) % 4)))
        key, targets = base64.b64decode(data["k"]), _ha_clean_addresses(data["a"])
    except (ValueError, KeyError, TypeError):
        raise _HaError("this is not a complete code") from None
    mine, links, problem = os.urandom(8).hex(), _ha_clean_addresses(addresses), None
    for target in targets:
        try:
            answer = _ha_exchange(target, key, {"op": "join", "args": {
                "id": mine, "name": name, "links": links, "version": VERSION, "proto": HA_PROTO, "oldest": HA_PROTO_OLDEST, "data": HA_DATA}},
                b"", 10)[0]["ok"]
            break
        except _HaError as err:
            problem = err
    else:
        raise _HaError("%s. Is the code older than 15 minutes, or does a firewall block port %d?" % (problem, HA_PORT))
    if answer.get("error"):
        raise _HaError(answer["error"])
    _ha.cfg = _ha_new_config(id=mine, node=2, name=name, key=answer["key"], role="standby", settings=answer["settings"], rev=0,
                             peer={"id": answer["id"], "name": answer["name"], "links": targets})
    _ha_save()


def _ha_leave():
    """Separates the servers. Both keep their data, and this one goes on alone."""
    with contextlib.suppress(_HaError):
        _ha_call("left", timeout=5)
    _ha_address(False, announce=False) if not _ha_active() else None
    HA_FILE.unlink(missing_ok=True)
    _ha_later(_ha_left)


def _ha_op_left():
    if not _ha_active():
        _ha_become("standby", _ha.cfg["epoch"], planned=True, why="separated")
    HA_FILE.unlink(missing_ok=True)
    _ha_later(_ha_left)
    return True


def _ha_left():
    time.sleep(1)
    _ha.cfg = None
    for path in _HA_DBS.values():
        _ha_forget(path())
    _ha_restart()


def _ha_op_merged(tops):
    """The active server has taken in everything up to these numbers. Only now its own versions may come back here."""
    _ha_ack(tops)
    _ha.cfg["offer"] = None
    _ha_save()
    return True


def _ha_op_stat(path):
    with _ha_db("c") as db:
        row = db.execute("SELECT size,sha,mode FROM ha_files WHERE path=?", (path,)).fetchone()
    return list(row) if row else None


_HA_OPS = {"beat": _ha_op_beat, "pull": _ha_op_pull, "mark": _ha_op_mark, "file": _ha_op_file, "stat": _ha_op_stat, "schema": _ha_op_schema,
           "digest": _ha_digest, "chat": _ha_op_chat, "changes": _ha_op_changes, "merged": _ha_op_merged, "can": _ha_op_can,
           "take": _ha_op_take, "handover": _ha_op_handover, "update": _ha_op_update, "left": _ha_op_left}


# Settings page and command line ---

def _ha_change(values):
    out = {}
    for key, value in values.items():
        if key not in _HA_SETTINGS:
            raise _HaError("unknown setting %s" % key)
        kind = type(_HA_SETTINGS[key])
        if type(value) is not kind:
            raise _HaError("%s has the wrong form" % key)
        limits = {"after": (5, 600), "delay": (0, 1440), "repair": (1, 50), "prefer": (0, 2)}.get(key)
        if limits and not limits[0] <= value <= limits[1]:
            raise _HaError("%s must be between %d and %d" % (key, *limits))
        if key == "takeover" and value not in ("manual", "auto"):
            raise _HaError("takeover must be manual or auto")
        if key == "witness" and value:
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,253}(:\d{1,5})?", value):
                raise _HaError("the witness must be an address, like 192.168.1.1:8472")
            value = value if ":" in value else value + ":8472"
        if key == "address" and value and not re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}/([12]?\d|3[0-2])", value):
            raise _HaError("the shared address must look like 192.168.1.50/24")
        if key == "devices" and (len(value) > 10 or any(not isinstance(d, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.:_-]{0,253}", d) for d in value)):
            raise _HaError("the devices must be addresses, like 192.168.1.1 or 192.168.1.2:443")
        if key == "hook" and value and not (os.path.isabs(value) and os.access(value, os.X_OK)):
            raise _HaError("%s is not a program that NOIR may start on this server" % value)
        out[key] = value
    merged = {**_ha.cfg["settings"], **out}
    if merged["takeover"] == "auto" and not merged["witness"] and not (merged["last"] and merged["devices"]):
        raise _HaError("taking over by itself needs a witness, or devices that show that the network is there")
    with _ha.lock:
        if out.get("address", _ha_set("address")) != _ha_set("address") and _ha_active():
            _ha_address(False)
        _ha.cfg["settings"], _ha.cfg["rev"] = merged, _ha.cfg["rev"] + 1
        _ha_save()
    _ha.error = ""


def _ha_status(u):
    """What the settings page shows."""
    owner = u["role"] == "owner"
    out = {"on": _ha_on(), "names": [_ha_socket.gethostname()[:40]], "addresses": _ha_addresses(), "port": HA_PORT, "error": _ha.error}
    if not _ha_on():
        return {**out, "code": bool(_ha.pair and time.monotonic() < _ha.pair["until"])}
    with _ha_db("c") as db:
        questions = [dict(zip(("id", "ts", "label", "kept", "user"), r)) for r in db.execute(
            "SELECT id,ts,label,kept,username FROM ha_conflicts WHERE state='open' AND (username=? OR (?=1 AND username=''))"
            " ORDER BY ts DESC LIMIT 200", (u["username"], int(owner)))]
        told = [r[0] for r in db.execute("SELECT label FROM ha_conflicts WHERE state='told' AND (username=? OR (?=1 AND username=''))"
                                         " ORDER BY ts DESC LIMIT 50", (u["username"], int(owner)))]
        splits = [{"ended": e, **json.loads(s)} for e, s in db.execute(
            "SELECT ended,summary FROM ha_splits ORDER BY ended DESC LIMIT 5")] if owner else []
    out.update(questions=questions, told=told, splits=splits)
    if not owner:
        return {k: out[k] for k in ("on", "questions", "told")}
    now, witness = time.monotonic(), _ha.witness
    mine = _ha_state()
    peer = _ha.peer or {}
    tops = peer.get("tops")
    waiting = sum(max(0, t - _ha.peer_cursor.get(n, 0)) for n, t in mine["tops"].items()) if _ha_active() else \
        sum(max(0, tops[n] - self_) for n, self_ in _ha_cursors().items()) if tops else None
    hidden = ("settings", "rolling", "tops")
    out.update(me={k: v for k, v in mine.items() if k not in hidden}, peer={"name": _ha_peer_name(), **{k: v for k, v in peer.items() if k not in hidden}},
               contact=_ha_contact(), links=[{"address": a, "ok": now - _ha.heard.get(a, -1e9) < 5} for a in _ha.cfg["peer"]["links"]],
               settings=_ha.cfg["settings"], since=_ha.cfg["since"], failure=_ha_failure(), waiting=waiting, busy=_ha.busy or peer.get("busy", ""),
               address_ok=_ha.address_ok, waits=_ha_waits(),
               witness={"on": bool(_ha_set("witness")), "ok": bool(witness) and now - witness["at"] < 10, "holder": witness.get("holder")},
               rolling={k: v for k, v in (_ha.cfg.get("rolling") or {}).items() if k in ("step", "version", "note", "at", "first")} or None,
               snapshots=len(list(_F20_BACKUPS.glob("ha-*"))))
    return out


def _ha_cursors():
    out = {}
    for name in _HA_DBS:
        with _ha_db(name) as db:
            out[name] = int(_ha_get(db, "cursor", 0))
    return out


def _ha_route_get(h):
    u = h._need_user()
    if u:
        h._json(200, _ha_status(dict(u)))


def _ha_route_post(h, path):
    u = h._need_user()
    if not u:
        return
    owner, action = u["role"] == "owner", path[len("/api/ha/"):]
    if not owner and action != "choose":
        h._json(403, {"error": "owner only"})
        return
    d = h._json_object_body()
    if d is None:
        return
    name = " ".join(str(d.get("name") or _ha_socket.gethostname()).split())[:40]
    out, restart = {"ok": True}, False
    try:
        if action == "code":
            out["code"] = _ha_new_code(name, d.get("addresses"))
        elif action == "join":
            if d.get("confirm") is not True:
                raise _HaError("please confirm that everything on this server is replaced")
            _ha_must_listen()
            _ha_join(str(d.get("code") or ""), name, d.get("addresses"))
            _ha_threads()
        elif not _ha_on():
            raise _HaError("there is no second server")
        elif action == "settings":
            _ha_change(d.get("settings") or {})
        elif action == "takeover":
            _ha_take_over()
        elif action == "handover":
            _ha_later(_ha_handover, 120)
        elif action == "choose":
            _ha_choose(str(d.get("id") or ""), u["username"], owner, d.get("swap") is True)
        elif action == "witness":
            out["key"] = _ha_witness_key().hex()
        elif action == "forget-snapshots":
            for folder in _F20_BACKUPS.glob("ha-*"):
                shutil.rmtree(folder, ignore_errors=True)
        elif action == "seen":
            _ha.error = ""
            if (_ha.cfg.get("rolling") or {}).get("step") == "failed":
                _ha_roll("done")
            with _ha_write("c") as db:
                db.execute("UPDATE ha_conflicts SET state='done' WHERE state='told' AND username IN ('', ?)", (u["username"],))
        elif action == "leave":
            _ha_leave()
        else:
            h._json(404, {"error": "not found"})
            return
    except _HaError as err:
        h._json(409, {"error": str(err)[:1].upper() + str(err)[1:]})
        return
    h._json(200, out)


def _ha_cli(argv):
    """--ha-join CODE ADDRESS..., --ha-status, --ha-forget. For a server without a browser, with NOIR stopped."""
    _ha_load()
    if "--ha-join" in argv:
        rest = argv[argv.index("--ha-join") + 1:]
        if not rest:
            return "--ha-join needs the code from the first server, and the addresses of this one"
        try:
            _ha_join(rest[0], _ha_socket.gethostname()[:40], rest[1:] or _ha_addresses()[:4])
        except _HaError as err:
            return "It did not work: %s" % err
        print("Connected. Start NOIR on this server now; it then copies everything.")
    elif "--ha-status" in argv:
        print(json.dumps({k: _ha.cfg[k] for k in ("name", "role", "epoch", "failure", "offer")} if _ha.cfg else {"on": False}))
    else:
        HA_FILE.unlink(missing_ok=True)
        for path in _HA_DBS.values():
            _ha_forget(path())
        print("This server stands alone now.")
    return 0

HELP_INDEX.append(("ha", "Two servers (high availability)", "a second server that takes over, the witness, merging, scheduled tasks and updates"))
HELP_BODIES["ha"] = """
<p>Two NOIR servers work as one. The <b>active</b> one serves everyone. The other one <b>stands by</b> with a complete copy
and can take over. Both need the same version for the first contact, and the Python package <code>cryptography</code>.
This is for your own network or VPN, not for the open internet.</p>
<h2>Set it up</h2>
<ol>
<li>Install NOIR on the second machine. Copy the <b>vault key</b> there by hand (for example <code>/run/cairn-vault.key</code>, the way
you stage it on the first one). NOIR never sends it. Without it, the second server cannot open saved passwords and may not take over
in a planned change, and the keys of AI services are not encrypted.</li>
<li>Open port <b>8471 (TCP)</b> between the two servers, and only there.</li>
<li>On the server with your data: Settings, High availability. Enter its addresses, fastest first (a direct cable, then the
network). NOIR uses the next path when one fails. Press "Make a code". It is good for one server and 15 minutes.</li>
<li>On the second server: enter its own addresses and the code. <b>Everything on it is replaced</b>; a snapshot is made first.
Without a browser: stop NOIR there and run <code>cairn.py --ha-join CODE ADDRESS ADDRESS</code>.</li>
</ol>
<p>Copied: chats, accounts, sign-ins, settings, providers, connections, saved passwords (sealed), memories, skills, files, tasks and usage.
Not copied: the vault key, certificates, the log of events and the plan for automatic backups.</p>
<h2>One address for both</h2>
<p>Choose one of these:</p>
<ul>
<li><b>A proxy</b>, such as Caddy or HAProxy, in front of both. <code>/health/active</code> answers 200 only on the active server.
In Caddy: <code>reverse_proxy 10.0.0.1:8470 10.0.0.2:8470 { lb_policy first
health_uri /health/active
health_interval 2s }</code></li>
<li><b>A shared address</b> that NOIR moves. It needs the right to change addresses: in the systemd service
<code>AmbientCapabilities=CAP_NET_ADMIN</code>, and the package <code>iputils-arping</code>. Everything that NOIR starts gets this
right, too, also commands of the AI. If you do not want that, use a proxy or your own program.</li>
<li><b>Your own program</b>. NOIR starts it with <code>active</code> or <code>standby</code> after each change, for example to
change a DNS entry.</li>
</ul>
<h2>The witness</h2>
<p>When two servers lose contact, neither can know whether the other one is off or only the connection is broken. A third device
answers that. The witness is a tiny program without any data of yours. It runs on almost anything: OPNsense, OpenWrt, a
Raspberry Pi, Windows. The folder <code>witness</code> of NOIR has it, with a guide. It uses port <b>8472 (UDP)</b>.</p>
<p>Without a witness, or when it is silent as well, a server can still take over if one of the devices that you name answers, for
example your router. That is right when the other server is off. If only the connection is broken, both may be active for a while.
Nothing gets lost then; see below.</p>
<h2>While the servers cannot see each other</h2>
<p>Whoever is active keeps serving and saving. If both are, both do. NOIR makes a snapshot when contact is lost and again before
the merge (<code>backups/ha-...</code>, the last six). When they meet again:</p>
<ul>
<li>Different chats and new messages are put together.</li>
<li>A chat that went on in both places becomes two chats, both with the shared beginning.</li>
<li>If both changed the same memory, skill, setting or prompt, the newer version counts. You find the other one in Settings,
"After a merge", and can take it instead. Everyone sees only their own.</li>
<li>What was deleted on one side and changed on the other is kept.</li>
<li>Rights are merged to the safe side: a sign-out, a blocked account or a withdrawn share counts, wherever it happened.</li>
</ul>
<p>If you never want two versions, choose "Only the server that the witness names may save". Then one of them stops saving until they
meet again.</p>
<h2>Fast or safe</h2>
<p><b>Fast</b> answers at once and copies right after. If the active server dies in exactly that moment, the last seconds can be missing
until it is back; then they are merged. <b>Safe</b> answers only after both have saved. If the second server does not react within
five seconds, NOIR goes on and tells you.</p>
<h2>Scheduled tasks</h2>
<p>They run on the active server. A server that took over after a failure waits an hour (you can change it), in case the other one
still runs them. For each task you can choose: run on both, run only during a failure (for repairs), do not wait, and what happens if
its time passed meanwhile. The AI can be told in the task that there is a failure and that the other server may be doing the same.
"Test as if a server had failed" runs a task with this note. An answer that was being written when a server died is not continued.</p>
<h2>Updates</h2>
<p>With two servers, updates run one after the other, also when you press the button:</p>
<ol>
<li>NOIR checks that the second server can take over. It becomes active.</li>
<li>The first server updates itself and passes its test.</li>
<li>When both agree that it works and has everything, it becomes active again.</li>
<li>The second server updates itself and is checked in the same way.</li>
</ol>
<p>If a step fails, the updated server goes back to its old version, the good one stays or becomes active, and you get a message.
While the second server does not answer, updates wait. Only a security update goes ahead alone after a day.</p>
<p>For a while the two servers have different versions, and maybe different databases. A newer server understands the older one. What
the older one cannot store waits on the newer server and is copied after the update.</p>
<h2>Backups</h2>
<p>A second server is not a backup: what you delete is deleted on both. Keep your backups. If you restore one on the active server, the
second server gets a complete new copy.</p>
<h2>Command line, with NOIR stopped</h2>
<p><code>--ha-status</code> shows the role. <code>--ha-forget</code> makes a server stand alone again and keeps its data.</p>
"""
