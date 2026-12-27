# The first start. A part of NOIR: noir.py says how the parts belong together.

# ============================================================================
# F19 BEGIN (first-boot setup wizard + NOIR public help. K80 ruling
# 2026-09-23: lives IN the daemon, opens only while the registry holds zero
# accounts, welded shut by the first account's existence - never by a flag.
# Steps: mandatory AI-authority risk acceptance -> owner creation ->
# model/key -> optional extras. The installer phase just opens this page.
# Public help: the static Help Center pages are readable with no session
# (they contain zero instance data); the per-user Instance Logs page stays
# session-gated. NOIR-HELP.md = single-file download of every static topic.)
# ============================================================================
import hashlib as _f19_hashlib  # F18 scar honored: this block owns its imports
import json as _f19_json
import html as _f19_html
from threading import Lock as _f19_Lock
import secrets as _f19_secrets  # R9-B4/N1: one-time setup token (block owns its imports, F18 scar)
import urllib.parse as _f19_up  # R9-B4: ?t= token read
from datetime import datetime as _f19_dt, timezone as _f19_tz  # U33 scar: block owns EVERY named symbol - core imports datetime but NOT timezone; a bare timezone here NameErrors straight into a silent try/except

_SETUP_RISK_TEXT = """THE THINGS YOU ARE AGREEING TO, IN PLAIN LANGUAGE

1. This daemon runs as a real program with real permissions on this machine.
   The owner and admin tiers can be given tools - shell, files, scheduled
   tasks, credentials vault, connectors - that the agent then uses WITHOUT
   asking you again mid-turn. Approving the agent's authority is approving
   what it decides to do with it.
2. Scheduled tasks run unattended. A task you wrote at noon runs at midnight
   with the same tools and the same trust as if you were watching.
3. Your conversations are sent to the model provider YOU configure (BYOK).
   The prompts and memory files that describe you travel there. Choose an
   endpoint you trust; that endpoint is a copy of your data you do not hold.
4. Secrets use a vault: sealed ciphertext the daemon can use but never show.
   Its master key can live on a second machine (recommended). WITHOUT that
   key server, the key file sits on the same machine as the data - whoever
   roots this box roots everything in it. That blast radius is stated here
   on purpose; running without a key server is YOUR security decision,
   made knowingly.
5. No system here is magic. Root on this box is the documented bottom of
   every trust story above. Keep it that way: firewall, updates, and a
   key server are the difference between a home and a host.

By creating the owner account below you state that you read this, you
understand the agent acts on its own once trusted, and you accept these
consequences as the operator."""
_F19_RISK_SHA = _f19_hashlib.sha256(_SETUP_RISK_TEXT.encode("utf-8")).hexdigest()
_F19_LOCK = _f19_Lock()  # serializes the zero-registry weld check + insert
# T-C13/R10-10: door slugs that collide with routes. Own-slug prefix stripping
# (T-A6) turned a collision into a broken account (agent "Settings" can never
# open /settings; agent "API" gets HTML for every absolute /api/ call).
_RESERVED_SLUGS = frozenset(("api", "share", "shares", "help", "static", "setup",
                             "login", "signup", "logout", "oauth", "update", "v1",
                             "settings", "vault-key", "health", "sw-js", "mara",
                             "cairn", "manifest-webmanifest"))
def _slug_reserved(slug):
    return slug in _RESERVED_SLUGS or slug.startswith("share-")

_SETUP_TOKEN = None  # R9-B4/N1: one-time first-boot claim token (non-loopback bind only)
def _f19_no_owner():
    # R9-B4: the weld predicate is "no ACTIVE OWNER", not "no rows". One
    # anonymous signup used to weld /setup shut forever on a fresh box. Any DB
    # error returns False: the wizard must not open a second owner-creation
    # window just because the registry blipped (same fail-closed stance as the
    # old empty-registry weld), and a broken registry fails loudly in the
    # step-1 transaction anyway.
    try:
        with _reg_db() as db:
            return db.execute("SELECT COUNT(*) FROM users WHERE role='owner' AND status='active'").fetchone()[0] == 0
    except Exception:
        return False
_F19_PROXY_HEADERS = ("X-Forwarded-For", "X-Forwarded-Host", "X-Forwarded-Proto",
                      "Forwarded", "X-Real-IP", "CF-Connecting-IP", "True-Client-IP",
                      "X-Cairn-Slug")
def _f19_direct_local(h):
    """R10-01: the ONLY token-free claim is a browser on this box talking
    straight to the socket: loopback peer, loopback Host, and none of the
    headers a reverse proxy or tunnel adds. A loopback BIND proves nothing -
    the documented Caddy front and every tunnel forward from loopback."""
    try:
        if h.client_address[0] not in ("127.0.0.1", "::1", "::ffff:127.0.0.1"):
            return False
        if any(h.headers.get(k) for k in _F19_PROXY_HEADERS):
            return False
        host = (h.headers.get("Host") or "").strip().lower()
        host = host[1:].split("]", 1)[0] if host.startswith("[") else host.rsplit(":", 1)[0]
        return host in ("localhost", "127.0.0.1", "::1")
    except Exception:
        return False
def _f19_setup_token_init():
    """main(): mint while no ACTIVE owner exists, on EVERY bind (R10-01).
    Printed once to the journal and kept 0600 at STATE/setup-token."""
    global _SETUP_TOKEN
    if _f19_no_owner():
        _SETUP_TOKEN = _f19_secrets.token_urlsafe(24)
        try:
            _fd = os.open(str(STATE / "setup-token"),
                          os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(_fd, "w") as _fh:
                _fh.write(_SETUP_TOKEN + "\n")
        except OSError:
            pass
        # AUDIT/B2: the old line said "no token needed there" - true for
        # RENDERING the page on-box, false for the claim since R11-01. Print
        # the full link so the token rides into the claim by itself.
        log.warning("SETUP TOKEN (first boot, one use): %s - open http://127.0.0.1:%d/setup?t=%s "
                    "on this machine, or <your front>/setup?t=<token> (the owner claim always "
                    "needs the token; the wizard also offers a field to paste it)",
                    _SETUP_TOKEN, PORT, _SETUP_TOKEN)
def _f19_setup_token_ok(presented, h=None, claim=False):
    # R11-01: a reverse proxy (stock nginx `proxy_pass` with no
    # `proxy_set_header Host`) rewrites Host to the loopback upstream, so
    # _f19_direct_local cannot tell a same-host browser from a same-host
    # proxy - the loopback-Host "direct" signal is forgeable from the wire.
    # The CLAIM therefore ALWAYS needs the token (claim=True); the on-box
    # console prints it and the /setup?t=<token> link the console shows
    # carries it into this POST automatically. The page GET (claim=False)
    # may still render token-free on a direct-local hit - it exposes no
    # secret, only the form.
    if not claim and h is not None and _f19_direct_local(h):
        return True
    if _SETUP_TOKEN is None:
        if not _f19_no_owner():
            return False              # wizard closed: nothing to claim
        _f19_setup_token_init()       # owner vanished at runtime: re-arm, never fail open
    return (isinstance(presented, str) and _SETUP_TOKEN is not None
            and hmac.compare_digest(presented.encode(), _SETUP_TOKEN.encode()))
def _f19_token_from_req(h):
    # Accept ?t=<token> on setup requests (the wizard page forwards it; curl
    # can use it too). Malformed query = empty string = fail closed.
    try:
        return (_f19_up.parse_qs(_f19_up.urlparse(h.path).query).get("t") or [""])[0]
    except Exception:
        return ""

def _f19_setup_page():
    opts = "".join('<option value="%s">%s</option>' % (_f19_html.escape(p[0]), _f19_html.escape(p[1]))
                   for p in MODEL_PROVIDERS)
    return (WEB_UI_SETUP
            .replace("__PROVIDERS__", opts)
            .replace("__RISK_TEXT__", _f19_html.escape(_SETUP_RISK_TEXT))
            .replace("__RISK_SHA__", _F19_RISK_SHA))

def _f19_setup_owner(h):
    global _SETUP_TOKEN
    # The only account-creation path that answers to an anonymous visitor,
    # open only while NO ACTIVE OWNER exists (R9-B4). On a non-loopback first
    # boot it also needs the one-time journal token (N1). Everything else
    # about account lifecycle stays behind signup+approval.
    if not _rate_allow("setup|" + _client_ip(h), 6, 2):
        h._json(429, {"error": "too many attempts - slow down"})
        return
    body = h._read_body(16384)
    if body is None:
        return
    try:
        body = _f19_json.loads(body)
    except Exception:
        h._json(400, {"error": "invalid JSON body"})
        return
    if not isinstance(body, dict):
        h._json(400, {"error": "JSON body must be an object"})
        return
    if not _f19_setup_token_ok(body.get("setup_token") or _f19_token_from_req(h), h, claim=True):
        # R11-01: the claim always needs the token - a reverse proxy makes a
        # remote request indistinguishable from an on-box browser at the HTTP
        # layer, so "looks local" can never be trusted to mint the owner. The
        # token is printed to the daemon console/journal on first boot and the
        # /setup?t=<token> link shown there carries it into this request.
        h._json(403, {"error": "setup token required - it was printed to the daemon console/journal on first boot (also in state/setup-token); open the /setup?t=<token> link shown there"})
        return
    if body.get("risk_ack") is not True or str(body.get("risk_sha") or "") != _F19_RISK_SHA:
        # The ack must reference THIS build's risk text. A stale wizard tab
        # from before a text change cannot ack the new words unseen.
        h._json(409, {"error": "the risk terms changed - reload the wizard and accept the current text", "reload": True})
        return
    username = (body.get("username") or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]{2,31}", username):
        h._json(400, {"error": "username: 3-32 chars, letters/digits/hyphen, no leading hyphen"})
        return
    password = body.get("password") or ""
    if len(password) < 14:
        h._json(400, {"error": "password: minimum 14 characters"})
        return
    display_name = re.sub(r"[\x00-\x1f\x7f]", "", (body.get("display_name") or username).strip())[:64]
    agent_name = (body.get("agent_name") or "").strip()
    slug = re.sub(r"[^a-z0-9]+", "-", agent_name.lower()).strip("-")
    if not agent_name or len(agent_name) > 32 or not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,30}", slug):
        h._json(400, {"error": "agent name: 1-32 chars; door needs 2-31 chars, lowercase letters/digits/hyphen"})
        return
    if _slug_reserved(slug):
        h._json(400, {"error": "agent name %r would take the reserved door /%s/ - pick another name" % (agent_name, slug)})
        return
    with _F19_LOCK:
        with _reg_db() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
            except Exception:
                h._json(503, {"error": "registry busy - try again in a moment"})
                return
            try:
                n = db.execute("SELECT COUNT(*) FROM users WHERE role='owner' AND status='active'").fetchone()[0]
                if n:
                    # The weld, re-checked inside the transaction (R9-B4: the
                    # owner predicate - a pending signup row must NOT block the
                    # claim): two racing browsers cannot both mint an owner.
                    db.execute("ROLLBACK")
                    h._json(403, {"error": "this instance is already initialized - the wizard is closed; the owner account exists, use the login page"})
                    return
                uid = str(uuid.uuid4())
                salt = os.urandom(16).hex()
                db.execute(
                    "INSERT INTO users (id, username, display_name, agent_name, slug, role, status, salt, pw_hash, created_at, approved_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (uid, username, display_name, agent_name, slug, "owner", "active",
                     salt, _hash_pw(password, salt), time.time(), time.time()))
                db.commit()
            except Exception as e:
                try:
                    db.execute("ROLLBACK")
                except Exception:
                    pass
                h._json(500, {"error": "owner creation failed: " + type(e).__name__})
                return
    # Paper trail: which risk text, acknowledged when. Never the password.
    try:
        set_setting("risk_ack", _F19_RISK_SHA[:16] + "|" + _f19_dt.now(_f19_tz.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), username)
    except Exception:
        pass
    log_event(username, "setup.owner_created", role="owner", risk_sha=_F19_RISK_SHA[:12])
    # R1: this instance's owner just STARTED existing. Promote the module global from
    # whatever pre-wizard resolution happened (neutral placeholder / empty registry) to
    # the human who just finished the wizard, then refresh import-time artifacts.
    if globals().get("DAEMON_OWNER") != username:
        globals()["DAEMON_OWNER"] = username
        try:
            migrate_memory_namespaces()   # idempotent; no-op unless flat files await
        except Exception:
            log.exception("R1: post-wizard memory migration failed (non-fatal)")
        reload_identity()                 # SYSTEM_PROMPT + _SP_CACHE re-derived
        log.info("R1: DAEMON_OWNER promoted to wizard owner %r", username)
    _SETUP_TOKEN = None  # N1: one use - the claim is spent the moment an owner exists
    try:
        os.unlink(str(STATE / "setup-token"))
    except OSError:
        pass
    tok = session_create(username, slug, uid)
    h._json(200, {"ok": True, "username": username, "role": "owner",
                  "message": "owner created - the wizard is now closed"}, cookie=_session_cookie(tok, h._cookie_secure()))

# The event log has a CLOSED catalog (log_event drops unknown codes silently,
# by design). A slice that invents an event code must register it here or the
# paper trail it promises does not exist.
LOG_CATALOG["setup.owner_created"] = ("basic", "info", "Owner account created by the first-boot wizard (wizard is now closed)", "role, risk_sha")
LOG_CATALOG["vault.key_created"] = ("basic", "info", "Vault master key generated by the lockbox step (key bytes are NEVER recorded)", "scope")
LOG_CATALOG["vault.key_skipped"] = ("basic", "info", "Owner chose lockbox-off at setup; vault stays 503 until a key exists", "-")
LOG_CATALOG["vault.key_adopted"] = ("basic", "info", "Owner adopted an existing 4096-byte key file via the lockbox check (path recorded, bytes NEVER recorded)", "path")

# ---- F19 public help: two new static topics (generic, no topology) --------
HELP_INDEX.append(("hardening", "Make the server safer", "a checklist for the machine that NOIR runs on"))
HELP_BODIES["hardening"] = """
<ol>
<li><b>Only NOIR's proxy talks to NOIR.</b> NOIR listens on 127.0.0.1 unless you change <code>NOIR_HOST</code>. Put Caddy or nginx in front, with <a href="help/tls">HTTPS</a>.</li>
<li><b>Close the firewall.</b> Let in only what you need, normally 443, and that only from your network and your VPN.</li>
<li><b>From outside, use a <a href="help/remote">VPN</a>.</b> The only port that a home server may need to open is the one for group chats with people outside.</li>
<li><b>A user of its own.</b> Run NOIR as a user without administrator rights. Commands of your agent have the rights of this user. NOIR makes sure that only this user can read its files.</li>
<li><b>A <a href="help/signin">second step</a></b> for every account, or a passkey.</li>
<li><b>The <a href="help/lockbox">vault key</a> away from the server,</b> on a second machine or a USB stick.</li>
<li><b>An encrypted disk,</b> if somebody could take the machine.</li>
<li><b><a href="help/backup">Automatic backups</a></b> with a copy somewhere else.</li>
<li><b>Leave <a href="help/updates">security updates</a> on.</b></li>
</ol>
<h2>What NOIR does by itself</h2>
<p>It slows down password guessing, stores only fingerprints of sign-ins, refuses requests that come from other web sites, does not let normal accounts reach addresses inside your network, never sends a key to another address after a redirect, and checks the signature of every update.</p>
"""
HELP_INDEX.append(("lockbox", "The vault key", "where the key for your saved passwords can be, and what each place protects against"))
HELP_BODIES["lockbox"] = """
<p>Your <a href="help/vault">saved passwords</a> are encrypted with one key, a file of 4096 bytes. The owner chooses its place on the page <a href="vault-key">Vault key</a>.</p>
<h2>Places for the key</h2>
<table><tr><th>Place</th><th>Good to know</th></tr>
<tr><td>A second machine that puts it into <code>/run/cairn-vault.key</code> at each start</td><td>Safest. The file is only in memory, so it is gone after a restart until it is put there again.</td></tr>
<tr><td>A USB stick</td><td>Safe while the stick is out. Make a copy on a second stick: without the key, saved passwords cannot be opened.</td></tr>
<tr><td><code>vault.key</code> beside the data</td><td>Easiest. It protects a stolen database or backup, but not against somebody who controls the server.</td></tr></table>
<h2>Which one NOIR uses</h2>
<ol>
<li>The file in the variable <code>VAULT_KEY_PATH</code>. If this is set, no other place counts.</li>
<li>The place that you chose on the page, which NOIR notes in <code>vault-key-path.conf</code>.</li>
<li><code>/run/cairn-vault.key</code></li>
<li><code>vault.key</code> beside the data</li>
</ol>
<p>NOIR reads the file each time it needs it. When you pull out the stick, everything that needs the key stops at once, and the rest goes on.</p>
<h2>Make a key yourself</h2>
<pre>head -c 4096 /dev/urandom > /run/cairn-vault.key
chmod 600 /run/cairn-vault.key</pre>
<p>Then open the page and check that place. Keep a copy in a safe: NOIR has no way to replace a lost key, and backups do not contain it.</p>
"""
def _f19_help_md():
    # Single-file NOIR-HELP.md, generated live from the same topic bodies the
    # Help Center serves, so the download can never drift from the running
    # build. Bodies are authored HTML-lite; markdown readers render it fine.
    # The per-user Instance Logs page is intentionally absent: it is data,
    # not documentation.
    parts = ["# NOIR - Help", "",
             "> Generated live from build v" + VERSION + " // " + BUILD_SERIES + " // " + BUILD_NAME + ".",
             "> This file and the help pages in NOIR are generated from the same text; they cannot disagree.",
             "> The Instance Logs page is not here: it shows one account's own data, not documentation.",
             ""]
    for _s, _t, _d in HELP_INDEX:
        if _s == "logs":
            continue
        parts.append("\n---\n\n## " + _t + "\n")
        parts.append(re.sub(r"(?s)<(script|style)>.*?</\1>", "", HELP_BODIES.get(_s, "")).strip())
    return "\n".join(parts) + "\n"
# F19 END

WEB_UI_SETUP = _web("setup.html")



NOIR_EXPORT_VERSION = 4
# P1-I/S04 (round-9): these two are EXACT names, not prefixes - the manifest
# tells the truth now: no live credential leaves in a plain .cairn archive.
EXPORT_SECRET_PREFIXES = ("model_key_", "search_key_")
