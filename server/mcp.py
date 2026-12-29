# MCP servers. A part of NOIR: noir.py says how the parts belong together.

# ---------------------------------------------------------------------------
# MCP client integration - Model Context Protocol servers on
# the stdio transport (newline-delimited JSON-RPC 2.0), npx/uvx style.
# By design: per-user server definitions, owner/admin gated.
#
# Trust story, plainly: an MCP server is a program this box RUNS with NOIR's
# own permissions. Defining one is a deliberate act, fenced twice on purpose
# the settings save checks the role and _mcp_servers_for re-checks it on
# every call. Share principals
# never get MCP tools: the share branch of effective_tool_names returns long
# before the union, and _share_safe_set would drop the names anyway.
#
# Silent-fail contract: a dead, slow, silent, or rude server
# produces a clean error string or an empty tool list - never a wedged turn,
# never an orphan process (watchdog kill), never a stack trace to the user.
# A server can also be a "url": another program that already runs somewhere,
# reached over HTTP or HTTPS (Streamable HTTP, or the older SSE transport).
# Nothing is started on this box then.
# ---------------------------------------------------------------------------
MCP_SETTING_CAP = 24000
MCP_HTTP_VERSION = "2025-06-18"
MCP_LIST_PAGES = 10
_MCP_OWN_HEADERS = frozenset(("accept", "content-type", "content-length", "host", "connection", "cache-control",
                              "transfer-encoding", "mcp-session-id", "mcp-protocol-version"))
MCP_MAX_SERVERS = 8
MCP_TIMEOUT_INIT = 25.0
MCP_TIMEOUT_CALL = 120.0
MCP_RESULT_CAP = 40000
MCP_CACHE_TTL = 300.0
_MCP_TOOL_CACHE = {}
_MCP_NAME_MAP = {}
_MCP_CHANGES = set()       # (server, tool) that by the word of the server change something
def _mcp_ok_name(nm):
    if not nm or len(nm) > 32 or "__" in nm:
        return False
    if not (("a" <= nm[0] <= "z") or ("0" <= nm[0] <= "9")):
        return False
    for ch in nm[1:]:
        if not (("a" <= ch <= "z") or ("0" <= ch <= "9") or ch == "_" or ch == "-"):
            return False
    return True
def _mcp_valid_servers(raw):
    """Parse + validate the mcp_servers JSON. Returns (servers, "") or
    (None, error). Each server: name plus command/args/env or
    url/headers/transport, all sanitized."""
    if raw is None:
        return [], ""
    if isinstance(raw, list):
        try:
            raw = json.dumps(raw)
        except Exception:
            return None, "mcp_servers is not valid JSON"
    raw = str(raw)
    if len(raw) > MCP_SETTING_CAP:
        return None, "mcp_servers is too large (max %d characters)" % MCP_SETTING_CAP
    if not raw.strip():
        return [], ""
    try:
        data = json.loads(raw)
    except Exception:
        return None, "mcp_servers is not valid JSON"
    if not isinstance(data, list):
        return None, "mcp_servers must be a JSON array of server objects"
    if len(data) > MCP_MAX_SERVERS:
        return None, "too many servers (max %d)" % MCP_MAX_SERVERS
    out = []
    seen = set()
    for it in data:
        if not isinstance(it, dict):
            return None, "each server must be an object"
        nm = str(it.get("name") or "").strip().lower()
        if not _mcp_ok_name(nm):
            return None, "bad server name (need 1-32 chars, a-z 0-9 _ -, no double underscore)"
        if nm in seen:
            return None, "duplicate server name " + nm
        seen.add(nm)
        if it.get("url"):
            if it.get("command"):
                return None, "server " + nm + " has a command and a url - keep one"
            remote, why = _mcp_valid_remote(it)
            if remote is None:
                return None, "server " + nm + " " + why
            out.append(dict(remote, name=nm, **({"together": True} if it.get("together") is True else {})))
            continue
        cm = str(it.get("command") or "").strip()
        if not cm or len(cm) > 300 or any(ord(ch) < 32 or ord(ch) == 127 for ch in cm):
            return None, "server " + nm + " needs a url or a plain command (flags belong in args)"
        aa = it.get("args")
        if aa is None:
            aa = []
        if not isinstance(aa, list):
            return None, "server " + nm + " args must be a list"
        al = []
        for x in aa[:48]:
            xs = str(x)[:400]
            if any(ord(ch) < 32 or ord(ch) == 127 for ch in xs):
                return None, "server " + nm + " has a control character in args"
            al.append(xs)
        ee = it.get("env")
        if ee is None:
            ee = {}
        if not isinstance(ee, dict):
            return None, "server " + nm + " env must be an object"
        el = {}
        for k, v in list(ee.items())[:24]:
            ks = str(k)[:100]
            vs = str(v)[:1000]
            if ks and not any(ord(ch) < 32 or ord(ch) == 127 for ch in ks + vs):
                el[ks] = vs
        out.append({"name": nm, "command": cm, "args": al, "env": el, **({"together": True} if it.get("together") is True else {})})
    return out, ""
def _mcp_valid_remote(it):
    """(url/headers/transport, "") or (None, what is wrong)."""
    url = str(it.get("url")).strip()
    if len(url) > 2000 or any(ord(ch) <= 32 or ord(ch) >= 127 for ch in url):
        return None, "needs a plain http:// or https:// url"
    try:
        parts = urllib.parse.urlsplit(url)
        port_ok = parts.port is None or parts.port > 0
    except ValueError:
        return None, "has a url that cannot be read"
    if parts.scheme not in ("http", "https") or not parts.hostname or not port_ok:
        return None, "needs a plain http:// or https:// url"
    if parts.username is not None or parts.password is not None or parts.fragment:
        return None, "must not have a sign-in or a # in the url (use headers)"
    headers = it.get("headers")
    if headers is None:
        headers = {}
    if not isinstance(headers, dict) or len(headers) > 24:
        return None, "headers must be an object with at most 24 entries"
    clean = {}
    for k, v in headers.items():
        k, v = str(k).strip(), str(v).strip()
        if not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]{1,100}", k):
            return None, "has a header name that is not allowed"
        if k.lower() in _MCP_OWN_HEADERS or k.lower() in (c.lower() for c in clean):
            return None, "header " + k + " is set by NOIR or given twice"
        if not v or len(v) > 4000 or any(ord(ch) != 9 and not 32 <= ord(ch) < 127 for ch in v):
            return None, "header " + k + " has an empty value or a character that is not allowed"
        clean[k] = v
    transport = str(it.get("transport") or "auto").strip().lower()
    if transport not in ("auto", "http", "sse"):
        return None, "transport must be http or sse (or left out)"
    out = {"url": url, "headers": clean}
    if transport != "auto":
        out["transport"] = transport
    return out, ""
def _mcp_servers_for(username):
    """Validated server defs for this principal. Fail-closed everywhere:
    share principals, missing/inactive account, non-staff role, or
    malformed JSON all mean zero servers. The role check lives HERE on
    purpose (call time), not only in the settings save."""
    try:
        if not username or _is_share_principal(username):
            return []
        with _reg_db() as db:
            row = db.execute("SELECT role, status FROM users WHERE username=?",
                             (username,)).fetchone()
        if row is None or (row["status"] or "") != "active" or (row["role"] or "") not in ("owner", "admin"):
            return []
        servers, _err = _mcp_valid_servers(get_setting("mcp_servers", "", username))
        return servers or []
    except Exception:
        return []
def _mcp_send(proc, obj):
    proc.stdin.write((json.dumps(obj) + chr(10)).encode("utf-8", "replace"))
    proc.stdin.flush()
def _mcp_rpc_read(proc, deadline, want_id):
    """Read newline-delimited JSON-RPC until the response carrying
    want_id. Server-initiated requests/notifications are ignored (v1
    answers none of them)."""
    import time as _time
    while True:
        if _time.monotonic() > deadline:
            raise RuntimeError("timed out waiting for the server response")
        line = proc.stdout.readline()
        if not line:
            raise RuntimeError("server closed the pipe")
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        if isinstance(msg, dict) and msg.get("id") == want_id and ("result" in msg or "error" in msg):
            return msg
class _McpPipe:
    """A server that this box runs, on its standard input and output."""
    version = "2024-11-05"
    def __init__(self, defn):
        env = dict(os.environ)
        env.update(defn.get("env") or {})
        self.proc = subprocess.Popen([defn["command"]] + list(defn.get("args") or []),
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, env=env, cwd=str(Path.home()))
    def call(self, want_id, method, params, deadline):
        _mcp_send(self.proc, {"jsonrpc": "2.0", "id": want_id, "method": method, "params": params})
        return _mcp_rpc_read(self.proc, deadline, want_id)
    def notify(self, method, deadline):
        _mcp_send(self.proc, {"jsonrpc": "2.0", "method": method})
    def agreed(self, version):
        pass
    def abort(self):
        self.proc.kill()
    def close(self):
        proc = self.proc
        try:
            proc.kill()
        except Exception:
            pass
        # patch22b (smoke-test finding): kill alone leaves the child
        # unreaped and the pipes open. In a script that is invisible; in
        # a daemon running for weeks it is a zombie + fd leak, one pair
        # per MCP call. Reap and close, quietly.
        for _fh in (proc.stdin, proc.stdout):
            try:
                if _fh:
                    _fh.close()
            except Exception:
                pass
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
def _mcp_local_address(ip):
    """True for this machine, the LAN and VPNs (100.64.0.0/10 is what Tailscale uses)."""
    a = _nc_ip.ip_address(ip.split("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    return a.is_loopback or a.is_private or a.is_link_local or a in _nc_ip.ip_network("100.64.0.0/10")
class _McpWrongTransport(RuntimeError):
    pass
class _McpHttp:
    """A server behind a url. Streamable HTTP first; a server that refuses it may still speak the older SSE."""
    version = MCP_HTTP_VERSION
    def __init__(self, defn):
        self.url = defn["url"]
        self.headers = defn.get("headers") or {}
        self.sse = defn.get("transport") == "sse"
        self.auto = not defn.get("transport")
        self.session = self.post_url = self.stream = None
        self.agreed_version = None
        self.socks = []
        self.stopped = False
        self.left = _f17_media_max() * 2 + 4 * 1024 * 1024
    def _open(self, method, url, deadline, body=None, accept="application/json, text/event-stream"):
        """The response and its connection. Redirects are not followed, because the headers can hold a key."""
        import http.client
        p = urllib.parse.urlsplit(url)
        tls = p.scheme == "https"
        port = p.port or (443 if tls else 80)
        wait = max(0.1, min(MCP_TIMEOUT_INIT, deadline - time.monotonic()))
        if tls:
            conn = http.client.HTTPSConnection(p.hostname, port, timeout=wait)
        else:
            conn = http.client.HTTPConnection(p.hostname, port, timeout=wait)
            if self.headers:
                ips = [a[4][0] for a in _nc_sock.getaddrinfo(p.hostname, port, type=_nc_sock.SOCK_STREAM)]
                if not ips or not all(_mcp_local_address(ip) for ip in ips):
                    raise RuntimeError("would send its headers unencrypted over the internet - use https")
                conn._create_connection = lambda address, *a, **k: _nc_sock.create_connection((ips[0], port), *a, **k)
        head = dict(self.headers)
        head["Accept"] = accept
        if body is not None:
            head["Content-Type"] = "application/json"
        if self.session:
            head["Mcp-Session-Id"] = self.session
        if self.agreed_version:
            head["MCP-Protocol-Version"] = self.agreed_version
        try:
            conn.connect()
            conn.own_sock = conn.sock
            self.socks.append(conn.sock)
            if self.stopped:
                raise RuntimeError("timed out waiting for the server response")
            conn.request(method, (p.path or "/") + ("?" + p.query if p.query else ""), body, head)
            conn.own_sock.settimeout(max(0.1, deadline - time.monotonic()))
            return conn, conn.getresponse()
        except BaseException:
            conn.close()
            raise
    def _line(self, conn, resp, deadline):
        left = deadline - time.monotonic()
        if left <= 0:
            raise RuntimeError("timed out waiting for the server response")
        conn.own_sock.settimeout(left)
        line = resp.readline(self.left + 1)
        self.left -= len(line)
        if self.left < 0:
            raise RuntimeError("answered with too much data")
        return line
    def _events(self, conn, resp, deadline):
        kind, data = "message", []
        while True:
            line = self._line(conn, resp, deadline)
            if not line:
                return
            line = line.decode("utf-8", "replace").rstrip("\r\n")
            if not line:
                if data:
                    yield kind, "\n".join(data)
                kind, data = "message", []
                continue
            name, _, value = line.partition(":")
            value = value[1:] if value.startswith(" ") else value
            if name == "event":
                kind = value
            elif name == "data":
                data.append(value)
    def _wanted(self, text, want_id):
        try:
            msg = json.loads(text)
        except Exception:
            return None
        for m in msg if isinstance(msg, list) else [msg]:
            if isinstance(m, dict) and m.get("id") == want_id and ("result" in m or "error" in m):
                return m
        return None
    def _from_events(self, conn, resp, want_id, deadline):
        for kind, data in self._events(conn, resp, deadline):
            found = self._wanted(data, want_id) if kind == "message" else None
            if found:
                return found
        raise RuntimeError("server closed the connection without an answer")
    def _refused(self, status):
        if status in (401, 403):
            return "refused the sign-in (HTTP %d) - put its key into headers" % status
        if 300 <= status < 400:
            return "redirects to another address (HTTP %d) - enter that address yourself" % status
        return "answered with HTTP %d" % status
    def _connect_sse(self, deadline):
        conn, resp = self._open("GET", self.url, deadline, accept="text/event-stream")
        self.stream = (conn, resp)
        if resp.status != 200 or "text/event-stream" not in (resp.getheader("Content-Type") or "").lower():
            raise RuntimeError(self._refused(resp.status) if resp.status != 200 else "is not an MCP server")
        for kind, data in self._events(conn, resp, deadline):
            if kind != "endpoint":
                continue
            target = urllib.parse.urljoin(self.url, data.strip())
            here, there = urllib.parse.urlsplit(self.url), urllib.parse.urlsplit(target)
            if (here.scheme, here.netloc) != (there.scheme, there.netloc):
                raise RuntimeError("wants the messages sent to another host")
            self.post_url = target
            return
        raise RuntimeError("server closed the connection without an answer")
    def _post(self, obj, want_id, deadline):
        conn, resp = self._open("POST", self.post_url or self.url, deadline, json.dumps(obj).encode("utf-8"))
        try:
            if resp.status in (400, 404, 405) and self.auto and not self.sse and want_id == 1:
                raise _McpWrongTransport(self._refused(resp.status))
            if not 200 <= resp.status < 300:
                raise RuntimeError(self._refused(resp.status))
            if self.sse or want_id is None:
                return None
            if want_id == 1:
                sid = resp.getheader("Mcp-Session-Id") or ""
                if sid and len(sid) <= 1000 and all(33 <= ord(ch) <= 126 for ch in sid):
                    self.session = sid
            if "text/event-stream" in (resp.getheader("Content-Type") or "").lower():
                return self._from_events(conn, resp, want_id, deadline)
            body = []
            while True:
                line = self._line(conn, resp, deadline)
                if not line:
                    break
                body.append(line)
            found = self._wanted(b"".join(body).decode("utf-8", "replace"), want_id)
            if not found:
                raise RuntimeError("is not an MCP server, or did not answer as one")
            return found
        finally:
            resp.close()
            conn.close()
    def call(self, want_id, method, params, deadline):
        obj = {"jsonrpc": "2.0", "id": want_id, "method": method, "params": params}
        if self.sse and not self.stream:
            self._connect_sse(deadline)
        try:
            answer = self._post(obj, want_id, deadline)
        except _McpWrongTransport as first:
            self.sse = True
            try:
                self._connect_sse(deadline)
            except Exception:
                raise RuntimeError(str(first)) from None
            answer = self._post(obj, want_id, deadline)
        return answer or self._from_events(self.stream[0], self.stream[1], want_id, deadline)
    def notify(self, method, deadline):
        self._post({"jsonrpc": "2.0", "method": method}, None, deadline)
    def agreed(self, version):
        if not self.sse and isinstance(version, str) and re.fullmatch(r"[0-9A-Za-z.-]{1,40}", version):
            self.agreed_version = version
    def abort(self):
        self.stopped = True
        for sock in list(self.socks):
            try:
                sock.shutdown(_nc_sock.SHUT_RDWR)
            except Exception:
                pass
    def close(self):
        if self.session and not self.stopped:
            try:
                conn, resp = self._open("DELETE", self.url, time.monotonic() + 3.0)
                resp.close()
                conn.close()
            except Exception:
                pass
        if self.stream:
            for x in reversed(self.stream):
                try:
                    x.close()
                except Exception:
                    pass
def _mcp_session(defn, call_timeout, work):
    """Start or reach defn, run the MCP initialize handshake, hand
    (server, deadline) to work, and ALWAYS close it - plus a watchdog
    timer, because a silent server must never hold a turn open.
    Success -> (value, ""); any failure -> (None, clean error string)."""
    server = None
    _wd = None
    try:
        server = _McpHttp(defn) if defn.get("url") else _McpPipe(defn)
        _wd = _p1b_threading.Timer(MCP_TIMEOUT_INIT + call_timeout + 5.0, server.abort)
        _wd.daemon = True
        _wd.start()
        deadline = time.monotonic() + MCP_TIMEOUT_INIT
        hello = server.call(1, "initialize", {"protocolVersion": server.version, "capabilities": {},
                                              "clientInfo": {"name": "cairn", "version": "0.7"}}, deadline)
        if "error" in hello:
            return None, "initialize rejected by server"
        result = hello.get("result")
        server.agreed(result.get("protocolVersion") if isinstance(result, dict) else None)
        server.notify("notifications/initialized", deadline)
        val = work(server, time.monotonic() + call_timeout)
        return val, ""
    except ssl.SSLCertVerificationError as e:
        return None, "has a certificate this server does not trust: " + str(e.verify_message)[:150]
    except TimeoutError:
        return None, "timed out waiting for the server response"
    except Exception as e:
        return None, (str(e)[:200] or type(e).__name__)
    finally:
        try:
            if _wd:
                _wd.cancel()
        except Exception:
            pass
        if server is not None:
            server.close()
def _mcp_list_work(server, deadline):
    tools, params = [], {}
    for page in range(MCP_LIST_PAGES):
        r = server.call(2 + page, "tools/list", params, deadline)
        if "error" in r:
            raise RuntimeError("tools/list rejected by server")
        res = r.get("result")
        res = res if isinstance(res, dict) else {}
        if isinstance(res.get("tools"), list):
            tools += res["tools"]
        cursor = res.get("nextCursor")
        if not isinstance(cursor, str) or not cursor or params.get("cursor") == cursor:
            break
        params = {"cursor": cursor}
    return tools
def _mcp_tools_cached(username, force=False):
    """[(server, offered_tool, description, schema)] with a TTL cache so
    the offer path does not respawn every server on every model
    round-trip. Servers that errored shorten the TTL (retry sooner); a
    broken server is simply absent from the list, never fatal."""
    import time as _time
    now = _time.monotonic()
    hit = _MCP_TOOL_CACHE.get(username)
    if hit and not force and (now - hit[0]) < hit[2]:
        return hit[1]
    out = []
    bad = 0
    for defn in _mcp_servers_for(username):
        tools, err = _mcp_session(defn, MCP_TIMEOUT_INIT, _mcp_list_work)
        if err:
            bad += 1
            continue
        for t in tools[:48]:
            if not isinstance(t, dict):
                continue
            tn = str(t.get("name") or "").strip()[:64]
            if not tn or tn.startswith("mcp__") or any(ord(ch) < 32 or ord(ch) == 127 for ch in tn):
                continue
            offered = tn.replace("__", "_")
            _MCP_NAME_MAP[(defn["name"], offered)] = tn
            # That a tool changes nothing would only be a claim of the server. That it does, one can believe.
            hints = t.get("annotations") if isinstance(t.get("annotations"), dict) else {}
            changes = hints.get("readOnlyHint") is False or hints.get("destructiveHint") is True and hints.get("readOnlyHint") is not True
            (_MCP_CHANGES.add if changes else _MCP_CHANGES.discard)((defn["name"], offered))
            sch = t.get("inputSchema")
            if not isinstance(sch, dict):
                sch = {"type": "object", "properties": {}}
            out.append((defn["name"], offered, str(t.get("description") or "")[:500], sch))
    ttl = MCP_CACHE_TTL if bad == 0 else min(MCP_CACHE_TTL, 60.0)
    _MCP_TOOL_CACHE[username] = (now, out, ttl)
    return out
def _mcp_tool_name(srv, tool):
    return "mcp__" + srv + "__" + tool
def _mcp_tool_names(username):
    try:
        found = frozenset(_mcp_tool_name(s, t) for (s, t, d, sc) in _mcp_tools_cached(username))
        return found | {n[0] for n in _MCP_LOOKUP} if found and _mcp_many(username) else found
    except Exception:
        return frozenset()
def _mcp_defs(username):
    """OpenAI-shape tool dicts for this principal's MCP tools (empty on any
    failure - an unreachable server never blocks a turn)."""
    try:
        out = []
        for (s, t, d, sc) in _mcp_tools_cached(username):
            out.append({"type": "function", "function": {
                "name": _mcp_tool_name(s, t),
                "description": d or ("MCP tool " + t + " on server " + s),
                "parameters": sc}})
        return out
    except Exception:
        return []
def _mcp_execute(name, args, username, conv_id=None, files_sink=None):
    parts = str(name or "").split("__")
    if len(parts) != 3 or parts[0] != "mcp" or not parts[1] or not parts[2]:
        return "Error: malformed mcp tool name"
    srv = parts[1]
    tool = parts[2]
    defn = None
    for d in _mcp_servers_for(username):
        if d["name"] == srv:
            defn = d
            break
    if defn is None:
        return "Error: no mcp server '" + srv + "' configured for this account (defs are re-checked at call time)"
    real = _MCP_NAME_MAP.get((srv, tool), tool)
    def call_work(server, deadline):
        r = server.call(2, "tools/call", {"name": real, "arguments": args if isinstance(args, dict) else {}}, deadline)
        if "error" in r:
            e = r.get("error")
            em = e.get("message") if isinstance(e, dict) else e
            return "MCP tool error: " + str(em)[:300]
        res = r.get("result")
        res = res if isinstance(res, dict) else {}
        bits, imgs, notes = [], [], []
        for b in res.get("content") or []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "text":
                bits.append(str(b.get("text") or ""))
            elif b.get("type") == "image":
                imgs.append(b)
        txt = (chr(10).join(bits)).strip()
        if res.get("isError"):
            return "MCP tool reported failure: " + (txt[:300] or "no detail")
        # (same as in the app): image content blocks were silently
        # dropped before. Third-party server = hostile input: length-bound
        # BEFORE decoding, real magic sniff with no png-fallback (unknown
        # types refused outright, matching Agora's unknown-media-type
        # stance), then delivery through the proven contract which
        # carries the conv-owner guard + owner-only file + attach row.
        for b in imgs:
            data = str(b.get("data") or "")
            cap = _f17_media_max()
            if not data or len(data) > cap * 4 // 3 + 1024:
                notes.append("image block refused (empty or over %d MB cap)"
                             % (cap // (1024 * 1024)))
                continue
            try:
                raw = _f17_b64.b64decode(data)
            except Exception:
                notes.append("image block refused (invalid base64)")
                continue
            ext, mime = _f17_sniff(raw, None)
            if not mime:
                notes.append("image block refused (not PNG/JPEG/WEBP/GIF)")
                continue
            notes.append(_f17_deliver("mcp-" + uuid.uuid4().hex[:8] + "." + ext,
                                      raw, mime, "image", username,
                                      conv_id, files_sink))
        txt = txt[:MCP_RESULT_CAP]
        if notes:
            txt = (txt + "\n" if txt else "") + "\n".join(notes)
        return txt if txt else "(mcp call completed with no text content)"
    out, err = _mcp_session(defn, MCP_TIMEOUT_CALL, call_work)
    if err:
        _MCP_TOOL_CACHE.pop(username, None)
        return "Error: mcp server '" + srv + "' " + err
    return out
def execute_tool(name: str, args: dict, username=None, conv_id=None, files_sink=None) -> str:
    """Execute a tool and return the result as a string.

    NOIR ledger Site B wrapper: records tool.call on entry and
    tool.result + observation mark on return; fail-open (a broken ledger must not
    take down a tool call). The original dispatcher is untouched below as
    _execute_tool_impl. Mark semantics v0: verified=True means the dispatcher
    OBSERVED a return (artifact = tool-returned:<name>:<bytes>), NOT that the
    tool semantically succeeded; verified=False means an exception escaped.
    """
    import time as _t
    _t0 = _t.time()
    try:
        import sys as _s
        _ld = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ledger")
        if _ld not in _s.path:
            _s.path.insert(0, _ld)
        import ledger as _lg
    except Exception:
        _lg = None
    if _lg is not None:
        _lg.record(username or "system", "tool.call", frm="noir-daemon",
                   to=name,
                   detail={"arg_keys": sorted(args)[:20] if isinstance(args, dict) else []},
                   trace=conv_id)
    try:
        _result = _execute_tool_impl(name, args, username=username,
                                     conv_id=conv_id, files_sink=files_sink)
    except Exception as _e:
        if _lg is not None:
            _lg.record(username or "system", "tool.result", frm=name,
                       to="noir-daemon",
                       detail={"error_class": type(_e).__name__,
                               "duration_ms": int((_t.time() - _t0) * 1000)},
                       mark={"verified": False,
                             "artifact": "tool-exception:%s" % type(_e).__name__,
                             "verifier": "execute_tool"},
                       trace=conv_id)
        raise
    if _lg is not None:
        _n = len(_result) if isinstance(_result, str) else -1
        _lg.record(username or "system", "tool.result", frm=name,
                   to="noir-daemon",
                   detail={"result_bytes": _n,
                           "duration_ms": int((_t.time() - _t0) * 1000)},
                   mark={"verified": True,
                         "artifact": "tool-returned:%s:%d" % (name, _n),
                         "verifier": "execute_tool"},
                   trace=conv_id)
    return _result
