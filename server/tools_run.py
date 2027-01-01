# Running a tool. A part of NOIR: noir.py says how the parts belong together.

def _execute_tool_impl(name: str, args: dict, username=None, conv_id=None, files_sink=None) -> str:
    """Execute a tool and return the result as a string."""
    # The honesty page promises tool ARGUMENTS are never logged -
    # this used to log 200 chars of them. Now: name + arg key-names only
    # (the schema is static; the values are the user's business).
    log.info("Tool call: %s(%s)", name,
             ",".join(sorted(args))[:120] if isinstance(args, dict) else "?")
    try:
        if name == SHARE_ASK_NAME:
            # A letter to the approval inbox, never a grant. Non-share
            # principals never see this name offered; say so plainly here too.
            if not _is_share_principal(username):
                return "this tool only exists inside share clones"
            return _share_ask_execute(username, args)
        if name == "execute_shell":
            return _tool_shell(args, username)
        elif name == "sandbox_run":
            return _tool_sandbox(args, username)
        elif name == "list_shell_jobs":
            return _tool_list_shell_jobs(args, username)
        elif name == "get_shell_job":
            return _tool_get_shell_job(args, username)
        elif name == "wait_for_job":
            return _tool_wait_for_job(args, username)
        elif name == "stop_shell_job":
            return _tool_stop_shell_job(args, username)
        elif name == "read_file":
            return _tool_read_file(args, _result_max(username, conv_id) - 200)
        elif name == "write_file":
            return _tool_write_file(args)
        elif name == "edit_file":
            return _tool_edit_file(args)
        elif name == "glob_files":
            return _tool_glob(args)
        elif name == "grep_files":
            return _tool_grep(args)
        elif name == "web_search":
            return _tool_web_search(args, username)
        elif name == "web_fetch":
            return _tool_web_fetch(args, username)
        elif name == "memory":
            # conv_id rides so share clones derive their visit layer.
            return _tool_memory(args, username, conv_id=conv_id)
        elif name == "recall":
            return _tool_recall(args, username, conv_id=conv_id)
        elif name == "look_back":
            return _tool_look_back(args, username, conv_id=conv_id)
        elif name == "profile":
            return _tool_profile(args, username)
        elif name == "list_conversations":
            return _tool_list_conversations(args, username, conv_id)
        elif name == "read_conversation":
            return _tool_read_conversation(args, username)
        elif name in _cx_tool_names(username):
            return _cx_execute(name, args, username)
        elif name in ("vault_list", "ssh_run", "run_with_secret"):
            # ssh_run and run_with_secret ride the owner-approval
            # gate (execute_cred_tool itself is UNCHANGED - CLI and internal
            # callers keep the raw path).
            return execute_cred_tool_gated(name, args, username)
        elif name in ("ocr_image", "transcribe_audio"):
            return execute_f14_tool(name, args, username)
        elif name == "send_file":
            return execute_f15_tool(name, args, username, conv_id=conv_id, files_sink=files_sink)
        elif name in ("generate_image", "generate_speech"):
            return execute_f17_tool(name, args, username, conv_id=conv_id, files_sink=files_sink)
        elif name in ("create_task", "list_tasks", "delete_task"):
            # Agent-facing task tools (same as in the app). Every
            # fence lives in the cores/gate — the same rules the REST API has
            # always used. Unknown principals fail closed inside.
            return _u46_task_tool(name, args, username)
        elif name in ("list_skill_files", "read_skill_file", "create_skill_file",
                      "edit_skill_file", "delete_skill_file"):
            # Agent-facing skill-file tools (same as in the app).
            # The fences are the cores'; REST stayed byte-equivalent
            # (parity suite proves it). Unknown principals fail closed inside.
            return _u47_skill_tool(name, args, username)
        elif name in ("start_loop", "stop_loop", "list_loops"):
            # Agent-facing loop tools (same as in the app). Every
            # fence lives in the cores - the same ones the REST API has
            # always used. Unknown principals fail closed inside.
            return _u45_loop_tool(name, args, username, conv_id)
        elif name == "long_task":
            return _long_tool(args, username, conv_id)
        elif name == "read_more":
            return _tool_read_more(args, username, conv_id)
        elif name == "mcp_search_tools":
            return _tool_mcp_search(args, username)
        elif name.startswith("mcp__"):
            # MCP call. Every failure inside returns a clean
            # string - the turn survives a dead or rude server.
            return _mcp_execute(name, args, username,
                        conv_id=conv_id, files_sink=files_sink)
        else:
            return f"Error: unknown tool '{name}'"
    except Exception as e:
        log.error("Tool %s failed: %s", name, e)
        return f"Error: {e}"

def _tool_shell(args: dict, username=None) -> str:
    import subprocess
    cmd = args["command"]
    wd = str(args.get("workdir") or "").strip() or None
    if wd and not os.path.isdir(wd):
        return "Error: workdir %r does not exist." % wd[:200]
    bg = str(args.get("background") or "").strip().lower() in ("1", "true", "yes", "on")
    if bg:
        return _sjob_start(cmd, wd, username)
    timeout = _p1i_bint(args.get("timeout"), 1, 120, 30)
    try:
        _rc, _so, _se = _shell_run_bounded(cmd, timeout, cwd=wd)
    except subprocess.TimeoutExpired:
        return ("Error: command timed out after %d s - its whole process group was killed. "
                "For long-running work start it with background=true." % timeout)
    return _shell_said(_rc, _so, _se)

TOOL_OUT_MAX = 1_000_000       # characters of one output; how much of it goes into the chat is decided later, see _fit
def _shell_said(code, out, err):
    return "exit_code: %s\nstdout: %s\nstderr: %s" % (code, _fit(out or "", TOOL_OUT_MAX, more=False), _fit(err or "", TOOL_OUT_MAX, more=False))

def _shell_run_bounded(cmd, timeout, cwd=None, env=None):
    """A foreground shell command whose timeout is REAL.
    subprocess.run(shell=True, timeout=N) kills only the /bin/sh it started.
    Whatever sh had forked (`sleep 600; echo x`, a pipeline, a build) was
    left running with nobody watching it - measured on 3.13: the call came
    back at the timeout as a raw TimeoutExpired while the child ran on,
    orphaned (a model that retries a slow command stacks one runaway per
    try; on older Pythons the same shape instead blocked until the child
    exited). The command now runs in its own session and a timeout kills the
    whole process GROUP. stdin is /dev/null (a command that reads stdin gets
    EOF instead of the daemon's own stdin) and undecodable output bytes are
    replaced instead of raising.
    Returns (returncode, stdout, stderr); raises subprocess.TimeoutExpired."""
    import subprocess
    p = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace",
                         cwd=cwd, env=env, start_new_session=True)
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(p.pid, signal.SIGKILL)   # p is the session/group leader
        except (ProcessLookupError, PermissionError, OSError):
            try:
                p.kill()
            except Exception:
                pass
        try:
            p.communicate(timeout=5)   # reap; pipes are closed now
        except Exception:
            pass
        raise
    return p.returncode, out, err

def _file_missing(p):
    try:
        near = difflib.get_close_matches(p.name, [x.name for x in p.parent.iterdir()], 3, 0.6) if p.parent.is_dir() else None
    except OSError:
        near = []
    if near is None:
        return "Error: %s not found, and the directory %s does not exist either." % (p, p.parent)
    return "Error: %s not found." % p + (" In that directory there is: %s." % ", ".join(near) if near else "")


def _read_lines(p, start, count, most):
    """Lines of a file, without reading all of it into memory. The numbers are only in the header, so the text can be used for edit_file."""
    out, size, number, more = [], 0, 0, False
    with open(p, "r", encoding="utf-8", errors="replace", newline="") as f:
        for number, line in enumerate(f, 1):
            if number < start:
                continue
            if len(out) >= count or size + len(line) > most and out:
                more = True
                break
            out.append(line[:most])
            size += len(line)
    if not out:
        return "(the file has %d lines)" % number
    end = start + len(out) - 1
    return "(lines %d-%d%s)\n%s" % (start, end, ", more follow - go on with start_line=%d" % (end + 1) if more else ", the end", "".join(out))


def _edit_missed(path, content, old):
    """Why a text was not found, with what stands there instead."""
    lines, wanted = content.split("\n"), old.strip("\n").split("\n")
    plain, target = [" ".join(l.split()) for l in lines], [" ".join(l.split()) for l in wanted]
    if not any(target) or len(lines) > 50000:
        return "Error: old_string not found in %s" % path
    at = [n for n in range(len(plain) - len(target) + 1) if plain[n:n + len(target)] == target]
    if at:
        return "Error: old_string not found in %s, but lines %d-%d differ only in spaces or tabs. Exactly there:\n%s" % (
            path, at[0] + 1, at[0] + len(target), "\n".join(lines[at[0]:at[0] + len(target)])[:4000])
    first = next(t for t in target if t)
    near = difflib.get_close_matches(first, plain, 1, 0.6) if len(lines) <= 5000 else []
    if not near:
        return "Error: old_string not found in %s, nor anything like its first line. Read the file again." % path
    n = plain.index(near[0])
    return "Error: old_string not found in %s. The nearest place is line %d:\n%s" % (path, n + 1, "\n".join(lines[max(0, n - 1):n + len(target) + 1])[:4000])


def _tool_read_file(args: dict, most=48000) -> str:
    path = args["path"]
    offset = _p1i_bint(args.get("offset"), 0, 10 ** 12, 0)
    limit = min(_p1i_bint(args.get("limit"), 1, 1048576, 1048576), most)   # (negative limit used to slice [0:-N])
    p = Path(path)
    if not p.exists():
        return _file_missing(p)
    if p.is_dir():
        return "Error: %s is a directory. It has: %s" % (path, ", ".join(sorted(x.name + "/" * x.is_dir() for x in p.iterdir())[:60]) or "nothing")
    if args.get("start_line") is not None or args.get("lines") is not None:
        return _read_lines(p, _p1i_bint(args.get("start_line"), 1, 10 ** 9, 1), _p1i_bint(args.get("lines"), 1, 100000, 100000), limit)
    # Byte-true read + honest envelope (Agora boundedFileReadJson
    # parity: returned bytes/total/truncated). Text mode read(limit) returned
    # limit CHARACTERS while the schema promises bytes, and arbitrary seek
    # cookies were semi-undefined; binary makes the docs AND the model honest.
    # A codepoint cut at the slice edge decodes via errors="replace" - the
    # Pythonic twin of Agora's surrogate-safe binary search.
    total = p.stat().st_size
    with open(p, "rb") as f:
        f.seek(offset)
        raw = f.read(limit)
    content = raw.decode("utf-8", "replace")
    _hdr = "(%d bytes, offset %d, of %d total" % (len(raw), offset, total)
    if offset + len(raw) < total:
        _hdr += ", TRUNCATED - call again with offset=%d for more" % (offset + len(raw))
    _hdr += ")"
    return _hdr + "\n" + content

def _tool_write_file(args: dict) -> str:
    path = args["path"]
    content = args["content"]
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    return f"Written {len(content)} bytes to {path}"

def _tool_edit_file(args: dict) -> str:
    path = args["path"]
    old = args["old_string"]
    new = args["new_string"]
    p = Path(path)
    if not p.exists():
        return _file_missing(p)
    if not old:
        return "Error: old_string is empty. Give the exact text to replace, or use write_file for a new file."
    with open(p, encoding="utf-8", newline="") as f:      # the line ends stay as they are
        content = f.read()
    if "\r\n" in content and old not in content:
        old, new = (re.sub(r"\r?\n", "\r\n", t) for t in (old, new))
    if old not in content:
        return _edit_missed(path, content, old)
    if old == new:
        return "Error: old_string and new_string are the same, so nothing was changed."
    others = content.count(old) - 1
    _ra52 = str(args.get("replace_all") or "").strip().lower() in ("1", "true", "yes", "on")
    hits = content.count(old) if _ra52 else 1
    content = content.replace(old, new, hits)
    with open(p, "w", encoding="utf-8", newline="") as f:
        f.write(content)
    if hits == 1:
        return f"Edited {path} (replaced {len(old)} chars with {len(new)} chars)" + (
            f". {others} more place(s) with the same text were not changed; replace_all=true changes all." if others and not _ra52 else "")
    return f"Edited {path} (replaced {hits} occurrence(s), {len(old)} chars with {len(new)} chars each)"

def _tool_glob(args: dict) -> str:
    import glob as globmod
    pattern = args["pattern"]
    base = args.get("path", str(BASE))
    # Depth parity (1 = base only, N = exactly N levels down, 0/absent =
    # unlimited = the old production pattern verbatim). NEVER stack "**"
    # segments: "/**/**/x" expands pathologically and hung this box during
    # the unit run. Plain "*" components per level; one recursive
    # pattern only for the unlimited case.
    _d52 = _p1i_bint(args.get("depth"), 0, 64, 0)
    if _d52 == 0:
        _full52 = os.path.join(base, "**", pattern)     # production verbatim
    elif _d52 == 1:
        _full52 = os.path.join(base, pattern)
    else:
        _full52 = os.path.join(base, *(["*"] * (_d52 - 1)), pattern)
    matches = sorted(globmod.glob(_full52, recursive=True))[:201]
    _tr52 = len(matches) > 200
    matches = matches[:200]
    if not matches:
        return "No matches found."
    out = "\n".join(matches)
    if _tr52:
        out += "\n(truncated at 200 matches - narrow the pattern, set path, or lower depth)"
    return out

def _tool_grep(args: dict) -> str:
    import subprocess
    pattern = args["pattern"]
    path = args.get("path", str(BASE))
    # Argv list, NO SHELL, ever. json.dumps escaped
    # quotes and backslashes but never $ or backticks - grep_files silently
    # re-granted command execution even after the owner DISABLED the shell
    # tool. The tool-toggle boundary depends on this staying a list. And
    # "head -100" now happens in Python, because a pipe means sh.
    _inc52 = "*"
    _g52 = str(args.get("glob") or "").strip()
    if _g52 and len(_g52) <= 200:
        _inc52 = _g52
    r = subprocess.run(
        ["grep", "-rnI", "--exclude-dir=.git", "--include=" + _inc52, "-E", "-e", str(pattern), "--", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
    )
    _l52 = r.stdout.splitlines()
    # One line of a packed file can be longer than everything else together.
    out = "\n".join(l if len(l) <= 400 else l[:400] + " [...]" for l in _l52[:100])
    if not out:
        return "Error: " + r.stderr.strip()[:300] if r.returncode > 1 and r.stderr.strip() else "No matches found."
    if len(_l52) > 100:
        out += "\n(truncated at 100 matching lines - narrow the pattern, path, or glob)"
    return out
