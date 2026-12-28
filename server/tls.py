# Certificates. A part of NOIR: noir.py says how the parts belong together.

# ─── F29 R4: Connection & TLS (K80 ruling 2026-09-24 10:12 CDT) ──────────────
# Machine-wide transport switch, three modes (it is transport, not a per-user
# preference; stored on the owner settings row via derived DAEMON_OWNER and
# deliberately kept OFF the /api/settings key whitelist - dedicated /api/tls
# endpoints own it, owner-only):
#   proxy    (default) plain HTTP; TLS belongs to whatever fronts us (Caddy/nginx).
#   local    the daemon serves TLS itself with a locally-generated CA + host cert
#            (openssl subprocess; files under state/tls/; keys 0600; CA never
#            rotates under your fingers - reissue reuses the CA, UI says so).
#   external user-supplied cert+key paths; the pair is validated BEFORE saving
#            (fail-closed) and re-checked at boot.
# HARD RULE (K80): no ACME client is ever written into this daemon. Real
# certificates are the front's job; help/tls explains Caddy tls internal /
# certbot / acme.sh instead. Boot never dies on TLS: a missing or unloadable
# cert in local/external mode logs LOUDLY and the daemon starts plain HTTP -
# recoverable-plain beats unreachable-bricked, and Settings still shows why.
# Cookie scar fix rides with this slice: Secure belongs to what the BROWSER
# sees (TLS socket or X-Forwarded-Proto: https), not to a constant - a
# constant-Secure cookie over plain http LAN is silently dropped by every
# browser and login dies without a single console error.
TLS_DIR = STATE / "tls"
TLS_MODES = ("proxy", "local", "external")
TLS_SERVED = False            # True only when main() wrapped the live socket
_TLS_RUNTIME = "proxy"        # mode actually in effect since boot
_TLS_SERVED_CERT = None       # cert path the live socket serves (None = plain)
_TLS_SERVED_LEAF = None       # its first certificate as PEM text, read when the socket started
def _tls_mode():
    # env NOIR_TLS_MODE is the operator lock (wins over the UI; keeps systemd
    # authority honest on managed boxes); the owner settings row is the UI path.
    m = (os.environ.get("NOIR_TLS_MODE", "").strip().lower()
         or str(get_setting("tls_mode", "proxy", DAEMON_OWNER) or "").strip().lower())
    return m if m in TLS_MODES else "proxy"
def _tls_ext_paths():
    return (str(get_setting("tls_cert_path", "", DAEMON_OWNER) or "").strip(),
            str(get_setting("tls_key_path", "", DAEMON_OWNER) or "").strip())
def _tls_active_pair():
    """(cert, key) the configured mode WOULD serve with, or (None, None)."""
    m = _tls_mode()
    if m == "local":
        c, k = str(TLS_DIR / "host.crt"), str(TLS_DIR / "host.key")
        return (c, k) if os.path.exists(c) and os.path.exists(k) else (None, None)
    if m == "external":
        c, k = _tls_ext_paths()
        if c and k and os.path.exists(c) and os.path.exists(k):
            return (c, k)
    return (None, None)
def _tls_leaf(path):
    """The server's own certificate from a PEM file, without the chain or a key."""
    import re as _re
    with open(path, encoding="ascii", errors="replace") as f:
        found = _re.search(r"-----BEGIN CERTIFICATE-----[A-Za-z0-9+/=\s]+-----END CERTIFICATE-----", f.read())
    return found.group(0) + "\n" if found else None
def _tls_fingerprint(pem):
    """SHA-256 of the certificate in groups of four, exactly as the NOIR app shows it."""
    import ssl as _ssl
    code = hashlib.sha256(_ssl.PEM_cert_to_DER_cert(pem)).hexdigest().upper()
    return " ".join(code[i:i + 4] for i in range(0, len(code), 4))
def _tls_app_cert():
    """(certificate, None) for the NOIR app, or (None, what to do first)."""
    if not TLS_SERVED or not _TLS_SERVED_LEAF:
        return None, ("The app needs HTTPS from NOIR itself. The owner can turn it on in Settings > Connection & TLS: "
                      "generate a certificate, choose Local CA, apply it and restart NOIR. If a proxy such as Caddy on this "
                      "machine already provides HTTPS, app sync through it can be turned on in Settings > Connections instead.")
    try:
        saved = _tls_leaf(_TLS_SERVED_CERT)
    except OSError:
        saved = None
    if saved != _TLS_SERVED_LEAF or _tls_active_pair()[0] != _TLS_SERVED_CERT:
        return None, "The certificate changed. Restart NOIR first, then download it."
    return _TLS_SERVED_LEAF, None
def _tls_ctx_from(cert, key):
    import ssl as _r4_ssl
    ctx = _r4_ssl.SSLContext(_r4_ssl.PROTOCOL_TLS_SERVER)
    try:
        ctx.minimum_version = _r4_ssl.TLSVersion.TLSv1_2
    except Exception:
        pass
    ctx.load_cert_chain(certfile=cert, keyfile=key)  # OpenSSL checks key/cert MATCH here
    return ctx
HELP_BODIES["shares"] = """
<p>With a guest link somebody can chat with a copy of your agent, without an account. Open <b>Guest links</b> in the menu of the chat page.</p>
<h2>Make one</h2>
<ol>
<li>Give it a name, which your guest sees, and an end date if you like.</li>
<li>Send the link and the password in two different ways, for example one by mail and one by phone. NOIR shows the password only once.</li>
</ol>
<p>The link uses the address in your browser. Your guest has to be able to reach it, so at home or over your VPN if NOIR is not open to the internet.</p>
<h2>What a guest can do</h2>
<p>At first only chat. The copy gets your persona and the house rules, but not your chats, files or passwords. Your agent knows that it is talking to a guest. <b>What it may do</b> opens more:</p>
<ul>
<li><b>Tools</b>, one by one, and only those that you have yourself. They work only while the page Guest links is open. A minute after you close it, guests can only chat.</li>
<li><b>Its own memory.</b> What it learns stays with this link. Under <b>What it has learned</b> you can read the files and copy single ones into your memory.</li>
<li><b>Older chats of this link.</b> All guests of the link then share them.</li>
</ul>
<p>If a guest needs a tool that is not allowed, the question appears on the page, never in your chats. It ends after a day.</p>
<h2>What it costs</h2>
<p>Guests use your model and your API key. They count for your <a href="help/models">spending limits</a>, and each link has a limit for messages.</p>
<h2>End it</h2>
<p><b>Switch off</b> stops a link until you switch it on again. <b>New password</b> signs all guests out. <b>Delete</b> removes the link with its chats and everything it has learned.</p>
<h2>Try it yourself</h2>
<p>Open the link in a private window. In your normal window NOIR knows that it is you.</p>
"""
HELP_BODIES["skills"] = """
<p>Everything here is under Settings, Persona &amp; memory. It belongs to your account only.</p>
<table><tr><th>What</th><th>For</th><th>When your agent reads it</th></tr>
<tr><td><b>Your persona</b></td><td>how your agent behaves: tone, language, rules</td><td>in every chat</td></tr>
<tr><td><b>Memory files</b></td><td>what it should know about you</td><td>in every chat. It can also write them, if you allow the tool.</td></tr>
<tr><td><b>Skills</b></td><td>how to do one kind of work</td><td>in every chat, while they are ticked</td></tr>
<tr><td><b>Instructions for this chat</b></td><td>something for one chat only (three dots in the chat)</td><td>in that chat</td></tr></table>
<h2>Short is better</h2>
<p>All of it goes to the model with every request. 10 KB are about 2,500 tokens, which cost money each time and leave less room for the chat. Write one topic in each file, and take out ticks that you do not need.</p>
<h2>Prompt library</h2>
<p>Keep several personas and switch between them. The one that you choose is used instead of the text under Your persona.</p>
<h2>Who sees them</h2>
<p>Only you and your model provider. Other accounts cannot. A <a href="help/shares">guest link</a> does not get your skills, and your memories only if you add them. In a <a href="help/groups">group chat</a> both stay out until you allow it.</p>
<h2>Find something in earlier chats</h2>
<p>Your agent can search your earlier chats. <b>By keyword</b> always works. <b>By meaning</b> also finds other words for the same thing; for this, a small extra model turns your messages into numbers. It can run at a provider or, with Ollama, at home.</p>
"""
HELP_INDEX.append(("shares", "Guest links", "let somebody chat with a copy of your agent, without an account"))
HELP_INDEX.append(("skills", "Persona, memory and skills", "what your agent knows, how it behaves, and what that costs"))
HELP_BODIES["tls"] = """
<p>HTTPS encrypts everything between your devices and NOIR. The app and passkeys need it. The owner chooses who does it under Settings, System, <b>Connection &amp; TLS</b>.</p>
<table><tr><th>Mode</th><th>Who has the certificate</th><th>Good for</th></tr>
<tr><td><b>Proxy</b> (default)</td><td>Caddy, nginx or another proxy in front of NOIR</td><td>most people, and everybody with a domain</td></tr>
<tr><td><b>Local CA</b></td><td>NOIR makes its own</td><td>no domain and no proxy. Each device has to trust the certificate once.</td></tr>
<tr><td><b>Existing certificate</b></td><td>NOIR uses files that you already have</td><td>certificates from certbot or acme.sh without a proxy</td></tr></table>
<p>A new mode begins after a restart, and the card shows when one is needed. NOIR checks certificate files before it saves them.</p>
<h2>A: Caddy in front (recommended)</h2>
<p>Install Caddy per its own docs (<a href="https://caddyserver.com/docs">caddyserver.com/docs</a>), then this is the entire Caddyfile for a real domain:</p>
<pre><code>noir.example.com {
    reverse_proxy 127.0.0.1:8470
}</code></pre>
<p>Caddy requests, renews, and installs the certificate itself. Leave NOIR in <b>Proxy</b> mode; it stays on loopback and Caddy talks to it there. No real domain? Caddy can be its own certificate authority:</p>
<pre><code>192.0.2.10 {
    tls internal
    reverse_proxy 127.0.0.1:8470
}</code></pre>
<p>(<code>192.0.2.10</code> is a documentation placeholder - use your box's actual address. Then run <code>caddy trust</code> on each device, or export Caddy's root certificate per its docs, so browsers stop warning.)</p>
<div class="card"><p style="margin:0"><b>Please read:</b> commands provided to assist; these tools are very safe, but this project does not control that repository - review before you run.</p></div>
<h2>B: NOIR's own certificate</h2>
<ol>
<li>Settings &rsaquo; System &rsaquo; Connection &amp; TLS &rsaquo; choose <b>Local CA</b> &rarr; <b>Generate</b>. This creates a 10-year CA and a ~2-year host certificate with SubjectAltNames for localhost, this hostname, hostname.local, and 127.0.0.1 - plus any extra names or addresses you type in (bare hostnames and IPs, comma-separated).</li>
<li>Download <code>ca.crt</code> from the card (every signed-in account can fetch it; it is a public certificate, the private half never leaves the box - the TLS directory is mode 0700 and keys are 0600).</li>
<li>The NOIR app does not use <code>ca.crt</code>. Get its certificate in Settings &rsaquo; Connections &rsaquo; NOIR app.</li>
<li>Install <code>ca.crt</code> on each device:</li>
</ol>
<pre><code># Windows (PowerShell, as Administrator)
certutil -addstore Root ca.crt

# macOS (Terminal, admin)
sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain ca.crt

# Debian / Ubuntu (incl. Raspberry Pi OS)
sudo cp ca.crt /usr/local/share/ca-certificates/cairn-ca.crt
sudo update-ca-certificates</code></pre>
<p><b>Android:</b> Settings &rarr; Security &rarr; More security settings &rarr; Encrypt or install credentials &rarr; CA certificate. <b>iOS/iPadOS:</b> open the downloaded ca.crt &rarr; Install Profile &rarr; then Settings &rsaquo; General &rsaquo; About &rsaquo; Certificate Trust Settings &rarr; enable full trust for it. That last toggle is easy to miss and the warnings are inexplicable without it.</p>
<p>Re-issuing the host certificate (new name, new address) reuses the same CA, so devices that already trust it keep trusting - nothing to reinstall. The CA itself is never silently rotated: regenerate replaces it deliberately or not at all.</p>
<h2>C: a real certificate from certbot</h2>
<p>Needs a real domain pointing at your network. Install per <a href="https://certbot.eff.org">certbot.eff.org</a>, then:</p>
<pre><code>sudo certbot certonly --standalone -d noir.example.com</code></pre>
<p>Files land in <code>/etc/letsencrypt/live/noir.example.com/</code>. In Settings &rsaquo; System &rsaquo; Connection &amp; TLS choose <b>Existing certificate</b>, paste the <code>fullchain.pem</code> and <code>privkey.pem</code> paths, save (validated before it is accepted), restart. Renewals: certbot replaces the files in place, so NOIR just needs a restart after each renewal - or leave the cert with a proxy and stay in Proxy mode, which sidesteps this entirely.</p>
<h2>D: a real certificate from acme.sh</h2>
<pre><code>curl https://get.acme.sh | sh -s email=you@example.com
~/.acme.sh/acme.sh --issue -d noir.example.com --standalone
~/.acme.sh/acme.sh --install-cert -d noir.example.com --fullchain-file /opt/noir-tls/fullchain.pem --key-file /opt/noir-tls/privkey.pem</code></pre>
<p>Point NOIR at those two installed paths (it must be able to read the key as the user NOIR runs under - <code>--key-file-mode 640</code> with group ownership is the polite shape). Docs: <a href="https://github.com/acmesh-official/acme.sh">acmesh-official/acme.sh</a>.</p>
<div class="card"><p style="margin:0"><b>Please read:</b> commands provided to assist; these tools are very safe, but this project does not control that repository - review before you run.</p></div>
<h2>Without HTTPS</h2>
<p>You can sign in over plain http in your own network, but then everybody on the way can read along, your password included. Use it only to get started. A VPN protects the way through the internet; HTTPS also protects the rest, and the app needs it anyway.</p>
<p>NOIR does not fetch certificates from the internet by itself. A proxy such as Caddy does that better, and renews them.</p>
"""
HELP_BODIES["remote"] = """
<p>NOIR answers only on the machine that it runs on (127.0.0.1) until you open a way to it.</p>
<h2>1. A VPN (recommended)</h2>
<p>Your phone and laptop then work as if they were at home, and nobody else can even see NOIR.</p>
<ul>
<li><b>WireGuard</b> runs on your router or firewall, for example OPNsense, OpenWrt or a FRITZ!Box. It needs one open UDP port, which does not answer strangers. <a href="https://www.wireguard.com">wireguard.com</a></li>
<li><b>Tailscale</b> is quicker to set up and needs no open port, but an account at Tailscale. <a href="https://tailscale.com">tailscale.com</a></li>
</ul>
<p>Use <a href="help/tls">HTTPS</a> over the VPN as well.</p>
<h2>2. A proxy in your network</h2>
<p>Caddy or nginx has the certificate and passes requests on to NOIR. If the proxy is on the same machine, NOIR stays on 127.0.0.1. If it is on another one, start NOIR with <code>NOIR_HOST=0.0.0.0</code> and let only the proxy through the firewall to port 8470.</p>
<p>The proxy has to send <code>X-Forwarded-Proto</code> and <code>X-Forwarded-For</code>. Caddy does this by itself. nginx needs:</p>
<pre>proxy_set_header Host $host;
proxy_set_header X-Forwarded-Proto $scheme;
proxy_set_header X-Forwarded-For $remote_addr;
proxy_buffering off;
client_max_body_size 64m;</pre>
<p>To sync the app through a proxy on the same machine, turn it on under Settings, Connections, NOIR app. The owner can do it for everybody under Settings, System, Connection &amp; TLS.</p>
<h2>3. A port that is open to the internet (better not)</h2>
<p>Then everybody can try to get in, all day, and every mistake in NOIR, the proxy or your settings can be used from anywhere.</p>
<p>If you do it anyway, all of this:</p>
<ol>
<li>Only port 443, only to the proxy, with a real certificate. Never forward 8470, or the port that <a href="help/ha">two servers</a> use between them.</li>
<li>The proxy on the same machine as NOIR. Only then does NOIR know who is asking, and slows down one attacker instead of everybody.</li>
<li>A passkey or a <a href="help/signin">second step</a> for every account, before you open the port.</li>
<li>Settings, People, Invites: <b>Who may ask for an account</b> on <b>Only with an invite code</b> or <b>Nobody</b>.</li>
<li><a href="help/updates">Security updates</a> on, <a href="help/backup">backups</a> with a copy somewhere else.</li>
<li>Shell commands ask first. A web page or a mail that your agent reads can try to give it orders.</li>
</ol>
<p>Strangers then see the page for signing in, this help and whether NOIR runs, and nothing else.</p>
<p>A <a href="help/groups">group chat</a> with people outside of your network is different: it has its own port that answers only to invites, and only while a group is open. <a href="help/firewall">How to forward it</a></p>
"""
def _r4_openssl(args, timeout=60):
    return subprocess.run(["openssl"] + list(args), capture_output=True, text=True, timeout=timeout)
def _tls_validate_pair(cert, key):
    """None = pair parses, matches, and is not expired. Error string otherwise."""
    if not cert or not key:
        return "both a certificate path and a private key path are required"
    if not os.path.exists(cert):
        return "certificate file not found"
    if not os.path.exists(key):
        return "key file not found"
    try:
        _tls_ctx_from(cert, key)
    except Exception as e:
        return "OpenSSL rejected the pair (mismatch, wrong format, or unreadable): " + type(e).__name__
    try:
        import ssl as _r4_ssl2
        import datetime as _r4_dt
        import email.utils as _r4_eu
        na = _r4_ssl2._ssl._test_decode_cert(cert).get("notAfter")
        if na:
            _exp = _r4_eu.parsedate_to_datetime(na)
            if _exp < _r4_dt.datetime.now(_r4_dt.timezone.utc):
                return "certificate expired on " + na
    except Exception:
        pass  # expiry peek is a nicety; load_cert_chain above is the real gate
    return None
_TLS_HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$")
def _tls_hostname():
    """AUDIT/B10: ONE answer to "what is this box called" for the local CA.
    The CA's name constraints validated the hostname and fell back to "cairn";
    the host certificate used the raw gethostname() string. On a box whose
    name is not a clean DNS label (an underscore is enough) the two disagreed,
    so every Generate failed its own verify step with advice to delete the CA
    - which could never help. Short label, strict shape, same fallback the
    constraints always used (kept as "cairn" so existing CAs stay valid)."""
    try:
        import socket as _b10_sock
        hn = (_b10_sock.gethostname() or "").split(".")[0]
    except Exception:
        hn = ""
    return hn if (hn and _TLS_HOST_RE.match(hn)) else "cairn"
def _r13_name_constraints(san_extra=""):
    """T-B13: permitted-name set for the local CA's nameConstraints
    extension (critical). This CA is installed as a trust root on user
    devices, so a stolen CA key must not be able to mint certs for public
    names. Permitted: the names the host cert carries (localhost, <host>,
    <host>.local), the .local mDNS suffix, san_extra entries that pass the
    same strict shape checks _tls_generate uses, and the loopback/RFC1918/
    ULA IP ranges. Residual (documented): CAs minted before this fix are
    unconstrained and are never silently rotated - _tls_status() reports
    ca_constrained=false for them and the TLS page explains the manual
    replacement. ca.key stays 0600 on disk; vault-wrapping it is future."""
    import re as _n13_re
    import ipaddress as _n13_ip
    # same strict hostname shape as the 0.6t Y SAN guard: anything odd in
    # san_extra is DROPPED here rather than reaching the openssl ext value.
    _N13_RE = _n13_re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
    hn = _tls_hostname()   # AUDIT/B10: the SAME name _tls_generate puts in the host cert
    names = {"localhost", hn, hn + ".local"}
    extras = []
    for part in (san_extra or "").split(","):
        part = part.strip()
        if part.startswith("DNS:"):
            part = part[4:]
        elif part.startswith("IP:"):
            part = part[3:]
        if not part or "/" in part:
            continue
        try:
            ip = _n13_ip.ip_address(part)
        except ValueError:
            if _N13_RE.match(part):
                names.add(part)
            continue
        if ip.version == 4:
            extras.append("permitted;IP:" + str(ip) + "/255.255.255.255")
        else:
            g = ":".join(format(int(x, 16), "x") for x in ip.exploded.split(":"))
            extras.append("permitted;IP:" + g + "/FFFF:FFFF:FFFF:FFFF:FFFF:FFFF:FFFF:FFFF")
    perm = ["permitted;DNS:" + n for n in sorted(names)]
    perm.append("permitted;DNS:.local")
    perm += ["permitted;IP:127.0.0.0/255.0.0.0", "permitted;IP:10.0.0.0/255.0.0.0",
             "permitted;IP:172.16.0.0/255.240.0.0", "permitted;IP:192.168.0.0/255.255.0.0",
             "permitted;IP:100.64.0.0/255.192.0.0",  # R10-08: CGNAT / Tailscale
             "permitted;DNS:.home.arpa", "permitted;DNS:.internal",
             "permitted;IP:0:0:0:0:0:0:0:1/FFFF:FFFF:FFFF:FFFF:FFFF:FFFF:FFFF:FFFF",
             "permitted;IP:fc00:0:0:0:0:0:0:0/fe00:0:0:0:0:0:0:0"]
    perm += sorted(set(extras))
    return "critical," + ",".join(perm)
def _tls_generate(san_extra=""):
    """Local CA (4096 RSA, 10y) + host cert (2048, ~2y) via openssl. Refuses to
    silently rotate an existing CA: reissue reuses it. Raises RuntimeError with
    an operator-readable message."""
    if _r4_openssl(["version"]).returncode != 0:
        raise RuntimeError("openssl is not available on this box - install it, or use mode=external")
    TLS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(str(TLS_DIR), 0o700)
    except Exception:
        pass
    ca_key, ca_crt = str(TLS_DIR / "ca.key"), str(TLS_DIR / "ca.crt")
    host_key, host_csr, host_crt = str(TLS_DIR / "host.key"), str(TLS_DIR / "host.csr"), str(TLS_DIR / "host.crt")
    def _run(args, what):
        try:
            r = _r4_openssl(args)
        except Exception as e:
            raise RuntimeError("openssl " + what + " failed: " + type(e).__name__)
        if r.returncode != 0:
            raise RuntimeError("openssl " + what + " failed: " + ((r.stderr or "").strip()[:300] or "exit " + str(r.returncode)))
    ca_created = False
    if not (os.path.exists(ca_key) and os.path.exists(ca_crt)):
        _run(["genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:4096", "-out", ca_key], "CA keygen")
        os.chmod(ca_key, 0o600)
        _run(["req", "-x509", "-new", "-sha256", "-days", "3650", "-key", ca_key,
              "-subj", "/CN=NOIR Local CA",
              "-addext", "basicConstraints=critical,CA:TRUE",
              "-addext", "keyUsage=critical,keyCertSign,cRLSign",
              "-addext", "nameConstraints=" + _r13_name_constraints(san_extra),
              "-out", ca_crt], "CA self-sign")
        ca_created = True
    # R10-08: build the new pair beside the live one; it replaces the live
    # pair only after it validates against THIS CA's frozen name constraints.
    host_key_live, host_crt_live = host_key, host_crt
    host_key, host_crt = host_key + ".new", host_crt + ".new"
    _run(["genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", host_key], "host keygen")
    os.chmod(host_key, 0o600)
    hn = _tls_hostname()   # AUDIT/B10: validated; identical to the CA constraint name
    sans = ["DNS:localhost", "DNS:" + hn, "DNS:" + hn + ".local", "IP:127.0.0.1"]
    import ipaddress as _r4_ip
    import re as _r4_re
    # 0.6t Y (audit round 7): SAN entries land verbatim in an openssl ext file;
    # strip() only trims ENDS, so a CR/LF/TAB in the MIDDLE of an entry could
    # smuggle extra openssl config lines (e.g. basicConstraints=CA:TRUE).
    # Control chars refused outright; DNS entries must match strict hostname.
    _Y_HOSTNAME_RE = _r4_re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
    for part in (san_extra or "").split(","):
        part = part.strip()
        if not part:
            continue
        if "://" in part or "/" in part or " " in part or any(c in part for c in "\r\n\t"):
            raise RuntimeError("SAN entry looks wrong: " + part + " (want bare hostnames and/or IPs, comma-separated)")
        try:
            _r4_ip.ip_address(part)
            sans.append("IP:" + part)
            continue
        except ValueError:
            pass
        if not _Y_HOSTNAME_RE.match(part):
            raise RuntimeError("SAN entry looks wrong: " + part + " (want bare hostnames and/or IPs, comma-separated)")
        sans.append("DNS:" + part)
    _run(["req", "-new", "-key", host_key, "-subj", "/CN=" + hn, "-out", host_csr], "host CSR")
    ext = str(TLS_DIR / "host.ext")
    with open(ext, "w", encoding="utf-8") as f:
        f.write("basicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\n"
                "extendedKeyUsage=serverAuth\nsubjectAltName=" + ",".join(sans) + "\n")
    _run(["x509", "-req", "-in", host_csr, "-CA", ca_crt, "-CAkey", ca_key,
          "-days", "825", "-sha256", "-set_serial", str(int(time.time() * 1000)),
          "-extfile", ext, "-out", host_crt], "host cert signing")
    _vr = _r4_openssl(["verify", "-CAfile", ca_crt, host_crt])
    if _vr.returncode != 0:
        for _p in (host_key, host_crt):
            try:
                os.unlink(_p)
            except OSError:
                pass
        _vl = [l for l in ((_vr.stdout or "") + (_vr.stderr or "")).splitlines() if "lookup:" in l]
        _why = (_vl[0].split("lookup:", 1)[1].strip() if _vl else "verification failed")[:120]
        raise RuntimeError("the new host certificate would NOT validate against your local CA ("
                           + _why + "). The CA's name constraints were fixed when it was created; to add these "
                           "names, delete state/tls/ca.key + ca.crt, generate again with the full list, "
                           "and reinstall the CA on your devices. Your current certificate is unchanged.")
    os.replace(host_key, host_key_live)
    os.replace(host_crt, host_crt_live)
    return {"ca_created": ca_created, "sans": sans, "cert": host_crt_live, "ca": ca_crt}
def _tls_status():
    m = _tls_mode()
    apair = _tls_active_pair()
    shown = None if m == "proxy" else (apair[0] or _tls_ext_paths()[0] or (str(TLS_DIR / "host.crt") if _tls_mode() == "local" else None))
    if m == "proxy" and os.path.exists(str(TLS_DIR / "host.crt")):
        shown = str(TLS_DIR / "host.crt")   # preview the local cert validity before switching
    cert_valid, cert_error = (False, None)
    if shown and os.path.exists(shown):
        kk = None
        if apair and apair[0] == shown:
            kk = apair[1]
        elif os.path.exists(str(TLS_DIR / "host.key")) and shown == str(TLS_DIR / "host.crt"):
            kk = str(TLS_DIR / "host.key")
        if kk:
            cert_error = _tls_validate_pair(shown, kk)
            cert_valid = cert_error is None
        else:
            cert_error = "key path not saved (write-only fields)"
    restart_required = (_TLS_RUNTIME != m) or (TLS_SERVED != (apair[0] is not None)) or (apair[0] is not None and apair[0] != _TLS_SERVED_CERT)
    env_lock = os.environ.get("NOIR_TLS_MODE", "").strip() or None
    cpath, kpath = _tls_ext_paths()
    # T-B13: is the on-disk CA name-constrained? None = cannot tell (no CA
    # or openssl unreadable); False = pre-T-B13 unconstrained CA - residual:
    # replace it manually, the daemon never rotates the CA silently.
    ca_constrained = None
    _ca13 = str(TLS_DIR / "ca.crt")
    if os.path.exists(_ca13):
        try:
            _r13x = _r4_openssl(["x509", "-in", _ca13, "-noout", "-ext", "nameConstraints"])
            ca_constrained = "Name Constraints" in (_r13x.stdout or "")
        except Exception:
            ca_constrained = None
    return {"mode": m, "runtime_mode": _TLS_RUNTIME, "tls_served": bool(TLS_SERVED),
            "ca_exists": os.path.exists(str(TLS_DIR / "ca.crt")), "ca_constrained": ca_constrained,
            "cert": shown,
            "cert_valid": cert_valid, "cert_error": cert_error,
            "cert_path": cpath, "key_path_present": bool(kpath),
            "restart_required": bool(restart_required), "env_lock": env_lock,
            "app_proxy": _mobile_sync_proxy_for_all()}
def _host_is_loopback(h):
    # H08: the maintenance-door test. "localhost", empty, 127/8 and ::1 pass;
    # 0.0.0.0 explicitly does NOT (bind-all is reachable from the wire).
    h = (h or "").strip().strip("[]")
    if h in ("", "localhost"):
        return True
    try:
        import ipaddress as _h8ip
        return _h8ip.ip_address(h).is_loopback
    except ValueError:
        return False
def _v18_transport_stance(bind_host, tls_served):
    """V18: plaintext HTTP on a non-loopback bind is a DELIBERATE insecure-LAN
    stance, never a silent one. The first-setup flow intentionally survives
    plain HTTP (getting in must never require trusting a stranger's
    certificate), so this warns prominently instead of refusing to boot -
    the TLS-mode fail-closed (the H08 posture above) still refuses plaintext
    non-loopback whenever TLS IS configured. Returns the warning string, or
    None when the bind needs no warning."""
    if tls_served or _host_is_loopback(bind_host):
        return None
    acked = (os.environ.get("NOIR_ALLOW_INSECURE_LAN") or "").strip() == "1"
    return ("PLAINTEXT HTTP on %s - the session cookie cannot carry the Secure "
            "flag on this transport, so logins DO stick and tokens travel in "
            "the clear for anyone on the path.%s"
            % (bind_host,
               " Acknowledged via NOIR_ALLOW_INSECURE_LAN=1." if acked else
               " Put TLS in front (/help/tls), bind NOIR_HOST=127.0.0.1, or "
               "set NOIR_ALLOW_INSECURE_LAN=1 to run plain-on-LAN knowingly."))
def _tls_wire(server):
    """H08: TLS wiring with fail-closed semantics. Returns True when TLS will be
    served (T-A3: per-connection wrap - the listener itself stays plain and
    _tls_ctx is set on the server for _BoundedHTTPServer._worker to use). Raises RuntimeError BEFORE the socket serves when a
    TLS mode cannot deliver TLS on a non-loopback bind - the address that was
    HTTPS yesterday must never be HTTP today."""
    global TLS_SERVED, _TLS_RUNTIME, _TLS_SERVED_CERT, _TLS_SERVED_LEAF
    _cert, _key = _tls_active_pair()
    _TLS_RUNTIME = _tls_mode()
    if _TLS_RUNTIME == "proxy":
        return False
    if _cert:
        try:
            # T-A3: do NOT wrap the listener. load_cert_chain still runs here,
            # so a bad pair raises at boot and fail-closed is unchanged; each
            # accepted connection is wrapped per-worker instead, which is what
            # keeps one idle TCP conn from freezing the whole accept loop.
            server._tls_ctx = _tls_ctx_from(_cert, _key)
            TLS_SERVED = True
            _TLS_SERVED_CERT = _cert
            _TLS_SERVED_LEAF = _tls_leaf(_cert)
            log.info("TLS: mode=%s serving HTTPS on %s:%d (cert %s)", _TLS_RUNTIME, HOST, PORT, _cert)
            return True
        except Exception as _h8e:
            if not _host_is_loopback(HOST):
                raise RuntimeError(
                    "TLS mode=%s but cert %s could not be loaded (%s: %s) - "
                    "REFUSING to serve plaintext on non-loopback %s:%d. Fix the "
                    "cert, switch TLS mode to proxy, or boot once with "
                    "NOIR_HOST=127.0.0.1 as the maintenance door."
                    % (_TLS_RUNTIME, _cert, type(_h8e).__name__, _h8e, HOST, PORT))
            log.error("TLS: mode=%s but %s could not be loaded (%s: %s) - PLAIN on LOOPBACK ONLY (maintenance door); fix the cert or switch mode",
                      _TLS_RUNTIME, _cert, type(_h8e).__name__, _h8e)
            return False
    if not _host_is_loopback(HOST):
        raise RuntimeError(
            "TLS mode=%s but no usable cert+key pair exists - REFUSING to serve "
            "plaintext on non-loopback %s:%d. Generate the local CA, save an "
            "existing pair, switch TLS mode to proxy, or boot once with "
            "NOIR_HOST=127.0.0.1 as the maintenance door."
            % (_TLS_RUNTIME, HOST, PORT))
    log.error("TLS: mode=%s but no usable cert+key pair exists - PLAIN on LOOPBACK ONLY (maintenance door); generate the local CA or save an existing pair", _TLS_RUNTIME)
    return False
# HA-BEGIN
