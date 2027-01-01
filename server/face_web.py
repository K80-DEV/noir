# How the face of the agent looks on the pages, and its settings, which the app has too. A part of NOIR: noir.py says how the parts belong together.

_FACE_KINDS = ("eyes", "visor", "robot", "cat")
_FACE_COLORS = ("neon", "theme", "ice", "terminal")
_FACE_SIZES = (24, 96)
_FACE_DEFAULT = {"face": "eyes", "color": "neon", "small": True, "size": 32}


def _face_text(value):
    """The settings of a face as the one text that both sides write for them, or None if they are not valid.
    The files of an own picture and of a character travel on their own, see _face_file_handler."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict) or set(value) - set(_FACE_DEFAULT):
        return None
    value = {**_FACE_DEFAULT, **value}
    if (value["face"] not in _FACE_KINDS + ("character", "picture") or value["color"] not in _FACE_COLORS
            or type(value["small"]) is not bool or type(value["size"]) is not int
            or not _FACE_SIZES[0] <= value["size"] <= _FACE_SIZES[1]):
        return None
    return json.dumps(value, separators=(",", ":"))


def _face_settings(username):
    """What is chosen. Whether the agent is told about its face is no part of it: that costs tokens, so each side has its own switch."""
    return json.loads(_face_text(get_setting("face", "", username) or "{}") or _face_text({}))


def _face_changed(username, change):
    """What to save for a change from the page, or None if it is not valid. Nothing is saved for the usual face, as in the app."""
    text = _face_text({**_face_settings(username), **change}) if isinstance(change, dict) else None
    return "" if text == _face_text({}) else text


# The own picture and the painted character. The app and the pages can both bring one, and it is kept beside the picture of the
# agent, so that it is part of every backup. Only its own account can read it. The checks are the same as in FaceCharacter.kt.
_FACE_FILES = {"character": ".noirface", "picture": ".facepicture"}
_CHAR_FILE, _CHAR_PART, _CHAR_RIG = 24 * 1024 * 1024, 8 * 1024 * 1024, 64 * 1024
_CHAR_HEX = re.compile(r"#[0-9A-Fa-f]{6}")


def _face_file(username, kind):
    return AVATAR_DIR / (username + _FACE_FILES[kind])


def _face_version(username, kind):
    """Changes with the file. Empty if there is none."""
    try:
        now = _face_file(username, kind).stat()
        return "%x-%x" % (now.st_mtime_ns, now.st_size)
    except OSError:
        return ""


def _char_check(rig):
    """Raises ValueError, TypeError, KeyError or AttributeError if a page could not draw it."""
    def need(ok):
        if not ok:
            raise ValueError("this character cannot be shown")

    def numbers(every):
        need(type(every) is list and all(type(n) in (int, float) and -1024 <= n <= 2048 for n in every))

    def points(every, size=2):
        need(type(every) is list and len(every) <= 64)
        for one in every:
            numbers(one)
            need(len(one) == size)

    def spots(every):
        points(every, 3)
        need(len(every) <= 8 and all(one[2] >= 1 for one in every))

    def box(one):
        points([one], 4)
        need(one[2] >= 1 and one[3] >= 1)

    def rows(one, size=2):
        points([one], size)
        need(all(b - a >= 1 for a, b in zip(one, one[1:])))

    def colors(every):
        need(all(type(one) is str and _CHAR_HEX.fullmatch(one) for one in every))

    def given(where, *names):
        return [where[n] for n in names if where.get(n) is not None]
    need(type(rig) is dict and rig.get("format") == 1 and type(rig.get("name")) is str and rig["name"].strip())
    box(rig["body"])
    spots(given(rig, "close") + (rig.get("ears") or []) + (rig.get("cheeks") or []))
    if rig.get("neck"):
        points([rig["neck"]["pivot"]])
        rows(rig["neck"]["rows"])
    eyes = rig.get("eyes") or []
    need(type(eyes) is list and len(eyes) <= 4)
    for eye in eyes:
        points(eye["lens"] + [eye["start"], eye["end"], [eye["top"], eye["bottom"]]])
        need(len(eye["lens"]) >= 3 and len(eye["lid"]) == 3)
        colors(eye["lid"] + [eye["line"], eye["lash"]])
    if rig.get("brows"):
        spots(rig["brows"]["inner"] + rig["brows"]["outer"] + given(rig["brows"], "arch"))
        rows(rig["brows"]["rows"])
    if rig.get("mouth"):
        mouth = rig["mouth"]
        fang = mouth.get("fang") or []
        points(mouth["lips"] + [mouth["at"]] + fang)
        spots([mouth["chin"]])
        numbers([mouth["half"]])
        need(4 <= mouth["half"] <= 512 and len(mouth["lips"]) >= 3 and (not fang or len(fang) >= 3))
        colors(given(mouth, "line", "inside", "tongue", "tooth"))
    points(given(rig, "tear"))
    for chest in given(rig, "chest"):
        rows(chest, 4)
    if rig.get("friend"):
        friend = rig["friend"]
        box(friend["body"])
        points([friend["hip"], friend["neck"]] + given(friend, "mouth"))
        for name in ("hipRows", "neckRows", "feetRows"):
            rows(friend[name])
        spots(friend.get("ears") or [])
        eyes = friend.get("eyes") or []
        need(len(eyes) <= 4 and all(len(one) >= 3 for one in eyes))
        for one in eyes:
            points(one)
        points(given(friend, "page"), 4)
        numbers(given(friend, "jump", "hidden"))
        colors(given(friend, "lid", "lash"))


def _char_read(raw):
    """What is in the file of a character: its rig and its pictures. None if it is something else. Nothing in it is trusted."""
    found = {}
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries = z.infolist()
            if len(entries) > 32:
                return None
            for entry in entries:
                name, _, kind = entry.filename.rsplit("/", 1)[-1].rpartition(".")
                part = "rig" if (name, kind) == ("character", "json") else name if name in ("body", "back", "friend") and kind in ("webp", "png") else None
                if part is None:
                    continue
                most = _CHAR_RIG if part == "rig" else _CHAR_PART
                with z.open(entry) as f:
                    found[part] = f.read(most + 1)
                if len(found[part]) > most or part != "rig" and _avatar_ext(found[part]) not in ("webp", "png"):
                    return None
        rig = json.loads(found.pop("rig"))
        _char_check(rig)
        if "body" not in found or rig.get("friend") and "friend" not in found:
            return None
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, EOFError, OSError, RuntimeError, RecursionError,
            ValueError, TypeError, KeyError, AttributeError):
        return None
    return {"rig": rig, **{part: "data:image/%s;base64,%s" % (_avatar_ext(data), base64.b64encode(data).decode())
                           for part, data in found.items()}}


def _face_read(raw, kind):
    """What a page needs to draw it, or None if it is not one. The browser only ever gets it as a picture, never as a page."""
    if kind == "character":
        return _char_read(raw)
    ext = _avatar_ext(raw)
    return {"picture": "data:%s;base64,%s" % (AVATAR_TYPES[ext], base64.b64encode(raw).decode())} if ext else None


def _face_file_handler(handler, username, kind, query, write):
    """For the app. It asks which one is here, gets it with "file", brings another one as the body, or removes it with "gone"."""
    if kind not in _FACE_FILES:
        return handler._json(404, {"error": "unknown mobile sync route"})
    path = _face_file(username, kind)
    if write and query.get("gone") == "1":
        path.unlink(missing_ok=True)
    elif write:
        raw = handler._read_body(_CHAR_FILE)
        if raw is None:
            return
        if handler.headers.get("X-Noir-Sha256") != hashlib.sha256(raw).hexdigest():
            return handler._json(400, {"error": "the file did not arrive whole"})
        if _face_read(raw, kind) is None:
            return handler._json(400, {"error": "this is not a file that NOIR can show"})
        _write_whole(path, raw)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raw = None
    if query.get("file") == "1" and not write:
        return handler._json(404, {"error": "no file"}) if raw is None else _face_answer(handler, raw, "application/octet-stream")
    handler._json(200, {"sha256": "" if raw is None else hashlib.sha256(raw).hexdigest()})


def _face_answer(handler, body, kind):
    handler.send_response(200)
    handler.send_header("Content-Type", kind)
    handler.send_header("X-Content-Type-Options", "nosniff")
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _face_page(handler, kind, write=False):
    """For the pages of the account that it belongs to: reads the file, replaces it, or removes it with an empty one."""
    user = handler._need_user()
    if not user:
        return
    if kind not in _FACE_FILES:
        return handler._json(404, {"error": "not found"})
    path = _face_file(user["username"], kind)
    if write:
        body = handler._json_object_body(_CHAR_FILE * 4 // 3 + 1024)
        if body is None:
            return
        try:
            raw = base64.b64decode(body["file"], validate=True)
        except (KeyError, TypeError, ValueError):
            return handler._json(400, {"error": "file must be base64"})
        if raw and (len(raw) > _CHAR_FILE or _face_read(raw, kind) is None):
            return handler._json(400, {"error": "This is not a character file that NOIR can read." if kind == "character" else "This is not a picture that NOIR can show."})
        if raw:
            _write_whole(path, raw)
        else:
            path.unlink(missing_ok=True)
        return handler._json(200, {"version": _face_version(user["username"], kind)})
    try:
        found = _face_read(path.read_bytes(), kind)
    except FileNotFoundError:
        found = None
    if found is None:
        return handler._json(404, {"error": "no file"})
    _face_answer(handler, json.dumps(found, separators=(",", ":")).encode(), "application/json")


# Drawn like in the app, see NoirFace.kt and FaceMood.kt. faceLook(canvas, now, colours...) draws one picture.
_FACE_JS = r"""
const FACE_COLORS = { neon: ['#ff3b5c', '#00e5ff', '#ff2d95'], ice: ['#00e5ff', '#7c4dff', '#18ffff'], terminal: ['#39ff6a', '#00b248', '#b9f6ca'] };
function faceColors(name) {
  if (FACE_COLORS[name]) return FACE_COLORS[name];
  const s = getComputedStyle(document.documentElement), of = (n) => s.getPropertyValue(n).trim();
  return [of('--accent'), of('--accent2'), of('--text')];
}
function faceOval(c, x, y, w, h, r) {
  c.beginPath(); c.roundRect(x - w / 2, y - h / 2, w, h, r === undefined ? Math.min(w, h) / 2 : r); c.fill();
}
function facePaint(c, kind, e, look, u, mx, my, color, t, glow) {
  const eyes = my - u * .35, open = Math.max(.08, Math.min(1, look.open)), line = u * .07, openOf = (s) => s > 0 ? Math.max(.08, open * (1 - e.wink)) : open;
  c.strokeStyle = c.fillStyle = color; c.lineCap = c.lineJoin = 'round';
  const stroke = (w) => { c.lineWidth = w; c.stroke(); };
  const part = (x, y, w, h) => {
    const edge = u * .06, a = c.globalAlpha;
    if (glow) { c.globalAlpha = a * .18; faceOval(c, x, y, w + edge * 2, h + edge * 2, Math.min(w, h) / 2 + edge); c.globalAlpha = a; }
    faceOval(c, x, y, w, h);
  };
  if (kind === 'visor') {
    const a = c.globalAlpha; c.globalAlpha = a * .35; c.beginPath(); c.roundRect(mx - u * 1.05, eyes - u * .2, u * 2.1, u * .4, u * .2); stroke(line); c.globalAlpha = a;
    part(mx + look.look * u * .6, eyes, u * (.5 + 1.1 * open), u * .16);
  } else for (const s of [-1, 1]) {
    if (kind === 'robot') {
      const x = mx + s * u * .55; c.beginPath(); c.arc(x, eyes, u * .36, 0, Math.PI * 2); stroke(line);
      part(x + look.look * u * .14, eyes, u * .3, u * .3 * openOf(s));
    } else if (kind === 'cat') {
      part(mx + s * u * .5 + look.look * u * .1, eyes + u * .1, u * .2, u * .5 * openOf(s));
      c.beginPath(); c.moveTo(mx + s * u * .95, eyes - u * .15); c.lineTo(mx + s * u * .85, eyes - u * .75); c.lineTo(mx + s * u * .4, eyes - u * .42); stroke(line);
      for (const q of [-.08, .08]) { c.beginPath(); c.moveTo(mx + s * u * .85, my + u * (.42 + q)); c.lineTo(mx + s * u * 1.3, my + u * (.42 + q * 3)); stroke(u * .04); }
    } else part(mx + s * u * .55 + look.look * u * .16, eyes, u * .34, u * .62 * openOf(s));
  }
  if (glow) for (const s of [-1, 1]) {
    if (e.blush > .02) { c.fillStyle = 'rgba(255,92,138,' + .45 * Math.min(1, e.blush) + ')'; c.beginPath(); c.ellipse(mx + s * u * .95, my + u * .2, u * .22, u * .1, 0, 0, Math.PI * 2); c.fill(); }
    if (e.tear > .02 && s < 0) {
      const way = t * 2 % 1, x = mx - u * .55, y = eyes + u * (.5 + .7 * way), d = u * .16;
      faceDrop(c, x, y, d, Math.min(1, e.tear) * (1 - way * way));
    }
    c.fillStyle = color;
  }
  if (Math.abs(e.brow) > .02 || e.raised > .2 || e.arch > .02) for (const s of [-1, 1]) {
    const cat = kind === 'cat', x = mx + s * u * (cat ? .42 : .55), y = eyes - u * ((cat ? .3 : .52) + Math.max(0, e.raised) * .1 + (s > 0 ? e.arch * .16 : 0)), r = cat ? .16 : .24, slant = e.brow * u * .13;
    c.beginPath(); c.moveTo(x - s * u * r, y + slant); c.lineTo(x + s * u * r, y - slant); stroke(line);
  }
  const round = e.smile > .02 ? 0 : Math.max(0, Math.min(1, (e.raised - .6) / .4)) * Math.max(0, 1 - Math.max(...look.mouth) * 4);
  if (round > .05) { c.beginPath(); c.ellipse(mx, my + u * .55, u * (.65 - .45 * round), u * .23 * round, 0, 0, Math.PI * 2); stroke(line); return; }
  const w = u * (kind === 'cat' ? .7 : 1.3), left = mx - w / 2, step = w / (look.mouth.length * 2), swing = u * .8 * (1 - .65 * Math.abs(e.smile));
  const bent = (x) => { const at = (x - mx) / (w / 2); return my + u * .55 + e.smile * u * .16 * (1 - 2 * at * at); };
  c.beginPath(); c.moveTo(left, bent(left));
  look.mouth.forEach((level, i) => { const x = left + step * 2 * i; c.quadraticCurveTo(x + step, bent(x + step) + level * swing * (i % 2 ? 1 : -1), x + step * 2, bent(x + step * 2)); });
  if (glow) { const a = c.globalAlpha; c.globalAlpha = a * .18; stroke(u * .18); c.globalAlpha = a; }
  stroke(line);
}
/* A painted character: its pictures lie on nets that are pulled where the head, the ears, the brows and the mouth are. The same as in
   CharacterFace.kt and FriendAct.kt of the app. The graphics chip bends the pictures, and the rest is drawn on top. */
const FACE_PUPPET = { version: '', now: null };
const FACE_OWN = { version: '', now: null };
/* What is needed for the chosen face. f: the settings with the versions of the two files. */
function faceFiles(f) { faceCharacter(f.character || ''); facePictureOf(f.picture || ''); }
async function facePictureOf(version) {
  if (FACE_OWN.version === version) return; FACE_OWN.version = version; FACE_OWN.now = null; if (!version) return;
  try {
    const r = await fetch('api/face/picture?v=' + version); if (!r.ok) return;
    const i = new Image(); i.src = (await r.json()).picture; await i.decode(); if (FACE_OWN.version === version) FACE_OWN.now = i;
  } catch (e) {}
}
/* The own picture in a ring that shows the voice, see PictureFace.kt. */
function faceRing(c, x, y, side, picture, look, colors, t) {
  const r = side / 2 * .82, loud = Math.max(...look.mouth), s = Math.min(picture.naturalWidth, picture.naturalHeight), big = r * (1.06 + .012 * Math.sin(t * 4 * Math.PI)), ring = r * (1.05 + .1 * loud);
  c.save(); c.translate(x, y); c.save(); c.beginPath(); c.arc(0, 0, r, 0, Math.PI * 2); c.clip(); c.rotate(look.tilt * Math.PI / 180); c.imageSmoothingQuality = 'high';
  c.drawImage(picture, (picture.naturalWidth - s) / 2, (picture.naturalHeight - s) / 2, s, s, -big, -big, big * 2, big * 2); c.restore(); c.lineCap = 'round';
  colors.forEach((color, i) => { for (const [w, alpha] of [[r * .105, .2], [r * .035, 1]]) { const a = (t * 360 + i * 120) * Math.PI / 180; c.globalAlpha = alpha; c.strokeStyle = color; c.lineWidth = w; c.beginPath(); c.arc(0, 0, ring, a, a + (60 + 50 * loud) * Math.PI / 180); c.stroke(); } });
  c.restore();
}
async function faceCharacter(version) {
  if (FACE_PUPPET.version === version) return; FACE_PUPPET.version = version; FACE_PUPPET.now = null; if (!version) return;
  try {
    const r = await fetch('api/face/character?v=' + version); if (!r.ok) return; const found = await r.json(), pictures = {};
    for (const part of ['body', 'back', 'friend']) if (found[part]) { const i = new Image(); i.src = found[part]; await i.decode(); if (i.naturalWidth > 2048 || i.naturalHeight > 2048) return; pictures[part] = i; }
    if (FACE_PUPPET.version === version) FACE_PUPPET.now = facePuppet(found.rig, pictures);
  } catch (e) {}
}
const faceLimit = (v, a, b) => Math.max(a, Math.min(b, v)), faceStep = (a, b, v) => { const t = faceLimit((v - a) / (b - a), 0, 1); return t * t * (3 - 2 * t); };
const faceNear = (x, y, s) => { const far = ((x - s[0]) ** 2 + (y - s[1]) ** 2) / (s[2] * s[2]); return far > 6 ? 0 : Math.exp(-far); };
function faceFriendAct(round, time) {
  const p = { lean: 0, turn: 0, nod: 0, up: 0, legs: 0, ear: 0, lids: 0, mouth: 0, reads: 0 }, part = faceLimit((time - .28) / .58, 0, 1); if (part === 0 || part === 1) return p;
  const m = faceStep(0, 1, Math.min(1, Math.sin(part * Math.PI) * 1.6)), beat = (n) => Math.sin(part * n * 2 * Math.PI), to = (o) => Object.assign(p, o);
  switch (round % 8) {
    case 0: return to({ lean: -2 * m, turn: -11 * m, nod: -3 * m, ear: -4 * m });
    case 1: return to({ legs: 11 * m * beat(4), lean: 1.5 * m * beat(2), turn: 2 * m * beat(2) });
    case 2: return to({ turn: 5 * m * beat(3), nod: 5 * m, reads: m });
    case 3: return to({ lean: 4 * m, turn: 6 * m, nod: -4 * m, up: 5 * m, legs: 6 * m, lids: m, mouth: m, ear: 7 * m });
    case 4: return to({ up: 20 * Math.abs(beat(2)) * m, legs: 7 * beat(2) * m, ear: -5 * m, mouth: .6 * m });
    case 5: return to({ ear: 9 * m * beat(6), turn: 3 * m });
    case 6: return to({ lean: 6 * m * beat(4), turn: -7 * m * beat(4), up: 6 * m * Math.abs(beat(4)), legs: 7 * m * beat(4), lids: m > .9 ? 1 : 0 });
  }
  if (part < .8) { const i = part / .8; return to({ turn: 8 * i, nod: 12 * i * i, lean: 2 * i, ear: 6 * i, lids: i > .45 ? 1 : 0 }); }
  const i = (1 - part) / .2, up = Math.sin(i * Math.PI); return to({ turn: 8 * i, nod: 12 * i * i, lean: 2 * i, up: 9 * up, ear: 6 * i - 9 * up, mouth: .5 * up });
}
/* Where every point of the two pictures is right now. look: open, look, mouth, tilt, works. e: the expression. */
function facePose(rig, look, e, time, round) {
  const wave = Math.sin(time * 4 * Math.PI), q = time * 2 * Math.PI, rad = Math.PI / 180, turn = (look.tilt + Math.sin(q) * .8) * rad, tc = Math.cos(turn), ts = Math.sin(turn), nod = wave * 2.5, aside = look.look * 7;
  const act = faceFriendAct(round, time), free = faceLimit(1 - Math.max(e.sleep, e.hide, e.hop, e.shake, look.works, e.behind), 0, 1), behind = e.behind > .5, f = rig.friend, between = (a, b) => time >= a && time <= b;
  const jumps = Math.sin((behind ? (1 - e.behind) * 2 : e.behind * 2) * Math.PI / 2), jump = f ? f.jump ?? 145 : 0, hidden = f ? f.hidden ?? 50 : 0, peek = (.5 + .5 * Math.sin(q * 2)) * 14;
  const up = (behind ? -hidden + peek + (jump + hidden - peek) * jumps : jump * jumps) + Math.abs(Math.sin(q * 6)) * 18 * e.hop + act.up * free, duck = e.hide * 14 + e.sleep * 4 + Math.sin(wave * 1.5 + 1) * 1.5;
  const lean = (e.lean * 5 + Math.sin(q * 9) * 2.5 * e.shake + Math.sin(q) * 1.5 + act.lean * free) * rad, fturn = (e.lean * 5 + Math.sin(q * 9 + .6) * 4 * e.shake + Math.sin(q * 2 + 1) * 2 + e.sleep * 7 + act.turn * free) * rad;
  const fnod = Math.sin(q * 5) * 4 * e.nod + e.sleep * (5 + 3 * Math.sin(q * 2)) + look.works * 3 + act.nod * free, legs = Math.sin(q * 3) * (2 + 4 * e.hop + 3 * e.shake) + act.legs * free;
  const fear = (between(.2, .26) ? Math.sin((time - .2) / .06 * 2 * Math.PI) * 7 : 0) - e.raised * 5 + e.hide * 8 + act.ear * free, ear = (between(.55, .62) ? Math.sin((time - .55) / .07 * 2 * Math.PI) * 16 : 0) - e.raised * 12 + Math.min(0, e.smile) * -22;
  const drop = Math.max(look.mouth.reduce((a, b) => a + b, 0) / look.mouth.length * 22, (e.raised - .6) * 30), m = rig.mouth, b = rig.brows, n = rig.neck, ch = rig.chest;
  return {
    behind, drop, wink: e.wink, shut: Math.pow(faceLimit((.85 - look.open) / .77, 0, 1), 1.4), lids: e.sleep > .4 || act.lids * free > .5 || [.12, .5, .9].some((a) => between(a, a + .022)),
    fmouth: Math.max(act.mouth * free, faceLimit((e.raised - .4) / .6, 0, 1) * .8), reads: Math.max(look.works, act.reads * free),
    move(x, y) {
      let dx = 0, dy = 0;
      if (m) {
        const far = Math.abs(x - m.at[0]), lips = far > m.half + 46 ? 0 : Math.exp(-(((y - m.at[1]) / 24) ** 2)) * (1 - faceStep(m.half + 4, m.half + 46, far));
        if (lips > .001) { const along = faceLimit((x - m.at[0]) / m.half, -1.3, 1.3); dy -= lips * e.smile * (e.smile < 0 ? 28 : 3.5) * (along * along - .35); dx += lips * Math.max(0, e.smile) * 2 * along; if (e.smile < 0) dx -= lips * Math.max(0, e.raised) * 20 * along; }
        dy += drop * .5 * faceNear(x, y, m.chin);
      }
      const part = b ? 1 - faceStep(b.rows[0], b.rows[1], y) : 0;
      if (part > 0) { for (const s of b.inner) dy += part * (e.brow * 10 - e.raised * 9) * faceNear(x, y, s); for (const s of b.outer) dy -= part * (e.brow * 7 + e.raised * 9) * faceNear(x, y, s); if (b.arch) dy -= part * e.arch * 13 * faceNear(x, y, b.arch); }
      for (const s of rig.ears || []) dy += ear * faceNear(x, y, s);
      const head = n ? 1 - faceStep(n.rows[0], n.rows[1], y) : 0;
      if (head > 0) { const fx = x - n.pivot[0], fy = y - n.pivot[1]; dx += head * (fx * tc - fy * ts - fx + aside); dy += head * (fx * ts + fy * tc - fy + nod); }
      if (ch) dy -= (wave + 1) * 2 * faceStep(ch[0], ch[1], y) * (1 - faceStep(ch[2], ch[3], y)) * (1 - faceStep(250, 330, Math.abs(x - 512)));
      return [x + dx, y + dy];
    },
    friend(x, y) {
      const body = 1 - faceStep(f.hipRows[0], f.hipRows[1], y), head = 1 - faceStep(f.neckRows[0], f.neckRows[1], y), l = body * lean, t = head * fturn;
      const dx = (behind ? -26 + 50 * jumps : 24 * jumps) - (y - f.hip[1]) * l - (y - f.neck[1]) * t + faceStep(f.feetRows[0], f.feetRows[1], y) * legs;
      let dy = (x - f.hip[0]) * l + (x - f.neck[0]) * t + body * duck + head * fnod - up - (wave + 1) * 2; for (const s of f.ears || []) dy += fear * faceNear(x, y, s);
      return [x + dx, y + dy];
    } };
}
/* Bends pictures. One small program for all of them, and one picture of its own to draw on. Without a graphics chip the pictures stay as they are. */
function faceNet(picture, box, cells) {
  const at = new Float32Array((cells + 1) * (cells + 1) * 2); let gl = faceNet.gl, kit = null;
  if (gl === undefined) {
    gl = faceNet.gl = document.createElement('canvas').getContext('webgl2', { premultipliedAlpha: true, antialias: true }) || null;
    if (gl) {
      const p = gl.createProgram(), add = (type, code) => { const s = gl.createShader(type); gl.shaderSource(s, code); gl.compileShader(s); gl.attachShader(p, s); };
      add(gl.VERTEX_SHADER, '#version 300 es\nin vec2 a;in vec2 b;out vec2 v;uniform vec3 s;void main(){v=b;vec2 p=(a-s.xy)/s.z;gl_Position=vec4(p.x,-p.y,0,1);}');
      add(gl.FRAGMENT_SHADER, '#version 300 es\nprecision mediump float;in vec2 v;uniform sampler2D t;out vec4 o;void main(){o=texture(t,v);}');
      gl.bindAttribLocation(p, 0, 'a'); gl.bindAttribLocation(p, 1, 'b'); gl.linkProgram(p); gl.useProgram(p); faceNet.shown = gl.getUniformLocation(p, 's');
      gl.enable(gl.BLEND); gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA); gl.canvas.addEventListener('webglcontextlost', () => { faceNet.gl = null; });
    }
  }
  if (gl) {
    const from = new Float32Array(at.length), order = []; let i = 0;
    for (let r = 0; r <= cells; r++) for (let c = 0; c <= cells; c++) { from[i++] = c / cells; from[i++] = r / cells; if (r < cells && c < cells) { const k = r * (cells + 1) + c; order.push(k, k + 1, k + cells + 1, k + 1, k + cells + 2, k + cells + 1); } }
    kit = { way: gl.createVertexArray(), spots: gl.createBuffer(), skin: gl.createTexture(), count: order.length }; gl.bindVertexArray(kit.way);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ARRAY_BUFFER, from, gl.STATIC_DRAW); gl.enableVertexAttribArray(1); gl.vertexAttribPointer(1, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ARRAY_BUFFER, kit.spots); gl.bufferData(gl.ARRAY_BUFFER, at.byteLength, gl.DYNAMIC_DRAW); gl.enableVertexAttribArray(0); gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindBuffer(gl.ELEMENT_ARRAY_BUFFER, gl.createBuffer()); gl.bufferData(gl.ELEMENT_ARRAY_BUFFER, new Uint16Array(order), gl.STATIC_DRAW);
    gl.bindTexture(gl.TEXTURE_2D, kit.skin); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, true); gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, picture); gl.generateMipmap(gl.TEXTURE_2D);
    for (const [k, v] of [[gl.TEXTURE_MIN_FILTER, gl.LINEAR_MIPMAP_LINEAR], [gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE], [gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE]]) gl.texParameteri(gl.TEXTURE_2D, k, v);
  }
  /* shown: the middle and the reach of what is seen. size: in points of the screen. */
  return (c, move, shown, size) => {
    gl = faceNet.gl; if (!gl || !kit) { c.drawImage(picture, box[0], box[1], box[2], box[3]); return false; }
    let i = 0; for (let r = 0; r <= cells; r++) for (let q = 0; q <= cells; q++) { const p = move(box[0] + box[2] * q / cells, box[1] + box[3] * r / cells); at[i++] = p[0]; at[i++] = p[1]; }
    const page = gl.canvas; if (page.width !== size) page.width = page.height = size;
    gl.viewport(0, 0, size, size); gl.clearColor(0, 0, 0, 0); gl.clear(gl.COLOR_BUFFER_BIT); gl.uniform3f(faceNet.shown, shown[0], shown[1], shown[2]);
    gl.bindVertexArray(kit.way); gl.bindBuffer(gl.ARRAY_BUFFER, kit.spots); gl.bufferSubData(gl.ARRAY_BUFFER, 0, at); gl.bindTexture(gl.TEXTURE_2D, kit.skin); gl.drawElements(gl.TRIANGLES, kit.count, gl.UNSIGNED_SHORT, 0);
    c.drawImage(page, shown[0] - shown[2], shown[1] - shown[2], shown[2] * 2, shown[2] * 2); return true;
  };
}
function facePuppet(rig, pictures) {
  const body = faceNet(pictures.body, rig.body, 64), friend = rig.friend && faceNet(pictures.friend, rig.friend.body, 24);
  const path = (c, points, close) => { c.beginPath(); points.forEach((p, i) => i ? c.lineTo(p[0], p[1]) : c.moveTo(p[0], p[1])); if (close) c.closePath(); };
  const curve = (a, m, b) => Array.from({ length: 15 }, (_, i) => { const t = i / 14, u = 1 - t; return [a[0] * u * u + m[0] * 2 * t * u + b[0] * t * t, a[1] * u * u + m[1] * 2 * t * u + b[1] * t * t]; });
  const line = (c, points, color, w, close) => { path(c, points, close); c.strokeStyle = color; c.lineWidth = w; c.stroke(); }, fill = (c, points, color) => { path(c, points, true); c.fillStyle = color; c.fill(); };
  const oval = (c, x, y, w, h) => { c.beginPath(); c.ellipse(x + w / 2, y + h / 2, w / 2, h / 2, 0, 0, Math.PI * 2); };
  function eye(c, pose, e) {
    const shut = e.right ? Math.max(pose.shut, pose.wink) : pose.shut; if (shut < .04) return;
    const middle = (e.start[0] + e.end[0]) / 2, high = e.bottom - e.top, edgeAt = (y) => curve(e.start, [middle, y], e.end).map((p) => pose.move(p[0], p[1])), edge = edgeAt(e.top + high * shut * .86), crease = edgeAt(e.top + high * (.05 + .12 * shut));
    c.save(); path(c, e.lens.map((p) => pose.move(p[0], p[1])), true); c.clip();
    const covered = faceLimit((shut - .7) / .25, 0, 1); if (covered > 0) { c.globalAlpha = covered; fill(c, edge.concat(edgeAt(e.bottom + 14).reverse()), e.lid[2]); c.globalAlpha = 1; }
    const low = Math.max(...edge.map((p) => p[1])), paint = c.createLinearGradient(0, low - 62, 0, low), lid = edgeAt(e.top - 34).concat(edge.slice().reverse()); e.lid.forEach((k, i) => paint.addColorStop(i / 2, k));
    fill(c, lid, paint); line(c, lid, paint, 5, true); line(c, crease.slice(2, -2), e.line, 2.5); fill(c, edge.concat(edge.map((p, i) => [p[0], p[1] - 9 * Math.sin(Math.PI * i / 14)]).reverse()), e.lash); line(c, edge, e.lash, 3.5);
    for (let i = 0; i < 3; i++) { const a = edge[Math.abs((e.right ? 14 : 0) - 1 - i * 2)]; line(c, [a, [a[0] + (e.right ? 1 : -1) * (13 - i * 2), a[1] + 5 + i * 3]], e.lash, 3.5); }
    c.restore();
  }
  function mouth(c, pose) {
    const m = rig.mouth; if (!m || pose.drop < 2) return; const dark = m.line || '#0C1A0E';
    const upper = m.lips.map((p) => pose.move(p[0], p[1])), lower = upper.map((p, i) => { const t = i / (upper.length - 1); return [p[0], p[1] + pose.drop * Math.pow(4 * t * (1 - t), .75)]; }), hole = upper.concat(lower.slice().reverse());
    fill(c, hole, m.inside || '#3B0D1C'); c.save(); path(c, hole, true); c.clip(); const tongue = lower[lower.length >> 1]; oval(c, tongue[0] - 27, tongue[1] - pose.drop * .36, 54, 30); c.fillStyle = m.tongue || '#A8405A'; c.fill(); c.restore();
    line(c, lower, dark, 3); line(c, upper, dark, 4); if (!m.fang || !m.fang.length) return;
    const gum = m.fang[0][1], fang = m.fang.map((p) => { const a = pose.move(p[0], gum); return [a[0], a[1] + p[1] - gum]; }); fill(c, fang, m.tooth || '#F6DDF0'); line(c, fang, dark, 2, true);
  }
  function small(c, pose, time, shown, size) {
    const f = rig.friend; if (!f || !friend(c, pose.friend, shown, size)) return;
    if (pose.lids) for (const lens of f.eyes || []) {
      const spots = lens.map((p) => pose.friend(p[0], p[1])), xs = spots.map((p) => p[0]), low = Math.max(...spots.map((p) => p[1])) - 6, a = Math.min(...xs) + 3, b = Math.max(...xs) - 3;
      fill(c, spots, f.lid || '#7D8150'); line(c, curve([a, low - 4], [(a + b) / 2, low + 5], [b, low - 4]), f.lash || '#2A0A28', 3);
    }
    if (f.mouth && pose.fmouth > .1) { const h = 13 * pose.fmouth, p = pose.friend(f.mouth[0], f.mouth[1]); oval(c, p[0] - 8, p[1] - h * .3, 16, h); c.fillStyle = '#3B0D1C'; c.fill(); c.strokeStyle = '#0C1A0E'; c.lineWidth = 2.2; c.stroke(); }
    if (f.page && pose.reads > .05) for (let row = 0; row < 4; row++) { const [x, y, apart, long] = f.page, way = (time * 6 + row * .23) % 1; c.globalAlpha = .9 * pose.reads * (1 - way * .6); line(c, [pose.friend(x, y + row * apart), pose.friend(x + long * way, y + row * apart + 4 * way)], '#fff', 3); c.globalAlpha = 1; }
  }
  /* A round picture in the middle of a place. A small one shows the head only. */
  return (c, x, y, side, e, look, time, round, close) => {
    const shown = close ? rig.close || [512, 512, 484] : [512, 512, 484], k = side / 2 / shown[2], pose = facePose(rig, look, e, time, round), size = Math.ceil(side);
    c.save(); c.translate(x, y); c.scale(k, k); c.translate(-shown[0], -shown[1]); c.lineCap = c.lineJoin = 'round'; c.imageSmoothingQuality = 'high'; c.beginPath(); c.arc(shown[0], shown[1], shown[2], 0, Math.PI * 2); c.clip();
    if (pictures.back) c.drawImage(pictures.back, 0, 0, 1024, 1024);
    if (pose.behind) small(c, pose, time, shown, size);
    if (body(c, pose.move, shown, size)) {
      for (const one of rig.eyes || []) eye(c, pose, one); mouth(c, pose);
      if (e.blush > .02) for (const s of rig.cheeks || []) { const p = pose.move(s[0], s[1]), g = c.createRadialGradient(p[0], p[1], 0, p[0], p[1], s[2]); g.addColorStop(0, 'rgba(255,92,138,' + .34 * Math.min(1, e.blush) + ')'); g.addColorStop(1, 'rgba(255,92,138,0)'); oval(c, p[0] - s[2] * 1.05, p[1] - s[2] * .6, s[2] * 2.1, s[2] * 1.2); c.fillStyle = g; c.fill(); }
      if (rig.tear && e.tear > .02) { const way = time * 2 % 1, p = pose.move(rig.tear[0], rig.tear[1] + 85 * way); faceDrop(c, p[0], p[1], 17, Math.min(1, e.tear) * (1 - way * way)); }
    }
    if (!pose.behind) small(c, pose, time, shown, size);
    c.restore();
  };
}
function faceDrop(c, x, y, d, alpha) { c.fillStyle = 'rgba(125,211,252,' + alpha + ')'; c.beginPath(); c.moveTo(x, y - d); c.quadraticCurveTo(x + d, y + d * .4, x, y + d * .6); c.quadraticCurveTo(x - d, y + d * .4, x, y - d); c.fill(); }
/* One picture. doing: think, talk, tool or nothing. mark: a sign beside a small face for what it does. */
function facePicture(canvas, kind, colorName, e, doing, ms, mark, sign) {
  const box = canvas.getBoundingClientRect(), k = window.devicePixelRatio || 1, W = Math.round(box.width * k), H = Math.round(box.height * k);
  if (!W || !H) return;
  if (canvas.width !== W || canvas.height !== H) { canvas.width = W; canvas.height = H; }
  const c = canvas.getContext('2d'), colors = faceColors(colorName), still = matchMedia('(prefers-reduced-motion: reduce)').matches;
  const t = still ? 0 : ms % 6000 / 6000, sway = Math.sin(t * 4 * Math.PI), w = mark ? H * 1.25 : W, u = Math.min(w / 3, H / 2.4);
  const thinks = doing === 'think', talks = doing === 'talk', near = [.31, .78].find((a) => t >= a && t <= a + .03), shut = still || near === undefined ? 1 : 1 - Math.sin((t - near) / .03 * Math.PI);
  const look = { open: (thinks ? .45 : talks ? .85 : 1) * e.eyes * shut, look: thinks ? Math.sin(t * 6 * Math.PI) : 0,
    mouth: [0, 1, 2, 3, 4].map((i) => talks && !still ? .12 + .22 * Math.abs(Math.sin(ms / 90 + i * 1.7) * Math.sin(ms / 260)) : 0) };
  const beat = still ? 0 : Math.sin(ms / 200), tilt = Math.max(-8, Math.min(8, e.tilt + (thinks ? 3 + sway * 2 : talks ? sway * 1.5 : 0)));
  c.setTransform(1, 0, 0, 1, 0, 0); c.clearRect(0, 0, W, H);
  const puppet = kind === 'character' && FACE_PUPPET.now;
  if (kind === 'picture' && FACE_OWN.now) faceRing(c, w / 2, H / 2, Math.min(w, H), FACE_OWN.now, { ...look, tilt: tilt }, colors, t);
  else if (puppet) puppet(c, w / 2, H / 2, Math.min(w, H), { hide: 0, lean: 0, sleep: 0, behind: 0, ...e }, { ...look, tilt: tilt, works: thinks ? 1 : 0 }, t, still ? 0 : Math.floor(ms / 6000), Math.min(w, H) < 80 * k);
  else {
  c.save();
  c.translate(w / 2 + e.shake * beat * u * .04, H / 2 - Math.abs(e.hop * beat) * u * .08 + e.nod * beat * u * .04 + sway * u * .02); c.rotate(tilt * Math.PI / 180);
  const off = u * .025; c.globalAlpha = .55;
  facePaint(c, kind, e, look, u, -off, 0, colors[1], t); facePaint(c, kind, e, look, u, off, 0, colors[2], t); c.globalAlpha = 1;
  facePaint(c, kind, e, look, u, 0, 0, colors[0], t, true); c.restore();
  }
  if (sign) { c.fillStyle = colors[1]; c.font = Math.round(u * .5) + 'px sans-serif'; c.textAlign = 'center'; c.fillText(sign, Math.min(w - u * .3, w / 2 + u * 1.25), H / 2 - u * .7 + sway * u * .06); }
  if (!mark) return;
  const m = H * .75, x = H * 1.25, y = H * .125; c.lineCap = 'round';
  if (thinks) for (let i = 0; i < 3; i++) {
    const rise = still ? .25 + i * .25 : (t * 4 + i / 3) % 1; c.globalAlpha = Math.sin(rise * Math.PI); c.fillStyle = colors[1];
    c.beginPath(); c.arc(x + m * (.2 + .5 * rise), y + m * (.85 - .7 * rise), m * (.06 + .07 * rise), 0, Math.PI * 2); c.fill();
  } else if (doing === 'tool') for (let i = 0; i < 3; i++) {
    const a = (t * 6 * 360 + i * 120) * Math.PI / 180; c.strokeStyle = colors[1]; c.lineWidth = m * .12; c.beginPath(); c.arc(x + m / 2, y + m / 2, m * .28, a, a + 70 * Math.PI / 180); c.stroke();
  } else {
    const end = m * (.12 + .62 * (still ? .6 : t * 5 % 1)); c.strokeStyle = colors[0]; c.lineWidth = m * .09; c.beginPath(); c.moveTo(x + m * .12, y + m * .62); c.lineTo(x + end, y + m * .62); c.stroke();
    c.fillStyle = colors[1]; c.beginPath(); c.roundRect(x + end + m * .08, y + m * .32, m * .1, m * .4, m * .05); c.fill();
  }
  c.globalAlpha = 1;
}
"""
