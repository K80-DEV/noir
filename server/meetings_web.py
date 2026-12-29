# Meetings: worker, models and page. A part of NOIR: noir.py says how the parts belong together.

# The worker ---

def _mt_step():
    """Works on the oldest meeting that waits. Returns whether there was one."""
    with _gr_db() as db:
        row = db.execute("SELECT id, state FROM meetings WHERE state IN ('waits','sound') ORDER BY state='waits', started LIMIT 1").fetchone()
    if row is None:
        return False
    key, stop = row["id"], threading.Event()
    _mt_now[key] = {"stage": "prepare", "done": 0.0, "stop": stop}
    problem = None
    try:
        writer = _MtWriter(key, stop, lambda stage, done=0.0: _mt_now[key].update(stage=stage, done=done))
        if row["state"] == "sound":        # already written along
            writer.sound()
            meeting = _mt_change(key, lambda m: m.update(state="done"))
            if not _mt_options(meeting["username"])[0]["keep_sound"]:
                with _gr_db() as db:
                    _mt_drop_sound(db, key)
            shutil.rmtree(_mt_folder(key), ignore_errors=True)
        else:
            writer.write()
    except _MtStopped:
        problem = ""
    except _MtError as err:
        problem = str(err)
    except Exception as err:
        log.exception("meeting: writing down failed")
        problem = "Something went wrong on the server (%s)." % type(err).__name__
    finally:
        _mt_now.pop(key, None)
    if problem is not None:
        with contextlib.suppress(_MtError):
            _mt_change(key, lambda m: m.update(state="stopped", problem=problem))
    return True


def _mt_tidy(now=None):
    """The rules of each user for old recordings, and recordings that nobody closed."""
    for key, recording in list(_mt_open.items()):
        if time.monotonic() - recording.seen > _MT_QUIET_S:
            _mt_end(key)
    with _gr_db() as db:
        users = [r[0] for r in db.execute("SELECT DISTINCT username FROM meetings")]
    for username in users:
        for key, whole in _mt_old(username, _mt_options(username)[0], now or time.time()):
            with contextlib.suppress(_MtError):
                _mt_delete(key, only_sound=not whole)


def _mt_old(username, options, now):
    """[(id, whether the text goes too)] of what the rules delete. Without a text there is nothing that could stay, so such a sound does too."""
    if not options["keep_last"] and not options["delete_days"]:
        return []
    with _gr_db() as db:
        rows = db.execute("SELECT id, started, state, kept, data FROM meetings WHERE username=? ORDER BY started DESC", (username,)).fetchall()
    out = []
    for place, row in enumerate(rows):
        old = options["keep_last"] and place >= options["keep_last"] or options["delete_days"] and now - row["started"] > options["delete_days"] * 86400
        if old and not row["kept"] and row["state"] == "done" and (options["delete_text"] or _mt_sound(row["id"]).is_file()):
            out.append((row["id"], options["delete_text"]))
    return out


def _mt_loop():
    tidied = 0.0
    while True:
        _mt_wake.wait(60)
        _mt_wake.clear()
        try:
            if _ha_on() and not _ha_active():
                continue
            if time.monotonic() - tidied > 600 or not tidied:
                tidied = time.monotonic()
                _mt_tidy()
            while _mt_step():
                pass
        except Exception:
            log.exception("meetings")


def _mt_start():
    with _gr_db() as db:
        _mt_tables(db)
        # the recording ended with the program, but what arrived is here
        rows = db.execute("SELECT id FROM meetings WHERE state='records'").fetchall()
    for row in rows:
        _mt_end(row["id"])
    _mt_wake.set()
    threading.Thread(target=_mt_loop, name="meetings", daemon=True).start()


# Getting the models ---

def _mt_load(what, gpu=False):
    if what != "gpu" and what not in _MT_MODELS:
        raise _MtError("There is no such model.")
    with _mt_lock:
        if _mt_loads.get(what, {}).get("error") == "":
            return
        _mt_loads[what] = {"done": 0, "size": sum(f[2] for f in _MT_MODELS[what][2]) if what in _MT_MODELS else 0, "error": ""}
    threading.Thread(target=_mt_load_now, args=(what,), name="speech-model", daemon=True).start()


def _mt_load_now(what):
    state = _mt_loads[what]
    try:
        _MT_HOME.mkdir(parents=True, exist_ok=True, mode=0o755)
        if shutil.disk_usage(_MT_HOME).free < state["size"] + _MT_SERVER_FREE:
            raise _MtError("There is not enough free disk space.")
        if what == "gpu" or what != "whisper" and not _mt_python().is_file():
            _mt_set_up(what == "gpu")
        if what in _MT_MODELS:
            folder = _mt_model_dir(what)
            for name, url, size, sha in _MT_MODELS[what][2]:
                _mt_fetch(url, folder / name, size, sha, state)
            (folder / "ready").write_text("1")
        _mt_loads.pop(what, None)
        log.info("meetings: %s is ready", what)
    except _MtError as err:
        state["error"] = str(err)
    except Exception as err:
        log.warning("meetings: getting %s failed: %s", what, err)
        state["error"] = "It could not be downloaded (%s)." % type(err).__name__


def _mt_set_up(gpu):
    """A Python environment of its own for sherpa-onnx, next to NOIR and not in it."""
    home, new = _MT_HOME / "python", _MT_HOME / "python.new"
    shutil.rmtree(new, ignore_errors=True)
    never = threading.Event()
    try:
        _mt_run([sys.executable, "-m", "venv", str(new)], never, 300, "Setting up Python")
    except _MtError:
        raise _MtError("Python cannot set up an environment for the models. On Debian and Ubuntu, install the package python3-venv and try again.")
    package = ["sherpa-onnx==%s+cuda13.cudnn9.onnxruntime1.32.0" % _MT_SHERPA, "-f", "https://k2-fsa.github.io/sherpa/onnx/cuda.html"] if gpu else ["sherpa-onnx==" + _MT_SHERPA]
    _mt_run([str(new / "bin" / "python"), "-m", "pip", "install", "-q", "--disable-pip-version-check", "--no-cache-dir", "--only-binary=:all:", "numpy", *package],
            never, 1800, "Installing sherpa-onnx")
    _mt_run([str(new / "bin" / "python"), "-I", "-c", "import numpy, sherpa_onnx"], never, 120, "Starting sherpa-onnx")
    shutil.rmtree(home, ignore_errors=True)
    os.rename(new, home)
    if gpu:
        (_MT_HOME / "gpu").write_text("1")
    else:
        (_MT_HOME / "gpu").unlink(missing_ok=True)


def _mt_fetch(url, target, size, sha, state):
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    if target.is_file() and target.stat().st_size == size:
        state["done"] += size
        return
    part, digest = target.with_name(target.name + ".part"), hashlib.sha256()
    before = state["done"]
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "NOIR"}), timeout=60) as source, open(part, "wb") as out:
        while True:
            block = source.read(1 << 20)
            if not block:
                break
            digest.update(block)
            out.write(block)
            state["done"] += len(block)
            if state["done"] - before > size:
                break
    if state["done"] - before != size or digest.hexdigest() != sha:
        part.unlink(missing_ok=True)
        raise _MtError("The file %s did not arrive as expected, so it was not used." % target.name)
    os.replace(part, target)


# The page ---

def _mt_admin(u):
    return u["role"] in ("owner", "admin")


def _mt_show(meeting):
    """A meeting for the page, without how the voices sound."""
    now, recording = _mt_now.get(meeting["id"]), _mt_open.get(meeting["id"])
    out = {k: meeting[k] for k in ("id", "title", "started", "length", "state", "problem", "by", "expected", "language", "turns", "people", "marks")}
    out.update(kept=bool(meeting["kept"]), sound=_mt_sound(meeting["id"]).is_file())
    if now:
        out.update(state="works", stage=now["stage"], done=round(now["done"], 3))
    if recording:
        out.update(size=recording.size, problem=recording.problem, live=recording.live is not None)
    return out


def _mt_list(username):
    with _gr_db() as db:
        rows = db.execute("SELECT * FROM meetings WHERE username=? ORDER BY started DESC", (username,)).fetchall()
    out = []
    for row in rows:
        meeting = _mt_show(_mt_row(row))
        turns = meeting.pop("turns")
        meeting["people"] = [p["name"] for p in meeting["people"] if p["name"]] or len(meeting["people"])
        meeting["text"] = " ".join(t[3] for t in turns[:3])[:160]
        out.append(meeting)
    return out


def _mt_settings_view(u):
    options, words = _mt_options(u["username"])
    return {"options": options, "words": words, "voices": _mt_known(u["username"], prints=False), "ears": _mt_ears(u["username"]), "admin": _mt_admin(u),
            "extras": {k: {"title": _MT_MODELS[k][0], "note": _MT_MODELS[k][1], "ready": _mt_has(k) and _mt_python().is_file(),
                           "size": sum(f[2] for f in _MT_MODELS[k][2])} for k in ("voices", "noise")},
            "loads": _mt_loads if _mt_admin(u) else {}, "gpu": (_MT_HOME / "gpu").is_file(), "nvidia": bool(shutil.which("nvidia-smi")),
            "family": _family_source(u["username"])[1]}


def _mt_name(meeting, who):
    person = next((p for p in meeting["people"] if p["id"] == who), None)
    return "" if person is None else person["name"] or "Person %d" % who


def _mt_clock(ms):
    s = ms // 1000
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60) if s >= 3600 else "%d:%02d" % (s // 60, s % 60)


def _mt_text(meeting, kind):
    """The transcript as Markdown, text or subtitles."""
    if kind == "srt":
        out, number = [], 0
        stamp = lambda ms: "%02d:%02d:%02d,%03d" % (ms // 3600000, ms // 60000 % 60, ms // 1000 % 60, ms % 1000)
        for a, b, who, text in meeting["turns"]:
            parts, rest = [], re.sub(r"\s+", " ", text).strip()
            while len(rest) > 84:
                cut = max(rest.rfind(c, 28, 84) for c in ".?!。？！") + 1 or rest.rfind(" ", 1, 84) + 1 or 84
                parts.append(rest[:cut].strip())
                rest = rest[cut:].strip()
            parts += [rest] if rest else []
            total, said, name = sum(map(len, parts)) or 1, 0, _mt_name(meeting, who)
            for part in parts:
                number += 1
                start = a + (b - a) * said // total
                said += len(part)
                out.append("%d\n%s --> %s\n%s%s\n" % (number, stamp(start), stamp(a + (b - a) * said // total), name + ": " if name else "", part))
        return "\n".join(out)
    bold, marks, out = "**" if kind == "md" else "", sorted(meeting["marks"]), []
    title = meeting["title"] or "Meeting"
    when = datetime.fromtimestamp(meeting["started"]).strftime("%Y-%m-%d %H:%M")
    people = [_mt_name(meeting, p["id"]) for p in meeting["people"]]
    out += [("# " if kind == "md" else "") + title, "%s, %s%s" % (when, _mt_clock(meeting["length"]), ". " + ", ".join(people) if people else "")]
    for a, b, who, text in meeting["turns"]:
        while marks and marks[0] < b:
            out.append("%s%s Marked%s" % (bold, _mt_clock(marks.pop(0)), bold))
        name = _mt_name(meeting, who)
        out.append("%s%s%s%s %s" % (bold, _mt_clock(a) + " " if name else _mt_clock(a), name + ":" if name else "", bold, text))
    return "\n\n".join(out) + "\n"


def _mt_send_sound(h, key):
    """The sound, also in pieces: browsers ask for those to jump to a place."""
    path = _mt_sound(key)
    try:
        source = open(path, "rb")
    except OSError:
        return h._json(404, {"error": "The sound of this meeting is gone."})
    with source:
        size = os.fstat(source.fileno()).st_size
        start, end = 0, size - 1
        wish = re.fullmatch(r"bytes=(\d*)-(\d*)", h.headers.get("Range") or "")
        if wish and (wish[1] or wish[2]):
            start = int(wish[1]) if wish[1] else max(0, size - int(wish[2]))
            end = min(int(wish[2]), end) if wish[1] and wish[2] else end
            if start > end:
                h.send_response(416)
                h.send_header("Content-Range", "bytes */%d" % size)
                h.send_header("Content-Length", "0")
                return h.end_headers()
        h.send_response(206 if wish else 200)
        h.send_header("Content-Type", "audio/mp4")
        h.send_header("Accept-Ranges", "bytes")
        h.send_header("Content-Length", str(end - start + 1))
        if wish:
            h.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        h.end_headers()
        source.seek(start)
        left = end - start + 1
        while left > 0:
            block = source.read(min(left, 1 << 18))
            if not block:
                h.close_connection = True
                return None
            h.wfile.write(block)
            left -= len(block)


def _mt_route_get(h, u, path):
    if _is_share_principal(u["username"]):
        return h._json(403, {"error": "Guests cannot use meetings."})
    try:
        if not path:
            return h._json(200, {"meetings": _mt_list(u["username"]), "ready": bool(_mt_options(u["username"])[0]["ear"])})
        if path == "settings":
            return h._json(200, _mt_settings_view(u))
        key, _, what = path.partition("/")
        meeting = _mt_get(key, u["username"])
        if not what:
            return h._json(200, _mt_show(meeting))
        if what == "sound":
            return _mt_send_sound(h, key)
        kind = {"text.md": "md", "text.txt": "txt", "text.srt": "srt"}.get(what)
        if kind:
            body = _mt_text(meeting, kind).encode()
            h.send_response(200)
            h.send_header("Content-Type", "text/plain; charset=utf-8")
            h.send_header("Content-Length", str(len(body)))
            h.send_header("Content-Disposition", 'attachment; filename="%s"' % _cd_filename((meeting["title"] or "meeting") + "." + kind))
            h.end_headers()
            return h.wfile.write(body)
        return h._json(404, {"error": "not found"})
    except _MtError as err:
        return h._json(404, {"error": str(err)})


def _mt_route_post(h, u, path, query):
    """Everything the page changes. The sound comes as it is, everything else as JSON."""
    username = u["username"]
    if _is_share_principal(username):
        h.close_connection = True
        return h._json(403, {"error": "Guests cannot use meetings."})
    try:
        if path == "add":
            return _mt_add(h, username, query)
        if path == "sound":
            data = h._read_body(8 * 1024 * 1024)
            if data is None:
                return None
            _mt_get(query.get("id"), username)
            recording = _mt_open.get(query["id"])
            if recording is None:
                return h._json(410, {"error": "This recording is already closed."})
            at = query.get("at", "")
            return h._json(200, {"size": recording.add(int(at) if re.fullmatch(r"\d{1,15}", at) else -1, data)})
        body = h._json_object_body(1024 * 1024)
        if body is None:
            return None
        action = _MT_ACTIONS.get(path)
        if action is None:
            return h._json(404, {"error": "not found"})
        with _mt_lock:
            answer = action(u, body)
        return h._json(200, answer or {"ok": True})
    except _MtError as err:
        return h._json(400, {"error": str(err)})


def _mt_word(value, most=200):
    value = re.sub(r"\s+", " ", value).strip() if isinstance(value, str) else ""
    if len(value) > most:
        raise _MtError("This is too long.")
    return value


def _mt_expected(body):
    count = body.get("expected")
    if count is not None and (not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 50):
        raise _MtError("The number of people has to be between 1 and 50.")
    return count


def _mt_add(h, username, query):
    """Takes in a recording of a past meeting."""
    try:
        size = int(h.headers.get("Content-Length") or "")
    except ValueError:
        size = 0
    if not 0 < size <= UPLOAD_MAX_BYTES:
        return h._upload_refuse(None, 413, "The file is too large. This server takes up to %d MB." % (UPLOAD_MAX_BYTES >> 20) if size > 0 else "The file is empty.")
    if shutil.disk_usage(STATE).free < size + _MT_SERVER_FREE:
        return h._upload_refuse(None, 507, "This server has not enough free disk space.")
    started = query.get("at", "")
    meeting = _mt_new(username, _mt_word(query.get("title", "")[:200]), "comes", min(int(started) / 1000, time.time()) if re.fullmatch(r"\d{10,14}", started) else None)
    source = _F22Body(h, size)
    _deadline_arm(h.connection, 60.0 + size / 65536.0)
    try:
        with open(_mt_folder(meeting["id"]) / "raw", "wb") as out:
            shutil.copyfileobj(source, out, 1 << 18)
        if source.left:
            raise OSError
    except (OSError, ValueError):
        _mt_delete(meeting["id"])
        h.close_connection = True
        return h._json(400, {"error": "The file did not arrive completely."})
    finally:
        _deadline_disarm(h.connection)
    options = _mt_options(username)[0]
    _mt_change(meeting["id"], lambda m: m.update(state="waits" if options["auto"] and options["ear"] else "new"))
    _mt_wake.set()
    return h._json(200, {"id": meeting["id"]})


def _mt_do_start(u, body):
    username = u["username"]
    if _ha_on() and not _ha_active():
        raise _MtError("This server is the standby of the pair.")
    if sum(1 for r in _mt_open.values() if r.username == username) >= 2 or len(_mt_open) >= 8:
        raise _MtError("Too many recordings are running at once.")
    options = _mt_options(username)[0]
    meeting = _mt_new(username, _mt_word(body.get("title")), "records")
    _mt_open[meeting["id"]] = _MtRecording(meeting["id"], username, options["live"] and bool(options["ear"]))
    return {"id": meeting["id"], "live": options["live"] and bool(options["ear"])}


def _mt_do_stop(u, body):
    key = _mt_get(body.get("id"), u["username"])["id"]
    if key in _mt_open:
        threading.Thread(target=_mt_end, args=(key,), name="meeting-end", daemon=True).start()


def _mt_do_mark(u, body):
    at = body.get("at")
    if not isinstance(at, int) or not 0 <= at < 10 ** 9:
        raise _MtError("This is no time.")
    _mt_change(body.get("id"), lambda m: m.update(marks=sorted({*m["marks"], at})[:500]), u["username"])


def _mt_do_rename(u, body):
    title = _mt_word(body.get("title"))
    _mt_change(body.get("id"), lambda m: m.update(title=title), u["username"])


def _mt_do_keep(u, body):
    _mt_change(body.get("id"), lambda m: m.update(kept=int(body.get("keep") is True)), u["username"])


def _mt_person(meeting, number):
    person = next((p for p in meeting["people"] if p["id"] == number), None)
    if person is None:
        raise _MtError("This person is not in the meeting.")
    return person


def _mt_do_person(u, body):
    """A name for a voice, and whether NOIR remembers how it sounds."""
    username, name = u["username"], _mt_word(body.get("name"), 60)

    def change(meeting):
        person = _mt_person(meeting, body.get("person"))
        person.update(name=name, said=False)
        if body.get("remember") is True:
            one = meeting["prints"].get(str(person["id"]))
            if not name or not one:
                raise _MtError("NOIR needs a name and a few seconds of this voice to remember it." if name else "First enter a name.")
            heard = sum(b - a for a, b, who, _ in meeting["turns"] if who == person["id"])
            person["voice"] = _mt_remember(username, name, _mt_unpack(one), heard)
        elif person.get("voice") and all(v["id"] != person["voice"] or v["name"] != name for v in _mt_known(username, prints=False)):
            person["voice"] = None
    _mt_change(body.get("id"), change, username)


def _mt_do_merge(u, body):
    """Two voices are one person."""
    def change(meeting):
        old, new = _mt_person(meeting, body.get("person")), _mt_person(meeting, body.get("to"))
        if old is new:
            raise _MtError("These are the same person already.")
        prints = meeting["prints"]
        a, b = prints.pop(str(old["id"]), None), prints.get(str(new["id"]))
        meeting["corrections"].append({"from": old["id"], "to": new["id"], "same": True, "start": 0, "end": 0,
                                       "alike": _mt_alike(_mt_unpack(a), _mt_unpack(b)) if a and b else None})
        if not new["name"]:
            new.update(name=old["name"], voice=old.get("voice"), said=old.get("said", False))
        for turn in meeting["turns"]:
            if turn[2] == old["id"]:
                turn[2] = new["id"]
        meeting["people"].remove(old)
        meeting["turns"] = _mt_join(meeting["turns"])
    _mt_change(body.get("id"), change, u["username"])


def _mt_do_turn(u, body):
    """Corrects the text of one passage, or whose it was."""
    username = u["username"]
    options, words = _mt_options(username)

    def change(meeting):
        turn = next((t for t in meeting["turns"] if t[0] == body.get("start")), None)
        if turn is None:
            raise _MtError("This passage has just changed. Try again.")
        if "text" in body:
            text = body["text"].strip() if isinstance(body["text"], str) else ""
            if len(text) > 20000:
                raise _MtError("This is too long.")
            new = _mt_fixes(turn[3], text) if options["learn"] else []
            if not text:
                meeting["turns"].remove(turn)
            else:
                turn[3] = text
            if new:
                _mt_save_options(username, options, _mt_learn(words, new))
                for other in meeting["turns"]:
                    if other is not turn:
                        other[3] = _mt_fix(other[3], new)
        if "person" in body:
            number = body["person"]
            if number == 0:
                number = max([p["id"] for p in meeting["people"]] + [0]) + 1
                meeting["people"].append({"id": number, "name": _mt_word(body.get("name"), 60), "voice": None})
            _mt_person(meeting, number)
            if turn[2] != number:
                if turn[2] is not None:
                    meeting["corrections"].append({"from": turn[2], "to": number, "same": False, "start": turn[0], "end": turn[1], "alike": None})
                turn[2] = number
    _mt_change(body.get("id"), change, username)
    return _mt_show(_mt_get(body.get("id")))


def _mt_do_again(u, body):
    """Writes everything down again, or goes on where it stopped."""
    username, expected = u["username"], _mt_expected(body)

    def change(meeting):
        if not _mt_options(username)[0]["ear"]:
            raise _MtError("First choose what writes down your meetings, in the options.")
        if meeting["state"] in ("records", "waits", "sound", "comes") or meeting["id"] in _mt_now:
            raise _MtError("NOIR is already working on it.")
        if not _mt_sound(meeting["id"]).is_file() and not any((_mt_folder(meeting["id"]) / n).is_file() for n in ("raw", "sound.pcm")):
            raise _MtError("The sound of this meeting is gone.")
        meeting.update(state="waits", problem="", expected=expected)
    _mt_change(body.get("id"), change, username)
    _mt_wake.set()


def _mt_do_halt(u, body):
    key = _mt_get(body.get("id"), u["username"])["id"]
    if key in _mt_now:
        _mt_now[key]["stop"].set()
    else:
        _mt_change(key, lambda m: m.update(state="stopped" if m["state"] == "waits" else m["state"]))


def _mt_do_delete(u, body):
    _mt_delete(_mt_get(body.get("id"), u["username"])["id"], body.get("only_sound") is True)


def _mt_do_settings(u, body):
    username = u["username"]
    options, words = _mt_options(username)
    new = _mt_check_options(options, body)
    if new["ear"] and new["ear"] != options["ear"] and "model" not in body:
        new["model"] = ""
    if new["ear"] not in ("", options["ear"]) and not re.fullmatch(r"local:(parakeet|sense|qwen3)|whisper:[\w.-]+|cloud:(%s)|own" % "|".join(_MT_CLOUD), new["ear"]):
        raise _MtError("There is no such model.")
    key, service = body.get("key"), new["ear"].partition(":")[2] if new["ear"].startswith("cloud:") else "meetings" if new["ear"] == "own" else None
    if isinstance(key, str) and key.strip() and service:
        key = key.strip()
        if len(key) > 500 or not key.isascii() or not key.isprintable():
            raise _MtError("This does not look like an API key.")
        if service != "meetings" and _family_source(username)[1]:
            raise _MtError("Your account uses the keys of the owner.")
        set_setting("model_key_" + service, key, username)
    if new["ear"] == "own" and username != DAEMON_OWNER and new["url"] and _custom_base_blocked(new["url"]):
        raise _MtError("Only the owner can use servers in the local network.")
    if new["ear"] == "own" and new["url"] != options["url"] and not (isinstance(key, str) and key.strip()):
        set_setting("model_key_meetings", "", username)       # a saved key never goes to another address
    _mt_save_options(username, new, words)
    return _mt_settings_view(u) | {"would_delete": len(_mt_old(username, new, time.time())) if body.get("ask") else 0}


def _mt_do_ask_tidy(u, body):
    """How many meetings new rules would delete right now, so that the page can ask first."""
    options = _mt_check_options(_mt_options(u["username"])[0], body)
    return {"count": len(_mt_old(u["username"], options, time.time())), "text": options["delete_text"]}


def _mt_do_forget(u, body):
    username = u["username"]
    if "voice" in body:
        with _gr_db() as db:
            db.execute("DELETE FROM meeting_voices WHERE id=? AND username=?", (str(body["voice"]), username))
    else:
        options, words = _mt_options(username)
        _mt_save_options(username, options, [w for w in words if w[0] != body.get("word")])
    return _mt_settings_view(u)


def _mt_do_load(u, body):
    if not _mt_admin(u):
        raise _MtError("Only an admin can download models.")
    _mt_load(body.get("what"))
    return _mt_settings_view(u)


_MT_ACTIONS = {"start": _mt_do_start, "stop": _mt_do_stop, "mark": _mt_do_mark, "rename": _mt_do_rename, "keep": _mt_do_keep, "person": _mt_do_person,
               "merge": _mt_do_merge, "turn": _mt_do_turn, "again": _mt_do_again, "halt": _mt_do_halt, "delete": _mt_do_delete, "settings": _mt_do_settings,
               "tidy": _mt_do_ask_tidy, "forget": _mt_do_forget, "load": _mt_do_load}


WEB_UI_MEETINGS = _web("meetings.html", HELP_CSS=HELP_CSS)


WEB_UI_NOTEBOOK = r'''<!DOCTYPE html>
<html lang="en" data-theme="neon"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<base href="/noir/">
<title>NOIR // Notebook</title>
<script>try{document.documentElement.dataset.theme=localStorage.getItem("cairn-theme")||"neon";}catch(e){}</script>
''' + HELP_CSS + r'''<style>
header{display:flex;gap:12px;align-items:center;padding:10px 14px;border-bottom:1px solid var(--border);position:sticky;top:0;background:var(--bg);z-index:3}
header a{color:var(--dim);text-decoration:none;font-size:14px}main{max-width:820px;margin:0 auto;padding:16px 16px 60px}
button,select,input,textarea{background:var(--surface);color:var(--text);border:1px solid var(--border);border-radius:10px;padding:9px 12px;font:inherit;font-size:14px;min-height:42px}
button{cursor:pointer}button.main{background:var(--accent);color:var(--bg);border-color:var(--accent);font-weight:600}
:is(button,input,textarea,select,summary,a):focus-visible{outline:2px solid var(--accent);outline-offset:2px}
input[type=checkbox]{accent-color:var(--accent);width:18px;height:18px;min-height:0;flex:none;margin-top:3px}
label.c{display:flex;gap:10px;margin:10px 0}label.c small,.hint{color:var(--dim);font-size:13px;display:block}textarea{width:100%;box-sizing:border-box}
.n{display:flex;gap:8px;align-items:flex-start;border-top:1px solid var(--border);padding:9px 0}.n p{flex:1;margin:0;overflow-wrap:anywhere}.n button{min-height:36px;padding:5px 10px}
.row{display:flex;gap:8px;flex-wrap:wrap;margin:10px 0;align-items:center}.err{color:#ff5c6c}section{border:1px solid var(--border);border-radius:14px;padding:14px 16px;margin:14px 0;background:var(--surface)}
section :is(input,select,textarea,button:not(.main)){background:var(--bg)}h2{margin:0 0 6px;font-size:17px}input[type=number]{width:90px}.o p{font-size:13.5px}
</style></head><body><header><a href=".">&larr; Chat</a><b>Notebook of this chat</b></header>
<main><p class="hint">When a long chat is summed up, what must last is written down here word for word. Your agent reads it along with the summary and can open all older messages. You can correct every line. <a href="help/notebook">How it works</a></p>
<p class="err" id="err" role="alert"></p><section id="opt"></section><section><h2>Lines</h2><div id="notes"></div><div class="row"><select id="kind" aria-label="Kind"></select><input id="text" maxlength="400" placeholder="Add a line" aria-label="New line" style="flex:1;min-width:180px"><button class="main" id="add">Add</button></div></section>
<section class="o"><h2>Tool calls</h2><p class="hint">Stored with every answer, newest first.</p><div id="calls"></div></section></main>
<script>
const $=i=>document.getElementById(i),conv=new URLSearchParams(location.search).get('conv')||'';let D=null;
function el(t,c,x){const e=document.createElement(t);if(c)e.className=c;if(x!==undefined)e.textContent=x;return e}
async function api(b){const r=await fetch('api/notebook'+(b?'':'?conv='+encodeURIComponent(conv)),b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(Object.assign({conv},b))}:{});if(r.status===401){location.href='login';throw Error('')}const d=await r.json().catch(()=>({}));if(!r.ok)throw Error(d.error||'That did not work.');return d}
async function run(b){$('err').textContent='';try{if(!conv)throw Error();D=await api(b);draw()}catch(e){$('err').textContent=conv?e.message:'Open a chat first, then choose Notebook in its menu.'}for(const s of document.querySelectorAll('section'))s.hidden=!D}
function edit(n,row){row.textContent='';const t=el('textarea');t.value=n.text;t.maxLength=400;t.setAttribute('aria-label','Text');const k=$('kind').cloneNode(true);k.id='';k.value=n.kind;const s=el('button','main','Save'),x=el('button','','Cancel');s.onclick=()=>run({id:n.id,text:t.value,kind:k.value});x.onclick=draw;const b=el('div','row');b.append(k,s,x);const box=el('div');box.style.flex='1';box.append(t,b);row.append(box);t.focus()}
function draw(){const o=D.options,s=$('opt');s.textContent='';s.append(el('h2','',"This chat's own settings"));
 for(const [k,t,h] of [['on','Keep a notebook','Lines, tool calls and the look back for your agent'],['early','Sum up early, in the background','Then you do not wait for it in the middle of a chat']]){const l=el('label','c'),i=el('input'),p=el('span','',t);i.type='checkbox';i.checked=o[k];i.onchange=()=>run({options:{[k]:i.checked}});p.append(el('small','',h));l.append(i,p);s.append(l)}
 for(const [k,t,m] of [['tools','Tool calls that go along with the summary',500],['thinking','Answers whose thinking your agent may look at again',200]]){const l=el('label','row',t+' '),i=el('input');i.type='number';i.min=0;i.max=m;i.value=o[k];i.onchange=()=>run({options:{[k]:Math.round(+i.value)}});l.append(i);s.append(l)}
 s.append(el('p','hint','For anything older, your agent searches the messages of the chat.'));
 if(D.own){const b=el('button','','Use my usual settings');b.onclick=()=>run({options:null});s.append(b)}
 if(!$('kind').options.length)for(const [k,t] of Object.entries(D.kinds)){const p=el('option','',t);p.value=k;$('kind').append(p)}
 const N=$('notes');N.textContent='';if(!D.notes.length)N.append(el('p','hint','Nothing yet. Lines are added when the chat is summed up for the first time.'));
 for(const [k,t] of Object.entries(D.kinds)){const of=D.notes.filter(n=>n.kind===k);if(!of.length)continue;N.append(el('h3','',t));for(const n of of){const r=el('div','n'),p=el('p','',n.text);if(n.gone){p.style.textDecoration='line-through';p.style.opacity=.6}const e=el('button','','Edit'),x=el('button','','Delete');e.onclick=()=>edit(n,r);x.onclick=()=>run({id:n.id,delete:true});r.append(p,e,x);N.append(r)}}
 const C=$('calls');C.textContent='';if(!D.calls.length)C.append(el('p','hint','None in this chat.'));for(const c of D.calls){const d=el('details'),q=el('summary','',c.name+' · '+new Date(c.ts*1000).toLocaleString());const a=el('pre','',c.arguments+'\n\n'+c.result);a.style.whiteSpace='pre-wrap';a.style.overflowWrap='anywhere';d.append(q,a);C.append(d)}}
$('add').onclick=()=>{const t=$('text').value.trim();if(t)run({text:t,kind:$('kind').value}).then(()=>{$('text').value=''})};
$('text').onkeydown=e=>{if(e.key==='Enter')$('add').click()};run();
</script></body></html>'''


def _lg_view(username, conv_id):
    with sqlite3.connect(DB_PATH, timeout=DB_WAIT) as db:
        row = db.execute("SELECT notebook FROM conversations WHERE id=? AND user_id=?", (conv_id, username)).fetchone()
    if row is None:
        return None
    return {"options": _lg_options(username, conv_id), "own": bool(row[0]), "kinds": _LG_KINDS, "notes": _lg_notes(conv_id, gone=True),
            "calls": [{"message": m, "ts": ts, "name": n, "arguments": a[:1000], "result": r[:2000]} for m, ts, n, a, r in reversed(_lg_calls(conv_id, 50))]}


HELP_INDEX.append(("notebook", "Long chats and the notebook", "how a chat goes on without end, what your agent keeps, and how to make it faster"))
HELP_BODIES["notebook"] = """
<p>A model can only read so much at once. When a chat gets longer, NOIR lets a model sum up the older part and keeps the newest messages as they are. Nothing is deleted: you still see the whole chat.</p>
<h2>The notebook</h2>
<p>A summary of a summary slowly forgets. So the model also writes down what must last, line by line: facts, decisions, people, files and open tasks. These lines are not written anew each time. If one is no longer true, it is crossed out. Your agent also gets a short list of what it did with its tools.</p>
<p>If your agent is unsure, it uses the tool <b>look_back</b>. It opens the notebook, every tool call, its earlier thinking and the original messages of this chat.</p>
<p>To read or correct the notebook, open the button with the sliders below the chat and choose <b>Notebook of this chat</b>. How far back tool calls and thinking go can be set there for each chat, and for all chats under <b>Settings &rarr; AI model &rarr; Long chats</b>.</p>
<h2>Faster</h2>
<ul>
<li><b>Sum up early, in the background:</b> it starts after an answer, before the window is full, so you do not wait for it.</li>
<li><b>Another model for it:</b> a small, fast model is often good enough. It must be able to read as much at once as its context window says.</li>
<li><b>Leave out media:</b> pictures and videos make it slow, and your model has usually said what was in them.</li>
</ul>
<h2>What your agent sees of its tools</h2>
<ul>
<li><b>Steps of earlier answers go along:</b> your agent still knows what it has looked up and done, and your own server finds the chat it already knows. When these steps fill a quarter of the window, the older half is left out. With paid services this is off, because it costs tokens.</li>
<li><b>Lookups run side by side.</b> Searches, pages, mail, calendar, files and memories that your agent asks for together run at the same time, up to six, and begin while it is still writing. What changes or sends something waits for its turn, and so does what you want to be asked about. If one takes long, your agent goes on without it, and the result comes to the chat by itself. How long NOIR waits first follows from how fast your model reads and writes at that moment.</li>
<li><b>Long results are cut in the middle,</b> because the beginning and the end usually matter most. Your agent opens or searches the rest with <b>read_more</b>. The rest is kept in memory until NOIR restarts.</li>
<li><b>Many tools of your own servers (MCP):</b> if their descriptions are too long to send with every message, your agent searches for the right one when it needs it.</li>
</ul>
<h2>With your own server</h2>
<p>Strata, llama.cpp and similar servers keep what they have read in a cache, as long as the beginning of the next request is the same. NOIR takes care of that: only summing up changes the beginning. Whether your server really does it, <b>Settings &rarr; AI model &rarr; Test my server</b> finds out in a minute, and NOIR then sets itself up for it. <a href="own-server">What the result means</a>. If you use a different model for it on the same server, it can push the chat out of the cache. Then the first answer afterwards takes longer. With llama.cpp, more slots (<code>--parallel</code>) and a larger cache (<code>--cache-ram</code>) help.</p>
"""
