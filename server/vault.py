# The vault for keys. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# S4f11 creds vault - CV1 envelope. The master key is 4096 random bytes served
# by the key host (forced-command SSH, source-pinned) and staged by root at
# /run/cairn-vault.key - tmpfs only, the key NEVER touches disk. Per entry:
# fresh 16B salt -> scrypt(n=16384,r=8,p=1) -> AES-256-GCM, AAD binds
# username+name so a blob cannot be transplanted between rows or users.
# Tamper = IntegrityError = clean refusal, never garbage. No endpoint on this
# box returns a plaintext vault value. Ever. (K80: entered, never seen.)
# ---------------------------------------------------------------------------
# VAULT-CRYPTO-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
VAULT_KEY_PATH = os.environ.get("VAULT_KEY_PATH", "/run/cairn-vault.key")
VAULT_KEY_BYTES = 4096
VAULT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
VAULT_VALUE_CAP = 65536
VAULT_TYPES = ("secret", "api_key", "ssh_key", "password", "note")
try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _VAULT_AESGCM
    VAULT_CRYPTO_OK = True
except BaseException as _vce:  # R10-12: a broken cffi/pyo3 raises PanicException (BaseException)
    if isinstance(_vce, (KeyboardInterrupt, SystemExit)):
        raise
    _VAULT_AESGCM = None
    VAULT_CRYPTO_OK = False


def _vault_saved_path():
    # 0.7a ladder: optional single-line pointer file in BASE (NOIR_HOME). A PATH is
    # not a secret; the key bytes never live here and are never logged.
    try:
        p = (BASE / "vault-key-path.conf").read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return p or None

def _vault_key_candidates():
    # 0.7a key ladder (K80 ruling 2026-09-28): env VAULT_KEY_PATH wins when
    # explicitly set (the staging host, the F20 smoke harness, systemd
    # drop-ins), then the saved pointer file, then the canonical /run path,
    # then the box-generated vault.key in BASE. Deduped, in order.
    c = []
    if "VAULT_KEY_PATH" in os.environ:
        # U1b ENV-STRICT (0.7a pre-ship): when VAULT_KEY_PATH is set it IS
        # the ladder - no fallback, fail closed. Operators and harnesses get
        # exactly the file they named; nothing else can shadow it, and if it
        # is missing the vault stays sealed instead of silently using another.
        return [os.environ["VAULT_KEY_PATH"]]
    sp = _vault_saved_path()
    if sp:
        c.append(sp if os.path.isabs(sp) else str(BASE / sp))
    c.append("/run/cairn-vault.key")
    c.append(str(BASE / "vault.key"))
    out = []
    for p in c:
        if p not in out:
            out.append(p)
    return out

# R10-04: key-check value. HMAC(master, label) - proves WHICH key sealed the
# vault without storing anything that helps recover it. A different 4096-byte
# file on the ladder used to be adopted silently: old secrets stopped
# decrypting, new ones sealed under the new key (split vault), and backups
# dropped the unreadable ones without a word.
_VAULT_KCV_PATH = STATE / "vault-kcv"
_VAULT_KCV_NEG = {}
def _vault_kcv(k):
    return hmac.new(k, b"NOIR-VAULT-KCV-v1", hashlib.sha256).hexdigest()[:32]
def _vault_kcv_stored():
    try:
        v = _VAULT_KCV_PATH.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return v if re.fullmatch(r"[0-9a-f]{32}", v) else None
def _vault_kcv_write(k):
    tmp = str(_VAULT_KCV_PATH) + ".tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(_vault_kcv(k) + "\n")
        os.replace(tmp, str(_VAULT_KCV_PATH))
    except OSError:
        pass
def _vault_sealed_count():
    try:
        with sqlite3.connect(DB_PATH) as db:
            return int(db.execute("SELECT COUNT(*) FROM vault").fetchone()[0])
    except Exception:
        return 0
def _vault_key_mismatch(k):
    """True when k is NOT the key the existing sealed rows were made with.
    Empty vault: any key is fine (and becomes the recorded one)."""
    if not _vault_sealed_count():
        if _vault_kcv_stored() != _vault_kcv(k):
            _vault_kcv_write(k)
        return False
    want = _vault_kcv_stored()
    if want is not None:
        return not hmac.compare_digest(want, _vault_kcv(k))
    # upgrade path (vault predates the KCV): prove the key on real rows once
    fp = hashlib.sha256(k).hexdigest()
    if fp in _VAULT_KCV_NEG:
        return True
    try:
        with sqlite3.connect(DB_PATH) as db:
            rows = db.execute("SELECT username, name, blob FROM vault LIMIT 3").fetchall()
    except Exception:
        rows = []
    for r in rows:
        try:
            vault_decrypt(k, r[0], r[1], r[2])
        except Exception:
            continue
        _vault_kcv_write(k)
        return False
    _VAULT_KCV_NEG[fp] = True
    return True
def _vault_master_key():
    # Reads the staged master key. Returns bytes or None. NEVER logs key bytes.
    # 0.7a: walks the ladder (U1b: an explicit env VAULT_KEY_PATH is the
    # whole ladder). Re-read per use = unplugged USB fails closed.
    # R10-04: the first ladder key found must also be the key the vault was
    # sealed with - a wrong key is treated exactly like no key (fail closed).
    for _kp in _vault_key_candidates():
        try:
            with open(_kp, "rb") as f:
                k = f.read()
        except OSError:
            continue
        if len(k) == VAULT_KEY_BYTES:
            return None if _vault_key_mismatch(k) else k
    return None
def _lockbox_key_file_problem(path):
    """R10-04: what a real key file passes and junk does not. Returns error or None."""
    try:
        st = os.stat(path)
        with open(path, "rb") as f:
            k = f.read(VAULT_KEY_BYTES + 1)
    except OSError:
        return "no readable file at that path (or permissions deny the daemon)"
    if len(k) != VAULT_KEY_BYTES:
        return "key file must be exactly " + str(VAULT_KEY_BYTES) + " bytes; found " + str(len(k))
    if st.st_mode & 0o007:
        return ("key file is readable/writable by every account on this box (mode %o) - "
                "chmod 600 (or 0440 root:<daemon group>) first" % (st.st_mode & 0o777))
    if len(set(k)) < 64:
        return "that file is not random key material - make one with: head -c 4096 /dev/urandom"
    if _vault_key_mismatch(k):
        return ("that key does NOT match the key your existing sealed secrets use - adopting it "
                "would lock them all. Stage the original key instead.")
    return None


def _vault_lockbox_state():
    # 0.7a lockbox: describe vault-key truth for the UI. Paths + booleans +
    # sizes ONLY - key bytes are never read into a response object.
    cands = _vault_key_candidates()
    out = []
    live = None
    for p in cands:
        exists = False
        valid = False
        try:
            exists = os.path.isfile(p)
            if exists:
                valid = os.path.getsize(p) == VAULT_KEY_BYTES
        except OSError:
            pass
        if valid and live is None:
            try:
                with open(p, "rb") as f:
                    if len(f.read()) == VAULT_KEY_BYTES:
                        live = p
            except OSError:
                pass
        out.append({"path": p, "exists": bool(exists), "valid": bool(valid)})
    # R10-04: a live file that is the WRONG key is not "ready".
    _mism = False
    if live is not None:
        try:
            with open(live, "rb") as f:
                _mism = _vault_key_mismatch(f.read())
        except OSError:
            _mism = True
    if _mism:
        live = None
    scope = None
    if live is not None:
        if "VAULT_KEY_PATH" in os.environ:
            scope = "env"
        elif live == str(BASE / "vault.key"):
            scope = "box"
        elif live == "/run/cairn-vault.key":
            scope = "run"
        else:
            scope = "pointer"
    return {"ready": live is not None, "scope": scope, "path": live,
            "candidates": out, "env_strict": "VAULT_KEY_PATH" in os.environ,
            "key_mismatch": _mism, "sealed": _vault_sealed_count()}
def _lockbox_env_blocked(h):
    # ENV-STRICT (U1b) honesty: if VAULT_KEY_PATH is set, that path IS the
    # ladder - a generated file elsewhere would be unreachable. Say so plainly.
    if "VAULT_KEY_PATH" in os.environ:
        h._json(409, {"error": "this daemon has VAULT_KEY_PATH set explicitly, and explicit means exact: stage a key AT that path (see the install docs) instead of generating one here"})
        return True
    return False
def _lockbox_owner(h):
    # Returns the owner row, or None AFTER sending 401/403 (caller early-returns).
    u = h._auth_user()
    if not u or u["status"] != "active":
        h._json(401, {"error": "authentication required"})
        return None
    if u["role"] != "owner":
        h._json(403, {"error": "owner only"})
        return None
    return u
def _lockbox_write_key(path, mode_dir_note=None):
    # O_EXCL create + 0600 + urandom(4096). Returns None on success or a
    # (code, message) tuple. Removes partial files on write failure.
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return (409, "a key file already exists there; this step never overwrites a key")
    except OSError:
        return (500, "could not create the key file (permissions or path problem); nothing was changed")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(os.urandom(VAULT_KEY_BYTES))
    except OSError:
        try:
            os.unlink(path)
        except OSError:
            pass
        return (500, "key write failed; the partial file was removed")
    return None
# R10-03: memory-backed / virtual filesystems are never a "USB tier".
_LOCKBOX_VOLATILE_FS = frozenset(("tmpfs", "ramfs", "devtmpfs", "proc", "sysfs",
                                  "devpts", "securityfs", "debugfs", "tracefs",
                                  "hugetlbfs", "mqueue", "pstore", "bpf", "configfs",
                                  "cgroup", "cgroup2", "autofs", "fusectl"))
def _lockbox_fs_type(path):
    best, fst = "", None
    try:
        with open("/proc/self/mounts", encoding="utf-8") as f:
            for line in f:
                p = line.split()
                if len(p) < 3:
                    continue
                mp = p[1].replace("\\040", " ")
                if (path == mp or path.startswith(mp.rstrip("/") + "/")) and len(mp) >= len(best):
                    best, fst = mp, p[2]
    except OSError:
        return None
    return fst
def _lockbox_write_pointer(p):
    # R10-03: atomic, 0600, never through a planted symlink.
    tmp = str(BASE / "vault-key-path.conf.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(p + "\n")
        os.replace(tmp, str(BASE / "vault-key-path.conf"))
        return True
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False
def _lockbox_orphaned_vault(h):
    # R10-04: sealed secrets exist but their key is not staged (stick
    # unplugged, /run wiped by a reboot). Minting a NEW key here would split
    # the vault across two keys - restage the old one instead.
    n = _vault_sealed_count()
    if n:
        h._json(409, {"error": "%d secret(s) are sealed with a key that is not staged right now - "
                      "plug the stick back in / restage that key instead of minting a new one "
                      "(a new key would split the vault)" % n})
        return True
    return False
def _lockbox_gen_box(h, u):
    if _lockbox_env_blocked(h):
        return
    st = _vault_lockbox_state()
    if st["ready"]:
        h._json(409, {"error": "a vault key is already live (scope " + str(st["scope"]) + "); this step never overwrites a key - rotate via the install docs instead"})
        return
    if _lockbox_orphaned_vault(h):
        return
    p = str(BASE / "vault.key")
    err = _lockbox_write_key(p)
    if err is not None:
        h._json(err[0], {"error": err[1]})
        return
    log_event(u["username"], "vault.key_created", scope="box")
    h._json(200, {"ok": True, "ready": True, "scope": "box", "path": p})
def _lockbox_gen_usb(h, u):
    if _lockbox_env_blocked(h):
        return
    body = h._json_object_body()
    if body is None:
        return
    d = body.get("dir")
    if not isinstance(d, str) or not d.strip():
        h._json(400, {"error": "dir required: absolute path of the mounted USB directory"})
        return
    if body.get("confirm2") is not True:
        h._json(400, {"error": "confirm2 required: you must confirm you have a SECOND stick ready before a key is written - one stick is one accident away from losing everything", "need_second_stick": True})
        return
    st = _vault_lockbox_state()
    if st["ready"]:
        h._json(409, {"error": "a vault key is already live (scope " + str(st["scope"]) + "); this step never overwrites a key"})
        return
    real = os.path.realpath(d)
    if not os.path.isdir(real):
        h._json(400, {"error": "that directory does not exist on this machine - mount the stick first and type its exact path"})
        return
    base_real = str(BASE.resolve())
    try:
        under_base = os.path.commonpath([real, base_real]) == base_real
    except ValueError:
        under_base = False
    if real == base_real or under_base:
        h._json(400, {"error": "the USB tier must live OUTSIDE the data directory - a copy inside NOIR_HOME protects nothing the box-key did not already"})
        return
    try:
        same_dev = os.stat(real).st_dev == os.stat(base_real).st_dev
    except OSError:
        h._json(400, {"error": "cannot inspect that directory"})
        return
    if same_dev:
        h._json(400, {"error": "that directory sits on the SAME filesystem as the data directory - use the real flash drive mount point, not a folder on this box"})
        return
    _fst = _lockbox_fs_type(real)
    if _fst in _LOCKBOX_VOLATILE_FS:
        h._json(400, {"error": "that directory is on a " + _fst + " filesystem (memory-backed or virtual) - a key there dies at reboot and takes every secret with it; use the flash drive's own mount point"})
        return
    if _lockbox_orphaned_vault(h):
        return
    kp = os.path.join(real, "cairn-vault.key")
    err = _lockbox_write_key(kp)
    if err is not None:
        h._json(err[0], {"error": err[1]})
        return
    lines = [
        "THIS STICK IS YOUR SECRETS.",
        "",
        "- CLONE IT NOW to a second stick (copy cairn-vault.key). One stick is one accident from losing everything.",
        "- While this drive sits in this machine, it is your house key left in the front door.",
        "- Lose both sticks and the vault contents are gone by design. There is no recovery, not even for the daemon.",
        "- Rebooting this machine seals the vault until the drive is re-staged here.",
        "- Unplugging mid-use seals the vault the instant the key is next needed (fail closed).",
        "",
        "Path the daemon looks for: " + kp,
    ]
    try:
        # R10-03: O_NOFOLLOW - the stick is foreign media; a planted
        # READ-ME.txt symlink used to aim this truncating write at any file
        # the daemon can write (registry, conversations.db, ...).
        with os.fdopen(os.open(os.path.join(real, "READ-ME.txt"), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        pass  # READ-ME is best-effort; the key is what matters and it wrote clean
    if not _lockbox_write_pointer(kp):
        # R10-03: the old reply said ready:true here while nothing on the
        # ladder could find the key.
        h._json(500, {"error": "key written to the stick, but the pointer file could not be saved - the daemon cannot find the key yet; fix permissions on the data directory, then adopt " + kp + " with the check step"})
        return
    log_event(u["username"], "vault.key_created", scope="usb")
    h._json(200, {"ok": True, "ready": _vault_lockbox_state()["ready"], "scope": "usb", "path": kp,
                  "reminder": "Copy this stick to a SECOND stick now. Lose it and the secrets are gone by design."})
def _lockbox_check(h, u):
    # Bring-your-own: prove the file is real, adopt it via the pointer conf.
    body = h._json_object_body()
    if body is None:
        return
    p = body.get("path")
    if not isinstance(p, str) or not p.strip():
        h._json(400, {"error": "path required: absolute path of your staged key file"})
        return
    if not os.path.isabs(p):
        h._json(400, {"error": "path must be absolute"})
        return
    real = os.path.realpath(p)
    _kerr = _lockbox_key_file_problem(real)   # R10-04: size, perms, entropy, KCV
    if _kerr:
        h._json(400 if "does NOT match" not in _kerr else 409, {"ready": False, "error": _kerr})
        return
    if "VAULT_KEY_PATH" in os.environ:
        ep = os.environ["VAULT_KEY_PATH"]
        if ep and os.path.realpath(ep) == real:
            log_event(u["username"], "vault.key_adopted", path=real)
            h._json(200, {"ok": True, "ready": True, "scope": "env", "path": real})
            return
        h._json(409, {"error": "this daemon has VAULT_KEY_PATH set explicitly, and explicit means exact: only that path is ever read. Stage your key AT that path, or restart the daemon without the env var to use the pointer ladder"})
        return
    if not _lockbox_write_pointer(real):
        h._json(500, {"error": "key checks out but the pointer file could not be written (disk/permissions)"})
        return
    log_event(u["username"], "vault.key_adopted", path=real)
    h._json(200, {"ok": True, "ready": True, "scope": "pointer", "path": real})
def _lockbox_skip(h, u):
    log_event(u["username"], "vault.key_skipped")
    h._json(200, {"ok": True, "note": "vault stays sealed (503) until a key exists; the lockbox step is reachable again at any time"})
def _vault_derive(master, salt):
    return hashlib.scrypt(master, salt=salt, n=16384, r=8, p=1, dklen=32, maxmem=64 * 1024 * 1024)


def vault_encrypt(master, username, name, value_bytes):
    salt = os.urandom(16)
    nonce = os.urandom(12)
    dk = _vault_derive(master, salt)
    aad = ("CV1|" + username + "|" + name).encode("utf-8")
    ct = _VAULT_AESGCM(dk).encrypt(nonce, value_bytes, aad)
    return "CV1." + base64.b64encode(salt + nonce + ct).decode("ascii")


def vault_decrypt(master, username, name, blob):
    if not blob or not blob.startswith("CV1."):
        raise ValueError("unrecognized vault blob version")
    raw = base64.b64decode(blob[4:])
    if len(raw) < 28 + 16:
        raise ValueError("truncated vault blob")
    salt, nonce, ct = raw[:16], raw[16:28], raw[28:]
    dk = _vault_derive(master, salt)
    aad = ("CV1|" + username + "|" + name).encode("utf-8")
    return _VAULT_AESGCM(dk).decrypt(nonce, ct, aad)
# VAULT-CRYPTO-END

# NC-CONNECTOR-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
