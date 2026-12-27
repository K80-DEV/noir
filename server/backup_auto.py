# Automatic backups, Nextcloud, restore from the website. A part of NOIR: noir.py says how the parts belong together.

# --- Automatic backups ---------------------------------------------------------
# Settings, the key made from the backup password and the last result are in one file, which
# no backup contains. The password itself is not saved.
F22_AUTO = STATE / "backup-auto.json"
F22_RESTORE_RESULT = STATE / "restore-result.json"
_F22_AUTO_NAME = re.compile(r"noir-auto-([0-9a-f]{6})-(\d{8}T\d{6})Z\.noirbackup")
_F22_AUTO_RETRY = 3600
_f22_auto_lock = Lock()      # F22_AUTO
_f22_auto_active = Lock()    # one automatic backup at a time


def _f22_auto_load():
    try:
        return json.loads(F22_AUTO.read_text())
    except FileNotFoundError:
        return {}


def _f22_auto_update(**changes):
    with _f22_auto_lock:
        config = dict(_f22_auto_load(), **changes)
        _f22_write_json(F22_AUTO, config)
    return config


def _f22_same_disk(folder):
    return _f22_os.stat(folder).st_dev == _f22_os.stat(STATE).st_dev


def _f22_auto_folder(text):
    """The checked folder for automatic backups. Creates the last part of the path if needed."""
    if not text.startswith("/") or "\x00" in text:
        raise ValueError("the folder must be a full path on the server, such as /mnt/nas/noir")
    folder = Path(_f22_os.path.realpath(text))
    for inside in [STATE] + [root for _, root in F22_TREES]:
        inside = Path(_f22_os.path.realpath(inside))
        if folder == inside or inside in folder.parents:
            raise ValueError("choose a folder outside of NOIR's own data folders")
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder) as probe:
            probe.write(b"x")
    except FileNotFoundError:
        raise ValueError("the folder %s does not exist" % folder.parent)
    except OSError as e:
        raise ValueError("NOIR cannot write to %s: %s" % (folder, e.strerror or type(e).__name__))
    return folder


def _f22_auto_list(config):
    """All automatic backups in the folder, newest first, also those of other NOIR servers."""
    found = []
    with contextlib.suppress(OSError):
        for entry in _f22_os.scandir(config.get("folder") or ""):
            match = _F22_AUTO_NAME.fullmatch(entry.name)
            if match and entry.is_file(follow_symlinks=False):
                made = _f22_dt.strptime(match[2], "%Y%m%dT%H%M%S").replace(tzinfo=_f22_tz.utc).timestamp()
                found.append({"name": entry.name, "bytes": entry.stat(follow_symlinks=False).st_size,
                              "made": made, "own": match[1] == config.get("id"),
                              "incomplete": entry.name in config.get("incomplete", [])})
    return sorted(found, key=lambda x: x["made"], reverse=True)


def _f22_auto_file(name):
    config = _f22_auto_load()
    if name not in [x["name"] for x in _f22_auto_list(config)]:
        raise ValueError("this backup does not exist any more")
    return Path(config["folder"]) / name


def _f22_auto_slot(config, now, following=False):
    """The latest planned time up to [now], or the first one after it."""
    local = _f22_dt.fromtimestamp(now, _f18_zone(DAEMON_OWNER))
    hour, minute = (int(x) for x in config["time"].split(":"))
    for days in range(0, 9):
        day = local.replace(tzinfo=None) + _f22_timedelta(days=days if following else -days)
        slot = day.replace(hour=hour, minute=minute, second=0, microsecond=0, tzinfo=local.tzinfo)
        stamp = slot.timestamp() if local.tzinfo else slot.astimezone().timestamp()
        if (config["every"] == "day" or day.weekday() == config["weekday"]) and (stamp > now) == following:
            return stamp


def _f22_auto_due(config, now):
    if not config.get("enabled"):
        return False
    slot = _f22_auto_slot(config, now)
    return slot > max(config["since"], config.get("last_ok") or 0) and now - (config.get("last_try") or 0) >= (
        _F22_AUTO_RETRY if (config.get("last_try") or 0) >= slot else 0)


def _f22_auto_remove_old(config):
    """Deletes this server's oldest backups. The newest one that has everything always stays."""
    own = [x for x in _f22_auto_list(config) if x["own"]]
    keep = {x["name"] for x in own[:config["keep"]]}
    keep.update([x["name"] for x in own if not x["incomplete"]][:1])
    removed = 0
    for old in own:
        if old["name"] not in keep:
            _f22_os.unlink(Path(config["folder"]) / old["name"])
            removed += 1
    return removed


def _f22_auto_write(config, started):
    """Makes one backup, reads it back completely and only then gives it its name."""
    folder = Path(config["folder"])
    if not folder.is_dir():
        raise ValueError("the folder %s is not there - is its drive connected?" % folder)
    if config["other_disk"] and _f22_same_disk(folder):
        raise ValueError("the drive for %s is not connected" % folder)
    for entry in list(_f22_os.scandir(folder)):   # left by a crash
        if entry.name.startswith(".noir-auto-%s-" % config["id"]) and entry.name.endswith(".part"):
            _f22_os.unlink(entry.path)
    uploads = config["uploads"]
    need = 256 * 1024 * 1024 + sum(size for _, _, size in f22_files(uploads)[0])
    databases = sum(Path(path).stat().st_size for _, path in _f22_databases(uploads))
    need += databases * (2 if _f22_same_disk(folder) else 1)
    free = _f22_shutil.disk_usage(folder).free
    if free < need:
        raise ValueError("the backup needs up to %d MB of free space in %s, which has %d MB"
                         % (need // 1048576, folder, free // 1048576))
    key = _F22Key(_f22_b64.b64decode(config["salt"]), _f22_b64.b64decode(config["key"]))
    name = "noir-auto-%s-%s.noirbackup" % (config["id"], _f22_dt.fromtimestamp(started, _f22_tz.utc).strftime("%Y%m%dT%H%M%SZ"))
    partial = folder / ("." + name + ".part")
    try:
        with _f22_os.fdopen(_f22_os.open(partial, _f22_os.O_WRONLY | _f22_os.O_CREAT | _f22_os.O_EXCL
                                         | _f22_os.O_NOFOLLOW, 0o600), "wb") as out:
            stats = f22_export(out, key, uploads)
            out.flush()
            _f22_os.fsync(out.fileno())
        with open(partial, "rb") as written:
            f22_scan(written, key)
        _f22_os.replace(partial, folder / name)
        _f22_fsync_dir(folder)
    finally:
        with contextlib.suppress(OSError):
            _f22_os.unlink(partial)
    return name, stats


def _f22_auto_run():
    """One automatic backup, whatever the plan says. The caller holds _f22_auto_active."""
    started = time.time()
    try:
        config = _f22_auto_update(last_try=started, running=True)
        try:
            name, stats = _f22_auto_write(config, started)
            incomplete = [x["name"] for x in _f22_auto_list(config) if x["incomplete"]]
            note = ""
            if stats["vault_skipped"]:
                incomplete.append(name)
                note = ("%d saved passwords are missing from it, because the vault was locked"
                        % stats["vault_skipped"])
            config = _f22_auto_update(last_ok=started, last_name=name, last_error="", last_note=note,
                                      last_skipped=stats["skipped"][:50], incomplete=incomplete)
            removed = _f22_auto_remove_old(config)
            log_event(DAEMON_OWNER, "backup.auto", ok=1, bytes=stats["bytes"], removed=removed)
        except Exception as e:
            log.exception("automatic backup failed")
            reason = str(e) if isinstance(e, (ValueError, OSError)) else type(e).__name__
            _f22_auto_update(last_error=reason, last_error_at=time.time())
            log_event(DAEMON_OWNER, "backup.auto", ok=0, reason=reason[:100])
    finally:
        try:
            _f22_auto_update(running=False)
        finally:
            _f22_auto_active.release()


def _f22_auto_start():
    if not _f22_auto_active.acquire(blocking=False):
        return False
    Thread(target=_f22_auto_run, daemon=True, name="automatic-backup").start()
    return True


def _f22_auto_tick():
    if _f22_auto_due(_f22_auto_load(), time.time()):
        _f22_auto_start()


def _f22_problem():
    """A line for the owner's chat page when automatic backups stopped working."""
    config = _f22_auto_load()
    if config.get("enabled") and config.get("last_error"):
        return "The last automatic backup failed: " + config["last_error"]
    if _away_waiting(config) and (config.get("away_last") or {}).get("failed", 0) >= 3:
        return "The backups do not reach Nextcloud: " + config["away_last"]["error"]
    return None


def _f22_auto_status():
    config = _f22_auto_load()
    now = time.time()
    try:
        restore = json.loads(F22_RESTORE_RESULT.read_text())
    except FileNotFoundError:
        restore = None
    try:
        staged = json.loads((STAGE_DIR / "staged.json").read_text())
    except FileNotFoundError:
        staged = None
    status = {k: config.get(k) for k in ("last_ok", "last_name", "last_error", "last_error_at", "last_note", "last_skipped")}
    folder = config.get("folder") or str(BASE / "backups")
    status.update(
        enabled=bool(config.get("enabled")), every=config.get("every", "day"), weekday=config.get("weekday", 6),
        time=config.get("time", "03:30"), keep=config.get("keep", 7), uploads=config.get("uploads", True),
        folder=folder, has_password="key" in config, running=_f22_auto_active.locked(),
        same_disk=not config.get("other_disk", False), files=_f22_auto_list(config),
        next=_f22_auto_slot(config, now, True) if config.get("enabled") else None,
        zone=get_setting("timezone", "", DAEMON_OWNER) or _server_zone_name(), restore=restore,
        staged={k: staged.get(k) for k in ("created", "src_version", "bytes")} if staged else None,
        away=_away_status(config))
    return status


def _f22_api_auto(h):
    if _f22_guard(h) is not None:
        h._json(200, _f22_auto_status())


def _f22_api_auto_save(h):
    if _f22_guard(h) is None:
        return
    body = _f22_body_json(h, 8192)
    if body is None:
        return
    try:
        old, changes = _f22_auto_load(), {"enabled": body.get("enabled") is True}
        if changes["enabled"]:
            if not VAULT_CRYPTO_OK:
                raise ValueError("the server needs python3-cryptography for encrypted backups")
            every, clock = body.get("every"), str(body.get("time") or "")
            if every not in ("day", "week") or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", clock):
                raise ValueError("choose how often and at what time")
            weekday, keep = body.get("weekday", 6), body.get("keep")
            if weekday not in range(7) or type(keep) is not int or not 1 <= keep <= 365:
                raise ValueError("the number of backups to keep must be 1 to 365")
            folder = _f22_auto_folder(str(body.get("folder") or "").strip() or str(BASE / "backups"))
            password = str(body.get("password") or "")
            changes.update(every=every, weekday=weekday, time=clock, keep=keep, folder=str(folder),
                           other_disk=not _f22_same_disk(folder), uploads=body.get("uploads") is not False,
                           id=old.get("id") or os.urandom(3).hex())
            if password:
                if len(password) < 14:
                    raise ValueError("the backup password needs at least 14 characters")
                salt = os.urandom(16)
                changes.update(salt=_f22_b64.b64encode(salt).decode(),
                               key=_f22_b64.b64encode(_f22_backup_key(password, salt)).decode())
            elif "key" not in old:
                raise ValueError("choose a backup password")
            if not old.get("enabled") or (old["every"], old["weekday"], old["time"]) != (every, weekday, clock):
                changes["since"] = time.time()   # a new plan starts with its next time
        _f22_auto_update(**changes)
    except ValueError as e:
        h._json(400, {"error": str(e)})
        return
    h._json(200, _f22_auto_status())


def _f22_api_auto_run(h):
    if _f22_guard(h) is None:
        return
    if "key" not in _f22_auto_load():
        h._json(400, {"error": "turn automatic backups on and save first"})
    elif not _f22_auto_start():
        h._json(409, {"error": "a backup is already being made"})
    else:
        h._json(200, _f22_auto_status())


def _f22_api_auto_delete(h):
    if _f22_guard(h) is None:
        return
    body = _f22_body_json(h, 4096)
    if body is None:
        return
    try:
        _f22_auto_file(body.get("name")).unlink()
    except (ValueError, OSError) as e:
        h._json(400, {"error": str(e)})
        return
    h._json(200, _f22_auto_status())


def _f22_api_auto_file(h):
    if _f22_guard(h) is None:
        return
    name = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(h.path).query)).get("name") or ""
    try:
        source = open(_f22_auto_file(name), "rb")
    except (ValueError, OSError) as e:
        h._json(404, {"error": str(e)})
        return
    with source:
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Length", str(_f22_os.fstat(source.fileno()).st_size))
        h.send_header("Content-Disposition", 'attachment; filename="%s"' % name)
        h.end_headers()
        _f22_shutil.copyfileobj(source, h.wfile, F22_FRAME)


# --- Copies of the automatic backups in the owner's Nextcloud --------------------
# The newest backup is sent when it is not there yet. That is all there is to remember: a copy that
# broke off goes on later, and a server that was off sends what is missing. The app password is in
# the vault. The files are encrypted with the backup password before they leave.
_AWAY_LOGIN = "backup-nextcloud"    # vault entry; see _VAULT_OWN
_AWAY_RETRY = 3600
_AWAY_SIGN_IN = 1200                # Nextcloud keeps a sign-in open for 20 minutes
_away_active = Lock()               # one copy at a time
_away_now = {}                      # what is being sent
_away_pending = {}                  # the sign-in that waits for the browser


def _away_waiting(config):
    """The newest backup if it is not in Nextcloud yet, else None."""
    if not (config.get("away") or {}).get("on"):
        return None
    newest = next((x for x in _f22_auto_list(config) if x["own"]), None)
    return newest if newest and newest["name"] != (config.get("away_last") or {}).get("name") else None


def _away_pin(address):
    """nc_ip_pin, when the Nextcloud is the one that it was made for."""
    host = urllib.parse.urlsplit(address).hostname
    for c in _cx_list(DAEMON_OWNER):
        if c["id"] == "nextcloud" and urllib.parse.urlsplit(c["address"]).hostname == host:
            return (get_setting("nc_ip_pin", "", DAEMON_OWNER) or "").strip()
    return ""


def _away_cloud(away, use):
    return vault_use(DAEMON_OWNER, _AWAY_LOGIN, lambda password: use(_cx_away().Cloud(
        away["address"], away["login"], password, away["uid"], away["trusted"], _away_pin(away["address"]))))


def _away_copy(config, backup):
    """Sends one backup, and then deletes this server's oldest ones there. Returns how many."""
    away = config["away"]

    def told(sent, size):
        _away_now.update(name=backup["name"], sent=sent, bytes=size)

    def work(cloud):
        told(0, backup["bytes"])
        with open(Path(config["folder"]) / backup["name"], "rb") as source:
            cloud.send(source, away["folder"], backup["name"], told)
        if backup["incomplete"]:
            return 0     # the older ones have the passwords that this one lacks
        own = sorted((n for n in cloud.files(away["folder"]) if (_F22_AUTO_NAME.fullmatch(n) or [0, 0])[1] == config["id"]), reverse=True)
        for name in own[away["keep"]:]:
            cloud.delete(away["folder"], name)
        return len(own[away["keep"]:])
    return _away_cloud(away, work)


def _away_run(backup):
    """The caller holds _away_active."""
    config = _f22_auto_load()
    last = config.get("away_last") or {}
    try:
        try:
            removed = _away_copy(config, backup)
            result = {"name": backup["name"], "ok": time.time(), "bytes": backup["bytes"]}
            log_event(DAEMON_OWNER, "backup.copy", ok=1, bytes=backup["bytes"], removed=removed)
        except Exception as e:
            known = isinstance(e, (ValueError, OSError, RuntimeError, _cx_away().AwayError))
            log.warning("the copy of a backup failed: %s", e if known else type(e).__name__)
            reason = str(e) if known else type(e).__name__
            result = dict(last, error=reason, error_at=time.time(), failed=last.get("failed", 0) + 1, tried=backup["name"])
            log_event(DAEMON_OWNER, "backup.copy", ok=0, reason=reason[:100])
        now = _f22_auto_load().get("away") or {}
        if (now.get("address"), now.get("uid"), now.get("folder")) == tuple(config["away"][k] for k in ("address", "uid", "folder")):
            _f22_auto_update(away_last=result)      # else another place was chosen meanwhile
    finally:
        _away_now.clear()
        _away_active.release()


def _away_start(backup):
    if not _away_active.acquire(blocking=False):
        return False
    Thread(target=_away_run, args=(backup,), daemon=True, name="backup-copy").start()
    return True


def _away_tick():
    config = _f22_auto_load()
    backup = _away_waiting(config)
    last = config.get("away_last") or {}
    if backup and (last.get("tried") != backup["name"] or time.time() - last["error_at"] >= _AWAY_RETRY):
        _away_start(backup)


def _away_status(config):
    away, last = config.get("away"), config.get("away_last") or {}
    if not away:
        return None
    return dict({k: away[k] for k in ("address", "login", "folder", "keep", "on")}, now=dict(_away_now) or None,
                waiting=_away_waiting(config) is not None, last=last)


def _away_connect(address, trusted, login, password):
    """Tries the login, makes the folder and saves both."""
    cloud = _cx_away().Cloud(address, login, password, "", trusted, _away_pin(address))
    uid, old = cloud.who(), _f22_auto_load().get("away") or {}
    same = (old.get("address"), old.get("uid")) == (address, uid)
    folder = old["folder"] if same else "NOIR/Server"
    cloud.make(folder)
    _vault_seal(DAEMON_OWNER, _AWAY_LOGIN, "login", password)
    _f22_auto_update(away={"address": address, "trusted": trusted, "login": login, "uid": cloud.uid, "folder": folder,
                           "keep": old.get("keep", 7), "on": True},
                     away_last=dict(_f22_auto_load().get("away_last") or {}, failed=0, tried="") if same else {})
    log_event(DAEMON_OWNER, "backup.copy_connected")


def _away_api(h):
    if _f22_guard(h) is None:
        return
    body = h._json_object_body(8192)
    if body is None:
        return
    try:
        cloud = _cx_away()
        status, reply = _away_do(cloud, body)
    except (_cx()[2].NetError, cloud.AwayError, ValueError, RuntimeError) as e:
        status, reply = 400, {"error": str(e)}
    h._json(status, reply)


def _away_do(cloud, body):
    op, config = body.get("op"), _f22_auto_load()
    if op == "connect":
        if "key" not in config:
            raise ValueError("turn automatic backups on and save first")
        if _vault_master_key() is None:
            raise ValueError("the vault is locked, so the login cannot be saved")
        address, net = cloud.address(body.get("address")), _cx()[2]
        pin = _away_pin(address)
        p = urllib.parse.urlsplit(address)
        trusted = ""
        if p.scheme == "http":
            net.dial(p.hostname, p.port or 80, False, pin)
        else:
            trusted = _cx_certificate(net, address, pin) or ""
            if trusted and body.get("certificate") != trusted:
                return 409, {"certificate": trusted, "host": p.hostname}
        login, password = str(body.get("login") or "").strip(), str(body.get("password") or "").strip()
        if login or password:
            _away_connect(address, trusted, login, password)
            return 200, _f22_auto_status()
        page, token = cloud.sign_in(address, trusted, pin)
        _away_pending.clear()
        _away_pending.update(address=address, trusted=trusted, token=token, until=time.time() + _AWAY_SIGN_IN)
        return 200, {"open": page}
    if op == "wait":
        waiting = dict(_away_pending)
        if not waiting or time.time() > waiting["until"]:
            raise ValueError("the sign-in took too long. Start again")
        found = cloud.signed_in(waiting["address"], waiting["token"], waiting["trusted"], _away_pin(waiting["address"]))
        if found is None:
            return 200, {"waiting": True}
        _away_pending.clear()
        _away_connect(waiting["address"], waiting["trusted"], *found)
        return 200, _f22_auto_status()
    away = config.get("away")
    if not away:
        raise ValueError("no Nextcloud is connected")
    if op == "save":
        keep, folder = body.get("keep"), cloud.folder(body.get("folder"))
        if type(keep) is not int or not 1 <= keep <= 365:
            raise ValueError("the number of backups to keep must be 1 to 365")
        if folder != away["folder"]:
            _away_cloud(away, lambda c: c.make(folder) and None)
        _f22_auto_update(away=dict(away, keep=keep, folder=folder, on=body.get("on") is True),
                         away_last=config.get("away_last") if folder == away["folder"] else {})
    elif op == "send":
        backup = _away_waiting(config)
        if backup is None:
            raise ValueError("the newest backup is there already" if away["on"] else "copies are turned off")
        if not _away_start(backup):
            return 409, {"error": "a copy is already being sent"}
    elif op == "remove":
        note = ""
        try:
            _away_cloud(away, lambda c: c.forget())
        except (cloud.AwayError, RuntimeError) as e:
            note = "Delete the app password in Nextcloud yourself (Settings, Security): " + str(e)
        _cst_unseal(DAEMON_OWNER, _AWAY_LOGIN)
        _f22_auto_update(away=None, away_last=None)
        log_event(DAEMON_OWNER, "backup.copy_removed")
        return 200, dict(_f22_auto_status(), note=note)
    else:
        raise ValueError("unknown request")
    return 200, _f22_auto_status()


# --- Restore from the website ----------------------------------------------------
# A running NOIR never swaps its own databases (K80 ruling 2026-09-23). It checks the backup,
# then replaces itself with a new process that only restores (_f22_boot) and after that starts
# NOIR normally. The password goes there through a pipe, so it is never on disk or in the
# process list. If the restore fails or NOIR does not start with the restored data, the
# journal puts the old data back.
_F22_RESTORE_FD = "NOIR_RESTORE_FD"


def _f22_reexec():
    _f22_os.execv(sys.executable, [sys.executable, _f22_os.path.abspath(__file__)] + sys.argv[1:])


def _f22_api_restore(h):
    u = _f22_guard(h)
    if u is None:
        return
    body = _f22_body_json(h, 8192)
    if body is None:
        return
    if not _rate_allow("restore|" + str(u["id"]), 5, 1):
        h._json(429, {"error": "too many attempts - wait a minute"})
        return
    if not hmac.compare_digest(_hash_pw(str(body.get("account_password") or ""), u["salt"]), u["pw_hash"]):
        h._json(403, {"error": "your NOIR password is wrong"})
        return
    if body.get("confirm") != "REPLACE":
        h._json(400, {"error": "type REPLACE to confirm"})
        return
    source, password = str(body.get("source") or ""), str(body.get("password") or "")
    if not _F22_LOCK.acquire(blocking=False):
        h._json(409, {"error": "a backup is being made - try again when it is done"})
        return
    try:
        path = STAGE_DIR / "staged.cbk.json" if source == "staged" else _f22_auto_file(source)
        if F22_JOURNAL.exists():
            raise ValueError("an earlier restore is not finished - restart NOIR first")
        with open(path, "rb") as backup:
            manifest = f22_scan(backup, password)
        if manifest["legacy_unauthenticated"]:
            raise ValueError("this is a backup in the oldest format, which can only be restored on the command line")
        manifest = manifest["manifest"]
        need = 256 * 1024 * 1024 + sum(p["bytes"] for p in manifest["parts"]) + sum(
            p.stat().st_size for p in (DB_PATH, REGISTRY_PATH))
        free = _f22_shutil.disk_usage(STATE).free
        if free < need:
            raise ValueError("restoring needs %d MB of free disk space and the server has %d MB"
                             % (need // 1048576, free // 1048576))
        job = json.dumps({"path": str(path), "password": password, "source": source,
                          "created": manifest.get("created"), "at": time.time()}).encode()
        reader, writer = _f22_os.pipe()
        _f22_os.write(writer, job)   # far below the size of a pipe
        _f22_os.close(writer)
        _f22_os.set_inheritable(reader, True)
    except (ValueError, OSError) as e:
        _F22_LOCK.release()
        h._json(400, {"error": str(e)})
        return
    log_event(u["username"], "backup.restore", source="upload" if source == "staged" else "automatic",
              created=manifest.get("created"), src_version=manifest.get("src_version"))
    h._json(200, {"ok": True, "restarting": True})
    with contextlib.suppress(Exception):
        h.wfile.flush()
    _f22_os.environ[_F22_RESTORE_FD] = str(reader)
    try:
        _f22_reexec()
    except OSError:
        log.exception("restore could not start")
        del _f22_os.environ[_F22_RESTORE_FD]
        _f22_os.close(reader)
        _F22_LOCK.release()


def _f22_restore_result(**result):
    _f22_write_json(F22_RESTORE_RESULT, dict(result, finished=time.time()))


def _f22_boot():
    """Runs before anything opens a database. Does a restore that the website asked for, and
    undoes one that was interrupted or after which NOIR did not start."""
    for left in BASE.glob("restore-stage-*"):   # of a restore that a crash or power cut ended
        _f22_shutil.rmtree(left, ignore_errors=True)
    if not F22_JOURNAL.exists():
        for database in (DB_PATH, REGISTRY_PATH, STATE / "mobile_sync.db"):
            Path(str(database) + ".f22tmp").unlink(missing_ok=True)
    reader = _f22_os.environ.pop(_F22_RESTORE_FD, None)
    if reader is not None:
        with _f22_os.fdopen(int(reader), "rb") as pipe:
            job = json.loads(pipe.read())
        about = {"source": job["source"], "created": job["created"]}
        log.info("restoring the backup of %s", job["created"])
        try:
            done = f22_apply(job["path"], job["password"], trial=True)
            _f22_restore_result(ok=True, users=done["users"], conversations=done["conversations"],
                                missing=done["vault_reseal_failed"], snapshot=done["snapshot"], **about)
        except Exception as e:
            log.exception("restore failed, the data was not changed")
            _f22_restore_result(ok=False, error=str(e) or type(e).__name__, **about)
        _f22_reexec()
    if not F22_JOURNAL.exists():
        return
    journal = json.loads(F22_JOURNAL.read_text())
    if journal["state"] == "applied":
        _f22_write_json(F22_JOURNAL, dict(journal, state="starting"))
        return
    f22_rollback()
    log.error("the last restore did not finish or NOIR did not start with it - the data from before is back")
    _f22_restore_result(ok=False, error="NOIR did not start with the restored data, or the restore was interrupted")


def _f22_failed_start():
    """main() ended with an error. Straight after a restore, go back to the old data and start again."""
    with contextlib.suppress(OSError, ValueError):
        if json.loads(F22_JOURNAL.read_text())["state"] == "starting":
            log.exception("NOIR did not start with the restored data")
            _f22_reexec()   # _f22_boot then undoes it


def _f22_booted():
    """NOIR listens with the data it has, so a restore before this start is final."""
    if F22_JOURNAL.exists():
        F22_JOURNAL.unlink()
        with contextlib.suppress(FileNotFoundError, KeyError, ValueError):
            if json.loads(F22_RESTORE_RESULT.read_text())["source"] == "staged":
                _f22_shutil.rmtree(STAGE_DIR)


def _f22_cli_main(argv):
    # CLI parity (K80 canon: restore must be available when the daemon is dead).
    # Runs as whoever can read the state dir; never prints any secret value.
    import getpass as _f22_gp
    def _ask(label):
        try:
            return _f22_gp.getpass(label)
        except Exception:
            return sys.stdin.readline().rstrip("\n")
    def _arg(flag):
        i = argv.index(flag) if flag in argv else -1
        return argv[i + 1] if 0 <= i and i + 1 < len(argv) else None
    try:
        if "--export-backup" in argv:
            dest = _arg("--export-backup")
            if not dest:
                print("--export-backup needs a destination file path", file=sys.stderr)
                return 2
            pw = _ask("backup password: ")
            partial = dest + ".part"
            fd = _f22_os.open(partial, _f22_os.O_WRONLY | _f22_os.O_CREAT | _f22_os.O_TRUNC
                              | _f22_os.O_NOFOLLOW, 0o600)
            try:
                with _f22_os.fdopen(fd, "wb") as f:
                    st = f22_export(f, pw, "--no-uploads" not in argv)
                    f.flush()
                    _f22_os.fsync(f.fileno())
                _f22_os.replace(partial, dest)
            finally:
                with contextlib.suppress(OSError):
                    _f22_os.unlink(partial)
            log_event(DAEMON_OWNER, "backup.export", bytes=st["bytes"],
                      parts=st["parts"], uploads=st["uploads"],
                      vault_sealed=st["vault_sealed"],
                      vault_skipped=st["vault_skipped"],
                      files_skipped=st["files_skipped"], via="cli")
            print("wrote " + dest + " (" + str(st["bytes"]) + " bytes, " +
                  str(st["parts"]) + " parts, vault sealed " +
                  str(st["vault_sealed"]) + ", vault unresealable " + str(st["vault_skipped"]) +
                  ", files skipped " + str(st["files_skipped"]) + ")")
            if st["files_skipped"]:
                print("LEFT OUT:\n  " + "\n  ".join(st["skipped"]), file=sys.stderr)
            print("Store this file OFF this machine. The password IS the key - no recovery.")
            return 0
        if "--verify-backup" in argv:
            src = _arg("--verify-backup")
            if not src:
                print("--verify-backup needs a file path", file=sys.stderr)
                return 2
            pw = _ask("backup password: ")
            with open(src, "rb") as f:
                v = f22_scan(f, pw)
            s = _f22_summary(v["manifest"])
            print("manifest " + ("AUTHENTICATED" if v["manifest_authenticated"]
                                 else "UNAUTHENTICATED (legacy v1: structure enforced, provenance NOT; "
                                      "make a new backup after restore)"))
            print("VALID container: created " + str(s["created"]) + " from v" +
                  str(s["src_version"]) + ", uploads=" + str(s["uploads"]) +
                  ", vault re-sealable=" + str(s["vault_resealed"]))
            for p in s["parts"]:
                print("  part " + str(p["id"]) + " (" + str(p["bytes"]) + " bytes)")
            for name in v["manifest"].get("skipped_files") or []:
                print("  LEFT OUT " + str(name))
            return 0
        if "--import-backup" in argv or "--import-staged" in argv:
            # P1-I/S08: --import-staged applies what the Settings card stored. The daemon
            # MUST be stopped (systemd stop) or it will keep its open inodes.
            src = _arg("--import-backup") if "--import-backup" in argv else str(STAGE_DIR / "staged.cbk.json")
            if not src or not _f22_os.path.isfile(src):
                print("no such backup file (nothing staged yet?)" if src else "--import-backup needs a file path",
                      file=sys.stderr)
                return 2
            pw = _ask("backup password: ")
            with open(src, "rb") as f:
                s = _f22_summary(f22_scan(f, pw)["manifest"])
            print("backup OK: created " + str(s["created"]) + " from v" +
                  str(s["src_version"]) + ", " + str(len(s["parts"])) + " parts")
            if "--yes" not in argv:
                conf = input("This REPLACES every DB, identity, secrets and settings "
                             "on this box (daemon must be STOPPED). Type REPLACE: ")
                if conf.strip() != "REPLACE":
                    print("aborted, nothing touched")
                    return 2
            r = f22_apply(src, pw, allow_legacy=("--allow-legacy-v1" in argv))
            print("restored: users=" + str(r["users"]) + " conversations=" +
                  str(r["conversations"]) + " vault_resealed=" +
                  str(r["vault_resealed"]) + " snapshot=" + str(r["snapshot"]))
            print("start the daemon now and log in with the RESTORED accounts")
            return 0
    except ValueError as e:
        print("error: " + str(e), file=sys.stderr)
        return 1
    except OSError as e:
        print("error: " + str(e), file=sys.stderr)
        return 1
    return 2
# F22-END
# F16-BEGIN  (E2E extracts this block verbatim from the staged file)
