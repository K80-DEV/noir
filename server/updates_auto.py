# Updates without a click. A part of NOIR: noir.py says how the parts belong together.

# --- Updates without a click ---------------------------------------------------
# Two lists: the one the owner configured, and "security.json" beside it with the latest security
# update only. That way a security fix never brings a normal version along that still has to wait.
_F20_AUTO = STATE / "update-auto.json"      # last look, last failure, last version that was tried
_F20_SEEN = STATE / "update-seen.json"      # signed releases that still wait
_F20_TRIAL = STATE / "update-trial.json"    # exists while a new version is on trial
_F20_EVERY = 6 * 3600
_F20_RETRY = 24 * 3600
_F20_WAITS = (0, 1, 3, 7, 14)
_F20_OFF_WAIT = 120       # seconds the owner has to stay on the warning before security updates can go off
_F20_TRIAL_TIME = 600     # a big database can take a while at the first start
_f20_auto_lock = _f20_th.Lock()
_f20_off_tickets = {}     # username -> (ticket, time)


def _f20_security_on():
    return get_setting("update_security", "1", _f20_owner_name()) != "0"


def _f20_auto_on():
    return _f20_enabled() and get_setting("update_auto", "0", _f20_owner_name()) == "1"


def _f20_number(key, default, low, high):
    try:
        return min(max(int(get_setting(key, str(default), _f20_owner_name())), low), high)
    except (TypeError, ValueError):
        return default


def _f20_keep():
    return _f20_number("update_keep", 5, 1, 50)


def _f20_auto_note(**changes):
    note = _f20_jread(_F20_AUTO, {})
    note = dict(note if isinstance(note, dict) else {}, **changes)
    _f20_jwrite(_F20_AUTO, note)
    return note


def _f20_problem():
    """A line for the owner's chat page when an update by itself went wrong."""
    note = _f20_jread(_F20_AUTO, {})
    return note.get("problem") if isinstance(note, dict) and note.get("problem") else None


def _f20_auto_waits():
    """The version that waits for the AI, and for what, or None."""
    note = _f20_jread(_F20_AUTO, {})
    version = note.get("waiting") if isinstance(note, dict) else None
    if not version or not _f20_vkey(version) or _f20_vkey(version) <= _f20_vkey(VERSION) or note.get("tried") == version:
        return None
    work = _f20_waits_for()
    return {"version": version, "for": work} if work else None


def _f20_out_days(summ):
    """Days since the signed release time. An unreadable or future time counts as new."""
    try:
        when = _f20_dt.fromisoformat(summ["released_utc"].replace("Z", "+00:00"))
        if when.tzinfo is None:
            when = when.replace(tzinfo=_f20_tz.utc)
        return max(0.0, (_f20_time.time() - when.timestamp()) / 86400)
    except ValueError:
        return 0.0


def _f20_auto_pick():
    """(manifest, summary) of what should be installed now, or None. The list shows only the newest
    release, so the ones that still wait are kept here. Otherwise every new release would start the
    wait again. A release is out of the game when a later one raises the lowest allowed version."""
    main, security, auto = _f20_manifest_url(), _f20_security_on(), _f20_auto_on()
    if not main:
        return None
    parts = _f20_split(main)
    beside = parts._replace(path=parts.path.rsplit("/", 1)[0] + "/security.json", query="").geturl()
    seen = _f20_jread(_F20_SEEN, [])
    fresh = []
    for url in ([beside] if security else []) + [main]:
        got = []
        if _f20_check(murl=url, out=got)[0] is None and got[0] not in fresh:
            fresh.append(got[0])
    known, found = [], []
    for man in fresh + [m for m in (seen if isinstance(seen, list) else []) if m not in fresh]:
        err, summ = _f20_validate(man, main)   # not newer any more, or the key was changed
        if err is None and summ["kind"] == "code":   # a new key is always accepted by hand
            known.append(man)
            found.append((man, summ))
    _f20_jwrite(_F20_SEEN, known[:40])
    floor = max((_f20_vkey(summ["floor"]) for _, summ in found), default=None)
    due = [x for x in found if _f20_vkey(x[1]["version"]) >= floor and (
        security and x[1]["security"]
        or auto and _f20_out_days(x[1]) >= _f20_number("update_wait_days", 3, 0, 365))]
    return max(due, key=lambda x: _f20_vkey(x[1]["version"]), default=None)


def _f20_auto_drop(man):
    seen = _f20_jread(_F20_SEEN, [])
    _f20_jwrite(_F20_SEEN, [m for m in (seen if isinstance(seen, list) else []) if m != man])


_f20_posts = {}           # number -> time.monotonic() of the requests that change something and are not done
_f20_post_no = itertools.count()
_f20_wants = _f20_th.Event()  # set while an update waits: a long task older than a day makes room between two steps
_f20_hold = _f20_th.Event()   # set for the last seconds before a restart: nothing new begins
_F20_LONG_POST = 10
_F20_PATIENCE = 1800         # one round of waiting; then it looks at the lists again
_F20_JOB_AGE = 24 * 3600      # a command that runs longer is a service, and it survives the restart anyway
_F20_BUSY = "NOIR is working again"


def _f20_work():
    """What a restart would cut off, in words."""
    now, seats = _f20_time.monotonic(), list(_gr_seats.values())
    return [text for text, on in (
        ("an answer", _CANCEL_EVENTS or _STREAMS or any(j.get("state") == "running" for j in list(_U28_JOBS.values()))),
        ("a task", _f18_inflight), ("a loop", _u44_inflight), ("an answer in a group chat", any(x.busy for x in seats)),
        ("a backup", _f22_auto_active.locked()), ("a model download", any(j.get("running") for j in list(_embed_pulls.values()))),
        ("an upload, an import or an answer for an app", any(now - at > _F20_LONG_POST for at in list(_f20_posts.values())))) if on]


def _f20_quiet():
    return not _f20_work()


def _f20_jobs():
    """Commands that the AI started in the background. A restart does not end them, but the AI is not done yet."""
    try:
        jobs = [_sjob_load(d.name) for d in SHELL_JOB_DIR.iterdir() if _sjob_id_ok(d.name)]
    except OSError:
        return False
    return any(m and m.get("ended") is None and 0 <= _f20_time.time() - (m.get("started") or 0) < _F20_JOB_AGE
               and _sjob_pid_alive(m.get("pid"), m.get("pstart")) and not _sjob_is_zombie(m.get("pid")) for m in jobs)


def _f20_waits_for():
    """Why an update without a click does not begin now. Empty: it may."""
    return _f20_work() + (["a command in the background"] if _f20_jobs() else []) + (["a long task"] if _long_working() else [])


def _f20_ready():
    """The last look before the swap. If it is True, nothing new begins until the restart or _f20_hold.clear()."""
    _f20_hold.set()
    end = _f20_time.monotonic() + _F20_LONG_POST + 1
    while _f20_posts and _f20_time.monotonic() < end:
        _f20_time.sleep(0.05)
    if not _f20_posts and not _f20_waits_for():
        return True
    _f20_hold.clear()
    return False


def _f20_wait(limit):
    """Waits until the AI is done. False if that takes longer than limit seconds."""
    end = _f20_time.monotonic() + limit
    try:
        while True:
            work = _f20_waits_for()
            if not work:
                return True
            (_f20_wants.set if work == ["a loop"] else _f20_wants.clear)()
            if _f20_time.monotonic() > end:
                return False
            _f20_time.sleep(5)
    finally:
        _f20_wants.clear()


def _f20_post_gate(original):
    def do_POST(self):
        path = self.path.split("?")[0]
        if "/api/ha/" in path or "/api/update/" in path:
            return original(self)
        number = next(_f20_post_no)
        _f20_posts[number] = _f20_time.monotonic()
        try:
            if _f20_hold.is_set():
                self.close_connection = True
                self._json(503, {"error": "NOIR is installing an update. Please try again in a moment."})
            else:
                original(self)
        finally:
            _f20_posts.pop(number, None)
    return do_POST


MaraHandler.do_POST = _f20_post_gate(MaraHandler.do_POST)


def _f20_auto_run():
    """One look at the lists, and the update if one is due. The caller holds _f20_auto_lock."""
    try:
        now = _f20_time.time()
        note = _f20_auto_note(last_look=now)
        pick = _f20_auto_pick()
        if pick is None:
            return
        man, summ = pick
        version = summ["version"]
        if note.get("tried") == version and now - note.get("tried_at", 0) < _F20_RETRY:
            return
        if not _f20_all_begin():
            _f20_auto_note(last_look=now - _F20_EVERY + 600)     # another NOIR here is being updated; look again in ten minutes
            return
        what = ("Security update " if summ["security"] else "Version ") + version
        end = _f20_time.monotonic() + _F20_PATIENCE
        _f20_auto_note(waiting=version)
        if not _f20_wait(_F20_PATIENCE):
            _f20_auto_note(last_look=_f20_time.time() - _F20_EVERY + 300)   # it never cuts in; look again in five minutes
            return
        if _ha_on() and not _ha_auto_update(man, summ):
            return             # both servers, one after the other
        err, _ = _f20_stage(man=man)
        if err and not summ["security"]:
            _f20_auto_drop(man)   # its files were taken away: the publisher does not want it any more
            log.info("update %s left out: %s", version, err)
            return
        if err is None:
            err, pair = _f20_staged()
        while err is None:
            err, info = _f20_prepare(*pair, ready=_f20_ready)   # test start, snapshot of the databases, swap
            if err != _F20_BUSY:
                break
            if not _f20_wait(max(0, end - _f20_time.monotonic())):
                _f20_auto_note(last_look=_f20_time.time() - _F20_EVERY + 300)
                return
            err = None
        _f20_auto_note(tried=version, tried_at=now)
        if err:
            _f20_auto_note(problem="%s could not be installed: %s" % (what, err))
            log_event(_f20_owner_name(), "update.auto", version=version, ok=0, reason=err[:100])
            return
        log_event(_f20_owner_name(), "update.auto", version=version, ok=1, reason="security" if summ["security"] else "waited")
        _f20_restart(info["stamp"])
    except Exception:
        log.exception("update without a click failed")
    finally:
        _f20_hold.clear()
        _f20_all_end()
        _f20_auto_lock.release()


def _f20_auto_tick():
    if not (_f20_security_on() or _f20_auto_on()) or not _ha_active() or _ha_on() and _ha_rolling():
        return
    note = _f20_jread(_F20_AUTO, {})
    last = note.get("last_look", 0) if isinstance(note, dict) else 0
    if 0 <= _f20_time.time() - last < _F20_EVERY or _f20_time.time() - START_TIME < 300:
        return
    if _f20_auto_lock.acquire(blocking=False):
        _f20_th.Thread(target=_f20_auto_run, daemon=True, name="automatic-update").start()


def _f20_trial():
    trial = _f20_jread(_F20_TRIAL)
    if not isinstance(trial, dict):
        return None
    try:
        live = _f20_hashlib.sha256(Path(_F20_SRC).read_bytes()).hexdigest()
    except OSError:
        return None
    if live != trial.get("new_sha"):   # somebody replaced the code since
        _F20_TRIAL.unlink(missing_ok=True)
        return None
    return trial


def _f20_go_back(trial, reason, databases=True):
    """The old code comes back and starts. Returns only if that is impossible.
    The databases stay as they are at first, so nothing that was written meanwhile is lost. Only if
    the old code cannot start with them, the copies from before the update come back, too."""
    try:
        snap = Path(trial["snap"])
        if trial.get("back"):
            if trial.get("restored") or not databases:
                _F20_TRIAL.unlink(missing_ok=True)
                return
            aside = snap / "after-the-update"
            aside.mkdir(mode=0o700, exist_ok=True)
            for name, path in (("conversations.db", Path(DB_PATH)), ("users.db", Path(REGISTRY_PATH))):
                tmp = path.with_name(path.name + ".f20old")
                _f20_shutil.copyfile(snap / name, tmp)
                _f20_os.chmod(tmp, 0o600)
                _ha_forget(tmp)      # its log ends too early; the second server has the newer data
                for end in ("", "-wal", "-shm"):
                    if Path(str(path) + end).exists():
                        _f20_shutil.move(str(path) + end, str(aside / (name + end)))
                _f20_os.replace(tmp, path)
            _f20_jwrite(_F20_TRIAL, dict(trial, restored=True, starts=0))
            _f20_auto_note(problem="Version %s did not work here and had changed the databases. NOIR went back to %s and to the "
                           "databases from just before the update. The changed ones are in %s." % (trial["to"], trial["from"], aside))
            log.error("update to %s taken back together with the databases: %s", trial["to"], reason)
        else:
            old = (snap / "marahome.py").read_bytes()
            if _f20_hashlib.sha256(old).hexdigest() != trial["old_sha"]:
                raise ValueError("the saved code was changed")
            _f20_put_code(old)
            _f20_jwrite(_F20_TRIAL, dict(trial, back=True, new_sha=trial["old_sha"], starts=0))
            _F20_PENDING.unlink(missing_ok=True)
            _f20_auto_note(problem="Version %s did not work here (%s). NOIR went back to %s." % (trial["to"], reason, trial["from"]))
            log.error("update to %s taken back: %s", trial["to"], reason)
        _f20_os.execv(sys.executable, [sys.executable, _F20_SRC] + list(sys.argv[1:]))
    except Exception:
        log.exception("going back to the old version failed")


def _f20_trial_boot():
    """Counts the starts of a version on trial: one that is killed again and again has failed, too."""
    trial = _f20_trial()
    if trial:
        trial["starts"] = int(trial.get("starts", 0)) + 1
        _f20_jwrite(_F20_TRIAL, trial)
        if trial["starts"] > 3:
            _f20_go_back(trial, "it started %d times without answering" % (trial["starts"] - 1))


def _f20_failed_start(failure):
    trial = _f20_trial()
    if trial and not (isinstance(failure, SystemExit) and failure.code in (0, None)):
        # NOIR ends with SystemExit when a setting or the port is the reason. No database helps there.
        _f20_go_back(trial, "it ended at the start with " + type(failure).__name__, not isinstance(failure, SystemExit))


def _f20_answers():
    import http.client as _hc
    import ssl as _ssl
    host = {"0.0.0.0": "127.0.0.1", "::": "::1", "": "127.0.0.1"}.get(HOST, HOST)
    if TLS_SERVED:   # only asks itself whether it is alive, so the certificate does not matter
        client = _hc.HTTPSConnection(host, PORT, timeout=5, context=_ssl._create_unverified_context())
    else:
        client = _hc.HTTPConnection(host, PORT, timeout=5)
    try:
        client.request("GET", "/health")
        return client.getresponse().status == 200
    except Exception:
        return False
    finally:
        client.close()


def _f20_trial_watch():
    trial = _f20_trial()
    if not trial:
        return
    def watch():
        end, good = _f20_time.monotonic() + _F20_TRIAL_TIME, 0
        while _f20_time.monotonic() < end:
            good = good + 1 if _f20_answers() else 0
            if good >= 6:
                _f20_all_passed(trial)
                _F20_TRIAL.unlink(missing_ok=True)
                _f20_clog("NOIR " + VERSION + " answers; the trial is over")
                return
            _f20_time.sleep(5)
        _f20_go_back(trial, "it did not answer", databases=False)
    _f20_th.Thread(target=watch, daemon=True, name="update-trial").start()
