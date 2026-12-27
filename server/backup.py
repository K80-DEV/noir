# Backups: writing and reading. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# F22: full-box backup export/import (canon: MaraDen/f22-backup-installer-
# security-20260922.md, K80 2026-09-22). One password, one file, EVERYTHING:
# conversations+settings+tasks+vault state DB, user registry, identity tree,
# profile pictures, optional uploads with the phone sync data. In formats 1
# and 2 (below: format 3) parts are sealed through the SAME CV1 envelope the vault uses (scrypt n=16384 -> AES-256-GCM, AAD binds
# purpose+part-id), keyed by PBKDF2-HMAC-SHA256(600k) of the backup password.
# The vault MASTER key itself never enters an export. Vault entries ride in
# two ways: (1) their CV1 blobs ride inside the state.db part - restorable
# on a box with the same master key; (2) a resealed part (plaintext vault
# entries, encrypted under the BACKUP password) restores them on a box with
# a NEW master key. Tampered/corrupt file = clean refusal BEFORE any write.
# Weakness is the passphrase, not the cipher - the UI says so. (K80: "max
# encryption possible within reason" - this is it, within stdlib+cryptography.)
# ---------------------------------------------------------------------------
import base64 as _f22_b64
import hashlib as _f22_hl
import os as _f22_os
import shutil as _f22_shutil
import sqlite3 as _f22_sql
import tarfile as _f22_tar
import time as _f22_time
from datetime import datetime as _f22_dt
from datetime import timedelta as _f22_timedelta
from datetime import timezone as _f22_tz

F22_FORMAT = 3                     # 3: encrypted stream of any size (see F22_MAGIC).
                                   # 2: JSON with a manifest MAC. 1: JSON without; apply
                                   # refuses it without --allow-legacy-v1.
F22_KDF_ITERS = 600000             # same cost as login passwords (house standard)
F22_PART_AAD_USER = "cairn-backup" # CV1 AAD namespace: backup parts can never
                                   # be mistaken for vault rows or vice versa
# Formats 1 and 2 are read into memory, so reading them stays limited. Format 3 has no limit.
F22_IMPORT_MAX_BYTES = 64 * 1024 * 1024    # over HTTP
F22_MAINT_MAX_BYTES = 1024 * 1024 * 1024   # on the command line

def _f22_vkey(s):
    # R9-B1 fix: the old inline parser glued digits that FOLLOWED the build
    # letter onto the minor number -- "0.6u2" parsed as (0,62,'u') and
    # "0.6j1" as (0,61,'j'), both sorting ABOVE "0.6v"=(0,6,'v') -- so the
    # f22_verify downgrade guard refused backups taken on 0.6u2/0.6j1 as
    # "newer than 0.6v". Now delegates to _f20_vkey, the updater's robust
    # parser (longest leading digit run first, suffix compared as suffix):
    # 0.6u2/0.6j1 correctly sort below 0.6v, while genuinely newer sources
    # (0.6v2, 0.7) are still refused. Missing/junk src_version parses to 0
    # -- still the oldest key, restore still allowed, matching the old
    # junk -> (0,0,'') posture. Inherited nit (u10 < u9) FIXED at the
    # source in 0.7a; both call sites get it from _f20_vkey.
    k = _f20_vkey(s)
    return k if k is not None else _f20_vkey("0")

def _f22_backup_key(password, salt_bytes):
    return _f22_hl.pbkdf2_hmac("sha256", password.encode("utf-8"), salt_bytes,
                               F22_KDF_ITERS, 32)

def _f22_aad_name(part_id):
    # P1-D/N8 (round-3 audit): the vault AAD is "CV1|<purpose>|<name>" and
    # part ids here are file-derived. Percent-encode the delimiter so a "|"
    # in a name can never make two different parts collide on one AAD
    # ("a|b"+"c" vs "a"+"b|c"). Percent-free names - every backup ever taken
    # - map to themselves, so old archives still open.
    return str(part_id).replace("%", "%25").replace("|", "%7C")
def _f22_open(key, part_id, blob):
    return vault_decrypt(key, F22_PART_AAD_USER, _f22_aad_name(part_id), blob)

def _f22_vault_reseal():
    # Returns (json_bytes, sealed_count, skipped_count) or (None, 0, skipped).
    master = _vault_master_key() if VAULT_CRYPTO_OK else None
    rows = []
    with _f22_sql.connect(str(DB_PATH)) as db:
        db.row_factory = _f22_sql.Row
        rows = db.execute("SELECT username,name,vtype,blob FROM vault").fetchall()
    if not rows:
        return (b"[]", 0, 0)
    entries = []
    skipped = 0
    for r in rows:
        ok = False
        if master is not None:
            try:
                val = vault_decrypt(master, r["username"], r["name"], r["blob"])
                entries.append({"u": r["username"], "n": r["name"],
                                "t": r["vtype"], "v": val.decode("utf-8", "replace")})
                ok = True
            except Exception:
                pass
        if not ok:
            skipped += 1
    import json as _f22_json0
    return (_f22_json0.dumps(entries).encode("utf-8"), len(entries), skipped)

# H11 (audit 2026-09-24): the parts were trusted because the manifest was
# trusted. These three lines are the whole anti-forgery story: a MAC key
# domain-separated from the part-encryption key (never equal for the same
# password), a canonical byte contract, and an exact required-part inventory.
_F22_REQUIRED_PARTS = frozenset(("part/state.db", "part/registry.db",
                                 "part/vault-resealed.json"))
def _f22_mac_key(password, salt_bytes):
    return _f22_hl.pbkdf2_hmac("sha256", (password or "").encode("utf-8"),
                               b"F22-MANIFEST-V2|" + bytes(salt_bytes),
                               F22_KDF_ITERS, 32)
def _f22_canon(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=True,
                      separators=(",", ":")).encode("utf-8")
# --- Format 3: a stream, so size is limited by disk space only ---------------
# File = magic + one JSON line (password salt) + AES-256-GCM frames of 1 MiB.
# The frame number and a "last frame" flag form the nonce, so frames cannot be
# reordered, dropped or cut off unnoticed. The key also covers the header line.
# Inside is a plain tar: manifest.json, every part, then inventory.json.
# Formats 1 and 2 were one JSON text held in memory; they can still be restored.
F22_MAGIC = b"NOIRBK3\n"
F22_FRAME = 1024 * 1024
F22_TREES = (("identity", IDENTITY), ("secrets", SECRETS), ("avatars", AVATAR_DIR), ("uploads", UPLOADS_DIR))
_F22_LOCK = Lock()                 # one export at a time; it owns F22_TMP
F22_TMP = STATE / "backup-tmp"


class _F22Key(typing.NamedTuple):
    """A password that was already turned into a key. Automatic backups keep this instead of the
    password. It opens only backups with the same salt."""
    salt: bytes
    key: bytes


def _f22_cipher(password, head):
    salt = _f22_b64.b64decode(json.loads(head)["salt"], validate=True)
    if isinstance(password, _F22Key):
        if password.salt != salt:
            raise ValueError("this backup has another password")
        key = password.key
    else:
        key = _f22_backup_key(password, salt)
    # The header holds a random value, so each file has its own key even with the same salt.
    return _VAULT_AESGCM(hmac.new(key, F22_MAGIC + head, _f22_hl.sha256).digest())


def _f22_nonce(number, last):
    return number.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


class _F22Writer:
    def __init__(self, out, password):
        salt = password.salt if isinstance(password, _F22Key) else os.urandom(16)
        head = json.dumps({"kdf": "pbkdf2-sha256", "iter": F22_KDF_ITERS,
                           "salt": _f22_b64.b64encode(salt).decode(), "id": os.urandom(16).hex()}).encode() + b"\n"
        self.out, self.cipher = out, _f22_cipher(password, head)
        self.buffer, self.number, self.size = bytearray(), 0, len(F22_MAGIC) + len(head)
        out.write(F22_MAGIC + head)

    def _frame(self, last):
        data = self.cipher.encrypt(_f22_nonce(self.number, last), bytes(self.buffer[:F22_FRAME]), None)
        del self.buffer[:F22_FRAME]
        self.out.write(data)
        self.number += 1
        self.size += len(data)

    def write(self, data):
        self.buffer += data
        while len(self.buffer) > F22_FRAME:
            self._frame(False)
        return len(data)

    def close(self):
        self._frame(True)


class _F22Reader:
    """Reads the tar inside a format 3 backup. The caller has already read the magic."""
    def __init__(self, source, password):
        head = source.readline(4096)
        try:
            self.cipher = _f22_cipher(password, head)
        except (ValueError, KeyError, TypeError):
            raise ValueError("this backup file is damaged")
        self.source, self.number, self.buffer = source, 0, b""
        self.following = source.read(F22_FRAME + 16)

    def frame(self, last=None):
        data, self.following = self.following, self.source.read(F22_FRAME + 16)
        try:
            plain = self.cipher.decrypt(
                _f22_nonce(self.number, not self.following if last is None else last), data, None)
        except Exception:   # InvalidTag, or a frame that is too short
            raise ValueError("wrong password, or the backup file is damaged" if not self.number
                             else "the backup file is damaged or incomplete")
        self.number += 1
        return plain

    def read(self, size):
        while len(self.buffer) < size and self.following:
            self.buffer += self.frame()
        data, self.buffer = self.buffer[:size], self.buffer[size:]
        return data


def f22_files(include_uploads=True):
    """Every file a backup holds, as (part, path, size), and what it leaves out with the reason."""
    files, skipped = [], []
    for prefix, root in F22_TREES:
        if prefix == "uploads" and not include_uploads:
            continue
        if not root.exists():
            continue
        root = _f22_os.path.realpath(root)
        for folder, folders, names in _f22_os.walk(
                root, onerror=lambda e, p=prefix: skipped.append("%s: %s (%s)" % (p, e.filename, type(e).__name__))):
            for name in list(folders):
                if _f22_os.path.islink(_f22_os.path.join(folder, name)):
                    folders.remove(name)
                    names.append(name)
            for name in names:
                path = _f22_os.path.join(folder, name)
                part = prefix + "/" + _f22_os.path.relpath(path, root).replace(_f22_os.sep, "/")
                if _f22_os.path.islink(path) or not _f22_os.path.isfile(path):
                    skipped.append(part + " (link or special file)")
                    continue
                try:
                    files.append((part, path, _f22_os.path.getsize(path)))
                except OSError as e:
                    skipped.append("%s (%s)" % (part, type(e).__name__))
    return files, skipped


def _f22_databases(include_uploads):
    found = [("part/state.db", DB_PATH), ("part/registry.db", REGISTRY_PATH)]
    # The phone sync data holds copies of attachments, so it goes with the uploads.
    if include_uploads and (STATE / "mobile_sync.db").exists():
        found.append(("part/mobile-sync.db", STATE / "mobile_sync.db"))
    return found


def f22_check_export(password, include_uploads=True):
    """Everything that can refuse a backup, checked before the first byte is sent."""
    if not VAULT_CRYPTO_OK:
        raise ValueError("cryptography package missing - refusing to fake an encrypted backup")
    if not isinstance(password, _F22Key) and len(password or "") < 14:
        raise ValueError("backup password: minimum 14 characters (this password is the ONLY key - there is no recovery)")
    need = 256 * 1024 * 1024
    for _, path in _f22_databases(include_uploads):
        need += sum(_f22_os.path.getsize(p) for p in (str(path), str(path) + "-wal") if _f22_os.path.exists(p))
    free = _f22_shutil.disk_usage(STATE).free
    if free < need:
        raise ValueError("the server needs %d MB of free disk space to make this backup and has %d MB"
                         % (need // 1048576, free // 1048576))


def f22_export(out, password, include_uploads=True):
    """Write a whole encrypted backup to [out], which only needs write(). Returns stats."""
    f22_check_export(password, include_uploads)
    if not _F22_LOCK.acquire(blocking=False):
        raise ValueError("another backup is being made - try again when it is done")
    try:
        _f22_shutil.rmtree(F22_TMP, ignore_errors=True)
        F22_TMP.mkdir(parents=True, mode=0o700)
        # Databases first: a chat in the copy then always has its files in the walk below.
        databases = []
        for number, (part, path) in enumerate(_f22_databases(include_uploads)):
            copy = F22_TMP / ("%d.db" % number)
            with contextlib.closing(sqlite3.connect(path, timeout=60)) as live, \
                    contextlib.closing(sqlite3.connect(copy)) as target:
                live.backup(target)
            databases.append((part, str(copy), copy.stat().st_size))
        vault, sealed, unreadable = _f22_vault_reseal()
        files, skipped = f22_files(include_uploads)
        writer = _F22Writer(out, password)
        written = total = 0
        with _f22_tar.open(fileobj=writer, mode="w|", format=_f22_tar.PAX_FORMAT, bufsize=F22_FRAME) as tar:
            def add(part, source, size):
                info = _f22_tar.TarInfo(part)
                info.size, info.mode = size, 0o600
                tar.addfile(info, source)

            def add_json(part, value):
                data = json.dumps(value).encode()
                add(part, io.BytesIO(data), len(data))

            add_json("manifest.json", {
                "format": F22_FORMAT, "src_version": VERSION, "src_sha": DAEMON_BUILD_SHA,
                "created": _f22_dt.now(_f22_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "uploads": bool(include_uploads), "vault_resealed": sealed, "vault_unresealable": unreadable})
            add("part/vault-resealed.json", io.BytesIO(vault), len(vault))
            written, total = 1, len(vault)
            for part, path, size in databases + files:
                try:
                    source = open(path, "rb")
                except OSError as e:
                    skipped.append("%s (%s)" % (part, type(e).__name__))
                    continue
                with source:
                    size = _f22_os.fstat(source.fileno()).st_size
                    add(part, source, size)
                written += 1
                total += size
            add_json("inventory.json", {"parts": written, "bytes": total, "skipped_files": skipped})
        writer.close()
        return {"bytes": writer.size, "parts": written, "vault_sealed": sealed, "vault_skipped": unreadable,
                "files_skipped": len(skipped), "skipped": skipped, "uploads": bool(include_uploads)}
    finally:
        _f22_shutil.rmtree(F22_TMP, ignore_errors=True)
        _F22_LOCK.release()


def f22_scan(source, password, sink=None, old_max=F22_MAINT_MAX_BYTES):
    """Check a whole backup of any format. [sink] gets (part, size, file) for each part; it must
    not trust them until this returns. Raises ValueError for anything wrong."""
    magic = source.read(len(F22_MAGIC))
    if magic != F22_MAGIC:
        raw = magic + source.read(old_max * 2)
        checked = f22_verify(raw.decode("utf-8", "replace"), password, max_bytes=old_max)
        for part, data in checked.pop("parts").items():
            if sink:
                sink(part, len(data), io.BytesIO(data))
        return checked
    if not VAULT_CRYPTO_OK:
        raise ValueError("cryptography package missing - cannot open encrypted backups")
    reader = _F22Reader(source, password or "")
    manifest, inventory, parts, seen = None, None, [], set()
    try:
        with _f22_tar.open(fileobj=reader, mode="r|", bufsize=F22_FRAME) as tar:
            for info in tar:
                if not info.isreg() or info.name in seen or inventory is not None:
                    raise ValueError("the backup file has an unexpected structure")
                seen.add(info.name)
                data = tar.extractfile(info)
                if manifest is None:
                    if info.name != "manifest.json":
                        raise ValueError("the backup file has an unexpected structure")
                    manifest = json.loads(data.read())
                    if manifest["format"] > F22_FORMAT or _f22_vkey(manifest["src_version"]) > _f22_vkey(VERSION):
                        raise ValueError("this backup was made by a newer NOIR (%s) - update this one first"
                                         % manifest["src_version"])
                elif info.name == "inventory.json":
                    inventory = json.loads(data.read())
                else:
                    if sink:
                        sink(info.name, info.size, data)
                    while data.read(F22_FRAME):
                        pass
                    parts.append({"id": info.name, "bytes": info.size})
        while reader.read(F22_FRAME):
            pass
    except _f22_tar.TarError:
        raise ValueError("the backup file has an unexpected structure")
    if inventory is None or inventory["parts"] != len(parts) or _F22_REQUIRED_PARTS - seen:
        raise ValueError("the backup file is incomplete")
    manifest.update(parts=parts, skipped_files=inventory["skipped_files"],
                    skipped_files_count=len(inventory["skipped_files"]))
    return {"manifest": manifest, "manifest_authenticated": True, "legacy_unauthenticated": False}


def f22_check_password(source, password):
    """Check the password with only the first 2 MB of a longer backup, before the rest is uploaded."""
    if source.read(len(F22_MAGIC)) == F22_MAGIC:
        _F22Reader(source, password or "").frame(last=False)


def f22_verify(text, password, max_bytes=F22_IMPORT_MAX_BYTES):
    """Parse + decrypt + hash-verify an entire container. Returns a dict of
    plaintext parts + manifest, or raises ValueError. Touches nothing.
    A4: max_bytes mirrors f22_export max_total - HTTP restore paths keep
    the 64 MiB default; CLI maintenance calls pass F22_MAINT_MAX_BYTES."""
    import json as _f22_json
    if len(text) > max_bytes * 2:  # b64 slack
        raise ValueError("container too large")
    try:
        obj = _f22_json.loads(text)
    except Exception:
        raise ValueError("not a CBK1 container")
    man = obj.get("manifest") or {}
    if man.get("magic") != "CBK1":
        raise ValueError("not a CBK1 container")
    if int(man.get("format") or 0) > 2:
        raise ValueError("backup format %s is NEWER than this daemon supports - upgrade first" % man.get("format"))
    if _f22_vkey(man.get("src_version")) > _f22_vkey(VERSION):
        raise ValueError("backup came from version %s (newer than %s) - refusing downgrade restore" % (man.get("src_version"), VERSION))
    kdf = man.get("kdf") or {}
    if kdf.get("algo") != "pbkdf2-sha256":
        raise ValueError("unknown KDF %r" % kdf.get("algo"))
    salt = _f22_b64.b64decode(kdf.get("salt") or "")
    key = _f22_backup_key(password or "", salt)
    # H11: per-part AEAD proved each ROOM was intact; nothing proved the
    # GUEST LIST was the one this daemon wrote. The synthetic attack (drop
    # part/registry.db, +42 on a declared length) passed the old loop. v2
    # manifests carry a MAC over the canonical manifest; the MAC is checked
    # BEFORE a single part byte is trusted. v1 has none: structure is still
    # enforced below and the result is FLAGGED for apply's refusal.
    fmt = int(man.get("format") or 0)
    authenticated = False
    if fmt >= 2:
        _body = dict(man)
        _mac_b64 = _body.pop("mac", None)
        if not isinstance(_mac_b64, str) or not _mac_b64:
            raise ValueError("v2 container without manifest MAC - corrupt or stripped")
        _want = hmac.new(_f22_mac_key(password or "", salt),
                         _f22_canon(_body), _f22_hl.sha256).digest()
        try:
            _got = _f22_b64.b64decode(_mac_b64, validate=True)
        except Exception:
            raise ValueError("manifest MAC malformed")
        if not hmac.compare_digest(_want, _got):
            raise ValueError("manifest MAC mismatch - wrong password, or the "
                             "manifest was edited after it was written")
        authenticated = True
    meta = man.get("parts") or []
    enc = obj.get("parts") or {}
    if not isinstance(meta, list) or not isinstance(enc, dict):
        raise ValueError("container structure malformed")
    ids = []
    for p in meta:
        if not isinstance(p, dict):
            raise ValueError("part metadata malformed")
        pid = p.get("id") or ""
        if not isinstance(pid, str) or not pid:
            raise ValueError("part id malformed")
        _b = p.get("bytes")
        if not isinstance(_b, int) or isinstance(_b, bool) or _b < 0 \
                or not isinstance(p.get("sha256") or "", str):
            raise ValueError("part %r declares a bogus size or digest" % pid)
        ids.append(pid)
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate part ids in manifest")
    _missing = sorted(_F22_REQUIRED_PARTS - set(ids))
    if _missing:
        raise ValueError("required part(s) missing from manifest: " + ", ".join(_missing))
    _extra = sorted(set(enc) - set(ids))
    if _extra:
        raise ValueError("container carries parts not listed in the manifest: " + ", ".join(_extra))
    plain = {}
    _total = 0
    for p in meta:
        pid = p["id"]
        blob = enc.get(pid)
        if not isinstance(blob, str) or not blob:
            raise ValueError("missing part %r - corrupt container" % pid)
        try:
            data = _f22_open(key, pid, blob)
        except Exception:
            raise ValueError("wrong password or tampered file (part %r)" % pid)
        if _f22_hl.sha256(data).hexdigest() != (p.get("sha256") or ""):
            raise ValueError("hash mismatch on part %r - corrupt file" % pid)
        if len(data) != p["bytes"]:
            raise ValueError("part %r decoded to %d bytes, manifest declared %d"
                             % (pid, len(data), p["bytes"]))
        _total += len(data)
        if _total > max_bytes:
            raise ValueError("container expands past the import ceiling "
                             "(%d MiB)" % (max_bytes // 1048576))
        plain[pid] = data
    return {"manifest": man, "parts": plain,
            "manifest_authenticated": authenticated,
            "legacy_unauthenticated": fmt < 2}

def _f22_stage(source, path):
    # O_EXCL|O_NOFOLLOW: a planted link is never written through. The unlink removes a
    # leftover of a crashed restore, or the link itself.
    with contextlib.suppress(FileNotFoundError):
        _f22_os.unlink(path)
    fd = _f22_os.open(path, _f22_os.O_WRONLY | _f22_os.O_CREAT | _f22_os.O_EXCL | _f22_os.O_NOFOLLOW, 0o600)
    with _f22_os.fdopen(fd, "wb") as target:
        _f22_shutil.copyfileobj(source, target, F22_FRAME)
        target.flush()
        _f22_os.fsync(target.fileno())


def _f22_fsync_dir(p):
    # B17: best-effort durability for the tree swaps (same shape as the
    # updater's _f20_fsync_dir, kept local - F22 must not lean on it).
    try:
        fd = _f22_os.open(str(p), _f22_os.O_RDONLY | _f22_os.O_DIRECTORY)
        try:
            _f22_os.fsync(fd)
        finally:
            _f22_os.close(fd)
    except OSError:
        pass


F22_JOURNAL = STATE / "restore-journal.json"   # exists only while a restore can still be undone
_F22_SIDECARS = ("-journal", "-wal", "-shm")


def _f22_write_json(path, value):
    tmp = Path(str(path) + ".tmp")
    _f22_stage(io.BytesIO(json.dumps(value, indent=1).encode()), str(tmp))
    _f22_os.replace(tmp, path)
    _f22_fsync_dir(path.parent)


def f22_rollback():
    """Put back everything that an unfinished or failed restore replaced. Can run again after a
    crash. Returns whether there was something to undo."""
    try:
        journal = json.loads(F22_JOURNAL.read_text())
    except FileNotFoundError:
        return False
    aside, unused = Path(journal["aside"]), []
    for name, existed in journal["databases"].items():
        dest, tmp = Path(name), Path(name + ".f22tmp")
        if tmp.exists():   # not replaced yet
            unused.append(tmp)   # stays until the end: it is what says "not replaced yet"
            if existed and not dest.exists():
                _f22_shutil.move(str(aside / dest.name), str(dest))
        else:
            for suffix in _F22_SIDECARS:
                with contextlib.suppress(FileNotFoundError):
                    _f22_os.unlink(name + suffix)
            if existed:
                undo = name + ".f22undo"
                _f22_shutil.copyfile(aside / dest.name, undo)
                _f22_os.chmod(undo, journal["modes"][name])
                if _f22_os.geteuid() == 0:
                    owner = _f22_os.stat(BASE)
                    _f22_os.chown(undo, owner.st_uid, owner.st_gid)
                _f22_os.replace(undo, dest)
            else:
                dest.unlink(missing_ok=True)
        for suffix in _F22_SIDECARS:
            if (aside / (dest.name + suffix)).exists() and not _f22_os.path.exists(name + suffix):
                _f22_shutil.copy2(aside / (dest.name + suffix), name + suffix)
        _f22_fsync_dir(dest.parent)
    trees = dict(F22_TREES)
    for prefix, existed in journal["trees"].items():
        dest, old = trees[prefix], aside / (prefix + ".old")
        if existed and not _f22_os.path.lexists(old):
            continue   # not replaced yet
        if _f22_os.path.lexists(dest):
            _f22_shutil.rmtree(dest)
        if existed:
            _f22_os.rename(old, dest)
        _f22_fsync_dir(dest.parent)
    F22_JOURNAL.unlink()
    _f22_fsync_dir(STATE)
    for tmp in unused:
        tmp.unlink(missing_ok=True)
    _f22_shutil.rmtree(aside, ignore_errors=True)
    return True


def f22_apply(path, password, allow_legacy=False, trial=False):
    """Replace the data of this server with a backup. NOIR must not be running. Any failure puts
    the old data back. With [trial] the journal stays, so that the old data also comes back when
    NOIR does not start with the restored data (_f22_boot)."""
    if F22_JOURNAL.exists():
        raise ValueError("an earlier restore is not finished - start NOIR once, then try again")
    try:
        result = _f22_apply(path, password, allow_legacy)
    except BaseException:
        f22_rollback()
        raise
    if trial:
        _f22_write_json(F22_JOURNAL, dict(json.loads(F22_JOURNAL.read_text()), state="applied"))
    else:
        F22_JOURNAL.unlink()
    return result


def _f22_apply(path, password, allow_legacy):
    """REPLACE-mode restore (never a silent merge; snapshot first). B17
    (round-9): parts are staged into a fresh 0700 tree (O_NOFOLLOW|O_EXCL,
    0600 per part) and whole trees are swapped by RENAME -
    no per-file overlay, nothing stale survives, and a symlink planted
    anywhere in the old tree is parked aside, never followed (H34). Only with
    the daemon STOPPED; the journal lets f22_rollback undo the swap. DB temps are
    0600 in the target dir, never the system temp dir. Returns summary dict.
    H11: an UNAUTHENTICATED v1 manifest is refused unless the operator opts
    in explicitly (CLI --allow-legacy-v1)."""
    stamp = _f22_dt.now(_f22_tz.utc).strftime("%Y%m%dT%H%M%SZ")
    snap_dir = STATE / ("pre-import-%s" % stamp)
    stage_root = BASE / ("restore-stage-%s" % stamp)
    # 1) STAGE everything into a fresh 0700 tree: O_NOFOLLOW|O_EXCL,
    #    0600 per part. Nothing live is touched until staging fully succeeds,
    #    and a staged tree cannot contain a symlink BY CONSTRUCTION - the
    #    final-component symlink write (H34) dies structurally.
    if _f22_os.path.lexists(str(stage_root)):
        _f22_shutil.rmtree(str(stage_root), ignore_errors=True)
    stage_root.mkdir(parents=True, mode=0o700)
    live_dbs = {"part/state.db": DB_PATH, "part/registry.db": REGISTRY_PATH,
                "part/mobile-sync.db": STATE / "mobile_sync.db"}
    staged_dbs, staged_trees, vault = [], set(), []

    def stage(part, size, source):
        if part in live_dbs:
            _f22_stage(source, str(live_dbs[part]) + ".f22tmp")
            staged_dbs.append(live_dbs[part])
            return
        if part == "part/vault-resealed.json":
            vault.append(source.read())
            return
        # A part id is a NAME inside one of the trees - relative, no "."/".."
        # components, no NUL, never a path out.
        prefix, _, rel = part.partition("/")
        comps = rel.split("/")
        if prefix not in dict(F22_TREES) or "\x00" in rel or any(c in ("", ".", "..") for c in comps):
            raise ValueError("backup part path rejected (escape/symlink shape): " + part)
        folder = stage_root.joinpath(prefix, *comps[:-1])
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        _f22_stage(source, str(folder / comps[-1]))
        staged_trees.add(prefix)

    try:
        with open(path, "rb") as source:
            verified = f22_scan(source, password, stage)
        man = verified["manifest"]
        legacy = verified["legacy_unauthenticated"]
        if legacy and not allow_legacy:
            raise ValueError("v1 backup carries no manifest MAC - structure checked, "
                             "provenance NOT trusted. Restore it only if you accept "
                             "that (CLI --allow-legacy-v1), then make a new backup "
                             "immediately")
        # A complete backup replaces whole trees, also when they were empty, so no
        # stale file survives. Older formats did not hold every tree.
        replace_trees = [prefix for prefix, _ in F22_TREES if prefix in staged_trees
                         or (prefix in ("identity", "secrets") and not legacy)
                         or (prefix == "uploads" and man.get("uploads"))
                         or (prefix == "avatars" and man["format"] >= 3)]
        for prefix in replace_trees:
            (stage_root / prefix).mkdir(exist_ok=True, mode=0o700)
        for dest in staged_dbs:
            with contextlib.closing(sqlite3.connect(str(dest) + ".f22tmp")) as check:
                if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise ValueError("restored db %s failed integrity_check" % dest)
        # 2) SNAPSHOT the DBs: copies land 0600 under STATE - never in the
        #    system temp dir, never world-readable.
        snap_dir.mkdir(parents=True, mode=0o700)
        _f22_os.chmod(str(snap_dir), 0o700)
        for pth in (DB_PATH, REGISTRY_PATH):
            if _f22_os.path.exists(pth):
                _f22_shutil.copyfile(str(pth), snap_dir / pth.name)
                _f22_os.chmod(str(snap_dir / pth.name), 0o600)
                with open(snap_dir / pth.name, "rb") as copied:
                    _f22_os.fsync(copied.fileno())
        _f22_fsync_dir(snap_dir)
        _f22_write_json(F22_JOURNAL, {
            "state": "swapping", "aside": str(snap_dir),
            "databases": {str(d): d.exists() for d in staged_dbs},
            "modes": {str(d): d.stat().st_mode & 0o777 for d in staged_dbs if d.exists()},
            "trees": {p: _f22_os.path.lexists(d) for p, d in F22_TREES if p in replace_trees}})
        # 3) SWAP: DBs whole-file replace (integrity-checked temps), then
        #    whole-tree RENAMES. rename() moves a directory entry WITHOUT
        #    traversing it, so a symlink planted anywhere in the old tree is
        #    parked aside - never followed, never written through.
        #    SQLite would replay a journal left by a crash into the restored file,
        #    so those move aside too.
        for dest in staged_dbs:
            for suffix in _F22_SIDECARS:
                if _f22_os.path.exists(str(dest) + suffix):
                    _f22_shutil.move(str(dest) + suffix, str(snap_dir / (dest.name + suffix)))
            if dest.name == "mobile_sync.db" and dest.exists():
                _f22_shutil.move(str(dest), str(snap_dir / dest.name))   # too big to copy
            if dest.exists():
                # Other NOIR instances may share the user list, so it keeps its permissions.
                _f22_os.chmod(str(dest) + ".f22tmp", dest.stat().st_mode & 0o777)
            if dest in (DB_PATH, REGISTRY_PATH):
                _ha_forget(str(dest) + ".f22tmp")      # a second server then gets a complete copy of what was restored
            _f22_os.replace(str(dest) + ".f22tmp", str(dest))
            _f22_fsync_dir(_f22_os.path.dirname(str(dest)))
        for prefix, dest in F22_TREES:
            if prefix not in replace_trees:
                continue
            if _f22_os.path.lexists(str(dest)):
                _f22_os.rename(str(dest), str(snap_dir / (prefix + ".old")))
            _f22_os.rename(str(stage_root / prefix), str(dest))
        _f22_fsync_dir(str(BASE))
        _f22_fsync_dir(str(STATE))
        _f22_fsync_dir(str(snap_dir))
        _f22_shutil.rmtree(str(stage_root), ignore_errors=True)
    except BaseException:
        # Staging leftovers never survive a failed apply.
        f22_rollback()
        _f22_shutil.rmtree(str(stage_root), ignore_errors=True)
        for dest in staged_dbs:
            with contextlib.suppress(OSError):
                _f22_os.unlink(str(dest) + ".f22tmp")
        raise
    if _f22_os.geteuid() == 0:
        # Run with sudo: NOIR must still be able to open what was restored.
        owner = _f22_os.stat(BASE)
        for top in [str(dest) for dest in staged_dbs] + [str(d) for x, d in F22_TREES if x in replace_trees]:
            _f22_os.chown(top, owner.st_uid, owner.st_gid)
            for folder, folders, names in _f22_os.walk(top):
                for name in folders + names:
                    _f22_os.chown(_f22_os.path.join(folder, name), owner.st_uid, owner.st_gid, follow_symlinks=False)
    # vault re-seal under THIS box's master key (same-box: already inside
    # state.db as CV1 blobs and left untouched; new-box: this rebuilds them)
    resealed = 0
    re_seal_failed = 0
    try:
        import json as _f22_json
        entries = _f22_json.loads(vault[0])
    except Exception:
        entries = []
    if VAULT_CRYPTO_OK:
        master = _vault_master_key()
        if master is not None:
            # Decrypt-RULES, not row-presence: an imported state.db carries the
            # SOURCE box's CV1 blobs, which this box's master cannot open.
            # "Row exists" proved nothing; only try-decrypt proves readability.
            plain = {}
            for e in entries:
                plain[(e.get("u"), e.get("n"))] = e
            with _f22_sql.connect(str(DB_PATH)) as db:
                db.row_factory = _f22_sql.Row
                rows = db.execute("SELECT username,name,blob FROM vault").fetchall()
                have = set()
                for r in rows:
                    key = (r["username"], r["name"])
                    have.add(key)
                    try:
                        vault_decrypt(master, r["username"], r["name"], r["blob"])
                        continue  # same-box: this master opens it, don't touch
                    except Exception:
                        pass
                    e = plain.get(key)
                    if e is None:
                        re_seal_failed += 1  # unreadable AND no plaintext in backup
                        continue
                    try:
                        blob = vault_encrypt(master, e["u"], e["n"],
                                             e.get("v", "").encode("utf-8"))
                        db.execute("UPDATE vault SET blob=?, bytes=?, updated=? WHERE username=? AND name=?",
                                   (blob, len(e.get("v", "")), _f22_time.time(), e["u"], e["n"]))
                        resealed += 1
                    except Exception:
                        re_seal_failed += 1
                for e in entries:  # backup entries with no vault row at all
                    if (e.get("u"), e.get("n")) in have:
                        continue
                    try:
                        blob = vault_encrypt(master, e["u"], e["n"],
                                             e.get("v", "").encode("utf-8"))
                        db.execute("INSERT OR REPLACE INTO vault (username,name,vtype,blob,bytes,updated) VALUES (?,?,?,?,?,?)",
                                   (e["u"], e["n"], e.get("t", "secret"), blob,
                                    len(e.get("v", "")), _f22_time.time()))
                        resealed += 1
                    except Exception:
                        re_seal_failed += 1
        elif entries:
            re_seal_failed += len(entries)  # no master staged: nothing can be re-sealed
    with _f22_sql.connect(str(REGISTRY_PATH)) as db:
        n_users = db.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    with _f22_sql.connect(str(DB_PATH)) as db:
        n_conv = db.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
    # B17: pre-import snapshots are pruned to the newest 3 - every apply
    # used to leave a full DB set behind forever (unbounded disk leak).
    _pruned = 0
    try:
        _snaps = sorted(p for p in STATE.glob("pre-import-*") if p.is_dir())
        for _p in _snaps[:-3]:
            _f22_shutil.rmtree(str(_p), ignore_errors=True)
            _pruned += 1
    except OSError:
        pass
    log_event(DAEMON_OWNER, "backup.import", snapshot=str(snap_dir),
              users=n_users, conversations=n_conv, vault_resealed=resealed,
              replaced=",".join(replace_trees), pruned=_pruned)
    return {"snapshot": str(snap_dir),
            "users": n_users, "conversations": n_conv,
            "vault_resealed": resealed, "vault_reseal_failed": re_seal_failed,
            "replaced": ",".join(replace_trees),
            "from_version": man.get("src_version"), "created": man.get("created")}

# --- F22 wiring: owner-only HTTP API + CLI parity (both call the SAME core) -
def _f22_guard(h):
    # Owner-only: F22 exports every sealed secret and can replace the whole box.
    u = h._auth_user()
    if not u:
        h._json(401, {"error": "authentication required"})
        return None
    if u["status"] != "active" or u["role"] != "owner":
        h._json(403, {"error": "backup is owner-only"})
        return None
    return u
def _f22_body_json(h, max_bytes):
    # P1-B: backup operations are scrypt-heavy - keep that CPU honest. 12
    # burst / 6 per minute is light-years beyond a human clicking Export.
    # Cap moves INTO the read (the old check ran AFTER the full read).
    if not _rate_allow("backup|" + _client_ip(h), 12, 6):
        h._json(429, {"error": "too many backup requests - slow down"})
        return None
    # T-V23 (C9): dict-check included - a list/number body is a 400 now,
    # not an AttributeError downstream. Error string kept byte-exact.
    return h._json_object_body(max_bytes, "invalid json")
def _f22_summary(man):
    return {"created": man.get("created"), "src_version": man.get("src_version"),
            "uploads": bool(man.get("uploads")),
            "vault_resealed": man.get("vault_resealed"),
            "vault_unresealable": man.get("vault_unresealable"),
            "parts": [{"id": p.get("id"), "bytes": p.get("bytes")}
                      for p in (man.get("parts") or [])]}
class _F22Response:
    """Sends a download of unknown length. The end marker is only sent by finish(), so a
    browser reports a backup that broke off as failed."""
    def __init__(self, h):
        self.h, self.chunked = h, h.request_version == "HTTP/1.1"

    def start(self, stats):
        h = self.h
        if self.chunked:
            h.protocol_version = "HTTP/1.1"
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        for name, value in stats.items():
            h.send_header(name, str(value))
        stamp = _f22_dt.now(_f22_tz.utc).strftime("%Y%m%dT%H%M%SZ")
        h.send_header("Content-Disposition", 'attachment; filename="noir-backup-%s.noirbackup"' % stamp)
        if self.chunked:
            h.send_header("Transfer-Encoding", "chunked")
        h.send_header("Connection", "close")
        h.end_headers()
        h.close_connection = True

    def write(self, data):
        self.h.wfile.write(b"%x\r\n%b\r\n" % (len(data), data) if self.chunked else data)

    def finish(self):
        if self.chunked:
            self.h.wfile.write(b"0\r\n\r\n")


_F22_TICKETS = {}   # one-use download links: ticket -> (user, password, uploads, expires)


def _f22_api_export(h):
    u = _f22_guard(h)
    if u is None:
        return
    body = _f22_body_json(h, 4096)
    if body is None:
        return
    password, uploads = str(body.get("password") or ""), bool(body.get("include_uploads", True))
    try:
        f22_check_export(password, uploads)
        unreadable = _f22_vault_reseal()[2]
        files, skipped = f22_files(uploads)
    except ValueError as e:
        h._json(400, {"error": str(e)})
        return
    if unreadable and body.get("allow_vault_loss") is not True:
        # R10-04: never hand out a "complete" backup that silently lacks
        # secrets it could not unseal (wrong/missing key on the ladder).
        h._json(409, {"error": "%d vault secret(s) could not be unsealed with the staged key and would be MISSING from this backup - restage the right key, or resend with allow_vault_loss:true" % unreadable, "vault_skipped": unreadable})
        return
    if body.get("ticket") is True:
        # The browser then downloads straight to disk instead of into the page's memory.
        now = time.time()
        for key in [k for k, v in list(_F22_TICKETS.items()) if v[3] < now]:
            _F22_TICKETS.pop(key, None)
        ticket = os.urandom(24).hex()
        _F22_TICKETS[ticket] = (u["username"], password, uploads, now + 60)
        h._json(200, {"ticket": ticket, "files": len(files), "skipped": skipped[:200], "skipped_count": len(skipped)})
        return
    _f22_send(h, password, uploads, len(skipped), unreadable)


def _f22_api_download(h):
    u = _f22_guard(h)
    if u is None:
        return
    ticket = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(h.path).query)).get("ticket") or ""
    user, password, uploads, expires = _F22_TICKETS.pop(ticket, (None, "", False, 0))
    if user != u["username"] or expires < time.time():
        h._json(410, {"error": "this download link was already used or has expired - export again"})
        return
    _f22_send(h, password, uploads)


def _f22_send(h, password, uploads, skipped=0, unreadable=0):
    response = _F22Response(h)

    class Out:
        started = False

        def write(self, data):
            if not self.started:
                self.started = True
                # The X-Cairn names are for pages cached before the rename.
                response.start({"X-Noir-Backup-Skipped": skipped, "X-Noir-Backup-Vault-Skipped": unreadable,
                                "X-Cairn-Backup-Skipped": skipped, "X-Cairn-Backup-Vault-Skipped": unreadable})
            response.write(data)
    out = Out()
    try:
        stats = f22_export(out, password, uploads)
        response.finish()
    except Exception as e:
        log.error("backup download failed: %s", type(e).__name__)
        h.close_connection = True
        if not out.started:
            h._json(400 if isinstance(e, ValueError) else 500,
                    {"error": str(e) if isinstance(e, ValueError) else "export failed: " + type(e).__name__})
        return
    log_event(DAEMON_OWNER, "backup.export", bytes=stats["bytes"], parts=stats["parts"],
              uploads=stats["uploads"], vault_sealed=stats["vault_sealed"],
              vault_skipped=stats["vault_skipped"], files_skipped=stats["files_skipped"], via="api")


class _F22Body(io.RawIOBase):
    """The rest of a request body as a file."""
    def __init__(self, h, size):
        self.h, self.left = h, size

    def readable(self):
        return True

    def readinto(self, buffer):
        count = self.h.rfile.readinto(memoryview(buffer)[:min(len(buffer), self.left)]) if self.left else 0
        self.left -= count
        return count


def _f22_upload(h):
    """(password, file, confirm, body) of a backup sent to verify or import, or None after an error.
    New pages send: 4 bytes password length, password, file. Older pages send JSON."""
    if (h.headers.get("Content-Type") or "").split(";")[0].strip() != "application/octet-stream":
        body = _f22_body_json(h, F22_IMPORT_MAX_BYTES * 2 + 1048576)
        if body is None:
            return None
        return (str(body.get("password") or ""), io.BytesIO(str(body.get("container") or "").encode()),
                body.get("confirm"), None)
    if not _rate_allow("backup|" + _client_ip(h), 12, 6):
        h._json(429, {"error": "too many backup requests - slow down"})
        return None
    try:
        size = int(h.headers.get("Content-Length") or "")
    except ValueError:
        size = -1
    if size < 4:
        h._json(411, {"error": "bad Content-Length"})
        return None
    _deadline_arm(h.connection, 30.0 + size / 65536.0)
    body = _F22Body(h, size)
    source = io.BufferedReader(body, F22_FRAME)
    password = source.read(min(int.from_bytes(source.read(4), "big"), 4096)).decode("utf-8", "replace")
    return password, source, h.headers.get("X-Noir-Confirm"), body


def _f22_finish_upload(h, body, status, reply):
    # Read a little of what is left, or the browser shows a network error instead of the reason.
    if body is not None:
        with contextlib.suppress(OSError, ValueError):
            for _ in range(64):
                if not body.read(131072):
                    break
        _deadline_disarm(h.connection)
        h.close_connection = True
    h._json(status, reply)


def _f22_api_verify(h):
    if _f22_guard(h) is None:
        return
    upload = _f22_upload(h)
    if upload is None:
        return
    password, source, _, body = upload
    try:
        if urllib.parse.urlsplit(h.path).query == "start=1":
            f22_check_password(source, password)
            reply = {}
        else:
            reply = _f22_summary(f22_scan(source, password, old_max=F22_IMPORT_MAX_BYTES)["manifest"])
    except ValueError as e:
        _f22_finish_upload(h, body, 400, {"error": str(e)})
        return
    except Exception:
        _f22_finish_upload(h, body, 400, {"error": "container unreadable"})
        return
    _f22_finish_upload(h, body, 200, dict(reply, ok=True))


def _f22_api_import(h):
    # P1-I/S08 (round-9 S08, K80 ruling 2026-09-23 "sooner than later"):
    # the HTTP path NEVER mutates a running box. It stores the backup (still
    # encrypted) under state/backup-staging and verifies it. _f22_api_restore or
    # --import-staged applies it while NOIR does not run.
    u = _f22_guard(h)
    if u is None:
        return
    upload = _f22_upload(h)
    if upload is None:
        return
    password, source, confirm, body = upload
    status, reply = 400, {"error": "restore overwrites everything on this box - "
                                   "set confirm to the literal string REPLACE"}
    tmp = STAGE_DIR / ("staged-%s.tmp" % uuid.uuid4().hex)
    try:
        if confirm == "REPLACE":
            STAGE_DIR.mkdir(parents=True, exist_ok=True)
            STAGE_DIR.chmod(0o700)
            size = body.left if body is not None else 0
            if _f22_shutil.disk_usage(STAGE_DIR).free < size + 256 * 1024 * 1024:
                raise ValueError("the server does not have enough free disk space for this file")
            _f22_stage(source, str(tmp))
            with open(tmp, "rb") as staged:
                manifest = f22_scan(staged, password, old_max=F22_IMPORT_MAX_BYTES)["manifest"]
            size = tmp.stat().st_size
            _f22_os.replace(tmp, STAGE_DIR / "staged.cbk.json")
            _p1i_stage_sidecar(manifest, u["username"], size)
            reply = _f22_summary(manifest)
            log_event(u["username"], "backup.stage", bytes=size, parts=len(reply["parts"]),
                      created=reply["created"], src_version=reply["src_version"], via="http")
            status, reply = 200, dict(reply, ok=True, staged=True, apply="daemon STOPPED: python3 " + SELF_NAME
                                      + " --import-staged  (or --import-backup <file>)")
    except ValueError as e:
        reply = {"error": str(e)}
    except OSError as e:
        status, reply = 500, {"error": "staging write failed (" + type(e).__name__ + ")"}
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()
    _f22_finish_upload(h, body, status, reply)
