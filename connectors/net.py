"""How the connectors reach a service: one address that was checked, no redirects, no silent trust."""
import base64, hashlib, http.client, ipaddress, json, os, socket, ssl, struct, threading, time
import urllib.parse as up

TIMEOUT = 30
TOTAL = 90
BODY_CAP = 16 * 1024 * 1024


class NetError(Exception):
    """kind: address, certificate, unreachable. The message is for people and holds no secret."""
    def __init__(self, kind, message, certificate=None):
        super().__init__(message)
        self.kind, self.certificate = kind, certificate


def local(ip):
    """This machine, the home network and VPNs (100.64.0.0/10 is what Tailscale uses)."""
    a = ipaddress.ip_address(ip.split("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    return a.is_loopback or (a.is_private and not a.is_link_local) or a in ipaddress.ip_network("100.64.0.0/10")


def _refused(ip):
    a = ipaddress.ip_address(ip.split("%")[0])
    a = getattr(a, "ipv4_mapped", None) or a
    return a.is_link_local or a.is_multicast or a.is_unspecified or a.is_reserved


def dial(host, port, tls, pin="", outside=False):
    """The one address to connect to. A name is asked for once, so that it cannot change its mind afterwards."""
    if pin:
        try: ips = [str(ipaddress.ip_address(pin))]
        except ValueError: raise NetError("address", "the fixed address nc_ip_pin is not valid")
    else:
        try:
            ips = [a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)]
        except (OSError, UnicodeError):
            raise NetError("unreachable", "there is no address for %s" % host)
    if not ips or any(_refused(ip) for ip in ips):
        raise NetError("address", "%s does not lead to an address that can be used" % host)
    if not tls and not all(local(ip) for ip in ips):
        raise NetError("address", "http is only for addresses in the home network or a VPN. Use https")
    if outside and any(local(ip) for ip in ips):
        raise NetError("address", "%s sends this into the home network" % host)
    return ips


def address(typed):
    """The address of the user's own server, cleaned, or NetError. A path is fine, a login or query is not."""
    text = str(typed or "").strip()
    if text and "://" not in text:
        text = "https://" + text
    text = text.rstrip("/")
    try:
        p = up.urlsplit(text)
        port = p.port
    except ValueError:
        raise NetError("address", "the address is not valid")
    if p.scheme not in ("http", "https") or not p.hostname or p.username or p.password or p.query or p.fragment \
            or port == 0 or len(text) > 500 or any(c in text for c in "\\<>\"'{}|^` \t\r\n") or not text.isascii():
        raise NetError("address", "the address is not valid. It looks like https://192.168.1.10:8443")
    return text


def _socket(host, port, ips, wait):
    problem = None
    for ip in dict.fromkeys(ips):
        try:
            return socket.create_connection((ip, port), wait)
        except OSError as e:
            problem = e
    raise problem or OSError("no address")


def certificate(host, port, pin=""):
    """What the server shows, and whether this machine trusts it. Nothing is sent to it."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with _socket(host, port, dial(host, port, True, pin), TIMEOUT) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
            der = s.getpeercert(True)
    except (OSError, ValueError) as e:
        raise NetError("unreachable", "no secure connection to %s (%s)" % (host, type(e).__name__))
    return fingerprint(der)


def fingerprint(der):
    h = hashlib.sha256(der).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, 64, 2))


def _tls(raw, host, trusted):
    """With a certificate that the user trusted by hand exactly that one counts, else the usual authorities."""
    if trusted:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        s = ctx.wrap_socket(raw, server_hostname=host)
        if fingerprint(s.getpeercert(True)) != trusted:
            s.close()
            raise NetError("certificate", "%s shows another certificate than the one you trusted" % host)
        return s
    return ssl.create_default_context().wrap_socket(raw, server_hostname=host)


def _connect(url, trusted, pin, outside=False):
    p = up.urlsplit(url)
    tls = p.scheme in ("https", "wss")
    if p.scheme not in ("http", "https", "ws", "wss") or not p.hostname:
        raise NetError("address", "this is not a web address")
    port = p.port or (443 if tls else 80)
    ips = dial(p.hostname, port, tls, pin, outside)
    raw = None
    try:
        raw = _socket(p.hostname, port, ips, TIMEOUT)
        return p, _tls(raw, p.hostname, trusted) if tls else raw
    except NetError:
        raw and raw.close()
        raise
    except ssl.SSLCertVerificationError as e:
        raw and raw.close()
        reason = getattr(e, "verify_message", "") or "not trusted"
        raise NetError("certificate", "the certificate of %s is not trusted (%s)" % (p.hostname, reason))
    except (OSError, ValueError) as e:
        raw and raw.close()
        raise NetError("unreachable", "could not reach %s (%s)" % (p.hostname, "timed out" if isinstance(e, TimeoutError) else type(e).__name__))


def request(method, url, headers=None, body=None, trusted="", pin="", cap=BODY_CAP, outside=False, total=TOTAL, wait=TIMEOUT):
    """(status, [(header, value)], bytes). Redirects are handed back, because the headers can hold a key.
    total: seconds for everything. wait: seconds without any progress."""
    p, sock = _connect(url, trusted, pin, outside)
    conn = http.client.HTTPConnection(p.hostname, p.port, timeout=TIMEOUT)
    conn.sock = sock
    sock.settimeout(wait)
    ended = []
    def stop():
        ended.append(1)
        try: sock.shutdown(socket.SHUT_RDWR)
        except OSError: pass
    timer = threading.Timer(total, stop)
    timer.daemon = True
    timer.start()
    try:
        target = (p.path or "/") + ("?" + p.query if p.query else "")
        conn.putrequest(method, target, skip_host=True, skip_accept_encoding=True)
        head = {"Host": p.netloc, "User-Agent": "NOIR", "Accept-Encoding": "identity", "Connection": "close", **(headers or {})}
        if body is not None:
            head["Content-Length"] = str(len(body))
        for k, v in head.items():
            conn.putheader(k, str(v).encode("utf-8"))
        # In pieces, because the time limit of a socket counts for one piece.
        conn.endheaders((body[i:i + 262144] for i in range(0, len(body), 262144)) if body else None)
        reply = conn.getresponse()
        data = reply.read(cap + 1)
        if len(data) > cap:
            raise NetError("unreachable", "the answer is larger than %d MB" % (cap // 1048576))
        return reply.status, reply.getheaders(), data
    except NetError:
        raise
    except (OSError, http.client.HTTPException, ValueError) as e:
        raise NetError("unreachable", "no answer from %s (%s)" % (p.hostname, "timed out" if ended or isinstance(e, TimeoutError) else type(e).__name__))
    finally:
        timer.cancel()
        conn.close()
        sock.close()


# --- Home Assistant's WebSocket ---------------------------------------------------
class _Frames:
    def __init__(self, sock, first):
        self.sock, self.buffer, self.left, self.until = sock, first, BODY_CAP, time.monotonic() + TOTAL

    def _take(self, n):
        while len(self.buffer) < n:
            if time.monotonic() > self.until: raise NetError("unreachable", "the answer took too long")
            more = self.sock.recv(65536)
            if not more: raise NetError("unreachable", "the connection was closed")
            self.buffer += more
        out, self.buffer = self.buffer[:n], self.buffer[n:]
        return out

    def send(self, data, kind=1):
        n, mask = len(data), os.urandom(4)
        size = bytes([128 | n]) if n < 126 else b"\xfe" + struct.pack(">H", n) if n < 65536 else b"\xff" + struct.pack(">Q", n)
        self.sock.sendall(bytes([128 | kind]) + size + mask + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))

    def read(self):
        text = b""
        while True:
            a, b = self._take(2)
            n = b & 127
            if n == 126: n = struct.unpack(">H", self._take(2))[0]
            elif n == 127: n = struct.unpack(">Q", self._take(8))[0]
            self.left -= n
            if b & 128 or self.left < 0: raise NetError("unreachable", "the answer is too large or not valid")
            data, kind = self._take(n), a & 15
            if kind == 9: self.send(data, 10)
            elif kind == 8: raise NetError("unreachable", "the connection was closed")
            elif kind in (0, 1, 2):
                text += data
                if a & 128: return json.loads(text)


def home_assistant(url, token, message, trusted="", pin=""):
    """One command of Home Assistant's WebSocket API and its answer."""
    p, sock = _connect(url, trusted, pin)
    try:
        key = base64.b64encode(os.urandom(16)).decode()
        sock.sendall(("GET %s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: %s\r\n"
                      "Sec-WebSocket-Version: 13\r\nUser-Agent: NOIR\r\n\r\n" % (p.path or "/", p.netloc, key)).encode())
        head = b""
        while b"\r\n\r\n" not in head:
            more = sock.recv(4096)
            if not more or len(head) > 65536: raise NetError("unreachable", "no WebSocket answer from %s" % p.hostname)
            head += more
        head, _, rest = head.partition(b"\r\n\r\n")
        proof = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        if b" 101 " not in head.split(b"\r\n")[0] + b" " or proof not in head:
            raise NetError("unreachable", "%s did not open a WebSocket" % p.hostname)
        line = _Frames(sock, rest)
        if line.read().get("type") == "auth_required":
            line.send(json.dumps({"type": "auth", "access_token": token}).encode())
            if line.read().get("type") != "auth_ok":
                raise NetError("refused", "Home Assistant did not accept the token")
        line.send(json.dumps({**message, "id": 1}).encode())
        while True:
            m = line.read()
            if m.get("id") == 1 and m.get("type") == "result": return m
    except NetError:
        raise
    except (OSError, ValueError, AttributeError, struct.error) as e:
        raise NetError("unreachable", "no answer from %s (%s)" % (p.hostname, type(e).__name__))
    finally:
        sock.close()
