# Commands that go on in the background. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# DURABLE SHELL JOBS (Agora ShellToolProvider cluster parity).
# NOIR's execute_shell was foreground-only, killed at <=120s - the agent
# could not start anything that outlives a turn. Agora's answer is durable
# Conch jobs; NOIR's analog is the same philosophy on one host: launch via
# start_new_session, stdout/err to state/shell-jobs,
# meta.json on disk. Jobs survive the turn, the session, AND a daemon
# restart (the process is its own session leader; a job orphaned by a daemon
# death reports exit code honestly as "unknown" - never a lie).
# Rulings, plainly:
#  (1) Tool names are Agora's EXACT (list_shell_jobs, get_shell_job,
#      wait_for_job, stop_shell_job) MINUS the per-device "server" param -
#      NOIR is one host. Owned deviation.
#  (2) FOREGROUND TIMEOUT STILL KILLS (subprocess.run semantics unchanged,
#      Intact). Agora's durable-foreground ("never killed") would
#      orphan processes with no reaper on this box. background=true is the
#      supported path for long work. Owned deviation.
#  (3) Ownership: jobs belong to the launching username; only that
#      principal can list/get/wait/stop. job_id is 24 hex chars validated
#      by regex - path containment by construction.
#  (4) User tier and share plane do NOT get these (they never join the
#      tier frozenset or the share floor; share principals fail closed a
#      second time inside each tool). Same belt-and-suspenders as.
#  (5) Caps: 16 live jobs box-wide, 64KB of output returned per read,
#      finished job dirs swept after 7 days.
# ---------------------------------------------------------------------------
SHELL_JOB_DIR = STATE / "shell-jobs"
SHELL_JOB_MAX_LIVE = 16
SHELL_JOB_OUT_CAP = 65536
SHELL_JOB_TTL = 7 * 86400
_SJID_RE = None  # compiled lazily
_SJ_LOCK = None  # threading.Lock, created lazily (module imports threading at top)
def _sjob_id_ok(jid):
    global _SJID_RE
    if _SJID_RE is None:
        import re as _re52
        _SJID_RE = _re52.compile(r"^[0-9a-f]{24}$")
    return bool(_SJID_RE.match(jid or ""))
def _sjob_dir(jid):
    return SHELL_JOB_DIR / jid
def _sjob_load(jid):
    try:
        with open(_sjob_dir(jid) / "meta.json") as f:
            return json.load(f)
    except Exception:
        return None
def _sjob_save(m):
    try:
        m.pop("_st", None)  # derived state never persists
        d = _sjob_dir(m["id"])
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
        with open(d / "meta.json", "w") as f:
            json.dump(m, f)
        _p1i_owner_only_file(d / "meta.json")
    except Exception:
        pass
def _sjob_pstart(pid):
    """Kernel start time of pid (clock ticks since boot; field 22
    of /proc/<pid>/stat, parsed after the ')' that ends the comm field so a
    hostile process name cannot shift it). None when unreadable. A (pid,
    start time) pair names ONE process for the life of the boot - a bare pid
    names whoever holds it today."""
    try:
        with open("/proc/%d/stat" % int(pid), "rb") as f:
            return int(f.read().rsplit(b")", 1)[-1].split()[19])
    except (OSError, ValueError, TypeError, IndexError):
        return None
def _sjob_pid_alive(pid, pstart=None):
    # Jobs outlive the daemon by design, so after a restart the
    # recorded pid may belong to a stranger. kill(pid, 0) alone then reported
    # the dead job "running" forever (it also held one of the 16 live slots),
    # and stop_shell_job sent SIGTERM/SIGKILL to that stranger's process
    # GROUP - on a busy box eventually the daemon's own. When the launch
    # start time is on record it must still match.
    try:
        os.kill(int(pid), 0)
    except (OSError, ValueError, TypeError):
        return False
    if pstart is not None:
        _cur = _sjob_pstart(pid)
        if _cur is not None and _cur != pstart:
            return False
    return True
def _sjob_is_zombie(pid):
    # kill(zombie,0) succeeds; /proc state 'Z' is the honest answer. Unreadable
    # is treated as not-zombie and the waitpid path decides.
    try:
        with open("/proc/%d/stat" % int(pid), "rb") as f:
            return f.read().rsplit(b")", 1)[-1].split()[0] == b"Z"
    except (OSError, ValueError, TypeError, IndexError):
        return False
def _sj_ledger(kind, actor, detail, trace, mark=None):
    """NOIR ledger hook, job lane. Fail-open: never raises
    into the job path. job.checkpoint rows are fsync'd by ledger.record itself.
    Terminal-row convention: a job is covered by job.checkpoint (natural end)
    OR job.stop (user stop); started-without-either = open gap, visible."""
    try:
        import sys as _s
        _ld = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger")
        if _ld not in _s.path:
            _s.path.insert(0, _ld)
        import ledger as _lg
        _lg.record(actor or "system", kind, frm="noir-daemon", to="shell-jobs",
                   detail=detail, trace=trace, mark=mark)
    except Exception:
        pass


def _sjob_refresh(m):
    # Derive live state; persist terminal state when first observed.
    if m.get("ended") is not None:
        m["_st"] = "finished"
        return m
    _pid52 = m.get("pid")
    if _sjob_pid_alive(_pid52, m.get("pstart")) and not _sjob_is_zombie(_pid52):
        m["_st"] = "running"
        return m
    code = None
    # When the recorded start time no longer matches, the pid now
    # belongs to a DIFFERENT process. Do not waitpid it: if that stranger
    # happens to be another child of this daemon (a later job that drew the
    # recycled pid), waitpid would answer 0 = "still running" and this dead
    # job would stay live - and stoppable - under someone else's pid.
    _rec52 = m.get("pstart")
    _cur52 = _sjob_pstart(_pid52) if _rec52 is not None else None
    _stranger52 = _rec52 is not None and _cur52 is not None and _cur52 != _rec52
    try:
        if _stranger52:
            raise ChildProcessError("pid recycled")
        _p52, _st52 = os.waitpid(int(m["pid"]), os.WNOHANG)
        if _p52 == 0:
            m["_st"] = "running"  # zombie: dead but still our child to reap
            return m
        try:
            code = os.waitstatus_to_exitcode(_st52)
        except (AttributeError, ValueError):
            code = None
    except (ChildProcessError, OSError, ValueError, TypeError):
        code = None  # not our child (daemon restarted) - exit code unknowable
    m["ended"] = time.time()
    m["exit"] = code
    if code is None:
        m["note"] = "exit code unknown (daemon restarted since launch)"
    _sjob_save(m)
    _sj_ledger("job.checkpoint", m.get("username") or "-",
               {"exit": code,
                "duration_s": round(m["ended"] - float(m.get("started") or 0), 1),
                "note": m.get("note", "")},
               m.get("id"),
               mark={"verified": code == 0,
                     "artifact": "job-exit:%s" % (code if code is not None else "unknown"),
                     "verifier": "_sjob_refresh"})
    m["_st"] = "finished"
    return m
def _sjob_sweep(live_check=True):
    # Drop finished job dirs older than TTL; return count of live jobs.
    live = 0
    try:
        if not SHELL_JOB_DIR.is_dir():
            return 0
        for d in SHELL_JOB_DIR.iterdir():
            m = _sjob_load(d.name) if _sjob_id_ok(d.name) else None
            if m is None:
                continue
            if live_check:
                m = _sjob_refresh(m)
            if m.get("ended") is None:
                live += 1
                continue
            if time.time() - float(m.get("ended") or 0) > SHELL_JOB_TTL:
                try:
                    import shutil as _sh52
                    _sh52.rmtree(d)
                except Exception:
                    pass
    except Exception:
        pass
    return live
def _sjob_start(cmd, wd, username):
    global _SJ_LOCK
    import subprocess, threading
    if _is_share_principal(username or ""):
        return "Error: durable shell jobs are not available on share clones."
    if _SJ_LOCK is None:
        _SJ_LOCK = threading.Lock()
    with _SJ_LOCK:
        live = _sjob_sweep()
        if live >= SHELL_JOB_MAX_LIVE:
            return ("Error: too many live shell jobs (%d/%d) - stop one with "
                    "stop_shell_job or wait for it to finish." % (live, SHELL_JOB_MAX_LIVE))
        jid = os.urandom(12).hex()
        d = _sjob_dir(jid)
        try:
            d.mkdir(parents=True, exist_ok=False)
            try:
                os.chmod(d, 0o700)
            except OSError:
                pass
            fo = open(d / "out", "wb")
            fe = open(d / "err", "wb")
            try:
                p = subprocess.Popen(["/bin/sh", "-c", cmd],
                                     stdout=fo, stderr=fe, stdin=subprocess.DEVNULL,
                                     cwd=wd, start_new_session=True, close_fds=True)
            finally:
                fo.close()
                fe.close()
        except Exception as e:
            return "Error: could not start job: %.200s" % str(e)
        m = {"id": jid, "username": username or "-", "cmd": str(cmd)[:400],
             "workdir": wd or "", "pid": p.pid, "started": time.time(),
             "pstart": _sjob_pstart(p.pid),   # Identity, not just a number
             "ended": None, "exit": None}
        _sjob_save(m)
        _sj_ledger("job.start", username or "-", {"pid": p.pid, "workdir": wd or ""}, jid)
    return ("Job %s started (background, detached; pid %s). Output and status: "
            "get_shell_job / wait_for_job; stop with stop_shell_job. The job "
            "survives this turn; foreground output caps do not apply to it on disk."
            % (jid, p.pid))
def _sjob_output_block(m):
    d = _sjob_dir(m["id"])
    parts = []
    for name in ("out", "err"):
        try:
            size = (d / name).stat().st_size
            with open(d / name, "rb") as f:
                if size <= SHELL_JOB_OUT_CAP:
                    raw = f.read(SHELL_JOB_OUT_CAP)
                else:
                    # How it ended matters most, and errors are at the end.
                    half = SHELL_JOB_OUT_CAP // 2
                    raw = f.read(half)
                    f.seek(size - half)
                    raw += ("\n(%d bytes left out here - %s has all of it)\n" % (size - 2 * half, d / name)).encode() + f.read(half)
        except Exception:
            size, raw = 0, b""
        txt = raw.decode("utf-8", errors="replace")
        parts.append("%s (%d bytes on disk):\n%s" % (name, size, txt))
    return "\n".join(parts)
def _sjob_status_line(m):
    st = m.get("_st") or "unknown"
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m.get("started") or 0))
    if st == "running":
        tail = "running (pid %s)" % m.get("pid")
    else:
        tail = "finished, exit_code=%s%s" % (
            m.get("exit"), (" - " + m["note"]) if m.get("note") else "")
    return "job %s | %s | %r | started %s | %s" % (
        m["id"], m.get("username") or "-", (m.get("cmd") or "")[:70], when, tail)
def _sjob_get(args, username, wait_ms=None):
    if not username:
        return "Error: no user context for this job tool."
    if _is_share_principal(username):
        return "Error: shell jobs are not available on share clones."
    jid = str(args.get("job_id") or "").strip()
    if not _sjob_id_ok(jid):
        return "Error: job_id must be the 24-hex-char id from execute_shell(background=true)."
    m = _sjob_load(jid)
    if m is None or (m.get("username") or "-") != username:
        return "Error: job %s not found (or not yours)." % jid
    budget = 0
    if wait_ms is not None:
        budget = _p1i_bint(args.get("timeout_ms"), 1, 295000, 30000)
        deadline = time.time() + budget / 1000.0
        while True:
            m = _sjob_refresh(m)
            if m.get("ended") is not None or time.time() >= deadline:
                break
            time.sleep(0.5)
    else:
        m = _sjob_refresh(m)
    timed = m.get("ended") is None
    head = _sjob_status_line(m)
    if timed:
        head += "\n(still running%s - call wait_for_job to wait for it; the job keeps running)" % (" after %dms" % budget if budget else "")
    return head + "\n" + _sjob_output_block(m)
def _tool_list_shell_jobs(args: dict, username=None) -> str:
    if not username:
        return "Error: no user context for list_shell_jobs."
    if _is_share_principal(username):
        return "Error: shell jobs are not available on share clones."
    _sjob_sweep()
    rows = []
    try:
        if SHELL_JOB_DIR.is_dir():
            for d in sorted(SHELL_JOB_DIR.iterdir()):
                if not _sjob_id_ok(d.name):
                    continue
                m = _sjob_load(d.name)
                if m is None or (m.get("username") or "-") != username:
                    continue
                m = _sjob_refresh(m)
                rows.append((float(m.get("started") or 0), _sjob_status_line(m)))
    except Exception as e:
        return "Error: could not list jobs: %.200s" % str(e)
    rows.sort(key=lambda t: -t[0])
    if not rows:
        return "No shell jobs for %s. Start one with execute_shell(background=true)." % username
    shown = rows[:50]
    out = ["Shell jobs: %d (showing %d, newest first):" % (len(rows), len(shown))]
    out += [ln for _, ln in shown]
    return "\n".join(out)
def _tool_get_shell_job(args: dict, username=None) -> str:
    return _sjob_get(args, username, wait_ms=None)
def _tool_wait_for_job(args: dict, username=None) -> str:
    return _sjob_get(args, username, wait_ms=True)
def _tool_stop_shell_job(args: dict, username=None) -> str:
    if not username:
        return "Error: no user context for stop_shell_job."
    if _is_share_principal(username):
        return "Error: shell jobs are not available on share clones."
    jid = str(args.get("job_id") or "").strip()
    if not _sjob_id_ok(jid):
        return "Error: job_id must be the 24-hex-char id from execute_shell(background=true)."
    m = _sjob_load(jid)
    if m is None or (m.get("username") or "-") != username:
        return "Error: job %s not found (or not yours)." % jid
    m = _sjob_refresh(m)
    if m.get("ended") is not None:
        return "Job %s already finished (exit_code=%s) - nothing to stop." % (jid, m.get("exit"))
    try:
        os.killpg(int(m["pid"]), signal.SIGTERM)
    except (ProcessLookupError, PermissionError, OSError):
        pass
    for _i52 in range(20):
        if not _sjob_pid_alive(m["pid"], m.get("pstart")) or _sjob_is_zombie(m["pid"]):
            break
        time.sleep(0.1)
    if _sjob_pid_alive(m["pid"], m.get("pstart")) and not _sjob_is_zombie(m["pid"]):
        try:
            os.killpg(int(m["pid"]), signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            pass
    m["ended"] = time.time()
    m["exit"] = None
    m["note"] = "stopped by user (SIGTERM->SIGKILL to process group)"
    try:
        _p52, _st52 = os.waitpid(int(m["pid"]), os.WNOHANG)
        if _p52:
            try:
                m["exit"] = os.waitstatus_to_exitcode(_st52)
                m["note"] = "stopped by user (signal to process group; exit recorded)"
            except (AttributeError, ValueError):
                pass
    except (ChildProcessError, OSError):
        pass
    _sjob_save(m)
    _sj_ledger("job.stop", username or "-",
               {"exit": m.get("exit"), "note": m.get("note", "")}, jid,
               mark={"verified": True, "artifact": "job-stopped:signal",
                     "verifier": "stop_shell_job"})
    return "Job %s stopped (process group signalled)." % jid
