"""E-mail over IMAP and SMTP, for every provider that offers them. Proton Mail does through its Bridge."""
import base64, concurrent.futures, datetime, email, email.message, email.policy, email.utils, html, imaplib, re, smtplib, ssl, time

net = None  # net.py next to this file; whoever loads this one sets it

FETCH_MAX = 20 * 1024 * 1024
HEAD = "BODY.PEEK[HEADER.FIELDS (FROM TO CC SUBJECT DATE MESSAGE-ID)]"
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
SPECIAL = {"sent": ("\\sent", "sent", "sent items", "sent messages", "gesendet"), "trash": ("\\trash", "trash", "deleted items", "deleted messages", "bin", "papierkorb"),
           "drafts": ("\\drafts", "drafts", "draft"), "archive": ("\\archive", "archive"), "spam": ("\\junk", "spam", "junk", "junk e-mail")}


class MailError(Exception):
    """For people; holds no password."""


# ---------------------------------------------------------------- addresses ----
def address(typed):
    """'imap.example.org, smtp.example.org:587' -> with ports, or NetError. The second server is only for sending."""
    out = []
    for part, port in zip(re.split(r"[,;\s]+", str(typed or "").strip().strip(",;")), (993, 465, 0)):
        m = re.fullmatch(r"(?:(?:imaps?|smtps?|ssl|tls)://)?(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9_](?:[A-Za-z0-9._-]*[A-Za-z0-9_])?)(?::(\d{1,5}))?/?", part)
        if not m or not port or m.group(2) and not 0 < int(m.group(2)) < 65536 or len(m.group(1)) > 253:
            raise net.NetError("address", "write the server for reading and the one for sending, such as imap.example.org, smtp.example.org")
        out.append("%s:%d" % (m.group(1).lower(), int(m.group(2) or port)))
    return ", ".join(out)


def servers(text):
    return [(h.strip("[]"), int(p)) for h, _, p in (s.rpartition(":") for s in text.split(", "))]


def provider(user, known):
    """What the catalogue knows about the provider of an address, or None."""
    domain = str(user or "").strip().rpartition("@")[2].lower().rstrip(".")
    return next((p for p in known if domain in p["domains"]), None)


def _published(domain):
    """The servers that the domain itself names for mail programs. Only the domain is asked for, never the address."""
    for url in ("https://autoconfig.%s/mail/config-v1.1.xml", "https://%s/.well-known/autoconfig/mail/config-v1.1.xml"):
        try: status, _, body = net.request("GET", url % domain, cap=100000, total=10, wait=5)
        except net.NetError: continue
        if status == 200:
            found = published(body.decode("utf-8", "replace"))
            if found: return found
    return None


def published(text):
    """Reads such an answer: "server, server", or None if it holds no encrypted server for reading."""
    out = []
    for name, kind, sure in (("incoming", "imap", 993), ("outgoing", "smtp", 465)):
        rows = []
        for block in re.findall(r'<%sServer\s+type="%s"\s*>(.*?)</%sServer>' % (name, kind, name), text, re.S | re.I):
            host, port, safe = ((re.search(r"<%s>\s*([^<\s]+)\s*</%s>" % (k, k), block, re.I) or ("", ""))[1] for k in ("hostname", "port", "socketType"))
            # Another port than the usual one is taken for STARTTLS, see _open.
            if port.isdigit() and safe.upper() == ("SSL" if int(port) == sure else "STARTTLS"): rows.append((int(port) != sure, host, port))
        if rows: out.append("%s:%s" % min(rows, key=lambda r: r[0])[1:])   # of equals the first, as the provider wants it
        elif not out: return None
    try: return address(", ".join(out))
    except net.NetError: return None


def _answers(kind, host, port):
    try: _close(_open(kind, host, port, ""))
    except (net.NetError, OSError): return False
    return True


def find(user, known):
    """The servers for a mail address: from the catalogue, from the domain itself, or by trying the usual names.
    Only servers with a certificate for their name are taken by guessing. No password is sent here."""
    p = provider(user, known)
    if p:
        if p.get("servers"): return address(p["servers"])
        raise MailError(p["hint"])
    domain = str(user or "").strip().rpartition("@")[2].rstrip(".")
    try: domain = domain.encode("idna").decode().lower()
    except UnicodeError: domain = ""
    if "@" not in str(user or "") or not re.fullmatch(r"(?:[a-z0-9_](?:[a-z0-9_-]*[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]", domain) or len(domain) > 240:
        raise MailError("Enter your whole e-mail address, or write the servers yourself, such as imap.example.org, smtp.example.org")
    found = _published(domain)
    if found: return found
    tries = [(_Imap, "imap.", 993), (_Imap, "mail.", 993), (_Smtp, "smtp.", 465), (_Smtp, "mail.", 465), (_Smtp, "smtp.", 587), (_Smtp, "mail.", 587)]
    with concurrent.futures.ThreadPoolExecutor(len(tries)) as pool:
        good = list(pool.map(lambda t: _answers(t[0], t[1] + domain, t[2]), tries))
    reading, sending = ([t for t, ok in zip(tries, good) if ok and t[0] is kind] for kind in (_Imap, _Smtp))
    if not reading:
        raise MailError("The mail servers of %s were not found. Your provider lists them; write the one for reading and the one for sending, such as imap.example.org, smtp.example.org" % domain)
    return ", ".join("%s%s:%d" % (name, domain, port) for _, name, port in reading[:1] + sending[:1])


# These want only the part before the @, at least from some of their users.
SHORT = {"imap.mail.me.com", "imap.free.fr", "smtp.free.fr", "imap.laposte.net", "smtp.laposte.net", "imap.uol.com.br", "smtps.uol.com.br",
         "imap.wp.pl", "smtp.wp.pl", "poczta.o2.pl", "imap.web.de", "smtp.web.de"}


def _names(host, user):
    return [user] + ([user.partition("@")[0]] if host in SHORT and "@" in user else [])


class _Trust:
    """Stands in for an ssl context, so that STARTTLS is held to the same rule as everything else."""
    def __init__(self, trusted):
        self.trusted = trusted
        self.check_hostname, self.verify_mode = True, ssl.CERT_REQUIRED

    def wrap_socket(self, sock, server_hostname=None, **_):
        return net._tls(sock, server_hostname, self.trusted)


def _dial(host, port):
    raw = net._socket(host, port, net.dial(host, port, True), net.TIMEOUT)
    raw.settimeout(net.TIMEOUT)
    return raw


class _Imap(imaplib.IMAP4):
    def __init__(self, host, port, trusted):
        self.trusted = trusted
        super().__init__(host, port)

    def _create_socket(self, timeout=None):
        raw = _dial(self.host, self.port)
        return net._tls(raw, self.host, self.trusted) if self.port == 993 else raw


class _Smtp(smtplib.SMTP):
    def __init__(self, host, port, trusted):
        self.trusted = trusted
        super().__init__(host, port, local_hostname="localhost", timeout=net.TIMEOUT)

    def _get_socket(self, host, port, timeout):
        raw = _dial(host, port)
        return net._tls(raw, host, self.trusted) if port == 465 else raw


def _open(kind, host, port, trusted):
    """A server connection that is encrypted, or an error. Nothing secret was sent yet."""
    line = None
    try:
        line = kind(host, port, trusted)
        if port not in (993, 465):
            line.starttls(ssl_context=_Trust(trusted)) if kind is _Imap else (line.ehlo(), line.starttls(context=_Trust(trusted)))
        if not isinstance(line.sock, ssl.SSLSocket):
            raise net.NetError("unreachable", "%s offers no encryption" % host)
        if kind is _Smtp: line.ehlo()
        return line
    except net.NetError:
        _close(line)
        raise
    except ssl.SSLCertVerificationError as e:
        _close(line)
        raise net.NetError("certificate", "the certificate of %s is not trusted (%s)" % (host, getattr(e, "verify_message", "") or "not trusted"))
    except (OSError, imaplib.IMAP4.error, smtplib.SMTPException, ValueError) as e:
        _close(line)
        raise net.NetError("unreachable", "no secure connection to %s, port %d (%s)" % (host, port, "timed out" if isinstance(e, TimeoutError) else type(e).__name__))


def _close(line):
    try: line and line.sock and line.sock.close()
    except (OSError, AttributeError): pass


def _connect(kind, host, port, trusted):
    """The usual authorities first; a certificate that was trusted by hand only where they say no."""
    try: return _open(kind, host, port, "")
    except net.NetError as e:
        if e.kind != "certificate" or not trusted: raise
    for one in trusted.split():
        try: return _open(kind, host, port, one)
        except net.NetError as e:
            if e.kind != "certificate": raise
    raise net.NetError("certificate", "%s shows another certificate than the one you trusted" % host)


class _Look(_Trust):
    """Notes the certificate and goes no further."""
    def wrap_socket(self, sock, server_hostname=None, **_):
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
        s = ctx.wrap_socket(sock, server_hostname=server_hostname)
        self.seen = net.fingerprint(s.getpeercert(True))
        return s


def certificate(text):
    """None if this machine trusts all servers by itself, else the fingerprints of those it does not."""
    out = []
    for i, (host, port) in enumerate(servers(text)):
        kind = _Smtp if i else _Imap
        try:
            _close(_open(kind, host, port, ""))
            continue
        except net.NetError as e:
            if e.kind != "certificate": raise
        look, line = _Look(""), None
        try:
            if port in (993, 465): line = look.wrap_socket(_dial(host, port), host)
            elif kind is _Imap:
                line = imaplib.IMAP4.__new__(_Imap); line.trusted = ""; _Imap.__init__(line, host, port, ""); line.starttls(ssl_context=look)
            else:
                line = _Smtp(host, port, ""); line.ehlo(); line.starttls(context=look)
        except (OSError, imaplib.IMAP4.error, smtplib.SMTPException, ValueError) as e:
            raise net.NetError("unreachable", "no secure connection to %s (%s)" % (host, type(e).__name__))
        finally:
            line.close() if isinstance(line, ssl.SSLSocket) else _close(line)
        if look.seen not in out: out.append(look.seen)
    return " ".join(out) or None


# ---------------------------------------------------------------- small parts ----
def encode_folder(name):
    """Folder names travel in a UTF-7 of their own."""
    def part(m): return "&" + base64.b64encode(m.group().encode("utf-16-be")).decode().rstrip("=").replace("/", ",") + "-"
    return re.sub(r"[^\x20-\x7e]+", part, name.replace("&", "&-"))


def decode_folder(name):
    def part(m):
        if not m.group(1): return "&"
        try: return base64.b64decode(m.group(1).replace(",", "/") + "=" * (-len(m.group(1)) % 4)).decode("utf-16-be")
        except ValueError: return m.group()
    return re.sub(r"&([^-]*)-", part, name)


def _quote(text):
    text = str(text)
    if re.search(r"[\r\n\0]", text): raise MailError("a value holds a line break")
    return '"%s"' % text.replace("\\", "\\\\").replace('"', '\\"')


def _ids(value):
    found = re.fullmatch(r"\s*\d{1,10}(\s*,\s*\d{1,10}){0,99}\s*", str(value))
    if not found: raise MailError("id is the number that search shows, or several with commas, at most 100")
    return re.sub(r"\s", "", str(value))


def _day(value, now, zone):
    try: d = datetime.date.fromisoformat(str(value).strip()[:10])
    except ValueError: raise MailError("%r is not a day. Use 2026-05-01" % str(value)[:40])
    return "%d-%s-%d" % (d.day, MONTHS[d.month - 1], d.year)


def _header(message, name):
    try: return re.sub(r"\s+", " ", str(message.get(name) or "")).strip()
    except Exception: return ""  # Broken headers are common, and one must not hide a mail.


def _parse(raw): return email.message_from_bytes(raw, policy=email.policy.default)


def _plain(text):
    text = re.sub(r"(?is)<(style|script|head)\b.*?</\1\s*>", "", text)
    text = re.sub(r"(?i)<br\s*/?>|</(p|div|tr|li|h\d)\s*>", "\n", text)
    text = html.unescape(re.sub(r"(?s)<[^>]*>", "", text)).replace("\xa0", " ")
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", text)).strip()


def _decoded(part):
    data = part.get_payload(decode=True) or b""
    try: return data.decode(part.get_content_charset() or "utf-8", "replace")
    except LookupError: return data.decode("latin-1")


def _parts(message):
    """(text, [(name, type, size, part)])"""
    plain, rich, files = [], [], []
    for p in message.walk():
        if p.is_multipart(): continue
        kind, name = p.get_content_type(), p.get_filename()
        if name or p.get_content_disposition() == "attachment" or not kind.startswith("text/"):
            files.append((re.sub(r"[\x00-\x1f]", "", name or "unnamed"), kind, len(p.get_payload(decode=True) or b""), p))
        else: (rich if kind == "text/html" else plain).append(_decoded(p))
    text = "\n".join(plain).replace("\r\n", "\n").strip()
    return text or "\n\n".join(_plain(r) for r in rich), files


def _people(value, what, need=False):
    text = ", ".join(value) if isinstance(value, list) else str(value or "")
    if re.search(r"[\r\n\0]", text): raise MailError("%s holds a line break" % what)
    out = [(n, a) for n, a in email.utils.getaddresses([text]) if a or n]
    for _, a in out:
        if not re.fullmatch(r"[^\s@<>,;:\"()\[\]\\]+@[^\s@<>,;:\"()\[\]\\]+", a): raise MailError("%r in %s is not an e-mail address" % (a[:80], what))
    if need and not out: raise MailError("%s is missing" % what)
    if len(out) > 100: raise MailError("more than 100 people in %s" % what)
    return out


# ---------------------------------------------------------------- the box ----
class Box:
    def __init__(self, entry, trusted="", now=None, zone=None):
        self.entry, self.trusted, self.now, self.zone = entry, trusted, now, zone
        self.servers, self.line, self.list = servers(entry["address"]), None, None

    def close(self):
        if self.line:
            try: self.line.logout()
            except (OSError, imaplib.IMAP4.error): pass
            _close(self.line)
            self.line = None

    def _ok(self, reply, doing):
        kind, data = reply
        if kind != "OK":
            said = " ".join(x.decode("utf-8", "replace") for x in data or [] if isinstance(x, bytes))[:300]
            raise MailError("the server refused to %s%s" % (doing, ": " + said if said else ""))
        return data

    def imap(self):
        if self.line is None:
            line = _connect(_Imap, *self.servers[0], self.trusted)
            self.line = line
            user, secret = self.entry.get("user") or "", self.entry.get("secret") or ""
            names = _names(self.servers[0][0], user)
            for name in names:
                try:
                    if "AUTH=PLAIN" in line.capabilities and "\0" not in name + secret:
                        line.authenticate("PLAIN", lambda _: ("\0%s\0%s" % (name, secret)).encode())
                    else: line.login(_quote(name) if '"' in name else name, secret)
                    break
                except (imaplib.IMAP4.error, UnicodeError) as e:
                    if name is not names[-1] and not isinstance(e, imaplib.IMAP4.abort): continue
                self.close()
                raise MailError("the mail server did not accept the login. Many providers want an app password or the one that Proton Bridge shows")
        return self.line

    def folders(self):
        if self.list is None:
            self.list = []
            for row in self._ok(self.imap().list(), "list the folders"):
                text = row[0] + b" " + row[1] if isinstance(row, tuple) else row
                m = re.match(rb'\(([^)]*)\) (?:"(?:\\.|[^"])*"|NIL) (?:\{\d+\} )?(.*)$', text or b"", re.S)
                if not m: continue
                name = m.group(2).decode("utf-8", "replace").strip()
                if name[:1] == '"' and not isinstance(row, tuple): name = re.sub(r"\\(.)", r"\1", name[1:-1])
                flags = m.group(1).decode("ascii", "replace").lower().split()
                self.list.append((decode_folder(name), name, flags))
        return self.list

    def folder(self, wanted):
        """The real name of a folder, also for sent, trash, drafts, archive and spam in every language."""
        w = str(wanted or "INBOX").strip()
        rows = self.folders()
        for shown, name, _ in rows:
            if shown == w: return name
        for shown, name, _ in rows:
            if shown.lower() == w.lower(): return name
        if w.lower() == "inbox": return "INBOX"
        for i, sign in enumerate(SPECIAL.get(w.lower(), ())):
            for shown, name, flags in rows:
                if sign in flags or i and re.split(r"[/.]", shown.lower())[-1] == sign: return name
        raise MailError("there is no folder %r. folders shows all" % w[:80])

    def enter(self, folder, write=False):
        name = self.folder(folder)
        self._ok(self.imap().select(_quote(name), readonly=not write), "open the folder")
        return name

    def uid(self, command, *args, doing="do this"):
        return self._ok(self.imap().uid(command, *args), doing)

    def find(self, criteria, words=()):
        """Searches; words that are not plain ASCII go one by one, because a line can hold only one of them."""
        plain = [c for c in criteria]
        special = []
        for key, value in words:
            if value.isascii(): plain.append("%s %s" % (key, _quote(value)))
            elif re.search(r"[\r\n\0]", value): raise MailError("a value holds a line break")
            else: special.append((key, value))
        rows = self.uid("SEARCH", " ".join(plain) or "ALL", doing="search")
        found = [int(x) for x in (rows[0] or b"").split()]
        for key, value in special:
            self.imap().literal = value.encode()
            rows = self.uid("SEARCH", "CHARSET", "UTF-8", key, doing="search")
            found = [x for x in found if x in {int(y) for y in (rows[0] or b"").split()}]
        return sorted(found)

    def heads(self, ids):
        if not ids: return []
        out = []
        for row in self.uid("FETCH", ",".join(map(str, ids)), "(UID FLAGS RFC822.SIZE %s)" % HEAD, doing="read"):
            if not isinstance(row, tuple): continue
            about, m = row[0].decode("ascii", "replace"), _parse(row[1])
            uid = re.search(r"\bUID (\d+)", about)
            flags = re.search(r"FLAGS \(([^)]*)\)", about)
            size = re.search(r"RFC822\.SIZE (\d+)", about)
            if uid:
                out.append({"id": int(uid.group(1)), "from": _header(m, "From"), "to": _header(m, "To")[:300], "subject": _header(m, "Subject"),
                            "date": _header(m, "Date"), "unread": "\\seen" not in (flags.group(1).lower() if flags else "\\seen"),
                            "flagged": "\\flagged" in (flags.group(1).lower() if flags else ""), "size": int(size.group(1)) if size else None})
        return sorted(out, key=lambda x: -x["id"])

    def raw(self, uid):
        """(bytes, whether the end is missing)"""
        rows = self.uid("FETCH", str(uid), "(RFC822.SIZE)", doing="read")
        size = re.search(rb"RFC822\.SIZE (\d+)", rows[0] if rows and isinstance(rows[0], bytes) else b"")
        if not size: raise MailError("there is no mail %s in this folder" % uid)
        cut = int(size.group(1)) > FETCH_MAX
        rows = self.uid("FETCH", str(uid), "(BODY.PEEK[]%s)" % ("<0.2000000>" if cut else ""), doing="read")
        data = next((r[1] for r in rows if isinstance(r, tuple)), None)
        if data is None: raise MailError("there is no mail %s in this folder" % uid)
        return data, cut

    def move(self, ids, target):
        line = self.imap()
        if "MOVE" in line.capabilities or "MOVE" in self.can():
            self.uid("MOVE", ids, _quote(target), doing="move")
            return "Moved."
        self.uid("COPY", ids, _quote(target), doing="copy")
        self.uid("STORE", ids, "+FLAGS.SILENT", "(\\Deleted)", doing="mark")
        return self.expunge(ids) or "Moved."

    def can(self):
        """What the server can do after the login."""
        rows = self._ok(self.imap().capability(), "say what it can do")
        return (rows[0] or b"").decode("ascii", "replace").upper().split() if rows else []

    def expunge(self, ids):
        if "UIDPLUS" not in self.can():  # A plain EXPUNGE would also remove what others marked.
            return "Marked as deleted. This server removes them when the folder is cleaned up."
        self.uid("EXPUNGE", ids, doing="delete")
        return None

    # -- actions
    def run(self, m):
        do = m["do"]
        work = getattr(self, "do_" + do)
        try: return work(m)
        except (OSError, imaplib.IMAP4.error, smtplib.SMTPException) as e:
            raise MailError("the connection to the mail server broke off (%s)" % ("timed out" if isinstance(e, TimeoutError) else type(e).__name__))
        finally: self.close()

    def do_folders(self, _):
        return [{"name": shown, **({"is": k} if (k := next((k for k, v in SPECIAL.items() if v[0] in flags), None)) else {})}
                for shown, _name, flags in self.folders() if "\\noselect" not in flags]

    def do_status(self, m):
        name = self.folder(m.get("folder"))
        rows = self._ok(self.imap().status(_quote(name), "(MESSAGES UNSEEN)"), "count")
        text = b" ".join(r if isinstance(r, bytes) else r[0] + r[1] for r in rows).decode("utf-8", "replace")
        got = {k: int(v) for k, v in re.findall(r"\b(MESSAGES|UNSEEN) (\d+)", text)}
        return {"folder": decode_folder(name), "mails": got.get("MESSAGES"), "unread": got.get("UNSEEN")}

    def do_search(self, m):
        self.enter(m.get("folder"))
        criteria = []
        if m.get("unread") in (True, "true"): criteria.append("UNSEEN")
        if m.get("flagged") in (True, "true"): criteria.append("FLAGGED")
        if m.get("since"): criteria.append("SINCE " + _day(m["since"], self.now, self.zone))
        if m.get("before"): criteria.append("BEFORE " + _day(m["before"], self.now, self.zone))
        words = [(k, str(m[f]).strip()) for f, k in (("from", "FROM"), ("to", "TO"), ("subject", "SUBJECT"), ("words", "TEXT")) if str(m.get(f) or "").strip()]
        found = self.find(criteria, words)
        try: most = max(1, min(int(m.get("max") or 20), 100))
        except ValueError: most = 20
        return {"found": len(found), "mails": self.heads(found[-most:])}

    def do_read(self, m):
        self.enter(m.get("folder"))
        ids = _ids(m["id"]).split(",")
        if len(ids) > 5: raise MailError("read at most 5 mails at once")
        out = []
        for uid in ids:
            data, cut = self.raw(uid)
            mail = _parse(data)
            text, files = _parts(mail)
            row = {"id": int(uid), **({"note": "This mail is very large; only its beginning was read."} if cut else {}), **{k.lower().replace("-", "_"): _header(mail, k) for k in ("From", "To", "Cc", "Reply-To", "Date", "Subject") if mail.get(k)},
                   "text": text, "attachments": [{"name": n, "type": t, "size": s} for n, t, s, _ in files]}
            out.append(row)
        return out[0] if len(out) == 1 else out

    def do_attachment(self, m):
        self.enter(m.get("folder"))
        data, _ = self.raw(_ids(m["id"]).split(",")[0])
        for name, kind, size, part in _parts(_parse(data))[1]:
            if name == str(m["name"]):
                body = part.get_payload(decode=True) or b""
                if b"\0" in body[:4000] or not re.match(r"text/|application/(json|xml|csv|x-yaml|ics)|message/", kind):
                    raise MailError("%s is a file (%s, %d bytes), which cannot be shown here" % (name[:120], kind, size))
                return _plain(_decoded(part)) if kind == "text/html" else _decoded(part)
        raise MailError("this mail has no attachment with this name")

    def do_mark(self, m):
        adding = {"read": ("+", "\\Seen"), "unread": ("-", "\\Seen"), "flagged": ("+", "\\Flagged"), "unflagged": ("-", "\\Flagged")}.get(str(m["as"]).lower())
        if not adding: raise MailError("as is read, unread, flagged or unflagged")
        ids = _ids(m["id"])
        self.enter(m.get("folder"), True)
        self.uid("STORE", ids, adding[0] + "FLAGS.SILENT", "(%s)" % adding[1], doing="mark")
        return "Marked."

    def do_move(self, m):
        ids, target = _ids(m["id"]), self.folder(m["to"])
        self.enter(m.get("folder"), True)
        return self.move(ids, target)

    def do_trash(self, m):
        ids, target = _ids(m["id"]), self.folder("trash")
        if self.enter(m.get("folder"), True) == target: raise MailError("this is already in the trash. delete removes it for good")
        return self.move(ids, target)

    def do_delete(self, m):
        ids = _ids(m["id"])
        self.enter(m.get("folder"), True)
        self.uid("STORE", ids, "+FLAGS.SILENT", "(\\Deleted)", doing="mark")
        return self.expunge(ids) or "Deleted for good."

    def do_folder_new(self, m):
        self._ok(self.imap().create(_quote(encode_folder(str(m["name"])))), "create the folder")
        return "Created."

    def do_folder_rename(self, m):
        self._ok(self.imap().rename(_quote(self.folder(m["name"])), _quote(encode_folder(str(m["to"])))), "rename the folder")
        return "Renamed."

    def do_folder_delete(self, m):
        name = self.folder(m["name"])
        if name.upper() == "INBOX": raise MailError("the inbox cannot be deleted")
        self._ok(self.imap().delete(_quote(name)), "delete the folder")
        return "Deleted."

    def compose(self, m, need=True):
        user = self.entry.get("user") or ""
        sender = _people(m.get("from") or (user if "@" in user else ""), "from", True)
        if len(sender) != 1: raise MailError("from is one address")
        to, cc, bcc = _people(m.get("to"), "to", need), _people(m.get("cc"), "cc"), _people(m.get("bcc"), "bcc")
        mail = email.message.EmailMessage(policy=email.policy.SMTP.clone(cte_type="7bit"))
        mail["From"] = email.utils.formataddr(sender[0])
        for name, people in (("To", to), ("Cc", cc)):
            if people: mail[name] = ", ".join(email.utils.formataddr(p) for p in people)
        mail["Subject"] = re.sub(r"\s+", " ", str(m.get("subject") or "")).strip()
        mail["Date"] = email.utils.format_datetime(self.now.astimezone(self.zone) if self.now else datetime.datetime.now().astimezone())
        mail["Message-ID"] = email.utils.make_msgid(domain=sender[0][1].rpartition("@")[2].encode("idna").decode())
        if m.get("reply_to"):
            self.enter(m.get("folder"))
            old = _parse(self.raw(_ids(m["reply_to"]).split(",")[0])[0])
            known = [x for x in re.findall(r"<[^<>\s]{1,300}>", _header(old, "References") + " " + _header(old, "Message-ID"))]
            if known:
                mail["In-Reply-To"] = known[-1]
                mail["References"] = " ".join(known[-20:])
        mail.set_content(str(m.get("text") or ""))
        return mail, sender[0][1], list(dict.fromkeys(a for _, a in to + cc + bcc))

    def do_draft(self, m):
        mail, _, _ = self.compose(m, need=False)
        self._ok(self.imap().append(_quote(self.folder("drafts")), "(\\Draft \\Seen)", imaplib.Time2Internaldate(time.time()), mail.as_bytes()), "save the draft")
        return "The draft is saved."

    def do_send(self, m):
        if len(self.servers) < 2: raise MailError("no server for sending is set. The user can add it to the address under Settings, Connectors")
        mail, sender, people = self.compose(m)
        self.close()
        line = _connect(_Smtp, *self.servers[1], self.trusted)
        try:
            user, secret = self.entry.get("user") or "", self.entry.get("secret") or ""
            names = _names(self.servers[1][0], user)
            for name in names:
                try: line.login(name, secret); break
                except (smtplib.SMTPAuthenticationError, UnicodeError):
                    if name is names[-1]: raise MailError("the server for sending did not accept the login")
            utf8 = [] if all(a.isascii() for a in [sender] + people) else ["SMTPUTF8"]
            data = mail.as_bytes(policy=email.policy.SMTPUTF8) if utf8 else mail.as_bytes()
            try: refused = line.sendmail(sender, people, data, mail_options=utf8)
            except smtplib.SMTPRecipientsRefused as e: raise MailError("nothing was sent. The server refused: %s" % ", ".join(e.recipients)[:500])
            except (smtplib.SMTPResponseException, smtplib.SMTPNotSupportedError) as e:
                raise MailError("nothing was sent. The server said: %s" % str(getattr(e, "smtp_error", b"") or e)[:300])
        finally: _close(line)
        said = "Sent." + (" But the server refused: %s" % ", ".join(refused) if refused else "")
        try:  # Many providers keep a copy by themselves. Only the others need one from here.
            time.sleep(1.5)
            sent = self.enter("sent", True)
            if not self.find([], [("HEADER Message-ID", mail["Message-ID"].strip())]):
                self._ok(self.imap().append(_quote(sent), "(\\Seen)", imaplib.Time2Internaldate(time.time()), data), "keep a copy")
        except (MailError, net.NetError, OSError, imaplib.IMAP4.error):
            said += " A copy in the folder for sent mail was not possible."
        return said
