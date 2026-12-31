# All NOIR on this machine. A part of NOIR: noir.py says how the parts belong together.

# All NOIR on this machine ---------------------------------------------------
# Several NOIR can run on one machine, each with its own data, with the same code file or with copies.
# They find each other through small files in one folder. The one that was updated leads: when its new
# version has passed the trial, it asks the others one after the other. Each checks the signature, makes
# its own snapshot, has its own trial and comes back by itself. An ask is only a file that the same user
# of the system can write; it can bring nothing that is not signed and newer.
_F20_RUNNING = STATE / "update-running.py"        # the code of this process: with a shared file, the disk may be ahead
_F20_PASSED = STATE / "update-passed.json"        # the last trial that went well, to be able to go back once more
_F20_LEAD = STATE / "update-lead.json"            # {"version", "man", "asked": {id: time}, "failed": {id: why}}
_F20_ANSWER = STATE / "update-answer.json"        # {"version", "ok", "why"}: what became of an ask
_F20_ASK_TIME = 2400
_F20_ALL_TICK = 5
_F20_ID = _f20_hashlib.sha256(str(STATE).encode()).hexdigest()[:16]
_f20_all = {"folder": None, "lock": None, "busy": False, "wrote": None}
try:
    _F20_SHA = _f20_hashlib.sha256(Path(_F20_SRC).read_bytes()).hexdigest()
except OSError:
    _F20_SHA = ""


def _f20_together():
    return get_setting("update_together", "1", _f20_owner_name()) != "0"


def _f20_all_folder():
    """Where the NOIR of this machine leave their notes, or None. Test servers stay out of it."""
    import pwd
    import tempfile
    chosen = _f20_os.environ.get("NOIR_SIBLINGS", "")
    if chosen == "off" or not chosen and Path(STATE).resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
        return None
    try:
        home = pwd.getpwuid(_f20_os.getuid()).pw_dir
    except KeyError:
        home = ""
    for folder in [chosen] if chosen else [home and home + "/.local/state/noir", str(Path(_F20_SRC).parent / ".noir-siblings")]:
        try:
            if folder and folder.startswith("/"):
                _f20_os.makedirs(folder, mode=0o700, exist_ok=True)
                if (chosen or _f20_os.stat(folder).st_uid == _f20_os.getuid()) and _f20_os.access(folder, _f20_os.W_OK):
                    return Path(folder)
        except OSError:
            continue
    return None


def _f20_all_write(path, value):
    tmp = path.with_name(path.name + "." + _F20_ID)
    tmp.write_text(json.dumps(value), encoding="utf-8")
    _f20_os.replace(tmp, path)


def _f20_all_others():
    """The other NOIR that run now."""
    import fcntl
    folder, found = _f20_all["folder"], []
    for path in sorted(folder.glob("*.json")) if folder else []:
        other = _f20_jread(path)
        if path.stem == _F20_ID or not isinstance(other, dict) or other.get("id") != path.stem:
            continue
        try:
            with open(path.with_suffix(".lock"), "rb") as f:
                fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
            if not Path(other["state"]).exists():       # its data was deleted
                for end in (".json", ".lock", ".ask"):
                    path.with_suffix(end).unlink(missing_ok=True)
        except BlockingIOError:                         # it runs
            found.append(other)
        except (OSError, KeyError, TypeError):
            continue
    return found


def _f20_all_pending():
    """If this one leads: its notes, and the others that still run an older version."""
    lead = _f20_jread(_F20_LEAD)
    if not isinstance(lead, dict) or lead.get("version") != VERSION or not _f20_together():
        return None, []
    return lead, [o for o in _f20_all_others() if o.get("together") and o["id"] not in lead["failed"]
                  and _f20_vkey(o.get("version")) and _f20_vkey(o["version"]) < _f20_vkey(VERSION)]


def _f20_all_begin():
    """True if no other NOIR here is being updated. Then this one counts as busy until it restarts or gives up."""
    import fcntl
    if not _f20_all["folder"] or not _f20_together():
        return True
    with open(_f20_all["folder"] / "turn", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        if any(o.get("busy") and o.get("together") for o in _f20_all_others()):
            return False
        _f20_all["busy"] = True
        _f20_all_tell()
    return True


def _f20_all_end():
    _f20_all["busy"] = False


def _f20_all_tell():
    answer, (lead, pending) = _f20_jread(_F20_ANSWER), _f20_all_pending()
    waits = any(_f20_time.time() - lead["asked"].get(o["id"], _f20_time.time()) < _F20_ASK_TIME for o in pending)
    me = {"id": _F20_ID, "name": str(_f20_owner_name()), "port": PORT, "version": VERSION, "sha": _F20_SHA, "src": _f20_os.path.realpath(_F20_SRC),
          "state": str(STATE), "together": _f20_together(), "busy": bool(_f20_all["busy"] or _F20_TRIAL.exists() or waits),
          "answer": answer if isinstance(answer, dict) else None}
    if me != _f20_all["wrote"]:
        _f20_all_write(_f20_all["folder"] / (_F20_ID + ".json"), me)
        _f20_all["wrote"] = me


def _f20_all_passed(trial):
    """The trial of this process is over. Either the new version works, or the old one is back."""
    if trial.get("asked") or trial.get("back"):
        _f20_jwrite(_F20_ANSWER, {"version": trial["to"], "ok": not trial.get("back"), "why": _f20_problem() or ""})
    if trial.get("back"):
        _f20_auto_note(tried=trial["to"], tried_at=_f20_time.time())      # so that it does not try the same one right away
        _F20_PASSED.unlink(missing_ok=True)
        return
    _f20_jwrite(_F20_PASSED, {k: v for k, v in trial.items() if k != "man"})
    if trial.get("man") and not trial.get("asked"):
        _f20_jwrite(_F20_LEAD, {"version": trial["to"], "man": trial["man"], "asked": {}, "failed": {}})


def _f20_all_install(man):
    """An ask of another NOIR here. The caller holds _f20_auto_lock."""
    try:
        err, summ = _f20_validate(man, _f20_manifest_url())
        if err is None and summ["kind"] != "code":
            err = "a new key has to be accepted by hand"
        if err is None and _ha_on() and _F20_SHA == _f20_disk_sha() and not _ha_auto_update(man, summ):
            return             # its own second server is updated with it, one after the other
        if err is None:
            err = _f20_stage(man=man)[0]
        if err is None:
            err, pair = _f20_staged()
        if err is None:
            err, info = _f20_prepare(*pair, asked=True, ready=_f20_ready)
        if err is None:
            _f20_restart(info["stamp"])
        if err == _F20_BUSY:
            path = _f20_all["folder"] / (_F20_ID + ".ask")
            if not path.exists():
                _f20_all_write(path, {"man": man})      # it asks itself again when the work is done
            return
        _f20_jwrite(_F20_ANSWER, {"version": str(man.get("version")), "ok": False, "why": str(err)[:300]})
        log_event(_f20_owner_name(), "update.auto", version=str(man.get("version"))[:40], ok=0, reason=str(err)[:100])
    except Exception:
        log.exception("the update that another NOIR asked for failed")
    finally:
        _f20_hold.clear()
        _f20_auto_lock.release()


def _f20_disk_sha():
    try:
        return _f20_hashlib.sha256(Path(_F20_SRC).read_bytes()).hexdigest()
    except OSError:
        return ""


def _f20_all_asked():
    """Looks for an ask of another NOIR."""
    path = _f20_all["folder"] / (_F20_ID + ".ask")
    ask = _f20_jread(path) if path.exists() else None
    if ask is None:
        return
    passed = _f20_jread(_F20_PASSED)
    if not isinstance(ask, dict) or not _f20_together():
        path.unlink(missing_ok=True)
    elif ask.get("back"):
        # Only if the shared file already is the old one again. An ask alone cannot bring an old version.
        path.unlink(missing_ok=True)
        if ask["back"] == VERSION and isinstance(passed, dict) and passed.get("to") == VERSION and passed.get("old_sha") == _f20_disk_sha():
            _f20_go_back(passed, str(ask.get("why"))[:300])
    elif not isinstance(ask.get("man"), dict) or _f20_vkey(ask["man"].get("version")) is None \
            or _f20_vkey(ask["man"]["version"]) <= _f20_vkey(VERSION):
        path.unlink(missing_ok=True)
    elif not _F20_TRIAL.exists() and not _f20_waits_for() and (_ha_active() or not _ha_on()) and _f20_auto_lock.acquire(blocking=False):
        path.unlink(missing_ok=True)
        _F20_ANSWER.unlink(missing_ok=True)
        _f20_th.Thread(target=_f20_all_install, args=(ask["man"],), daemon=True, name="asked-update").start()


def _f20_all_lead():
    """The leader asks the next one, or sends everybody with the same code file back."""
    lead, pending = _f20_all_pending()
    now = _f20_time.time()
    mine = _f20_os.path.realpath(_F20_SRC)
    for other in pending:
        asked = lead["asked"].get(other["id"])
        answer = other.get("answer") if asked else None
        late = asked and now - asked > _F20_ASK_TIME
        if answer and answer.get("version") == VERSION and not answer.get("ok"):
            why = "%s on port %s: %s" % (other["name"], other["port"], answer.get("why") or "it did not work")
            lead["failed"][other["id"]] = why
            _f20_jwrite(_F20_LEAD, lead)
            _f20_auto_note(problem="Version %s could not be installed on every NOIR of this machine. %s" % (VERSION, why))
            log_event(_f20_owner_name(), "update.auto", version=VERSION, ok=0, reason=("other: " + why)[:100])
            if other["src"] == mine:
                _f20_all_back(why)
            continue
        if asked and not late:
            return                 # one after the other
        if asked:
            continue               # it is busy or does not answer; it still finds the ask when it has time
        _f20_all_write(_f20_all["folder"] / (other["id"] + ".ask"), {"man": lead["man"]})
        lead["asked"][other["id"]] = now
        _f20_jwrite(_F20_LEAD, lead)
        return


def _f20_all_back(why):
    """One file can only be one version. So all that share it take the old one again."""
    passed = _f20_jread(_F20_PASSED)
    if not isinstance(passed, dict) or passed.get("to") != VERSION:
        return
    old = (Path(passed["snap"]) / "marahome.py").read_bytes()
    if _f20_hashlib.sha256(old).hexdigest() != passed["old_sha"]:
        raise ValueError("the saved code was changed")
    _f20_put_code(old)
    for other in _f20_all_others():
        if other["src"] == _f20_os.path.realpath(_F20_SRC) and other["version"] == VERSION:
            _f20_all_write(_f20_all["folder"] / (other["id"] + ".ask"), {"back": VERSION, "why": why})
    _f20_go_back(passed, why)


def _f20_put_code(code):
    tmp = _F20_SRC + ".f20old"
    with open(tmp, "wb") as f:
        f.write(code)
        f.flush()
        _f20_os.fsync(f.fileno())
    _f20_os.chmod(tmp, 0o644)
    _f20_os.replace(tmp, _F20_SRC)
    _f20_fsync_dir(_F20_SRC)


def _f20_own_code():
    """The code that this process runs, even if the file was replaced since."""
    code = Path(_F20_SRC).read_bytes()
    if _F20_SHA and _f20_hashlib.sha256(code).hexdigest() != _F20_SHA:
        with contextlib.suppress(OSError):
            saved = _F20_RUNNING.read_bytes()
            if _f20_hashlib.sha256(saved).hexdigest() == _F20_SHA:
                return saved
    return code


def _f20_all_catch_up():
    """At the start: another NOIR replaced the shared file and asked, but this one ended before it could
    update properly. So it does now what an update does before the restart: a snapshot and a trial."""
    try:
        folder = _f20_all_folder()
        path = folder and folder / (_F20_ID + ".ask")
        ask = _f20_jread(path) if path and path.exists() and _F20_RUNNING.exists() and not _F20_TRIAL.exists() else None
        if not isinstance(ask, dict) or not isinstance(ask.get("man"), dict) or ask["man"]["files"][0]["sha256"] != _F20_SHA:
            return
        old = _F20_RUNNING.read_bytes()
        old_sha = _f20_hashlib.sha256(old).hexdigest()
        if old_sha == _F20_SHA:
            return
        stamp = _f20_dt.now().strftime("%Y%m%dT%H%M%SZ")
        snap, err = _f20_snapshot(stamp, old)
        if err:
            log.error("no snapshot before the first start of %s: %s", VERSION, err)
            return
        _f20_prune()
        path.unlink(missing_ok=True)
        _f20_jwrite(_F20_TRIAL, {"stamp": stamp, "from": "the version before", "to": VERSION, "starts": 0, "snap": str(snap),
                                 "old_sha": old_sha, "new_sha": _F20_SHA, "asked": True})
    except Exception:
        log.exception("the check for a shared code file failed")


def _f20_all_start():
    import fcntl
    try:
        if not _F20_RUNNING.exists() or _f20_hashlib.sha256(_F20_RUNNING.read_bytes()).hexdigest() != _F20_SHA:
            code = Path(_F20_SRC).read_bytes()
            if _f20_hashlib.sha256(code).hexdigest() == _F20_SHA:
                tmp = _F20_RUNNING.with_suffix(".new")
                tmp.write_bytes(code)
                _f20_os.replace(tmp, _F20_RUNNING)
        folder = _f20_all_folder()
        if folder is None:
            return
        lock = open(folder / (_F20_ID + ".lock"), "ab")       # stays open: it shows the others that this one runs
        for attempt in range(20):                             # another one may be looking at it just now
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if attempt == 19:
                    raise
                _f20_time.sleep(0.05)
    except Exception as err:
        log.warning("other NOIR on this machine are not updated together with this one: %s", err)
        return
    _f20_all.update(folder=folder, lock=lock)

    def loop():
        while True:
            try:
                _f20_all_tell()
                _f20_all_asked()
                if not _F20_TRIAL.exists() and not (_ha_on() and _ha_rolling()):
                    _f20_all_lead()
            except Exception:
                log.exception("looking after the other NOIR on this machine failed")
            _f20_time.sleep(_F20_ALL_TICK)
    _f20_th.Thread(target=loop, daemon=True, name="all-noir").start()


def _f20_all_status():
    if not _f20_all["folder"]:
        return None
    lead = _f20_jread(_F20_LEAD)
    lead = lead if isinstance(lead, dict) and lead.get("version") == VERSION else {"failed": {}}
    return [{"name": o["name"], "port": o["port"], "version": o["version"], "same": o["src"] == _f20_os.path.realpath(_F20_SRC),
             "together": bool(o.get("together")), "busy": bool(o.get("busy")), "failed": lead["failed"].get(o["id"], "")} for o in _f20_all_others()]


def _f20_security_off(h, u, d):
    """Turning security updates off needs a ticket that is old enough. A new ticket starts the wait again."""
    now = _f20_time.monotonic()
    if d.get("start") is True:
        ticket = _f20_os.urandom(16).hex()
        _f20_off_tickets[u["username"]] = (ticket, now)
        h._json(200, {"ok": True, "ticket": ticket, "wait": _F20_OFF_WAIT})
        return
    ticket, since = _f20_off_tickets.get(u["username"], ("", now))
    if not ticket or d.get("ticket") != ticket or not _F20_OFF_WAIT <= now - since <= 3600:
        h._json(409, {"error": "please read the warning first; the button works after %d minutes" % (_F20_OFF_WAIT // 60)})
        return
    del _f20_off_tickets[u["username"]]
    set_setting("update_security", "0", _f20_owner_name())
    log_event(_f20_owner_name(), "update.security", on=0)
    h._json(200, {"ok": True})


def _f20_apply_rotation(man, summ):
    pf = _f20_jread(_F20_PINFILE) or {"pubkey_b64": _F20_PIN_B64, "history": []}
    hist = pf.get("history", [])
    hist.append({"pubkey_b64": pf.get("pubkey_b64"), "at": _f20_dt.now().isoformat(timespec="seconds"),
                 "nonce": pf.get("nonce")})
    _f20_jwrite(_F20_PINFILE, {"pubkey_b64": man["key_rotation"]["pubkey_b64"],
                               "nonce": man["key_rotation"]["nonce"], "history": hist[-10:]})
    st = _f20_state()
    st["nonce"] = max(int(st.get("nonce", 0)), int(summ["nonce"]))
    st["rot_nonce"] = max(int(st.get("rot_nonce", 0)), int(man["key_rotation"]["nonce"]))
    _f20_jwrite(_F20_STATEFILE, st)
    _f20_clog("pin rotated (nonce " + str(man["key_rotation"]["nonce"]) + "); previous pins kept in history")
    log_event(_f20_owner_name(), "update.rotated", nonce=str(man["key_rotation"]["nonce"]),
              manifest_nonce=str(summ["nonce"]))
    _f20_wipe_staging()
    return None, {"rotated": True, "nonce": man["key_rotation"]["nonce"]}


import html as _f20_htmlmod


def _f20_owner(h):
    u = h._auth_user()
    if not u or u["role"] != "owner" or u["status"] != "active":
        h._json(403, {"error": "owner only"})
        return None
    return u


def _f20_route_status(h):
    u = _f20_owner(h)
    if not u:
        return
    st = _f20_state()
    err, pair = _f20_staged()
    staged = None if err else pair[1]
    pend = _f20_jread(_F20_PENDING)
    kfp = ""
    try:
        _ks, ksrc, _kr = _f20_pub()
        kfp = _f20_fp_hex(_kr)
    except Exception:
        ksrc = "CORRUPT-PINFILE"
    with _F20_CLOG_LOCK:
        clog = list(_F20_CLOG[-60:])
    h._json(200, {"enabled": _f20_enabled(), "url": _f20_manifest_url(),
                  "security": _f20_security_on(), "auto": get_setting("update_auto", "0", _f20_owner_name()) == "1",
                  "wait": _f20_number("update_wait_days", 3, 0, 365), "keep": _f20_keep(), "problem": _f20_problem(),
                  "waits": _f20_auto_waits(),
                  "together": _f20_together(), "others": _f20_all_status(),
                  "lan": _f20_lan_ok(), "xorigin": _f20_xorigin_ok(),
                  "current": VERSION, "build_sha": DAEMON_BUILD_SHA[:12],
                  "key_source": ksrc, "key_fp": kfp,
                  "state": {"floor": st.get("floor", "0"), "nonce": int(st.get("nonce", 0)),
                            "rot_nonce": int(st.get("rot_nonce", 0))},
                  "staged": staged,
                  "pending": ({"to": pend.get("to"), "stamp": pend.get("stamp"),
                               "welcomed": pend.get("welcomed")} if isinstance(pend, dict) else None),
                  "clog": clog})


def _f20_route_post(h, path):
    u = _f20_owner(h)
    if not u:
        return
    if not _rate_allow("f20p:" + path, 20, 10):
        h._json(429, {"error": "slow down"})
        return
    raw = h._read_body(8192)
    if raw is None:
        return  # _read_body already answered - a 2nd reply desyncs the wire
    try:
        d = _f20_jloads(raw)
        if not isinstance(d, dict):
            raise ValueError
    except Exception:
        h._json(400, {"error": "JSON object required"})
        return
    if path == "/api/update/config":
        fields = []
        for key, skey in (("enabled", "update_enabled"), ("lan", "update_allow_lan"),
                          ("xorigin", "update_allow_xorigin"), ("together", "update_together")):
            if key in d:
                if not isinstance(d[key], bool):
                    h._json(400, {"error": key + " must be true/false"})
                    return
                set_setting(skey, "1" if d[key] else "0", _f20_owner_name())
                fields.append(key)
        if "auto" in d:
            if not isinstance(d["auto"], bool):
                h._json(400, {"error": "auto must be true/false"})
                return
            set_setting("update_auto", "1" if d["auto"] else "0", _f20_owner_name())
            fields.append("auto")
        if d.get("security") is True:   # off has its own route
            set_setting("update_security", "1", _f20_owner_name())
            _f20_off_tickets.pop(u["username"], None)
            log_event(_f20_owner_name(), "update.security", on=1)
            fields.append("security")
        for key, skey, fits in (("wait", "update_wait_days", lambda n: n in _F20_WAITS), ("keep", "update_keep", lambda n: 1 <= n <= 50)):
            if key in d:
                if type(d[key]) is not int or not fits(d[key]):
                    h._json(400, {"error": key + " is not one of the choices"})
                    return
                set_setting(skey, str(d[key]), _f20_owner_name())
                fields.append(key)
        if "url" in d:
            url = str(d["url"] or "").strip()
            if url:
                if len(url) > 512:
                    h._json(400, {"error": "URL too long"})
                    return
                err = _f20_guard(url, (d.get("lan") is True) or _f20_lan_ok())
                if err:
                    log_event(_f20_owner_name(), "update.rejected", reason="config url: " + err[:100])
                    h._json(400, {"error": err})
                    return
            set_setting("update_url", url, _f20_owner_name())
            fields.append("url")
        log_event(_f20_owner_name(), "update.config", fields=",".join(fields)[:120])
        h._json(200, {"ok": True, "fields": fields})
        return
    if path == "/api/update/security-off":
        _f20_security_off(h, u, d)
        return
    if path in ("/api/update/check", "/api/update/download", "/api/update/install") and not _f20_enabled():
        log_event(_f20_owner_name(), "update.rejected", reason="disabled " + path[-8:])
        h._json(409, {"error": "updater is disabled (enable it on this card first)"})
        return
    if path == "/api/update/check":
        err, summ = _f20_check()
        if err:
            log_event(_f20_owner_name(), "update.rejected", reason="check: " + err[:100])
            h._json(400, {"error": err})
            return
        log_event(_f20_owner_name(), "update.check", version=summ["version"], kind=summ["kind"],
                  nonce=str(summ["nonce"]))
        h._json(200, {"ok": True, "manifest": summ})
        return
    if path == "/api/update/download":
        err, summ = _f20_stage()
        if err:
            h._json(400, {"error": err})
            return
        h._json(200, {"ok": True, "staged": summ})
        return
    if path == "/api/update/discard":
        _f20_wipe_staging()
        h._json(200, {"ok": True})
        return
    if path == "/api/update/welcome-dismiss":
        pend = _f20_jread(_F20_PENDING)
        if isinstance(pend, dict):
            _f20_jwrite(STATE / "update-last.json", {"to": pend.get("to"), "stamp": pend.get("stamp"),
                                                     "dismissed": _f20_dt.now().isoformat(timespec="seconds")})
            try:
                _F20_PENDING.unlink()
            except Exception:
                pass
        h._json(200, {"ok": True})
        return
    if path == "/api/update/install":
        if d.get("confirm") is not True:
            h._json(400, {"error": "explicit confirm required"})
            return
        err, pair = _f20_staged()
        if err:
            log_event(_f20_owner_name(), "update.rejected", reason="install: " + err[:100])
            h._json(409, {"error": err})
            return
        man, summ = pair
        if summ["kind"] == "rotation":
            err2, res = _f20_apply_rotation(man, summ)
            if err2:
                h._json(400, {"error": err2})
                return
            h._json(200, {"ok": True, "rotation": res})
            return
        if not _f20_all_begin():
            h._json(409, {"error": "another NOIR on this machine is being updated right now; try again when it is done"})
            return
        if _ha_on():
            _f20_all_end()
            try:
                _ha_roll_start(man, summ["version"])
            except _HaError as err2:
                h._json(409, {"error": "cannot update both servers now: %s" % err2})
                return
            h._json(200, {"ok": True, "both": True})
            return
        err2, info = _f20_prepare(man, summ)
        if err2:
            _f20_all_end()
            h._json(400, {"error": err2})
            return
        try:
            _f20_restart(info["stamp"])
        except Exception as e:
            h._json(500, {"error": "execv failed (live files already swapped - restart manually): " + type(e).__name__})
        return
    h._json(404, {"error": "no such update route"})


def _f20_md_lite(text):
    # escape FIRST, format after: notes are signed, but signed != HTML-injectable
    out = []
    for ln in str(text).splitlines():
        e = _f20_htmlmod.escape(ln, quote=False)
        e = _f20_re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", e)
        e = _f20_re.sub(r"`([^`]+)`", r"<code>\1</code>", e)
        if e.startswith("## "):
            out.append("<h3>" + e[3:] + "</h3>")
        elif e.startswith("- "):
            out.append("<li>" + e[2:] + "</li>")
        elif e == "":
            out.append("")
        else:
            out.append("<p>" + e + "</p>")
    return "\n".join(out)


def _f20_shell(title, body):
    """The two updater pages were bare HTML fragments - no doctype
    (quirks mode), no charset, no viewport, browser-default black-on-white in
    the middle of a dark app, and absolute "/api/..." paths that miss the
    daemon behind a /<slug>/ door. One small shell on the Help Center
    stylesheet (theme-aware, already loaded by then); callers pass paths
    built from the request's own base."""
    return ('<!DOCTYPE html>\n<html lang="en" data-theme="neon"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>NOIR // ' + _f20_htmlmod.escape(str(title)) + '</title>'
            '<script>try{document.documentElement.dataset.theme=localStorage.getItem("cairn-theme")||"neon";}catch(e){}</script>'
            + HELP_CSS +
            '<style>button{background:var(--accent);color:var(--bg);border:0;border-radius:8px;padding:0 20px;'
            'min-height:40px;font-size:14px;font-weight:600;cursor:pointer;font-family:inherit}'
            '.hint{color:var(--dim);font-size:12.5px}h3{font-size:15px;margin:16px 0 6px;color:var(--accent)}'
            'pre{background:var(--surface);border:1px solid var(--border);border-radius:10px;padding:12px;font-size:12.5px}</style>'
            '</head><body><div class="wrap">' + body + '</div></body></html>')


def _f20_welcome_gate(h):
    pend = _f20_jread(_F20_PENDING)
    if not isinstance(pend, dict) or pend.get("welcomed") is True:
        return False
    u = h._auth_user()
    if not u or u["role"] != "owner" or u["status"] != "active":
        return False
    h.send_response(302)
    h.send_header("Location", h._ui_base + "update/welcome")
    h.end_headers()
    return True


def _f20_route_welcome(h):
    u = _f20_owner(h)
    if not u:
        return
    pend = _f20_jread(_F20_PENDING)
    _ub = h._ui_base   # This request's own base ("/" or "/<slug>/") - never a bare "/"
    if not isinstance(pend, dict):
        h._html(200, _f20_shell("Updates", "<meta http-equiv='refresh' content='0;url=" + _ub + "'>"
                                "<p>Nothing to welcome you to. <a href='" + _ub + "'>Back</a></p>"))
        return
    page = ("<h1>NOIR updated</h1><p>" + _f20_htmlmod.escape(str(pend.get("from", "?"))) +
            " &rarr; <b>" + _f20_htmlmod.escape(str(pend.get("to", "?"))) + "</b>"
            " &middot; snapshot: <code>" + _f20_htmlmod.escape(str(pend.get("backup", ""))) + "</code></p>" +
            _f20_md_lite(pend.get("notes", "")) +
            "<p class='hint'>Databases were not touched or restored by this swap.</p>"
            "<p><button id='okb'>Continue</button></p><script>document.getElementById('okb').onclick=function(){"
            "fetch('" + _ub + "api/update/welcome-dismiss',{method:'POST',headers:{'Content-Type':'application/json'},"
            "body:'{}'}).then(function(){location.href='" + _ub + "';}).catch(function(){location.href='" + _ub + "';});};</script>")
    h._html(200, _f20_shell("Updated", page))


def _f20_route_console(h):
    u = _f20_owner(h)
    if not u:
        return
    _ub = h._ui_base
    page = ("<h1>Install console</h1><pre id='log' style='white-space:pre-wrap'>"
            "waiting&hellip;</pre><div id='st' class='hint'></div><script>"
            "async function tick(){var d=null,s='';"
            "try{var r=await fetch('" + _ub + "api/update/status',{credentials:'same-origin'});"
            "s=String(r.status);if(r.ok){d=await r.json();}}catch(e){}"
            "var el=document.getElementById('log');"
            "if(!d){document.getElementById('st').textContent='daemon restarting... polling for it to come back';"
            "setTimeout(tick,1000);return;}"
            "el.textContent=(d.clog||[]).join('\\n');"
            "if(d.pending){location.href='" + _ub + "update/welcome';return;}"
            "setTimeout(tick,1000);}tick();</script>")
    h._html(200, _f20_shell("Install console", page))


def _f20_cli_check():
    err, summ = _f20_check(force=("--force" in sys.argv[1:]))
    if err:
        print("check: " + err)
        return 1
    print("check: OK - " + summ["kind"] + " " + summ["version"] +
          " (floor " + summ["floor"] + ", nonce " + str(summ["nonce"]) + ", " +
          str(summ["total_bytes"]) + " B, key " + summ["key_source"] + ")")
    if summ["notes"]:
        print("--- notes ---\n" + summ["notes"])
    return 0


def _f20_cli_install(force=False):
    err, pair = _f20_staged(force=force)
    if err:
        print("install: " + err)
        return 1
    man, summ = pair
    if summ["kind"] == "rotation":
        err2, res = _f20_apply_rotation(man, summ)
        print("install: " + (err2 or ("pin rotated to nonce " + str(res["nonce"]))))
        return 1 if err2 else 0
    err2, info = _f20_prepare(man, summ, force=force)
    if err2:
        print("install: " + err2)
        return 1
    print("install: swap complete (snapshot " + info["snap"] + ")")
    # Same stranded-concatenation scar as ROLLBACK.txt - these two
    # lines printed the literal text ' + SERVICE_UNIT + ' to the operator.
    print("restart now:  sudo systemctl restart " + SERVICE_UNIT)
    print("rollback if needed:  cp '" + info["snap"] + "/marahome.py' '" + _F20_SRC +
          "' && sudo systemctl restart " + SERVICE_UNIT)
    return 0


def _f20_init():
    global _F20_MIGRATED
    for d in (_F20_STAGING, _F20_BACKUPS):
        try:
            d.mkdir(parents=True, exist_ok=True)
            _f20_os.chmod(str(d), 0o700)
        except Exception:
            pass
    if not _F20_MIGRATED:
        _F20_MIGRATED = True
        # Settings written under the baked DAEMON_OWNER before owner-scoping
        # existed move to the real owner - one-time, non-clobbering (legacy rows
        # stay in place: harmless, and honest evidence of the move).
        try:
            real = _f20_owner_name()
            if real != DAEMON_OWNER:
                import sqlite3 as _f20_sq3
                with _f20_sq3.connect(str(DB_PATH), timeout=DB_WAIT) as db:
                    rows = db.execute("SELECT key, value FROM settings WHERE username=?",
                                      (DAEMON_OWNER,)).fetchall()
                    moved = 0
                    for k, v in rows:
                        if str(k).startswith("update_"):
                            db.execute("INSERT OR IGNORE INTO settings (username, key, value) VALUES (?,?,?)",
                                       (real, k, v))
                            moved += 1
                    db.commit()
                if moved:
                    _f20_clog("moved " + str(moved) + " update_* setting row(s) from '"
                              + DAEMON_OWNER + "' to instance owner '" + real + "'")
        except Exception:
            pass


def _f20_boot_reconcile():
    """Finish or discard an interrupted update, decided ONLY
    by evidence. The journal is written BEFORE the code swap and cleared
    AFTER the state advance, so on boot exactly two states are possible:
      live file matches journal.new_sha -> the swap landed but the state
        advance was interrupted: complete it (floor/nonce/pending), then
        clear the journal.
      live file does not match -> the swap never landed: the anti-rollback
        state was never advanced (it is written after the swap now), so the
        journal is discarded loudly and nothing is faked.
    An unreadable journal is left untouched for a human - never guessed."""
    if not _f20_os.path.exists(str(_F20_JOURNAL)):
        return
    j = _f20_jread(_F20_JOURNAL, None)
    if not isinstance(j, dict) or not j.get("new_sha"):
        _f20_clog("boot reconcile: unreadable update journal - leaving it for a human")
        return
    try:
        with open(_F20_SRC, "rb") as fh:
            live = _f20_hashlib.sha256(fh.read()).hexdigest()
    except Exception as e:
        _f20_clog("boot reconcile: cannot hash live code (" + type(e).__name__ + ") - journal kept")
        return
    if j.get("new_sha") == live:
        st = _f20_state()
        vk_new, vk_old = _f20_vkey(str(j.get("floor", "0"))), _f20_vkey(st.get("floor", "0"))
        st["floor"] = j.get("floor") if (vk_new is not None and vk_old is not None and vk_new >= vk_old) else st.get("floor", "0")
        st["nonce"] = max(int(st.get("nonce", 0)), int(j.get("nonce", 0)))
        st["last_install"] = {"from": str(j.get("from", VERSION)), "to": str(j.get("to", "?")),
                              "stamp": str(j.get("stamp", "?")), "build_sha_expected": live}
        _f20_jwrite(_F20_STATEFILE, st)
        _f20_jwrite(_F20_PENDING, {"from": str(j.get("from", "?")), "to": str(j.get("to", "?")),
                                   "stamp": str(j.get("stamp", "?")), "notes": "",
                                   "welcomed": False, "backup": str(j.get("backup", ""))})
        try:
            _f20_os.unlink(str(_F20_JOURNAL))
        except Exception:
            pass
        _f20_clog("boot reconcile: swap landed but state advance was interrupted - floor/nonce completed now")
        log_event(_f20_owner_name(), "update.reconciled", stage="completed", stamp=str(j.get("stamp", "?")))
    else:
        try:
            _f20_os.unlink(str(_F20_JOURNAL))
        except Exception:
            pass
        _f20_clog("boot reconcile: interrupted install DISCARDED - live code does not match the journal; anti-rollback state never advanced (backup: " + str(j.get("backup", "?")) + ")")
        log_event(_f20_owner_name(), "update.reconciled", stage="discarded", stamp=str(j.get("stamp", "?")))
def _f20_boot_note():
    pend = _f20_jread(_F20_PENDING)
    if isinstance(pend, dict):
        log_event(_f20_owner_name(), "update.booted",
                  **{"from": str(pend.get("from", "?")), "to": str(pend.get("to", "?")),
                     "stamp": str(pend.get("stamp", "?"))})
        _f20_clog("boot: this process is the post-update build (" + str(pend.get("from")) +
                  " -> " + str(pend.get("to")) + ")")


# The closed-catalog rule: a slice that invents event codes must
# register them here or the paper trail it promises does not exist.
LOG_CATALOG["auth.second"] = ("basic", "warning", "The second step for signing in was turned on or off", "on")
LOG_CATALOG["auth.passkey"] = ("basic", "warning", "A passkey was added or removed", "action")
LOG_CATALOG["auth.confirm.failure"] = ("basic", "warning", "A change of the sign-in settings was tried with a wrong password or code", "")
LOG_CATALOG["user.second.reset"] = ("basic", "warning", "The owner removed the second step of an account", "target")
LOG_CATALOG["vault.keys"] = ("basic", "warning", "The keys of AI and search services were sealed or opened", "sealed, count")
LOG_CATALOG["ha.paired"] = ("basic", "warning", "This server got a second server", "name")
LOG_CATALOG["ha.role"] = ("basic", "warning", "This server became active or stands by", "role, epoch, why")
LOG_CATALOG["ha.contact"] = ("basic", "warning", "Contact with the second server was lost or came back", "ok")
LOG_CATALOG["ha.merge"] = ("basic", "info", "Changes of both servers were merged", "chats, twice, questions")
LOG_CATALOG["ha.update"] = ("basic", "warning", "An update of both servers ended", "version, ok, step")
LOG_CATALOG["update.auto"] = ("basic", "warning", "An update without a click was installed or failed", "version, ok, reason")
LOG_CATALOG["update.security"] = ("basic", "warning", "The owner turned security updates on or off", "on")
LOG_CATALOG["update.staged"] = ("basic", "info", "Update staged: manifest verified, files fetched and hashed", "version, kind, bytes")
LOG_CATALOG["update.check"] = ("verbose", "info", "Update manifest fetched and verified", "version, kind, nonce")
LOG_CATALOG["update.installed"] = ("basic", "warning", "Code swap executed after smoke pass (re-exec follows)", "from, to, stamp, old_sha, force")
LOG_CATALOG["update.failed"] = ("basic", "warning", "Update install aborted at a gated stage; live files untouched", "stage, version, err")
LOG_CATALOG["share.killswitch"] = ("basic", "warning", "Staff kill switch disabled ALL shares of a user (guests kicked, in-flight runs cancelled)", "target, disabled, cancelled")
LOG_CATALOG["user.break"] = ("basic", "warning", "Staff broke an account: suspended status, all sessions killed, all shares disabled", "target, shares_disabled, cancelled")
LOG_CATALOG["user.unsuspend"] = ("basic", "warning", "Owner restored a suspended account", "target")
LOG_CATALOG["user.password.reset"] = ("basic", "warning", "Owner reset an account password: temporary password issued once, all sessions killed", "target")
LOG_CATALOG["user.role"] = ("basic", "warning", "Owner changed a user's role (all sessions invalidated, in-flight runs cancelled)", "target, role, cancelled")
LOG_CATALOG["update.rotated"] = ("basic", "warning", "Update verification key rotated via old-key-signed manifest", "nonce, manifest_nonce")
LOG_CATALOG["update.booted"] = ("basic", "info", "First boot after an update swap (release notes pending)", "from, to, stamp")
LOG_CATALOG["update.reconciled"] = ("basic", "warning", "Boot reconcile of an interrupted update journal (completed or discarded)", "stage, stamp")
LOG_CATALOG["update.config"] = ("basic", "info", "Updater settings changed by owner", "fields")
LOG_CATALOG["update.rejected"] = ("basic", "warning", "Update route refused a request", "reason")
LOG_CATALOG["tier0.save"] = ("basic", "info", "Tier-0 constitution saved (text never logged)", "chars")
LOG_CATALOG["tier1.copy_write"] = ("basic", "info", "Tier-1 copy created or saved (text never logged)", "target, chars")
# Closed-catalog backfill: codes emitted since 0.6q that never got registered,
# so the paper trail they promise silently did not exist. The rule stands:
# invent a code, register it here, or the honesty page is lying.
LOG_CATALOG["backup.export"] = ("basic", "info", "A backup export bundle was produced (bundle contents never logged)", "bytes, parts, uploads, vault_sealed, vault_skipped, files_skipped, via")
LOG_CATALOG["backup.import"] = ("basic", "warning", "A staged backup import replaced live trees (snapshot kept when asked)", "snapshot, users, conversations, vault_resealed, replaced, pruned")
LOG_CATALOG["backup.copy"] = ("basic", "info", "A backup was sent to the owner's Nextcloud, or that failed (contents never logged)", "ok, bytes, removed, reason")
LOG_CATALOG["backup.copy_connected"] = ("basic", "info", "The owner connected a Nextcloud for copies of the backups", "")
LOG_CATALOG["backup.copy_removed"] = ("basic", "info", "The owner disconnected the Nextcloud for copies of the backups", "")
LOG_CATALOG["backup.auto"] = ("basic", "info", "An automatic backup was made or failed (contents never logged)", "ok, bytes, removed, reason")
LOG_CATALOG["backup.restore"] = ("basic", "warning", "The owner started a restore from the website", "source, created, src_version")
LOG_CATALOG["backup.stage"] = ("basic", "info", "A backup bundle was staged for review (nothing applied yet)", "bytes, parts, created, src_version, via")
LOG_CATALOG["vaultwarden.connected"] = ("basic", "warning", "The owner connected Vaultwarden", "")
LOG_CATALOG["vaultwarden.disconnected"] = ("basic", "warning", "The owner disconnected Vaultwarden", "")
LOG_CATALOG["credshell.approval.requested"] = ("basic", "warning", "A cred-shell tool paused for owner approval (digest recorded, never the command)", "tool, approval, digest")
LOG_CATALOG["credshell.approval.decided"] = ("basic", "warning", "An owner decided a pending cred-shell approval", "decision, approval, tool")
LOG_CATALOG["credshell.approval.mode"] = ("basic", "warning", "An account turned running commands without approval on or off", "allow_all")
LOG_CATALOG["push.host"] = ("basic", "warning", "The owner allowed or removed a push server in the own network", "host, allowed")
LOG_CATALOG["credshell.approval.executed"] = ("basic", "warning", "An approved cred-shell tool was executed (digest matches the frozen request)", "tool, approval, digest")
LOG_CATALOG["share.create"] = ("basic", "info", "A share was created (memories copied into it are counted, never read here)", "share_id, memories_copied")
LOG_CATALOG["share.delete"] = ("basic", "warning", "A share was deleted with its conversations and learned memory (irreversible)", "share_id")
LOG_CATALOG["share.enabled"] = ("basic", "info", "A share was re-enabled", "share_id")
LOG_CATALOG["share.disabled"] = ("basic", "info", "A share was disabled (guests can no longer enter)", "share_id")
LOG_CATALOG["share.expiry"] = ("basic", "info", "A share expiry window was changed", "share_id, days")
LOG_CATALOG["share.grants"] = ("basic", "info", "A share's tool grants were changed", "share_id")
LOG_CATALOG["share.login"] = ("basic", "info", "A guest entered through their share (no visitor identity is recorded)", "-")
LOG_CATALOG["share.rotate"] = ("basic", "warning", "A share secret was rotated (old links and sessions stop working)", "share_id")
LOG_CATALOG["share.memory.merged"] = ("basic", "warning", "Guest-taught memory was merged into the owner's memory files", "share_id, file")
LOG_CATALOG["share.approval.requested"] = ("basic", "info", "A guest tool use paused for the share owner's approval", "share_id, tool")
LOG_CATALOG["share.approval.decided"] = ("basic", "info", "The share owner decided a pending approval", "share_id, tool, decision")
LOG_CATALOG["task.fire"] = ("verbose", "info", "A background task fired (activity, not integrity - records only at verbose level)", "task_id, name, ok, duration_ms")
LOG_CATALOG["task.save"] = ("basic", "info", "A background task was created or edited", "task_id, name, cron")
LOG_CATALOG["loop.start"] = ("basic", "info", "A conversation loop was started", "conv_id, interval_secs, max_cycles")
LOG_CATALOG["longtask.start"] = ("basic", "info", "A long task was started or continued", "conv_id, max_steps, hours")
LOG_CATALOG["longtask.end"] = ("basic", "info", "A long task is done, or it waits for the user", "conv_id, status, steps")
LOG_CATALOG["chat.keep_going"] = ("verbose", "info", "A reply went on by itself after it was cut off or stopped halfway", "reason")
LOG_CATALOG["loop.stop"] = ("basic", "info", "A conversation loop was stopped", "conv_id")

HELP_INDEX.append(("long-tasks", "Long tasks", "let your AI work until something is finished"))
HELP_BODIES["long-tasks"] = """
<p>One answer has an end: the output limit of the model, a full context or a restart. A long task does not. Your AI works in
<b>steps</b>, and the next one begins by itself when a step ends, for whatever reason.</p>
<h2>Start one</h2>
<ul>
<li>In the menu of a chat: <b>Work until it is done</b>. Describe the task and how one can tell that it is finished.</li>
<li>Or ask your AI. It has a tool for this, for example: "Sort all of these files as a long task."</li>
</ul>
<h2>How it goes on</h2>
<ul>
<li>Your AI keeps <b>notes</b>: what is done, what is left, where files are. NOIR stores them outside of the chat and gives them to
every step. That is why a full context or a restart does no harm.</li>
<li>It ends only when your AI reports that everything is done and checked. If it needs you, it pauses and says why.</li>
<li>You can write in the chat meanwhile. The next step waits for the answer and reads what you wrote.</li>
<li>If the model does not answer, NOIR tries again after 1, 5, 15, 30 and 60 minutes, then it pauses.</li>
<li><b>Stop</b> above the message field ends the step that is running, too.</li>
</ul>
<h2>Limits</h2>
<p>There is none unless you set one: a long task works until it is finished. If you want NOIR to pause and ask you, choose a number of
steps (up to 1000) or hours (up to 30 days). It always pauses when three steps in a row did nothing, and at your spending limit. Each step
costs tokens like a normal message, so set a limit if your provider is expensive.
Questions before commands work as in any chat: a step waits for your answer until the question runs out.</p>
<h2>Loops</h2>
<p>A loop is something else: it sends the same message every few seconds, minutes or days. Use it to look at something regularly.</p>
<h2>Replies that stop too early</h2>
<p>This also works without a long task. If a reply is cut off at the output limit, NOIR lets the model go on from there, as often as
needed while something new comes. If your AI writes that it will do something, or that it stops because of a limit, NOIR reminds it once or twice. When a turn fills the context, old
results of tools are shortened. You can turn this off in the settings, under "Advanced", where you also set the output limit.</p>
"""
HELP_INDEX.append(("updates", "Updates", "security updates, automatic updates and what the updater will never do"))
HELP_BODIES["updates"] = """
<p>The updater is <b>pull-based and owner-only</b>. It fetches a signed
update manifest from the URL you configure, verifies the signature against a key pinned inside the daemon's
own source, and only then fetches the files it promises - each one checked against a pinned SHA-256.</p>
<h2>What it will never do</h2>
<ul>
<li><b>Downgrade you.</b> Every manifest carries a minimum-allowed floor and floors only move forward, so a
stale-but-validly-signed vulnerable build is refused.</li>
<li><b>Touch your databases.</b> The swap replaces code files on the allowlist only. A pre-update snapshot
(code + DB copies + settings) is taken before every swap. The databases come back from it only in the case described under
"If an update fails".</li>
<li><b>Rotate its own trust casually.</b> A verification-key change must arrive in a manifest signed by the
OLD key, with a strictly increasing nonce, and such a manifest can never carry code files at the same time.</li>
</ul>
<h2>Security updates</h2>
<p>These are <b>on from the start</b>. NOIR looks every six hours and installs the latest security update as soon as it is out,
but no newer normal version along with it. Turning this off is slow on purpose: a warning explains why it is a bad idea, and
the button works after two minutes. Closing the warning or leaving the page starts the wait again.</p>
<h2>Install updates automatically</h2>
<p>This is off until you turn it on. NOIR then always takes the newest version. You choose how long a version must have been
out first; it then takes the newest one that is old enough. A release that was withdrawn meanwhile is left out.</p>
<h2>How an update without a click runs</h2>
<ol>
<li>NOIR waits until your AI has finished: no answer (also in group chats and for apps), task, loop, command in the background,
backup, import or model download is running.</li>
<li>It starts the new version with an empty test folder. If that fails, nothing changes.</li>
<li>It makes a snapshot with the code, both databases and the settings in <code>backups/pre-update-...</code>. If that fails, it
does not update. You choose how many snapshots stay.</li>
<li>It looks once more. If your AI began something meanwhile, the update waits again.</li>
<li>It swaps the code and restarts. For these few seconds nothing new begins.</li>
</ol>
<p>It never cuts work off, however long that takes, and that is true for security updates as well. The settings show what it waits
for. A command in the background counts for 24 hours. After that NOIR takes it for a service that is meant to keep running;
it goes on through the restart. A long task also counts for 24 hours; one that takes longer pauses between two steps for the
update and goes on right after it. The Install button does not wait.</p>
<h2>What runs goes on after the restart</h2>
<p>The Install button, the restart button and <code>systemctl restart</code> can come in the middle of something. Then NOIR takes up to
20 seconds (8 when the service is stopped) to finish what a tool is doing, writes down where every answer, task, loop and long task is, and goes on there after the
restart. A chat page waits, shows the answer again from its beginning and goes on with it. A message that you send in these seconds is
sent when NOIR is back.</p>
<ul>
<li>Tools that have already run do not run again. If one takes longer than that, your AI hears that the result is not
known and has to check first.</li>
<li>A question for your permission that was open is asked again.</li>
<li>It ends where it is if you stopped it, if the account or the shared agent was turned off meanwhile, or if NOIR was off for more than 12 hours.</li>
<li>In a group chat your AI is off after a restart, as always, and what you had allowed there is taken back.</li>
<li>Answers for other apps (the API) cannot go on, because the connection to the app is gone.</li>
</ul>
<p>For this, the running work is in the file <code>state/go-on.json</code> for the time of the restart. Only the account of NOIR can read it, and
NOIR deletes it as soon as it runs again. Backups never contain it. The first update to a version that can do this (0.8.9) still cuts work off, because the
version before it does not know about it yet.</p>
<h2>If an update fails</h2>
<p>If the new version ends at the start, keeps ending or does not answer, <b>the old version comes back by itself</b>, also when
you installed the new one with the button. The databases stay as they are, so nothing gets lost. Only if the old version cannot
start with them either, NOIR also puts back the copies from just before the update. The changed databases are then kept in the
folder of the snapshot. A line on your chat page tells you what happened.</p>
<h2>Several NOIR on one machine</h2>
<p>One update covers all of them. The NOIR that was updated first asks the others, one after the other, when its new version works.
Each checks the signature itself, waits until nobody needs it, makes its own snapshot and comes back by itself if the new version
does not work. This also happens for a NOIR that does not look for updates itself. Turn "Update all NOIR on this machine" off in
the ones that should stay out of it; they still get their own security updates.</p>
<p>If several use the <b>same code file</b>, they can only have one version. When the new one fails for one of them, all of them go back.</p>
<p>They find each other in the folder <code>.local/state/noir</code> of the user they run as. If they run as different users, or may not
write there, give all of them <code>NOIR_SIBLINGS=/some/folder</code> that they can write. <code>NOIR_SIBLINGS=off</code> turns it off.
Put only users into that folder's group that you trust to start an update.</p>
<p>Two servers (high availability) are updated together in any case.</p>
<h2>What the fetch sends out</h2>
<p>Nothing about you: one HTTPS GET of a small JSON file (plus file GETs when you press Download), with a
plain User-Agent. No identifiers, no telemetry. While security updates or automatic updates are on, it happens every six
hours, with a second small file, <code>security.json</code>. Otherwise it happens only when you press a button or use the CLI flags (--update-check / --update-install) at a console.</p>
<h2>Honest limits</h2>
<ul>
<li>The pinned key trusts the pinned key. A stolen signing key is why it is generated and kept offline.</li>
<li>Going back works as long as the new version gets as far as starting. Every version has to pass a test start first.</li>
<li>NOIR can only update itself if it may write its own file. In a container image it usually cannot, and it tells you so.</li>
<li>LAN/dev mode (http and private addresses allowed for the manifest) is a testing affordance. It still
refuses link-local metadata addresses and internal hostnames.</li>
</ul>
"""
