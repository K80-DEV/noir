# Titles of chats, and the log for the owner. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# F16 auto-titles (K80 canon 08:28 CDT 2026-09-22; parity-doc shortlist item).
# Conversations are BORN with the first 50 chars of the first message as
# title - that snippet is the floor and the fallback. The upgrade is ONE
# provider call after the FIRST assistant reply only, on the user's own BYOK
# model (no extra key, no new provider), output capped at 24 tokens.
# Silent-failure contract: every path out of _f16_title is either a clean
# title or "" - the snippet survives any provider hiccup, and the turn itself
# is never at risk (callers wrap too; belt AND suspenders). Threading scar:
# the daemon core owns `from threading import ...` selectively, so F16 owns
# its own import.
# ---------------------------------------------------------------------------
import re as _f16_re
import urllib.request as _f16_url
from threading import Thread as _f16_Thread

F16_MAX_TOKENS = 64  # NOTHINK-20261022: was 24 - Flash-Next spent all 24 on
# reasoning and returned content=null (live repro 22:40Z, finish=length). 64
# fits a real title AND a short think-tax on engines that ignore the flag.
F16_TIMEOUT = 15
F16_JOIN = 2.5
F16_MAXLEN = 60
_F16_TRIM = " \t\r\n\"'`.*:;_!?-\u2014\u00b7\u201c\u201d\u2018\u2019"
_F16_PREFIX_RE = _f16_re.compile(r"^(title|conversation|subject)\s*[:\-]\s*", _f16_re.I)


def _f16_clean(raw):
    """Model output -> safe single-line display title, or ""."""
    if not raw:
        return ""
    s = str(raw).strip().splitlines()[0]
    s = _f16_re.sub(r"[\x00-\x1f\x7f]", " ", s)
    s = _f16_re.sub(r"\s+", " ", s).strip(_F16_TRIM)
    s = _F16_PREFIX_RE.sub("", s).strip(_F16_TRIM)
    return s[:F16_MAXLEN].strip(_F16_TRIM)


# U12 (patch20, K80 ask 2026-10-05): title prompt customization (Agora
# TitleGen parity). Blank = house default below; clearing the setting is the
# reset (same shape as S4f9 compaction). Output still passes through
# _f16_clean, so a wild prompt can only produce a wild title, not a crash.
F16_TITLE_PROMPT_DEFAULT = ("Write a title for this conversation: 2-6 words, "
                            "no quotes, no trailing punctuation, no preamble. "
                            "Respond with only the title.")
def title_prompt_for(username):
    if not username:
        return F16_TITLE_PROMPT_DEFAULT
    p = get_setting("title_prompt", "", username)
    p = p.strip() if isinstance(p, str) else ""
    return (p or "")[:2000] or F16_TITLE_PROMPT_DEFAULT
def _f16_title(cfg, user_text, asst_text):
    """One capped completion -> clean title, or "" (never raises).
    cfg is the user's own model_config(); keys never leave this call."""
    try:
        payload = {
            "model": cfg["model"],
            "stream": False,
            "temperature": 0.2,
            "max_tokens": F16_MAX_TOKENS,
            "messages": [
                {"role": "system",
                 "content": title_prompt_for(cfg.get("username"))},
                {"role": "user",
                 "content": ("USER: " + str(user_text or "")[:500]
                             + "\nASSISTANT: " + str(asst_text or "")[:500])},
            ],
        }
        payload["side_job"] = True
        if not cfg.get("native"):
            payload["reasoning_effort"] = "none"
        req = build_model_request(cfg, payload)
        with _provider_urlopen(cfg, req, timeout=F16_TIMEOUT) as resp:  # P1-C/F2
            result = json.loads(_p1h_read(resp, _P1H_PROVIDER_BODY_CAP, "title-gen"))  # P1-H/W
        _usage_note(cfg, cfg["model"], result.get("usage"))
        if cfg.get("native"):
            result = _anthropic_to_oai(result)
        return _f16_clean((result.get("choices") or [{}])[0]
                          .get("message", {}).get("content") or "")
    except Exception as e:
        log.info("F16 title-gen skipped: %s", type(e).__name__)
        return ""


def _f16_gen(cfg, conv_id, user_text, asst_text, box):
    """Thread body: generate, persist to conversations.title, publish via
    box["title"]. Never raises; a late finisher still lands in the DB."""
    try:
        t = _f16_title(cfg, user_text, asst_text)
        if not t:
            # FALLBACK-20261022 (K80 GO): empty completion must never mean
            # "New chat" forever. Snippet of the user's own first message,
            # same cleaner/limit as model output; still empty -> give up.
            t = _f16_clean(user_text)
        if not t:
            return
        with sqlite3.connect(DB_PATH) as db:
            db.execute("UPDATE conversations SET title=? WHERE id=?", (t, conv_id))
            db.commit()
        box["title"] = t
    except Exception as e:
        log.info("F16 gen failed: %s", type(e).__name__)
# F16-END

# LOGS-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
# F4 — instance logs (K80 canon 03:46-03:49 CDT 2026-09-22): OPT-IN ONLY,
# metadata-only, self-only, off=purge, two levels (basic/verbose), sharing =
# the download button. Death rattle (stderr -> journal) stays unconditional:
# this block is the *user-facing* event log, not the daemon's own diagnostics.
# The catalog below is a published transparency contract: every code that is
# ever recorded is listed here, and the clip in _logs_meta_json is the
# mechanical ceiling (no free-text field can exceed 120 chars).
# Block owns its import: the daemon core uses `from threading import
# Event` but never imports the module name itself (caught by byte-identical
# boot test F4-B, 2026-09-22).
import threading

LOG_RETENTION_S = {"1h": 3600, "6h": 21600, "12h": 43200, "24h": 86400, "48h": 172800}
# code: (tier, severity, meaning, fields)  — tier gates recording, severity is display
LOG_CATALOG = {
    "daemon.boot":        ("basic", "info",    "Daemon started (build identity)", "version, series, build_name, build_sha, pid"),
    "daemon.shutdown":    ("basic", "info",    "Daemon shutdown requested", "pid"),
    "auth.login.success": ("basic", "info",    "A login on this account succeeded", "-"),
    "auth.login.failure": ("basic", "warning", "A login on this username failed (no password is ever recorded)", "reason"),
    "auth.password.change": ("basic", "info", "The account password was changed; every session was signed out", "-"),
    "auth.password.change.failure": ("basic", "warning", "A password change attempt failed (old password wrong)", "reason"),
    "auth.logout":        ("basic", "info",    "A session on this account logged out", "-"),
    "secrets.sync.allowed": ("basic", "warning", "The app may sync API keys and connections in one session", "-"),
    "secrets.sync.stopped": ("basic", "info", "The app no longer syncs API keys and connections", "-"),
    "secrets.sync.refused": ("basic", "warning", "Key sync was asked for with a wrong password", "reason"),
    "secrets.sync.changed": ("basic", "info", "The app changed API keys or connections (no value is ever recorded)", "count"),
    "auth.signup":        ("basic", "info",    "Account created via signup (awaits approval)", "-"),
    "invite.create":      ("basic", "info",    "Owner created an invite (the code itself is never recorded)", "kind, role"),
    "invite.revoke":      ("basic", "info",    "Owner revoked or deleted an invite", "-"),
    "invite.redeemed":    ("basic", "info",    "A signup redeemed an invite code (provenance tagged, never the code)", "kind"),
    "chat.turn.done":     ("basic", "info",    "A chat turn completed", "duration_ms, tool_calls, est_tokens, chars_out"),
    "chat.turn.stopped":  ("basic", "info",    "You stopped a chat turn mid-answer", "duration_ms, chars_out"),
    "chat.turn.error":    ("basic", "warning", "A chat turn failed (exception class name only)", "error_class"),
    "chat.turn.empty":    ("basic", "warning", "Model returned an empty completion (the 14:51 ghost, now documented)", "duration_ms"),
    "chat.build.error":   ("basic", "warning", "Chat context build failed (exception class name only)", "error_class"),
    "settings.change":    ("basic", "info",    "Settings saved (setting NAMES only, never values)", "keys"),
    "tool.call.ok":       ("verbose", "info",    "A tool call completed (name, duration, size - never arguments or results)", "tool, duration_ms, result_bytes, iteration"),
    "tool.call.denied":   ("verbose", "warning", "A tool call was refused by the tier/dispatch guard", "tool, iteration"),
    "tool.call.error":    ("verbose", "warning", "A tool call raised (exception class name only)", "tool, error_class, duration_ms"),
    "connector.saved":    ("basic", "info",    "A connection to a service was saved (never its address or key)", "service"),
    "connector.removed":  ("basic", "info",    "A connection to a service was removed", "service"),
    "connector.permissions": ("basic", "warning", "An account changed what its agent may do with a service", "service"),
    "connector.done":     ("verbose", "info",  "The agent used a connection (name of the action only, no contents)", "service, action, kind"),
    "oauth.step":         ("verbose", "info",    "Connector connect-flow step in the browser (outcome only, no tokens)", "provider, step, ok"),
}
LOG_LEVEL_RANK = {"off": 0, "basic": 1, "verbose": 2}
LOG_NEVER = ("conversation content", "prompts", "model output", "tool arguments",
             "tool results", "vault values", "credentials", "search queries", "passwords", "tokens")
LOG_PROMISE = ("This log records timing and outcomes, never words. Nothing is stored "
               "until you switch it on; switching it off deletes everything. Your "
               "conversations are never part of it at any level. Honest limit: the OS "
               "journal still receives crash tracebacks (boot/shutdown death rattle) - "
               "that channel belongs to root, not to this app, and was never yours to toggle.")
_logs_lock = threading.Lock()
_logs_events_ready = False
_logs_last_prune = {}
_logs_file_handler = None


def _logs_level(username):
    lv = str(get_setting("logs_level", "off", username) or "off").strip().lower()
    return lv if lv in LOG_LEVEL_RANK else "off"


def _logs_retention_s(username):
    r = str(get_setting("logs_retention", "24h", username) or "24h").strip().lower()
    return LOG_RETENTION_S.get(r, 86400)


def _logs_ensure_table(db):
    global _logs_events_ready
    if not _logs_events_ready:
        db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT,"
                   " username TEXT NOT NULL, ts REAL NOT NULL, level TEXT NOT NULL,"
                   " code TEXT NOT NULL, meta TEXT NOT NULL)")
        db.execute("CREATE INDEX IF NOT EXISTS ix_events_user_ts ON events (username, ts)")
        _logs_events_ready = True


def _logs_meta_json(meta):
    # Structural metadata ceiling: numbers pass, every string is flattened and
    # clipped to 120 chars, whole payload clipped to 1000. A fat blob of
    # conversation text cannot ride through a meta field even by bug.
    out = {}
    for k, v in meta.items():
        if isinstance(v, bool) or isinstance(v, (int, float)):
            out[str(k)[:32]] = v
        else:
            out[str(k)[:32]] = str(v).replace("\n", " ").replace("\r", " ")[:120]
    return json.dumps(out, separators=(",", ":"))[:1000]


def log_event(username, code, **meta):
    """The only write door to the event log. Closed catalog (unknown code =
    recorded nowhere), level-gated, and NEVER raises - a broken logger must
    not take down a chat turn."""
    try:
        ent = LOG_CATALOG.get(code)
        if not ent:
            log.warning("log_event: code %r is not in LOG_CATALOG - dropped (register it where the catalog is extended)", code)
            return
        # ── NOIR ledger (SPEC.md T3, Site A, 2026-12-22) ───────────────────
        # Mirror cataloged events into the append-only movement ledger,
        # regardless of the user's log level: the ledger is the record that
        # survives; log_event is the noise filter. kind = catalog code (the
        # closed catalog IS the kind taxonomy). Fail-open: record() never raises.
        try:
            import sys as _sys
            _ldir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger")
            if _ldir not in _sys.path:
                _sys.path.insert(0, _ldir)
            import ledger as _ledger
            if code not in ("tool.call.ok", "tool.call.error"):  # Site B owns the tool lane (T4)
                _ledger.record(username or "system", code, frm="noir-daemon",
                               to="ledger", detail=dict(meta),
                               trace=meta.get("trace"))
        except Exception:
            pass
        if not username:
            return
        lvl = _logs_level(username)
        if lvl == "off" or (ent[0] == "verbose" and lvl != "verbose"):
            return
        now = time.time()
        with _logs_lock, sqlite3.connect(DB_PATH) as db:
            _logs_ensure_table(db)
            db.execute("INSERT INTO events (username, ts, level, code, meta) VALUES (?,?,?,?,?)",
                       (username, now, ent[1], code, _logs_meta_json(meta)))
            # in-place retention pruner, throttled per user
            if now - _logs_last_prune.get(username, 0.0) > 60.0:
                _logs_last_prune[username] = now
                db.execute("DELETE FROM events WHERE username=? AND ts < ?",
                           (username, now - _logs_retention_s(username)))
            db.commit()
    except Exception:
        try:
            log.debug("log_event failed for %s", code, exc_info=True)
        except Exception:
            pass


def _logs_purge(username):
    try:
        with _logs_lock, sqlite3.connect(DB_PATH) as db:
            _logs_ensure_table(db)
            cur = db.execute("DELETE FROM events WHERE username=?", (username,))
            db.commit()
            return cur.rowcount
    except Exception:
        return 0


def _logs_stats(username):
    try:
        with sqlite3.connect(DB_PATH) as db:
            _logs_ensure_table(db)
            r = db.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(meta)),0) FROM events WHERE username=?",
                           (username,)).fetchone()
            return int(r[0]), int(r[1])
    except Exception:
        return 0, 0


def _logs_status_dict(username):
    rows, byt = _logs_stats(username)
    return {"level": _logs_level(username),
            "retention": str(get_setting("logs_retention", "24h", username) or "24h").strip().lower(),
            "rows": rows, "bytes": byt}


def _logs_tail(username, limit=100, after=0):
    try:
        with sqlite3.connect(DB_PATH) as db:
            _logs_ensure_table(db)
            rows = db.execute(
                "SELECT id, ts, level, code, meta FROM events WHERE username=? AND id>?"
                " ORDER BY id DESC LIMIT ?", (username, after, limit)).fetchall()
    except Exception:
        return []
    out = []
    for rid, ts, lvl, code, meta in rows:
        try:
            m = json.loads(meta)
        except Exception:
            m = {}
        out.append({"id": rid, "ts": ts,
                    "iso": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts)),
                    "level": lvl, "code": code, "meta": m})
    return out


def _logs_user_exists(username):
    try:
        return registry_get_user(username) is not None
    except Exception:
        return False


def _logs_file_gate():
    """F4 fate of marahome.log (Mara's lean, shipped reversible): the always-on
    dev file is retired. stderr -> journal is the unconditional death rattle;
    state/marahome.log is (re)opened only while at least one account runs
    Verbose. Root reads the journal either way - documented honest limit."""
    global _logs_file_handler
    try:
        want = False
        with sqlite3.connect(DB_PATH) as db:
            row = db.execute(
                "SELECT COUNT(*) FROM settings WHERE key='logs_level'"
                " AND lower(value)='verbose'").fetchone()
            want = bool(row and row[0])
    except Exception:
        want = False
    try:
        with _logs_lock:
            if want and _logs_file_handler is None:
                _logs_file_handler = logging.FileHandler(str(LOGS / "cairn.log"))
                _logs_file_handler.setFormatter(logging.Formatter(
                    "%(asctime)s %(levelname)s [%(name)s] %(message)s"))
                log.addHandler(_logs_file_handler)
            elif not want and _logs_file_handler is not None:
                log.removeHandler(_logs_file_handler)
                try:
                    _logs_file_handler.close()
                except Exception:
                    pass
                _logs_file_handler = None
    except Exception:
        pass


def _logs_route_get(h):
    u = h._need_user()
    if not u:
        return
    q = dict(_nc_up.parse_qsl(_nc_up.urlsplit(h.path).query))
    try:
        limit = max(1, min(500, int(q.get("limit", "100"))))
    except (TypeError, ValueError):
        limit = 100
    try:
        after = max(0, int(q.get("after", "0")))
    except (TypeError, ValueError):
        after = 0
    st = _logs_status_dict(u["username"])
    st["events"] = _logs_tail(u["username"], limit, after)
    h._json(200, st)


def _logs_route_catalog(h):
    u = h._need_user()
    if not u:
        return
    lv = _logs_level(u["username"])
    cat = []
    for code in sorted(LOG_CATALOG):
        e = LOG_CATALOG[code]
        cat.append({"code": code, "tier": e[0], "severity": e[1], "meaning": e[2],
                    "fields": e[3],
                    "recorded_now": lv != "off" and (e[0] == "basic" or lv == "verbose")})
    h._json(200, {"level": lv,
                  "retention": str(get_setting("logs_retention", "24h", u["username"]) or "24h"),
                  "promise": LOG_PROMISE, "never": list(LOG_NEVER),
                  "retention_choices": list(LOG_RETENTION_S.keys()), "catalog": cat})


def _logs_route_download(h):
    u = h._need_user()
    if not u:
        return
    ev = _logs_tail(u["username"], 50000, 0)   # newest 50k, then chronological below
    ev.reverse()
    lines = [json.dumps({"_header": "marahome-event-export-v1", "username": u["username"],
                         "exported": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())})]
    lines += [json.dumps({"id": e["id"], "ts": e["ts"], "iso": e["iso"], "level": e["level"],
                          "code": e["code"], "meta": e["meta"]}) for e in ev]
    body = ("\n".join(lines) + "\n").encode("utf-8")
    fname = "cairn-events-%s-%s.ndjson" % (
        re.sub(r"[^a-zA-Z0-9-]", "_", u["username"]),
        time.strftime("%Y%m%d-%H%M%S"))
    h.send_response(200)
    h.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
    h.send_header("Content-Disposition", 'attachment; filename="%s"' % _cd_filename(fname))  # P1-E/J
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def _logs_route_purge(h):
    u = h._need_user()
    if not u:
        return
    h._json(200, {"purged": _logs_purge(u["username"])})
# LOGS-END

# HELP-BEGIN  (F13 Help Center - K80 ruling: "a proper help page... with fukk
# explanation of how everything works, functions, security, privacy". Written
# as TRANSLATION from documents we already write (vault datasheet 20260922,
# f4-f12 canon decisions, F4 catalog), not invention. Static, session-gated,
# no user input ever touches these pages. Every sensitive feature gets its
# "what's stored / who can see it / what changes that" card.)
HELP_INDEX = [
    ("start",       "First steps",            "a short tour: chats, models, tools and what to set up first"),
    ("models",      "Models, context and spending", "choosing models, context limits for each of them, long chats and a limit for what they may cost"),
    ("tasks",       "Scheduled tasks",        "work at fixed times, on the server or on your phone, with backup models"),
    ("connectors",  "Connectors",             "about 150 services from mail to your firewall, and what your agent may do with each"),
    ("home-assistant", "Home Assistant",      "connect your home, and which things keep asking"),
    ("app",         "The NOIR app",           "connecting your phone, what is synced, push messages and approvals"),
    ("backup",      "Backup, move and restore", "automatic encrypted backups, a copy in Nextcloud, export and import"),
    ("limits",      "What is private and what is not", "who can see your chats, your files and your passwords"),
    ("vault",       "Saved passwords",        "how passwords and keys are stored, and what your agent can do with them"),
    ("data-home",   "Where your data is",     "the files on the server and the copies that you can turn on"),
    ("logs",        "Logs",                   "what the log records if you turn it on, and what it never records"),
    ("remote",      "Access from outside",    "VPN first, then a proxy, and why not to forward a port"),
    ("tls",         "HTTPS and certificates", "a proxy, NOIR's own certificate or one that you have"),
    ("v1",          "Use NOIR from other apps", "let an app that speaks the OpenAI API chat through your server"),
    ("glossary",    "Glossary",               "the words that NOIR uses"),
]
# The order on the page. A topic that is missing here still shows, at the end.
