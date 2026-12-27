# Media tools and files the agent hands out. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# F14 local media tools (K80 canon 08:28 CDT 2026-09-22: "let's get cron,
# image gen and title gen as well as whisper/OCR taken care of ;)").
# OCR = tesseract, transcription = whisper.cpp. Both are box binaries called
# as argv-list subprocesses (the grep_files pattern, no shell=True) - the
# daemon stays stdlib-pure and the toolchain stays outside the Python supply
# chain (apt + a source build, see build log 2026-09-22).
# Role gate: PATH mode is owner/admin only (it can read anything the daemon
# user can read - same privilege class as the shell tool, so it is gated the
# same way users decided in F12.5). ATTACHMENT mode is self-only: the file
# must belong to a conversation the caller owns.
# Transcripts/OCR text flow to the model as tool results only; nothing media
# related is cached in the NOIR DB. Temp conversions go to a Temporary-
# Directory and are removed in finally.
# ---------------------------------------------------------------------------
import subprocess as _f14_sp
import tempfile as _f14_tf
import re as _f14_re

F14_TESSERACT = "/usr/bin/tesseract"
F14_FFMPEG = "/usr/bin/ffmpeg"
F14_WHISPER = "/opt/whisper.cpp/build/bin/whisper-cli"
F14_WHISPER_MODEL = "/opt/whisper.cpp/models/ggml-base.en.bin"
F14_OCR_MAX = 12 * 1024 * 1024
F14_TR_MAX = 64 * 1024 * 1024
F14_OCR_TIMEOUT = 60
F14_TR_TIMEOUT = 900
F14_OCR_CAP = 30000
F14_TR_CAP = 60000
_F14_OCR_LANG_RE = _f14_re.compile(r"^[a-z]{3}(\+[a-z]{3})*$")
_F14_AUDIO_LANG_RE = _f14_re.compile(r"^[a-z]{2}$")


def _f14_privileged(username):
    """owner/admin registry role (sqlite3.Row: subscript, never .get())."""
    try:
        urow = registry_get_user(username)
    except Exception:
        return False
    return bool(urow) and urow["role"] in ("owner", "admin")


def _f14_input(user, args, max_bytes):
    """Resolve input file: attachment_id (self-only) or path (owner/admin).
    Returns (path, display_name, error). Exactly one of the two may be given."""
    aid = (args or {}).get("attachment_id")
    raw = (args or {}).get("path")
    if aid and raw:
        return None, None, "Error: give attachment_id or path, not both"
    if aid:
        con = sqlite3.connect(str(DB_PATH))
        con.row_factory = sqlite3.Row
        try:
            arow = con.execute(
                "SELECT * FROM attachments WHERE id=?", (aid,)).fetchone()
            if arow is None:
                return None, None, "Error: attachment not found"
            crow = con.execute(
                "SELECT user_id FROM conversations WHERE id=?",
                (arow["conv_id"],)).fetchone()
        finally:
            con.close()
        if crow is None or crow["user_id"] != user:
            return None, None, "Error: attachment belongs to another user"
        fp = UPLOADS_DIR / arow["conv_id"] / arow["stored_name"]
        name = arow["name"]
    elif raw:
        if not _f14_privileged(user):
            return None, None, "Error: path mode requires owner/admin role"
        # AUDIT/F15: absolute path, so a model-supplied relative name that
        # starts with "-" can never be read as an option by tesseract/ffmpeg.
        fp = Path(os.path.abspath(str(raw)))
        name = fp.name
    else:
        return None, None, "Error: need attachment_id or path"
    if not fp.is_file():
        return None, None, "Error: file not found on disk"
    size = fp.stat().st_size
    if size > max_bytes:
        return None, None, "Error: file too large (%d bytes, cap %d)" % (
            size, max_bytes)
    if size == 0:
        return None, None, "Error: file is empty"
    return fp, name, None


def _f14_to_wav16k(src, tmpdir):
    out = Path(tmpdir) / "audio16k.wav"
    r = _f14_sp.run(
        [F14_FFMPEG, "-hide_banner", "-loglevel", "error", "-y",
         "-i", str(src), "-ac", "1", "-ar", "16000", str(out)],
        capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not out.is_file():
        raise RuntimeError("ffmpeg conversion failed: " + (r.stderr or "")[-400:])
    return out


def _tool_ocr_image(user, args):
    if not Path(F14_TESSERACT).is_file():
        return "Error: tesseract not installed on this host"
    fp, name, err = _f14_input(user, args, F14_OCR_MAX)
    if err:
        return err
    lang = str((args or {}).get("lang") or "eng")
    if not _F14_OCR_LANG_RE.match(lang):
        return "Error: bad lang (3-letter codes, e.g. eng or eng+fra)"
    try:
        r = _f14_sp.run([F14_TESSERACT, str(fp), "stdout", "-l", lang],
                        capture_output=True, text=True, timeout=F14_OCR_TIMEOUT)
    except _f14_sp.TimeoutExpired:
        return "Error: OCR timed out after %ds" % F14_OCR_TIMEOUT
    if r.returncode != 0:
        return "Error: tesseract failed: " + (r.stderr or "")[-400:]
    text = (r.stdout or "").strip()
    if not text:
        return "OCR produced no text from %s (is it really an image with text?)" % name
    if len(text) > F14_OCR_CAP:
        text = text[:F14_OCR_CAP] + "\n[truncated at %d chars]" % F14_OCR_CAP
    return "[ocr %s]\n%s" % (name, text)


def _tool_transcribe_audio(user, args):
    if not Path(F14_WHISPER).is_file():
        return "Error: whisper.cpp not built on this host"
    if not Path(F14_WHISPER_MODEL).is_file():
        return "Error: whisper model missing (%s)" % F14_WHISPER_MODEL
    fp, name, err = _f14_input(user, args, F14_TR_MAX)
    if err:
        return err
    lang = str((args or {}).get("language") or "en")
    if not _F14_AUDIO_LANG_RE.match(lang):
        return "Error: bad language (two-letter code, e.g. en)"
    t0 = time.time()
    try:
        with _f14_tf.TemporaryDirectory(prefix="f14-tr-") as tmp:
            wav = _f14_to_wav16k(fp, tmp)
            r = _f14_sp.run(
                [F14_WHISPER, "-m", F14_WHISPER_MODEL, "-f", str(wav),
                 "-l", lang, "-t", "4", "-np"],
                capture_output=True, text=True, timeout=F14_TR_TIMEOUT)
    except _f14_sp.TimeoutExpired:
        return "Error: transcription timed out after %ds" % F14_TR_TIMEOUT
    elapsed = time.time() - t0
    if r.returncode != 0:
        return "Error: whisper failed: " + ((r.stderr or r.stdout) or "")[-400:]
    text = (r.stdout or "").strip()
    if not text:
        return "Transcription of %s came back empty (no speech detected?)" % name
    if len(text) > F14_TR_CAP:
        text = text[:F14_TR_CAP] + "\n[truncated at %d chars]" % F14_TR_CAP
    return "[transcribed %s, %d chars, %.1fs]\n%s" % (
        name, len(text), elapsed, text)


def execute_f14_tool(name, args, username):
    if username is None:
        return "Error: no user context for media tool call"
    if name == "ocr_image":
        return _tool_ocr_image(username, args)
    if name == "transcribe_audio":
        return _tool_transcribe_audio(username, args)
    return "Error: unknown media tool %r" % name
# F14-END
# F15-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
# ---------------------------------------------------------------------------
# F15 agent file-serving (K80 canon 08:45 CDT 2026-09-22: "OH!!!! We need the
# agent to be able to serve completed files IN CHAT."). send_file copies a
# file from daemon disk into the CURRENT conversation's upload dir, inserts an
# attachments row with source='agent', and hands the chip metadata to the
# stream turn's files_sink. The stream handler stores that JSON on the
# assistant message (messages.attachments) and includes it in the SSE "done"
# event; the frontend renderer (attChipsFor) was already role-agnostic.
# Role gate mirrors F14 path mode: owner/admin only (it reads daemon-disk
# files). Self-only defense in depth: the conv must belong to the caller.
# SECURITY scar: the serving route inlines anything stored as image/*, so
# SVG (vector for same-origin script exec) is forced to octet-stream here.
# ---------------------------------------------------------------------------
import mimetypes as _f15_mt

F15_FILE_MAX = 12 * 1024 * 1024
_F15_SAFE_RE = None  # compiled below


def _f15_safe(name):
    global _F15_SAFE_RE
    if _F15_SAFE_RE is None:
        import re as _re
        _F15_SAFE_RE = _re.compile(r"[^A-Za-z0-9._ -]")
    s = str(name).rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    s = _F15_SAFE_RE.sub("_", s).lstrip(".")[:200]
    return s or "file"


def _f15_kind_mime(name):
    mime = _f15_mt.guess_type(name)[0] or "application/octet-stream"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if mime == "image/svg+xml":
        return "application/octet-stream", "file"
    if ext in ("png", "jpg", "jpeg", "gif", "webp", "bmp", "avif"):
        return mime if mime.startswith("image/") else "image/" + ext, "image"
    if ext in ("mp4", "webm", "mov", "mkv"):
        return mime, "video"
    if ext == "pdf":
        return "application/pdf", "pdf"
    return mime, "file"


def _tool_send_file(user, args, conv_id=None, files_sink=None):
    if conv_id is None:
        return "Error: send_file only works inside a chat turn"
    if files_sink is None:
        return "Error: send_file has nowhere to deliver (internal)"
    if not _f14_privileged(user):
        return "Error: send_file requires owner/admin role"
    raw = str((args or {}).get("path") or "")
    if not raw:
        return "Error: need path"
    src = Path(raw)
    if not src.is_file():
        return "Error: file not found: %s" % raw[:200]
    size = src.stat().st_size
    if size == 0:
        return "Error: file is empty"
    if size > F15_FILE_MAX:
        return "Error: file too large (%d bytes, cap %d)" % (size, F15_FILE_MAX)
    with sqlite3.connect(str(DB_PATH)) as c:
        c.row_factory = sqlite3.Row
        crow = c.execute(
            "SELECT user_id FROM conversations WHERE id=?",
            (conv_id,)).fetchone()
    if crow is None or crow["user_id"] != user:
        return "Error: conversation not yours (internal guard)"
    if len(files_sink) >= MAX_ATTACH_PER_MSG:
        return "Error: max %d files per reply" % MAX_ATTACH_PER_MSG
    disp = _f15_safe((args or {}).get("name") or src.name)
    stored = uuid.uuid4().hex[:8] + "_" + disp
    cdir = UPLOADS_DIR / conv_id
    cdir.mkdir(parents=True, exist_ok=True)
    dst = cdir / stored
    shutil.copyfile(str(src), str(dst))
    _p1i_owner_only_file(dst)   # P1-I/S09
    mime, kind = _f15_kind_mime(disp)
    att_id = str(uuid.uuid4())
    with sqlite3.connect(str(DB_PATH)) as c:
        c.execute(
            "INSERT INTO attachments (id, conv_id, name, stored_name, mime,"
            " size, source, kind, ts) VALUES (?,?,?,?,?,?,?,?,?)",
            (att_id, conv_id, disp, stored, mime, size, "agent", kind,
             time.time()))
        c.commit()
    files_sink.append({"id": att_id, "name": disp, "stored_name": stored,
                       "mime": mime, "size": size, "kind": kind})
    log.info("F15 send_file: %s -> conv %s (%s, %d bytes)", disp, conv_id,
             kind, size)
    return "Sent %s (%s, %d bytes) to this chat. The user sees it as an attachment on your reply." % (disp, kind, size)


def execute_f15_tool(name, args, username, conv_id=None, files_sink=None):
    if username is None:
        return "Error: no user context for file tool call"
    if name == "send_file":
        return _tool_send_file(username, args, conv_id=conv_id,
                               files_sink=files_sink)
    return "Error: unknown file tool %r" % name
# F15-END
# F17-BEGIN  (E2E extracts this block verbatim from the staged file)
# ---------------------------------------------------------------------------
# F17 media generation framework (K80 canon 10:00 CDT 2026-09-22).
# Per-modality door, same shape as text generation: OFF | CURRENT (reuse the
# chat provider's base+key) | CUSTOM (own base URL + own BYOK key, or the
# Cloudflare Workers AI native API). Image + speech ship; video is a registry
# slot with ZERO blind adapters - the Featherless lesson was a tool pointed at
# an endpoint that never existed; we do not repeat that without a live probe.
# Outputs land as chat attachments through the F15 files_sink, so they render
# as chips (images inline) exactly like send_file. Owner/admin tier only:
# the user-tier frozenset excludes these automatically. Every transport call
# sends a non-python User-Agent (Cloudflare 1010 scar, F17 investigation doc).
# ---------------------------------------------------------------------------
import base64 as _f17_b64
import ipaddress as _f17_ip
import json as _f17_j
import re as _f17_re
import socket as _f17_sock
import urllib.parse as _f17_up
import urllib.request as _f17_ur

F17_UA = "okhttp/4.12.0"  # CF guards api.* hosts against bare python UAs
F17_MEDIA_MAX = 25 * 1024 * 1024    # default transport cap (K80 10:10 CDT:
F17_MEDIA_CEIL = 512 * 1024 * 1024  # "limit for broken provider, nothing a
                                    # reasonable generation falls into")
F17_IMAGE_TIMEOUT = 600   # U48/P65: Agora parity — Constants.
                                    # IMAGE_GENERATION_TIMEOUT_MS is
                                    # 600_000L; gpt-image-1 high quality
                                    # legitimately runs minutes. 180s cut
                                    # off slow-but-valid generations.
                                    # P26 heartbeats keep the chain warm.
F17_SPEECH_TIMEOUT = 90
F17_DL_TIMEOUT = 60
F17_CF_BASE = "https://api.cloudflare.com/client/v4"
# providers whose chat base URL is known to serve these endpoints too
_F17_CURRENT_IMAGE = ("openai", "together", "custom")
_F17_CURRENT_SPEECH = ("openai", "together", "custom", "featherless", "gemini", "openrouter", "groq", "mistral", "chutes")

def _f17_media_max():
    """Owner-decided transport cap (K80 ruling: owner settings, not hard
    code). Stored on the owner row exactly like oauth_redirect_base; the
    clamp is anti-fat-finger, not policy. Timeouts stay hardcoded - those
    are 'when to give up on a deaf provider', not capacity limits."""
    try:
        mb = int(float(str(get_setting("mediagen_max_mb", "", DAEMON_OWNER) or "").strip() or 25))
    except (TypeError, ValueError):
        mb = 25
    return min(max(mb, 1) * 1024 * 1024, F17_MEDIA_CEIL)

# Pictures: title, address, models. Featherless, Groq, Mistral, Chutes and Anthropic have no such endpoint.
_F17_PICTURES = {
    "openai": ("OpenAI", "https://api.openai.com/v1", ("gpt-image-1", "gpt-image-1-mini")),
    "together": ("Together", "https://api.together.xyz/v1", ("black-forest-labs/FLUX.1-schnell", "black-forest-labs/FLUX.1.1-pro")),
    "gemini": ("Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", ("imagen-4.0-generate-001",)),
}


def _f17_services(modality):
    return _F17_PICTURES if modality == "imagegen" else _SAY_CLOUD


def _f17_mode(modality, username):
    m = str(get_setting(modality + "_mode", "off", username) or "off").strip().lower()
    return m if m in ("off", "current", "custom") or m in _f17_services(modality) else "off"

def _f17_unconfigured(username):
    """Tool-visibility hook: mode=off hides the tool from the agent entirely
    (remove-only, sits alongside _tools_disabled_list in effective_tool_names)."""
    out = set()
    if _f17_mode("imagegen", username) == "off":
        out.add("generate_image")
    if _f17_mode("audiogen", username) == "off":
        out.add("generate_speech")
    return out

class _F17NoRedirect(_f17_ur.HTTPRedirectHandler):
    # P1-C/L4 (round-2 audit): provider image URLs are fetched exactly once.
    # A redirect is a polite 'no' - following it would re-validate nothing.
    # NOTE: raise ValueError, NOT urllib.error.HTTPError - this block aliases
    # urllib.request as _f17_ur and _f17_ur.error does not exist as an attr.
    # P1-D/D2 (round-3 audit, PROVEN): the old class overrode http_error_301/
    # 302/303/307 but NOT http_error_308 - urllib has carried http_error_308
    # since 3.11, and the INHERITED parent version followed 308s straight
    # through the L4 fence. Hook redirect_request instead: every
    # http_error_3xx funnels through it, so any current or future 3xx code is
    # refused for free (the exact shape _P1cRedirectGuard got right). Keep
    # raising ValueError, not HTTPError - this block aliases urllib.request
    # as _f17_ur and _f17_ur.error does not exist as an attr.
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ValueError("redirects are refused for provider image URLs")


_f17_dl_opener = _f17_ur.build_opener(_F17NoRedirect())   # kept for importers of the block; no longer dialed
_F17_DL_PINNED = [None]
def _f17_dl_pinned_opener():
    """AUDIT/F16: the provider-named image URL is vetted by _f17_guard_base and
    was then fetched through a plain opener that resolved the host AGAIN - the
    DNS-rebinding window P1-J/H09 closed on every other door. Same pinned
    public-only connection class as the media POST; redirects still refused.
    Lazy: _p1j_build_opener is defined further down the file."""
    if _F17_DL_PINNED[0] is None:
        _F17_DL_PINNED[0] = _p1j_build_opener(_F17NoRedirect(), "public")
    return _F17_DL_PINNED[0]


def _f17_guard_base(base):
    """SSRF gate for USER-SUPPLIED base URLs. https-only; no loopback,
    RFC1918, link-local (the 169.254 metadata door), ULA, or .local; and DNS
    answers are checked too (fail closed on resolution errors). Hardcoded
    vendor endpoints (Cloudflare) skip this - they are not user input."""
    try:
        u = _f17_up.urlparse(str(base).strip())
        host = (u.hostname or "").strip("[]").lower()
        if u.scheme != "https" or not host:
            return "base URL must be a full https:// URL"
        if host == "localhost" or host.endswith((".local", ".internal", ".localhost")):
            return "base URL may not point at internal hostnames"
        def bad(ip):
            # P1-A/M1: is_global IS the whole fence here - private, loopback,
            # link-local, reserved, multicast, unspecified AND CGNAT 100.64/10
            # (which is_private missed on this Python - proven, 3.13.5).
            return not ip.is_global
        try:
            if bad(_f17_ip.ip_address(host)):
                return "base URL may not point at a private/internal address"
        except ValueError:
            pass
        try:
            infos = _f17_sock.getaddrinfo(host, None)
        except Exception:
            return "base URL does not resolve (refusing to guess)"
        for info in infos:
            try:
                if bad(_f17_ip.ip_address(info[4][0])):
                    return "base URL resolves to a private/internal address"
            except ValueError:
                return "base URL resolves to something I do not trust"
        return None
    except Exception as e:
        return "base URL malformed: %s" % type(e).__name__

def _f17_http(url, body_bytes, headers, timeout, max_bytes):
    """One POST, capped response. Returns (bytes, None) or (None, err)."""
    req = _f17_ur.Request(url, data=body_bytes, headers=headers)
    try:
        with _f17_post_opener().open(req, timeout=timeout) as r:   # P1-G/R
            raw = r.read(max_bytes + 1)
    except _f17_ur.HTTPError as e:
        try:
            snippet = e.read(4097).decode("utf-8", "replace")[:300]   # P1-I/S17
        except Exception:
            snippet = ""
        return None, "provider returned HTTP %d%s" % (e.code, (": " + snippet) if snippet else "")
    except Exception as e:
        return None, "provider unreachable: %s" % type(e).__name__
    if len(raw) > max_bytes:
        return None, "provider response exceeded %d bytes" % max_bytes
    return raw, None

def _f17_headers(key):
    return {"Authorization": "Bearer " + key, "Content-Type": "application/json",
            "Accept": "application/json", "User-Agent": F17_UA}

def _f17_resolved(modality, username):
    """Resolve mode into (base, key, kind, model, err). current reuses the
    chat provider door; custom uses own fields; kind cloudflare is fixed."""
    mode = _f17_mode(modality, username)
    model = str(get_setting(modality + "_model", "", username) or "").strip()
    if mode == "off":
        return None, None, None, None, ("%s is turned off - enable it in Settings > Media generation first" % modality.replace("gen", " generation"))
    if mode == "custom":
        kind = str(get_setting(modality + "_kind", "openai", username) or "openai").strip().lower()
        key = str(get_setting("model_key_media", "", username) or "")
        if not key:
            return None, None, None, None, "media API key not set - open Settings > Media generation and paste one"
        if kind == "cloudflare":
            if modality != "imagegen":
                return None, None, None, None, "Cloudflare Workers AI serves images only - pick OpenAI-compatible kind for speech"
            acct = str(get_setting("imagegen_cf_account", "", username) or "").strip()
            if not _f17_re.fullmatch(r"[0-9a-f]{32}", acct):
                return None, None, None, None, "Cloudflare account id missing/malformed (32 hex chars) - Settings > Media generation"
            if not model:
                return None, None, None, None, "set an image model id, e.g. @cf/black-forest-labs/flux-1-schnell"
            return F17_CF_BASE + "/accounts/" + acct, key, "cloudflare", model, None
        if kind != "openai":
            return None, None, None, None, "unknown media provider kind %r" % kind
        base = str(get_setting(modality + "_base", "", username) or "").strip().rstrip("/")
        if not base:
            return None, None, None, None, "custom media base URL missing - Settings > Media generation"
        err = _f17_guard_base(base)
        if err:
            return None, None, None, None, err
        if not model:
            return None, None, None, None, "set a media model id for the custom provider"
        return base, key, "openai", model, None
    if mode != "current":
        service = _f17_services(modality)[mode]
        key = str(get_setting("model_key_" + mode, "", _family_source(username)[0]) or "")
        if not key:
            return None, None, None, None, "no API key for %s - paste one in Settings > AI model" % service[0]
        return service[1], key, "openai" if modality == "imagegen" else service[2], model or service[-1][0], None
    # current: reuse the chat provider door
    cfg, err = model_config(username)
    if err:
        return None, None, None, None, err
    prov = cfg.get("provider")
    allowed = _F17_CURRENT_IMAGE if modality == "imagegen" else _F17_CURRENT_SPEECH
    if prov not in allowed:
        return None, None, None, None, ("your chat provider (%s) does not serve %s endpoints - switch this modality to Custom mode with a provider that does" % (prov, "image generation" if modality == "imagegen" else "audio/speech"))
    if not model and prov in _f17_services(modality):
        model = _f17_services(modality)[prov][-1][0]
    if not model:
        return None, None, None, None, "set a media model id (Settings > Media generation) - the chat model id is not reused for media"
    err = _f17_guard_base(cfg["base"])
    if err:  # only relevant when the chat provider IS a custom URL
        return None, None, None, None, err
    if modality == "audiogen" and prov in _SAY_CLOUD:
        return _SAY_CLOUD[prov][1], cfg["key"], _SAY_CLOUD[prov][2], model, None
    return cfg["base"], cfg["key"], "openai", model, None

def _f17_sniff(raw, default_ext):
    if raw[:8] == b"\x89PNG\r\n\x1a\n":
        return "png", "image/png"
    if raw[:3] == b"\xff\xd8\xff":
        return "jpg", "image/jpeg"
    if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
        return "webp", "image/webp"
    if raw[:6] in (b"GIF87a", b"GIF89a"):
        return "gif", "image/gif"
    return default_ext, None

def _f17_gen_image(username, args, conv_id, files_sink):
    prompt = str((args or {}).get("prompt") or "").strip()
    if not prompt:
        return "Error: generate_image needs a prompt"
    if len(prompt) > 4000:
        prompt = prompt[:4000]
    base, key, kind, model, err = _f17_resolved("imagegen", username)
    if err:
        return "Error: " + err
    cap = _f17_media_max()
    size = str((args or {}).get("size") or "").strip()
    if not _f17_re.fullmatch(r"\d{2,5}x\d{2,5}", size):
        size = str(get_setting("imagegen_size", "1024x1024", username) or "1024x1024")
    if kind == "cloudflare":
        url = base + "/ai/run/" + _f17_up.quote(model, safe="@/")  # LIVE PROBE 2026-09-22: CF v4 router 404s (err 7000) on percent-encoded model paths - @cf/... must stay literal
        body = _f17_j.dumps({"prompt": prompt}).encode()
        raw, err = _f17_http(url, body, _f17_headers(key), F17_IMAGE_TIMEOUT, cap)
        if err:
            return "Error: " + err
        try:
            d = _f17_j.loads(raw.decode("utf-8", "replace"))
            if not d.get("success"):
                errs = d.get("errors") or []
                return "Error: Cloudflare rejected the request: %s" % _f17_j.dumps(errs)[:300]
            b64 = (d.get("result") or {}).get("image") or ""
            raw = _f17_b64.b64decode(b64)
        except Exception as e:
            return "Error: unexpected Cloudflare response (%s)" % type(e).__name__
    else:
        url = base + "/images/generations"
        body = _f17_j.dumps({"model": model, "prompt": prompt, "size": size, "n": 1}).encode()
        raw, err = _f17_http(url, body, _f17_headers(key), F17_IMAGE_TIMEOUT, cap)
        if err:
            return "Error: " + err
        try:
            d = _f17_j.loads(raw.decode("utf-8", "replace"))
            first = (d.get("data") or [{}])[0]
        except Exception:
            return "Error: media provider returned non-JSON (is the base URL an OpenAI-compatible API?)"
        b64 = first.get("b64_json") or ""
        if b64:
            try:
                raw = _f17_b64.b64decode(b64)
            except Exception:
                return "Error: provider b64_json did not decode"
        elif first.get("url"):
            # P1-C/L4 (round-2 audit): a hostile BYOK media base can name ANY
            # URL in the provider result. Same fence as the base URL itself
            # (https + is_global + DNS fail-closed), redirects refused, and
            # the read stays cap+1 so an over-cap body fails without buffering.
            _dlu = str(first["url"] or "")
            _dlg = _f17_guard_base(_dlu)
            if _dlg:
                return "Error: provider image URL refused: %s" % _dlg
            dl = _f17_ur.Request(_dlu, headers={"User-Agent": F17_UA})
            try:
                with _f17_dl_pinned_opener().open(dl, timeout=F17_DL_TIMEOUT) as r:  # AUDIT/F16
                    raw = r.read(cap + 1)
            except Exception as e:
                return "Error: image URL download failed: %s" % type(e).__name__
            if len(raw) > cap:
                return "Error: image exceeded size cap on download"
        else:
            return "Error: provider returned no image data"
    if not raw:
        return "Error: provider returned an empty image"
    ext, mime = _f17_sniff(raw, "png")
    return _f17_deliver("generated-" + uuid.uuid4().hex[:8] + "." + ext, raw,
                        mime or "image/" + ext, "image", username, conv_id, files_sink)

def _f17_gen_speech(username, args, conv_id, files_sink):
    text = str((args or {}).get("text") or "").strip()
    if not text:
        return "Error: generate_speech needs text"
    if len(text) > 4000:
        text = text[:4000]
    base, key, kind, model, err = _f17_resolved("audiogen", username)
    if err:
        return "Error: " + err
    voice = str((args or {}).get("voice") or "").strip()
    if not _f17_re.fullmatch(r"[A-Za-z0-9_.:/ -]{1,80}", voice):
        voice = str(get_setting("audiogen_voice", "", username) or "")
    raw, err = _say(kind, base, key, model, voice, text)
    if err:
        return "Error: " + err
    ext, mime = _say_kind(raw)
    return _f17_deliver("speech-" + uuid.uuid4().hex[:8] + "." + ext, raw, mime, "audio", username, conv_id, files_sink)

def _f17_deliver(name, raw, mime, kind, username, conv_id, files_sink):
    """Store bytes as an agent attachment on this conversation (F15 contract:
    files_sink chip + attachments row; conv-owner guard is defense in depth)."""
    if conv_id is None:
        return "Error: media tools only work inside a chat turn"
    if files_sink is None:
        return "Error: nowhere to deliver (internal)"
    if len(files_sink) >= MAX_ATTACH_PER_MSG:
        return "Error: max %d files per reply" % MAX_ATTACH_PER_MSG
    with sqlite3.connect(str(DB_PATH)) as c:
        c.row_factory = sqlite3.Row
        crow = c.execute("SELECT user_id FROM conversations WHERE id=?", (conv_id,)).fetchone()
    if crow is None or crow["user_id"] != username:
        return "Error: conversation not yours (internal guard)"
    cdir = UPLOADS_DIR / conv_id
    cdir.mkdir(parents=True, exist_ok=True)
    dst = cdir / name
    dst.write_bytes(raw)
    _p1i_owner_only_file(dst)   # P1-I/S09
    att_id = str(uuid.uuid4())
    with sqlite3.connect(str(DB_PATH)) as c:
        c.execute("INSERT INTO attachments (id, conv_id, name, stored_name, mime, size, source, kind, ts)"
                  " VALUES (?,?,?,?,?,?,?,?,?)",
                  (att_id, conv_id, name, name, mime, len(raw), "agent", kind, time.time()))
        c.commit()
    files_sink.append({"id": att_id, "name": name, "stored_name": name,
                       "mime": mime, "size": len(raw), "kind": kind})
    log.info("F17 media: %s -> conv %s (%s, %d bytes)", name, conv_id, kind, len(raw))
    return "Generated %s (%s, %d bytes) - delivered to this chat as an attachment." % (name, kind, len(raw))

def execute_f17_tool(name, args, username, conv_id=None, files_sink=None):
    if username is None:
        return "Error: no user context for media tool call"
    if not _f14_privileged(username):
        return "Error: %s requires owner/admin role" % name
    if name == "generate_image":
        return _f17_gen_image(username, args, conv_id, files_sink)
    if name == "generate_speech":
        return _f17_gen_speech(username, args, conv_id, files_sink)
    return "Error: unknown media tool %r" % name
# F17-END
# F18-BEGIN
