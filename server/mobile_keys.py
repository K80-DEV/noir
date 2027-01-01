# Keys and push messages for the app. A part of NOIR: noir.py says how the parts belong together.

# API keys and connections for the app --------------------------------------
# The website never shows a saved key. The app needs them to work without NOIR, so here they do
# leave the server, but only to the account they belong to and only in a session in which the user
# entered the password for exactly this. A stolen browser session is not enough. Google and
# Microsoft are not included: their access belongs to one app registration and one device.
_MOBILE_SECRETS_CAP = 256 * 1024
_MOBILE_SECRET_MODELS = ("featherless", "openai", "openrouter", "gemini", "anthropic", "groq", "mistral", "together",
                         "chutes", "deepseek", "qwen", "opencode")
_MOBILE_SECRET_SEARCH = ("brave", "serper", "tavily")


def _mobile_secrets_session(handler):
    m = re.search(r"(?:^|;\s*)cairn-session=([a-z0-9-]+)", handler.headers.get("Cookie", ""))
    return _tok_hash(m.group(1)) if m else ""


def _mobile_secrets_read(username):
    """(entries, names that cannot be read because the vault is locked)"""
    entries, locked = {}, []
    for prefix, names in (("model", _MOBILE_SECRET_MODELS), ("search", _MOBILE_SECRET_SEARCH)):
        for name in names:
            value = get_setting("%s_key_%s" % (prefix, name), "", username) or ""
            if value:
                entries[prefix + ":" + name] = value
            elif _keys_locked(username, "%s_key_%s" % (prefix, name)):
                locked.append(prefix + ":" + name)
    custom = _mobile_custom_address(username)
    if custom and _keys_locked(username, "model_key_custom"):
        locked.append("provider:custom")
    elif custom:
        entries["provider:custom"] = json.dumps({"key": get_setting("model_key_custom", "", username) or "", "url": custom},
                                                sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    for server in _mcp_servers_for(username):
        if server.get("url"):       # a command runs only on this machine
            entries["mcp:" + server["name"]] = json.dumps(
                {"headers": server["headers"], "url": server["url"], **({"transport": "sse"} if server.get("transport") == "sse" else {})},
                sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    master = _vault_master_key()
    try:
        connections = [c for c in _cx_list(username) if c["ready"] and not _cx_signs_in(c["service"])]
    except Exception as e:
        log.warning("connections are not available: %s", e)
        connections = []
    for c in connections:
        name, secret = c["id"], ""
        if c["has_secret"]:
            entry = _cx_vault_name(name)
            with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
                row = db.execute("SELECT blob FROM vault WHERE username=? AND name=?", (username, entry)).fetchone()
            try:
                secret = vault_decrypt(master, username, entry, row[0]).decode("utf-8")
            except Exception:
                locked.append("connect:" + name)
                continue
        entries["connect:" + name] = json.dumps(
            {"address": c["address"], "secret": secret, "user": c["user"], **({"label": c["label"]} if c["label"] else {})},
            sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return entries, locked


def _mobile_custom_address(username):
    """The address of the custom provider. The same setting holds that of Ollama while Ollama is chosen."""
    raw = (get_setting("model_custom", "", username) or "").strip()
    if not raw or get_setting("model_provider", "", username) == "ollama":
        return ""
    if not raw.startswith("{"):
        return raw
    try:
        return str(json.loads(raw).get("base_url") or "").strip()
    except (ValueError, AttributeError):
        return ""


def _mobile_store_custom(username, value):
    try:
        fields = json.loads(value)
        url, key = fields["url"], fields["key"]
        parts = urllib.parse.urlsplit(url)
        bad = parts.scheme not in ("http", "https") or not parts.hostname or parts.username is not None or not re.fullmatch(r"[\x21-\x7e]{1,2000}", url)
        if bad or key and not re.fullmatch(r"[\x21-\x7e]+", key):
            return "not a valid value"
    except (ValueError, KeyError, TypeError, AttributeError):
        return "not a valid value"
    if get_setting("model_provider", "", username) == "ollama":
        return "the address on NOIR belongs to Ollama"
    old = (get_setting("model_custom", "", username) or "").strip()
    if old.startswith("{"):
        try:
            url = json.dumps(dict(json.loads(old), base_url=url))
        except (ValueError, TypeError):
            pass
    set_setting("model_custom", url, username)
    set_setting("model_key_custom", key, username)
    return None


def _mobile_store_mcp(username, name, value):
    """Only a server with an address. A phone can never make this machine run a program."""
    with _reg_db() as db:
        row = db.execute("SELECT role FROM users WHERE username=? AND status='active'", (username,)).fetchone()
    if row is None or row[0] not in ("owner", "admin"):
        return "only the owner and admins can use MCP servers on NOIR"
    try:
        fields = json.loads(value)
        if not isinstance(fields, dict) or set(fields) - {"url", "headers", "transport"} or not fields.get("url"):
            return "not a valid value"
    except ValueError:
        return "not a valid value"
    servers, problem = _mcp_valid_servers(get_setting("mcp_servers", "", username))
    if servers is None:
        return "the MCP servers on NOIR cannot be read: " + problem
    old = next((s for s in servers if s["name"] == name), None)
    if old and not old.get("url"):
        return "NOIR has a program with this name"
    if not fields.get("transport") and old and old.get("transport") == "http":
        fields["transport"] = "http"
    new = dict(fields, name=name)
    servers, problem = _mcp_valid_servers([new if s is old else s for s in servers] if old else servers + [new])
    if servers is None:
        return problem
    text = json.dumps(servers)
    if len(text) > MCP_SETTING_CAP:
        return "there are too many MCP servers"
    set_setting("mcp_servers", text, username)
    _MCP_TOOL_CACHE.pop(username, None)
    return None


def _mobile_secrets_store(username, name, value):
    """Save one entry. Returns why it was refused, or None. The reason never contains the value."""
    if not isinstance(value, str) or not value or len(value) > 12000:
        return "not a valid value"
    group, _, item = name.partition(":")
    if (group, item) in [("model", m) for m in _MOBILE_SECRET_MODELS] + [("search", s) for s in _MOBILE_SECRET_SEARCH]:
        if not re.fullmatch(r"[\x21-\x7e]+", value):
            return "not a valid key"
        set_setting("%s_key_%s" % (group, item), value, username)
        return None
    if name == "provider:custom":
        return _mobile_store_custom(username, value)
    if group == "mcp":
        return _mobile_store_mcp(username, item, value)
    if group != "connect" or not re.fullmatch(r"[a-z0-9]+(_[2-9])?", item) or _cx_signs_in(item.split("_")[0]):
        return "NOIR does not know this service"
    try:
        catalogue, _engine, net = _cx()
        fields = json.loads(value)
        address, user, secret, label = (fields.get(k, "") for k in ("address", "user", "secret", "label"))
        if not all(isinstance(v, str) for v in (address, user, secret, label)):
            return "not a valid value"
        service = item.split("_")[0]
        address, user, secret = _cx_fields(catalogue, net, service, address, user, secret)
        if catalogue.services[service].get("address") and not address:
            return "not a valid value"
        what = catalogue.services[service]
        if what.get("secret") and not secret and "secret" not in what.get("optional", ()):
            return "not a valid value"
        old = _cx_get(username, item)
        if old is None and len(_cx_list(username)) >= _CX_MAX:
            return "there are too many connections"
        same = old is not None and old["address"] == address
        _cx_store(username, item, address, user, secret, label=label.strip()[:60], certificate=old["certificate"] if same else "",
                  enabled=old["enabled"] if old else True)
        if not secret and old and old["has_secret"]:
            _cst_unseal(username, _cx_vault_name(item))
    except ValueError as e:
        return "not a valid value" if isinstance(e, json.JSONDecodeError) else str(e)
    except (AttributeError, TypeError):
        return "not a valid value"
    except RuntimeError:
        return "the vault is locked"
    return None


def _mobile_secrets_handler(handler, user, action, write):
    username, session = user["username"], _mobile_secrets_session(handler)
    if action in ("allow", "stop") and write:
        if action == "allow":
            body = handler._json_object_body(4096)
            if body is None:
                return
            failures = _login_bucket(handler, username)
            if not _rate_allow(*failures, peek=True):
                handler._json(429, {"error": "too many wrong passwords for this account - wait a few minutes"})
                return
            password = body.get("password")
            if not isinstance(password, str) or not hmac.compare_digest(_hash_pw(password, user["salt"]), user["pw_hash"]):
                _rate_allow(*failures)
                log_event(username, "secrets.sync.refused", reason="bad_password")
                handler._json(403, {"error": "your NOIR password is wrong", "confirm": "password"})
                return
        with _reg_db() as db:
            db.execute("UPDATE sessions SET secrets=? WHERE token=? AND username=?",
                       (1 if action == "allow" else 0, session, username))
        log_event(username, "secrets.sync." + ("allowed" if action == "allow" else "stopped"))
        handler._json(200, {"ok": True})
        return
    if action:
        handler._json(404, {"error": "unknown mobile sync route"})
        return
    with _reg_db() as db:
        row = db.execute("SELECT secrets FROM sessions WHERE token=? AND username=?", (session, username)).fetchone()
    if row is None or row[0] != 1:
        handler._json(403, {"error": "enter your NOIR password to sync keys", "confirm": "password"})
        return
    body = handler._json_object_body(_MOBILE_SECRETS_CAP) if write else None
    if write and body is None:
        return
    with _MEMORY_LOCK:
        entries, locked = _mobile_secrets_read(username)
        revision = hashlib.sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
        if not write:
            handler._json(200, {"revision": revision, "entries": entries, "locked": locked})
            return
        changes = body.get("changes")
        if not isinstance(changes, dict) or len(changes) > 512:
            handler._json(400, {"error": "invalid changes"})
            return
        if body.get("base") != revision:
            handler._json(409, {"error": "the keys in NOIR changed; retry sync"})
            return
        refused = {}
        for name, value in changes.items():
            problem = "the vault is locked" if name in locked else _mobile_secrets_store(username, name, value)
            if problem:
                refused[name] = problem
    log_event(username, "secrets.sync.changed", count=len(changes) - len(refused))
    handler._json(200, {"refused": refused})


# Push notifications for the app (UnifiedPush / Web Push) -------------------
# The phone gets its messages from a push provider that the user picked, so the app
# needs no connection of its own. The provider sees that a message comes, never what is
# in it: it is encrypted for that phone (RFC 8291) and padded to one size. A message
# only announces a request; the answer still goes to NOIR over the app's own session.
# A phone may name a push server in the local network. NOIR sends there only after the
# owner allowed that host, or any account could use NOIR to reach into the network.
_PUSH_HOSTS_KEY = "push_allowed_hosts"   # JSON list of host:port, DAEMON_OWNER only
_PUSH_KEY_PATH = SECRETS / "push-vapid.pem"
_PUSH_KEY_LOCK = Lock()
_PUSH_PLAIN = 3000        # every message has this size before encryption; 4096 is the limit after it
_PUSH_DEVICES_MAX = 20    # per account
_PUSH_TIMEOUT = 10
_push_tested = {}


class _PushError(ValueError):
    """[host] is set when the owner could allow it. [gone] when the provider has dropped the phone."""

    def __init__(self, message, host=None, gone=False, retry=None):
        super().__init__(message)
        self.host, self.gone, self.retry = host, gone, retry


def _push_b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _push_unb64(text, size):
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", text):
        raise _PushError("The push keys of the phone are not valid.")
    try:
        data = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except ValueError:
        data = b""
    if len(data) != size:
        raise _PushError("The push keys of the phone are not valid.")
    return data


def _push_server_key():
    """The key that identifies this server to push providers (RFC 8292). Made once."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    with _PUSH_KEY_LOCK:
        if not _PUSH_KEY_PATH.exists():
            pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            part = _PUSH_KEY_PATH.with_name(_PUSH_KEY_PATH.name + ".new")
            part.unlink(missing_ok=True)
            with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                out.write(pem)
            os.replace(part, _PUSH_KEY_PATH)
        return serialization.load_pem_private_key(_PUSH_KEY_PATH.read_bytes(), None)


def _push_public(key):
    from cryptography.hazmat.primitives import serialization
    return key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)


def _push_encrypt(plain, phone_key, auth, own=None, salt=None):
    """RFC 8291 in one record. [own] and [salt] are only for the test with the RFC's example."""
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    def derive(secret, salted, info, size):
        return HKDF(algorithm=hashes.SHA256(), length=size, salt=salted, info=info).derive(secret)

    own = own or ec.generate_private_key(ec.SECP256R1())
    salt = salt or os.urandom(16)
    public = _push_public(own)
    shared = own.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_key))
    secret = derive(shared, auth, b"WebPush: info\0" + phone_key + public, 32)
    sealed = AESGCM(derive(secret, salt, b"Content-Encoding: aes128gcm\0", 16)).encrypt(
        derive(secret, salt, b"Content-Encoding: nonce\0", 12), plain, None)
    return salt + (4096).to_bytes(4, "big") + bytes([len(public)]) + public + sealed


def _push_authorization(origin):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
    key = _push_server_key()
    text = ".".join(_push_b64(json.dumps(part, separators=(",", ":")).encode()) for part in (
        {"typ": "JWT", "alg": "ES256"}, {"aud": origin, "exp": int(time.time()) + 12 * 3600}))
    r, s = decode_dss_signature(key.sign(text.encode(), ec.ECDSA(hashes.SHA256())))
    return "vapid t=%s.%s, k=%s" % (text, _push_b64(r.to_bytes(32, "big") + s.to_bytes(32, "big")),
                                    _push_b64(_push_public(key)))


def _push_hosts():
    try:
        hosts = json.loads(get_setting(_PUSH_HOSTS_KEY, "", DAEMON_OWNER) or "[]")
    except ValueError:
        return []
    return [h for h in hosts if isinstance(h, str)] if isinstance(hosts, list) else []


def _push_host_name(text):
    """host:port as the owner types it, or None."""
    if not isinstance(text, str):
        return None
    try:
        parts = urllib.parse.urlsplit("//" + text.strip().lower())
        host, port = parts.hostname, parts.port or 443
    except ValueError:
        return None
    if not host or parts.path or parts.query or parts.fragment or parts.username is not None \
            or not re.fullmatch(r"[a-z0-9._-]{1,253}|[0-9a-f:.]{2,45}", host):
        return None
    return ("[%s]:%d" if ":" in host else "%s:%d") % (host, port)


def _push_allow_host(host, allow):
    hosts = [h for h in _push_hosts() if h != host]
    if allow:
        if len(hosts) >= 20:
            raise _PushError("There are already 20 allowed push servers.")
        hosts.append(host)
    set_setting(_PUSH_HOSTS_KEY, json.dumps(hosts), DAEMON_OWNER)


def _push_target(endpoint):
    """(url parts, port, address to dial). Checked again for each message, because DNS can change."""
    import ipaddress
    import socket
    if not isinstance(endpoint, str) or not re.fullmatch(r"[!-~]{1,2048}", endpoint):
        raise _PushError("The push address of the phone is not valid.")
    try:
        url = urllib.parse.urlsplit(endpoint)
        port = url.port or (443 if url.scheme == "https" else 80)
    except ValueError:
        raise _PushError("The push address of the phone is not valid.") from None
    if not url.hostname:
        raise _PushError("The push address of the phone is not valid.")
    name = _push_host_name("%s:%d" % ("[%s]" % url.hostname if ":" in url.hostname else url.hostname, port))
    if url.scheme not in ("http", "https") or not name or url.username is not None or url.fragment:
        raise _PushError("The push address of the phone is not valid.")
    try:
        found = {info[4][0] for info in socket.getaddrinfo(url.hostname, port, proto=socket.IPPROTO_TCP)}
        addresses = sorted((ipaddress.ip_address(a.split("%")[0]) for a in found), key=lambda a: (a.version, a))
    except (OSError, UnicodeError, ValueError):
        raise _PushError("NOIR could not find the push server %s." % name) from None
    addresses = [getattr(a, "ipv4_mapped", None) or a for a in addresses]
    if not addresses or any(a.is_link_local or a.is_multicast or a.is_unspecified or a.is_reserved for a in addresses):
        raise _PushError("NOIR does not send to the address of %s." % name)
    if all(a.is_global for a in addresses):
        if url.scheme != "https":
            raise _PushError("The push server %s has to use HTTPS." % name)
    elif any(a.is_loopback for a in addresses) and port == PORT:
        raise _PushError("NOIR does not send push messages to itself.")
    elif name not in _push_hosts():
        raise _PushError("%s is in your own network. The owner of this NOIR server has to allow it." % name, host=name)
    return url, port, str(addresses[0])


def _push_post(device, message, ttl):
    """Sends one message. Raises _PushError with a text that the user can read."""
    url, port, address = _push_target(device["endpoint"])
    plain = json.dumps(message, ensure_ascii=False).encode()
    body = _push_encrypt(plain + b"\x02" + bytes(_PUSH_PLAIN - len(plain)),
                         _push_unb64(device["p256dh"], 65), _push_unb64(device["auth"], 16))
    origin = "%s://%s" % (url.scheme, url.netloc)
    connection = (_PinnedHTTPS if url.scheme == "https" else _PinnedHTTP)(url.hostname, port, timeout=_PUSH_TIMEOUT)
    connection.pinned = address
    try:
        # A redirect is not followed: it could lead to an address that nobody checked.
        connection.request("POST", (url.path or "/") + ("?" + url.query if url.query else ""), body=body, headers={
            "Host": url.netloc, "TTL": str(max(0, int(ttl))), "Urgency": "high", "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream", "Authorization": _push_authorization(origin)})
        reply = connection.getresponse()
        status, later = reply.status, reply.getheader("Retry-After") or ""
    except (OSError, http.client.HTTPException) as err:
        detail = "its certificate is not trusted" if "CERTIFICATE_VERIFY_FAILED" in str(err) else "it did not answer"
        raise _PushError("NOIR could not reach the push server %s: %s." % (url.hostname, detail), retry=5) from None
    finally:
        connection.close()
    if 200 <= status < 300:
        return
    if status in (404, 410):
        raise _PushError("The push service has removed this phone.", gone=True)
    wait = int(later) if later.isdigit() else 5
    raise _PushError("The push server %s refused the message (HTTP %d)." % (url.hostname, status),
                     retry=wait if status == 429 or status >= 500 else None)


def _push_result(device, error):
    with _reg_db() as db:
        if error is not None and error.gone:
            db.execute("DELETE FROM push_devices WHERE session=? AND endpoint=?", (device["session"], device["endpoint"]))
        elif error is not None:
            db.execute("UPDATE push_devices SET last_error=? WHERE session=? AND endpoint=?",
                       (str(error), device["session"], device["endpoint"]))
        else:
            db.execute("UPDATE push_devices SET last_error=NULL, last_ok=? WHERE session=? AND endpoint=?",
                       (time.time(), device["session"], device["endpoint"]))


def _push_deliver(device, message, until):
    try:
        for attempt in range(3):
            try:
                _push_post(device, message, until - time.time())
                return _push_result(device, None)
            except _PushError as err:
                pause = err.retry if err.retry is not None else 0
                if attempt == 2 or err.retry is None or time.time() + pause + _PUSH_TIMEOUT > until or pause > 60:
                    return _push_result(device, err)
            time.sleep(pause)
    except Exception:
        log.exception("push message failed")


def _push_devices():
    """Phones whose NOIR session is still valid. Signing out or a new password ends the messages too."""
    now = time.time()
    with _reg_db() as db:
        return [dict(row) for row in db.execute(
            "SELECT p.*, s.username FROM push_devices p JOIN sessions s ON s.token=p.session"
            " WHERE COALESCE(s.expires_at, s.created_at+?)>=? AND COALESCE(s.last_seen, s.created_at)>=?",
            (SESSION_MAX_AGE, now, now - SESSION_IDLE_MAX))]


def _push_command(aid, item):
    """Tells the phones of everyone who may decide about this command. Never delays or fails the request."""
    try:
        users, message = {}, None
        for device in _push_devices():
            name = device["username"]
            if name not in users:
                user = registry_get_user(name)
                users[name] = user is not None and _approval_visible(user, item)
            if not users[name]:
                continue
            if message is None:
                message = {"type": "command", "id": aid, "tool": item["tool"], "user": item["user"],
                           "until": int(item["ts"] + APPROVAL_TTL), "preview": item["preview"]}
                if len(json.dumps(message, ensure_ascii=False).encode()) > _PUSH_PLAIN:
                    del message["preview"]   # the app then has to show it before anyone can approve
            Thread(target=_push_deliver, args=(device, message, item["ts"] + APPROVAL_TTL), daemon=True).start()
    except Exception:
        log.exception("push messages could not be prepared")


def _push_long(username, conv_id, status, text):
    """Tells the user's own phones that a long task is done or waits."""
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            row = db.execute("SELECT title FROM conversations WHERE id=?", (conv_id,)).fetchone()
        message = {"type": "long_task", "status": status, "chat": conv_id, "title": str(row[0] if row else "")[:200], "text": face_marks(text or "", True)[:600]}
        for device in _push_devices():
            if device["username"] == username:
                Thread(target=_push_deliver, args=(device, message, time.time() + 3600), daemon=True).start()
    except Exception:
        log.exception("push messages could not be prepared")


def _mobile_push_handler(handler, user, action, write):
    """GET /push, POST /push (register this phone), /push/remove and /push/test."""
    if user["role"] not in ("owner", "admin"):
        raise _MobileSyncError(403, "only an account that may approve commands gets push messages")
    match = re.search(r"(?:^|;\s*)cairn-session=([a-z0-9-]+)", handler.headers.get("Cookie", ""))
    session = _tok_hash(match.group(1))
    with _reg_db() as db:
        row = db.execute("SELECT * FROM push_devices WHERE session=?", (session,)).fetchone()
    device = dict(row) if row else None
    if not write and action == "":
        try:
            key = _push_b64(_push_public(_push_server_key()))
        except ImportError:
            raise _MobileSyncError(501, "this NOIR server cannot send push messages: python3-cryptography is missing") from None
        return {"key": key, "registered": device is not None, "error": device["last_error"] if device else None}
    if not write or action not in ("", "remove", "test"):
        raise _MobileSyncError(404, "unknown mobile sync route")
    body = handler._json_object_body(8192)
    if body is None:
        return None
    if action == "remove":
        with _reg_db() as db:
            db.execute("DELETE FROM push_devices WHERE session=?", (session,))
        return {"ok": True}
    if action == "test":
        if device is None:
            raise _MobileSyncError(409, "this phone is not registered for push messages")
        if time.monotonic() - _push_tested.get(session, -60) < 5:
            raise _MobileSyncError(429, "wait a few seconds before the next test")
        if len(_push_tested) > 1000:
            _push_tested.clear()
        _push_tested[session] = time.monotonic()
        error = None
        try:
            _push_post(device, {"type": "test"}, 60)
        except _PushError as err:
            error = err
        _push_result(device, error)
        return {"ok": error is None, "error": str(error) if error else None}
    endpoint = body.get("endpoint")
    try:
        _push_unb64(body.get("auth"), 16)
        phone_key = _push_unb64(body.get("p256dh"), 65)
        from cryptography.hazmat.primitives.asymmetric import ec
        try:
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), phone_key)
        except ValueError:
            raise _PushError("The push keys of the phone are not valid.") from None
        try:
            _push_target(endpoint)
        except _PushError as err:
            # The owner confirms the host in the app. It has to be the one that was shown.
            if err.host is None or user["role"] != "owner" or body.get("allow_host") != err.host:
                if err.host is None:
                    raise
                return {"registered": False, "host": err.host, "can_allow": user["role"] == "owner", "error": str(err)}
            _push_allow_host(err.host, True)
            log_event(user["username"], "push.host", host=err.host, allowed=True)
            _push_target(endpoint)
    except _PushError as err:
        raise _MobileSyncError(400, str(err)) from None
    with _reg_db() as db:
        count = db.execute("SELECT COUNT(*) FROM push_devices p JOIN sessions s ON s.token=p.session"
                           " WHERE s.username=? AND p.session<>?", (user["username"], session)).fetchone()[0]
        if count >= _PUSH_DEVICES_MAX:
            raise _MobileSyncError(409, "this account has too many phones with push messages")
        db.execute("INSERT OR REPLACE INTO push_devices(session,endpoint,p256dh,auth,created_at) VALUES(?,?,?,?,?)",
                   (session, endpoint, body["p256dh"], body["auth"], time.time()))
    return {"registered": True}


def _push_api(handler, body=None):
    """The website: the owner sees and changes which push servers in the own network are allowed."""
    user = handler._auth_user()
    if not user or user["status"] != "active":
        return handler._json(401, {"error": "authentication required"})
    if user["role"] != "owner":
        return handler._json(403, {"error": "owner only"})
    if body is not None:
        host = _push_host_name(body.get("host"))
        if host is None or not isinstance(body.get("allow"), bool):
            return handler._json(400, {"error": "Enter a host and, if it is not 443, its port."})
        try:
            _push_allow_host(host, body["allow"])
        except _PushError as err:
            return handler._json(409, {"error": str(err)})
        log_event(user["username"], "push.host", host=host, allowed=body["allow"])
    devices = [d for d in _push_devices() if d["username"] == user["username"]]
    handler._json(200, {"hosts": _push_hosts(), "devices": [
        {"server": urllib.parse.urlsplit(d["endpoint"]).hostname, "last_ok": d["last_ok"], "error": d["last_error"]}
        for d in devices]})


def _mobile_tasks_handler(handler, action, query, write):
    """The task list for the app: the same rules as on the website, admin and owner only."""
    user = _f18_guard(handler)
    if user is None:
        return
    if not write:
        if action == "":
            return handler._json(*_u46_list_core(user))
        if action == "models":
            q = str(query.get("q") or "").strip().lower()[:_MODEL_Q_MAX]
            names, err, _ = _model_catalog(user["username"], str(query.get("provider") or ""))
            if names is None:
                return handler._json(502, {"error": err})
            return handler._json(200, {"models": _model_qfilter(names, q, _MODEL_SEARCH_CAP)})
        return handler._json(404, {"error": "unknown mobile sync route"})
    body = handler._json_object_body()
    if body is None:
        return
    if action == "":
        return handler._json(*_u46_post_core(user, body))
    if action == "defaults":
        return handler._json(*_task_defaults_core(user, body))
    if action == "delete":
        return handler._json(*_u46_delete_core(user, body.get("id")))
    if action == "run":
        return handler._json(*_task_run_now(user, body.get("id")))
    if action in ("claim", "finish"):
        return handler._json(*_task_run_core(user, action, body))
    handler._json(404, {"error": "unknown mobile sync route"})
def _mobile_sync_handler(handler, path, write=False):
    # Normally only Android and this daemon may decrypt the connection. A proxy on this
    # machine may do so too, for accounts that allowed it.
    from ssl import SSLSocket
    direct = isinstance(handler.connection, SSLSocket)
    if not direct and not _mobile_sync_from_proxy(handler):
        handler._json(426, {"error": "NOIR could not confirm that this connection through a proxy is encrypted. The proxy must"
                                     " run on the same machine, use HTTPS and send X-Forwarded-For and X-Forwarded-Proto."})
        return
    if path == _MOBILE_SYNC_PATH + "/transport" and not write:
        handler._json(200, {"transport": "tls" if direct else "proxy-tls"})
        return
    user = handler._need_user()
    if user is None:
        return
    username = user["username"]
    if user["role"] == "guest" or _is_share_principal(username):
        handler._json(403, {"error": "mobile sync requires a regular account"})
        return
    if not direct and not _mobile_sync_proxy_allowed(username):
        handler._json(426, {"error": "App sync is off for your account. Turn it on on the NOIR website: Settings, Connections,"
                                     " NOIR app. Then sign in again."})
        return
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(handler.path).query))
    if path == _MOBILE_SYNC_PATH + "/archive" or path.startswith(_MOBILE_SYNC_PATH + "/pieces/"):
        return _mobile_archive_handler(handler, username, path[len(_MOBILE_SYNC_PATH):], query, write)
    if path == _MOBILE_SYNC_PATH + "/secrets" or path.startswith(_MOBILE_SYNC_PATH + "/secrets/"):
        return _mobile_secrets_handler(handler, user, path[len(_MOBILE_SYNC_PATH + "/secrets"):].lstrip("/"), write)
    if path == _MOBILE_SYNC_PATH + "/backups" or path.startswith(_MOBILE_SYNC_PATH + "/backups/"):
        return _pb_handler(handler, user, path[len(_MOBILE_SYNC_PATH + "/backups"):].lstrip("/"), write)
    if path == _MOBILE_SYNC_PATH + "/sandbox" or path.startswith(_MOBILE_SYNC_PATH + "/sandbox/"):
        return _box_handler(handler, username, path[len(_MOBILE_SYNC_PATH + "/sandbox"):].lstrip("/"), query, write)
    if path == _MOBILE_SYNC_PATH + "/parts":
        return _sync_off_handler(handler, username, write)
    if path.startswith(_MOBILE_SYNC_PATH + "/face/"):
        return _face_file_handler(handler, username, path[len(_MOBILE_SYNC_PATH + "/face/"):], query, write)
    if path == _MOBILE_SYNC_PATH + "/library":
        return _mobile_library_handler(handler, username, write, query.get("skills") == "1", query.get("face") == "1")
    if path == _MOBILE_SYNC_PATH + "/push" or path.startswith(_MOBILE_SYNC_PATH + "/push/"):
        try:
            result = _mobile_push_handler(handler, user, path[len(_MOBILE_SYNC_PATH + "/push"):].lstrip("/"), write)
        except _MobileSyncError as err:
            return handler._json(err.status, {"error": str(err)})
        if result is not None:
            handler._json(200, result)
        return
    if path == _MOBILE_SYNC_PATH + "/kinds" and write:
        body = handler._json_object_body(4 * 1024 * 1024)
        return None if body is None else _ck_sync(handler, username, body)
    if path == _MOBILE_SYNC_PATH + "/profile":
        body = handler._json_object_body(2 * _PF_BYTES) if write else None
        return None if write and body is None else _pf_api(handler, username, body)
    if path == _MOBILE_SYNC_PATH + "/tasks" or path.startswith(_MOBILE_SYNC_PATH + "/tasks/"):
        return _mobile_tasks_handler(handler, path[len(_MOBILE_SYNC_PATH + "/tasks"):].lstrip("/"), query, write)
    try:
        with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
            if path == _MOBILE_SYNC_PATH + "/conversations" and not write:
                after = query.get("after", "")
                if after and not _valid_conv_id(after):
                    raise _MobileSyncError(400, "invalid cursor")
                rows = db.execute(
                    "SELECT id, title FROM conversations WHERE user_id=? AND id>?"
                    " ORDER BY id LIMIT 101", (username, after)
                ).fetchall()
                # With its revision, Android can tell which chats need no sync at all.
                items = [{"id": cid, "title": title or "New Chat",
                          "revision": (_mobile_archive_state(db, username, cid) or [None])[0]}
                         for cid, title in rows[:100]]
                result = {"account": user["id"], "items": items, "agent": _registry_agent_name(username),
                          "next": items[-1]["id"] if len(rows) > 100 else None}
            elif path == _MOBILE_SYNC_PATH + "/thread":
                cid = query.get("id", "")
                if not _valid_conv_id(cid):
                    raise _MobileSyncError(400, "invalid conversation id")
                if write:
                    body = handler._json_object_body(_MOBILE_SYNC_BODY_CAP)
                    if body is None:
                        return
                    if "base" not in body or (body["base"] is not None and (
                            not isinstance(body["base"], str)
                            or not re.fullmatch(r"[0-9a-f]{64}", body["base"]))):
                        raise _MobileSyncError(400, "invalid base revision")
                    db.execute("BEGIN IMMEDIATE")
                    result = _mobile_sync_append(db, cid, username, body)
                else:
                    db.execute("BEGIN")
                    row = db.execute(
                        "SELECT id, title FROM conversations WHERE id=? AND user_id=?", (cid, username)
                    ).fetchone()
                    if row is None:
                        raise _MobileSyncError(404, "conversation not found")
                    result = _mobile_sync_snapshot(db, row)
            else:
                raise _MobileSyncError(404, "unknown mobile sync route")
    except _MobileSyncError as err:
        handler._json(err.status, {"error": str(err)})
        return
    handler._json(200, result)
