# Backups of the app, kept on this server. A part of NOIR: noir.py says how the parts belong together.
# The phone encrypts them with a password that never comes here. So all this server can do is keep them, and it takes nothing
# that is not encrypted. Every phone has a folder of its own, and every account sees only its own phones.

_PB_DIR = STATE / "phone_backups"
_PB_MAGIC = b"NOIRENC1"                 # how an encrypted backup of the app begins
_PB_NAME = re.compile(r"NOIR_(?:backup|before_update)_\d{4}-\d\d-\d\d_\d\d-\d\d-\d\d\.noir")
_PB_PIECE = 8 * 1024 * 1024
_PB_FREE = 2 * 1024 * 1024 * 1024       # that much of the disk stays free
_PB_GB = 50                             # for each account, until the owner chooses something else
_PB_PART_AGE = 7 * 86400
_PB_LOCK = Lock()


def _pb_folder_name(text):
    text = str(text or "")
    if not re.fullmatch(r"[^\W_](?:[\w -]{0,58}[\w-])?", text):
        raise _MobileSyncError(400, "invalid folder")
    return text


def _pb_home(username):
    return _PB_DIR / hashlib.sha256(username.encode()).hexdigest()[:32]


def _pb_file(username, folder, name):
    if not _PB_NAME.fullmatch(str(name or "")):
        raise _MobileSyncError(400, "invalid backup name")
    return _pb_home(username) / _pb_folder_name(folder) / name


def _pb_limit():
    """In bytes. 0 = the owner does not want any here."""
    try:
        return max(0, int(get_setting("phone_backup_gb", "", DAEMON_OWNER) or _PB_GB)) * 1024 ** 3
    except ValueError:
        return _PB_GB * 1024 ** 3


def _pb_list(username):
    """Everything that is there, the newest first. What never became complete goes after a week."""
    items, used = [], 0
    for path in _pb_home(username).glob("*/*"):
        try:
            info = path.stat()
            if path.suffix == ".part":
                if time.time() - info.st_mtime > _PB_PART_AGE:
                    path.unlink()
                else:
                    used += info.st_size
            elif _PB_NAME.fullmatch(path.name):
                used += info.st_size
                items.append({"folder": path.parent.name, "name": path.name, "size": info.st_size, "at": int(info.st_mtime)})
        except FileNotFoundError:
            continue
    items.sort(key=lambda i: i["name"][-24:], reverse=True)
    return {"items": items, "used": used, "limit": _pb_limit()}


def _pb_number(query, key):
    if not re.fullmatch(r"\d{1,15}", query.get(key, "")):
        raise _MobileSyncError(400, "invalid " + key)
    return int(query[key])


def _pb_piece(handler, username, query):
    """One piece of a backup. Without a body it only tells how much is there already, so that a phone can go on after a break."""
    path, size, at = _pb_file(username, query.get("folder"), query.get("name")), _pb_number(query, "size"), _pb_number(query, "at")
    keep = min(max(_pb_number(query, "keep"), 1), 100)
    body = handler._read_body(_PB_PIECE)
    if body is None:
        return None
    part = path.with_name(path.name + ".part")
    with _PB_LOCK:
        if path.exists():
            if path.stat().st_size == size:
                return {"have": size, "done": True}
            raise _MobileSyncError(409, "another backup with this name is there already")
        have = part.stat().st_size if part.exists() else 0
        if have > size:
            part.unlink()
            have = 0
        if not body or at != have:
            return {"have": have, "done": False}
        if hashlib.sha256(body).hexdigest() != handler.headers.get("X-Noir-Sha256", ""):
            raise _MobileSyncError(400, "the piece did not arrive as it was sent")
        if at + len(body) > size:
            raise _MobileSyncError(400, "this is more than the backup has")
        if at == 0:
            if not body.startswith(_PB_MAGIC):
                raise _MobileSyncError(422, "the backup is not encrypted")
            now, limit = _pb_list(username), _pb_limit()
            # The oldest of this phone goes when the new one is complete. For a moment both are there.
            if not limit:
                raise _MobileSyncError(403, "the owner of this NOIR server turned app backups off")
            if now["used"] + size > limit:
                raise _MobileSyncError(507, "the space for app backups on this NOIR server is used up")
        if shutil.disk_usage(STATE).free - (size - at) < _PB_FREE:
            raise _MobileSyncError(507, "the NOIR server does not have enough free disk space")
        for folder in (_PB_DIR, _pb_home(username), part.parent):
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(os.open(part, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600), "ab") as out:
            out.write(body)
            if at + len(body) == size:
                out.flush()
                os.fsync(out.fileno())
        if at + len(body) < size:
            return {"have": at + len(body), "done": False}
        os.replace(part, path)
        # Only the regular ones of this phone. Those made before an update are few, and the user deletes them.
        for old in sorted(path.parent.glob("NOIR_backup_*.noir"), reverse=True)[keep:]:
            old.unlink(missing_ok=True)
    log_event(username, "phone.backup", size_mb=size // 1024 ** 2)
    return {"have": size, "done": True}


def _pb_delete(username, folder, name):
    path = _pb_file(username, folder, name)
    with _PB_LOCK:
        if not path.exists():
            raise _MobileSyncError(404, "this backup is not here any more")
        path.unlink()
        path.with_name(name + ".part").unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            path.parent.rmdir()         # only if it is empty


def _pb_send(handler, username, query):
    """The file as it is, encrypted. from = where a phone goes on after a break."""
    try:
        source = open(_pb_file(username, query.get("folder"), query.get("name")), "rb")
    except OSError:
        raise _MobileSyncError(404, "this backup is not here any more") from None
    with source:
        size, start = os.fstat(source.fileno()).st_size, _pb_number(query, "from") if "from" in query else 0
        if start > size:
            raise _MobileSyncError(416, "the backup is shorter than that")
        source.seek(start)
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        handler.send_header("Content-Length", str(size - start))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Content-Disposition", 'attachment; filename="%s"' % query["name"])
        handler.end_headers()
        shutil.copyfileobj(source, handler.wfile, 1024 * 1024)


def _pb_handler(handler, user, action, write):
    """/backups of the app and /api/phone-backups of the page."""
    username, query = user["username"], dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(handler.path).query))
    try:
        if not write and action == "":
            result = _pb_list(username)
            if user["role"] == "owner":
                result["own"] = True
        elif not write and action == "file":
            return _pb_send(handler, username, query)
        elif write and action == "piece":
            result = _pb_piece(handler, username, query)
        elif write and action in ("delete", "limit"):
            body = handler._json_object_body(4096)
            if body is None:
                return
            if action == "delete":
                _pb_delete(username, body.get("folder"), body.get("name"))
            elif user["role"] != "owner":
                raise _MobileSyncError(403, "only the owner of this server can change this")
            elif not isinstance(body.get("gb"), int) or isinstance(body["gb"], bool) or not 0 <= body["gb"] <= 100000:
                raise _MobileSyncError(400, "that is not a number of gigabytes")
            else:
                set_setting("phone_backup_gb", str(body["gb"]), DAEMON_OWNER)
            result = dict(_pb_list(username), **({"own": True} if user["role"] == "owner" else {}))
        else:
            raise _MobileSyncError(404, "unknown mobile sync route")
    except _MobileSyncError as err:
        return handler._json(err.status, {"error": str(err)})
    except OSError as err:
        log.warning("App backup: %s", err)
        return handler._json(507 if err.errno == 28 else 500, {"error": "the NOIR server could not store or read the backup"})
    if result is not None:
        handler._json(200, result)


def _pb_page(handler, action, write):
    user = handler._need_user()
    if user is None:
        return
    if user["role"] == "guest" or _is_share_principal(user["username"]) or action == "piece":
        return handler._json(403, {"error": "app backups require a regular account"})
    _pb_handler(handler, user, action, write)


LOG_CATALOG["phone.backup"] = ("basic", "info", "The app stored an encrypted backup on this server", "size_mb")
