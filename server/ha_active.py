# Two servers: who is active. A part of NOIR: noir.py says how the parts belong together.

# Asking for changes, all the time and in both directions ---

def _ha_sync_step():
    """One round. Returns seconds to wait before the next one."""
    if not _ha_on() or not _ha_contact() or not _ha.peer:
        return 0.5
    for name in _HA_DBS:
        _ha_track(name)
    lead, peer = _ha_active(), _ha.peer
    if not lead and _ha.cfg.get("offer"):
        if _ha.cfg["offer"] == "wait" and _f20_quiet():      # answers that are still being written belong to it as well
            _ha_snapshot("before-merge")
            _ha_scan(True)
            _ha.cfg["offer"] = "ready"
            _ha_save()
        return 1
    if peer["role"] == ("active" if lead else "standby"):
        return 1               # who is active is not settled yet
    if peer["data"] > HA_DATA:
        return 2               # this server waits for its update; the other one keeps everything for it
    if lead and peer.get("offer"):
        if peer["offer"] == "ready":
            _ha_tell_schema()
            _ha_merge()
        return 1
    known, after = {}, {}
    for name in _HA_DBS:
        with _ha_db(name) as db:
            known[name], after[name] = _ha_get(db, "peer_gen"), int(_ha_get(db, "cursor", 0))
    _ha_tell_schema(known, after)
    parts = _ha_call("pull", timeout=25, after=after, gens=known, wait=0 if _ha.settling else 8)[0]
    if _ha_active() != lead or _ha.cfg.get("offer"):
        return 0
    for name in ("u", "c"):
        part = parts[name]
        if part["gen"] != known[name] or part["lost"]:
            if lead:           # a new second server: what it had before does not count
                with _ha_write(name) as db:
                    _ha_put_state(db, "peer_gen", part["gen"])
                    _ha_put_state(db, "cursor", part["top"])
            else:
                _ha_full(name, part["gen"])
            continue
        if part["changes"] or part["next"] != after[name]:
            _ha_apply(name, part, lead)
        with _ha_db(name) as db:
            full, cursor = _ha_get(db, "full"), int(_ha_get(db, "cursor", 0))
        if name in _ha.settling:
            if _ha.settling[name] is None:         # up to here are the rows that were sent once more
                _ha.settling[name] = part["top"]
            if cursor >= _ha.settling[name]:
                del _ha.settling[name]
                _ha_settled(name)
        if full is not None and cursor >= int(full):
            _ha_full_end(name)
    return 0


def _ha_op_changes(name, after):
    return _ha_changes(name, after)


def _ha_full(name, gen):
    """Starts a complete copy. What is here and not there goes away at the end."""
    if not _ha.cfg.get("copied"):
        _ha_snapshot("before-copy")
        _ha.cfg["copied"] = True
        _ha_save()
    top = _ha_call("mark", timeout=600, name=name)[0]
    with _ha_write(name) as db:
        db.execute("DELETE FROM ha_log")
        db.execute("DELETE FROM ha_seen")
        for key, value in (("full", top), ("peer_gen", gen), ("cursor", 0)):
            _ha_put_state(db, key, value)
    log.info("HA: a complete copy starts (%s)", name)


def _ha_full_end(name):
    with _ha.files_lock, _ha_write(name, applying=True) as db:
        for table, (_, key) in _ha_tables(name, db).items():
            db.execute('DELETE FROM "%s" WHERE NOT EXISTS(SELECT 1 FROM ha_seen WHERE tbl=? AND key=%s)'
                       % (table, _ha_keys(key, '"%s".' % table)), (table,))
        if name == "c":
            seen = {json.loads(k)[0] for (k,) in db.execute("SELECT key FROM ha_seen WHERE tbl='file'")}
            for path in [p for p in _ha.files or () if p not in seen]:
                _ha_place(db, path, None)
            _VAULT_KCV_PATH.unlink(missing_ok=True)      # the copied secrets were sealed with the key of the other server
            _VAULT_KCV_NEG.clear()
        db.execute("DELETE FROM ha_seen")
        _ha_put_state(db, "full", None)
        left = name == "u"
    if name == "u":
        with _ha_db("c") as db:
            left = _ha_get(db, "full") is not None or _ha_get(db, "peer_gen") is None
    else:
        with _ha_db("u") as db:
            left = _ha_get(db, "full") is not None or _ha_get(db, "peer_gen") is None
    log.info("HA: the complete copy is done (%s)", name)
    if not left:               # who the owner is, and much more, is read only at the start
        _ha_restart()


def _ha_restart():
    log.info("HA: restarting with the copied data")
    _f22_reexec()


# What the servers tell each other every second ---

def _ha_behind():
    """What is still missing here: "" for nothing, or a short text."""
    for name in _HA_DBS:
        with _ha_db(name) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='ha_state'").fetchone() or _ha_get(db, "peer_gen") is None:
                return "the first copy has not started"
            if _ha_get(db, "full") is not None:
                return "the complete copy is still running"
            if int(_ha_get(db, "cursor", 0)) < _ha.peer.get("tops", {}).get(name, 0):
                return "some changes are still on their way"
    return ""


def _ha_state():
    cfg = _ha.cfg
    for name in _HA_DBS:
        _ha_track(name)
    return {"id": cfg["id"], "node": cfg["node"], "name": cfg["name"], "role": cfg["role"], "epoch": cfg["epoch"],
            "version": VERSION, "proto": HA_PROTO, "oldest": HA_PROTO_OLDEST, "data": HA_DATA, "boot": _ha.boot,
            "up": int(time.monotonic() - _ha.started), "tops": _ha_tops(), "synced": not _ha_behind(), "behind": _ha_behind(),
            "schema": [_ha.schema.get(name) for name in _HA_DBS], "offer": cfg.get("offer") or "", "trial": _F20_TRIAL.exists(), "update_error": _ha.update_error, "busy": _ha.busy,
            "error": _ha.error, "settings": cfg["settings"], "rev": cfg["rev"], "rolling": cfg.get("rolling"), "vault": _keys_mark()}


def _ha_op_beat(state):
    _ha_heard(state)
    return _ha_state()


def _ha_heard(state):
    """The other server's word. If both are active, exactly one of them steps down."""
    with _ha.lock:
        cfg = _ha.cfg
        if not cfg or not cfg.get("peer") or state["id"] != cfg["peer"]["id"]:
            return
        _ha.peer = state
        changed = False
        if state["rev"] > cfg["rev"]:
            cfg["settings"] = {k: v for k, v in state["settings"].items() if k in _HA_SETTINGS}
            cfg["rev"], changed = state["rev"], True
        if (state.get("rolling") or {}).get("n", 0) > (cfg.get("rolling") or {}).get("n", 0):
            cfg["rolling"], changed = state["rolling"], True
        if state["name"] != cfg["peer"]["name"]:
            cfg["peer"]["name"], changed = state["name"], True
        if changed:
            _ha_save()
        if cfg["role"] == state["role"] == "active" and (state["epoch"], state["node"]) > (cfg["epoch"], cfg["node"]):
            _ha_become("standby", state["epoch"], offer="wait", why="the other server took over in the meantime")


def _ha_beat_loop(link):
    while _ha_on() and link in _ha.cfg["peer"]["links"]:
        start = time.monotonic()
        try:
            state = _ha_call("beat", timeout=4, link=link, state=_ha_state())[0]
            _ha.heard[link] = time.monotonic()
            _ha_heard(state)
        except _HaError as err:
            log.debug("HA: %s", err)
        except Exception:
            log.exception("HA: the beat over %s failed", link)
        time.sleep(max(0.1, start + 1 - time.monotonic()))


# The witness (witness/noir_witness.c) ---

def _ha_witness_key(key=None):
    return hmac.new(key or _ha_key(), b"NOIR-HA witness", hashlib.sha256).digest()


def _ha_witness(kind, epoch=0):
    """1 looks who is active, 2 claims or keeps, 3 releases. Returns {"yours", "holder", "epoch"} or None if it is silent."""
    if not _ha_set("witness"):
        return None
    key = _ha_witness_key()
    with _ha.witness_lock, contextlib.suppress(OSError):
        target = _ha_socket.getaddrinfo(*_ha_split(_ha_set("witness")), _ha_socket.AF_INET, _ha_socket.SOCK_DGRAM)[0][4]
        with _ha_socket.socket(_ha_socket.AF_INET, _ha_socket.SOCK_DGRAM) as s:
            s.settimeout(1)
            for _ in range(4):
                nonce = os.urandom(16)
                _ha.witness_number = max(getattr(_ha, "witness_number", 0) + 1, time.time_ns() // 1000)
                text = _ha_struct.pack(">6sBBQQ16s16sQ", b"NOIRW1", kind, _ha.cfg["node"], epoch, _ha.witness_number,
                                       _ha.witness_boot or b"\0" * 16, nonce, 0)
                try:
                    s.sendto(text + hmac.new(key, text, hashlib.sha256).digest(), target)
                    end = time.monotonic() + 1
                    while time.monotonic() < end:
                        data = s.recv(200)
                        if len(data) == 96 and hmac.compare_digest(hmac.new(key, data[:64], hashlib.sha256).digest(), data[64:]) \
                                and data[:6] == b"NOIRW2" and data[40:56] == nonce:
                            break
                    else:
                        continue
                except OSError:
                    continue
                _, answer, holder, number, more, boot, _, _ = _ha_struct.unpack(">6sBBQQ16s16sQ", data[:64])
                if answer == 0x84:
                    _ha.witness_boot = boot
                elif answer == 0x85:
                    _ha.witness_number = more
                else:
                    _ha.witness = {"yours": answer == 0x82, "holder": holder, "epoch": number, "at": time.monotonic()}
                    return _ha.witness
    return None


def _ha_reachable(device):
    """Does something in the network around this server still answer? A refused connection is an answer, too."""
    host, _, port = device.rpartition(":")
    if host and port.isdigit():
        try:
            _ha_socket.create_connection((host, int(port)), 2).close()
            return True
        except ConnectionRefusedError:
            return True
        except OSError:
            return False
    try:
        return _ha_sp.run(["ping", "-c", "1", "-W", "2", "--", device], capture_output=True, timeout=5).returncode == 0
    except (OSError, _ha_sp.SubprocessError):
        return False


# The shared address ---

def _ha_ip(*args):
    for start in ([], ["sudo", "-n"]):
        with contextlib.suppress(OSError, _ha_sp.SubprocessError):
            done = _ha_sp.run([*start, "ip", *args], capture_output=True, text=True, timeout=10)
            if done.returncode == 0:
                return done.stdout
    return None


def _ha_address(up, announce=False):
    """Takes the shared address or gives it back, and starts the owner's program after a change."""
    address, hook = _ha_set("address"), _ha_set("hook")
    if address:
        plain = address.split("/")[0]
        here = " %s/" % plain in (_ha_ip("-o", "-4", "addr", "show") or "")
        if here != up:
            route = re.search(r" dev (\S+)", _ha_ip("-o", "-4", "route", "get", plain) or "") if up else \
                re.search(r"\d+: (\S+) +inet %s/" % re.escape(plain), _ha_ip("-o", "-4", "addr", "show") or "")
            done = route and _ha_ip("addr", "add" if up else "del", address if "/" in address else address + "/32", "dev", route.group(1))
            _ha.address_ok = done is not None and bool(route)
            if up and _ha.address_ok:
                # Tells the switch and the phones that the address lives here now.
                for start in ([], ["sudo", "-n"]):
                    with contextlib.suppress(OSError, _ha_sp.SubprocessError):
                        if _ha_sp.run([*start, "arping", "-c", "3", "-U", "-I", route.group(1), plain], capture_output=True, timeout=8).returncode == 0:
                            break
            if not _ha.address_ok:
                _ha.error = "The address %s could not be %s. NOIR needs the right to change addresses (see the help)." % (
                    plain, "taken" if up else "given back")
        else:
            _ha.address_ok = True
    if hook and announce:
        try:
            _ha_sp.Popen([hook, "active" if up else "standby"], stdin=_ha_sp.DEVNULL, stdout=_ha_sp.DEVNULL, stderr=_ha_sp.DEVNULL)
        except OSError as err:
            _ha.error = "The program %s did not start: %s" % (hook, err.strerror)


# Who is active ---

def _ha_become(role, epoch, planned=False, offer=None, why=""):
    with _ha.lock:
        cfg = _ha.cfg
        cfg.update(role=role, epoch=epoch, since=time.time(), planned=planned)
        if offer:
            cfg["offer"] = offer
        _ha_save()
    log.warning("HA: this server is now %s (epoch %d): %s", role, epoch, why)
    _ha.steady = 0.0
    if role == "active":
        with contextlib.suppress(sqlite3.Error):
            with _ha_db("c") as db:
                _ha_count_uploads(db)
            if not planned:      # numbers that the other server may be giving out right now
                with _ha_db("u") as db:
                    db.execute("UPDATE sqlite_sequence SET seq=seq+1000000 WHERE name='share_approvals'")
        reload_identity()
    _ha_address(role == "active", announce=True)
    log_event(_f20_owner_name(), "ha.role", role=role, epoch=epoch, why=why)


def _ha_problems(deep=False):
    """Why the other server cannot take over right now. An empty list means that it can."""
    if not _ha_contact() or not _ha.peer:
        return ["%s does not answer" % _ha_peer_name()]
    end = time.monotonic() + 10       # while people write, it is always a moment behind
    while not _ha.peer["synced"] and _ha.peer["behind"].startswith("some") and time.monotonic() < end:
        time.sleep(0.5)
    peer = _ha.peer
    out = []
    if peer["proto"] < HA_PROTO_OLDEST or HA_PROTO < peer["oldest"]:
        out.append("the two versions do not understand each other")
    if peer["data"] < HA_DATA:
        out.append("%s has an older database and gets no copy until it is updated" % peer["name"])
    if peer["offer"]:
        out.append("changes from %s still have to be merged" % peer["name"])
    if not peer["synced"]:
        out.append("%s is not up to date: %s" % (peer["name"], peer["behind"]))
    if out:
        return out
    key = _vault_master_key() if VAULT_CRYPTO_OK else None
    return _ha_call("can", timeout=300, kcv=_vault_kcv(key) if key else None, deep=deep)[0]


def _ha_op_can(kcv, deep):
    """This server looks at itself: could it take over?"""
    out, name = [], _ha.cfg["name"]
    if _F20_TRIAL.exists():
        out.append("%s is still testing its update" % name)
    if kcv:
        key = _vault_master_key()
        if key is None or _vault_kcv(key) != kcv:
            out.append("%s does not have the vault key, so saved passwords would not open" % name)
    if shutil.disk_usage(STATE).free < 512 * 1024 * 1024:
        out.append("%s has less than 512 MB of free disk space" % name)
    if not _f20_answers():
        out.append("the website of %s does not answer" % name)
    if deep:
        for path in _HA_DBS.values():
            with contextlib.closing(sqlite3.connect(path(), timeout=60)) as db:
                if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                    out.append("a database of %s is damaged" % name)
    return out


def _ha_handover(limit, deep=False, rolling=None):
    """Gives the active role to the other server without losing anything. Raises _HaError and stays active if that is not possible."""
    if not _ha.moving.acquire(blocking=False):
        raise _HaError("a change is running already")
    try:
        if not _ha_active():
            raise _HaError("this server is not active")
        problems = _ha_problems(deep)
        if problems:
            raise _HaError("; ".join(problems))
        _ha.busy, _ha.draining = "waiting until no answer or task is running", True
        end = time.monotonic() + limit
        while not _f20_quiet():
            if time.monotonic() > end:
                raise _HaError("an answer, a task or a backup is still running")
            time.sleep(0.2)
        _ha.busy, _ha.frozen = "handing over", True
        with _ha.posts_free:
            _ha.posts_free.wait_for(lambda: _ha.posts == 0, 15)
        _ha_scan(True)
        if not _ha_wait_saved(120):
            raise _HaError("%s did not confirm the last changes" % _ha_peer_name())
        epoch, tops = _ha.cfg["epoch"] + 1, _ha_tops()
        if rolling:
            _ha.cfg["rolling"] = rolling
        _ha_become("standby", epoch, planned=True, why="handed over")
        _ha_witness(3, epoch)
        try:
            _ha_call("take", timeout=20, epoch=epoch, tops=tops, rolling=_ha.cfg["rolling"])
        except _HaError as err:
            end = time.monotonic() + 10
            while time.monotonic() < end:
                time.sleep(0.5)
                if _ha.peer.get("role") == "active" and _ha.peer["epoch"] >= epoch:
                    return
            if _ha.cfg["role"] == "standby":
                _ha_become("active", epoch + 1, planned=True, why="the other server did not take over")
            raise _HaError("%s did not take over: %s" % (_ha_peer_name(), err)) from None
    finally:
        _ha.draining = _ha.frozen = False
        _ha.busy = ""
        _ha.moving.release()


def _ha_op_take(epoch, tops, rolling):
    if _ha_active() and _ha.cfg["epoch"] == epoch:
        return True
    if _ha_active() or epoch <= _ha.cfg["epoch"] or _ha.cfg.get("offer"):
        raise _HaError("the roles have changed in the meantime")
    for name in _HA_DBS:
        with _ha_db(name) as db:
            if _ha_get(db, "full") is not None or int(_ha_get(db, "cursor", 0)) < tops[name]:
                raise _HaError("the copy is not complete")
    if rolling:                # it leads the update from here on, or must know that it has stopped
        _ha.cfg["rolling"] = rolling
    _ha_become("active", epoch, planned=True, why="planned change")
    _ha_witness(2, epoch)
    return True


def _ha_op_handover():
    """The owner pressed the button on the server that stands by."""
    _ha_later(_ha_handover, 120)
    return True


def _ha_later(work, *args):
    def run():
        try:
            work(*args)
        except _HaError as err:
            _ha.error = "The change did not happen: %s." % err
            log.warning("HA: %s", err)
        except Exception:
            log.exception("HA: %s failed", work.__name__)
    _ha_th.Thread(target=run, name="ha-work", daemon=True).start()


def _ha_take_over():
    """The owner decides that the other server is gone."""
    if _ha_active():
        raise _HaError("this server is active already")
    if _ha_contact() and _ha.peer.get("role") == "active":
        _ha_call("handover")
        return
    for name in _HA_DBS:
        with _ha_db(name) as db:
            if _ha_get(db, "peer_gen") is None or _ha_get(db, "full") is not None:
                raise _HaError("this server never got a complete copy")
    epoch = max(_ha.cfg["epoch"], _ha.peer.get("epoch", 0), _ha.witness.get("epoch", 0)) + 1
    _ha_become("active", epoch, why="taken over by hand")
    _ha_witness(2, epoch)


# Watching ---

def _ha_failure():
    return _ha.cfg.get("failure") if _ha_on() else None


def _ha_watch_step(count):
    cfg, contact, now = _ha.cfg, _ha_contact(), time.monotonic()
    active = cfg["role"] == "active"
    seen = _ha_witness(2 if active else 1, cfg["epoch"]) if _ha_set("witness") else None
    if active and seen and not seen["yours"] and seen["holder"] == 3 - cfg["node"] and seen["epoch"] > cfg["epoch"]:
        _ha_become("standby", seen["epoch"], offer="wait", why="the witness says that the other server is active")
        return
    if contact:
        if cfg.get("failure") and not cfg.get("offer") and not _ha.peer.get("offer") and _ha.peer["role"] != cfg["role"]:
            cfg["failure"] = None
            _ha_save()
            _ha.repairs.clear()
            with _ha_db("c") as db:
                db.execute("DELETE FROM ha_held WHERE tbl='usage'")
            log.warning("HA: both servers are in contact again")
            log_event(_f20_owner_name(), "ha.contact", ok=1)
    else:
        if not cfg.get("failure") and now - _ha.started > _ha_set("after"):
            cfg["failure"] = {"since": time.time()}
            _ha_save()
            log.error("HA: %s does not answer", _ha_peer_name())
            log_event(_f20_owner_name(), "ha.contact", ok=0)
            _ha_remember_usage()
            _ha_later(_ha_snapshot, "contact-lost")
    if not active and not contact and cfg.get("failure") and _ha_set("takeover") == "auto" and not cfg.get("offer"):
        _ha_automatic(seen)
    if not active and contact and _ha.peer["role"] == "standby" and not _ha.moving.locked():
        # A change of roles broke off half way. Whoever is further ahead continues.
        rank = lambda s: (not s.get("offer"), s["epoch"], -s["node"])
        _ha.steady = _ha.steady or now
        if now - _ha.steady > 15 and rank(cfg) > rank(_ha.peer) and not _ha_behind().startswith("the"):
            _ha_become("active", max(cfg["epoch"], _ha.peer["epoch"]) + 1, planned=True, why="no server was active")
    elif active and contact and _ha.peer.get("synced") and not _ha.peer.get("offer"):
        _ha.steady = _ha.steady or now
        back = _ha_set("back") and _ha_set("prefer") == _ha.peer["node"]
        if back and now - _ha.steady > 300 and not _ha_rolling() and not _ha.moving.locked() and count % 60 == 0:
            _ha_later(_ha_handover, 30)
    else:
        _ha.steady = 0.0
    if count % 10 == 0 and _ha_set("address"):
        _ha_address(_ha_active())


def _ha_automatic(seen):
    """The standby alone: may it take over?"""
    behind = _ha_behind()
    if behind.startswith("the"):         # no complete copy: never by itself
        return
    epoch = max(_ha.cfg["epoch"], _ha.peer.get("epoch", 0), (seen or {}).get("epoch", 0)) + 1
    if seen:
        answer = _ha_witness(2, epoch)
        if answer and answer["yours"]:
            _ha_become("active", epoch, why="the witness has not heard the other server either")
        return
    if _ha_set("last") and not behind and any(_ha_reachable(d) for d in _ha_set("devices")):
        _ha_become("active", epoch, why="the other server and the witness are silent, the network is there")


def _ha_remember_usage():
    """The usage counters as they were, so that both sides can be added up later."""
    with _ha_write("c") as db:
        info = _ha_tables("c", db).get("usage_days")
        if info and not db.execute("SELECT 1 FROM ha_held WHERE tbl='usage'").fetchone():
            for (key,) in db.execute("SELECT %s FROM usage_days" % _ha_keys(info[1])).fetchall():
                row = {k: v for k, v in _ha_row(db, "usage_days", info, key).items() if isinstance(v, int)}
                db.execute("INSERT INTO ha_held(tbl,key,v) VALUES('usage',?,?)", (key, json.dumps(row)))


def _ha_loop(name, step, pause):
    count = 0
    while True:
        wait = pause
        try:
            if _ha_on():
                wait = step(count)
                wait = pause if wait is None else wait
        except _HaError as err:
            log.debug("HA: %s: %s", name, err)
        except Exception:
            log.exception("HA: %s failed (continuing)", name)
            wait = max(pause, 3)
        count += 1
        time.sleep(wait)


def _ha_threads():
    """Everything that runs all the time. Called once this server has a second one."""
    if _ha.schema.get("threads"):
        return
    _ha.schema["threads"] = True
    shutil.rmtree(HA_TMP, ignore_errors=True)
    _ha_th.Thread(target=_ha_listen_loop, name="ha-listen", daemon=True).start()
    for name in _HA_DBS:
        _ha_track(name)
    for link in _ha.cfg["peer"]["links"]:
        _ha_th.Thread(target=_ha_beat_loop, args=(link,), name="ha-beat", daemon=True).start()
    for name, step, pause in (("copying", lambda n: _ha_sync_step(), 1), ("watching", _ha_watch_step, 1),
                              ("files", lambda n: _ha_scan(n % 30 == 0), 2), ("updating", lambda n: _ha_roll_step(), 3)):
        _ha_th.Thread(target=_ha_loop, args=(name, step, pause), name="ha-" + name, daemon=True).start()


def _ha_boot():
    """Before anything else starts: another server may have become active while this one was off."""
    _ha_load()
    if not _ha_on():
        return
    if not VAULT_CRYPTO_OK:
        _ha.error = "The Python package cryptography is missing, so the servers cannot talk to each other."
        return
    for name in _HA_DBS:
        _ha_track(name)
    for link in _ha.cfg["peer"]["links"]:
        with contextlib.suppress(_HaError):
            _ha_heard(_ha_call("beat", timeout=3, link=link, state=_ha_state())[0])
            break
    if _ha_active():
        seen = _ha_witness(2, _ha.cfg["epoch"])
        if seen and not seen["yours"] and seen["holder"] == 3 - _ha.cfg["node"] and seen["epoch"] > _ha.cfg["epoch"]:
            _ha_become("standby", seen["epoch"], offer="wait", why="the witness says that the other server is active")
    _ha_address(_ha_active(), announce=True)
    _ha_threads()


# What the rest of NOIR asks ---

_HA_STANDBY_OPEN = ("/health", "/login", "/logout", "/settings", "/api/login", "/api/logout")
_HA_WAITING = """<!DOCTYPE html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>NOIR</title>
<style>body{background:#05070b;color:#dbe7f5;font:16px system-ui;display:grid;place-items:center;min-height:100vh;margin:0}
main{max-width:440px;padding:24px}h1{color:#00e5ff;font-size:20px;letter-spacing:.2em}a{color:#00e5ff}</style></head>
<body><main><h1>N.O.I.R.</h1><p>%s stands by. %s is active, please use its address.</p>
<p>Everything you save there arrives here within seconds.</p><p><a href="settings#two-servers">Settings of this server</a></p></main></body></html>"""


def _ha_gate(h, write):
    """Answers a request that this server should not serve now. Returns True if it did."""
    path = h._clean_route().split("?")[0]
    active, contact = _ha_active(), _ha_contact()
    if path == "/health/active":        # for a proxy that has to find the active server
        h._json(200 if active and not _ha.frozen else 503, {"active": active})
        return True
    if path.startswith(("/api/ha/", "/api/login/")) or path in _HA_STANDBY_OPEN or path.startswith(("/help", "/static/")):
        return False
    alone = not active and not contact and not _ha_behind().startswith("the")
    if not active and not alone or alone and _ha_set("only_one"):
        if not write and path.startswith("/api/") and not path.startswith(_MOBILE_SYNC_PATH):
            return False
        if write or path.startswith(("/api/", "/v1/")):
            h._json(503, {"error": "this server stands by; %s is active" % _ha_peer_name()})
        else:
            h._html(503, _HA_WAITING % (html_mod.escape(_ha.cfg["name"]), html_mod.escape(_ha_peer_name())))
        return True
    if not write:
        return False
    if _ha.frozen or _ha.draining and path in ("/api/chat", "/v1/chat/completions"):
        h._json(503, {"error": "NOIR is moving to its second server. Please try again in a moment."})
        return True
    if not contact and _ha_set("only_one") and not (_ha.witness.get("yours") and time.monotonic() - _ha.witness["at"] < 10):
        h._json(503, {"error": "the second server and the witness do not answer, so nothing is saved now (High availability)"})
        return True
    if not contact and _ha_failure() and path in ("/api/signup", "/api/setup/owner"):
        # Two people could get the same name, one on each server.
        h._json(503, {"error": "new accounts have to wait until the second server answers again"})
        return True
    return False


def _ha_install_gate():
    for name in ("do_GET", "do_POST"):
        original = getattr(MaraHandler, name)

        def wrapped(self, original=original, write=name == "do_POST"):
            if not _ha_on():
                original(self)
                return
            if write:
                with _ha.posts_free:
                    _ha.posts += 1
            try:
                self._ha_write = write
                if _ha_gate(self, write):
                    self.close_connection = True
                else:
                    original(self)
            finally:
                if write:
                    with _ha.posts_free:
                        _ha.posts -= 1
                        _ha.posts_free.notify_all()
        setattr(MaraHandler, name, wrapped)


def _ha_problem():
    """A line for the owner's chat page."""
    failure = _ha_failure()
    if failure:
        return "%s has not answered since %s. This server works alone%s." % (
            _ha_peer_name(), time.strftime("%H:%M on %d %B", time.localtime(failure["since"])),
            "" if _ha_active() else ", without having taken over")
    rolling = _ha.cfg.get("rolling") if _ha_on() else None
    if rolling and rolling["step"] == "failed":
        return "The update of both servers stopped: %s" % rolling["note"]
    return _ha.error


# Scheduled tasks ---

def _ha_options(t):
    try:
        out = json.loads(t.get("ha") or "{}")
    except ValueError:
        out = {}
    return {"run": out.get("run", "one"), "now": out.get("now") is True, "missed": out.get("missed", "once")}


def _ha_check_options(value):
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("run", "one") not in ("one", "both", "failure") \
            or value.get("missed", "once") not in ("once", "skip") or not isinstance(value.get("now", False), bool):
        raise ValueError("ha must have run (one, both, failure), missed (once, skip) and now (true, false)")
    return json.dumps({k: value[k] for k in ("run", "missed", "now") if k in value})


def _ha_runs_jobs():
    return not _f20_hold.is_set() and (not _ha_on() or _ha_active() and not _ha.draining and (_ha_contact() or not _ha_failure() or _ha_set("tasks")))


def _ha_waits():
    """After a failure the server that took over leaves the tasks alone for a while."""
    return _ha_on() and not _ha.cfg.get("planned", True) and time.time() < _ha.cfg["since"] + 60 * _ha_set("delay")


def _ha_task_now(t):
    options = _ha_options(t)
    if options["run"] == "failure":
        if not _ha_failure() or _ha.repairs.get(t["id"], 0) >= _ha_set("repair"):
            return False
        _ha.repairs[t["id"]] = _ha.repairs.get(t["id"], 0) + 1
        return True
    if not options["now"] and _ha_waits():
        if options["missed"] == "once" and t["id"] not in _ha.cfg.get("missed", ()):
            _ha.cfg["missed"] = [*_ha.cfg.get("missed", ()), t["id"]]
            _ha_save()
        return False
    _ha_was_missed(t["id"])
    return True


def _ha_was_missed(task):
    """True once for a task that would have run while this server waited."""
    if not _ha_on() or task not in _ha.cfg.get("missed", ()) or _ha_waits():
        return False
    _ha.cfg["missed"] = [x for x in _ha.cfg["missed"] if x != task]
    _ha_save()
    return True


def _ha_task_note(t):
    failure = _ha_failure()
    if not t.get("ha_test") and not (failure and _ha_set("tell")):
        return ""
    since = time.strftime("%Y-%m-%d %H:%M", time.localtime(failure["since"])) if failure else "just now"
    return ("\n\n[NOIR%s: severe failure of high availability. This is the server “%s”. The second server “%s” has not answered since %s."
            " It may be off, or only the connection may be broken, and then it may be running the same task right now. Be careful with"
            " anything that must not happen twice, and with changes to the network.]"
            % (" (test, nothing has really failed)" if t.get("ha_test") else "", _ha.cfg["name"] if _ha_on() else "this server",
               _ha_peer_name() if _ha_on() else "second server", since))


def _ha_standby_tasks():
    """On the server that stands by: only tasks that are meant for both, or for a failure."""
    if _f20_hold.is_set() or not _ha_on() or _ha_active() or _ha.cfg.get("offer") or _ha_behind().startswith("the"):
        return
    minute = _f18_dt.now(_f18_ti.utc).replace(second=0, microsecond=0)
    if _ha.latch.get("minute") == minute:
        return
    _ha.latch["minute"] = minute
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        _f18_ensure_tasks(db)
        db.row_factory = sqlite3.Row
        rows = [dict(r) for r in db.execute("SELECT * FROM tasks WHERE enabled=1 AND runs_on!='phone' AND ha IS NOT NULL")]
    for t in rows:
        run = _ha_options(t)["run"]
        if run == "one" or run == "failure" and not _ha_task_now(t) or _f18_eligible(t, minute) is None:
            continue
        with _f18_inflight_lock:
            if t["id"] in _f18_inflight:
                continue
            _f18_inflight[t["id"]] = True
        _ha_th.Thread(target=_f18_worker, args=(t, _f18_local(minute, t["owner"]).strftime("%Y-%m-%dT%H:%M"), None, None), daemon=True).start()
