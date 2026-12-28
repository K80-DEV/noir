# The keys of AI and search services, sealed in the settings. A part of NOIR: noir.py says how the parts belong together.

# Sealed keys ---------------------------------------------------------------
# A key of a service stands in the table "settings". Sealed, its row holds a "CV1." text that only the key of the vault opens. It
# stays in its row, so the second server, backups and the family rules find it where it always was, and get_setting opens it.
# Sealing needs the key of the vault from then on. A key that NOIR made in its own folder is always there, so there it is on by
# itself. A key on a stick or in /run may be missing after a restart, and then no model would answer. There the owner decides.
_KEYS_ON = "keys_sealed"      # setting of the owner: "1", "0", or none for "by itself"
_KEYS_EVERY = 300
_keys_open = {}               # (user, setting, sealed text) -> (mark of the vault key, text)
_keys_lock = Lock()
_keys_wake = Event()


def _keys_secret(key):
    return key.startswith(EXPORT_SECRET_PREFIXES) or key in EXPORT_SECRET_NAMES


def _keys_rows(db, sealed):
    """(user, setting, value) of every key that is sealed, or of every one that is not."""
    return [row for row in db.execute("SELECT username, key, value FROM settings WHERE value<>'' AND substr(value,1,4)%s'CV1.'"
                                      % ("=" if sealed else "<>")) if _keys_secret(row[1])]


def _keys_count():
    """How many keys are sealed and how many are not."""
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        return len(_keys_rows(db, True)), len(_keys_rows(db, False))


def _keys_unseal(username, key, sealed, master=None):
    """The text of a sealed key, or None if the key of the vault is not here. Without the key of the vault, nothing that was
    opened before is given out either."""
    master = master or (_vault_master_key() if VAULT_CRYPTO_OK else None)
    if master is None:
        return None
    mark, name = _vault_kcv(master), (username, key, sealed)
    with _keys_lock:
        known = _keys_open.get(name)
    if known and known[0] == mark:
        return known[1]
    try:
        text = vault_decrypt(master, username, "setting:" + key, sealed).decode("utf-8")
    except Exception:
        return None
    with _keys_lock:
        while len(_keys_open) >= 500:
            del _keys_open[next(iter(_keys_open))]
        _keys_open[name] = (mark, text)
    return text


def _keys_locked(username, key):
    """Whether there is a key that cannot be opened now. That is not the same as no key."""
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        row = db.execute("SELECT value FROM settings WHERE username=? AND key=?", (username, key)).fetchone()
    return bool(row and row[0].startswith("CV1.") and _keys_unseal(username, key, row[0]) is None)


def _keys_unreadable():
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        return sum(_keys_unseal(*row) is None for row in _keys_rows(db, True))


def _keys_waits():
    """Why keys are not sealed now: "" if they are, "off" if nobody wants it, or a reason in words."""
    wanted = get_setting(_KEYS_ON, "", DAEMON_OWNER)
    if not VAULT_CRYPTO_OK:
        return "the encryption library is missing"
    vault = _vault_lockbox_state()
    if wanted == "0" or wanted != "1" and vault["scope"] != "box":
        return "off"
    if not vault["ready"]:
        return "the key of the vault is not here"
    if _F20_TRIAL.exists():
        return "an update is still being tested"      # going back must find everything as it was
    if _ha_on():
        if not _ha_active():
            return "the other server is the active one"
        if _ha.peer.get("vault") != _keys_mark():
            return "the second server needs this version and the same key of the vault"
    return ""


def _keys_mark():
    """Tells the second server which key of the vault is here, without the key."""
    master = _vault_master_key() if VAULT_CRYPTO_OK else None
    return _vault_kcv(master) if master else ""


def _keys_store(username, key, value):
    """What to write into the settings for a new value."""
    value = str(value)
    if not value or not _keys_secret(key) or _keys_waits():
        return value
    return _keys_sealed(_vault_master_key(), username, key, value) or value


def _keys_sealed(master, username, key, value):
    """The sealed text, or None if it does not open again."""
    if master is None:
        return None
    sealed = vault_encrypt(master, username, "setting:" + key, value.encode("utf-8"))
    return sealed if vault_decrypt(master, username, "setting:" + key, sealed).decode("utf-8") == value else None


def _keys_change(db, seal, master):
    """Seals or opens every key in a database. Returns how many. A key goes only after the sealed one was read back."""
    done = 0
    db.execute("PRAGMA secure_delete=ON")      # the old text must not stay in the free space of the file
    for username, key, value in _keys_rows(db, not seal):
        new = _keys_sealed(master, username, key, value) if seal else _keys_unseal(username, key, value, master)
        if new is None:
            continue
        with db:
            changed = db.execute("UPDATE settings SET value=? WHERE username=? AND key=? AND value=?", (new, username, key, value)).rowcount
            stored = db.execute("SELECT value FROM settings WHERE username=? AND key=?", (username, key)).fetchone()[0]
            if changed and seal and vault_decrypt(master, username, "setting:" + key, stored).decode("utf-8") != value:
                raise ValueError("a sealed key could not be read back")      # takes this change back
        done += changed
    return done


def _keys_all(seal):
    master = _vault_master_key() if VAULT_CRYPTO_OK else None
    if master is None:
        return 0
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        done = _keys_change(db, seal, master)
        if done:
            with contextlib.suppress(sqlite3.Error):
                db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    if done:
        log_event(DAEMON_OWNER, "vault.keys", sealed=int(seal), count=done)
    return done


def _keys_open_copy(path):
    """A backup is encrypted with its own password. The keys in it are open, so that another machine and an older NOIR can use it."""
    master = _vault_master_key() if VAULT_CRYPTO_OK else None
    if master:
        with contextlib.closing(sqlite3.connect(path)) as db:
            _keys_change(db, False, master)


def _keys_start():
    def loop():
        _keys_wake.wait(60)
        while True:
            _keys_wake.clear()
            try:
                if not _keys_waits() and _keys_count()[1]:
                    _keys_all(True)
            except Exception:
                log.exception("the keys could not be sealed")
            _keys_wake.wait(_KEYS_EVERY)
    if _keys_count()[0] and not _keys_mark():
        log.warning("the keys of the AI services are sealed, and the key of the vault is not here: they work again when it is back")
    Thread(target=loop, daemon=True, name="keys").start()


def _keys_state():
    sealed, plain = _keys_count()
    return {"sealed": sealed, "plain": plain, "waits": _keys_waits(), "locked": _keys_unreadable() if sealed else 0}


def _keys_switch(h, u):
    body = h._json_object_body(1024)
    if body is None:
        return
    on = body.get("on")
    if not isinstance(on, bool):
        h._json(400, {"error": "on must be true or false"})
        return
    if _ha_on() and not _ha_active():
        h._json(409, {"error": "The other server is the active one. Change it there."})
        return
    if _vault_master_key() is None:
        h._json(409, {"error": "The key of the vault is not here, so nothing can be changed now."})
        return
    set_setting(_KEYS_ON, "1" if on else "0", DAEMON_OWNER)
    if not on:
        _keys_all(False)
    elif not _keys_waits():
        _keys_all(True)
    h._json(200, dict(_vault_lockbox_state(), ok=True, keys=_keys_state()))


def _keys_cli():
    """--open-keys: for going back to a NOIR that does not know sealed keys."""
    if _keys_mark() == "" and _keys_count()[0]:
        print("The key of the vault is not here. Put it back first, nothing was changed.", file=sys.stderr)
        return 1
    set_setting(_KEYS_ON, "0", DAEMON_OWNER)
    done = _keys_all(False)
    left = _keys_count()[0]
    print("%d keys of services are open again and stay open. You can seal them again on the page of the vault key." % done)
    if left:
        print("%d could not be opened. Enter them again in the settings." % left, file=sys.stderr)
    return 1 if left else 0
