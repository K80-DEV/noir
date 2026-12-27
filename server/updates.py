# Updates. A part of NOIR: noir.py says how the parts belong together.

# ─── Main ────────────────────────────────────────────────────────────────────
START_TIME = time.time()

# F20-BEGIN  (NOIR updater. Canon: MaraDen/f20-design-20260923.md - any
# deviation re-enters that doc first. E2E extracts this block verbatim.)
#
# Trust model in one breath: manifests are signed offline with an Ed25519 key
# whose PUBLIC half is pinned below (dev test key now; K80's offline master
# lands at BETA as its own one-line diff). Nothing is installed, ever, that
# this file cannot verify itself. HTTPS is the transport, not the trust:
# a compromised CDN still can't forge a signature or lower the floor.
# Honest limits (stated, not buried): a fully-compromised signing key is
# outside this design (that is why it lives offline); anti-rollback covers
# floors this daemon has personally seen; and execv-restart means a crash in
# the first instants after a smoke-passed swap needs the one-line cp printed
# in the install console. Databases are only
# restored if the old code cannot start either after a failed update.
# By itself NOIR installs only the latest security update (on from the start) and, if the owner
# wants it, normal versions after a waiting time. Every install is on trial: if the new code does
# not answer, the old code comes back (see "Updates without a click" below).
import base64 as _f20_b64
import hashlib as _f20_hashlib
import ipaddress as _f20_ipa
import json as _f20_json
import os as _f20_os
import re as _f20_re
import shutil as _f20_shutil
import socket as _f20_socket
import sqlite3 as _f20_sqlite3
import subprocess as _f20_sub
import tempfile as _f20_tf
import threading as _f20_th
import time as _f20_time
import urllib.error as _f20_uerr
import urllib.request as _f20_url
from urllib.parse import urlsplit as _f20_split
from datetime import datetime as _f20_dt, timezone as _f20_tz
try:  # R10-12: no crypto = no updater (fails closed in _f20_pub), not a dead daemon
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey as _f20_VerifyKey
except BaseException as _f20_ce:
    if isinstance(_f20_ce, (KeyboardInterrupt, SystemExit)):
        raise
    _f20_VerifyKey = None

# DEV-ERA TEST KEY - the ONLY line that changes at BETA (K80 offline master).
_F20_PIN_B64 = "YhKNUUe5poamlv0DL7s33+pQVJfzKosG0KcRb/Ljdx8="  # NOIR master key (ceremony 2026-09-24; FP a8d666d4...3497ca = sha256 hex of
  # the raw 32-byte public key per _f20_fp_hex; full FP published in INSTALL.md)
_F20_SCHEMA = 1
_F20_MANIFEST_MAX = 262144          # 256 KB manifest cap (canon)
_F20_TOTAL_MAX = 64 * 1024 * 1024   # 64 MB total payload cap (canon)
_F20_ALLOW = ("marahome.py", "cairn.py", "noir.py")  # v1 install allowlist - exact paths only
                              # AUDIT/F19: "noir.py" added - this build's own file name was
                              # not on its own allowlist, so the first manifest to ship the
                              # renamed payload would be refused. The label never picks the
                              # destination (files[0] always lands on _F20_SRC), and pre-0.8
                              # boxes still need "cairn.py" in the manifest that carries them over.
_F20_DEFAULT_MANIFEST = "https://raw.githubusercontent.com/K80-DEV/cairn/main/updates/manifest.json"  # F25: community update channel (owner may override in Settings)
                              # manifest; the private build ships empty ON PURPOSE
                              # (zero unasked outbound, per honesty page)
_F20_STAGING = STATE / "update-staging"
_F20_BACKUPS = BASE / "backups"
_F20_PINFILE = STATE / "update-pin.json"
_F20_STATEFILE = STATE / "update-state.json"
_F20_PENDING = STATE / "update-pending.json"
_F20_JOURNAL = STATE / "update-journal.json"  # B14 (0.6w): in-flight swap journal, reconciled on boot
_F20_UA = "NOIR-Updater/1"
_F20_VER_RE = _f20_re.compile(r"\d{1,4}(?:\.\d{1,4}){1,5}(?:[A-Za-z_-][A-Za-z0-9._-]{0,15})?\Z")
_F20_SHA_RE = _f20_re.compile(r"[0-9a-f]{64}\Z")

_F20_CLOG = []                       # install console ring buffer (owner view)
_F20_CLOG_LOCK = _f20_th.Lock()
_F20_LOGFILE = [None]                # set during install: logs/update-<stamp>.log

_F20_SRC = _f20_os.path.abspath(__file__)  # live code file - the swap target


def _f20_clog(line):
    stamp = _f20_dt.now().strftime("%H:%M:%S")
    with _F20_CLOG_LOCK:
        _F20_CLOG.append(stamp + " " + line)
        del _F20_CLOG[:-400]
    try:
        if _F20_LOGFILE[0]:
            with open(_F20_LOGFILE[0], "a", encoding="utf-8") as f:
                f.write(stamp + " " + line + "\n")
    except Exception:
        pass  # console is best-effort; the engine never dies for its own log


def _f20_jread(path, default=None):
    try:
        return _f20_json.loads(open(path, "r", encoding="utf-8").read())
    except Exception:
        return default


def _f20_jwrite(path, obj):
    tmp = str(path) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(_f20_json.dumps(obj, ensure_ascii=True))
    _f20_os.chmod(tmp, 0o600)
    _f20_os.replace(tmp, str(path))


def _f20_fsync_dir(p):
    """B14 (round-9): fsync the DIRECTORY after os.replace so the rename
    itself is durable, not just the file's bytes. Best-effort: a filesystem
    that refuses a directory fsync must not fail an install."""
    try:
        fd = _f20_os.open(str(_f20_os.path.dirname(str(p)) or "."), _f20_os.O_RDONLY)
        try:
            _f20_os.fsync(fd)
        finally:
            _f20_os.close(fd)
    except Exception:
        pass


def _f20_state():
    st = _f20_jread(_F20_STATEFILE, {})
    return st if isinstance(st, dict) else {}


_F20_OWNER_CACHE = {"name": None, "ts": 0.0}
_F20_OWNER_LOCK = _f20_th.Lock()
_F20_MIGRATED = False
def _f20_owner_name():
    """F25: the updater belongs to whoever IS this instance's owner, not to the
    DAEMON_OWNER default baked into the file. Fresh community installs mint their
    owner via /setup under an arbitrary username; until an owner row exists we
    fall back to DAEMON_OWNER (today's pre-wizard behavior). 30s cache: this is
    read on every updater route; owner turnover is a manual, rare event."""
    now = _f20_time.time()
    with _F20_OWNER_LOCK:
        c = _F20_OWNER_CACHE
        if c["name"] and now - c["ts"] < 30.0:
            return c["name"]
    name = None
    try:
        with _reg_db() as db:
            row = db.execute("SELECT username FROM users WHERE role='owner' "
                             "AND status='active' ORDER BY created_at LIMIT 1").fetchone()
        if row:
            name = row[0]
    except Exception:
        pass
    if not name:
        # F25b: cache ONLY a positively-resolved owner. Caching the pre-wizard
        # fallback would strand the first 30s of updater calls under DAEMON_OWNER
        # on a fresh community box (wizard -> enable updater happens in seconds).
        return DAEMON_OWNER
    with _F20_OWNER_LOCK:
        _F20_OWNER_CACHE.update(name=name, ts=now)
    return name
def _f20_enabled():
    return get_setting("update_enabled", "0", _f20_owner_name()) == "1"


def _f20_manifest_url():
    return str(get_setting("update_url", _F20_DEFAULT_MANIFEST, _f20_owner_name()) or "").strip()


def _f20_lan_ok():
    return get_setting("update_allow_lan", "0", _f20_owner_name()) == "1"


def _f20_xorigin_ok():
    return get_setting("update_allow_xorigin", "0", _f20_owner_name()) == "1"


def _f20_vkey(s):
    m = _f20_re.match(r"(\d+(?:\.\d+)*)(.*)\Z", str(s))
    if not m:
        return None
    # fixed-shape key (6 numeric, zero-padded) + (has_suffix, suffix): every
    # pair is comparable regardless of component count. Bare 0.6 < 0.6e
    # (pre-release ordering, documented in help). 64-bit version wars deferred.
    parts = [int(x) for x in m.group(1).split(".")]
    parts += [0] * (6 - len(parts))
    # 0.7a: suffix compares as (letters, digits-as-int), so 0.6u10 sorts
    # ABOVE 0.6u9 (old lexicographic nit: "u10" < "u9" as strings). Junk
    # trailing the digits is ignored. Bare < suffixed preserved.
    suf = m.group(2)
    sm = _f20_re.match(r"([A-Za-z]*)(\d*)\Z", suf)
    letters = sm.group(1) if sm else suf
    digits = int(sm.group(2)) if (sm and sm.group(2)) else 0
    return tuple(parts + [(1 if suf else 0, letters, digits)])


def _f20_guard(url, lan):
    """SSRF gate for the manifest/file base. https-only unless the owner
    opted into LAN dev mode (http+private then, link-local still refused -
    the 169.254 metadata door stays nailed shut in every mode). Default:
    every DNS answer must be is_global (P1-C rule - catches CGNAT too,
    is_private misses it). DNS checked fail-closed. Documented residual:
    DNS-rebinding TOCTOU - same as P1-I for chat bases; owner-run endpoint."""
    try:
        us = _f20_split(str(url).strip())
    except Exception:
        return "malformed URL"
    if us.scheme == "https":
        pass
    elif us.scheme == "http" and lan:
        pass
    else:
        return "manifest URL must be https:// (http only with LAN dev opt-in)"
    host = (us.hostname or "").strip("[]").lower()
    if not host or us.username or us.password:
        return "manifest URL: bad host or embedded credentials"
    if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
        return "manifest URL may not use internal hostnames (LAN mode: use an IP)"
    try:
        infos = _f20_socket.getaddrinfo(host, us.port or (443 if us.scheme == "https" else 80))
    except Exception:
        return "manifest host did not resolve (fail closed)"
    for i in infos:
        try:
            ip = _f20_ipa.ip_address(i[4][0])
        except Exception:
            return "manifest host resolved to an unparsable address"
        if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
            return "manifest URL refused: internal-reserved address"
        if not lan and not ip.is_global:
            return "manifest URL must resolve to a public address (LAN dev opt-in bypasses)"
    return None


class _F20NoRedirect(_f20_url.HTTPRedirectHandler):
    # P1-G doctrine: redirects are not followed, ever. The guard-checked URL
    # is the only URL this block dials.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise _f20_uerr.HTTPError(newurl, code, "redirects are refused", headers, fp)


_F20_OPENER = _p1j_build_opener(_F20NoRedirect(), "lan_ok")  # P1-J/H09
                                   # lan_ok = the floor _f20_guard already
                                   # enforces (reserved refused; posture is
                                   # the guard's job, the dial is ours)


def _f20_get(url, cap, timeout=20):
    req = _f20_url.Request(str(url), headers={"User-Agent": _F20_UA, "Accept": "*/*"})
    with _F20_OPENER.open(req, timeout=timeout) as r:
        if getattr(r, "status", 200) not in (200, 206):
            raise ValueError("HTTP " + str(getattr(r, "status", "?")))
        chunks, total = [], 0
        while True:
            b = r.read(65536)
            if not b:
                break
            total += len(b)
            if total > cap:
                raise ValueError("response exceeded cap " + str(cap))
            chunks.append(b)
    return b"".join(chunks)


def _f20_jloads(text):
    # strict: NaN/Infinity are corruption here, not JSON
    def _bad(x):
        raise ValueError("non-strict JSON constant: " + str(x))
    return _f20_json.loads(text, parse_constant=_bad)


def _f20_canon(obj):
    # the sig contract: canonical bytes of the manifest minus "sig".
    return _f20_json.dumps(obj, sort_keys=True, ensure_ascii=True,
                           separators=(",", ":")).encode("utf-8")


def _f20_pub():
    """Current verification key: rotated pinfile wins, else the compiled pin.
    Returns (key, source) - source is 'pinned' or 'rotated' for the UI."""
    b64 = _F20_PIN_B64
    src = "pinned"
    pf = _f20_jread(_F20_PINFILE)
    if isinstance(pf, dict) and pf.get("pubkey_b64"):
        b64 = pf["pubkey_b64"]
        src = "rotated"
    raw = _f20_b64.b64decode(str(b64), validate=True)
    return _f20_VerifyKey.from_public_bytes(raw), src, raw
def _f20_fp_hex(raw):
    """T-V21 (round-10): the KEY FINGERPRINT is sha256 of the raw 32-byte
    public key, lowercase hex. This one line is the canonical definition -
    the ceremony and INSTALL.md must agree with THIS formula, not the other
    way round. Published out-of-band so first install is not trust-on-first-
    download from the same account that ships the code."""
    return _f20_hashlib.sha256(raw).hexdigest()


def _f20_validate(man, murl, force=False):
    """Everything except the fetch: schema, signature, floors, paths, base
    origin, rotation two-man rule. Returns (err, None) or (None, summary).
    Never trusts a field it has not type-checked first."""
    if not isinstance(man, dict):
        return "manifest must be a JSON object", None
    if man.get("schema") != _F20_SCHEMA:
        return "unsupported manifest schema (refusing)", None
    sig = man.get("sig")
    if not isinstance(sig, str):
        return "manifest has no signature", None
    ksrc = "pinned"  # except-path must never reference an unbound name
    try:
        sigb = _f20_b64.b64decode(sig, validate=True)
        key, ksrc, _kraw = _f20_pub()
        # CAUTION: cryptography's verify() is verify(SIGNATURE, DATA) - argument
        # order proven on NOIR (cryptography 43.0.0); flipping it fails closed
        # forever and looks like security working.
        key.verify(sigb, _f20_canon({k: v for k, v in man.items() if k != "sig"}))
    except Exception:
        return "signature invalid for the " + ksrc + " key", None
    ver, floor = man.get("version"), man.get("min_allowed_version")
    for nm, v in (("version", ver), ("min_allowed_version", floor)):
        if not isinstance(v, str) or not _F20_VER_RE.match(v):
            return "manifest " + nm + " malformed", None
    nonce = man.get("nonce")
    if not isinstance(nonce, int) or isinstance(nonce, bool):
        return "manifest nonce must be an integer", None
    files = man.get("files")
    rot = man.get("key_rotation")
    if not isinstance(files, list) or not isinstance(rot, (dict, type(None))):
        return "manifest files/key_rotation malformed", None
    if rot and files:
        # Two-man rule (canon): a rotation NEVER rides a code swap.
        return "key_rotation and files cannot share a manifest", None
    if not rot and not files:
        return "manifest carries neither files nor a key rotation", None
    total = 0
    for f in files:
        if not isinstance(f, dict) or not isinstance(f.get("path"), str) \
                or f["path"] not in _F20_ALLOW:
            return "manifest file path not in allowlist", None
        sh, nb = f.get("sha256"), f.get("bytes")
        if not isinstance(sh, str) or not _F20_SHA_RE.match(sh):
            return "manifest sha256 malformed", None
        if not isinstance(nb, int) or isinstance(nb, bool) or nb < 1 or nb > _F20_TOTAL_MAX:
            return "manifest declared bytes out of range", None
        total += nb
    if total > _F20_TOTAL_MAX:
        return "manifest total payload over cap", None
    if rot:
        rp = rot.get("pubkey_b64")
        rn = rot.get("nonce")
        try:
            _f20_VerifyKey.from_public_bytes(_f20_b64.b64decode(str(rp), validate=True))
        except Exception:
            return "key_rotation pubkey malformed", None
        if not isinstance(rn, int) or isinstance(rn, bool):
            return "key_rotation nonce malformed", None
    base = man.get("base_url")
    if not isinstance(base, str) or not base:
        return "manifest base_url missing", None
    err = _f20_guard(base, _f20_lan_ok())
    if err:
        return "manifest base_url: " + err, None
    if not _f20_xorigin_ok():
        a, b = _f20_split(murl), _f20_split(base)
        if (a.scheme, a.hostname, a.port) != (b.scheme, b.hostname, b.port):
            return "base_url is cross-origin to the manifest (owner x-origin opt-in required)", None
    st = _f20_state()
    st_floor = st.get("floor", "0")
    vk_ver, vk_floor, vk_stfloor = _f20_vkey(ver), _f20_vkey(floor), _f20_vkey(st_floor)
    if vk_ver is None or vk_floor is None or vk_stfloor is None:
        return "unparsable version on one side (fail closed)", None
    if vk_ver < vk_stfloor:
        return "refused: version " + ver + " is below the stored floor " + st_floor, None
    if vk_floor < vk_stfloor:
        return "refused: manifest tries to lower the floor to " + floor, None
    if not force:
        if vk_ver <= _f20_vkey(VERSION):
            return "refused: version " + ver + " is not newer than current " + VERSION, None
    if rot:
        if nonce <= int(st.get("nonce", 0)) or rn <= int(st.get("rot_nonce", 0)):
            return "refused: rotation nonce does not advance (replay?)", None
    else:
        # T-V21 (round-10): anti-rollback is nonce-first, version-second. EVERY
        # non-rotation manifest must strictly advance the recorded nonce - the
        # version floor alone cannot stop a replay of an old-but-above-floor
        # build signed by the same key. Runs for --force reinstalls too: the
        # documented recovery from a bad state file is offline (restore the
        # snapshot + edit update-state.json), never a network-install hatch.
        # A crash between swap and state advance is recovered by the boot
        # journal (_f20_boot_reconcile), which never re-validates, so this
        # gate cannot strand an interrupted install.
        if nonce <= int(st.get("nonce", 0)):
            return "refused: manifest nonce did not advance", None
    kind = "rotation" if rot else "code"
    return None, {"kind": kind, "version": ver, "floor": floor, "nonce": nonce,
                  "released_utc": str(man.get("released_utc", ""))[:40],
                  "files": [{"path": f["path"], "bytes": f["bytes"]} for f in files],
                  "total_bytes": total, "notes": str(man.get("notes", ""))[:8000],
                  "rotation_nonce": (rot or {}).get("nonce"),
                  "security": man.get("security") is True,
                  "key_source": ksrc}


def _f20_check(force=False, murl=None, out=None):
    url = murl or _f20_manifest_url()
    if not url:
        return "no manifest URL configured", None
    err = _f20_guard(url, _f20_lan_ok())
    if err:
        return err, None
    try:
        raw = _f20_get(url, _F20_MANIFEST_MAX)
        man = _f20_jloads(raw.decode("utf-8"))
    except Exception as e:
        return "manifest fetch/parse failed: " + type(e).__name__, None
    if out is not None:
        out.append(man)
    return _f20_validate(man, url, force=force)


def _f20_staged(force=False):
    """Load + re-verify the staged manifest under the CURRENT key. Returns
    (err, (manifest_dict, summary)) - a staged update can never be trusted
    just because it was verified earlier; pins rotate and files can churn."""
    d = _F20_STAGING / "manifest.json"
    rawby = None
    try:
        rawby = open(d, "rb").read()
        man = _f20_jloads(rawby.decode("utf-8"))
    except Exception:
        return "nothing staged (or staged manifest unreadable)", None
    err, summ = _f20_validate(man, str(man.get("base_url") or "") or _f20_manifest_url(), force=force)
    if err:
        return "staged manifest failed re-verification: " + err, None
    return None, (man, summ)


def _f20_wipe_staging():
    _f20_shutil.rmtree(str(_F20_STAGING), ignore_errors=True)
    try:
        _F20_STAGING.mkdir(parents=True, exist_ok=True)
        _f20_os.chmod(str(_F20_STAGING), 0o700)
    except Exception:
        pass


def _f20_own_file(f):
    """The new code, if another NOIR with the same code file has put it there already."""
    try:
        code = Path(_F20_SRC).read_bytes()
        return code if len(code) == f["bytes"] and _f20_hashlib.sha256(code).hexdigest() == f["sha256"] else None
    except OSError:
        return None


def _f20_stage(force=False, man=None):
    _mout = [man]
    if man is None:
        _mout = []
        err, summ = _f20_check(force=force, out=_mout)
    else:
        err, summ = _f20_validate(man, _f20_manifest_url(), force=force)
    if err:
        _f20_clog("check failed: " + err)
        return err, None
    man = _mout[0]  # the SAME bytes that validated - no refetch TOCTOU
    _f20_wipe_staging()
    try:
        if summ["kind"] == "code":
            base = str(man["base_url"]).rstrip("/")
            for f in man["files"]:
                got = _f20_own_file(f) or _f20_get(base + "/" + f["path"], f["bytes"])
                if len(got) != f["bytes"] or _f20_hashlib.sha256(got).hexdigest() != f["sha256"]:
                    _f20_wipe_staging()
                    return "staged file failed sha256/bytes - staging wiped, nothing installed", None
                tmp = _F20_STAGING / ("f_" + _f20_hashlib.sha256(f["path"].encode()).hexdigest()[:12])
                with open(tmp, "wb") as fh:
                    fh.write(got)
                _f20_os.chmod(str(tmp), 0o600)
                _f20_jwrite(_F20_STAGING / ("meta_" + tmp.name), f)
        _f20_jwrite(_F20_STAGING / "manifest.json", man)  # canonical-ish; re-verified on install
    except Exception as e:
        _f20_wipe_staging()
        return "download failed: " + type(e).__name__ + " - staging wiped, nothing installed", None
    _f20_clog("staged " + summ["kind"] + " " + summ["version"] + " (" + str(summ["total_bytes"]) + " B)")
    log_event(_f20_owner_name(), "update.staged", version=summ["version"], kind=summ["kind"],
              bytes=str(summ["total_bytes"]))
    return None, summ


def _f20_file_owner(path):
    """AUDIT/B5: 'user:group' of a file as names (numeric ids when the name
    service has no entry), for the rollback instructions. Never raises."""
    try:
        st = _f20_os.stat(path)
        import pwd as _f20_pwd
        import grp as _f20_grp
        try:
            un = _f20_pwd.getpwuid(st.st_uid).pw_name
        except KeyError:
            un = str(st.st_uid)
        try:
            gn = _f20_grp.getgrgid(st.st_gid).gr_name
        except KeyError:
            gn = str(st.st_gid)
        return un + ":" + gn
    except Exception:
        return "<service-user>:<service-group>"


def _f20_snapshot(stamp, code=None):
    """Pre-update backup: code + sqlite backup-API DB snapshots + settings
    dump + SHA manifest. Databases are never auto-RESTORED from this - it is
    the human's safety net, and silent DB restore eats post-update chats.
    B14 (round-9): a failed DB snapshot is now an ABORT, not a warning -
    _f20_prepare refuses to swap without a complete pre-update backup.
    V08 (round-8/9): secret settings are REDACTED from the settings.json
    dump (canonical EXPORT_SECRET classification; keys kept, values
    replaced; ROLLBACK.txt documents key recovery).
    Returns (dir, err)."""
    d = _F20_BACKUPS / ("pre-update-" + stamp)
    d.mkdir(parents=True, exist_ok=True)
    _f20_os.chmod(str(_F20_BACKUPS), 0o700)
    _f20_os.chmod(str(d), 0o700)
    _errs = []
    try:
        (d / "marahome.py").write_bytes(code or _f20_own_code())
        _f20_os.chmod(str(d / "marahome.py"), 0o600)
    except Exception as e:
        return d, "code copy failed (" + type(e).__name__ + ") - pre-update backup incomplete"
    for nm, p in (("conversations.db", DB_PATH), ("users.db", REGISTRY_PATH)):
        try:
            s = _f20_sqlite3.connect(str(p))
            t = _f20_sqlite3.connect(str(d / nm))
            with t:
                s.backup(t)
            t.close(); s.close()
            _f20_os.chmod(str(d / nm), 0o600)
        except Exception as e:
            _errs.append(nm + " (" + type(e).__name__ + ")")
            _f20_clog("snapshot FAILURE: " + nm + " (" + type(e).__name__ + ")")
    if _errs:
        return d, "DB snapshot failed: " + ", ".join(_errs)
    try:
        s = _f20_sqlite3.connect(str(DB_PATH))
        rows = s.execute("SELECT username, key, value FROM settings").fetchall()
        s.close()
        # V08 (round-8/9): this dump shipped secret settings PLAINTEXT at rest.
        # Redact with the canonical export-secret classification (the same
        # EXPORT_SECRET_PREFIXES/EXPORT_SECRET_NAMES the .cairn export/import
        # path uses - no parallel list). Keys stay visible so the human can
        # see what to re-enter; the DB copies in this snapshot still hold the
        # live rows (safety net, never auto-restored). Residual: live settings
        # rows remain plaintext until the vault migration (documented).
        _redacted = []
        _rows2 = []
        for _u, _k, _v in rows:
            if str(_k).startswith(EXPORT_SECRET_PREFIXES) or str(_k) in EXPORT_SECRET_NAMES:
                _rows2.append([_u, _k, "[REDACTED - secret setting; re-enter via Settings after rollback]"])
                _redacted.append(str(_k))
            else:
                _rows2.append([_u, _k, _v])
        if _redacted:
            _f20_clog("settings.json: redacted " + str(len(_redacted)) + " secret value(s) ("
                      + ", ".join(sorted(set(_redacted))) + ")")
        _f20_jwrite(d / "settings.json", _rows2)
    except Exception:
        pass
    lines = []
    for f in sorted(d.iterdir()):
        if f.is_file():
            lines.append(_f20_hashlib.sha256(f.read_bytes()).hexdigest() + "  " + f.name)
    (d / "SHA256SUMS.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    # AUDIT/B5: this file is what a human reads when an update went wrong.
    # It used to end in the literal text  systemctl restart ' + SERVICE_UNIT + '
    # (a rename sweep left the concatenation INSIDE the string) and told every
    # box to "chown mara:mara". Now: the real unit name, and the owner the
    # live file actually has right now (the snapshot runs before the swap).
    (d / "ROLLBACK.txt").write_text(
        "Manual rollback (code only - databases were not touched by the swap):\n"
        "  cp '" + str(d / "marahome.py") + "' '" + _F20_SRC + "' && "
        "chown " + _f20_file_owner(_F20_SRC) + " '" + _F20_SRC + "' && systemctl restart " + SERVICE_UNIT + "\n"
        "(the snapshot copy keeps the historical name marahome.py; it IS your pre-update "
        + SELF_NAME + ")\n"
        "\n"
        "V08 (round-8/9): secret settings are REDACTED from settings.json in this\n"
        "snapshot (keys kept, values replaced). Key recovery: the DB copies beside\n"
        "settings.json still hold the live rows (safety net, never auto-restored) -\n"
        "e.g.  sqlite3 conversations.db 'SELECT * FROM settings'  - or re-enter via\n"
        "Settings. Vault-sealed secrets are unaffected (encrypted under\n"
        "VAULT_KEY_PATH). Residual: live settings rows remain plaintext in the DB\n"
        "until the vault migration lands.\n",
        encoding="utf-8")
    return d, None


def _f20_prune():
    # 0.6t AA (audit round 7): snapshots carried full code + DB copies forever.
    # Keep the most recent pre-update-* dirs (5, or as many as the owner chose); older ones are pruned. Other
    # entries under backups/ are NEVER touched. Prune failure never fails an
    # update - the write you just made is the safety net, not this.
    try:
        _keep = sorted([p for p in _F20_BACKUPS.glob("pre-update-*") if p.is_dir()])
        for _old in _keep[:-_f20_keep()]:
            try:
                _f20_shutil.rmtree(str(_old))
                _f20_clog("AA prune: removed old snapshot " + _old.name)
            except Exception as e:
                _f20_clog("AA prune warning: " + _old.name + " (" + type(e).__name__ + ")")
    except Exception as e:
        _f20_clog("AA prune warning: sweep failed (" + type(e).__name__ + ")")


def _f20_smoke(staged_file):
    """Mini gold-boot: spawn the STAGED file with env overrides (scratch
    home/registry/vault key/port), wait for /health, kill it. Failure here
    aborts the install with live files untouched."""
    root = _f20_tf.mkdtemp(prefix="f20-smoke-")
    keyf = _f20_os.path.join(root, "vault.key")
    with open(keyf, "wb") as f:
        f.write(_f20_os.urandom(4096))
    ps = _f20_socket.socket(); ps.bind(("127.0.0.1", 0)); port = ps.getsockname()[1]; ps.close()
    env = dict(_f20_os.environ,
               # 0.7c: CAIRN_* only. 0.7b's harness dual-set is what lets an update
               # stage INTO this era; a pre-0.7b harness cannot (smoke fails closed,
               # live untouched) - such boxes upgrade manually per INSTALL.md.
               NOIR_HOME=_f20_os.path.join(root, "home"), NOIR_REGISTRY=_f20_os.path.join(root, "reg.db"),
               NOIR_PORT=str(port), NOIR_HOST="127.0.0.1", VAULT_KEY_PATH=keyf,
               # AUDIT/F19: scratch isolation must hold for BOTH spellings. A
               # unit that still exports CAIRN_HOME=<live dir> leaves that
               # name in this env; a staged pre-0.8 build (CLI --force
               # reinstall) reads ONLY CAIRN_* and would smoke-boot against
               # the LIVE home. Same values under the legacy names closes it.
               CAIRN_HOME=_f20_os.path.join(root, "home"), CAIRN_REGISTRY=_f20_os.path.join(root, "reg.db"),
               CAIRN_PORT=str(port), CAIRN_HOST="127.0.0.1")
    logf = open(_f20_os.path.join(root, "smoke.log"), "wb")
    proc = None
    try:
        proc = _f20_sub.Popen([sys.executable, str(staged_file)], env=env,
                              stdout=logf, stderr=logf, cwd=root)
        import http.client as _hc
        for _ in range(250):
            if proc.poll() is not None:
                return "staged build exited during smoke (see " + root + "/smoke.log)"
            try:
                c = _hc.HTTPConnection("127.0.0.1", port, timeout=1)
                c.request("GET", "/health")
                if c.getresponse().status == 200:
                    c.close()
                    return None
            except Exception:
                pass
            _f20_time.sleep(0.1)
        return "staged build never answered /health during smoke"
    finally:
        try:
            if proc and proc.poll() is None:
                proc.terminate()
                _f20_time.sleep(0.3)
                if proc.poll() is None:
                    proc.kill()
        except Exception:
            pass
        try:
            logf.close()
        except Exception:
            pass
        _f20_shutil.rmtree(root, ignore_errors=True)


_F20_VERIFIER_SRC = (
    "import http.client,sys,time\n"
    "port,stamp,logf=sys.argv[1],sys.argv[2],sys.argv[3]\n"
    "def up():\n"
    " try:\n"
    "  c=http.client.HTTPConnection('127.0.0.1',int(port),timeout=2)\n"
    "  c.request('GET','/health'); r=c.getresponse(); r.read(); c.close(); return r.status==200\n"
    " except Exception:\n"
    "  return False\n"
    "res='FAILED (old process never handed off)'\n"
    "t0=time.time()\n"
    "while time.time()-t0<10 and up(): time.sleep(0.1)\n"
    "t1=time.time()\n"
    "while time.time()-t1<30:\n"
    " if not up(): time.sleep(0.2); continue\n"
    " res='OK new build answering /health after %.1fs'\n"
    " break\n"
    "open(logf,'a').write(stamp+' verifier: '+res+'\\n')\n")


def _f20_verifier(stamp):
    logfile = str(LOGS / ("update-" + stamp + ".log"))
    try:
        _f20_sub.Popen([sys.executable, "-c", _F20_VERIFIER_SRC, str(PORT), stamp, logfile],
                       start_new_session=True, stdout=_f20_sub.DEVNULL,
                       stderr=_f20_sub.DEVNULL, cwd=str(BASE))
    except Exception as e:
        _f20_clog("verifier spawn failed: " + type(e).__name__)


def _f20_prepare(man, summ, force=False, asked=False, ready=None):
    """Shared danger zone for HTTP and CLI: re-hash staged files, snapshot,
    smoke, swap, stamp pending. Everything before the swap is abortable with
    live files untouched. ready is asked right before the swap; if it says no, the
    answer is _F20_BUSY and nothing was changed. Returns (err, info)."""
    for f in man["files"]:
        sf = _F20_STAGING / ("f_" + _f20_hashlib.sha256(f["path"].encode()).hexdigest()[:12])
        try:
            by = sf.read_bytes()
        except Exception:
            return "staged file for " + f["path"] + " is missing", None
        if len(by) != f["bytes"] or _f20_hashlib.sha256(by).hexdigest() != f["sha256"]:
            return "staged file churned since download - refusing to swap", None
    _f20_clog("smoke: gold-boot of staged build on scratch env")
    sf = _F20_STAGING / ("f_" + _f20_hashlib.sha256(man["files"][0]["path"].encode()).hexdigest()[:12])
    err = _f20_smoke(sf)
    if err:
        _f20_clog("smoke FAILED: " + err + " - live files untouched")
        log_event(_f20_owner_name(), "update.failed", stage="smoke", version=summ["version"], err=err[:120])
        return "smoke test failed - live files untouched: " + err, None
    _f20_clog("smoke: pass")
    if ready and _f20_waits_for():
        return _F20_BUSY, None
    stamp = _f20_dt.now().strftime("%Y%m%dT%H%M%SZ")
    _f20_clog("snapshot: capturing pre-update backup")
    snap, snap_err = _f20_snapshot(stamp)
    if snap_err:
        # B14 (round-9): an incomplete pre-update backup is an ABORT now,
        # not a warning - swapping without it leaves an advanced floor and
        # nothing to roll back to.
        _f20_clog("snapshot FAILED: " + snap_err + " - refusing to swap")
        log_event(_f20_owner_name(), "update.failed", stage="snapshot", version=summ["version"], err=snap_err[:120])
        return "pre-update snapshot failed - refusing to swap: " + snap_err, None
    _f20_clog("snapshot: " + str(snap))
    if ready and not ready():
        _f20_clog("the AI began to work again - the update waits, nothing was changed")
        _f20_shutil.rmtree(snap, ignore_errors=True)
        return _F20_BUSY, None
    # B14 (round-9): the swap is atomic and the anti-rollback state advances
    # only AFTER it lands. Order: journal -> fsynced temp in the target dir
    # -> os.replace -> dir fsync -> state -> pending -> journal cleared. A
    # crash anywhere in there is reconciled on boot against the live SHA.
    old_sha = _f20_hashlib.sha256((snap / "marahome.py").read_bytes()).hexdigest()
    new_sha = man["files"][0]["sha256"]
    _f20_jwrite(_F20_JOURNAL, {"stamp": stamp, "from": VERSION, "to": summ["version"],
                               "old_sha": old_sha, "new_sha": new_sha,
                               "floor": summ["floor"], "nonce": int(summ["nonce"]),
                               "backup": str(snap)})
    tmp_src = str(_F20_SRC) + ".f20new"
    try:
        with open(tmp_src, "wb") as fo:
            fo.write(sf.read_bytes())
            fo.flush()
            _f20_os.fsync(fo.fileno())
        _f20_os.chmod(tmp_src, 0o644)
        _f20_os.replace(tmp_src, _F20_SRC)
        _f20_fsync_dir(_F20_SRC)
    except Exception as e:
        for _p in (tmp_src, str(_F20_JOURNAL)):
            try:
                _f20_os.unlink(_p)
            except Exception:
                pass
        _f20_clog("swap FAILED: " + type(e).__name__ + " - live file untouched")
        log_event(_f20_owner_name(), "update.failed", stage="swap", version=summ["version"], err=type(e).__name__)
        return "code swap failed - live files untouched: " + type(e).__name__, None
    st = _f20_state()
    vk_new, vk_old = _f20_vkey(summ["floor"]), _f20_vkey(st.get("floor", "0"))
    st["floor"] = summ["floor"] if vk_new >= vk_old else st.get("floor", "0")
    st["nonce"] = max(int(st.get("nonce", 0)), int(summ["nonce"]))
    st["last_install"] = {"from": VERSION, "to": summ["version"], "stamp": stamp,
                          "build_sha_expected": new_sha}
    _f20_jwrite(_F20_STATEFILE, st)
    _f20_jwrite(_F20_PENDING, {"from": VERSION, "to": summ["version"], "stamp": stamp,
                               "notes": str(man.get("notes", ""))[:8000], "welcomed": False,
                               "backup": str(snap)})
    try:
        _f20_os.unlink(str(_F20_JOURNAL))
    except Exception:
        pass
    # From here on the new version is on trial: if it does not answer, the old one comes back.
    _f20_jwrite(_F20_TRIAL, {"stamp": stamp, "from": VERSION, "to": summ["version"], "starts": 0,
                             "snap": str(snap), "old_sha": old_sha, "new_sha": new_sha,
                             "man": man, "asked": asked})
    _f20_prune()
    _f20_auto_note(problem="")
    _f20_clog("swap: code replaced atomically (was sha " + old_sha[:12] + ")")
    _f20_clog("rollback (manual, code only): cp " + str(snap / "marahome.py") + " " + _F20_SRC)
    log_event(_f20_owner_name(), "update.installed", **{"from": VERSION, "to": summ["version"],
              "stamp": stamp, "old_sha": old_sha[:12], "force": str(bool(force))})
    return None, {"stamp": stamp, "snap": str(snap)}


def _f20_restart(stamp):
    logfile = str(LOGS / ("update-" + stamp + ".log"))
    _F20_LOGFILE[0] = logfile
    with _F20_CLOG_LOCK:
        try:
            with open(logfile, "a", encoding="utf-8") as f:
                for line in _F20_CLOG:
                    f.write(line + "\n")
        except Exception:
            pass
    _f20_clog("restart: re-exec (os.execv, same PID, systemd keeps the unit)")
    _f20_clog("if the new build does not answer, the old one comes back by itself")
    _f20_wipe_staging()
    _f20_verifier(stamp)
    _f20_os.execv(sys.executable, [sys.executable, _F20_SRC] + list(sys.argv[1:]))
