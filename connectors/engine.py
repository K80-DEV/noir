"""The engine behind NOIR's connectors.

Each service is described by one JSON file in this folder: how to sign in, every action it offers and
what kind of action that is. This module turns an action and its arguments into a request, checks what
the user allows, and turns the answer into text. It never opens a connection or reads a secret by
itself: noir.py hands both in. The Android app has the same engine in Kotlin and reads the same files;
tests/connector_calls.json holds calls that both must turn into the same requests.
"""
import base64, datetime, hashlib, json, os, re, threading, uuid
import urllib.parse as up
import xml.etree.ElementTree as ET

KINDS = ("r", "w", "s", "d", "x")
KIND_NAMES = {"r": "Read", "w": "Change", "s": "Send to others", "d": "Delete, stop or restart", "x": "Access and secrets"}
DEFAULT_KINDS = {"r": "allow", "w": "ask", "s": "ask", "d": "ask", "x": "off"}
MODES = ("allow", "ask", "off")
AREA_MODES = ("ask", "read", "off")
ANSWER_CHARS = 30000
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE")
LONG_TEXT = ("text", "content", "body", "message", "markdown", "description", "status", "comment")
MISSING = object()


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


_VERB = {"GET": "r", "HEAD": "r", "DELETE": "d"}


class ConnectorError(Exception):
    """The message is for the model and holds no secret."""


# ---------------------------------------------------------------- catalogue ----
class Catalogue:
    def __init__(self, folder):
        self.folder = folder
        with open(os.path.join(folder, "index.json"), encoding="utf-8") as f:
            self.index = json.load(f)
        self.services = {s["id"]: s for s in self.index["services"]}
        self.common = [(k, re.compile(r, re.S)) for k, r in self.index["common"]]
        self._loaded, self._lock = {}, threading.Lock()

    def service(self, sid):
        with self._lock:
            if sid not in self._loaded:
                if sid not in self.services:
                    raise ConnectorError("Error: there is no connector %r." % sid)
                with open(os.path.join(self.folder, sid + ".json"), encoding="utf-8") as f:
                    self._loaded[sid] = Service(json.load(f), self)
            return self._loaded[sid]


class Op:
    __slots__ = ("kind", "name", "area", "method", "path", "query", "body", "text", "spec", "_match")

    def __init__(self, kind, name, area, method, path, query=(), body=None, text="", spec=None):
        self.kind, self.name, self.area, self.method, self.path = kind, name, area, method, path
        self.query, self.body, self.text, self.spec, self._match = query, body, text, spec, None

    def signature(self):
        if self.spec:
            return "%s(%s)" % (self.name, ", ".join(a for a in self.spec.get("args", "").split(",") if a))
        return " ".join([self.name, self.method, self.path] + (["?" + ",".join(self.query)] if self.query else [])
                        + (["+" + ",".join(self.body)] if self.body else []))

    def matcher(self):
        if self._match is None:
            path = self.path.split("?")[0]
            pattern, names, literal = "", [], 0
            for part in re.split(r"(/?\{[^{}]*\})", path.rstrip("/") or "/"):
                m = re.fullmatch(r"(/?)\{([^{}|:]*)(?:[:|][^{}]*)?\}", part)
                if not m:
                    pattern += re.escape(part.lower()); literal += len(part); continue
                name = m.group(2)
                optional, star = name.endswith("?"), name.endswith("*")
                names.append(name.rstrip("?*"))
                piece = "%s(%s)" % (m.group(1), ".+" if star else "[^/]+")
                pattern += "(?:%s)?" % piece if optional else piece
            self._match = (re.compile(pattern, re.S | re.I), names, literal)
        return self._match


class Service:
    def __init__(self, data, catalogue):
        self.data, self.id, self.title = data, data["id"], data["title"]
        self.rules = [catalogue.common[0]] + [(k, re.compile(r, re.S)) for k, r in data.get("rules", [])] + catalogue.common
        self.ops = {}
        for c in data.get("custom", []):
            self.ops[c["n"]] = Op(c["k"], c["n"], c["a"], c["m"], c["p"], spec=c)
        for area, lines in data.get("ops", {}).items():
            for line in lines:
                parts = line.split(" ")
                q = next((p[1:].split(",") for p in parts[4:] if p[0] == "?"), ())
                b = next((p[1:].split(",") for p in parts[4:] if p[0] == "+"), None)
                self.ops[parts[1]] = Op(parts[0], parts[1], area, parts[2], parts[3], q, b)
        self.main = data.get("main", {})
        self._loose = self._starts = None

    def near(self, method, path):
        """The actions whose address can match, by its first part."""
        if self._starts is None:
            self._starts = {}
            for o in self.ops.values():
                first = re.match(r"(?:[a-z]+:)?/?[^/?]*", o.path).group().lower().rstrip("/")
                self._starts.setdefault((o.method, "" if "{" in first else first), []).append(o)
        first = re.match(r"(?:[a-z]+:)?/?[^/]*", path).group().lower().rstrip("/")
        return self._starts.get((method, first), []) + (self._starts.get((method, ""), []) if first else [])

    def op(self, name):
        name = str(name or "").strip()
        if name in self.ops:
            return self.ops[name]
        if self._loose is None:
            self._loose = {}
            for n in self.ops:
                self._loose.setdefault(re.sub(r"[^a-z0-9]", "", n.lower()), []).append(n)
        hit = self._loose.get(re.sub(r"[^a-z0-9]", "", name.lower()), [])
        return self.ops[hit[0]] if len(hit) == 1 else None

    def classify(self, method, path, name=""):
        text = "%s %s %s" % (method.lower(), path.lower(), name.lower())
        for k, r in self.rules:
            if r.search(text):
                return "r" if method.upper() == "GET" and k in "wsd" and not self.data.get("gets") else k
        return "x"

    def find(self, words, limit=40):
        want = [w for w in re.split(r"[\s,]+", str(words or "").lower()) if w]
        if not want:
            areas = {}
            for o in self.ops.values():
                areas[o.area] = areas.get(o.area, 0) + 1
            return "Areas of %s: %s. Search with words, such as find with {\"words\":\"%s\"}." % (
                self.title, "; ".join("%s (%d)" % a for a in sorted(areas.items())), next(iter(areas), "list").split(" ")[0].lower())
        rows = []
        for o in self.ops.values():
            name, about = o.name.lower(), (self.main.get(o.name) or (o.spec or {}).get("d") or "").lower()
            text = " ".join((name, o.path.lower(), o.area.lower(), about))
            hits = sum(w in text or w.rstrip("s") in text for w in want)
            if hits:
                rows.append((-hits, -sum(w in name for w in want), o.name not in self.main and not o.spec, len(o.path), o.name, o))
        rows.sort(key=lambda r: r[:5])
        if not rows:
            return "No action of %s matches %r. Try other words, or find without words for the areas." % (self.title, " ".join(want))
        best = rows[0][0]
        rows = [r[5] for r in rows if r[0] == best]
        lines = []
        for o in rows[:limit]:
            about = self.main.get(o.name) or (o.spec or {}).get("d")
            sig = o.signature()
            lines.append("%s [%s, %s]%s" % (sig if len(sig) < 700 else sig[:700] + "…", KIND_NAMES[o.kind].lower(), o.area, " – " + about if about else ""))
        more = "\n… %d more. Use more words." % (len(rows) - limit) if len(rows) > limit else ""
        return "\n".join(lines) + more


# ---------------------------------------------------------------- arguments ----
def arguments(raw):
    """The model sends args as an object or as its text."""
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raise ConnectorError("Error: args is not valid JSON. Send an object such as {\"name\":\"value\"}.")
    if not isinstance(raw, dict):
        raise ConnectorError("Error: args must be an object such as {\"name\":\"value\"}.")
    return {str(k): v for k, v in raw.items() if v is not None}


class Call:
    """One action with its arguments, ready to be allowed or refused."""
    def __init__(self, service, op, args, kind, area, action, method=None, path=None, query=None, body=MISSING):
        self.service, self.op, self.args, self.kind, self.area, self.action = service, op, args, kind, area, action
        self.method, self.path, self.query, self.body = method, path, query, body

    def preview(self):
        shown = json.dumps(self.args, ensure_ascii=False, indent=1) if self.args else ""
        about = self.service.main.get(self.action) or ((self.op.spec or {}).get("d") if self.op else "") or ""
        what = "%s %s" % (self.method, self.path) if self.op is None or self.action == "request" else self.action
        return "%s: %s\n%s%s" % (self.service.title, what, about + "\n" if about else "", shown)


def _split_names(names):
    out = {}
    for n in names or ():
        n = n.strip()
        if n:
            out[n.rstrip("!")] = n.endswith("!")
    return out


def _path_names(path):
    return [(m.rstrip("?*"), m.endswith("?")) for m in re.findall(r"\{([^{}@|:]+)(?:[:|][^{}]*)?\}", path)]


def _check_path(path):
    """A path that the model wrote. Returns its decoded parts; refuses everything that could hide where it leads."""
    if not path.startswith("/") or "//" in path or "\\" in path or any(c in path for c in "?#") or re.search(r"[\x00-\x20\x7f]", path):
        raise ConnectorError("Error: path must start with / and hold no query, empty part or space. Put the query into query.")
    parts = [up.unquote(p) for p in path.split("/")[1:]]
    if any(p in (".", "..") or re.search(r"[\x00-\x1f\x7f]", p) or "%" in p and re.search(r"%[0-9a-fA-F]{2}", p) for p in parts):
        raise ConnectorError("Error: this path is not allowed.")
    return parts


_STRICT = {k: i for i, k in enumerate(("r", "w", "s", "d", "x"))}


def _by(op, args):
    """The kind of an action that depends on what is sent, such as a method name or a GraphQL text."""
    spec = op.spec or {}
    if not spec.get("by"):
        return op.kind
    def value(m):
        v = args.get(m.group(1))
        if v is None: return ""
        if isinstance(v, str) and v.lstrip()[:1] in "{[":
            try: v = json.loads(v)
            except ValueError: pass
        return v if isinstance(v, str) else compact(v)
    text = " ".join(re.sub(r"\{(\w+)\}", value, t) for t in spec["by"]).lower()
    for k, r in spec["byrules"]:
        if re.search(r, text, re.S):
            return k
    return op.kind


def resolve(service, action, args, text=None):
    """Turns what the model asked for into a Call, or says what is wrong."""
    action = str(action or "").strip()
    if action == "request":
        return _request(service, args, text)
    op = service.op(action)
    if op is None:
        close = service.find(re.sub(r"[^A-Za-z0-9]+", " ", action), 8)
        raise ConnectorError("Error: %s has no action %r. %s" % (service.title, action, close))
    args = dict(args)
    spec = op.spec
    if spec:
        names = _split_names(spec.get("args", "").split(","))
    else:
        names = {n: not optional for n, optional in _path_names(op.path)}
        names.update({k: v for k, v in _split_names(op.query).items() if k != "*"})
        names.update({k: v for k, v in _split_names(op.body).items() if k != "*" and not (k in names and names[k])})
    free = not spec and ("*" in op.query or bool(op.body and "*" in op.body))
    if text not in (None, ""):
        target = next((n for n in LONG_TEXT if n in names), "text" if free else None)
        if target is None:
            raise ConnectorError("Error: %s takes no text. It is %s" % (op.name, op.signature()))
        args.setdefault(target, str(text))
    if not free:
        many = [re.compile(re.escape(n).replace(r"\[n\]", r"\d+")) for n in names if "[n]" in n]
        wrong = [a for a in args if a not in names and not any(m.fullmatch(a) for m in many)]
        if wrong:
            raise ConnectorError("Error: %s does not know %s. It is %s" % (op.name, ", ".join(wrong), op.signature()))
    missing = [n for n, needed in names.items() if needed and args.get(n) in (None, "")]
    if service.data.get("objects"):
        args = {k: _object(v) for k, v in args.items()}
    if missing:
        raise ConnectorError("Error: %s needs %s. It is %s" % (op.name, ", ".join(missing), op.signature()))
    return Call(service, op, args, _by(op, args), op.area, op.name)


def _object(value):
    """An object that the model sent as its text."""
    if isinstance(value, str) and value.strip()[:1] == "{":
        try: return json.loads(value)
        except ValueError: pass
    return value


def _request(service, args, text):
    if service.data.get("mail"):
        raise ConnectorError("Error: %s has no addresses to call. Use its actions." % service.title)
    unknown = set(args) - {"method", "path", "query", "body"}
    if unknown:
        raise ConnectorError("Error: request takes method, path, query and body.")
    method = str(args.get("method") or "GET").upper()
    if method not in METHODS:
        raise ConnectorError("Error: method must be one of %s." % ", ".join(METHODS))
    path = str(args.get("path") or "")
    if "?" in path and not args.get("query"):
        path, _, q = path.partition("?")
        args = dict(args, query=dict(up.parse_qsl(q, keep_blank_values=True)))
    host, _, rest = path.partition(":") if re.match(r"[a-z]+:/", path) else ("", "", path)
    if host and host not in service.data.get("hosts", {}):
        raise ConnectorError("Error: path must start with /.")
    if service.data.get("hosts") and not host:
        raise ConnectorError("Error: begin path with one of %s, such as %s:/…" % (", ".join(service.data["hosts"]), next(iter(service.data["hosts"]))))
    parts = _check_path(rest)
    body = args.get("body", MISSING)
    if isinstance(body, str) and body.strip()[:1] in ("{", "["):
        try: body = json.loads(body)
        except ValueError: raise ConnectorError("Error: body is not valid JSON.")
    if body is MISSING and text not in (None, ""):
        body = str(text)
    query = arguments(args.get("query"))
    for box in (query, body if isinstance(body, dict) else {}):
        if any(k.lower() in ("_method", "_httpmethod", "x-http-method-override") for k in box):
            raise ConnectorError("Error: the method cannot be replaced by a field.")
    # Which known action is this? The one with the most fixed text wins; among equals the strictest.
    plain = (host + ":" if host else "") + "/" + "/".join(p.replace("/", "\x01") for p in parts)
    plain = plain.rstrip("/") or "/"
    found, best = [], -1
    for o in service.near(method, plain):
        rx, names, literal = o.matcher()
        m = rx.fullmatch(plain)
        if m and literal >= best:
            if literal > best:
                found, best = [], literal
            found.append((o, dict(zip(names, (g.replace("\x01", "/") if g else None for g in m.groups())))))
    loose = "/" + "/".join(parts)
    kind, area = None, "Other"
    for o, captured in found:
        given = {**(body if isinstance(body, dict) else {}), **{n: v for n, v in captured.items() if v is not None}}
        k = _by(o, given)
        if o.spec and o.spec.get("by") and not all(n in given for t in o.spec["by"] for n in re.findall(r"\{(\w+)\}", t)):
            k = "x"  # What decides is not to be seen here.
        if kind is None or _STRICT[k] > _STRICT[kind]:
            kind, area = k, o.area
    if kind is None:
        kind = service.classify(method, loose)
        if service.data.get("strict") and kind == "r":
            kind = "d"
        if method not in ("GET", "HEAD") and kind == "r":
            kind = "w"
    op = found[0][0] if found else None
    clean = (host + ":" if host else "") + "/" + "/".join(up.quote(p, safe="") for p in parts)
    return Call(service, op, {k: v for k, v in (("query", query), ("body", body)) if v not in (MISSING, {}, None)},
                kind, area, "request", method, clean, query, body)


# -------------------------------------------------------------- permissions ----
def permissions(raw):
    """Cleans what was saved. Whatever is missing or strange gets the careful default."""
    raw = raw if isinstance(raw, dict) else {}
    kinds = raw.get("kinds") if isinstance(raw.get("kinds"), dict) else {}
    areas = raw.get("areas") if isinstance(raw.get("areas"), dict) else {}
    return {"kinds": {k: kinds[k] if kinds.get(k) in MODES else DEFAULT_KINDS[k] for k in KINDS},
            "areas": {str(a)[:80]: m for a, m in areas.items() if m in AREA_MODES}}


def allowed(perms, kind, area):
    """allow, ask or off. The stricter of the two settings counts."""
    base, own = perms["kinds"][kind], perms["areas"].get(area)
    if base == "off" or own == "off" or own == "read" and kind != "r":
        return "off"
    return "ask" if own == "ask" else base


def refusal(call):
    return ("Error: the user does not allow this for %s (%s, area %s). It was not done. They can change it under Settings, Connectors, %s."
            % (call.service.title, KIND_NAMES[call.kind].lower(), call.area, call.service.title))


# ----------------------------------------------------------------- templates ----
_EXPR = re.compile(r"\{(@?[A-Za-z_][\w.\-]*)([*?]?)(?::(\w+))?(?:\|(\{\}|\[\]|[^{}]*))?\}")


def _when(value):
    text = str(value).strip()
    if re.fullmatch(r"\d{4}-\d\d-\d\d", text):
        return datetime.date.fromisoformat(text)
    try:
        t = datetime.datetime.fromisoformat(text.replace("Z", "+00:00").replace("z", "+00:00"))
    except ValueError:
        raise ConnectorError("Error: %r is not a time. Use 2026-05-01T09:00:00+02:00 or 2026-05-01." % text[:40])
    return t


def _icsutc(value, zone):
    t = _when(value)
    if not isinstance(t, datetime.datetime):
        t = datetime.datetime(t.year, t.month, t.day)
    if t.tzinfo is None:
        t = t.replace(tzinfo=zone)
    return t.astimezone(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _people(value, key):
    items = value if isinstance(value, list) else str(value).split(",")
    items = [str(i).strip() for i in items if str(i).strip()]
    for i in items:
        if not re.fullmatch(r"[^\s<>\r\n,;]+@[^\s<>\r\n,;]+", i):
            raise ConnectorError("Error: %r is not an e-mail address." % i[:80])
    return [{key: i} if key == "email" else {"emailAddress": {"address": i}} for i in items]


def _json_value(value):
    if not isinstance(value, str):
        return value
    try:
        return json.loads(value)
    except ValueError:
        raise ConnectorError("Error: values must be valid JSON.")


def _transform(how, value, ctx):
    if how == "json": return _json_value(value)
    if how == "account":
        v = _json_value(value) if value is not None else {}
        if not isinstance(v, dict): raise ConnectorError("Error: values must be an object.")
        return {"accountId": ctx.get("account"), **v}
    if how == "list":
        if isinstance(value, list): return [str(v) for v in value]
        if str(value).strip().startswith("["): return [str(v) for v in _json_value(value)]
        return [v.strip() for v in str(value).split(",") if v.strip()]
    if how == "int":
        try: return int(str(value).strip())
        except ValueError: raise ConnectorError("Error: %r is not a whole number." % str(value)[:40])
    if how == "bool": return value if isinstance(value, bool) else str(value).strip().lower() in ("true", "1", "yes", "on")
    if how == "unseen": return "$seen" if _transform("bool", value, ctx) else MISSING
    if how == "jmail": return _people(value, "email")
    if how == "msmail": return _people(value, "microsoft")
    text = value if isinstance(value, str) else compact(value)
    if how == "b64": return base64.b64encode(text.encode()).decode()
    if how == "b64url": return base64.urlsafe_b64encode(text.encode()).decode()
    if how == "quote": return text.replace("'", "''")
    if how == "squote": return text.replace("\\", "\\\\").replace("'", "\\'")
    if how == "noquote": return text.replace("\\", " ").replace('"', "'")
    if how == "xml": return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
    if how == "icstext": return text.replace("\\", "\\\\").replace("\r", "").replace("\n", "\\n").replace(",", "\\,").replace(";", "\\;")
    if how == "icsutc": return _icsutc(text, ctx["zone"])
    if how == "ics":
        t = _when(text)
        return ":" + _icsutc(text, ctx["zone"]) if isinstance(t, datetime.datetime) else ";VALUE=DATE:" + t.strftime("%Y%m%d")
    raise ConnectorError("Error: unknown transform %s." % how)


def _mail(ctx):
    a = ctx["args"]
    def line(v): return re.sub(r"[\r\n]+", " ", str(v)).strip()
    def word(v):
        v = line(v)
        return v if v.isascii() else "=?UTF-8?B?%s?=" % base64.b64encode(v.encode()).decode()
    rows = []
    for name in ("to", "cc", "bcc"):
        if a.get(name):
            rows.append("%s: %s" % (name.capitalize(), ", ".join(p["email"] for p in _people(a[name], "email"))))
    rows.append("Subject: " + word(a.get("subject", "")))
    if a.get("in_reply_to"):
        rows += ["In-Reply-To: " + line(a["in_reply_to"]), "References: " + line(a["in_reply_to"])]
    rows += ["MIME-Version: 1.0", 'Content-Type: text/plain; charset="UTF-8"', "Content-Transfer-Encoding: base64", ""]
    body = base64.b64encode(str(a.get("text", "")).encode()).decode()
    return "\r\n".join(rows + [body[i:i + 76] for i in range(0, len(body), 76)]) + "\r\n"


def _lookup(name, ctx):
    if name.startswith("@"):
        if name == "@mail": return _mail(ctx)
        if name == "@now": return ctx["now"].astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if name in ("@today", "@tomorrow"):
            day = ctx["now"].astimezone(ctx["zone"]).date() + datetime.timedelta(days=name == "@tomorrow")
            return datetime.datetime(day.year, day.month, day.day, tzinfo=ctx["zone"]).astimezone(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if name == "@subtoken": return hashlib.md5((ctx["secret"] + ctx["@salt"]).encode()).hexdigest()
        return ctx.get(name)
    v = ctx["args"].get(name)
    return v if v is not None else ctx.get(name)


def fill(t, ctx):
    """Puts the arguments into a template. What stays empty is left out."""
    if isinstance(t, str):
        whole = _EXPR.fullmatch(t)
        if whole:
            return _value(whole, ctx)
        lost = False
        def part(m):
            nonlocal lost
            v = _value(m, ctx)
            if v is MISSING:
                lost = True
                return ""
            return v if isinstance(v, str) else ("true" if v is True else "false" if v is False else compact(v))
        out = _EXPR.sub(part, t)
        return MISSING if lost else out
    if isinstance(t, list):
        out = [v for v in (fill(x, ctx) for x in t) if v is not MISSING]
        return MISSING if t and not out else out
    if isinstance(t, dict):
        if set(t) == {"="}:
            return t["="]
        out = {}
        for k, v in t.items():
            v = fill(v, ctx)
            if v is MISSING:
                continue
            if k == "*":
                if not isinstance(v, dict): raise ConnectorError("Error: values must be an object.")
                out.update({n: x for n, x in v.items() if n not in t})
            else:
                k = fill(k, ctx) if "{" in k else k
                if k is not MISSING: out[k] = v
        return MISSING if t and not out else out
    return t


def _value(m, ctx):
    name, how, default = m.group(1), m.group(3), m.group(4)
    v = _lookup(name, ctx)
    if v is None or v == "" and default is not None:
        if how == "account" and v is None: return _transform(how, None, ctx)
        if default is None: return MISSING
        v = json.loads(default) if default in ("{}", "[]") else default
        if default == "": return ""
    return _transform(how, v, ctx) if how else v


def _path(template, ctx):
    """Only the arguments are encoded, so that they can never become another path."""
    origin = template.startswith("origin:")
    def part(m):
        slash, whole = m.group(1), m.group(2)
        e = _EXPR.fullmatch(whole)
        name, mark = e.group(1), e.group(2)
        v = _value(e, ctx)
        if v is MISSING:
            if mark == "?": return ""
            if mark == "*": return slash
            raise ConnectorError("Error: %s is missing." % name)
        v = v if isinstance(v, str) else compact(v)
        if name.startswith("@base"): return slash + v
        if mark == "*":
            parts = [p for p in (up.unquote(v) if origin else v).split("/") if p]
            tail = "/" if v.endswith("/") and parts and m.end() == len(template) else ""
            if any(p in (".", "..") for p in parts): raise ConnectorError("Error: this path is not allowed.")
            return slash + "/".join(up.quote(p, safe="") for p in parts) + tail
        if v in ("", ".", ".."): raise ConnectorError("Error: %s is not allowed here." % (name if v else name + " is empty and"))
        return slash + up.quote(v, safe="@!$'()*+,;=:" if name == "words" else "")
    return re.sub(r"(/?)(\{[^{}]*(?:\{\})?[^{}]*\})", part, template)


# ------------------------------------------------------------------- answers ----
def pointer(data, path):
    if path in (None, ""): return data
    for p in path.split("/")[1:]:
        if isinstance(data, dict): data = data.get(p)
        elif isinstance(data, list):
            try: data = data[int(p)]
            except (ValueError, IndexError): return None
        else: return None
    return data


def _prune(v, drop):
    if isinstance(v, dict):
        return {k: _prune(x, drop) for k, x in v.items() if x is not None and not (drop and drop.search(k))}
    if isinstance(v, list): return [_prune(x, drop) for x in v]
    return v


def _keep(v, names):
    if isinstance(v, dict):
        out = {}
        for k, x in v.items():
            if k.lower() in names: out[k] = x
            elif isinstance(x, (dict, list)):
                inner = _keep(x, names)
                if inner not in (None, {}, []): out[k] = inner
        return out
    if isinstance(v, list):
        return [y for y in (_keep(x, names) for x in v if isinstance(x, (dict, list))) if y not in (None, {}, [])]
    return None


def _pick_fields(v, paths):
    """Exactly these keys, such as name or owner.name."""
    if isinstance(v, list): return [_pick_fields(x, paths) for x in v]
    if not isinstance(v, dict): return v
    out = {}
    for p in paths:
        x = pointer(v, "/" + p.replace(".", "/"))
        if x is not None: out[p] = x
    return out


def _plain(page):
    """The text of an HTML mail."""
    t = re.sub(r"<(script|style|head)\b.*?</\1\s*>|<!--.*?-->", " ", page, flags=re.S | re.I)
    t = re.sub(r"<(br|/p|/div|/tr|/li|/h[1-6])\b[^>]*>", "\n", t, flags=re.I)
    t = re.sub(r"<[^>]*>", "", t)
    for a, b in (("&nbsp;", " "), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'"), ("&amp;", "&")): t = t.replace(a, b)
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t]+", " ", t)).strip()


def _gmail(m):
    """One Gmail message without its wrapping."""
    payload = m.get("payload") or {}
    head = {str(h.get("name", "")).lower(): h.get("value") for h in payload.get("headers") or []}
    out = {"id": m.get("id"), "thread_id": m.get("threadId")}
    for k in ("date", "from", "to", "cc", "subject", "message-id"):
        if head.get(k): out[k] = head[k]
    out["labels"] = m.get("labelIds")
    texts, files = {}, []
    def walk(p):
        body = p.get("body") or {}
        if p.get("filename"): files.append({"name": p["filename"], "id": body.get("attachmentId"), "size": body.get("size")})
        elif body.get("data") and p.get("mimeType") in ("text/plain", "text/html"):
            data = body["data"] + "=" * (-len(body["data"]) % 4)
            texts.setdefault(p["mimeType"], base64.urlsafe_b64decode(data).decode("utf-8", "replace"))
        for q in p.get("parts") or []: walk(q)
    walk(payload)
    if texts: out["text"] = texts["text/plain"] if texts.get("text/plain", "").strip() else _plain(texts.get("text/html", ""))
    elif m.get("snippet"): out["preview"] = m["snippet"]
    if files: out["attachments"] = files
    return out


def _cut(text, tail=False):
    if len(text) <= ANSWER_CHARS: return text
    if tail: return "[%d characters before this were left out]\n" % (len(text) - ANSWER_CHARS) + text[-ANSWER_CHARS:]
    return text[:ANSWER_CHARS] + "\n[Cut after %d of %d characters. Name fields, filter or ask for a smaller page.]" % (ANSWER_CHARS, len(text))


def _xml(body):
    head = body[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in body.lower():
        raise ConnectorError("Error: the answer is not a plain DAV answer.")
    try: return ET.fromstring(body)
    except ET.ParseError: raise ConnectorError("Error: the service answered with broken XML.")


def _dav(body):
    rows = []
    for r in _xml(body).iter("{DAV:}response"):
        row = {"href": (r.findtext("{DAV:}href") or "").strip()}
        for stat in r.iter("{DAV:}propstat"):
            if " 200 " not in (stat.findtext("{DAV:}status") or " 200 ") + " ": continue
            for p in stat.findall("{DAV:}prop/*"):
                name = p.tag.split("}")[-1]
                if name == "resourcetype": value = [c.tag.split("}")[-1] for c in p]
                elif name == "supported-calendar-component-set": value = [c.get("name") for c in p]
                else: value = (p.text or "").strip()
                if value: row[{"getcontentlength": "size", "getlastmodified": "changed", "getcontenttype": "type", "resourcetype": "is"}.get(name, name)] = value
        rows.append(row)
    return rows


def _docker(body):
    out, i = [], 0
    while i + 8 <= len(body) and body[i] in (0, 1, 2) and body[i + 1:i + 4] == b"\0\0\0":
        n = int.from_bytes(body[i + 4:i + 8], "big"); out.append(body[i + 8:i + 8 + n]); i += 8 + n
    return (b"".join(out) if out else body).decode("utf-8", "replace")


def _ics(text, ctx):
    a = ctx["args"]
    start = _when(a["from"]) if a.get("from") else ctx["now"].astimezone(ctx["zone"]).date()
    if isinstance(start, datetime.datetime): start = start.date()
    end = start + datetime.timedelta(days=max(1, min(3660, _transform("int", a.get("days") or 30, ctx))))
    words, rows = str(a.get("words") or "").lower(), []
    for block in re.findall(r"BEGIN:VEVENT\r?\n(.*?)END:VEVENT", re.sub(r"\r?\n[ \t]", "", text), re.S):
        f = {}
        for line in block.splitlines():
            k, _, v = line.partition(":")
            f.setdefault(k.split(";")[0].upper(), v.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").strip())
        day = f.get("DTSTART", "")[:8]
        repeats = f.get("RRULE", "")
        until = (re.search(r"UNTIL=(\d{8})", repeats) or [None, "99999999"])[1] if repeats else (f.get("DTEND") or day)[:8]
        if not day or day >= end.strftime("%Y%m%d") or until < start.strftime("%Y%m%d"): continue
        if words and words not in " ".join(f.values()).lower(): continue
        rows.append((day if not repeats else "0", {k: v for k, v in (("title", f.get("SUMMARY")), ("start", f.get("DTSTART")), ("end", f.get("DTEND")), ("repeats", repeats), ("not_on", f.get("EXDATE")), ("place", f.get("LOCATION")), ("text", f.get("DESCRIPTION", "")[:500])) if v}))
    rows.sort(key=lambda r: (r[0], r[1].get("start", "")))
    return [r[1] for r in rows]


# ------------------------------------------------------------------ requests ----
class Runner:
    """Runs calls of one connection.

    entry: {"address", "user", "secret"}; for Google and Microsoft secret is the current token.
    send(method, url, headers, body) -> (status, [(header, value)], bytes); it decides which hosts are fine.
    socket(url, token, message) -> answer, for Home Assistant. mail(message) -> answer, for IMAP and SMTP. session is a dict that lives as long as the connection.
    """
    def __init__(self, service, entry, send, session=None, socket=None, zone=None, now=None, new_id=None, mail=None):
        self.service, self.entry, self.send = service, entry, send
        self.session = session if session is not None else {}
        self.socket, self.mail = socket, mail
        self.zone = zone or datetime.datetime.now().astimezone().tzinfo
        self.now = now or datetime.datetime.now(datetime.timezone.utc)
        self.new_id = new_id or (lambda: str(uuid.uuid4()))
        self.secrets = [s for s in (entry.get("secret") or "",) if len(s) >= 6]

    # -- context and addresses
    def _ctx(self, args, extra=None):
        d, e = self.service.data, self.entry
        user, secret = e.get("user") or "", e.get("secret") or ""
        ctx = {"args": args, "zone": self.zone, "now": self.now, "@uuid": self.new_id(), "@salt": self.new_id()[:8],
               "user": user or None, "secret": secret or None, "session": self.session.get("token"), "@base": self._base(raw=True)}
        if user or secret:
            pair = d["basicof"].replace("{secret}", secret) if d.get("basicof") else "%s:%s" % (user, secret)
            ctx["basic"] = base64.b64encode(pair.encode()).decode()
        ctx.update(extra or {})
        return ctx

    def _base(self, raw=False):
        d, address = self.service.data, (self.entry.get("address") or "").rstrip("/")
        base = d.get("base", "")
        if "{secret}" in base:
            secret = self.entry.get("secret") or ""
            if secret.startswith("webcal://"): secret = "https" + secret[6:]
            base = secret if base == "{secret}" else base.replace("{secret}", up.quote(secret, safe=":"))
        return base if base.startswith("http") else address + ("" if raw else base)

    def _url(self, path, query):
        host = re.match(r"([a-z]+):(/.*)", path, re.S)
        if host and host.group(1) == "origin":
            parts = up.urlsplit(self._base(raw=True))
            url = "%s://%s%s" % (parts.scheme, parts.netloc, host.group(2))
        elif host: url = self.service.data["hosts"][host.group(1)] + host.group(2)
        else: url = self._base() + path
        if query: url += ("&" if "?" in url else "?") + up.urlencode(query)
        return url

    def _query(self, items):
        out = []
        for k, v in items:
            if isinstance(v, bool): v = "true" if v else "false"
            if isinstance(v, list) and (k.endswith("[]") or k in ("metadataHeaders", "labelIds", "ranges", "fields[]")): out += [(k, str(x)) for x in v]
            elif isinstance(v, list): out.append((k, ",".join(x if isinstance(x, str) else compact(x) for x in v)))
            elif isinstance(v, dict): out.append((k, compact(v)))
            else: out.append((k, str(v)))
        return out

    def _encode(self, body, form):
        if isinstance(body, str): return body.encode(), "text/plain; charset=utf-8"
        if form: return up.urlencode(self._query(body.items())).encode(), "application/x-www-form-urlencoded"
        return compact(body).encode(), "application/json"

    def _auth(self, ctx):
        """Headers and query that prove who we are."""
        auth = self.service.data.get("auth") or {}
        if auth.get("custom"):
            user, secret = (self.entry.get("user") or "").strip(), self.entry.get("secret") or ""
            if not secret and not user: return {}, []
            if user.startswith("?"): return {}, [(user[1:], secret)]
            if user.endswith(":"): return {user[:-1]: secret}, []
            return {"Authorization": "Basic " + ctx["basic"] if user else "Bearer " + secret}, []
        headers = {k: v for k, v in ((k, fill(v, ctx)) for k, v in auth.get("headers", {}).items()) if v is not MISSING}
        query = [(k, v) for k, v in ((k, fill(v, ctx)) for k, v in auth.get("query", {}).items()) if v is not MISSING]
        return headers, query

    # -- one request
    def _exchange(self, method, path, query, body, headers=None, form=False, type=None, sign=True):
        def once():
            ctx = self._ctx({})
            head, extra = self._auth(ctx) if sign else ({}, [])
            head = {"Accept": "application/json, */*;q=0.5", **head}
            data = None
            if body is not MISSING and body is not None:
                data, kind = self._encode(body, form)
                head["Content-Type"] = type or kind
            elif method in ("POST", "PUT", "PATCH"): data = b""
            head.update(headers or {})
            if any(re.search(r"[\r\n\0]", str(v)) for v in head.values()): raise ConnectorError("Error: a header holds a line break.")
            return self.send(method, self._url(path, self._query(query or []) + extra), head, data)
        login = self.service.data.get("login") if sign else None
        fresh = bool(login) and not self.session.get("token")
        if fresh: self._login(login)
        reply = once()
        if login and not fresh and reply[0] in (401, 403, 409):
            self.session.pop("token", None)
            self._login(login)
            reply = once()
        return reply

    def _login(self, login):
        ctx = self._ctx({"_": ""})
        take = login["take"]
        query = fill(login.get("q", {}), ctx) if login.get("q") else {}
        body = fill(login["form" if "form" in login else "b"], ctx) if "form" in login or "b" in login else MISSING
        headers = {}
        if take.startswith("header:") and ctx.get("basic"): headers["Authorization"] = "Basic " + ctx["basic"]
        status, head, data = self._exchange(login["m"], login["p"], query.items(), body, headers, form="form" in login, sign=False)
        token = None
        if status < 400 or status in login.get("ok", []):
            if take == "cookie": token = "; ".join(v.split(";")[0] for k, v in head if k.lower() == "set-cookie") or None
            elif take.startswith("header:"): token = next((v for k, v in head if k.lower() == take[7:].lower()), None)
            else:
                try: token = pointer(json.loads(data), take)
                except ValueError: token = None
        if take.startswith("header:") and status < 400 and token is None: token = "-"
        if not token:
            raise ConnectorError("Error: %s did not accept the login (HTTP %d). The user can check it under Settings, Connectors." % (self.service.title, status))
        self.session["token"] = str(token)
        if len(self.session["token"]) >= 8: self.secrets.append(self.session["token"])

    def _refused(self, status, head, data):
        name = self.service.title
        text = data[:200000].decode("utf-8", "replace").strip()
        if text[:1] == "<": text = ""
        try:
            j = json.loads(text)
            for p in ("/error/message", "/message", "/error_description", "/error", "/errors", "/detail", "/errorMessage", "/errorMessages", "/title"):
                v = pointer(j, p)
                if v: text = v if isinstance(v, str) else compact(v); break
        except ValueError: pass
        text = self.hide(re.sub(r"\s+", " ", text))[:800]
        hint = ""
        if status == 401: hint = " The key or login is wrong or has expired. The user can enter it again under Settings, Connectors."
        elif status == 403 and self.service.data.get("oauth"): hint = " If the connection was made for reading only, the user has to connect it again under Settings, Connectors, to allow changes."
        elif status == 403: hint = " The key may not do this. The user can give it more rights at the service."
        elif 300 <= status < 400:
            hint = " The service sends requests elsewhere (%s). The address in the settings may need https or another path." % self.hide(next((v for k, v in head if k.lower() == "location"), "?"))[:200]
        return ConnectorError("Error: %s answered HTTP %d%s.%s" % (name, status, ": " + text if text else "", hint))

    def _own_error(self, data):
        """Some services answer 200 even when they refuse."""
        rule = self.service.data.get("error")
        if not rule or not isinstance(data, dict): return
        bad = None
        if "ok" in rule and pointer(data, rule["ok"]) is False or "eq" in rule and pointer(data, rule["eq"][0]) not in (None, rule["eq"][1]) \
                or "one" in rule and pointer(data, rule["one"]) or "list" in rule and pointer(data, rule["list"]):
            bad = pointer(data, rule.get("message") or rule.get("list") or rule.get("one") or "")
        if bad is not None:
            raise ConnectorError("Error: %s refused this: %s" % (self.service.title, self.hide(bad if isinstance(bad, str) else compact(bad))[:800]))

    def hide(self, text):
        for s in self.secrets:
            for form in {s, up.quote(s, safe=""), base64.b64encode(s.encode()).decode()}: text = text.replace(form, "•••")
        return text

    # -- one action
    def run(self, call, fields=None):
        spec = (call.op.spec if call.op and call.action != "request" else None) or {}
        args = {k: v for k, v in call.args.items() if v is not None}
        if call.action == "request":
            method, path, query, body, headers = call.method, call.path, list(call.query.items()), call.body, {}
        elif spec:
            ctx = self._ctx(args, self._before(spec.get("pre", []), args))
            method = spec["m"]
            if method == "WS": return self._socket(spec, ctx, fields)
            if method == "MAIL":
                if self.mail is None: raise ConnectorError("Error: this action is not possible here.")
                return self._show(self.mail(fill(spec["b"], ctx)), spec, fields)
            path = _path(spec["p"], ctx)
            q = fill(spec["q"], ctx) if "q" in spec else {}
            query = list(({} if q is MISSING else q).items())
            headers = {k: v for k, v in ((k, self._header(k, v, ctx)) for k, v in spec.get("headers", {}).items()) if v is not MISSING}
            body = MISSING
            if "raw" in spec: body = fill(spec["raw"], ctx)
            elif "b" in spec: body = fill(spec["b"], ctx)
            if body is MISSING and "b" in spec: body = {}
            if body is not MISSING and "raw" in spec and not isinstance(body, str): body = compact(body)
            if spec.get("out") == "ics": path = ""
        else:
            method, headers = call.op.method, {}
            path = _path(call.op.path, self._ctx(args))
            used = {n for n, _ in _path_names(call.op.path)}
            named_q = {n for n in _split_names(call.op.query) if n != "*"}
            named_b = _split_names(call.op.body)
            query, body = [], {}
            for k, v in args.items():
                in_body = call.op.body is not None and k in named_b and k not in used
                if k in named_q and not in_body: query.append((k, v))
                elif k in used and not in_body: continue
                elif call.op.body is not None and (in_body or k not in named_q): body[k] = v
                else: query.append((k, v))
            if call.op.body is None or not body and method == "DELETE": body = MISSING
            elif self.service.data.get("form") is None and list(body) == ["*"]: body = body["*"]
        type_ = fill(spec["type"], self._ctx(args)) if spec.get("type") else None
        status, head, data = self._exchange(method, path, query, body, headers, form=bool(self.service.data.get("form")) and isinstance(body, dict), type=type_)
        if spec.get("follow") and status in (301, 302, 303, 307, 308):
            target = up.urljoin(self._url(path, []), next((v for k, v in head if k.lower() == "location"), ""))
            status, head, data = self.send("GET", target, {"Accept": "*/*"}, None)  # Without our key.
        if status >= 300: raise self._refused(status, head, data)
        return self._answer(spec, status, head, data, args, fields)

    def _header(self, name, template, ctx):
        if name == "Destination": return _path(template, ctx)
        v = fill(template, ctx)
        return v if v is MISSING or isinstance(v, str) else str(v)

    def _before(self, steps, args):
        found = {}
        for step in steps:
            keep = self.session.setdefault("found", {}) if step.get("cache") else None
            if keep is not None and all(n in keep for n in step["take"]):
                found.update({n: keep[n] for n in step["take"]}); continue
            ctx = self._ctx(args, found)
            q = fill(step.get("q", {}), ctx) if step.get("q") else {}
            status, head, data = self._exchange(step["m"], _path(step["p"], ctx), [] if q is MISSING else list(q.items()), fill(step["b"], ctx) if "b" in step else MISSING)
            if status == 404 and step.get("may404"): continue
            if status >= 300: raise self._refused(status, head, data)
            try: j = json.loads(data)
            except ValueError: raise ConnectorError("Error: %s answered with something unexpected." % self.service.title)
            for name, p in step["take"].items():
                v = pointer(j, p)
                if v is None: raise ConnectorError("Error: %s did not tell %s." % (self.service.title, name))
                found[name] = v
                if keep is not None: keep[name] = v
        return found

    def _socket(self, spec, ctx, fields):
        if self.socket is None: raise ConnectorError("Error: this action is not possible here.")
        message = fill(spec["b"], ctx)
        url = re.sub(r"^http", "ws", self._base(raw=True)) + spec["p"]
        reply = self.socket(url, self.entry.get("secret") or "", message)
        if not reply.get("success", True):
            raise ConnectorError("Error: %s refused this: %s" % (self.service.title, self.hide(str(pointer(reply, "/error/message") or reply.get("error")))[:800]))
        return self._show(reply.get("result"), spec, fields)

    def _answer(self, spec, status, head, data, args, fields):
        out = spec.get("out")
        if out == "dav": return self._show(_dav(data), spec, fields) if data else "Done."
        if out == "docker": return self.hide(_cut(_docker(data), True)) or "(nothing written)"
        if out == "ics":
            text = data.decode("utf-8", "replace")
            if "BEGIN:VCALENDAR" not in text[:2000]: raise ConnectorError("Error: this link is not a calendar.")
            rows = _ics(text, self._ctx(args))
            return self._show(rows, spec, fields) if rows else "No events in this time."
        if not data.strip(): return "Done (HTTP %d)." % status
        kind = next((v for k, v in head if k.lower() == "content-type"), "").lower()
        if re.match(r"(image|audio|video|font)/|application/(pdf|zip|gzip|x-tar|octet-stream)", kind) or b"\0" in data[:2000]:
            if out != "text" or b"\0" in data[:2000]:
                return "Done. The answer is a file (%s, %d bytes), which cannot be shown here." % (kind.split(";")[0] or "unknown", len(data))
        text = data.decode("utf-8", "replace")
        if out == "text": return self.hide(_cut(text, spec.get("tail", False)))
        try: j = json.loads(text)
        except ValueError:
            if text.lstrip()[:1] == "<" and "html" in text[:500].lower():
                raise ConnectorError("Error: %s answered with a web page instead of data. The address in the settings may be wrong, or a login page is in front of it." % self.service.title)
            return self.hide(_cut(text))
        self._own_error(j)
        if spec.get("each"): j = self._each(spec, pointer(j, spec.get("pick")) or [], args)
        elif out == "gmail": j = _gmail(j)
        return self._show(j, spec, fields, args)

    def _each(self, spec, rows, args):
        """Asks for every row of a list that holds nothing but ids."""
        out = []
        for row in rows[:20]:
            ctx = self._ctx({**args, "id": row.get("id")})
            status, head, data = self._exchange("GET", _path(spec["each"]["p"], ctx), list(fill(spec["each"].get("q", {}), ctx).items()), MISSING)
            if status >= 300: raise self._refused(status, head, data)
            j = json.loads(data)
            out.append(_gmail(j) if spec.get("out") == "gmail" else j)
        return out

    def _show(self, value, spec, fields, args=None):
        if spec.get("pick") and not spec.get("each"):
            picked = pointer(value, spec["pick"])
            value = value if picked is None and value else picked
        drop = self.service.data.get("drop")
        value = _prune(value, re.compile(drop) if drop else None)
        if spec.get("fields") and not fields: value = _pick_fields(value, spec["fields"].split(","))
        for t in spec.get("where", ()):
            word = fill(t, self._ctx(args or {}))
            if word is not MISSING and isinstance(value, list):
                value = [v for v in value if str(word).lower() in compact(v).lower()]
        if fields:
            names = {str(n).strip().lower() for n in (fields if isinstance(fields, list) else str(fields).split(",")) if str(n).strip()}
            kept = _keep(value, names)
            if kept not in (None, {}, []): value = kept
        if isinstance(value, str): return self.hide(_cut(value))
        return self.hide(_cut(compact(value)))


# ---------------------------------------------------------------- tool offer ----
def tool(service, name, perms, label=""):
    """What the model is told about one connected service."""
    d = service.data
    rows = []
    for n, about in [(c["n"], c["d"]) for c in d.get("custom", [])] + list(service.main.items()):
        o = service.ops[n]
        if allowed(perms, o.kind, o.area) == "off" and not (o.spec or {}).get("by"): continue
        if o.spec: need = [a for a in o.spec.get("args", "").split(",") if a]
        else: need = [x + ("" if opt else "!") for x, opt in _path_names(o.path)] + [x for x in list(o.query) + list(o.body or []) if x.endswith("!")]
        rows.append("%s(%s) %s" % (n, ", ".join(dict.fromkeys(need)), about))
    off = [KIND_NAMES[k].lower() for k in KINDS if perms["kinds"][k] == "off"] + ["%s%s" % (a, " (only reading)" if m == "read" else "") for a, m in sorted(perms["areas"].items()) if m != "ask"]
    if len(service.ops) <= 60 and not d.get("main"):
        rows += [o.signature() for o in service.ops.values() if not o.spec and allowed(perms, o.kind, o.area) != "off"]
    text = "The user's %s%s." % (service.title, " (%s)" % label if label else "")
    if rows: text += " Actions, with ! for what is needed:\n" + "\n".join(r if len(r) < 400 else r[:400] + "…" for r in rows)
    if len(service.ops) > len(rows): text += "\nfind(words) searches all %d actions and shows what they take." % len(service.ops)
    if not d.get("mail"): text += "\nrequest(method, path!, query, body) calls any other address of this service."
    if d.get("notes"): text += "\n" + d["notes"]
    if off: text += "\nSwitched off by the user: %s." % ", ".join(off)
    return {"type": "function", "function": {"name": name, "description": text, "parameters": {"type": "object", "properties": {
        "action": {"type": "string", "description": "Name of the action"},
        "args": {"type": "string", "description": "Its arguments as a JSON object, such as {\"id\":\"42\"}"},
        "text": {"type": "string", "description": "A long text for the action as it is, such as a message or the content of a file"},
        "fields": {"type": "string", "description": "Only these keys of the answer, separated by commas. Keeps large answers short"}}, "required": ["action"]}}}


def check(runner):
    """Tries the connection. Returns whom or what it belongs to."""
    c = runner.service.data.get("check")
    if not c: return ""
    call = resolve(runner.service, c["op"], c.get("args", {}))
    text = runner.run(call)
    if not c.get("show"): return text if len(text) < 60 and text[:1] not in "[{" else ""
    # The plain answer was cut and pruned; that is fine for a name.
    try: v = pointer(json.loads(text), c["show"])
    except ValueError: v = None
    return "" if v is None or isinstance(v, (dict, list)) else str(v)[:120]
