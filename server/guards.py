# Approvals, quotas, and what outside content may lead to. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# Consolidated hardening
# slice. Everything in this block is small, boring, and provable - which is
# exactly the kind of code that keeps a house standing. The per-finding map
# lives in CHANGES-P1I.md; the philosophy lives in the scars.
# ---------------------------------------------------------------------------
import base64 as _p1i_b64
import os as _p1i_os
import time as _p1i_time

def _p1i_clean_path(raw):
    """The routing path NEVER carries a query string. Two decades of
    web bugs live in exactly one place: the moment someone compares a routing
    string that still has ?x=1 glued to it. Fixed at the front door instead of
    at every window (do_GET, do_POST, _door_bounce all call this)."""
    return (raw or "").split("?", 1)[0].rstrip("/")

def _p1i_bint(v, lo, hi, default=None):
    """One clamp with no float, no negative surprise, no crash.
    The model produces the arguments; the daemon decides what they mean.
    default=None means raise ValueError (caller already has an error path)."""
    try:
        n = int(str(v).strip())
    except (TypeError, ValueError):
        if default is None:
            raise
        n = default
    return max(lo, min(n, hi))

def _p1i_owner_only_file(path):
    """Everything this daemon writes is state. mode 0600 or the
    umask gets there first. The old permissive hand-stamps (0644) made every
    uploaded chat file world-readable to any local account - a nicety nobody
    ever asked for and the auditor named. Fails open: a chmod that cannot
    happen must never eat a user's file."""
    try:
        _p1i_os.chmod(path, 0o600)
    except OSError:
        pass

def _p1i_file_mode_sweep():
    """Tightens file permissions at every start: state dirs 0700, databases
    0600, uploads tree 0700/0600. Directories only walk two levels (conv dirs
    and their files) - the tree is a fan, not a forest. Runs every boot:
    cheap, and it re-proves itself after anyone chmods behind our back."""
    for d in (STATE, SECRETS, IDENTITY, LOGS, UPLOADS_DIR, AVATAR_DIR, SKILLS_DIR):
        try:
            d.mkdir(parents=True, exist_ok=True)
            d.chmod(0o700)
        except OSError:
            pass
    try:
        MEMORY_DIR.mkdir(parents=True, exist_ok=True)
        MEMORY_DIR.chmod(0o700)
    except OSError:
        pass
    try:
        if DB_PATH.is_file():
            DB_PATH.chmod(0o600)
    except OSError:
        pass
    # / the shared user
    # registry is group read-write BY DESIGN on multi-agent installs (S3p-v2:
    # every agent instance opens it for sessions and user scoping). The 0600
    # stamp here silently killed every agent instance at boot ("unable to open
    # database file") after any owner-daemon restart. Registry gets 0660: on a
    # single-user install the group is the daemon user's own private group (no
    # exposure); on a shared install it keeps the doors open. DB stays 0600.
    try:
        if REGISTRY_PATH.is_file():
            REGISTRY_PATH.chmod(0o660)
    except OSError:
        pass
    try:
        for child in UPLOADS_DIR.iterdir():
            try:
                if child.is_dir():
                    child.chmod(0o700)
                    for fp in child.iterdir():
                        try:
                            if fp.is_file():
                                fp.chmod(0o600)
                        except OSError:
                            pass
                elif child.is_file():
                    child.chmod(0o600)   # strays live here too
            except OSError:
                pass
    except OSError:
        pass

# instance principal (server-side truth, header corroborates) --
# The daemon learns WHOSE INSTANCE IT IS from local root-owned config, never
# from a request header. X-Cairn-Slug is the tag of the door that the proxy in front of NOIR sets. It
# may be missing (a local request), and it can only send a visitor away, never let one in. The name
# of the instance comes from:
#   /etc/cairn/instance.conf -> "slug=<name>" (missing or unreadable = unset,
#   which preserves today's single-owner NOIR behavior exactly).
# When set, a header that disagrees with local truth is a LIE about which
# instance this is: bounce it to its own door's login (which cannot serve it).
# Full invite-to-instance/revocation lives in the 0.7 Residents slice; this is
# the foundation that makes per-instance truth exist at all.
_instance_principal_cache = None
_instance_principal_mtime = None
def _instance_principal():
    global _instance_principal_cache, _instance_principal_mtime
    # 0.7b: /etc/mara era fallback dropped - the config lives on one bank.
    cfg = _p1i_os.path.join(_p1i_os.sep + "etc", "cairn", "instance.conf")
    try:
        mtime = _p1i_os.stat(cfg).st_mtime
    except OSError:
        return ""
    if _instance_principal_cache is not None and mtime == _instance_principal_mtime:
        return _instance_principal_cache
    slug = ""
    try:
        with open(cfg, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("slug="):
                    v = line.split("=", 1)[1].strip()
                    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", v):
                        slug = v
                    break
    except OSError:
        slug = ""
    _instance_principal_cache = slug
    _instance_principal_mtime = mtime
    return slug

# conversation claim + stream reservation (the race is dead) ----
# Two requests could both ask "does this conversation exist?" and both hear "no". Then the second
# INSERT would lose its message while both think that they own the chat. And two clients that both
# use the id "new" could share a conversation. The fix
# critical section at the front door: claim-or-mint under BEGIN IMMEDIATE,
# and the in-flight stream registered inside the very same decision.
_CLAIM_LOCK = Lock()
def _p1i_claim_conv(cid_in, uname, guest_id=None, enforce_guest=False):
    """Returns (verdict, cid). verdict: ok | denied | bad.
    A missing conversation is CREATED here, atomically, owned by uname - so a
    guessed or colliding id can never be born into someone else's lap."""
    if cid_in == "new":
        return ("mint", "")     # legacy API sentinel - treated as "no id"
    if not cid_in:
        return ("mint", "")     # omitted id mints a fresh conversation
    if not _valid_conv_id(cid_in):
        return ("bad", "")
    with _CLAIM_LOCK:
        try:
            with sqlite3.connect(str(DB_PATH), timeout=10) as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT user_id, guest_id FROM conversations WHERE id=?",
                                 (cid_in,)).fetchone()
                if row is not None:
                    db.execute("COMMIT")
                    if row[0] != uname:
                        return ("denied", "")
                    # A guest may not write into a thread minted
                    # for another visit while the history box is off.
                    if enforce_guest and (guest_id is None or row[1] != guest_id):
                        return ("denied", "")
                    return ("ok", cid_in)
                ts = _p1i_time.time()
                db.execute("INSERT INTO conversations (id, title, created_at, updated_at, user_id, guest_id) VALUES (?,?,?,?,?,?)",
                           (cid_in, "(upload)", ts, ts, uname, guest_id))
                db.commit()
                return ("ok", cid_in)
        except sqlite3.Error:
            return ("bad", "")
# ───: upload quota ledger + boot hygiene ─────────────────────────
# Reservations are accounted in user_quota: one row per principal plus the
# _QUOTA_GLOBAL sentinel. Reserve happens INSIDE a BEGIN IMMEDIATE txn so
# the check and the increment are one write decision - two parallel uploads
# at the exact cap cannot both pass (SQLite serializes writers). Deletes
# release; a boot reconcile recomputes everything from the attachment rows
# that survived, so quota follows disk truth across crashes, not drift.
class QuotaExceeded(Exception):
    pass
def _quota_reserve(db, actor, nbytes):
    """Reserve nbytes for actor. Caller MUST hold an open BEGIN IMMEDIATE
    txn and roll back when this raises."""
    for who, cap in ((actor, USER_UPLOAD_QUOTA), (_QUOTA_GLOBAL, GLOBAL_UPLOAD_QUOTA)):
        if cap <= 0:
            continue
        if who == actor and _is_share_principal(actor):
            cap = min(cap, SHARE_UPLOAD_QUOTA)
        row = db.execute("SELECT used_bytes FROM user_quota WHERE username=?",
                         (who,)).fetchone()
        used = row[0] if row else 0
        if used + nbytes > cap:
            raise QuotaExceeded(
                "upload quota exceeded for this account"
                if who != _QUOTA_GLOBAL else "instance-wide upload quota exceeded")
        db.execute(
            "INSERT INTO user_quota(username, used_bytes) VALUES(?, MAX(0,?)) "
            "ON CONFLICT(username) DO UPDATE SET used_bytes=MAX(0, used_bytes+?)",
            (who, nbytes, nbytes))
def _quota_release(db, actor, nbytes):
    """Give bytes back (delete, or a rolled-back upload). Clamped at zero;
    a missing row is created at zero, never an error."""
    if nbytes <= 0:
        return
    for who in (actor, _QUOTA_GLOBAL):
        if not who:
            continue
        db.execute(
            "INSERT INTO user_quota(username, used_bytes) VALUES(?, 0) "
            "ON CONFLICT(username) DO UPDATE SET used_bytes=MAX(0, used_bytes-?)",
            (who, nbytes))
def _v15_upload_hygiene(db):
    """Boot pass (init_db): expire pending reservations whose write never
    finalized, then recompute user_quota from surviving attachment rows."""
    try:
        stale = db.execute(
            "SELECT id, conv_id, stored_name FROM attachments"
            " WHERE pending_until IS NOT NULL AND pending_until < ?",
            (time.time(),)).fetchall()
        for r in stale:
            try:
                p = (UPLOADS_DIR / r[1] / r[2]).resolve()
                if UPLOADS_DIR.resolve() in p.parents:
                    p.unlink(missing_ok=True)
            except (OSError, TypeError, ValueError):
                pass
            db.execute("DELETE FROM attachments WHERE id=?", (r[0],))
        if stale:
            log.info("V15: expired %d unfinished upload reservation(s)", len(stale))
        db.execute("DELETE FROM user_quota")
        db.execute(
            "INSERT INTO user_quota(username, used_bytes)"
            " SELECT COALESCE(a.user_id, c.user_id), SUM(a.size)"
            " FROM attachments a LEFT JOIN conversations c ON c.id = a.conv_id"
            " WHERE COALESCE(a.user_id, c.user_id) IS NOT NULL AND COALESCE(a.source,'')!='sync'"
            " GROUP BY COALESCE(a.user_id, c.user_id)")
        db.execute(
            "INSERT OR REPLACE INTO user_quota(username, used_bytes) VALUES(?,?)",
            (_QUOTA_GLOBAL,
             db.execute("SELECT COALESCE(SUM(size),0) FROM attachments"
                        " WHERE COALESCE(source,'')!='sync'").fetchone()[0]))
        _v15_orphan_upload_dirs(db)   # A5/M29 fold: reaper
    except sqlite3.Error as e:
        log.error("V15 upload hygiene failed (quota recomputed next boot): %s", e)

def _v15_orphan_upload_dirs(db):
    """Uploads/<cid>/ dirs whose conversation row does not
    exist (crash, aborted import, deleted-then-recreated races) had no reaper
    imports made them easy to mint. A dir is pruned only when NO attachment
    row references the cid (live or pending) and its mtime is older than the
    pending window, so a claim-in-flight dir is never touched. Best-effort
    per entry; never fails the boot pass."""
    try:
        known = set()
        for col in ("id",):
            for r in db.execute("SELECT id FROM conversations"):
                known.add(str(r[0]))
        refd = set()
        for r in db.execute("SELECT DISTINCT conv_id FROM attachments"):
            if r[0]:
                refd.add(str(r[0]))
        grace = time.time() - max(UPLOAD_PENDING_SECS, 60)
        pruned = 0
        try:
            entries = sorted(UPLOADS_DIR.iterdir())
        except OSError:
            return
        for p in entries:
            try:
                if not p.is_dir() or not p.is_relative_to(UPLOADS_DIR):
                    continue
                cid = p.name
                if cid in known or cid in refd:
                    continue
                if p.stat().st_mtime > grace:
                    continue
                shutil.rmtree(p)
                pruned += 1
            except OSError:
                continue
        if pruned:
            log.info("A5/M29: pruned %d orphan uploads/ dir(s)", pruned)
    except sqlite3.Error as e:
        log.warning("A5 orphan-dir scan skipped: %s", e)

def _f21_conv_override(conv_id):
    """Read-time validation of the stored per-chat override. Corrupt,
    non-dict, or empty shapes degrade to None (= user settings rule)."""
    if not conv_id or not isinstance(conv_id, str):
        return None
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            row = db.execute("SELECT model_override FROM conversations WHERE id=?",
                             (conv_id,)).fetchone()
        raw = row[0] if row and row[0] else None
    except sqlite3.Error:
        return None
    if not raw:
        return None
    try:
        cand = json.loads(raw)
    except Exception:
        return None
    if not isinstance(cand, dict):
        return None
    out = {}
    p = cand.get("provider")
    if isinstance(p, str) and p in MODEL_PROVIDER_IDS:
        out["provider"] = p
    m = cand.get("model")
    if isinstance(m, str) and m.strip():
        mm = "".join(ch for ch in m.strip()[:200] if ord(ch) >= 32 and ord(ch) != 127)
        if mm:
            out["model"] = mm
    return out or None

def _p1i_reserve_stream(cid, owner=""):
    """Admission and registration are ONE decision. The old shape
    checked the single-flight table and later inserted into it - between those
    two statements two requests both heard \"the floor is mine\". Now the
    recorder is born registered (owner stamped - the S05 revocation fence
    seed) or the caller gets its 409, period."""
    with _SSE_LOCK:
        if cid in _STREAMS:
            return None
        rec = _STREAMS[cid] = {"content": [], "reasoning": [], "tools": [],
                               "listeners": [], "owner": owner, "full": False,
                               "blocks": [], "bmap": {}}
        return rec


def _p1i_dispatch(rec, evt):
    """RECORD and fan out in ONE critical
    section. Callers hand the raw event; the recorder's lists are appended
    here, under _SSE_LOCK, immediately before the fan-out. The re-attach
    handler snapshots the recorder under the same lock, which is what makes
    its replay a precise prefix of the stream - no delta is ever duplicated
    or skipped at the join seam. (Before this, the writer appended OUTSIDE
    the lock and dispatched INSIDE it: the snapshot could catch an append
    whose event ALSO landed in the queue.)
    Kept: never write a socket here (that is the caller's own
    connection problem); slow consumers are detached, never obeyed."""
    with _SSE_LOCK:
        event_type, data = evt
        if event_type == "message" and data.get("content"):
            rec["content"].append(data["content"])
            _u42c = str(data["content"])
            if rec["blocks"] and rec["blocks"][-1].get("k") == "t":
                rec["blocks"][-1]["x"] += _u42c
            else:
                rec["blocks"].append({"k": "t", "x": _u42c})
        elif event_type == "reasoning" and data.get("content"):
            rec["reasoning"].append(data["content"])
            _u42c = str(data["content"])
            if rec["blocks"] and rec["blocks"][-1].get("k") == "r" and bool(rec["blocks"][-1].get("loose")) == bool(data.get("loose")):
                rec["blocks"][-1]["x"] += _u42c
            else:
                rec["blocks"].append({"k": "r", "x": _u42c, **({"loose": True} if data.get("loose") else {})})
        elif event_type == "tool_args":
            # Progressive args open the card early; idx maps the eventual
            # tool_call onto THIS block position. Same idx+name merges.
            _u42j = data.get("idx")
            if isinstance(_u42j, int) and _u42j in rec["bmap"] \
                    and rec["bmap"][_u42j]["n"] == data.get("name", ""):
                pass
            else:
                _u42b = {"k": "x", "i": -1, "n": data.get("name", "")}
                rec["blocks"].append(_u42b)
                if isinstance(_u42j, int):
                    rec["bmap"][_u42j] = _u42b
        elif event_type == "tool_call":
            rec["tools"].append({"name": data.get("name", ""),
                                 "arguments": data.get("arguments", ""),
                                 "result": ""})
            _u42i = len(rec["tools"]) - 1
            _u42j = data.get("idx")
            _u42b = None
            if isinstance(_u42j, int) and _u42j in rec["bmap"]:
                _u42b = rec["bmap"].pop(_u42j)
                if _u42b["n"] != data.get("name", ""):
                    _u42b = None
            if _u42b is not None:
                _u42b["i"] = _u42i
            else:
                for _u42k in range(len(rec["blocks"]) - 1, -1, -1):
                    _u42p = rec["blocks"][_u42k]
                    if _u42p.get("k") == "x" and _u42p.get("i", -1) < 0 \
                            and _u42p.get("n", "") == data.get("name", ""):
                        _u42p["i"] = _u42i
                        break
                else:
                    rec["blocks"].append({"k": "x", "i": _u42i})
        elif event_type == "tool_result":
            for t in reversed(rec["tools"]):
                if not t["result"] and (not data.get("name") or t["name"] == data["name"]):
                    t["result"] = data.get("result", "")
                    break
            else:
                # A result with no preceding call (tier-denied, malformed
                # args) gets a synthetic card - history always showed it.
                rec["tools"].append({"name": data.get("name", ""),
                                     "arguments": "", "result": data.get("result", "")})
                rec["blocks"].append({"k": "x", "i": len(rec["tools"]) - 1})
        for entry in list(rec["listeners"]):
            if entry["dead"]:
                continue
            try:
                entry["q"].put_nowait(evt)
            except Exception:
                entry["dead"] = True   # slow consumer: detached, chat survives
                try:
                    rec["listeners"].remove(entry)
                except ValueError:
                    pass

def _p1i_listener_drop(rec, q):
    with _SSE_LOCK:
        for entry in list(rec["listeners"]):
            if entry["q"] is q:
                try:
                    rec["listeners"].remove(entry)
                except ValueError:
                    pass
                break

# credential-shell approval gate -------------------------------
# By design: "I do not want to effectively neuter YOU. Period."
# The tools stay; what was missing is a HUMAN between the model's intent and
# a secret being spent. ssh_run and run_with_secret now require the instance
# OWNER to bless the exact pending request from Settings > Credential
# approvals; the model then re-calls with confirm=<approval_id>
# (confirm=true ALONE is a lie the model can tell - a real token is required).
# One approval, one execution, five-minute expiry, full command preview. This
# is the design position we hand the auditor, with the honest limits spelled
# out on the help page: it gates WHO RELEASES THE TOOL, not what the command
# does once released.
APPROVAL_TTL = 300
_APPROVALS = {}
_APPROVAL_LOCK = Lock()
GATED_CRED_TOOLS = frozenset(("ssh_run", "run_with_secret"))

def execute_cred_tool_gated(name, args, username):
    """Owner-approval gate wrapped around execute_cred_tool for
    ssh_run / run_with_secret. vault_list stays ungated (names only, no
    values - the auditor never objected and neither do we)."""
    if name not in GATED_CRED_TOOLS:
        return execute_cred_tool(name, args, username)
    args = args if isinstance(args, dict) else {}
    try:
        u = registry_get_user(username)
    except Exception:
        u = None
    if u is None:
        return "Error: no registry entry for this user (internal guard)"
    if u["role"] != "owner":
        # Defence in depth: dispatch tiering should never route here, but an
        # unapproved ssh/spent-secret path must NEVER exist under any role
        # short of the owner themself signing it off.
        return ("Error: %s is owner-gated on this instance and this caller is "
                "not the owner. Ask the owner; do not retry." % name)
    passed, _gr_pass.call = getattr(_gr_pass, "call", None), None
    if passed == (name, json.dumps(args, sort_keys=True)):     # a group chat has just shown exactly this call to the owner, who allowed it
        clean = dict(args)
        return _p1i_cred_canon(name, clean) or execute_cred_tool(name, clean, username)
    conf = args.get("confirm")
    aid = ""
    if isinstance(conf, str) and re.fullmatch(r"[0-9a-f]{16}", conf):
        aid = conf
        conf = True
    else:
        conf = (conf is True)
    now = _p1i_time.time()
    with _APPROVAL_LOCK:
        for k in [k for k, v in _APPROVALS.items() if v.get("ts", 0) + APPROVAL_TTL < now]:
            _APPROVALS.pop(k, None)
        _frozen = None
        if conf:
            p = _APPROVALS.get(aid)
            if (p and p.get("tool") == name and p.get("user") == username
                    and p.get("ts", 0) + APPROVAL_TTL >= now):
                if not p.get("approved"):
                    return ("Error: approval " + aid + " is still PENDING owner review "
                            "(Settings > Credential approvals). Do not retry until approved.")
                _APPROVALS.pop(aid, None)   # one approval buys exactly one execution
                # Execute the FROZEN args the owner actually saw - the
                # args carried by THIS call are model-supplied again and are
                # ignored entirely. A swapped payload is dead on arrival.
                _frozen = (p["tool"], dict(p.get("args") or {}), p.get("digest") or "")
            else:
                return ("Error: confirm=" + repr(aid)[:40] + " is not a live pending "
                        "approval for this tool. Re-request (call again without confirm) "
                        "and wait for owner approval.")
        else:
            # Canonical freeze BEFORE the record exists. Over-large or
            # non-canonical payloads never become an approval at all.
            clean = {k: v for k, v in args.items() if k != "confirm"}
            # Canonicalize first - legacy secret shapes folded
            # into secrets[], keys no executor reads refused at request time.
            _cerr = _p1i_cred_canon(name, clean)
            if _cerr:
                return _cerr
            try:
                _raw = json.dumps({"tool": name, "args": clean}, sort_keys=True,
                                  separators=(",", ":"), ensure_ascii=False).encode("utf-8")
            except (TypeError, ValueError):
                return ("Error: approval request arguments are not JSON-canonical "
                        "(refused; do not retry with the same payload)")
            if len(_raw) > CRED_PREVIEW_MAX:
                return ("Error: approval request too large to review completely ("
                        + str(len(_raw)) + " > " + str(CRED_PREVIEW_MAX)
                        + " canonical bytes). Shrink the command: the owner must "
                        "see EVERY byte they approve - no preview, no approval.")
            _pend = 0
            for _v in _APPROVALS.values():
                if _v.get("user") == username and not _v.get("approved"):
                    _pend += 1
            if _pend >= 8:
                return ("Error: too many pending approval requests for this user; the "
                        "owner must decide (or the 5-minute TTL must pass) before a new "
                        "request is created.")
            aid = uuid.uuid4().hex[:16]
            _APPROVALS[aid] = {
                "tool": name, "user": username, "ts": now, "approved": False,
                "args": clean,
                "digest": hashlib.sha256(_raw).hexdigest(),
                # Preview == the FULL frozen canonical JSON.
                # The old field-list preview truncated commands, dropped
                # timeout, and ignored the legacy secret shape entirely.
                "preview": _raw.decode("utf-8")
                }
            log_event(username, "credshell.approval.requested",
                      tool=name, approval=aid, digest=_APPROVALS[aid]["digest"][:16])
            _push_command(aid, _APPROVALS[aid])
            return ("Error: PENDING OWNER APPROVAL. " + name +
                    " waits for the instance owner to bless it in Settings > "
                    "Credential approvals. approval_id=" + aid +
                    " digest=" + _APPROVALS[aid]["digest"][:16] +
                    " (expires in 5 minutes). Once approved, call again with "
                    "confirm=" + aid + " (the approved arguments are frozen - "
                    "resending different args with this id changes nothing). Do NOT "
                    "retry before approval; a pending request that is still on "
                    "screen is already queued.")
    if _frozen is None:
        # Posture: unreachable by construction (every other path
        # returned); refuse rather than execute name/args that no owner saw.
        return "Error: approval state inconsistency (executed nothing)"
    log_event(username, "credshell.approval.executed", tool=name, approval=aid,
              digest=_frozen[2][:16])
    return execute_cred_tool(_frozen[0], _frozen[1], username)

# Command approval after outside content -----------------------------------
# A web page, mail or file can carry instructions for the model. Once a chat holds
# content from outside, tools that run commands or could plant one wait for a person.
# NOIR_SHELL_APPROVAL: outside (default), always, or off. This limits what such text
# can do; it cannot recognise it. Text saved to memory in one chat and read in the
# next is not tracked - "always" covers that. An account can turn the question off for
# its own chats (on the website or in the app) unless the server is set to "always".
SHELL_APPROVAL = os.environ.get("NOIR_SHELL_APPROVAL", "outside").strip().lower()
COMMAND_TOOLS = frozenset(("execute_shell", "sandbox_run", "write_file", "edit_file", "create_task",
                           "create_skill_file", "edit_skill_file"))
# Tools whose results come from this instance. Any other tool, also a new one, counts as outside.
_INSIDE_TOOLS = COMMAND_TOOLS | frozenset((
    "read_file", "glob_files", "grep_files", "list_shell_jobs", "get_shell_job", "wait_for_job",
    "stop_shell_job", "memory", "profile", "list_conversations", "list_tasks", "delete_task", "start_loop",
    "stop_loop", "list_loops", "long_task", "list_skill_files", "read_skill_file", "delete_skill_file",
    "generate_image", "generate_speech", "send_file", "vault_list", "google_connect", "ms_connect",   # the last five are in old chats
    "github_connect", "ha_connect", "opnsense_connect"))
_NETWORK_COMMAND = re.compile(r"://|\b(curl|wget|git|ssh|scp|sftp|rsync|nc|ncat|telnet|ftp|lynx|w3m)\b")
_APPROVAL_PREVIEW_MAX = 200000


def _reads_outside(name, args, username=None):
    args = args if isinstance(args, dict) else {}
    if name == "sandbox_run":
        return username is None or bool(args.get("files")) or _box_mixed(username)
    if name == "read_more":
        with _MORE_LOCK:
            kept = _MORE.get(str(args.get("id") or "").strip())
        slow = _SLOW.get(str(args.get("id") or "").strip())
        return bool(kept and kept["outside"] or slow and _reads_outside(slow.name, slow.args, slow.user))
    if name == "execute_shell":
        text = str(args.get("command") or "")
        return bool(_NETWORK_COMMAND.search(text)) or str(UPLOADS_DIR) in text
    if name in ("read_file", "grep_files"):
        path = os.path.realpath(str(args.get("path") or BASE))
        uploads = os.path.realpath(UPLOADS_DIR)
        return path == uploads or path.startswith(uploads + os.sep)
    return name not in _INSIDE_TOOLS


def _chat_has_outside(conv_id):
    """Whether the saved messages of a chat hold attachments or results of outside tools."""
    if not conv_id:
        return False
    with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
        rows = db.execute("SELECT attachments, tool_calls FROM messages WHERE conv_id=?", (conv_id,)).fetchall()
    for attachments, calls in rows:
        if attachments and attachments not in ("[]", "null"):
            return True
        try:
            for call in json.loads(calls or "[]") or []:
                args = call.get("arguments")
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:   # cut off when it was saved
                        args = {"command": args, "path": args}
                if _reads_outside(call.get("name"), args):
                    return True
        except (ValueError, AttributeError, TypeError):
            return True
    return False


def _approval_visible(u, item):
    """The owner decides everything; an admin also decides commands from their own chats."""
    if u["status"] != "active":
        return False
    if item["tool"] in ("web_fetch", "connector", "profile"):   # nobody else's business
        return item["user"] == u["username"]
    return u["role"] == "owner" or (u["role"] == "admin" and item["tool"] in COMMAND_TOOLS
                                    and item["user"] == u["username"])


_APPROVAL_WAIT_MAX = 25
_ALLOW_COMMANDS_KEY = "commands_without_asking"   # not in _NOIR_SAFE_SETTINGS: an import cannot set it


def _commands_allowed(username):
    """Whether this account chose to run commands without being asked."""
    return SHELL_APPROVAL != "always" and get_setting(_ALLOW_COMMANDS_KEY, "", username) == "1"


def _pending_approvals(u):
    now = time.time()
    with _APPROVAL_LOCK:
        items = sorted(_APPROVALS.items(), key=lambda kv: kv[1].get("ts", 0))
        return [{"id": k, "tool": v["tool"], "user": v["user"], "age": int(now - v["ts"]),
                 "left": max(0, int(v["ts"] + APPROVAL_TTL - now)),
                 "digest": v.get("digest", ""), "conv": v.get("conv"), "preview": v["preview"],
                 **{x: v[x] for x in ("site", "service", "lasting", "inside") if x in v}}
                for k, v in items if not v.get("approved") and _approval_visible(u, v)]


def _command_gate(name, args, username, conv_id, turn, cancel, send_event):
    """None if the call may run, else the error for the model. Waits for the decision."""
    if name not in COMMAND_TOOLS or SHELL_APPROVAL == "off" or _commands_allowed(username):
        return None
    # In the closed room a command reaches nothing but its own folder. With the internet it could carry something out.
    if name == "sandbox_run" and SHELL_APPROVAL != "always" and not _box_owner_setting("sandbox_net"):
        return None
    if SHELL_APPROVAL != "always" and not turn.get("outside"):
        turn["outside"] = _chat_has_outside(conv_id)
        if not turn["outside"]:
            return None
    if turn.get("refused"):
        return "Error: not run. The user did not approve an earlier request in this turn. Do not retry."
    problem = _ask_user(name, "\n".join("%s: %s" % (k, v) for k, v in args.items()), username, conv_id, cancel, send_event)
    if problem is None:
        return None
    turn["refused"] = True
    return "Error: not run. %s Do not retry and do not try another way to do the same thing." % problem


def _ask_user(name, preview, username, conv_id, cancel, send_event, decision=None, **more):
    """Show a request in the chat, in Settings and in the app. None if it was approved, else a sentence for the model."""
    # Characters that could disguise the text, such as direction marks, are shown as codes.
    preview = "".join(c if c.isprintable() or c in "\n\t" else c.encode("unicode_escape").decode() for c in preview)
    if len(preview) > _APPROVAL_PREVIEW_MAX:
        return "This is too long for the user to review - split it into smaller steps."
    aid = uuid.uuid4().hex[:16]
    item = {"tool": name, "user": username, "ts": time.time(), "approved": False, "args": {},
            "digest": hashlib.sha256(preview.encode("utf-8", "replace")).hexdigest(),
            "preview": preview, "conv": conv_id, **more}
    with _APPROVAL_LOCK:
        _APPROVALS[aid] = item
    log_event(username, "credshell.approval.requested", tool=name, approval=aid, digest=item["digest"][:16])
    _push_command(aid, item)
    send_event("status", {"phase": "Waiting for your approval in NOIR",
                          "approval": {"id": aid, "tool": name, "preview": preview, **more}})
    try:
        while time.time() < item["ts"] + APPROVAL_TTL and not (cancel is not None and cancel.is_set()):
            if item["approved"]:
                log_event(username, "credshell.approval.executed", tool=name, approval=aid,
                          digest=item["digest"][:16])
                if decision is not None and item.get("minutes"):
                    decision["minutes"] = True
                return None
            if item.get("denied"):
                break
            time.sleep(0.3)
    finally:
        with _APPROVAL_LOCK:
            _APPROVALS.pop(aid, None)
    return "The user %s." % ("denied this request" if item.get("denied") else "did not approve this request in time")


# Links after outside content ----------------------------------------------
# Text from a web page, mail or file can tell the model to open an address that has the user's
# data in it, and whoever runs that site then has the data. So once a chat holds outside
# content, web_fetch asks before it opens an address that the model may have put together:
# not one that the user wrote or that a search or page returned, and not on a site that the
# user named, that they allowed, or whose owner cannot see what visitors ask for. What
# remains: text could still make the model choose between given links, which gives away
# very little per link. Tools of MCP servers are not covered.
_LINKS_KEY = "links_without_asking"
_LINK_SITES_KEY = "link_sites"
_LINK_SITES_MAX = 500
_LINK = re.compile(r"https?://[^\s<>\"'`|\\^{}]+", re.I)
_LINK_NAMED = re.compile(r"(?<![\w@.-])((?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9])(?![\w@-])", re.I)
_LINK_WEB_TOOLS = ("web_search", "web_fetch")
_LINK_REFERENCE_SITES = frozenset((
    "arxiv.org", "crates.io", "developer.android.com", "developer.mozilla.org", "docs.python.org", "docs.rs",
    "github.com", "man7.org", "npmjs.com", "pkg.go.dev", "pypi.org", "raw.githubusercontent.com",
    "stackoverflow.com", "wikipedia.org"))


def _link_host(url):
    try:
        host = (urllib.parse.urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""
    return host[4:] if host.startswith("www.") else host


def _link_plain(url):
    """The address in one spelling, so that a slash or a #part at the end makes no difference."""
    url = url.rstrip(".,;:!?*_)]").split("#")[0].rstrip("/")
    scheme, _, rest = url.partition("://")
    host, slash, path = rest.partition("/")
    return scheme.lower() + "://" + host.lower() + slash + path


def _links_known(conv_id, messages, addresses=False):
    """(addresses, sites) that came from the user, a search or a page and not from the model.
    With addresses, an IP address that the user typed without http:// counts as a site, too."""
    known, sites, own = set(), set(), []

    def wrote(text):
        with contextlib.suppress(ValueError):   # arguments may spell an address with escapes
            text = json.dumps(json.loads(text), ensure_ascii=False)
        own.append(text.lower())

    def words(content):
        if isinstance(content, list):
            return "\n".join(str(p.get("text") or "") for p in content if isinstance(p, dict))
        return str(content or "")

    def result(text):
        written = "\n".join(own)
        known.update(_link_plain(x) for x in _LINK.findall(text)
                     if _link_plain(x).split("://")[1].lower() not in written)

    def typed(text):
        known.update(_link_plain(x) for x in _LINK.findall(text))
        sites.update(_link_host(x) for x in _LINK.findall(text))
        sites.update(_link_host("//" + x) for x in _LINK_NAMED.findall(text))
        if addresses:
            sites.update(re.findall(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w]|\.\d)", text))
    rows = []
    if conv_id:
        with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
            rows = db.execute("SELECT role, content, tool_calls FROM messages WHERE conv_id=? ORDER BY ts, rowid",
                              (conv_id,)).fetchall()
    for role, content, calls in rows:
        if role == "user":
            typed(content or "")
            continue
        try:
            for call in json.loads(calls or "[]") or []:
                wrote(str(call.get("arguments") or ""))
                if call.get("name") in _LINK_WEB_TOOLS:
                    result(str(call.get("result") or ""))
        except (ValueError, AttributeError, TypeError):
            pass
        wrote(content or "")
    names = {}
    for message in messages:   # this turn is not saved yet, and saved results are shortened
        role = message.get("role")
        if role == "assistant":
            wrote(words(message.get("content")))
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                names[call.get("id")] = function.get("name")
                wrote(str(function.get("arguments") or ""))
        elif role == "tool" and names.get(message.get("tool_call_id")) in _LINK_WEB_TOOLS:
            result(words(message.get("content")))
        elif role == "user" and not rows:
            typed(words(message.get("content")))
        elif role == "user":   # may include attachments, so it only vouches for complete addresses
            known.update(_link_plain(x) for x in _LINK.findall(words(message.get("content"))))
    return known, sites


def _link_sites(username):
    try:
        saved = json.loads(get_setting(_LINK_SITES_KEY, "", username) or "[]")
    except ValueError:
        saved = []
    return [x for x in saved if isinstance(x, str)]


def _link_inside(args, username, conv_id, messages, turn, cancel, send_event, quiet):
    """The owner's AI may open a device in the own network, but only one that the owner named or agrees to now.
    Returns (whether the address leads there, a refusal or None)."""
    url = str(args.get("url") or "").strip()
    host = _link_host(url)
    user = registry_get_user(username)
    if user is None or user["role"] != "owner":
        return False, None         # web_fetch refuses it, as for everybody else
    args["_inside"] = frozenset()
    there = _own_network_address(urllib.parse.urlsplit(url).hostname or "") if host else ""
    if not there:
        return False, None
    typed = _links_known(conv_id, messages, addresses=True)[1]
    if host not in typed and host not in _link_sites(username):
        if turn.get("link_refused"):
            return True, "Error: not opened. The user did not allow an earlier address in this turn. Go on without it."
        if quiet:
            return True, "it has to ask"
        problem = _ask_user("web_fetch", url, username, conv_id, cancel, send_event, site=host, inside=there)
        if problem is not None:
            turn["link_refused"] = True
            return True, ("Error: not opened. %s This address is in the user's own network. Go on without it and do not try "
                          "to reach the device in another way." % problem)
    args["_inside"] = frozenset((host,))
    return True, None


def _link_gate(args, username, conv_id, messages, turn, cancel, send_event, quiet=False):
    """Like _command_gate, for web_fetch. Sets which sites a redirect may lead to. quiet: says that it would have to ask."""
    args.pop("_follow", None)
    args.pop("_inside", None)
    if username is not None and not _is_share_principal(username):
        inside, refusal = _link_inside(args, username, conv_id, messages, turn, cancel, send_event, quiet)
        if inside:
            return refusal
    if username is None or _is_share_principal(username) or get_setting(_LINKS_KEY, "", username) == "1":
        return None
    if not turn.get("outside"):
        turn["outside"] = _chat_has_outside(conv_id)
        if not turn["outside"]:
            return None
    url = str(args.get("url") or "").strip()
    host = _link_host(url)
    if not host:
        return None   # web_fetch refuses it
    known, sites = _links_known(conv_id, messages)
    if _link_plain(url) in known:
        return None

    def trusted(address):
        site = _link_host(address)
        return site in sites or site in _LINK_REFERENCE_SITES or site.endswith(".wikipedia.org") \
            or site in _link_sites(username)
    if trusted(url):
        args["_follow"] = trusted
        return None
    if turn.get("link_refused"):
        return "Error: not opened. The user did not allow an earlier address in this turn. Go on without it."
    if quiet:
        return "it has to ask"
    problem = _ask_user("web_fetch", url, username, conv_id, cancel, send_event, site=host)
    if problem is None:
        return None
    turn["link_refused"] = True
    return ("Error: not opened. %s Go on without this address and do not try to reach the site in another way. "
            "Addresses from the user or from search results open without a question." % problem)


def _links_api(h, body=None):
    """GET and POST /api/links: every account decides about its own links."""
    u = h._auth_user()
    if not u or u["status"] != "active" or u["role"] == "guest":
        h._json(403 if u else 401, {"error": "sign in first"})
        return
    name = u["username"]
    if body is not None:
        sites = body.get("sites")
        if type(body.get("ask")) is not bool or not isinstance(sites, list) or len(sites) > _LINK_SITES_MAX:
            h._json(400, {"error": "ask and sites are needed"})
            return
        clean = []
        for site in sites:
            site = str(site).strip().lower()
            host = _link_host(site if "://" in site else "//" + site)
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
                h._json(400, {"error": "%s is not a site, such as example.com" % str(site)[:80]})
                return
            if host not in clean:
                clean.append(host)
        set_setting(_LINKS_KEY, "" if body["ask"] else "1", name)
        set_setting(_LINK_SITES_KEY, json.dumps(clean), name)
    h._json(200, {"ask": get_setting(_LINKS_KEY, "", name) != "1", "sites": _link_sites(name)})
