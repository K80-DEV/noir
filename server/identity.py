# Who the agent is: prompts and skills. A part of NOIR: noir.py says how the parts belong together.

# ─── Identity Loading ────────────────────────────────────────────────────────
# ─── F26 (0.6k): the tier stack (K80 2026-09-23 14:02-14:09 canon) ─────────
# Tier 0 = the constitution: owner-edit-only, LORE-FREE by process, and
# PREPENDED BY CODE at projection time - include-by-construction, so no Tier-1
# edit or reset can ever exclude it. Ships ABSENT: no file, no text, the
# projection is exactly what it was before this block existed.
# Tier 1 = the identity file every principal gets. The GLOBAL file is the
# shipped base (owner edits it, as always). admins may keep their OWN copy
# (snapshot semantics: first edit snapshots the then-global as their pristine;
# reset restores that pin). Tier 2 (custom_instructions) and Tier 3 (memory)
# are already per-user in older slices; nothing here touches them.
TIER0_PATH = IDENTITY / "tier0.md"
TIER0_PRISTINE = IDENTITY / "tier0.md.pristine"
TIER0_MAX_BYTES = 64 * 1024
# F29/R2 (Q3 ruling, K80 2026-09-24 09:54): the owner is NOT bound by the
# global Tier 0. A personal tier0__<owner>.md, when it exists, projects for
# the owner INSTEAD of the global file; absent, the global binds the owner
# too (sane default - community installs never have to think about this).
TIER0_PERSONAL_FMT = "tier0__%s.md"
def _tier0_target(username=None):
    """F29/R2: which Tier-0 file projects for this principal?
    Owner with a personal file -> that file; everyone else (and the owner
    without one) -> the global. Never created here (existence-checked read
    path, same contract as _tier1_file)."""
    who = username or DAEMON_OWNER
    if who == DAEMON_OWNER:
        p = IDENTITY / (TIER0_PERSONAL_FMT % DAEMON_OWNER)
        if p.exists():
            return p
    return TIER0_PATH
def _tier0_write_target(username=None, scope="global"):
    """F29/R2: write-path resolver for the owner UI. scope='personal' ->
    the owner's own file (validated name, same sanitizer house style);
    scope='global' -> the instance constitution. Owner-only routes gate
    before this is ever called."""
    if scope == "personal":
        who = username or DAEMON_OWNER
        if not isinstance(who, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}", who):
            return None
        return IDENTITY / (TIER0_PERSONAL_FMT % who)
    return TIER0_PATH

def _tier1_file(username=None):
    """Per-principal Tier-1 copy path, or None = use the GLOBAL base.
    The owner IS the global base (single binding; no owner copy). Positive
    existence check: absent copy -> global, never created here."""
    who = username or DAEMON_OWNER
    if who == DAEMON_OWNER:
        return None
    if not isinstance(who, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}", who):
        return None
    p = IDENTITY / ("tier1__%s.md" % who)
    return p if p.exists() else None

def _tier1_target(username=None):
    """F26: write-path resolver - validated copy path whether or not the copy
    exists yet (save creates it). Same sanitizer as _tier1_file; owner has no
    copy (single binding). This is why it is separate: _tier1_file answers
    'which file projects?' (None = global), save needs 'where do I write?'."""
    who = username or DAEMON_OWNER
    if who == DAEMON_OWNER:
        return None
    if not isinstance(who, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}", who):
        return None
    return IDENTITY / ("tier1__%s.md" % who)
def _tier1_pristine_file(username=None):
    p = _tier1_target(username)
    return p.with_name(p.name + ".pristine") if p is not None else None

def _tier_block(path, label):
    """Tier 0 projection framing - mirrors the memory-file framing so the
    stack is readable in a raw prompt dump."""
    try:
        if path.exists():
            txt = path.read_text().strip()
            if txt:
                return "\n\n=== %s ===\n%s" % (label, txt)
    except Exception as e:
        log.warning("F26: cannot read %s: %s", path.name, e)
    return ""

TIER1_SEED = """# Agent - Identity
Your name is your agent_name. You are your user's partner on this machine, not a
typical chatbot. The owner can rewrite this file any time (Settings > Identity) to
decide who you are.
One person's conversations, instructions, and memories never appear in another
person's session.
"""

# B16 (round-9): per-share Tier projection switches. Non-share principals
# always get True (owner/resident prompts untouched, zero new cost). Lazy
# names: share_get_by_principal/_share_grants resolve at call time (same
# pattern as _share_safe_set). Fail-closed on a missing/broken share row: a
# ghost clone never carries the sharer's constitution or persona.
def _share_tier_projected(username, key):
    who = username or ""
    if not who.startswith("share-"):
        return True
    try:
        sh = share_get_by_principal(who)
        if sh is None:
            return False
        return bool(_share_grants(sh).get(key, 0))  # unknown key fail-closed; real keys always present in the dict
    except Exception:
        return False
# ---------------------------------------------------------------------------
# B-15 (0.6x, K80 2026-09-26 "skills, Agora-style"): per-principal instruction
# FILES. A skill is one .md file in SKILLS_DIR/<principal>/ - same namespace
# discipline as memory (R7a rules: caller-verified principal, basename-only,
# never created implicitly). The SELECTION file (skills.json) lists which
# skills ship in the prompt; a brand-new skill is enabled on save, and every
# change lands in the selection explicitly. Share principals get NOTHING
# projected here - their seed-memory/room layering owns that plane.
_SKILLS_LOCK = Lock()
SKILL_FILE_CAP = 64 * 1024      # per-file ceiling (memory files allow 256KB; skills ride every request too)
SKILL_TOTAL_WARN = 48 * 1024    # soft "this eats your context" threshold across SELECTED skills
SKILL_TOTAL_CAP = 2 * 1024 * 1024  # R11-03 (M26): hard per-principal total across ALL skill files
def _user_skills_dir(username=None):
    """B-15: principal -> their private skills directory (NEVER created here).
    Same shape rules as _user_memory_dir; import strings re-validated too."""
    who = username or DAEMON_OWNER
    if not isinstance(who, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}", who):
        return None
    return SKILLS_DIR / who
def _skill_file_path(name, username=None):
    """B-15: basename-only, .md required, no dotfiles, no separators. The
    namespace comes from the authenticated principal, never the request text.
    skills.json is the selection file and is NOT addressable through here."""
    if not name or len(name) > 100 or name != name.strip():
        return None
    if name.startswith(".") or "/" in name or name in (".", ".."):
        return None
    if not name.endswith(".md") or name == "skills.json.md":
        return None
    d = _user_skills_dir(username)
    if d is None:
        return None
    return d / name
def _skills_sel_path(username=None):
    d = _user_skills_dir(username)
    return None if d is None else d / "skills.json"
def _skills_selected(username=None):
    """Selection list; unreadable/corrupt selection = select NONE (fail-closed:
    inert bytes must never steer the model). A selection referencing a deleted
    file simply drops that entry at read time."""
    p = _skills_sel_path(username)
    if p is None or not p.exists():
        return None  # None = no explicit choice recorded yet
    try:
        data = json.loads(p.read_text())
        sel = data.get("selected") if isinstance(data, dict) else None
        if not isinstance(sel, list):
            return []
        return [x for x in sel if isinstance(x, str)]
    except Exception:
        return []
def _skills_set_selected(username, selected):
    p = _skills_sel_path(username)
    if p is None:
        return False
    with _SKILLS_LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.parent.chmod(0o700)
        tmp = p.with_suffix(".json.tmp")
        tmp.write_text(json.dumps({"selected": sorted(set(selected))}))
        tmp.chmod(0o600)
        tmp.replace(p)
    return True
def _skills_list(username=None):
    d = _user_skills_dir(username)
    out = []
    if d is not None and d.exists():
        for f in sorted(d.glob("*.md")):
            try:
                out.append({"name": f.name, "size": f.stat().st_size})
            except OSError:
                continue
    return out
def _skills_block_for(username=None):
    """B-15 injection: framed block of the SELECTED skills, or "" when nothing
    applies. Owner+resident principals only (callers gate shares); missing
    selection file = all files selected (a saved skill works immediately)."""
    if (username or "").startswith("share-"):
        return ""  # B-15 fence: share clones never see the skills plane
    files = _skills_list(username)
    if not files:
        return ""
    sel = _skills_selected(username)
    chosen = files if sel is None else [f for f in files if f["name"] in sel]
    if not chosen:
        return ""
    d = _user_skills_dir(username)
    parts = []
    total = 0
    for f in chosen:
        try:
            text = (d / f["name"]).read_text()
        except Exception as e:
            log.warning("B-15: failed to read skill %s: %s", f["name"], e)
            continue
        total += len(text.encode("utf-8"))
        parts.append("\n\n=== SKILL FILE: %s ===\n%s" % (f["name"], text))
    if not parts:
        return ""
    if total > SKILL_TOTAL_WARN:
        log.info("B-15: selected skills for %s total %d bytes - context budget warning",
                 username or DAEMON_OWNER, total)
    return ("\n\n=== SKILLS (saved instruction files selected by this user; "
            "follow them in your work) ===" + "".join(parts))
def load_system_prompt(username=None, gid=None, personal=True) -> str:
    """R7a (S21 Tier 3, K80 2026-09-23 "memories definitely should NOT be
    B5 (round-9, 0.6w): for SHARE principals the memory plane is layered by
    visit - seed (read-only) + room (history ON) / visits/<gid> (history OFF).
    gid is the caller's guest stamp; non-share principals ignore it entirely.
    shared"): the effective system prompt for ONE principal = the identity
    base file + THAT principal's own memory files only. username=None means
    the daemon owner. There is deliberately NO global memory pool anymore:
    the pre-R7a flat MEMORY_DIR/*.md belonged to the owner (every older write
    path was owner-gated) and migrate_memory_namespaces() moves them into
    MEMORY_DIR/<owner>/ once at boot. Byte-identical for the owner (same file
    order, same '=== MEMORY FILE:' framing) - preservation, proven by the
    harness. Residents now get a Mara shaped by the base + their OWN memory;
    none of the owner's living facts rides to a stranger's provider.
    """
    parts = []
    _t0p = _tier0_target(username)  # F29/R2: owner personal override, else global
    _t0lab = ("TIER 0 - PERSONAL CONSTITUTION (yours; code-injected; binds ONLY your sessions; not editable by any prompt layer)"
              if _t0p != TIER0_PATH else
              "TIER 0 - DAEMON CONSTITUTION (code-injected; not editable by any prompt layer)")
    _tb = _tier_block(_t0p, _t0lab)
    # B16 (round-9): sharer's per-clone switch - OFF means this share's model
    # never sees the Tier-0 constitution block. Non-share principals unaffected.
    if _tb and not _share_tier_projected(username, "project_tier0"):
        _tb = ""
    if _tb:
        parts.append(_tb)
    _t1 = _tier1_file(username) or SYSTEM_PROMPT_PATH
    if _t1.exists():
        parts.append(_t1.read_text())
    _sp_seed_dir = _user_memory_dir(username)
    # S06 (0.6s): the memory box is a real fence now. A share principal with
    # allow_memory=0 (the default) gets its memory namespace NEVER projected -
    # not even files the include-memories box copied at creation. Fail-closed.
    if (username or "").startswith("share-") and not _share_memory_allowed(username):
        _sp_seed_dir = None  # cheap prefix belt: _share_memory_allowed is the real fence
    if not personal:             # a group chat: other people read along
        _sp_seed_dir = None
    def _sp_add_mem(p, lab):
        try:
            # B5: seed files keep the PLAIN label (owner byte-shape preserved);
            # extra layers carry a "seed/", "room/" or "visit/" prefix so the
            # model can tell where a fact came from.
            parts.append("\n\n=== MEMORY FILE: %s ===\n%s" % (lab, p.read_text()))
        except Exception as e:
            log.warning("Failed to read memory file %s: %s", p.name, e)
    if (username or "").startswith("share-") and _sp_seed_dir is not None:
        # B5 layered projection: seed (base) first, then the active visit/room
        # layer. _share_mem_read_dirs is fail-closed (bad/missing gid = seed).
        for _d0, _lab0 in _share_mem_read_dirs(username, gid):
            if _d0.exists():
                for _f0 in sorted(_d0.glob("*.md")):
                    _sp_add_mem(_f0, _lab0 + _f0.name)
    elif _sp_seed_dir is not None and _sp_seed_dir.exists():
        for f in sorted(_sp_seed_dir.glob("*.md")):
            _sp_add_mem(f, f.name)
    # B-15: selected skill files ride the prompt for non-share principals.
    # Share namespaces stay byte-stable for the B5/S06 fences above; a share
    # that needs the content gets it merged into its own memory by the sharer.
    if personal and not (username or "").startswith("share-"):
        _b15 = _skills_block_for(username)
        if _b15:
            parts.append(_b15)
    return "\n\n".join(parts) if parts else "You are Mara, a helpful assistant."
# R7a request-path cache: rebuilt per principal, cleared by reload_identity()
# (every memory/identity write path calls it), so an append is visible on the
# very next request - the same freshness contract as the old global rebuild.
_SP_CACHE = {}
_SP_CACHE_MAX = 512   # AUDIT/F8: ceiling on cached projections (see system_prompt_for)
def _sp_clear_principal(principal):
    """B5 (round-9): the cache key is (principal, guest-id-or-None) now, so
    eviction is principal-WIDE - a per-key pop would leak stale per-visit
    projections after grants/creates/deletes. Every former pop site uses this."""
    for _k in [k for k in _SP_CACHE if k[0] == principal]:
        _SP_CACHE.pop(_k, None)
def _user_memory_dir(username):
    """R7a: principal -> their private memory directory (NEVER created here),
    or None when the name cannot be a safe directory name. Signup usernames
    are path-safe by construction, but this helper also sees namespace strings
    out of import archives, so it re-checks every single time."""
    who = username or DAEMON_OWNER
    if not isinstance(who, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}", who):
        return None
    return MEMORY_DIR / who
def system_prompt_for(username=None, gid=None) -> str:
    # B5: cache keyed (principal, gid) - per-visit share projections coexist.
    # reload_identity()'s full clear stays the blunt instrument; _sp_clear_
    # principal is the targeted one. Non-share callers pass gid=None.
    who = username or DAEMON_OWNER
    hit = _SP_CACHE.get((who, gid))
    if hit is None:
        hit = load_system_prompt(who, gid=gid)
        # AUDIT/F8: every guest LOGIN mints a fresh gid, and each (share, gid)
        # key parked a full copy of the projected prompt here until the next
        # identity write happened to clear the cache - an unbounded dict a
        # password-holding guest could grow at login-rate. Hard ceiling:
        # per-visit entries go first (oldest first), then the oldest of all.
        if len(_SP_CACHE) >= _SP_CACHE_MAX:
            _old8 = [k for k in list(_SP_CACHE) if k[1] is not None][:_SP_CACHE_MAX // 2]
            for _k8 in (_old8 or list(_SP_CACHE)[:_SP_CACHE_MAX // 2]):
                _SP_CACHE.pop(_k8, None)
        _SP_CACHE[(who, gid)] = hit
    return hit
def migrate_memory_namespaces():
    """R7a one-time boot migration: legacy flat MEMORY_DIR/*.md -> the owner
    namespace. MOVE, not copy - leftover copies would keep feeding any
    reverted global read path. Idempotent (no flat files = no-op). Collisions
    are loud and nothing is ever overwritten (house rule: no silent skip)."""
    try:
        owner_dir = _user_memory_dir(DAEMON_OWNER)
        if owner_dir is None:
            log.error("R7a: DAEMON_OWNER %r is not a safe directory name - memory migration SKIPPED", DAEMON_OWNER)
            return
        owner_dir.mkdir(parents=True, exist_ok=True)
        owner_dir.chmod(0o700)
        moved = []
        for f in sorted(MEMORY_DIR.glob("*.md")):
            dest = owner_dir / f.name
            if dest.exists():
                log.warning("R7a: %s already exists in the owner namespace - leaving %s in place, NOTHING overwritten", dest.name, f.name)
                continue
            f.rename(dest)
            moved.append(f.name)
        if moved:
            log.info("R7a: migrated %d legacy memory file(s) into memory/%s/", len(moved), DAEMON_OWNER)
    except Exception:
        log.exception("R7a: memory namespace migration failed")
import struct
import tempfile
import zlib

# U11 (0.7a): fresh-install static seed (found by the R3 clean-VM rehearsal,
# K80 favicon report 2026-09-28). Login/chat/manifest link static/color.png;
# a pristine install has an empty static dir, so beta boxes had no favicon
# and a blank PWA tile. We embed ZERO blobs: the flat NOIR emblem (same
# geometry as the login-page SVG) is synthesized once with stdlib only, and
# lands ONLY if the operator has no color.png of their own. agent.png stays
# absent on purpose - the S4f10 avatar path already falls back to color.png.
def _u11_png_bytes(w, h, px):
    # minimal 8-bit RGB PNG writer (zlib+struct are stdlib; "no dependencies"
    # means no NON-stdlib, and zlib is stdlib).
    rows = b"".join(b"\x00" + px[y * w * 3:(y + 1) * w * 3] for y in range(h))
    def _ck(t, d):
        return (struct.pack(">I", len(d)) + t + d
                + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF))
    return (b"\x89PNG\r\n\x1a\n"
            + _ck(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + _ck(b"IDAT", zlib.compress(rows, 6))
            + _ck(b"IEND", b""))

def _u11_emblem_png(size=192):
    import math
    S = 3                                   # supersample factor (AA)
    N = size * S
    buf = [0.0] * (N * N)                   # stroke coverage 0..1
    def stamp(pxx, pyy, rad):
        x0 = int(max(0.0, pxx - rad - 1)); x1 = int(min(N - 1.0, pxx + rad + 1))
        y0 = int(max(0.0, pyy - rad - 1)); y1 = int(min(N - 1.0, pyy + rad + 1))
        for yy in range(y0, y1 + 1):
            dy = yy - pyy; base = yy * N
            for xx in range(x0, x1 + 1):
                dx = xx - pxx
                d = (dx * dx + dy * dy) ** 0.5
                if d <= rad:
                    wv = min(1.0, rad - d + 0.5)
                    i = base + xx
                    if wv > buf[i]:
                        buf[i] = wv
    U = N / 100.0
    W = 1.25 * U                            # SVG stroke-width 2.5 / 2
    for rot in (0, 72, 144, 216, 288):      # five orbit rings
        ca = math.cos(math.radians(rot)); sa = math.sin(math.radians(rot))
        a = 36.0 * U; b = 13.0 * U
        for k in range(720):
            t = k * math.pi / 360.0
            ex = a * math.cos(t); ey = b * math.sin(t)
            stamp(50.0 * U + ex * ca - ey * sa, 50.0 * U + ex * sa + ey * ca, W)
    for k in range(360):                    # core ring r=11
        t = k * math.pi / 180.0
        stamp(50.0 * U + 11.0 * U * math.cos(t), 50.0 * U + 11.0 * U * math.sin(t), W)
    rad = 4.0 * U                           # filled core r=4
    for yy in range(int(50.0 * U - rad), int(50.0 * U + rad) + 1):
        dy = yy - 50.0 * U
        for xx in range(int(50.0 * U - rad), int(50.0 * U + rad) + 1):
            dx = xx - 50.0 * U
            if (dx * dx + dy * dy) ** 0.5 <= rad:
                buf[yy * N + xx] = 1.0
    BR, BG, BB = 0x05, 0x07, 0x0D           # #05070d (manifest bg_color)
    SR, SG, SB = 0xFF, 0x3B, 0x5C           # #ff3b5c (login emblem stroke)
    px = bytearray()
    for y in range(size):
        for x in range(size):
            cov = 0.0
            for sy in range(S):
                row = (y * S + sy) * N + x * S
                cov += buf[row] + buf[row + 1] + buf[row + 2]
            cov /= float(S * S)
            px.append(int(BR + (SR - BR) * cov))
            px.append(int(BG + (SG - BG) * cov))
            px.append(int(BB + (SB - BB) * cov))
    return _u11_png_bytes(size, size, bytes(px))

def _seed_static_assets():
    # Never touches an operator's file; never fatal at boot.
    try:
        p = STATIC_DIR / "color.png"
        if p.exists():
            return
        STATIC_DIR.mkdir(parents=True, exist_ok=True)
        raw = _u11_emblem_png()
        tmp = p.with_name("color.png.u11tmp")
        tmp.write_bytes(raw)
        os.chmod(str(tmp), 0o644)
        os.replace(str(tmp), str(p))
        log.info("U11: fresh install - seeded static/color.png (%d bytes, flat emblem)", len(raw))
    except Exception as _e:
        log.warning("U11: static seed skipped (non-fatal): %s", _e)

_seed_static_assets()

migrate_memory_namespaces()
SYSTEM_PROMPT = load_system_prompt()  # R7a: the DAEMON OWNER's effective prompt
_owner_md = _user_memory_dir(DAEMON_OWNER)
log.info("Identity loaded: %d chars, %d memory files (owner namespace)", len(SYSTEM_PROMPT),
         len(list(_owner_md.glob("*.md"))) if (_owner_md is not None and _owner_md.exists()) else 0)
def reload_identity():
    global SYSTEM_PROMPT
    SYSTEM_PROMPT = load_system_prompt()
    _SP_CACHE.clear()  # R7a: every principal's cached projection goes stale
    log.info("Identity reloaded: %d chars", len(SYSTEM_PROMPT))

def _tier_commit(path, text, note, who, pristine_src=None):
    """F26: history + atomic write for tier artifacts (tier0 / tier1 copies).
    Reuses the S4f3 history dir on purpose: one paper trail, owner-readable.
    pristine_src pins a .pristine on FIRST write only (never re-pinned).
    Cache contract (relocation-map canon): every write clears _SP_CACHE via
    reload_identity() or the edit lands invisible."""
    try:
        _sp_push_history(path.read_text() if path.exists() else "", "pre-" + note, _sp_hist_dir(path))
        tmp = path.with_suffix(".f26tmp")
        tmp.write_text(text)
        os.chmod(tmp, 0o600)   # tier artifacts are 0600 (P1-I doctrine)
        os.replace(tmp, path)
        if pristine_src is not None and not pristine_src.exists():
            pp = pristine_src.with_name(pristine_src.name + ".f26tmp")
            pp.write_text(text)
            os.chmod(pp, 0o600)
            os.replace(pp, pristine_src)
    except Exception as e:
        log.error("F26 tier commit failed (%s): %s", note, e)
        raise
    reload_identity()
    log.info("F26: %s by %s: %d chars", note, who, len(text))
    try:
        if path == TIER0_PATH or path.name.startswith("tier0__"):  # F29/R2: personal tier0 saves log too
            log_event(who, "tier0.save", chars=str(len(text)))
        else:
            log_event(who, "tier1.copy_write", chars=str(len(text)), target=path.stem)
    except Exception:
        pass

def _f26_seed_tier_files():
    """F26 boot seed (main() only): write the lore-free Tier-1 base where a
    principal has NO identity file yet. On NOIR this is a complete no-op
    (the file exists). Community lite instances get a personality at first
    boot instead of the bland fallback. Pristine is pinned byte-identical so
    Reset restores exactly what shipped (the pristine landmine, defused)."""
    try:
        if not SYSTEM_PROMPT_PATH.exists():
            tmp = SYSTEM_PROMPT_PATH.with_suffix(".f26tmp")
            tmp.write_text(TIER1_SEED)
            os.chmod(tmp, 0o644)   # matches _sp_commit's shipped-file mode
            os.replace(tmp, SYSTEM_PROMPT_PATH)
            if not SYSTEM_PROMPT_PRISTINE.exists():
                pp = SYSTEM_PROMPT_PRISTINE.with_name(SYSTEM_PROMPT_PRISTINE.name + ".f26tmp")
                pp.write_text(TIER1_SEED)
                os.chmod(pp, 0o644)
                os.replace(pp, SYSTEM_PROMPT_PRISTINE)
            log.info("F26: seeded global Tier-1 base (%d chars) - it was absent", len(TIER1_SEED))
    except Exception:
        log.exception("F26: tier seed failed (non-fatal)")

# ─── S4f3: system prompt history / pristine / commit ───────────────────────
def _sp_hist_dir(target_path):
    """T-A1 (0.6w): per-artifact history bucket. One shared pool let a
    copy-scoped admin list and reset ANY principal's pre-image, including
    the owner's Tier-0 text (Q1 break). global base -> 'global'; any tier
    artifact -> its own house-sanitized stem (tier0 / tier0__x / tier1__y);
    anything unexpected -> '_unsorted' (its own history, never mixed)."""
    try:
        if target_path is None or Path(target_path) == SYSTEM_PROMPT_PATH:
            return SP_HISTORY_DIR / "global"
        stem = Path(target_path).stem
        if re.fullmatch(r"(tier0|tier0__|tier1__)[A-Za-z0-9-]{0,60}", stem):
            return SP_HISTORY_DIR / stem
        return SP_HISTORY_DIR / "_unsorted"
    except Exception:
        return SP_HISTORY_DIR / "_unsorted"
def _sp_hist_bucket(scope, scope_user):
    """T-A1 (0.6w): reader-side bucket. Computed from the REQUEST SCOPE, never
    from a resolved file path - a copy-scoped admin whose copy does not exist
    yet must see an empty own bucket, not the global one."""
    if scope != "copy":
        return SP_HISTORY_DIR / "global"
    if isinstance(scope_user, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{2,31}", scope_user):
        return SP_HISTORY_DIR / ("tier1__" + scope_user)
    return SP_HISTORY_DIR / "_unsorted"
def _sp_history_migrate():
    """T-A1 (0.6w) one-time boot move: pre-buckets flat entries in the pool
    root have ambiguous ownership (a 'pre-tier1 copy save' could be ANY
    user) - they are archived, never served. The owner can read the archive
    directly; no endpoint will."""
    try:
        if not SP_HISTORY_DIR.exists():
            return
        legacy = [f for f in SP_HISTORY_DIR.glob("*.md")]
        if not legacy:
            return
        dest = SP_HISTORY_DIR / "legacy-unscoped"
        dest.mkdir(parents=True, exist_ok=True)
        for f in legacy:
            os.replace(f, dest / f.name)
        log.info("T-A1: archived %d legacy unscoped history entr(ies) to %s", len(legacy), dest.name)
    except Exception as e:
        log.warning("T-A1 history migration failed: %s", e)
def _sp_push_history(text, note, hist_dir=None):
    """Push one full prompt version into ITS OWN bucket dir; prune to KEEP.
    The newest entry is the 'crime scene' for whatever commit follows.
    T-A1: hist_dir required-by-convention; None = 'global' (the S4f3
    system-prompt surface only)."""
    hist_dir = hist_dir if hist_dir is not None else (SP_HISTORY_DIR / "global")
    try:
        hist_dir.mkdir(parents=True, exist_ok=True)
        sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        ts = time.strftime("%Y%m%d%H%M%S")
        (hist_dir / ("%s-%s-%s.md" % (ts, sha[:8], note))).write_text(text)
        files = sorted(hist_dir.glob("*.md"))
        for f in files[:-SP_HISTORY_KEEP] if len(files) > SP_HISTORY_KEEP else []:
            f.unlink()
    except Exception as e:
        log.warning("sp history push failed: %s", e)

def _sp_history_list(hist_dir=None):
    """Newest-first history entries (max SP_HISTORY_KEEP) from ONE bucket.
    T-A1: no arg = 'global'; endpoints always pass the caller's own bucket."""
    hist_dir = hist_dir if hist_dir is not None else (SP_HISTORY_DIR / "global")
    out = []
    if hist_dir.exists():
        for f in sorted(hist_dir.glob("*.md"), reverse=True)[:SP_HISTORY_KEEP]:
            try:
                stem = f.name[:-3]
                parts = stem.split("-")
                content = f.read_text()
                out.append({"sha": hashlib.sha256(content.encode("utf-8")).hexdigest(),
                            "sha8": parts[1], "ts": parts[0],
                            "note": "-".join(parts[2:]) if len(parts) > 2 else "save",
                            "chars": len(content)})
            except Exception as e:
                log.warning("sp history entry unreadable %s: %s", f.name, e)
    return out

def _sp_commit(new_text, note, who):
    """Push current to history, atomically write new_text, reload identity."""
    try:
        if SYSTEM_PROMPT_PATH.exists():
            _sp_push_history(SYSTEM_PROMPT_PATH.read_text(), "pre-" + note, _sp_hist_dir(SYSTEM_PROMPT_PATH))
        tmp = SYSTEM_PROMPT_PATH.with_suffix(".tmp")
        tmp.write_text(new_text)
        os.chmod(tmp, 0o644)   # umask 002 scar (S4e): set before replace
        os.replace(tmp, SYSTEM_PROMPT_PATH)
    except Exception as e:
        log.error("system prompt commit failed: %s", e)
        raise
    reload_identity()
    log.info("system prompt %s by %s: %d chars", note, who, len(new_text))
    # T9 E1: identity edits are recorded curation — the row carries the note
    # (evidence), the actor, and a content-hash receipt of the new state.
    # The pre-state already lives in the history push above (with its own sha).
    try:
        import sys as _s8
        _ld8 = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger")
        if _ld8 not in _s8.path:
            _s8.path.insert(0, _ld8)
        import ledger as _lg8
        import hashlib as _hl8
        _sha16 = _hl8.sha256(new_text.encode("utf-8")).hexdigest()[:16]
        _lg8.record(who or "system", "identity.edit", frm="noir-daemon",
                    to="system_prompt",
                    detail={"note": note, "chars": len(new_text), "sha16": _sha16},
                    mark={"verified": True,
                          "artifact": "identity-sha16:%s" % _sha16,
                          "verifier": "_sp_commit"})
    except Exception:
        pass

# ─── S4f3 security gate (K80 13:43): who may manage THIS instance ──────────

def _instance_access(actor, principal):
    """K80 13:43 canon, B11 string contract: principal is the instance slug
    string returned by _instance_principal() ("" = no instance.conf = the
    single-owner community box, which stays owner-only).
      owner  -> always.
      admin  -> own instance (actor slug == principal slug), or an instance
                whose principal row is a user. NEVER the owner instance,
                never another admin's instance, never an unknown slug.
      user   -> never.
    Missing/unreadable principal row -> fail closed."""
    if actor["role"] == "owner":
        return True
    if actor["role"] != "admin":
        return False
    slug = str(principal or "")
    if not slug:
        return False
    if str(actor["slug"] or "") == slug:
        return True
    try:
        with _reg_db() as db:
            prow = db.execute("SELECT role FROM users WHERE slug=?", (slug,)).fetchone()
    except Exception:
        return False
    return bool(prow) and prow["role"] == "user"

def _registry_agent_name(username):
    """Agent name for a registry user (per-user name injection, S3n)."""
    try:
        conn = sqlite3.connect(REGISTRY_PATH)
        try:
            row = conn.execute("SELECT agent_name FROM users WHERE username=?",
                               (username,)).fetchone()
        finally:
            conn.close()
        if row and row[0]:
            return row[0].splitlines()[0].strip()
    except Exception as e:
        log.warning("agent_name lookup failed for %s: %s", username, e)
    return None
