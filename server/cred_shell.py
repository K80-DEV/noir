# Commands that use a secret. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# F12.5 Credential shell - "full featured" per K80 ruling 2026-09-22.
# Vault-held credentials become USABLE by commands without ever becoming
# visible:
#   ssh_run           - run a command on a host using an ssh key sealed in the
#                       vault. The key is written to a 0600 file on tmpfs
#                       (/dev/shm), handed to ssh -i, and unconditionally
#                       removed. The key never appears in argv, output, or logs.
#   run_with_secret   - run a shell command with vault entries exported as
#                       environment variables for that one child process
#                       (curl -H "Authorization: Bearer $TOKEN_A" style).
#                       Leak guard: if the command prints the secret, the
#                       whole result is refused (sans trace).
#   vault_list        - names/types/sizes only. There is deliberately NO
#                       vault_get tool: values flow vault -> child process,
#                       never vault -> model -> chat.
# The existing _tool_shell is untouched (sacred, working). These tools are
# additive and inherit the owner/admin tier gate (user-tier allowlist excludes
# them automatically). ssh argv is built as a list (no shell=True) and
# host/user are regex-locked so no option injection via "-oProxyCommand=...".
# ---------------------------------------------------------------------------
import subprocess as _cs_sp
import tempfile as _cs_tf
import shutil as _cs_sh
CS_TIMEOUT_MAX = 300
CS_OUT_CAP = 50000
CS_ERR_CAP = 10000
CS_SECRET_MAX = 4              # secrets per run_with_secret call
_CS_HOST_RE = r"[A-Za-z0-9._-]{1,253}"
_CS_ENV_RE = r"[A-Z][A-Z0-9_]{0,31}"

def _cs_tmpdir():
    try:
        return _cs_tf.mkdtemp(prefix="cairn-cs-", dir="/dev/shm")
    except Exception:
        return _cs_tf.mkdtemp(prefix="cairn-cs-")

def _cs_render(r):
    out = (r.stdout or "")[:CS_OUT_CAP] if isinstance(r.stdout, str) else ""
    err = (r.stderr or "")[:CS_ERR_CAP] if isinstance(r.stderr, str) else ""
    return "exit_code: %s\nstdout: %s\nstderr: %s" % (r.returncode, out, err)

# Logins that NOIR itself uses. No tool can use or list them.
_VAULT_OWN = ("vaultwarden-login", "backup-nextcloud")

def vault_list(username):
    """Names/types/sizes of this user's vault entries. Values never leave."""
    with sqlite3.connect(DB_PATH) as db:
        rows = db.execute("SELECT name, vtype, bytes, updated FROM vault"
                          " WHERE username=? ORDER BY name", (username,)).fetchall()
    rows = [row for row in rows if row[0] not in _VAULT_OWN]
    more = _vw_lines(username)
    if not rows:
        return "\n".join(["Vault is empty for this user."] + more)
    lines = ["Vault entries for %s (names only - values are never listable):" % username]
    for name, vtype, nbytes, updated in rows:
        lines.append("  %r [%s] %s bytes, updated %s"
                     % (name, vtype, nbytes, time.strftime("%Y-%m-%d %H:%M", time.localtime(updated))))
    return "\n".join(lines + more)

def _cs_secret(username, name, use):
    """vault_use for a name that the AI gave: an entry here, or "vaultwarden:NAME"."""
    if name.startswith("vaultwarden:"):
        return _vw_use(username, name[12:], use)
    if name in _VAULT_OWN:
        raise RuntimeError("this entry is only for NOIR itself")
    return vault_use(username, name, use)

def _ssh_run(username, args):
    args = args or {}
    host = str(args.get("host") or "").strip()
    command = str(args.get("command") or "").strip()
    key_name = str(args.get("key_name") or "").strip()
    user = str(args.get("user") or "").strip()
    port = args.get("port") or 22
    if not re.fullmatch(_CS_HOST_RE, host) or host.startswith("-"):
        return ("Error: ssh_run needs a plain host (letters/digits/dots/dashes) - got %r"
                % host[:40])
    if not command:
        return "Error: ssh_run needs a command to run on the host"
    if user and (not re.fullmatch(_CS_HOST_RE, user) or user.startswith("-")):
        return "Error: ssh_run user looks invalid (letters/digits/dots/dashes only, no leading dash)"
    try:
        port = int(port)
        if not (1 <= port <= 65535):
            raise ValueError
    except (TypeError, ValueError):
        return "Error: ssh_run port must be 1-65535"
    if not key_name:
        return ("Error: ssh_run needs key_name - the vault entry holding the private key"
                " (see vault_list; seal keys with the NOIR vault tooling, never in chat)")
    timeout = _p1i_bint(args.get("timeout"), 5, CS_TIMEOUT_MAX, 60)  # P1-I/B02
    dest = (user + "@") if user else ""
    dest += host
    def use(key_text):
        tmp = _cs_tmpdir()
        try:
            kf = os.path.join(tmp, "id")
            fd = os.open(kf, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as fh:
                fh.write(key_text if key_text.endswith("\n") else key_text + "\n")
            argv = ["ssh", "-i", kf,
                    "-o", "BatchMode=yes",
                    "-o", "StrictHostKeyChecking=accept-new",
                    "-o", "ConnectTimeout=15",
                    "-p", str(port), "--", dest, command]  # R11-C2: -- fences the destination
            try:
                r = _cs_sp.run(argv, capture_output=True, text=True, timeout=timeout,
                               stdin=_cs_sp.DEVNULL)
            except FileNotFoundError:
                return "Error: ssh_run needs the ssh binary on PATH and this host has none"
            except _cs_sp.TimeoutExpired:
                return "Error: ssh_run timed out after %d s" % timeout
            return _cs_render(r)
        finally:
            _cs_sh.rmtree(tmp, ignore_errors=True)
    try:
        return _cs_secret(username, key_name, use)
    except RuntimeError as e:
        return "Error: %s" % e

def _run_with_secret(username, args):
    args = args or {}
    command = str(args.get("command") or "").strip()
    if not command:
        return "Error: run_with_secret needs a command (it runs with the same privileges as shell)"
    wants = args.get("secrets")
    if wants is None and args.get("secret_name"):
        wants = [{"vault": args.get("secret_name"), "env": args.get("env_var") or "SECRET"}]
    wants = wants or []
    if not isinstance(wants, list) or len(wants) > CS_SECRET_MAX:
        return "Error: run_with_secret takes at most %d secrets" % CS_SECRET_MAX
    resolved = []
    for w in wants:
        if not isinstance(w, dict):
            return "Error: each secrets entry must be {vault, env}"
        vname = str(w.get("vault") or "").strip()
        env = str(w.get("env") or ("SECRET" if len(resolved) == 0 else "SECRET_%d" % (len(resolved) + 1))).strip()
        if not vname:
            return "Error: each secrets entry needs a vault entry name"
        if not re.fullmatch(_CS_ENV_RE, env):
            return "Error: env var name must be [A-Z][A-Z0-9_] - got %r" % env[:40]
        resolved.append((vname, env))
    # P1-I/S01b: a command must reference secrets by ENV VAR, never carry the
    # value (or a cheap transposition of it) inside its own text. Screening
    # happens per secret INSIDE run_chain below - same vault_use discipline.
    timeout = _p1i_bint(args.get("timeout"), 5, CS_TIMEOUT_MAX, 60)  # P1-I/B02
    def run_chain(i, env):
        if i < len(resolved):
            vname, var = resolved[i]
            def got(secret):
                # P1-I/S01b: refuse BEFORE executing anything if the command
                # text carries this secret's bytes in any cheap encoding.
                if _p1i_cmd_says_secret(command, secret):
                    return ("Error: command text embeds the secret value for "
                            + vname + " (or an encoded form of it). Reference "
                            "secrets by their env var ($" + var + "), never inline.")
                env2 = dict(env)
                env2[var] = secret
                return run_chain(i + 1, env2)
            return _cs_secret(username, vname, got)
        full_env = dict(os.environ)
        full_env.update(env)
        try:
            # AUDIT/F11: same real-timeout runner as execute_shell (the old
            # run() killed only the shell: the command's children ran on past
            # the timeout with the secret still in their environment).
            _rc, _so, _se = _shell_run_bounded(command, timeout, env=full_env)
        except _cs_sp.TimeoutExpired:
            return "Error: run_with_secret timed out after %d s" % timeout
        return "exit_code: %s\nstdout: %s\nstderr: %s" % (_rc, (_so or "")[:CS_OUT_CAP], (_se or "")[:CS_ERR_CAP])
    try:
        return run_chain(0, {})
    except RuntimeError as e:
        return "Error: %s" % e

CRED_ARGS_ALLOWED = {
    "ssh_run": frozenset(("host", "user", "port", "key_name", "command", "timeout")),
    "run_with_secret": frozenset(("command", "secrets", "secret_name", "env_var", "timeout")),
}
CRED_PREVIEW_MAX = 2600   # T-A2 (0.6w): the owner must see EVERY byte they approve
def _p1i_cred_canon(name, clean):
    """T-A2 (0.6w, R9 A2 / V-report V02): freeze ONE canonical argument
    object BEFORE the record exists. Rejects keys no executor reads, mirrors
    _run_with_secret's legacy secret_name/env_var branch into secrets[], and
    pre-validates shapes the executor validates - so the frozen JSON the
    owner reads IS the argument set that runs. Returns error text or None.
    Mirrors verified line-by-line against _run_with_secret / _ssh_run."""
    allowed = CRED_ARGS_ALLOWED.get(name)
    if allowed is None:
        return "Error: no argument canon for tool %r" % name
    unknown = sorted(k for k in clean if k not in allowed)
    if unknown:
        return ("Error: unknown argument key(s) " + ", ".join(repr(str(k))[:40] for k in unknown)
                + " for " + name + " (allowed: " + ", ".join(sorted(allowed)) + ")")
    if name == "run_with_secret":
        if clean.get("secrets") is None and clean.get("secret_name"):
            _ev = clean.get("env_var") or "SECRET"
            if not re.fullmatch(_CS_ENV_RE, str(_ev)):
                return "Error: env_var name must be [A-Z][A-Z0-9_] - got %r" % (str(_ev)[:40],)
            clean["secrets"] = [{"vault": clean.get("secret_name"), "env": _ev}]
        for k in ("secret_name", "env_var"):
            clean.pop(k, None)
        if not str(clean.get("command") or "").strip():
            return "Error: run_with_secret needs a command (it runs with the same privileges as shell)"
        wants = clean.get("secrets")
        if wants is None:
            wants = []
        if not isinstance(wants, list) or len(wants) > CS_SECRET_MAX:
            return "Error: run_with_secret takes at most %d secrets" % CS_SECRET_MAX
        for w in wants:
            if not isinstance(w, dict):
                return "Error: each secrets entry must be {vault, env}"
            if not str(w.get("vault") or "").strip():
                return "Error: each secrets entry needs a vault entry name"
            _we = str(w.get("env") or "SECRET")
            if not re.fullmatch(_CS_ENV_RE, _we):
                return "Error: env var name must be [A-Z][A-Z0-9_] - got %r" % (_we[:40],)
    else:  # ssh_run
        if not str(clean.get("host") or "").strip():
            return "Error: ssh_run needs a plain host"
        if not str(clean.get("command") or "").strip():
            return "Error: ssh_run needs a command to run on the host"
        if not str(clean.get("key_name") or "").strip():
            return "Error: ssh_run needs key_name - the vault entry holding the private key"
        try:
            int(clean.get("port") or 22)
        except (TypeError, ValueError):
            return "Error: ssh_run port must be 1-65535"
    tv = clean.get("timeout")
    if tv is not None:
        try:
            n = int(str(tv).strip())
        except (TypeError, ValueError):
            return "Error: timeout must be an integer number of seconds"
        if not (5 <= n <= CS_TIMEOUT_MAX):
            return "Error: timeout must be 5-%d seconds" % CS_TIMEOUT_MAX
    return None
def execute_cred_tool(name, args, username):
    if username is None:
        return "Error: no user context for credential call"
    if name == "vault_list":
        return vault_list(username)
    if name == "ssh_run":
        return _ssh_run(username, args)
    if name == "run_with_secret":
        return _run_with_secret(username, args)
    return "Error: unknown credential-shell tool %r" % name
# CREDSHELL-END
