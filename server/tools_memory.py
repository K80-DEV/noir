# Memory and looking through old chats. A part of NOIR: noir.py says how the parts belong together.

# ───: memory tool (the agent's own memory files) ───────────────────────
# Files are PER PRINCIPAL (identity/memory/<username>/*.md) and reach
# the prompt via system_prompt_for(username). This tool is how the agent keeps
# them current. Writes are locked, capped,
# and reloaded so the next request sees them.
# The owner: 32KB is a WARNING threshold, not a wall - the
# house pattern: warn with the consequence (the file ships in
# the system prompt on EVERY request and eats the context budget). The
# 256KB per-file ceiling is the structural OOM guard, same class as the
# editor's 8MB.
MEMORY_FILE_WARN = 32768   # 32KB - warn with the consequence
MEMORY_FILE_CAP = 262144   # 256KB per-file structural ceiling (reject)
# Per-principal TOTAL ceiling across all of a principal's .md
# files. Without it any resident (memory is a user-tier tool) can fill the
# disk and inflate every future prompt without bound. 8 MB is already far
# past any sane memory set; the whole set ships in the system prompt.
MEMORY_TOTAL_CAP = 8 * 1024 * 1024
def _store_total_bytes(d, exclude=None):
    """Summed bytes of *.md directly in directory d (one principal's store),
    optionally excluding one filename (the file being replaced)."""
    total = 0
    try:
        for f in d.glob("*.md"):
            if exclude is not None and f.name == exclude:
                continue
            try:
                total += f.stat().st_size
            except OSError:
                pass
    except OSError:
        pass
    return total
_MEMORY_LOCK = Lock()

def _memory_file_path(name, username=None):
    """(file name, principal) -> a path inside THAT principal's
    namespace, or None if unsafe. Basename only, .md required, no dotfiles,
    no path separators, sane length - and the namespace comes from the
    authenticated principal (or a re-validated import string), NEVER from
    the request text. No path in, no path out."""
    if not name or len(name) > 100 or name != name.strip():
        return None
    if name.startswith(".") or "/" in name or name in (".", ".."):
        return None
    if not name.endswith(".md"):
        return None
    d = _user_memory_dir(username)
    if d is None:
        return None
    return d / name

def _memory_warn(size):
    """The consequence line for files over the soft threshold."""
    if size <= MEMORY_FILE_WARN:
        return ""
    return (" NOTE: this file is now %d bytes (~%d est. tokens). Memory files "
            "ship in the system prompt on EVERY request and count against "
            "the context window - large files leave less room for the "
            "conversation and push older history into compaction sooner. "
            "Keep it signal, not transcript." % (size, size // 4))

# (Agora MemoryManager parity): per-directory description sidecar, same
# file name Agora uses (memory_meta.json, sits beside the .md files). It NEVER
# rides the system prompt - every projection/import/list path globs *.md only,
# so a .json beside the files is invisible to them by construction. Corrupt or
# missing meta reads as {} and the next write starts a clean sidecar. Callers
# hold _MEMORY_LOCK. Descriptions are capped at 512 chars (Agora has no cap;
# they never enter a prompt budget, but a sidecar still shouldn't grow teeth).
DESC_MAX = 512
def _mem_meta_read(d):
    try:
        v = json.loads((d / "memory_meta.json").read_text())
        return {str(k): str(x) for k, x in v.items()} if isinstance(v, dict) else {}
    except Exception:
        return {}
def _write_whole(path, text):
    """Replaces a file at once, for the owner only. If NOIR is stopped in between or the disk is full, what was there stays."""
    path = Path(os.path.realpath(path))
    fd, part = tempfile.mkstemp(dir=path.parent, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(text if isinstance(text, bytes) else text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(part, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(part)
def _mem_meta_write(d, values):
    try:
        _write_whole(d / "memory_meta.json", json.dumps(values, sort_keys=True))
    except Exception as e:
        log.warning("memory meta write failed in %s: %s", d, e)
def _mem_count(hay, needle):
    """Agora's countOccurrences - NON-OVERLAPPING exact matches. Empty
    needle returns 0 by contract (callers must refuse it; an unguarded find
    would loop forever)."""
    if not needle:
        return 0
    n = 0
    start = 0
    while True:
        i = hay.find(needle, start)
        if i < 0:
            return n
        n += 1
        start = i + len(needle)
def _mem_layer_bytes(d, exclude=None):
    """Summed *.md bytes in one active share layer (the append-path
    ceiling loop lifted verbatim, plus exclude for whole-file rewrites)."""
    used = 0
    if d.is_dir():
        for f in d.glob("*.md"):
            if exclude is not None and f.name == exclude:
                continue
            try:
                used += f.stat().st_size
            except Exception:
                pass
    return used
def _tool_memory(args: dict, username=None, conv_id=None) -> str:
    """Execute a memory operation and return the result as a string.

    NOIR ledger wrapper: recorded curation — every memory
    state change lands as a memory.edit row with before/after content-hash
    receipts (sha256[:16]) and, when the caller supplied one, the description
    as evidence. Fail-open. Only ACTUAL state changes are recorded (identical
    before/after = nothing moved = no row). The original implementation is
    untouched below as _tool_memory_impl.
    """
    _action9 = str(args.get("action") or "list").strip().lower()
    _name9 = str(args.get("name") or "").strip()
    _writes9 = {"append", "create", "replace", "prepend", "patch", "rename", "delete"}
    _before9 = None
    if _action9 in _writes9 and _name9:
        try:
            _pp9 = _memory_file_path(_name9, username)
            if _pp9 is not None and _pp9.exists():
                import hashlib as _h9
                _before9 = _h9.sha256(_pp9.read_bytes()).hexdigest()[:16]
        except Exception:
            _before9 = None
    _result9 = _tool_memory_impl(args, username=username, conv_id=conv_id)
    if _action9 not in _writes9 or not _result9 or _result9.startswith("Error"):
        return _result9
    try:
        import hashlib as _h10
        _after_name9 = _name9
        if _action9 == "rename":
            _after_name9 = str(args.get("new_name") or "").strip() or _name9
        _ppA9 = _memory_file_path(_after_name9, username) if _after_name9 else None
        _after9 = None
        _bytesA9 = None
        if _ppA9 is not None and _ppA9.exists():
            _after9 = _h10.sha256(_ppA9.read_bytes()).hexdigest()[:16]
            _bytesA9 = _ppA9.stat().st_size
        if _action9 == "rename":
            _moved9 = _before9 is not None and _after9 is not None and _name9 != _after_name9
        elif _action9 == "create":
            _moved9 = _before9 is None and _after9 is not None
        elif _action9 == "delete":
            _moved9 = _before9 is not None and _after9 is None
        else:
            _moved9 = _before9 != _after9
        if not _moved9:
            return _result9
        _detail9 = {"action": _action9, "name": _name9,
                    "before_sha16": _before9, "after_sha16": _after9,
                    "bytes_after": _bytesA9}
        if _action9 == "rename":
            _detail9["new_name"] = _after_name9
        _desc9 = str(args.get("description") or "").strip()
        if _desc9:
            _detail9["description"] = _desc9[:DESC_MAX]
        import sys as _s10
        _ld10 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger")
        if _ld10 not in _s10.path:
            _s10.path.insert(0, _ld10)
        import ledger as _lg10
        _lg10.record(username or "system", "memory.edit", frm="noir-daemon",
                     to="memory", detail=_detail9, trace=conv_id,
                     mark={"verified": (_after9 is None) if _action9 == "delete" else (_after9 is not None),
                           "artifact": "memory-file-sha16:%s" % (_after9 or "absent"),
                           "verifier": "_tool_memory"})
        # scar: delete originally marked verified=False
        # because after=None; a successful delete read as unverified. Fixed:
        # delete verified <=> absence observed; writes verified <=> receipt exists.
    except Exception:
        pass
    return _result9


def _tool_memory_impl(args: dict, username=None, conv_id=None) -> str:
    """The agent's own memory files, NAMESPACED PER PRINCIPAL.
    list | read | append | create | replace | prepend | patch | rename |
    describe | delete (U50, Agora MemoryToolProvider parity - NOIR keeps its
    proven single-tool dispatch instead of Agora's six definitions; the
    operations are Agora's, the fences are NOIR's). Every action is scoped
    to that principal's
    directory - a resident's the agent can neither read nor write the owner's
    memory, and the owner's the agent cannot reach into a resident's."""
    action = str(args.get("action") or "list").strip().lower()
    name = str(args.get("name") or "").strip()
    # The allow_memory box OFF means a share clone gets NO memory
    # plane at all - not the projection (gated in load_system_prompt), not
    # reads, not writes. Polite in-band decline, not a schema error, so the
    # agent can tell the guest instead of hallucinating a memory.
    # The fence stopped enumerating actions - a share clone with memory
    # OFF gets NO memory plane for ANY action, present or future. Fail-closed
    # by shape, not by list membership.
    if _is_share_principal(username) and not _share_memory_allowed(username):
        return ("Memory is turned off for this share. Chat stays private in "
                "both directions, but nothing is remembered between "
                "conversations here.")
    if _is_share_principal(username):
        # A share clone's memory plane is LAYERED (seed read-only, room
        # while history is ON, one private partition per visit while it is
        # OFF). The gid comes from the conversation's own stamp - never from
        # the request. Fail-closed: no valid write layer, no write.
        return _share_memory_tool(args, action, name, username, conv_id)
    md = _user_memory_dir(username)
    if md is None:
        return "Error: no valid user context for memory."
    if action == "list":
        if md.exists():
            files = sorted(md.glob("*.md"))
            if files:
                _mm50 = _mem_meta_read(md)
                return "\n".join("%s (%d bytes)%s" % (
                    f.name, f.stat().st_size,
                    (" - " + _mm50[f.name]) if _mm50.get(f.name) else "") for f in files)
        return "No memory files yet. Create one with action=append."
    # (Agora read_memory_file parity): names[] multi-read does NOT require
    # a single 'name' (Agora: name optional when names is present) - resolved
    # ahead of the single-name guard. A bad or missing entry is reported in
    # place; the rest still ships.
    if action == "read" and isinstance(args.get("names"), list) \
            and any(str(x).strip() for x in args["names"]):
        _out50 = []
        for _n50 in args["names"]:
            _n50 = str(_n50).strip()
            if not _n50:
                continue
            _pp50 = _memory_file_path(_n50, username)
            if _pp50 is None:
                _out50.append("--- %s ---\nError: invalid memory file name (basename only, must end in .md)" % _n50)
            elif not _pp50.exists():
                _out50.append("--- %s ---\nMemory file not found: %s" % (_n50, _n50))
            else:
                _out50.append("--- %s ---\n%s" % (_n50, _pp50.read_text()))
        return "\n\n".join(_out50)
    p = _memory_file_path(name, username)
    if not p:
        return "Error: invalid memory file name %r (basename only, must end in .md)" % name
    if action == "read":
        if not p.exists():
            return "Memory file not found: %s" % name
        return p.read_text()
    if action == "append":
        content = str(args.get("content") or "")
        if not content.strip():
            return "Error: nothing to append (content is empty)."
        if not content.endswith("\n"):
            content += "\n"
        with _MEMORY_LOCK:
            existing = p.read_text() if p.exists() else ""
            if existing and not existing.endswith("\n"):
                existing += "\n"
            merged = existing + content
            size = len(merged.encode("utf-8"))
            if size > MEMORY_FILE_CAP:
                return ("Error: append refused - %s would be %d bytes and the "
                        "per-file ceiling is %d bytes. Read it, trim what no "
                        "longer matters, and write the result back with "
                        "action=replace (or action=patch to edit in place)."
                        % (name, size, MEMORY_FILE_CAP))
            # Per-principal total ceiling across all memory files.
            if _store_total_bytes(md, exclude=name) + size > MEMORY_TOTAL_CAP:
                return ("Error: append refused - your memory store would top %d "
                        "bytes total. Delete or trim other memory files first "
                        "(use action=list to see them)." % MEMORY_TOTAL_CAP)
            md.mkdir(parents=True, exist_ok=True)
            md.chmod(0o700)
            _write_whole(p, merged)
            reload_identity()
            return ("Appended %d bytes to %s (%d bytes total). It is now part of "
                    "your system prompt.%s" % (len(content), name, size, _memory_warn(size)))
    # (Agora MemoryToolProvider parity): the full edit plane. Agora's
    # agent got create/edit(replace|patch|rename|describe)/delete from day
    # one; NOIR's had APPEND ONLY - the cap-error text told it to "trim what
    # no longer matters" with no way to obey. Same fences as append:
    # _MEMORY_LOCK, per-file cap, per-principal total cap, 0600, mkdir 0700,
    # reload_identity, consequence warning. PATCH REQUIRES A UNIQUE MATCH
    # (Agora's rule; the error reports the count; nothing is written unless
    # exactly one match exists).
    if action == "create":
        content = str(args.get("content") or "")
        size = len(content.encode("utf-8"))
        if size > MEMORY_FILE_CAP:
            return ("Error: create refused - %d bytes over the %d-byte per-file "
                    "ceiling." % (size, MEMORY_FILE_CAP))
        with _MEMORY_LOCK:
            if p.exists():
                return ("Error: create refused - %s already exists (use replace "
                        "to rewrite it or patch to edit it)." % name)
            if _store_total_bytes(md) + size > MEMORY_TOTAL_CAP:
                return ("Error: create refused - your memory store would top %d "
                        "bytes total." % MEMORY_TOTAL_CAP)
            md.mkdir(parents=True, exist_ok=True)
            md.chmod(0o700)
            _write_whole(p, content)
            _d50 = str(args.get("description") or "").strip()[:DESC_MAX]
            if _d50:
                _m50 = _mem_meta_read(md)
                _m50[name] = _d50
                _mem_meta_write(md, _m50)
            reload_identity()
        return ("Created %s (%d bytes). It is now part of your system prompt.%s"
                % (name, size, _memory_warn(size)))
    if action == "replace":
        content = str(args.get("content") or "")
        size = len(content.encode("utf-8"))
        if size > MEMORY_FILE_CAP:
            return ("Error: replace refused - %d bytes over the %d-byte per-file "
                    "ceiling." % (size, MEMORY_FILE_CAP))
        with _MEMORY_LOCK:
            if not p.exists():
                return "Error: replace refused - %s not found (use create for a new file)." % name
            if _store_total_bytes(md, exclude=name) + size > MEMORY_TOTAL_CAP:
                return ("Error: replace refused - your memory store would top %d "
                        "bytes total." % MEMORY_TOTAL_CAP)
            _write_whole(p, content)
            reload_identity()
        return ("Replaced %s (%d bytes). Your system prompt carries the new "
                "version from the next request.%s" % (name, size, _memory_warn(size)))
    if action == "prepend":
        content = str(args.get("content") or "")
        if not content.strip():
            return "Error: nothing to prepend (content is empty)."
        if not content.endswith("\n"):
            content += "\n"
        with _MEMORY_LOCK:
            existing = p.read_text() if p.exists() else ""
            merged = content + existing
            size = len(merged.encode("utf-8"))
            if size > MEMORY_FILE_CAP:
                return ("Error: prepend refused - %s would be %d bytes and the "
                        "per-file ceiling is %d bytes." % (name, size, MEMORY_FILE_CAP))
            if _store_total_bytes(md, exclude=name) + size > MEMORY_TOTAL_CAP:
                return ("Error: prepend refused - your memory store would top %d "
                        "bytes total." % MEMORY_TOTAL_CAP)
            md.mkdir(parents=True, exist_ok=True)
            md.chmod(0o700)
            _write_whole(p, merged)
            reload_identity()
        return ("Prepended %d bytes to %s (%d bytes total). It is now part of "
                "your system prompt.%s" % (len(content), name, size, _memory_warn(size)))
    if action == "patch":
        old50 = str(args.get("old_string") or "")
        new50 = str(args.get("new_string") or "")
        if not old50:
            return "Error: patch requires a non-empty old_string."
        with _MEMORY_LOCK:
            if not p.exists():
                return "Memory file not found: %s" % name
            existing = p.read_text()
            _hits50 = _mem_count(existing, old50)
            if _hits50 != 1:
                if _hits50 == 0:
                    return _edit_missed(name, existing, old50) + "\nThe patch was refused, nothing changed."
                return ("Error: old_string matches %d times in %s; it must be "
                        "unique - patch refused (nothing changed)." % (_hits50, name))
            merged = existing.replace(old50, new50)
            size = len(merged.encode("utf-8"))
            if size > MEMORY_FILE_CAP:
                return ("Error: patch refused - result would be %d bytes, over "
                        "the per-file ceiling." % size)
            _write_whole(p, merged)
            reload_identity()
        return "Patched %s (%d bytes total).%s" % (name, size, _memory_warn(size))
    if action == "rename":
        nn50 = str(args.get("new_name") or "").strip()
        np50 = _memory_file_path(nn50, username)
        if np50 is None:
            return "Error: rename requires a valid new_name (basename only, must end in .md)."
        if nn50 == name:
            return "Error: rename refused - new_name equals the current name."
        with _MEMORY_LOCK:
            if not p.exists():
                return "Memory file not found: %s" % name
            if np50.exists():
                return "Error: rename refused - %s already exists." % nn50
            p.rename(np50)
            _m50 = _mem_meta_read(md)
            if name in _m50:
                _m50[nn50] = _m50.pop(name)
            _mem_meta_write(md, _m50)
            reload_identity()
        return ("Renamed %s to %s. Your system prompt carries it under the new "
                "name from the next request." % (name, nn50))
    if action == "describe":
        _d50 = str(args.get("description") or "").strip()[:DESC_MAX]
        with _MEMORY_LOCK:
            if not p.exists():
                return "Memory file not found: %s" % name
            _m50 = _mem_meta_read(md)
            if _d50:
                _m50[name] = _d50
            else:
                _m50.pop(name, None)
            _mem_meta_write(md, _m50)
        return ("Description set for %s." % name) if _d50 else "Description cleared for %s." % name
    if action == "delete":
        with _MEMORY_LOCK:
            if not p.exists():
                return "Memory file not found: %s" % name
            p.unlink()
            _m50 = _mem_meta_read(md)
            if _m50.pop(name, None) is not None:
                _mem_meta_write(md, _m50)
            reload_identity()
        return "Deleted %s. It is out of your system prompt from the next request." % name
    return "Error: unknown action %r (use list, read, append, create, replace, prepend, patch, rename, describe, or delete)" % action
def _share_memory_tool(args, action, name, username, conv_id):
    """The memory tool for SHARE principals. Layers (see
    _share_mem_read_dirs): seed (the creation-time copy, read-only FOREVER -
    appends file under the visit, they never mutate the seed), room (the
    write layer only while history is ON), visits/<gid> (this conversation's
    private partition while history is OFF). Writes land in ONE layer - the
    active write layer - and fail closed when there is none. Reads see seed
    first, then the active layer; nothing else is reachable from here."""
    gid = _conv_guest_id(conv_id, username)
    wdir = _share_mem_write_dir(username, gid)
    base = _share_mem_dir(username)
    if base is None:
        return "Error: no valid share memory namespace."
    if action == "list":
        lines = []
        for d, lab in _share_mem_read_dirs(username, gid):
            if d.is_dir():
                _mm50 = _mem_meta_read(d)
                for f in sorted(d.glob("*.md")):
                    try:
                        size = f.stat().st_size
                    except Exception:
                        size = 0
                    lines.append("%s%s (%d bytes)%s" % (
                        lab, f.name, size,
                        (" - " + _mm50[f.name]) if _mm50.get(f.name) else ""))
        if lines:
            return "\n".join(lines)
        return "No memory files yet. Create one with action=append."
    def _read_one50(nm):
        # seed first (a copied original wins a name clash), then the layer
        # this conversation actively writes to. No other layer is readable.
        pp = base / nm
        if not pp.is_file() and wdir is not None:
            pp = wdir / nm
        if not pp.is_file():
            return "Memory file not found: %s" % nm
        return pp.read_text()
    # Agora names[] multi-read needs no single 'name' (Agora: name
    # optional when names is present) - resolved ahead of the single-name
    # guard; per-entry shape validation applies. Seed-first per file.
    if action == "read" and isinstance(args.get("names"), list) \
            and any(str(x).strip() for x in args["names"]):
        _out50 = []
        for _n50 in args["names"]:
            _n50 = str(_n50).strip()
            if not _n50:
                continue
            if not _n50 or len(_n50) > 100 or _n50 != _n50.strip() or _n50.startswith(".") \
                    or "/" in _n50 or not _n50.endswith(".md"):
                _out50.append("--- %s ---\nError: invalid memory file name (basename only, must end in .md)" % _n50)
                continue
            _out50.append("--- %s ---\n%s" % (_n50, _read_one50(_n50)))
        return "\n\n".join(_out50)
    if not name or len(name) > 100 or name != name.strip() or name.startswith(".") \
            or "/" in name or not name.endswith(".md"):
        return "Error: invalid memory file name %r (basename only, must end in .md)" % name
    if action == "read":
        return _read_one50(name)
    if action == "append":
        if wdir is None:
            return ("Memory can't be filed right now: this conversation has no "
                    "private visit partition to write under. Facts stay in the "
                    "chat itself.")
        content = str(args.get("content") or "")
        if not content.strip():
            return "Error: nothing to append (content is empty)."
        if not content.endswith("\n"):
            content += "\n"
        with _MEMORY_LOCK:
            p = wdir / name
            existing = p.read_text() if p.exists() else ""
            if existing and not existing.endswith("\n"):
                existing += "\n"
            merged = existing + content
            size = len(merged.encode("utf-8"))
            if size > MEMORY_FILE_CAP:
                return ("Error: append refused - %s would be %d bytes and the "
                        "per-file ceiling is %d bytes. Read it, trim what no "
                        "longer matters, and write the result back with "
                        "action=replace (or action=patch to edit in place)."
                        % (name, size, MEMORY_FILE_CAP))
            # B5 seed immutability: the write layer is room/ or visits/<gid>/
            # NEVER the seed base. A same-name append beside a seed file
            # lands in the active layer; the seed copy keeps its bytes.
            # VISIT_MAX_BYTES bounds the whole active layer in BOTH modes
            # (room mode included - the ceiling is per active layer).
            old = p.stat().st_size if p.is_file() else 0
            used = 0
            if wdir.is_dir():
                for f in wdir.glob("*.md"):
                    try:
                        used += f.stat().st_size
                    except Exception:
                        pass
            if used - old + size > VISIT_MAX_BYTES:
                return ("Error: append refused - this share's active memory "
                        "layer would top %d bytes (the per-visit ceiling). "
                        "Read what you wrote and keep only signal." % VISIT_MAX_BYTES)
            wdir.mkdir(parents=True, exist_ok=True)
            wdir.chmod(0o700)
            _write_whole(p, merged)
            reload_identity()
            return ("Appended %d bytes to %s (%d bytes total). It is now part of "
                    "your system prompt.%s" % (len(content), name, size, _memory_warn(size)))
    # (Agora edit plane, share shape): the writable surface is the ACTIVE
    # LAYER only. The seed stays read-only FOREVER - replace/patch/rename/
    # describe/delete refuse seed-only files; a layer file (even one shadowing
    # a seed name) is fully yours. Fail-closed on no active layer, exactly how
    # append already does it. VISIT_MAX_BYTES + MEMORY_FILE_CAP enforced under
    # _MEMORY_LOCK like append does.
    if action in ("create", "replace", "prepend", "patch", "rename", "describe", "delete"):
        if wdir is None:
            return ("Memory can't be filed right now: this conversation has no "
                    "private visit partition to write under. Facts stay in the "
                    "chat itself.")
        p50 = wdir / name
        if action == "delete":
            if not p50.is_file():
                if (base / name).is_file():
                    return ("Error: %s lives in the seed layer - the seed is "
                            "read-only FOREVER and cannot be deleted from a "
                            "clone." % name)
                return "Memory file not found in your writable layer: %s" % name
            with _MEMORY_LOCK:
                p50.unlink()
                _m50 = _mem_meta_read(wdir)
                if _m50.pop(name, None) is not None:
                    _mem_meta_write(wdir, _m50)
                reload_identity()
            return ("Deleted %s from this clone's active layer. The seed copy "
                    "(if any) keeps its bytes." % name)
        if action == "describe":
            _d50 = str(args.get("description") or "").strip()[:DESC_MAX]
            if not p50.is_file():
                if (base / name).is_file():
                    return ("Error: %s is a seed file - describe applies to files "
                            "in your own writable layer." % name)
                return "Memory file not found in your writable layer: %s" % name
            with _MEMORY_LOCK:
                _m50 = _mem_meta_read(wdir)
                if _d50:
                    _m50[name] = _d50
                else:
                    _m50.pop(name, None)
                _mem_meta_write(wdir, _m50)
            return ("Description set for %s." % name) if _d50 else "Description cleared for %s." % name
        if action == "rename":
            nn50 = str(args.get("new_name") or "").strip()
            if not nn50 or len(nn50) > 100 or nn50 != nn50.strip() or nn50.startswith(".") \
                    or "/" in nn50 or not nn50.endswith(".md"):
                return "Error: rename requires a valid new_name (basename only, must end in .md)"
            if not p50.is_file():
                if (base / name).is_file():
                    return ("Error: %s is a seed file - the seed is read-only "
                            "FOREVER and cannot be renamed from a clone." % name)
                return "Memory file not found in your writable layer: %s" % name
            q50 = wdir / nn50
            if q50.exists():
                return "Error: rename refused - %s already exists in your active layer." % nn50
            with _MEMORY_LOCK:
                p50.rename(q50)
                _m50 = _mem_meta_read(wdir)
                if name in _m50:
                    _m50[nn50] = _m50.pop(name)
                _mem_meta_write(wdir, _m50)
                reload_identity()
            return "Renamed %s to %s within this clone's active layer." % (name, nn50)
        # content-bearing actions: create/replace/prepend/patch share ONE
        # ceiling routine (per-file + per-active-layer).
        if action in ("replace", "prepend", "patch") and not p50.is_file():
            if (base / name).is_file():
                return ("Error: %s is a seed file - read-only FOREVER. append (or "
                        "create) lands a copy in your own writable layer instead." % name)
            return "Memory file not found in your writable layer: %s" % name
        if action == "create" and p50.is_file():
            return ("Error: create refused - %s already exists in your active "
                    "layer (use replace)." % name)
        _ex50 = p50.read_text() if p50.is_file() else ""
        if action in ("create", "replace"):
            merged = str(args.get("content") or "")
        elif action == "prepend":
            c50 = str(args.get("content") or "")
            if not c50.strip():
                return "Error: nothing to prepend (content is empty)."
            if not c50.endswith("\n"):
                c50 += "\n"
            merged = c50 + _ex50
        else:
            old50 = str(args.get("old_string") or "")
            new50 = str(args.get("new_string") or "")
            if not old50:
                return "Error: patch requires a non-empty old_string."
            _hits50 = _mem_count(_ex50, old50)
            if _hits50 != 1:
                if _hits50 == 0:
                    return _edit_missed("your active layer's " + name, _ex50, old50) + "\nThe patch was refused, nothing changed."
                return ("Error: old_string matches %d times in %s; it must be "
                        "unique - patch refused (nothing changed)." % (_hits50, name))
            merged = _ex50.replace(old50, new50)
        size = len(merged.encode("utf-8"))
        if size > MEMORY_FILE_CAP:
            return ("Error: %s refused - %d bytes over the %d-byte per-file "
                    "ceiling." % (action, size, MEMORY_FILE_CAP))
        with _MEMORY_LOCK:
            old = p50.stat().st_size if p50.is_file() else 0
            if _mem_layer_bytes(wdir, exclude=name) + size > VISIT_MAX_BYTES:
                return ("Error: %s refused - this share's active memory layer "
                        "would top %d bytes (the per-visit ceiling). Read what "
                        "you wrote and keep only signal." % (action, VISIT_MAX_BYTES))
            wdir.mkdir(parents=True, exist_ok=True)
            wdir.chmod(0o700)
            _write_whole(p50, merged)
            if action == "create":
                _d50 = str(args.get("description") or "").strip()[:DESC_MAX]
                if _d50:
                    _m50 = _mem_meta_read(wdir)
                    _m50[name] = _d50
                    _mem_meta_write(wdir, _m50)
            reload_identity()
        return ("%s %s (%d bytes) in this clone's active layer. It is part of "
                "your system prompt from the next request.%s"
                % ({"create": "Created", "replace": "Replaced",
                    "prepend": "Prepended", "patch": "Patched"}[action],
                   name, size, _memory_warn(size)))
    return "Error: unknown action %r (use list, read, append, create, replace, prepend, patch, rename, describe, or delete)" % action


# ───: recall tool ──
# Index = external-content FTS5 maintained by triggers (see init_db).
# Scope is server-side: c.user_id must equal the logged-in principal.
# No user parameter in the tool signature, so cross-user recall is
# structurally impossible.
RECALL_DEFAULT_LIMIT = 8
RECALL_MAX_LIMIT = 20
# Agora RagToolProvider parity - browse caps mirror the
# schema (list 1-50 default 20, read 1-100 default 50). The char ceilings
# are NOIR house style (Agora returns raw text; we protect the context
# window): 4000 chars per message, 24000 chars per page.
LISTCONV_DEFAULT_LIMIT = 20
LISTCONV_MAX_LIMIT = 50
READCONV_DEFAULT_LIMIT = 50
READCONV_MAX_LIMIT = 100
READCONV_MSG_CAP = 4000
READCONV_PAGE_CAP = 24000
# semantic conversation search
# Embeddings-backed recall (Agora Conversation Search parity). Vector cache
# lives in msg_vec (normalized float32, one row per message per model). The
# embedding call goes to the provider chosen for it (embed_provider; empty =
# the chat provider) in the OpenAI shape /embeddings, so search by meaning does
# not depend on who answers the chat. A provider without an embeddings
# endpoint just fails, and every failure path falls back to the
# keyword FTS recall below. Keyword stays the default; OFF until a model id
# is set. Nothing here runs unless conv_search=semantic AND embed_model.
EMBED_TOPUP_BATCH = 24        # lazy inline top-up cap per recall call
EMBED_BTN_BATCH = 240         # per-click bulk build cap from the settings card
EMBED_HTTP_CHUNK = 16         # texts per /embeddings request
# Chutes does not serve embeddings at the address of its chat models.
# https://chutes.ai/docs/models/chutes-qwen-qwen3-embedding-8b-tee
EMBED_BASES = {"chutes": "https://chutes-qwen-qwen3-embedding-8b-tee.chutes.ai/v1"}
EMBED_PAUSE = 5               # seconds before the first new try of the index run
def _embed_conf(username):
    m = (get_setting("embed_model", "", username) or "").strip()
    if not m or len(m) > 200:
        return None
    prov = (get_setting("embed_provider", "", username) or "").strip()
    if prov in ("custom", "ollama"):
        # An address of its own, with a key of its own. Neither ever comes from
        # the chat provider or, for a family member, from the owner.
        base = (get_setting("embed_base", "", username) or "").strip().rstrip("/")
        if not base and prov == "ollama":
            base = [p[2] for p in MODEL_PROVIDERS if p[0] == "ollama"][0]
        if not base.startswith(("https://", "http://")):
            return None
        if username != DAEMON_OWNER and _custom_base_blocked(base):
            return None
        return {"base": base, "key": get_setting("model_key_embed", "", username) or "no-key",
                "model": m, "native": False, "username": username, "provider": prov}
    cfg, err = model_config(username, {"provider": prov} if prov in EMBED_PROVIDER_IDS else None)
    if not cfg:
        return None
    return {"base": EMBED_BASES.get(cfg.get("provider"), cfg["base"]), "key": cfg["key"], "model": m,
            "native": bool(cfg.get("native")),
            # The provider door needs to know whose endpoint this is
            # (owner keeps the local door; everyone else gets the public wall).
            "username": cfg.get("username"), "provider": cfg.get("provider")}
EMB_MIN_DIM = 8   # sanity floor: a "vector" smaller than this is a bad response
# Local models that NOIR offers to download into Ollama: name, size, what for.
EMBED_LOCAL = (
    ("embeddinggemma", "622 MB", "small, over 100 languages"),
    ("qwen3-embedding:0.6b", "639 MB", "small, over 100 languages, longer texts"),
    ("bge-m3", "1.2 GB", "many languages, longer texts"),
    ("qwen3-embedding:8b", "4.7 GB", "the best results, wants a graphics card"),
)
_embed_pulls = {}   # username -> {"model", "running", "done", "total", "error"}
def _embed_form(model, text, query=False):
    """Some models want to know what is a question and what is a text. Same forms as in the app."""
    name = model.lower().rsplit("/", 1)[-1]
    if name.startswith("embeddinggemma"):
        return ("task: search result | query: " if query else "title: none | text: ") + text
    if name.startswith("qwen3-embedding") and query:
        return "Instruct: Given a search query, retrieve relevant passages that answer the query\nQuery:" + text
    if name.startswith("nomic-embed-text"):
        return ("search_query: " if query else "search_document: ") + text
    return text
def _embed_ollama(username, base):
    """(conf, None) for the Ollama at this address, or (None, why not)."""
    base = (base or "").strip().rstrip("/") or [p[2] for p in MODEL_PROVIDERS if p[0] == "ollama"][0]
    if len(base) > 2048 or not re.fullmatch(r"https?://[\x21-\x7e]+", base):
        return None, "the address must begin with http:// or https://"
    if username != DAEMON_OWNER and _custom_base_blocked(base):
        return None, "accounts other than the owner use public addresses"
    # The saved key only goes to the address that it was saved for.
    saved = (get_setting("embed_base", "", username) or "").strip().rstrip("/")
    key = get_setting("model_key_embed", "", username) if saved == base else ""
    return {"base": re.sub(r"/v1$", "", base), "key": key or "no-key", "native": False, "username": username, "provider": "ollama"}, None
def _embed_installed(conf):
    req = urllib.request.Request(conf["base"] + "/api/tags", headers=model_headers(conf))
    with _provider_urlopen(conf, req, timeout=10) as resp:
        data = json.loads(_p1h_read(resp, _P1H_PROVIDER_BODY_CAP, "model list").decode("utf-8", "replace"))
    names = [str(m.get("name") or "")[:200] for m in data.get("models") or [] if isinstance(m, dict)]
    return sorted(n[:-7] if n.endswith(":latest") else n for n in names
                  if re.search(r"embed|bge|minilm|arctic|\be5\b|\bgte\b", n, re.I))
def _embed_pull(username, conf, model):
    with _embed_lock:
        if (_embed_pulls.get(username) or {}).get("running"):
            return
        state = _embed_pulls[username] = {"model": model, "running": True, "done": 0, "total": 0, "error": ""}
    def run():
        parts, finished = {}, False
        try:
            req = urllib.request.Request(conf["base"] + "/api/pull", method="POST", headers=model_headers(conf),
                                         data=json.dumps({"model": model, "stream": True}).encode("utf-8"))
            with _provider_urlopen(conf, req, timeout=300) as resp:
                while True:
                    line = resp.readline(65536)
                    if not line:
                        break
                    step = json.loads(line)
                    if step.get("error"):
                        raise ValueError(str(step["error"])[:200])
                    if step.get("digest") and type(step.get("total")) is int:
                        parts[step["digest"]] = (int(step.get("completed") or 0), step["total"])
                        state["done"], state["total"] = (sum(p[i] for p in parts.values()) for i in (0, 1))
                    finished = finished or step.get("status") == "success"
            if not finished:
                raise ValueError("the download stopped early; start it again to go on")
        except Exception as e:
            log.info("%s model download failed: %.140s", username, str(e))
            state["error"] = str(e)[:200] if isinstance(e, ValueError) and not isinstance(e, json.JSONDecodeError) \
                else "Ollama did not finish the download"
        state["running"] = False
    threading.Thread(target=run, name="pull-" + username, daemon=True).start()
def _embed_norm(v):
    import math
    s = 0.0
    for x in v:
        s += x * x
    if s <= 0.0:
        return None
    k = 1.0 / math.sqrt(s)
    return [x * k for x in v]
def _embed_post(conf, texts):
    try:
        return _embed_ask(conf, texts)
    except urllib.error.HTTPError as e:
        # Some servers only take one text at a time.
        if e.code not in (400, 422):
            raise
        out = []
        for t in texts:
            try:
                out += _embed_ask(conf, t)
            except urllib.error.HTTPError as one:
                # Too long for a small model: its beginning still says what it is about.
                if one.code not in (400, 422) or len(t) <= 1000:
                    raise
                out += _embed_ask(conf, t[:1000])
        return out
def _embed_ask(conf, texts):
    payload = json.dumps({"model": conf["model"], "input": texts}).encode("utf-8")
    req = urllib.request.Request(conf["base"] + "/embeddings", data=payload,
                                 headers=model_headers({"native": conf["native"], "key": conf["key"]}),
                                 method="POST")
    # This was the one provider call still on a BARE urlopen - the
    # exact shape removed everywhere else ("there is
    # deliberately NO fallback path to a bare urlopen"). A resident's custom
    # base passed model_config's config-time check and was then dialed with a
    # second, unvetted DNS answer; redirects were followed anywhere (loopback,
    # LAN, metadata) with Authorization aboard; the body read had no cap.
    # Same door, same pinning, same redirect fence, same body cap as chat.
    with _provider_urlopen(conf, req, timeout=60) as resp:
        data = json.loads(_p1h_read(resp, _P1H_PROVIDER_BODY_CAP, "embeddings").decode("utf-8", "replace"))
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("embeddings response had no data list")
    # Answers may come in another order; then every row says where it belongs.
    places = [it.get("index") for it in rows if isinstance(it, dict)]
    if sorted(p for p in places if type(p) is int) == list(range(len(rows))):
        rows = sorted(rows, key=lambda it: it["index"])
    out = []
    for it in rows:
        vec = it.get("embedding") if isinstance(it, dict) else None
        if not isinstance(vec, list) or len(vec) < EMB_MIN_DIM:
            raise ValueError("embedding row missing or too small")
        out.append([float(x) for x in vec])
    if len(out) != (1 if isinstance(texts, str) else len(texts)):
        raise ValueError("embeddings count mismatch")
    return out
def _embed_texts(conf, texts):
    out = []
    for i in range(0, len(texts), EMBED_HTTP_CHUNK):
        batch = texts[i:i + EMBED_HTTP_CHUNK]
        batch = [t if (t or "").strip() else " " for t in batch]
        out.extend(_embed_post(conf, batch))
    return out
def _vec_pack(v):
    return struct.pack("<%df" % len(v), *v)
def _vec_native():
    """The function out of noir_native.so (see the folder native), or None. Python does the same, only slower."""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "noir_native.so")
    if not os.path.isfile(path):
        return None
    try:
        import ctypes
        lib = ctypes.CDLL(path)
        lib.noir_native_version.restype = ctypes.c_uint32
        if lib.noir_native_version() != 1:
            raise OSError("it belongs to another version of NOIR")
        lib.noir_dot.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t)
        lib.noir_dot.restype = ctypes.c_double
    except (OSError, AttributeError, ImportError) as e:
        log.warning("noir_native.so is not used: %s", e)
        return None
    log.info("Search by meaning uses noir_native.so")
    return lib.noir_dot
_VEC_NATIVE = _vec_native()
def _vec_near(qv):
    """A function that says how near a stored vector (bytes) is to qv."""
    size = len(qv) * 4
    if _VEC_NATIVE:
        q = array.array("f", qv)
        at = q.buffer_info()[0]
        def near(b, _keep=q):   # q has to live as long as its address is used
            if type(b) is not bytes or len(b) != size:
                raise ValueError("a stored vector has another length")
            return _VEC_NATIVE(at, b, len(qv))
        return near
    if sys.byteorder == "little" and hasattr(math, "sumprod"):   # Python 3.12 and later
        return lambda b: math.sumprod(array.array("f", b), qv)
    return lambda b: sum(map(operator.mul, struct.unpack("<%df" % len(qv), b), qv))
def _vec_pending(username, conf, cap):
    # Oldest un-embedded messages first; cache fills from the beginning.
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        rows = db.execute(
            "SELECT m.id, m.conv_id, m.role, m.ts, m.content FROM messages m "
            "JOIN conversations c ON c.id = m.conv_id "
            "WHERE c.user_id = ? AND m.role IN ('user','assistant') "
            "AND length(trim(m.content)) > 0 "
            "AND m.id NOT IN (SELECT message_id FROM msg_vec WHERE username=? AND model=?) "
            "ORDER BY m.ts ASC LIMIT ?",
            (username, username, conf["model"], cap)).fetchall()
    rows = [(a, b, e) for (a, b, c_, d, e) in rows if (e or "").strip()][:cap]
    if not rows:
        return 0
    try:
        vecs = _embed_texts(conf, [_embed_form(conf["model"], (e or "").strip()[:4000]) for (a, b, e) in rows])
    except Exception as e:
        log.info("%s top-up embed failed: %.140s", username, str(e))
        return -1
    now = time.time()
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        for (mid, cid, cbody), vec in zip(rows, vecs):
            nv = _embed_norm(vec)
            if nv is None:
                continue
            db.execute("INSERT OR REPLACE INTO msg_vec (message_id, username, conv_id, "
                       "model, dim, vec, ts) VALUES (?,?,?,?,?,?,?)",
                       (mid, username, cid, conf["model"], len(nv), _vec_pack(nv), now))
        db.commit()
    return len(rows)
_embed_lock = threading.Lock()
_embed_jobs = {}   # username -> {"running": bool, "error": str, "again": bool}
def _embed_count(username, model):
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        return db.execute("SELECT COUNT(*) FROM msg_vec WHERE username=? AND model=?", (username, model)).fetchone()[0]
def _embed_fill(username):
    """Reads all messages that are not in the index yet, in the background. One run per user."""
    with _embed_lock:
        job = _embed_jobs.get(username)
        if job and job["running"]:
            job["again"] = True   # the settings changed while it ran
            return
        job = _embed_jobs[username] = {"running": True, "error": "", "again": False}
    def run():
        misses = 0
        try:
            while True:
                conf = _embed_conf(username)
                if not conf:
                    break
                before = _embed_count(username, conf["model"])
                n = _vec_pending(username, conf, EMBED_BTN_BATCH)
                if _embed_conf(username) != conf:
                    # Another model or provider was chosen meanwhile: these vectors do not fit it.
                    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                        db.execute("DELETE FROM msg_vec WHERE username=?", (username,))
                        db.commit()
                    continue
                if n < 0:
                    misses += 1
                    if misses >= 4:
                        job["error"] = "the embedding provider does not answer as expected - check provider, key and model"
                        break
                    time.sleep(EMBED_PAUSE * 4 ** (misses - 1))
                    continue
                misses = 0
                if n < EMBED_BTN_BATCH or _embed_count(username, conf["model"]) <= before:
                    break
        except Exception as e:
            log.info("%s index run failed: %.140s", username, str(e))
            job["error"] = "the index could not be built"
        with _embed_lock:
            job["running"] = False
            again = job["again"]
        if again:
            _embed_fill(username)
    threading.Thread(target=run, name="embed-" + username, daemon=True).start()
def _semantic_recall(username, q, limit, conv_id=None, kind=None):
    # Returns None to signal "fall back to keyword", a list (possibly empty)
    # of formatted lines when semantic answered. Guest/visit scoping mirrors
    # the keyword path exactly (fail closed, server-side).
    conf = _embed_conf(username)
    if not conf:
        return None
    _gf11 = _ck_sql(kind)
    _ga11 = ()
    if _is_share_principal(username) and not _share_history_allowed(username):
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            crow = db.execute("SELECT guest_id FROM conversations WHERE id=?",
                              (conv_id or "",)).fetchone()
        _gf11 += " AND c.guest_id = ? "
        _ga11 = (crow[0] if crow and crow[0] is not None else "__sealed__",)
    try:
        top = _vec_pending(username, conf, EMBED_TOPUP_BATCH)
        if top < 0:
            return None
        if top > 0:
            # freshly embedded rows are in the cache; nothing more to do
            pass
        qv = _embed_norm(_embed_post(conf, [_embed_form(conf["model"], q[:2000], query=True)])[0])
        if qv is None:
            return None
        try:
            minv = float(get_setting("conv_sim_min", "0.50", username) or 0.50)
        except (TypeError, ValueError):
            minv = 0.50
        import heapq
        # One row at a time, and the texts only of what is shown: a long
        # history with large vectors would not fit into memory at once.
        nearness = _vec_near(qv)
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            near = heapq.nlargest(limit, ((d, cid, mid) for (d, cid, mid) in (
                (nearness(vb), cid, mid) for (cid, mid, vb) in db.execute(
                    "SELECT v.conv_id, v.message_id, v.vec FROM msg_vec v JOIN messages m ON m.id = v.message_id "
                    "JOIN conversations c ON c.id = v.conv_id WHERE v.username=? AND v.model=? AND v.dim=?" + _gf11,
                    (username, conf["model"], len(qv)) + _ga11)) if d >= minv))
            scored = []
            for d, cid, mid in near:
                row = db.execute("SELECT c.title, m.role, m.ts, m.compacted_at, m.content FROM messages m "
                                 "JOIN conversations c ON c.id = m.conv_id WHERE m.id=?", (mid,)).fetchone()
                if row:
                    scored.append((d, cid, mid) + row)
    except Exception as e:
        log.info("%s semantic recall failed: %.140s", username, str(e))
        return None
    lines = []
    total = 0
    for i, (d, cid, mid, title, role, ts, compacted, content) in enumerate(scored[:limit], 1):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "?"
        mark = " (older - compacted)" if compacted else ""
        snippet = re.sub(r"\s+", " ", (content or "").strip())[:280]
        line = "%d. [%s] %r (%s) id=%s%s sim=%.2f - %s" % (
            i, when, (title or "New chat")[:60], role, cid, mark, d, snippet)
        lines.append(line)
        total += len(line)
        if total > 6000:
            lines.append("(results truncated at 6000 chars - refine the query)")
            break
    return lines

def _tool_recall(args: dict, username=None, conv_id=None) -> str:
    if not username:
        return "Error: no user context for recall."
    return _ck_grouped(args, username, conv_id, lambda kind: _recall_in(args, username, conv_id, kind))


def _recall_in(args, username, conv_id, kind):
    """Searches one kind of chat, or every chat without one. Returns the answer and whether there was something."""
    text = _recall_text(args, username, conv_id, kind)
    return text, text.startswith("Recall")


def _recall_text(args, username, conv_id, kind):
    q = (args.get("query") or "").strip()
    if not q or len(q) > 200:
        return "Error: query must be 1-200 characters."
    try:
        limit = _p1i_bint(args.get("limit"), 1, RECALL_MAX_LIMIT, RECALL_DEFAULT_LIMIT)
    except (TypeError, ValueError):
        limit = RECALL_DEFAULT_LIMIT
    # Semantic-first when the user opted in; every failure path returns
    # None and falls through to the keyword FTS path below, untouched.
    if (get_setting("conv_search", "keyword", username) or "keyword") == "semantic" \
            and not _is_share_principal(username):
        _sl11 = _semantic_recall(username, q, limit, conv_id=conv_id, kind=kind)
        if _sl11 is not None:
            if not _sl11:
                return ("No semantic matches for %r in your embedded "
                        "conversations (lower the threshold or build more of "
                        "the cache in Settings)." % q)
            return ("Recall (semantic): %d match(es) for %r "
                    "(closest first):" % (len(_sl11), q)) + chr(10) + chr(10).join(_sl11)
    _gf03 = _ck_sql(kind)
    _ga03 = ()
    if _is_share_principal(username) and not _share_history_allowed(username):
        # History off => recall searches ONLY this visit's
        # threads. The identity is inherited from the executing conversation's
        # own stamp (a guest can only run inside its own thread anyway); no
        # stamp to inherit (legacy conv edge) => match nothing, fail closed.
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            crow = db.execute("SELECT guest_id FROM conversations WHERE id=?",
                              (conv_id or "",)).fetchone()
        _gf03 += " AND c.guest_id = ? "
        _ga03 = (crow[0] if crow and crow[0] is not None else "__sealed__",)
    def search(words):
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            return db.execute(
                "SELECT c.id, c.title, m.role, m.ts, m.compacted_at, "
                "snippet(messages_fts, 2, ' [', '] ', '...', 12) AS snip, rank "
                "FROM messages_fts "
                "JOIN messages m ON m.rowid = messages_fts.rowid "
                "JOIN conversations c ON c.id = messages_fts.conv_id "
                "WHERE messages_fts MATCH ? AND c.user_id = ?" + _gf03 +
                "ORDER BY rank LIMIT ?",
                (words, username) + _ga03 + (limit,)).fetchall()
    try:
        try:
            rows = search(q)
        except sqlite3.OperationalError as e:
            plain = " ".join('"%s"' % word for word in re.findall(r"\w+", q))    # a hyphen or an apostrophe is an operator there
            if "no such table" in str(e) or not plain:
                raise
            rows = search(plain)
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            return "Error: recall index not available on this instance."
        return "Error: bad search syntax - try plain words instead of quotes or operators."
    if not rows:
        return "No matches for %r in your conversations." % q
    lines = ["Recall: %d match(es) for %r (most relevant first):" % (len(rows), q)]
    total = 0
    for i, (cid, title, role, ts, compacted, snip, rank) in enumerate(rows, 1):
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)) if ts else "?"
        mark = " (older - compacted)" if compacted else ""
        line = "%d. [%s] %r (%s) id=%s%s - %s" % (i, when, (title or "New chat")[:60], role, cid, mark, (snip or "")[:300])
        lines.append(line)
        total += len(line)
        if total > 6000:
            lines.append("(results truncated at 6000 chars - refine the query)")
            break
    return chr(10).join(lines)
