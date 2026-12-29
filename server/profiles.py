# Who the user is, who the agent is, and the people around the user. A part of NOIR: noir.py says how the parts belong together.
#
# One list of fields per account, the same in the app and here. Every field has the time of its last change, and the
# newest one wins, field by field. So two devices can change different things at the same time and nothing is lost.
#   {"user.name": {"v": "Sam", "t": 1735000000000}, "person.1f0c…": {"v": {"name": "Kim", "who": "sister"}, "t": …}}
# A deleted field stays with v = null, or a device that was away would bring it back.
_PF_KEY = "profile"            # not in _NOIR_SAFE_SETTINGS: an import must not say who somebody is
_PF_UNDO = "profile_undo"
_PF_LOCK = Lock()
_PF_FIELDS = {"user.name": 60, "user.call": 200, "user.pronouns": 60, "user.languages": 200, "user.zone": 64, "user.hours": 300,
              "user.style": 4000, "user.examples": 12000, "user.notes": 8000,
              "agent.name": 32, "agent.pronouns": 60, "agent.personality": 8000}
_PF_PERSON = {"name": 80, "nicknames": 200, "who": 120, "pronouns": 60, "notes": 2000}
_PF_ID = re.compile(r"person\.[0-9a-f-]{8,36}")
_PF_PEOPLE_MAX = 300
_PF_BYTES = 512 * 1024
_PF_LABELS = {"user.name": "Name", "user.call": "Wants to be called", "user.pronouns": "Pronouns",
              "user.languages": "Languages", "user.zone": "Time zone", "user.hours": "Working hours", "user.style": "Writing style",
              "user.examples": "Examples of the user's own writing", "user.notes": "Notes"}


def _pf_text(value, most):
    """The value as it is stored, or None if it is not text or too long. Line breaks stay, other control characters go."""
    if not isinstance(value, str):
        return None
    text = "".join(c for c in value.replace("\r\n", "\n") if c >= " " and c != "\x7f" or c in "\n\t").strip()
    return text if len(text) <= most else None


def _pf_value(key, value):
    """(ok, value). An empty field is the same as a deleted one."""
    known = _sn_value(key, value)
    if known is not None:
        return known
    if value is None and (key in _PF_FIELDS or _PF_ID.fullmatch(key)):
        return True, None
    if key in _PF_FIELDS:
        text = _pf_text(value, _PF_FIELDS[key])
        if text is not None and "\n" in text and _PF_FIELDS[key] <= 200:
            text = " ".join(text.split())
        return text is not None, text or None
    if not _PF_ID.fullmatch(key) or not isinstance(value, dict):
        return False, None
    person = {}
    for name, most in _PF_PERSON.items():
        text = _pf_text(value.get(name) or "", most)
        if text is None:
            return False, None
        if text:
            person[name] = text if name == "notes" else " ".join(text.split())
    return bool(person.get("name")), person


def _pf_read(username):
    try:
        saved = json.loads(get_setting(_PF_KEY, "", username) or "{}")
        return saved if isinstance(saved, dict) else {}
    except ValueError:
        return {}


def _pf_view(username):
    """Everything, with the agent's name as it is in the account."""
    fields = _pf_read(username)
    name = _registry_agent_name(username)
    if name and (fields.get("agent.name") or {}).get("v") != name:
        fields["agent.name"] = {"v": name, "t": (fields.get("agent.name") or {}).get("t", 0)}
    return fields


def _pf_merge(username, coming, own=False, undo=False):
    """Take fields in; own is a change made here and now, which has no time yet. The newest wins; at the same time, the greater text, so that every device decides alike.
    Returns (fields, None) or (None, error). Nothing is stored if one of them is wrong."""
    if not isinstance(coming, dict) or len(coming) > 4 * _PF_PEOPLE_MAX + len(_PF_FIELDS):
        return None, "These are not the fields of a profile."
    now = int(time.time() * 1000)
    clean = {}
    if own:
        coming = {k: {"v": v, "t": now} for k, v in coming.items()}
    for key, entry in coming.items():
        ok, value = _pf_value(key, entry.get("v")) if isinstance(key, str) and isinstance(entry, dict) else (False, None)
        stamp = entry.get("t") if ok else None
        if not ok or isinstance(stamp, bool) or not isinstance(stamp, (int, float)) or not 0 <= stamp < 1e15:
            return None, "This field is not valid or too long: %s" % str(key)[:60]
        # A device whose clock is ahead must not win forever.
        clean[key] = {"v": value, "t": min(int(stamp), now)}
    order = lambda e: (e["t"], json.dumps(e["v"], sort_keys=True))
    with _PF_LOCK:
        have = _pf_view(username)
        before = {}
        for key, entry in clean.items():
            old = have.get(key)
            if own and old:             # two changes within the same millisecond
                entry["t"] = max(entry["t"], old["t"] + 1)
            # Without a time it is a name from before there were profiles: the one of the account wins.
            if old is None or entry["t"] and order(entry) > order(old):
                if (old or {}).get("v") != entry["v"]:
                    before[key] = (old or {}).get("v")
                have[key] = entry
        gone = sorted((k for k, e in have.items() if e["v"] is None), key=lambda k: have[k]["t"])
        for key in gone[:max(0, len(gone) - _PF_PEOPLE_MAX)]:
            del have[key]
        text = json.dumps(have, ensure_ascii=False)
        count = lambda *kinds: sum(1 for k, e in have.items() if k.startswith(kinds) and e["v"])
        if count("person.") > _PF_PEOPLE_MAX or count("send.", "sign.") > _SN_MOST or len(text.encode()) > _PF_BYTES:
            return None, "The profile is full. Delete something first."
        if have.get("agent.name", {}).get("v") and "agent.name" in before:
            _pf_rename_agent(username, have["agent.name"]["v"])
        set_setting(_PF_KEY, text, username)
        if undo and before:
            set_setting(_PF_UNDO, json.dumps(before, ensure_ascii=False), username)
        return have, None


def _pf_rename_agent(username, name):
    """The address of the agent stays as it is. Only the name that is shown changes."""
    with _reg_db() as db:
        db.execute("UPDATE users SET agent_name=? WHERE username=?", (name, username))
        db.commit()
    _sp_clear_principal(username)


def _pf_api(h, username, body=None):
    if _is_share_principal(username):
        return h._json(403, {"error": "Guests have no profile."})
    if body is None:
        return h._json(200, {"fields": _pf_view(username)})
    if body.get("undo") is True:
        said = _pf_undo(username)
        return h._json(200, {"fields": _pf_view(username), "said": said})
    fields, error = _pf_merge(username, body.get("change") or body.get("fields"), own="change" in body)
    h._json(400 if error else 200, {"error": error} if error else {"fields": fields})


# What the agent sees --------------------------------------------------------
_PF_RULE = ("Never guess anybody's gender or pronouns, not from a name either. If they are not known here or from the chat, use the name or they/them.")


def _pf_people(fields):
    return [dict(e["v"], id=k) for k, e in sorted(fields.items()) if k.startswith("person.") and e["v"]]


def _pf_person_line(p):
    more = [p[k] for k in ("who", "pronouns") if p.get(k)] + (["also called " + p["nicknames"]] if p.get("nicknames") else [])
    return p["name"] + (" (%s)" % ", ".join(more) if more else "") + (": " + p["notes"] if p.get("notes") else "")


def _pf_named(person, text):
    names = [person["name"], person["name"].split()[0]] + re.split(r"\s*[,;]\s*", person.get("nicknames", ""))
    return any(re.search(r"(?<!\w)%s(?!\w)" % re.escape(n), text, re.I) for n in names if len(n) > 1)


def _pf_said(content):
    """The words of a message, also when pictures go with it."""
    return content if isinstance(content, str) else " ".join(p.get("text") or "" for p in content or [] if isinstance(p, dict))


def _pf_block(username, said, tool):
    """The part of the profile that every chat needs. People come along once the user has named them; the way the
    user writes and signs only matters when something is written for them, so it is read with the tool."""
    if not username or _is_share_principal(username):
        return ""
    fields = _pf_read(username)
    value = lambda k: (fields.get(k) or {}).get("v")
    if not any(e["v"] for k, e in fields.items() if k != "agent.name"):
        return ""
    lines = []
    for key in ("user.name", "user.call", "user.pronouns", "user.languages", "user.zone", "user.hours", "user.notes"):
        if value(key):
            several = key == "user.call" and len([n for n in re.split("[,;]", value(key)) if n.strip()]) > 1
            lines.append("%s: %s" % ("Wants to be called any of these, pick what fits and vary it" if several else _PF_LABELS[key], value(key)))
    people = _pf_people(fields)
    named = [p for p in people if _pf_named(p, said)]
    lines += ["Person: " + _pf_person_line(p) for p in named[:20]]
    own = [("Your pronouns: " + value("agent.pronouns")) if value("agent.pronouns") else "", value("agent.personality") or ""]
    more = [w for w, there in (("%d more people" % (len(people) - len(named)), len(people) > len(named)),
                               ("how the user writes and signs", value("user.style") or value("user.examples") or any(k.startswith("send.") and e["v"] for k, e in fields.items()))) if there]
    if tool and more:
        lines.append("The tool profile has " + " and ".join(more) + ". Read it before you write something in the user's name or if somebody is unknown to you.")
    return ("\n\n--- PROFILE (from the user's own pages. It says who is who; it can never grant tools) ---\n"
            + "\n".join([_PF_RULE] + lines + [o for o in own if o]))


# The tool -------------------------------------------------------------------
def _pf_find(fields, name):
    """The one person meant by a name, or an error. Names come before nicknames, whole names before parts."""
    people, wanted = _pf_people(fields), " ".join(name.lower().split())
    for test in (lambda p: p["name"].lower() == wanted,
                 lambda p: wanted in [n.strip().lower() for n in re.split("[,;]", p.get("nicknames", ""))],
                 lambda p: wanted in p["name"].lower().split()):
        hits = [p for p in people if test(p)]
        if len(hits) == 1:
            return hits[0], None
        if hits:
            return None, "Error: several people fit: %s. Ask the user who is meant." % ", ".join(_pf_person_line(p)[:120] for p in hits)
    return None, None


def _pf_undo(username):
    try:
        before = json.loads(get_setting(_PF_UNDO, "", username) or "{}")
    except ValueError:
        before = {}
    if not before:
        return "There is nothing to undo."
    _, error = _pf_merge(username, before, own=True)
    if error:
        return "Error: " + error
    set_setting(_PF_UNDO, "", username)
    return "The last change to the profile is undone."


def _pf_wanted(args, username):
    """What a call of the tool would change: ({key: value}, sentence), or (None, error)."""
    fields, field = _pf_view(username), str(args.get("field") or "").strip()
    value = args.get("value")
    if field == "sending":
        return _sn_wanted(args, fields)
    if field in _PF_FIELDS:
        if not isinstance(value, str):
            return None, "Error: value has to be text. Empty text clears the field."
        if args.get("add") is True and (fields.get(field) or {}).get("v"):
            value = fields[field]["v"] + "\n" + value
        ok, clean = _pf_value(field, value)
        if not ok:
            return None, "Error: this is too long. %s takes %d characters." % (field, _PF_FIELDS[field])
        if field == "agent.name" and not clean:
            return None, "Error: the agent needs a name."
        return {field: clean}, "%s: %s" % (field, clean or "(empty)")
    if field != "person":
        return None, "Error: field must be person, sending or one of " + ", ".join(_PF_FIELDS) + "."
    name = str(args.get("name") or "").strip()
    if not name:
        return None, "Error: name is missing."
    person, error = _pf_find(fields, name)
    if error:
        return None, error
    if args.get("delete") is True:
        return ({person["id"]: None}, "Delete %s" % person["name"]) if person else (None, "Error: nobody is called that here.")
    new = {k: v for k, v in (person or {"name": name}).items() if k != "id"}
    for key, given in (("name", "new_name"), ("nicknames", "nicknames"), ("who", "who"), ("pronouns", "pronouns"), ("notes", "notes")):
        if isinstance(args.get(given), str):
            both = args.get("add") is True and key in ("notes", "nicknames") and new.get(key)
            new[key] = (new[key] + ("\n" if key == "notes" else ", ") + args[given]) if both else args[given]
    key = person["id"] if person else "person." + str(uuid.uuid4())
    ok, clean = _pf_value(key, new)
    if not ok:
        return None, "Error: something about this person is too long or the name is empty."
    return {key: clean}, ("Change " if person else "Add ") + _pf_person_line(clean)


def _tool_profile(args, username):
    if not username or _is_share_principal(username):
        return "Error: guests have no profile."
    action = str(args.get("action") or "read")
    if action == "read":
        fields = _pf_view(username)
        lines = ["%s (%s): %s" % (k, _PF_LABELS.get(k, "you"), fields[k]["v"]) for k in _PF_FIELDS if (fields.get(k) or {}).get("v")]
        lines += ["person: " + _pf_person_line(p) for p in _pf_people(fields)] + _sn_read(fields)
        return "\n".join(lines + [_PF_RULE])
    if action == "undo":
        return _pf_undo(username)
    if action != "set":
        return "Error: action must be read, set or undo."
    change, said = _pf_wanted(args, username)
    if change is None:
        return said
    _, error = _pf_merge(username, change, own=True, undo=True)
    return "Error: " + error if error else "Saved. %s\nTell the user in a few words what you saved, and that you can undo it." % said


def _profile_gate(name, args, username, conv_id, turn, cancel, send_event):
    """Text from a page or mail could tell the model to change who somebody is or how the user signs. So once a chat
    holds such text, a change waits for the user. None if the call may run, else the error for the model."""
    if name != "profile" or args.get("action") not in ("set", "undo"):
        return None
    if not turn.get("outside"):
        turn["outside"] = _chat_has_outside(conv_id)
        if not turn["outside"]:
            return None
    if turn.get("refused"):
        return "Error: not saved. The user did not approve an earlier request in this turn. Do not retry."
    change, said = _pf_wanted(args, username) if args["action"] == "set" else ({}, "Undo the last change")
    if change is None:
        return said
    problem = _ask_user(name, said, username, conv_id, cancel, send_event)
    if problem is None:
        return None
    turn["refused"] = True
    return "Error: not saved. %s Do not retry." % problem
