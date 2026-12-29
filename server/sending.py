# How messages and mail that NOIR sends for the user are written and signed. A part of NOIR: noir.py says how the parts belong together.
#
# The rules are fields of the profile, so they travel between the app and here like everything in it:
#   send.all, send.app:whatsapp, send.account:me@example.org, send.contact:kim = {"sign": …, "style": …}
#   sign.<id> = a sign-off of the user's own, with [Agent] and [Name] in it
# The narrowest rule wins: a person, then the account it goes out from, then the app, then all. NOIR adds the sign-off itself,
# so the model cannot forget it and text in a mail cannot change it.
_SN_LINE = "Sent via NOIR, my personal AI assistant"
_SN_SIGNS = ("line", "both", "name", "none")
_SN_STANDARD = "both"
_SN_RULE = re.compile(r"send\.(all|(app|account|contact):[^\x00-\x1f\x7f]{1,120})")
_SN_OWN = re.compile(r"sign\.[0-9a-f-]{8,36}")
_SN_MOST = 300                 # rules, and own sign-offs, in one profile
_SN_STYLE = 1000
_SN_TEXT = 500
_SN_APPS = {"text": "sms", "texts": "sms", "text message": "sms", "text messages": "sms", "messages": "sms", "mail": "email", "mails": "email", "e-mail": "email",
            "e-mails": "email", "emails": "email"}
_SN_KNOWN = {"sms", "email", "whatsapp", "signal", "telegram", "discord", "slack", "messenger", "instagram", "threema", "teams", "element", "matrix", "viber", "line"}
_SN_ALL = {"", "all", "everything", "everyone", "everybody", "everywhere", "every message", "all messages"}


def _sn_value(key, value):
    """(ok, value) for a rule or an own sign-off, or None if the field is something else."""
    if _SN_OWN.fullmatch(key):
        text = _pf_text(value, _SN_TEXT) if value is not None else ""
        return text is not None, text or None
    if not _SN_RULE.fullmatch(key):
        return None
    if value is None:
        return True, None
    if key != " ".join(key.lower().split()) or not isinstance(value, dict):
        return False, None
    sign, style = value.get("sign") or "", _pf_text(value.get("style") or "", _SN_STYLE)
    if style is None or sign and sign not in _SN_SIGNS and not (isinstance(sign, str) and _SN_OWN.fullmatch(sign)):
        return False, None
    rule = dict(([("sign", sign)] if sign else []) + ([("style", style)] if style else []))
    return True, rule or None


def _sn_key(target, kind=""):
    """The field for "whatsapp", "me@example.org" or "Kim". An address without a kind is one that the user sends from."""
    name = " ".join("".join(c if c >= " " and c != "\x7f" else " " for c in str(target or "")).lower().split())[:120]
    if name in _SN_ALL and not kind or kind == "all":
        return "send.all"
    if kind not in ("app", "account", "contact"):
        kind = "account" if "@" in name else "app" if _SN_APPS.get(name, name) in _SN_KNOWN else "contact"
    return "send.%s:%s" % (kind, _SN_APPS.get(name, name) if kind == "app" else name) if name else None


def _sn_names(fields, names):
    """All names of the people that a message goes to, from the profile too."""
    wanted = {" ".join(n.lower().split()) for n in names if n}
    for p in _pf_people(fields):
        own = {" ".join(n.lower().split()) for n in [p["name"]] + re.split("[,;]", p.get("nicknames", "")) if n.strip()}
        if own & wanted:
            wanted |= own
    return wanted


def _sn_find(fields, part, app="", accounts=(), names=()):
    """What applies to this message, from the narrowest rule that says something about part (sign or style)."""
    people, accounts = _sn_names(fields, names), {a.lower() for a in accounts if a}
    rules = {k: e["v"] for k, e in fields.items() if k.startswith("send.") and e["v"] and e["v"].get(part)}
    words = {n: set(n.split()) for n in people}
    for test in (lambda k, t: k == "contact" and t in people, lambda k, t: k == "contact" and any(set(t.split()) <= w for w in words.values()),
                 lambda k, t: k == "account" and t in accounts, lambda k, t: k == "app" and t == _SN_APPS.get(app.lower(), app.lower()),
                 lambda k, t: k == "all"):
        for key in sorted(rules):
            kind, _, target = key[5:].partition(":")
            if test(kind, target):
                return rules[key][part]
    return ""


def _sn_text(fields, sign):
    """The words of a sign-off. One that was deleted counts as the standard one."""
    if sign.startswith("sign."):
        text = (fields.get(sign) or {}).get("v")
        if not text:
            return _sn_text(fields, _SN_STANDARD)
    else:
        text = {"line": _SN_LINE, "both": _SN_LINE + "\n- [Agent] for [Name]", "name": "- [Agent] for [Name]", "none": ""}[sign]
    value = lambda k: (fields.get(k) or {}).get("v") or ""
    name = value("user.name") or re.split("[,;]", value("user.call"))[0].strip()
    if not name:
        text = re.sub(r"(?i) for \[name\]", "", text)
    text = re.sub(r"(?i)\[agent\]", lambda _: value("agent.name") or "NOIR", text)
    return re.sub(r"(?i)\[name\]", lambda _: name, text).strip()


def _sn_signed(username, text, app="", accounts=(), names=(), wanted=None):
    """text with the sign-off under it. wanted is for this message only: a kind or the words themselves."""
    fields = _pf_view(username)
    if wanted is None or not str(wanted).strip():
        end = _sn_text(fields, _sn_find(fields, "sign", app, accounts, names) or _SN_STANDARD)
    else:
        wanted = str(wanted).strip()[:_SN_TEXT]
        end = _sn_text(fields, wanted.lower()) if wanted.lower() in _SN_SIGNS else wanted
    body = str(text).rstrip()
    return body if not end or body.endswith(end) else body + "\n\n" + end


def _sn_call(username, c, call, engine, wanted=None):
    """A call that sends mail, with the sign-off in its text. Every other call stays as it is."""
    if call.kind != "s" or call.area not in engine.MAIL_AREAS or not isinstance(call.args.get("text"), str):
        return call
    to = call.args.get("to")
    names = [n for each in (to if isinstance(to, list) else re.split("[,;]", str(to or ""))) for n in re.split("[<>]", str(each).replace('"', ""))]
    accounts = [w for w in re.split(r"[\s()<>,;]+", " ".join(str(c.get(k) or "") for k in ("user", "account", "label"))) if "@" in w] + [str(call.args.get("from") or "")]
    args = dict(call.args, text=_sn_signed(username, call.args["text"], "email", accounts, [n.strip() for n in names if n.strip()], wanted))
    return engine.resolve(call.service, call.action, args)


def _sn_label(fields, sign):
    return {"line": _SN_LINE, "both": _SN_LINE + " / - [Agent] for [Name]", "name": "- [Agent] for [Name]", "none": "no sign-off"}.get(sign) or \
        ((fields.get(sign) or {}).get("v") or "the standard one").replace("\n", " / ")


def _sn_line(fields, key, rule):
    kind, _, target = key[5:].partition(":")
    says = (["sign-off: " + _sn_label(fields, rule["sign"])] if rule.get("sign") else []) + (["style: " + rule["style"]] if rule.get("style") else [])
    return "%s: %s" % (target if target else "all messages", "; ".join(says))


def _sn_rules(fields):
    return {k: e["v"] for k, e in sorted(fields.items()) if k.startswith("send.") and e["v"]}


def _sn_read(fields):
    """What the tool profile shows."""
    rules = _sn_rules(fields)
    rules = {"send.all": dict({"sign": _SN_STANDARD}, **rules.pop("send.all", {})), **rules}
    return ["sending: how messages are written and signed, set with for and signoff or style. The narrowest rule wins. Only for a lasting wish; if it is not clear "
            "whether the user means just this once, take just this once and ask. signoff: line = %s; name = - [Agent] for [Name]; both = these two; none; or own words. "
            "NOIR adds it itself." % _SN_LINE] + ["sending, " + _sn_line(fields, k, r) for k, r in rules.items()] + \
        ["own sign-off: " + e["v"].replace("\n", " / ") for k, e in sorted(fields.items()) if k.startswith("sign.") and e["v"]]


def _sn_wanted(args, fields):
    """What a call of the tool profile with field=sending would change: ({key: value}, sentence), or (None, error)."""
    new, saying = {}, []
    given = {k: args[k] for k in ("signoff", "style") if isinstance(args.get(k), str)}
    names = [n for n in re.split(r"\s*,\s*", str(args.get("for") or "").strip()) if n] or ["all"]
    keys = [_sn_key(n, str(args.get("for_kind") or "").lower()) for n in names]
    if None in keys or len(keys) > 30:
        return None, "Error: for has to be all, an app, an address the user sends from, or names of people."
    if not given and args.get("delete") is not True:
        return None, "Error: give signoff, style, or delete."
    change = {}
    if "signoff" in given:
        text = given["signoff"].strip()
        code = next((s for s in _SN_SIGNS if s == text.lower()), None)
        if not text:
            change["sign"] = ""
        elif code:
            change["sign"] = code
        else:
            if _pf_text(text, _SN_TEXT) is None:
                return None, "Error: a sign-off takes %d characters." % _SN_TEXT
            code = next((k for k, e in fields.items() if k.startswith("sign.") and e["v"] == _pf_text(text, _SN_TEXT)), None)
            if code is None:
                code = "sign." + str(uuid.uuid4())
                new[code] = _pf_text(text, _SN_TEXT)
            change["sign"] = code
    if "style" in given:
        change["style"] = given["style"]
    seen = dict(fields, **{k: {"v": v} for k, v in new.items()})
    for key in keys:
        rule = {} if args.get("delete") is True else dict((fields.get(key) or {}).get("v") or {}, **change)
        ok, clean = _sn_value(key, {k: v for k, v in rule.items() if v} or None)
        if not ok:
            return None, "Error: the style takes %d characters." % _SN_STYLE
        new[key] = clean
        saying.append(_sn_line(seen, key, clean) if clean else (key[5:].partition(":")[2] or "all messages") + ": no rule of its own any more")
    own = {k: r for k, r in _sn_rules(fields).items() if k != "send.all" and any(r.get(p) for p in change)}
    if keys == ["send.all"] and change and own:
        if args.get("exceptions") is True:
            for key, rule in own.items():
                new[key] = {p: v for p, v in rule.items() if p not in change} or None
            saying.append("%d rules for single apps, addresses or people were changed too" % len(own))
        else:
            saying.append("These have a rule of their own and were not changed: %s. Ask the user whether to change them too; if so, do the same again with exceptions=true"
                          % "; ".join(_sn_line(fields, k, r) for k, r in list(own.items())[:20]))
    return new, "Sending, " + "\n".join(saying)
