# Signing in to Nextcloud, Google and Microsoft. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# F12.1 Nextcloud connector (key server / 'Cloud' share).
# Sealed-secret pattern, canon F12.1: the app password lives ONLY in the vault
# (entry 'nextcloud-apppw'). vault_use() decrypts in-process, hands the
# plaintext to use_fn, and a leak guard refuses to return any use_fn result
# that still contains the secret. Nothing here logs or echoes a plaintext
# secret. URL/user are plain settings rows (nc_url / nc_user) - not secret.
# Which addresses are fine is decided in connectors/net.py.
# ---------------------------------------------------------------------------
import ipaddress as _nc_ip
import urllib.error as _nc_uerr
import urllib.parse as _nc_up
import urllib.request as _nc_ur
import socket as _nc_sock
import xml.etree.ElementTree as _nc_et

NC_APPPW_NAME = "nextcloud-apppw"

def vault_use(username, name, use_fn):
    """Decrypt a vault entry in-process, call use_fn(secret), return its
    result. The secret is never returned by vault_use itself, never logged,
    and any use_fn result that still contains the secret is refused by the
    leak guard (message carries no trace of it). Python strings are
    immutable, so the final rebinding is hygiene, not a crypto erasure."""
    with sqlite3.connect(DB_PATH) as db:
        row = db.execute("SELECT blob FROM vault WHERE username=? AND name=?",
                         (username, name)).fetchone()
    if not row:
        raise RuntimeError("vault entry %r not found for this user" % name)
    # AUDIT/F5: "no key staged" used to surface as "wrong key or tampered
    # blob" (vault_decrypt(None, ...) raising inside the except below) - a
    # misleading diagnosis for a reboot that simply wiped /run. Say which.
    _vu_master = _vault_master_key()
    if _vu_master is None:
        raise RuntimeError("the vault is sealed - no usable master key is staged right now "
                           "(owner: lockbox page / vault-key); entry %r is safe but cannot be used" % name)
    try:
        secret = vault_decrypt(_vu_master, username, name, row[0]).decode("utf-8")
    except Exception:
        # IntegrityError or bad encoding - deliberately no detail beyond this.
        raise RuntimeError("vault entry %r could not be decrypted (wrong key or tampered blob)" % name)
    try:
        result = use_fn(secret)
    finally:
        secret_for_guard = secret
        secret = None
    if isinstance(result, str) and secret_for_guard in result:
        raise RuntimeError("refused: use_fn result contained the vault secret (leak-guard)")
    return result

# P1-H (round-6 audit follow-up) BEGIN: bounded reads + slug output fence.
_P1H_PROVIDER_BODY_CAP = 16 * 1024 * 1024
_P1H_CONNECTOR_BODY_CAP = 64 * 1024 * 1024
_P1H_ERR_BODY_CAP = 1024 * 1024
def _p1h_read(fp, cap, label):
    """P1-H/W: bounded body read - the shape F17 already used (read cap+1),
    made reusable. RuntimeError is the contract: every call site's existing
    error handling (turn error, 502, clean connector error, silent title
    fallback) already knows what to do with an exception."""
    raw = fp.read(cap + 1)
    if len(raw) > cap:
        raise RuntimeError("%s response exceeded the %d MB body cap (P1-H/W)"
                           % (label, cap // 1048576))
    return raw
_P1H_SLUG_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,30}")
def _p1h_pub_slug(slug):
    """P1-H/N1: registry slugs are only as trusted as the registry, and F22
    restore can replace the registry wholesale - that is why P1-F/N1 put a
    validator at the sudo boundary. This is the output side of the same
    door: slugs headed for a Location header or a JSON response. Anything
    that does not look like a door slug becomes "" and the UI already
    treats an empty slug as 'no door' (the '/evil.com' protocol-relative
    redirect dies here)."""
    if isinstance(slug, str) and _P1H_SLUG_RE.fullmatch(slug):
        return slug
    return ""
# P1-H helpers END

# NC-CONNECTOR-END

# GOOG-CONNECTOR-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
# ---------------------------------------------------------------------------
# F12.2 Google connector: the sign-in. What it can do is in connectors/.
# OAuth2 authorization-code + PKCE(S256) + access_type=offline&prompt=consent
# so Google issues a refresh token on every consent (no 7-day test-mode trap;
# the app is published "in production", unverified consent screen is the
# documented trade for a LAN-only house - canon F12.2).
# Credential layout: client_id = settings row google_client_id (not secret);
# optional client_secret = vault entry google-oauth-clientsecret;
# refresh token = vault entry google-refresh (usable, never visible - the
# vault_use pattern from F12.1, leak guard included).
# One front-desk callback path (/oauth/callback): state routes the return to
# the user who started it. New users never need new redirect URIs.
# No provider-content caching: fetched mail/events/files flow to the model as
# tool results only and are never written to the NOIR DB.
# ---------------------------------------------------------------------------
import threading as _g_thr
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_REFRESH_NAME = "google-refresh"
GOOGLE_SECRET_NAME = "google-oauth-clientsecret"
GOOGLE_SCOPES = ("https://www.googleapis.com/auth/gmail.readonly "
                 "https://www.googleapis.com/auth/calendar.readonly "
                 "https://www.googleapis.com/auth/drive.readonly")
GOOGLE_SCOPES_FULL = " ".join("https://www.googleapis.com/auth/" + s for s in (
    "gmail.modify", "gmail.settings.basic", "calendar", "drive", "documents", "spreadsheets", "presentations",
    "tasks", "contacts"))
GOOGLE_TIMEOUT = 25
GOOGLE_STATE_TTL = 600
_oauth_states = {}
_oauth_states_lock = _g_thr.Lock()
_g_token_cache = {}          # (username, connection) -> (access_token, expires_at)
def _g_b64url(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
def _vault_seal(username, name, vtype, value_text):
    """Seal a string into the vault as this user (INSERT OR REPLACE).
    Shared helper: connector callbacks use it to store issued tokens.
    The plaintext never leaves this function."""
    # AUDIT/F5: with no key staged _vault_master_key() is None, and
    # vault_encrypt(None, ...) died as a bare TypeError inside scrypt - a 500
    # "internal error" for a Settings token save, and (worse) for the Google
    # OAuth callback AFTER the one-time code was already spent. RuntimeError
    # is the contract every connector caller already catches.
    if not VAULT_CRYPTO_OK:
        raise RuntimeError("vault crypto library unavailable - nothing was stored")
    _vs_master = _vault_master_key()
    if _vs_master is None:
        raise RuntimeError("vault key not staged - open the lockbox page (vault-key) and "
                           "create or stage a key first; nothing was stored")
    blob = vault_encrypt(_vs_master, username, name, value_text.encode("utf-8"))
    with sqlite3.connect(DB_PATH) as db:
        db.execute("INSERT OR REPLACE INTO vault (username, name, vtype, blob, bytes, updated)"
                   " VALUES (?,?,?,?,?,?)", (username, name, vtype, blob, len(value_text.encode("utf-8")), time.time()))
        db.commit()
def _vault_peek_exists(username, name):
    with sqlite3.connect(DB_PATH) as db:
        return db.execute("SELECT 1 FROM vault WHERE username=? AND name=?", (username, name)).fetchone() is not None
def _google_client_secret(username, conn="google"):
    """Optional OAuth client secret from the vault. None = public client (PKCE
    alone). Decrypted in-process only; never returned to any caller's output."""
    with sqlite3.connect(DB_PATH) as db:
        row = db.execute("SELECT blob FROM vault WHERE username=? AND name=?",
                         (username, _cx_vault_name(conn))).fetchone()
    if not row:
        return None
    try:
        return vault_decrypt(_vault_master_key(), username, _cx_vault_name(conn), row[0]).decode("utf-8")
    except Exception:
        raise RuntimeError("Google client-secret vault entry could not be decrypted (wrong key or tampered blob)")
def _google_redirect_uri():
    # App-level value: read from the daemon owner's settings (username=None reads
    # never resolve user rows by design). Falls back to the NOIR front desk.
    owner = globals().get("DAEMON_OWNER") or None
    # R11-C1: the .rstrip("/") used to live inside this comment, so a stored
    # trailing slash produced "//oauth/callback" and an unset base produced a
    # relative "/oauth/callback". Strip for real; an unconfigured or non-https
    # base yields "" (callers already treat a missing redirect URI as unset).
    base = (get_setting("oauth_redirect_base", "", owner) or "").strip().rstrip("/")
    if not base.startswith("https://"):
        return ""
    return base + "/oauth/callback"
def _g_token_post(form):
    """POST the OAuth form; returns parsed JSON. Error strings carry the HTTP
    status and Google's error code only - never the form, never a token."""
    data = _nc_up.urlencode(form).encode("utf-8")
    req = _nc_ur.Request(GOOGLE_TOKEN_URL, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with _cst_opener().open(req, timeout=GOOGLE_TIMEOUT) as r:   # P1-G/S
            return json.loads(_p1h_read(r, _P1H_CONNECTOR_BODY_CAP, "OAuth token").decode("utf-8", "replace"))  # P1-H/W
    except _nc_uerr.HTTPError as e:
        code = getattr(e, "code", 0)
        detail = ""
        try:
            j = json.loads(e.read(_P1H_ERR_BODY_CAP).decode("utf-8", "replace"))  # P1-H/W bounded error body
            if isinstance(j.get("error"), str):
                detail = " (%s)" % j["error"][:80]
        except Exception:
            pass
        raise RuntimeError("Google token endpoint refused the request (HTTP %d)%s" % (code, detail))
    except Exception as e:
        raise RuntimeError("could not reach Google's token endpoint (%s)" % type(e).__name__)
def _cx_client_id(username, conn):
    c = _cx_get(username, conn)
    return c["user"] if c else ""
def _google_scopes(conn, scope):
    """The connection "gmail" is for mail alone and asks for nothing else."""
    scopes = (GOOGLE_SCOPES if scope == "read" else GOOGLE_SCOPES_FULL).split()
    return " ".join(s for s in scopes if conn.split("_")[0] != "gmail" or "/gmail." in s)
def google_connect_url(username, scope="read", conn="google"):
    """Build the consent URL for this user. Returns (url, error)."""
    cid = _cx_client_id(username, conn)
    if not cid:
        return None, "Error: the client ID is missing. NOIR has to be registered at Google once; the form says how."
    # AUDIT/B8: R11-C1 made _google_redirect_uri() return "" when the owner
    # has not configured an https base - but this caller never looked, so the
    # consent URL shipped redirect_uri= (empty) and Google answered with an
    # opaque redirect_uri_mismatch page. Refuse here, in words.
    _ruri = _google_redirect_uri()
    if not _ruri:
        return None, ("Error: the OAuth redirect base is not configured. The instance owner sets "
                      "oauth_redirect_base (Settings, connectors card) to this instance's public "
                      "https:// address; <that base>/oauth/callback must also be registered as a "
                      "redirect URI on the Google OAuth client.")
    # AUDIT/F5: the refresh token is sealed in the callback. With no vault key
    # staged that seal can only fail AFTER consent - stop before the trip.
    if not VAULT_CRYPTO_OK or _vault_master_key() is None:
        return None, ("Error: the vault is sealed (no master key staged), so the Google token "
                      "could not be stored. Owner: open the lockbox page (vault-key) first.")
    verifier = _g_b64url(os.urandom(32))
    challenge = _g_b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    state = os.urandom(24).hex()
    with _oauth_states_lock:
        now = time.time()
        for k in [k for k, v in _oauth_states.items() if now - v["ts"] > GOOGLE_STATE_TTL]:
            _oauth_states.pop(k, None)
        # AUDIT: hard ceiling - TTL pruning alone let one account mint
        # unlimited live states inside the 10-minute window.
        if len(_oauth_states) >= 256:
            for k, _v in sorted(_oauth_states.items(), key=lambda kv: kv[1]["ts"])[:64]:
                _oauth_states.pop(k, None)
        _oauth_states[state] = {"user": username, "verifier": verifier, "ts": now, "scope": scope, "conn": conn}
    q = _nc_up.urlencode({
        "client_id": cid, "redirect_uri": _ruri, "response_type": "code",
        "scope": _google_scopes(conn, scope), "access_type": "offline", "prompt": "consent",
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256"})
    return GOOGLE_AUTH_URL + "?" + q, None
def google_oauth_callback(username, params):
    """Handle GET /oauth/callback for the logged-in session user. params is the
    query dict (code/state or error). Returns a human-safe status string -
    never token material."""
    try:
        if params.get("error"):
            return "Google did not grant access (%s) - nothing was stored." % str(params["error"])[:60]
        state = str(params.get("state") or "")
        code = str(params.get("code") or "")
        with _oauth_states_lock:
            ent = _oauth_states.pop(state, None) if state else None
        if not ent or ent["user"] != username or time.time() - ent["ts"] > GOOGLE_STATE_TTL:
            return "Error: OAuth state is unknown, expired, or belongs to another session - start the connection again."
        if not code:
            return "Error: Google returned no authorization code."
        conn = ent["conn"]
        cid = _cx_client_id(username, conn)
        if not cid:
            return "Error: google_client_id vanished mid-flow - nothing was stored."
        form = {"grant_type": "authorization_code", "code": code, "client_id": cid,
                "redirect_uri": _google_redirect_uri(), "code_verifier": ent["verifier"]}
        secret = _google_client_secret(username, conn)
        if secret:
            form["client_secret"] = secret
        tok = _g_token_post(form)
        rt = tok.get("refresh_token")
        if not rt:
            return (
                "Error: Google issued no refresh token. This happens on re-consent to an app you "
                "already granted - revoke NOIR at https://myaccount.google.com/permissions and "
                "connect again. Nothing was stored.")
        refresh_name = _cx_refresh_name(conn)
        _vault_seal(username, refresh_name, "api_key", rt)
        _g_token_cache.pop((username, conn), None)
        _cx_signed_in(username, conn, ent["scope"])
        return ("%s connected for %s%s. The token is sealed as vault entry %r and was shown to no one, "
                "including this page. What your agent may do is under Settings, Connectors."
                % ("Gmail" if conn.startswith("gmail") else "Google", username, ", for reading only" if ent["scope"] == "read" else "", refresh_name))
    except RuntimeError as e:
        return "Error: %s" % e
def google_access_token(username, conn="google"):
    """Current access token for this user (in-memory cache, 60 s safety margin).
    Refreshes via vault_use(google-refresh); if Google rotates the refresh
    token, the new one is re-sealed immediately. Raises RuntimeError safe."""
    now = time.time()
    ent = _g_token_cache.get((username, conn))
    if ent and ent[1] > now + 60:
        return ent[0]
    cid = _cx_client_id(username, conn)
    if not cid:
        raise RuntimeError("google_client_id is not set - cannot refresh the Google token")
    secret = _google_client_secret(username, conn)
    def refresh(rt):
        form = {"grant_type": "refresh_token", "refresh_token": rt, "client_id": cid}
        if secret:
            form["client_secret"] = secret
        tok = _g_token_post(form)
        new_rt = tok.get("refresh_token")
        if new_rt and new_rt != rt:
            _vault_seal(username, _cx_refresh_name(conn), "api_key", new_rt)
        at = tok.get("access_token")
        if not at:
            raise RuntimeError("Google token response carried no access_token")
        _g_token_cache[(username, conn)] = (at, now + float(tok.get("expires_in") or 3600))
        return at
    try:
        return vault_use(username, _cx_refresh_name(conn), refresh)
    except RuntimeError as e:
        _g_token_cache.pop((username, conn), None)
        raise RuntimeError(str(e))
def google_connection_status(username):
    """Safe one-liner for the F13 help/connection surface: names only, no values."""
    out = {"client_id_set": bool((get_setting("google_client_id", "", username) or "").strip()),
           "client_secret_sealed": _vault_peek_exists(username, GOOGLE_SECRET_NAME),
           "refresh_sealed": _vault_peek_exists(username, GOOGLE_REFRESH_NAME)}
    return out
# GOOG-CONNECTOR-END
# MS-CONNECTOR-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
# ---------------------------------------------------------------------------
# F12.3 Microsoft connector: the sign-in. What it can do is in connectors/.
# via Microsoft Graph. Device-code flow (RFC 8628) against the v2 endpoint on
# the /common tenant so personal AND work/school accounts both work (K80
# ruling: both). Device flow is a PUBLIC-CLIENT flow: no client secret exists
# and no redirect URI is needed - the one-time code is typed by the user at
# microsoft.com/devicelogin. Headless-friendly: NOIR never needs a browser.
# Credential layout: client_id = settings row ms_client_id (public identifier,
# not secret); refresh token = vault entry ms-refresh (usable, never visible -
# vault_use pattern, leak guard included). MS rotates refresh tokens; every
# rotation is re-sealed immediately.
# Fallback note (canon): if a tenant's conditional access blocks device flow,
# the auth-code fallback is a FUTURE slice, not built here.
# No provider-content caching: fetched mail/events/files flow to the model as
# tool results only and are never written to the NOIR DB.
# ---------------------------------------------------------------------------
MS_AUTH_BASE = "https://login.microsoftonline.com"
MS_TENANT = "common"
MS_REFRESH_NAME = "ms-refresh"
MS_SCOPES = "User.Read offline_access Mail.Read Calendars.Read Files.Read.All"
MS_SCOPES_FULL = ("User.Read offline_access Mail.ReadWrite Mail.Send MailboxSettings.ReadWrite Calendars.ReadWrite "
                  "Files.ReadWrite.All Tasks.ReadWrite Contacts.ReadWrite Notes.ReadWrite")
# Teams is only for work and school accounts; a private account cannot sign in with these.
MS_SCOPES_WORK = MS_SCOPES_FULL + " Chat.ReadWrite Team.ReadBasic.All Channel.ReadBasic.All ChannelMessage.Send"
MS_TIMEOUT = 25
def _ms_scopes(scope):
    return {"full": MS_SCOPES_FULL, "work": MS_SCOPES_WORK}.get(scope, MS_SCOPES)
_ms_flows = {}               # username -> flow dict (only the latest flow per user is live)
_ms_flows_lock = _g_thr.Lock()
_ms_token_cache = {}         # (username, connection) -> (access_token, expires_at)
def _ms_urls(conn="microsoft"):
    # An application that is registered for personal accounts only is refused at /common, and at
    # /consumers nobody ends up in a work account by accident. The catalogue says which one counts.
    what = _cx()[0].services.get(conn.split("_")[0], {})
    base = MS_AUTH_BASE + "/" + what.get("tenant", MS_TENANT) + "/oauth2/v2.0/"
    return base + "devicecode", base + "token"
def _ms_post(url, form):
    """POST an OAuth form; returns parsed JSON (even error JSON). Error paths
    raise RuntimeError with HTTP status + error code only - never the form."""
    data = _nc_up.urlencode(form).encode("utf-8")
    req = _nc_ur.Request(url, data=data, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with _cst_opener().open(req, timeout=MS_TIMEOUT) as r:   # P1-G/S
            return json.loads(_p1h_read(r, _P1H_CONNECTOR_BODY_CAP, "OAuth token").decode("utf-8", "replace"))  # P1-H/W
    except _nc_uerr.HTTPError as e:
        code = getattr(e, "code", 0)
        err = ""
        try:
            j = json.loads(e.read(_P1H_ERR_BODY_CAP).decode("utf-8", "replace"))  # P1-H/W bounded error body
            err = str(j.get("error") or "")[:60]
        except Exception:
            pass
        if err:
            # protocol-level refusals come back as JSON; caller inspects "error"
            return {"error": err, "_http": code}
        raise RuntimeError("Microsoft token endpoint refused the request (HTTP %d)" % code)
    except Exception as e:
        raise RuntimeError("could not reach Microsoft's login endpoint (%s)" % type(e).__name__)
def _ms_client_id(username, conn="microsoft"):
    cid = _cx_client_id(username, conn)
    if not cid:
        raise RuntimeError("the application (client) ID is missing. NOIR has to be registered at Microsoft once; the form says how")
    return cid
def ms_start_device_flow(username, scope="read", conn="microsoft"):
    """Begin a device-code flow. Returns (safe_display_string, error).
    Spawns one bounded poller thread per flow; a newer start replaces the old."""
    try:
        cid = _ms_client_id(username, conn)
        dev_url, tok_url = _ms_urls(conn)
        resp = _ms_post(dev_url, {"client_id": cid, "scope": _ms_scopes(scope)})
    except RuntimeError as e:
        return None, "Error: %s" % e
    if "device_code" not in resp:
        return None, ("Error: Microsoft refused to start the sign-in (%s). Check the client ID, and that the registration allows %s and public client flows"
                      % (str(resp.get("error") or "malformed response")[:60],
                         "personal Microsoft accounts" if conn.startswith("outlook") else "your kind of account"))
    now = time.time()
    entry = {
        "device_code": resp["device_code"],
        "user_code": str(resp.get("user_code") or ""),
        "uri": str(resp.get("verification_uri") or "https://microsoft.com/devicelogin"),
        "tok_url": tok_url,
        "cid": cid,
        "scope": scope,
        "conn": conn,
        "interval": max(3, int(resp.get("interval") or 5)),
        "deadline": now + min(int(resp.get("expires_in") or 900), 900),
        "status": "pending",
        "detail": "",
    }
    with _ms_flows_lock:
        _ms_flows[username] = entry
    t = _g_thr.Thread(target=_ms_poller, args=(username, entry), daemon=True,
                      name="ms-oauth-poll")
    t.start()
    msg = ("To connect Microsoft, open %s on any device and enter the code "
           "%s. I'll notice when you finish (the code expires in %d minutes). "
           "%s"
           % (entry["uri"], entry["user_code"], max(1, int((entry["deadline"] - now) // 60)),
              "Scopes are read-only: mail, calendar, OneDrive." if scope == "read" else ""))
    return msg, None
def _ms_poller(username, entry):
    """Poll the token endpoint until the user finishes (or the code dies).
    Seals the refresh token on success. Never touches any output stream the
    model or logs can see except a safe status line in the flow entry."""
    try:
        while time.time() < entry["deadline"]:
            time.sleep(entry["interval"])
            with _ms_flows_lock:
                if _ms_flows.get(username) is not entry:
                    return  # superseded by a newer connect attempt
            resp = _ms_post(entry["tok_url"], {
                "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                "client_id": entry["cid"], "device_code": entry["device_code"]})
            err = resp.get("error")
            if err == "authorization_pending":
                continue
            if err in ("authorization_declined", "expired_token", "bad_verification_code"):
                entry["status"] = "declined" if err == "authorization_declined" else "expired"
                entry["detail"] = str(err)
                return
            if err:
                entry["status"] = "error"
                entry["detail"] = str(err)[:60]
                return
            rt = resp.get("refresh_token")
            if not rt:
                entry["status"] = "error"
                entry["detail"] = "no refresh token in response (is offline_access in the app?)"
                return
            _vault_seal(username, _cx_refresh_name(entry["conn"]), "api_key", rt)
            _ms_token_cache.pop((username, entry["conn"]), None)
            _cx_signed_in(username, entry["conn"], entry["scope"])
            entry["status"] = "connected"
            return
        entry["status"] = "expired"
    except Exception as e:
        entry["status"] = "error"
        entry["detail"] = type(e).__name__   # type name only - never the message body
def ms_flow_status(username):
    with _ms_flows_lock:
        e = _ms_flows.get(username)
        if not e:
            return None
        return {"id": e["conn"], "status": e["status"], "detail": e["detail"],
                "user_code": e.get("user_code", ""), "uri": e.get("uri", "")}
def ms_access_token(username, conn="microsoft"):
    """Current Graph access token (in-memory cache, 60 s margin). Refreshes via
    vault_use(ms-refresh); rotated refresh tokens are re-sealed immediately."""
    now = time.time()
    ent = _ms_token_cache.get((username, conn))
    if ent and ent[1] > now + 60:
        return ent[0]
    cid = _ms_client_id(username, conn)
    _, tok_url = _ms_urls(conn)
    def refresh(rt):
        resp = _ms_post(tok_url, {"grant_type": "refresh_token", "refresh_token": rt,
                                  "client_id": cid, "scope": _ms_scopes(_cx_saved(username).get(conn, {}).get("scope"))})
        if resp.get("error"):
            raise RuntimeError("Microsoft refused the stored refresh token (%s) - the user has to sign in again under Settings, Connectors"
                               % str(resp["error"])[:60])
        new_rt = resp.get("refresh_token")
        if new_rt and new_rt != rt:
            _vault_seal(username, _cx_refresh_name(conn), "api_key", new_rt)
        at = resp.get("access_token")
        if not at:
            raise RuntimeError("Microsoft token response carried no access_token")
        _ms_token_cache[(username, conn)] = (at, now + float(resp.get("expires_in") or 3600))
        return at
    try:
        return vault_use(username, _cx_refresh_name(conn), refresh)
    except RuntimeError as e:
        _ms_token_cache.pop((username, conn), None)
        raise RuntimeError(str(e))
def ms_connection_status(username):
    """Safe one-liner for the connection surface: names/booleans only."""
    out = {"client_id_set": bool((get_setting("ms_client_id", "", username) or "").strip()),
           "refresh_sealed": _vault_peek_exists(username, MS_REFRESH_NAME)}
    fl = ms_flow_status(username)
    if fl:
        out["flow"] = fl
    return out
# MS-CONNECTOR-END
# CST-CONNECTOR-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
# ---------------------------------------------------------------------------
# F12.4 Common connectors (static-token family): GitHub, Home Assistant,
# OPNsense. The requests are built in connectors/, same discipline as F12.1: the secret lives ONLY in
# the vault (github-token / ha-token / opnsense-secret), every API call runs
# INSIDE vault_use so the plaintext never escapes, and the leak guard refuses
# any result that still contains the secret.
# Sealing path: POST /api/settings with github_token / ha_token / opnsense_secret
# calls _cst_seal() below - the value goes straight into the vault, is never
# written to the settings table, and appears in no response or log.
# URL policy: https anywhere; plain http ONLY to loopback/RFC1918 (LAN boxes
# like Home Assistant and OPNsense without a public cert). Tokens are never
# sent over a public http URL.
# Reuses: vault_use + _nc_ip/_nc_up/_nc_ur/_nc_uerr (NC block), _vault_seal +
# _vault_peek_exists (GOOG block). All are module-level and shipped already.
# ---------------------------------------------------------------------------
GH_TOKEN_NAME = "github-token"
HA_TOKEN_NAME = "ha-token"
OPN_SECRET_NAME = "opnsense-secret"

def _cst_unseal(username, name):
    with sqlite3.connect(DB_PATH) as db:
        db.execute("DELETE FROM vault WHERE username=? AND name=?", (username, name))
        db.commit()

# kind -> (vault entry name, human label, shape check). Shapes are generous
# UX checks (catch a pasted mess), not security: the API itself is the judge.
_CST_KINDS = {
    "github": (GH_TOKEN_NAME, "GitHub personal access token",
               r"(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})",
               "Test it under Settings, Connectors."),
    "ha": (HA_TOKEN_NAME, "Home Assistant long-lived access token",
           r"eyJ[A-Za-z0-9_.\-]{40,4000}",
           "Test it under Settings, Connectors."),
    "opnsense": (OPN_SECRET_NAME, "OPNsense API secret",
                 r"[A-Za-z0-9+/=]{32,512}",
                 "Test it under Settings, Connectors."),
    # B-18: the settings card seals the last two hand-carried credentials.
    # NC app password lands under the SAME name the NC tools already read;
    # the Google client secret under the name the OAuth flow already needs.
    "nc": (NC_APPPW_NAME, "Nextcloud app password",
           r"[A-Za-z0-9 \-]{8,256}",
           "Then ask me to list a Nextcloud file to verify."),
    "googsecret": (GOOGLE_SECRET_NAME, "Google OAuth client secret",
                   r"[A-Za-z0-9_\-]{16,128}",
                   "Then press Connect Google to verify."),
}

def _cst_seal(username, kind, value):
    """Seal (or with empty value, clear) a static-token credential.
    Returns (safe_message, None) or (None, error). The plaintext appears in
    neither - it goes from the caller's string straight into vault_encrypt."""
    name, label, shape, verify = _CST_KINDS[kind]
    value = str(value or "").strip()
    if not value:
        _cst_unseal(username, name)
        return ("Cleared vault entry %r - the %s is unsealed (gone)." % (name, label), None)
    if not re.fullmatch(shape, value):
        return None, ("%s looks malformed - check you pasted the whole token with no spaces" % label)
    _vault_seal(username, name, "api_key", value)
    return ("%s sealed as vault entry %r (usable, never visible). %s"
            % (label, name, verify), None)

def _cst_url_ok(raw, label):
    """Validate a connector base URL. https anywhere; http only to
    loopback/RFC1918 literals. Returns (clean_url, None) or (None, error)."""
    v = str(raw or "").strip()
    if not v:
        return None, "%s is empty" % label
    parts = _nc_up.urlsplit(v)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None, "%s must be a full http:// or https:// URL" % label
    if parts.query or parts.fragment:
        return None, "%s must not carry a query or fragment" % label
    if parts.scheme == "http":
        host = (parts.hostname or "").lower()
        try:
            ip = _nc_ip.ip_address(host)
        except ValueError:
            return None, ("%s uses plain http - allowed only for a LAN IP (loopback/RFC1918), "
                          "not a hostname, because the token would cross the wire in the clear" % label)
        if not (ip.is_private or ip.is_loopback):
            return None, ("%s uses plain http to a public address - refuse: the token would cross "
                          "the wire in the clear; use https" % label)
    return v.rstrip("/"), None

# ---------------------------------------------------------------- GitHub ----

# --------------------------------------------------------- Home Assistant ----

# --------------------------------------------------------------- OPNsense ----

# ------------------------------------------------------------ status + hub ----
def github_connection_status(username):
    return {"token_sealed": _vault_peek_exists(username, GH_TOKEN_NAME)}

def ha_connection_status(username):
    return {"url_set": bool((get_setting("ha_url", "", username) or "").strip()),
            "token_sealed": _vault_peek_exists(username, HA_TOKEN_NAME)}

def opnsense_connection_status(username):
    return {"url_set": bool((get_setting("opnsense_url", "", username) or "").strip()),
            "key_set": bool((get_setting("opnsense_key", "", username) or "").strip()),
            "secret_sealed": _vault_peek_exists(username, OPN_SECRET_NAME)}

# CST-CONNECTOR-END
# CREDSHELL-BEGIN  (E2E extracts this block verbatim: shipped code, not a reimplementation)
