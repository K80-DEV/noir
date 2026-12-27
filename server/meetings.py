# Meetings: storage, voices, names. A part of NOIR: noir.py says how the parts belong together.

# ─── Meetings ─────────────────────────────────────────────────────────────────
# Records or takes in a recording, writes it down and tells the voices apart. The finished sound is an upload of the
# folder "meeting-<id>", so that backups and a second server hold it. What is being worked on is in state/meetings.
# Speech models run in programs of their own: whisper.cpp, or sherpa-onnx in a Python environment that NOIR sets up.

_MT_WORK = STATE / "meetings"
_MT_HOME = BASE / "speech"          # downloaded models, never part of a backup
_MT_RATE = 16000                    # samples per second, 16 bit, one channel
_MT_MS = _MT_RATE * 2 // 1000       # bytes per millisecond
_MT_ID_RE = re.compile(r"[0-9a-f]{24}")
_MT_QUIET_S = 15 * 60               # a recording that nobody continues is closed after this
_MT_SERVER_FREE = 1024 ** 3
_MT_SHERPA = "2.0.4"
_MT_HF = "https://huggingface.co/%s/resolve/%s/%s"
_MT_SETTINGS = {"ear": "", "model": "", "url": "", "language": "", "voices": "auto", "clean": False, "keep_sound": True, "auto": True,
                "live": True, "learn": True, "keep_last": 0, "delete_days": 0, "delete_text": False, "compute": "auto"}
_mt_lock = threading.RLock()        # changes of a meeting are read, changed and stored under it
_mt_wake = threading.Event()
_mt_now = {}                        # meeting id -> {"stage", "done", "stop"} while it is being written down
_mt_open = {}                       # meeting id -> _MtRecording
_mt_loads = {}                      # download -> {"done", "size", "error"}


class _MtError(Exception):
    """Something the user can read."""


class _MtStopped(Exception):
    pass


# Speech models for this server, the same ones that the app has. The files are checked against these sums.
def _mt_files(repo, revision, *files):
    return tuple((name, _MT_HF % (repo, revision, there or name), size, sha) for name, there, size, sha in files)


_MT_MODELS = {
    "parakeet": ("Parakeet TDT 0.6B v3", "25 European languages. Fast, also without a graphics card.", _mt_files(
        "csukuangfj/sherpa-onnx-nemo-parakeet-tdt-0.6b-v3-int8", "ed5d745623472f97cfc2e6c2916ee248798fc5a8",
        ("encoder.int8.onnx", "", 652282294, "1afbe69c1ffdabee94755f42e4daf1d93549131a3da11356bda84fcef0f2c479"),
        ("decoder.int8.onnx", "", 11845274, "0222a86147299d4dee90edf95b6d13827edb42ad8b7c9cf0b2582f030937c0b5"),
        ("joiner.int8.onnx", "", 6355277, "cbd02f3696e9944970111fb439d9c3fd365a80374565f13f2b9c7007d253fc98"),
        ("tokens.txt", "", 93939, "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d"))),
    "sense": ("SenseVoice Small", "Chinese, Cantonese, Japanese, Korean and English. Small and fast.", _mt_files(
        "csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17", "2365baeacb507f821a0c8120fcee3d484dba7a07",
        ("model.int8.onnx", "", 239233841, "c71f0ce00bec95b07744e116345e33d8cbbe08cef896382cf907bf4b51a2cd51"),
        ("tokens.txt", "", 315894, "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc"))),
    "qwen3": ("Qwen3-ASR 0.6B", "Many languages, and it knows the words you add. Large and slow.", _mt_files(
        "csukuangfj2/sherpa-onnx-qwen3-asr-0.6B-int8-2026-03-25", "68818b2313fe77bd06f6a7c5068ff3ef59d02b8a",
        ("conv_frontend.onnx", "", 44148281, "d22dc4423e0940e49884e903d2ea2f7e5567c14fc1aed97e4e26d6b8f208ef9e"),
        ("encoder.int8.onnx", "", 182491662, "60748d3e6744a57c9c91e1b17424a6c2990567e8adceb0783940c03ed98fa9d9"),
        ("decoder.int8.onnx", "", 755914231, "4f6885be5959ae26af3089d38ee7972c5fafbeeb1cf8d5e76eab6d8b61ca5771"),
        ("tokenizer/merges.txt", "", 1671853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"),
        ("tokenizer/tokenizer_config.json", "", 12487, "4942d005604266809309cabc9f4e9cb89ce855d59b14681fdc0e1cc62ea26c4c"),
        ("tokenizer/vocab.json", "", 2776833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"))),
    "whisper": ("Whisper large-v3-turbo", "About 100 languages. Runs in whisper.cpp, which uses your graphics card if it was built for it.", _mt_files(
        "ggerganov/whisper.cpp", "5359861c739e955e79d9a303bcbc70fb988958b1",
        ("ggml-large-v3-turbo-q5_0.bin", "", 574041195, "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"))),
    # pyannote segmentation 3.0: MIT license, copyright 2022 CNRS. CAM++ from 3D-Speaker: Apache License 2.0.
    "voices": ("Telling voices apart", "Two small models that find out who speaks when, pyannote and CAM++.",
               _mt_files("csukuangfj/sherpa-onnx-pyannote-segmentation-3-0", "9403a6902bb58e3d5ae8c7e77c3422de279db2e0",
                         ("segmentation.onnx", "model.int8.onnx", 1540506, "d582f4b4c6b48205de7e0643c57df0df5615a3c176189be3fc461e9d18827b5d"))
               + _mt_files("csukuangfj/speaker-embedding-models", "7829dca2f727a909e19d85983779c16db91a8f98",
                           ("voice.onnx", "3dspeaker_speech_campplus_sv_zh_en_16k-common_advanced.onnx", 28281165,
                            "53cab20ba8f2eb2f6e2d89ecc18e88ef3222169b61b4419cbc13666744a4574b"))),
    # GTCRN by Rong Xiaobin, MIT license.
    "noise": ("Removing noise", "One small model against fans, traffic and wind, GTCRN.", _mt_files(
        "csukuangfj/speech-enhancement-models", "ccf4b25730940483dbb210d7d251d56e1531d0b4",
        ("gtcrn.onnx", "gtcrn_simple.onnx", 535638, "e77603ac0c23dac3227dd2d7135b3a585cbee2679048aecfa886657d3ae1b534"))),
}

# Services: title, address, key setting, models (the best one for meetings first), what comes back, minutes in one request.
_MT_CLOUD = {
    "elevenlabs": ("ElevenLabs", "https://api.elevenlabs.io/v1", ("scribe_v3",)),
    "deepgram": ("Deepgram", "https://api.deepgram.com/v1", ("nova-3",)),
    "mistral": ("Mistral", "https://api.mistral.ai/v1", ("voxtral-small-transcribe-3", "voxtral-mini-transcribe-3")),
    "gemini": ("Gemini", "https://generativelanguage.googleapis.com/v1beta", ("gemini-3.5-transcribe",)),
    "openai": ("OpenAI", "https://api.openai.com/v1", ("gpt-transcribe", "gpt-4o-transcribe-diarize")),
    "groq": ("Groq", "https://api.groq.com/openai/v1", ("whisper-large-v3", "whisper-large-v3-turbo")),
    "openrouter": ("OpenRouter", "https://openrouter.ai/api/v1", ("openai/whisper-large-v3", "openai/gpt-4o-transcribe-diarize")),
    "together": ("Together", "https://api.together.xyz/v1", ("openai/whisper-large-v3", "nvidia/parakeet-tdt-0.6b-v3")),
    "chutes": ("Chutes", "https://vonkaiser-audiodojo.chutes.ai", ("whisper-large-v3-turbo",)),
}


def _mt_hearing(service, model):
    """(what comes back: "speakers", "times" or "text", the most minutes in one request)"""
    model = model.lower()
    if service in ("deepgram", "elevenlabs"):
        return "speakers", 120
    if service == "gemini":
        return ("speakers", 14) if "transcribe" in model else ("text", 1)
    if "voxtral" in model:
        return "speakers", 60
    if "diarize" in model:
        return "speakers", 20
    if "whisper" in model or service == "own":
        return "times", 10
    return "text", 1


# --- Storage ---

def _mt_tables(db):
    db.execute("CREATE TABLE IF NOT EXISTS meetings (id TEXT PRIMARY KEY, username TEXT NOT NULL, title TEXT NOT NULL, started REAL NOT NULL,"
               " length INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL, kept INTEGER NOT NULL DEFAULT 0, data TEXT NOT NULL)")
    db.execute("CREATE INDEX IF NOT EXISTS meetings_of ON meetings(username, started)")
    db.execute("CREATE TABLE IF NOT EXISTS meeting_voices (id TEXT PRIMARY KEY, username TEXT NOT NULL, name TEXT NOT NULL, heard INTEGER NOT NULL,"
               " print BLOB NOT NULL)")


_MT_EMPTY = {"turns": [], "people": [], "marks": [], "corrections": [], "prints": {}, "expected": None, "problem": "", "by": "", "language": "",
             "ear": None}


def _mt_row(row):
    meeting = dict(_MT_EMPTY, **json.loads(row["data"]))
    meeting.update({k: row[k] for k in ("id", "username", "title", "started", "length", "state", "kept")})
    return meeting


def _mt_get(key, username=None):
    if not _MT_ID_RE.fullmatch(str(key)):
        raise _MtError("This meeting does not exist.")
    with _gr_db() as db:
        row = db.execute("SELECT * FROM meetings WHERE id=?", (key,)).fetchone()
    if row is None or username is not None and row["username"] != username:
        raise _MtError("This meeting does not exist.")
    return _mt_row(row)


def _mt_store(db, meeting):
    data = json.dumps({k: meeting[k] for k in _MT_EMPTY}, ensure_ascii=False)
    db.execute("INSERT INTO meetings (id, username, title, started, length, state, kept, data) VALUES (?,?,?,?,?,?,?,?)"
               " ON CONFLICT(id) DO UPDATE SET title=excluded.title, length=excluded.length, state=excluded.state, kept=excluded.kept, data=excluded.data",
               (meeting["id"], meeting["username"], meeting["title"], meeting["started"], meeting["length"], meeting["state"], int(meeting["kept"]), data))


def _mt_change(key, change, username=None):
    """Reads a meeting, lets [change] change it and stores it, with nobody in between."""
    with _mt_lock:
        meeting = _mt_get(key, username)
        change(meeting)
        with _gr_db() as db:
            _mt_store(db, meeting)
        return meeting


def _mt_new(username, title, state, started=None):
    key = os.urandom(12).hex()
    meeting = dict(copy.deepcopy(_MT_EMPTY), id=key, username=username, title=re.sub(r"\s+", " ", title).strip()[:200],
                   started=started or time.time(), length=0, state=state, kept=0)
    if shutil.disk_usage(STATE).free < _MT_SERVER_FREE:
        raise _MtError("This server has less than 1 GB of free disk space.")
    _mt_folder(key).mkdir(parents=True, mode=0o700, exist_ok=True)
    with _gr_db() as db:
        _mt_store(db, meeting)
    return meeting


def _mt_folder(key):
    return _MT_WORK / key


def _mt_sound(key):
    return UPLOADS_DIR / ("meeting-" + key) / "sound.m4a"


def _mt_drop_sound(db, key):
    db.execute("DELETE FROM attachments WHERE conv_id=?", ("meeting-" + key,))
    shutil.rmtree(_mt_sound(key).parent, ignore_errors=True)


def _mt_delete(key, only_sound=False):
    with _mt_lock:
        meeting = _mt_get(key)
        if only_sound and not meeting["turns"]:
            raise _MtError("There is no text yet, so the sound is all there is.")
        now = _mt_now.get(key)
        if now:
            now["stop"].set()
        recording = _mt_open.pop(key, None)
        if recording:
            recording.close()
        with _gr_db() as db:
            _mt_drop_sound(db, key)
            if not only_sound:
                db.execute("DELETE FROM meetings WHERE id=?", (key,))
        if not only_sound or not now:
            shutil.rmtree(_mt_folder(key), ignore_errors=True)


def _mt_options(username):
    try:
        saved = json.loads(get_setting("meetings", "", username) or "{}")
    except ValueError:
        saved = {}
    return dict(_MT_SETTINGS, **{k: v for k, v in saved.items() if k in _MT_SETTINGS}), saved.get("words") or []


def _mt_save_options(username, options, words):
    set_setting("meetings", json.dumps(dict(options, words=words), ensure_ascii=False), username)


def _mt_check_options(options, body):
    """The new settings, or an error for a value that is none."""
    new = dict(options)
    for key, value in body.items():
        usual = _MT_SETTINGS.get(key)
        if usual is None:
            continue
        if isinstance(usual, bool):
            ok = isinstance(value, bool)
        elif isinstance(usual, int):
            ok = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 36500
        else:
            value = value.strip() if isinstance(value, str) else None
            ok = value is not None and len(value) <= 300 and value.isprintable()
        if key == "voices":
            ok = value in ("auto", "here", "off")
        elif key == "compute":
            ok = value in ("auto", "cpu", "gpu")
        elif key == "language":
            ok = ok and re.fullmatch(r"([a-z]{2,3}(-[A-Za-z0-9]{2,8})?)?", value)
        if not ok:
            raise _MtError("The value for %s is not possible." % key.replace("_", " "))
        new[key] = value
    return new


# --- Voices ---
# The same numbers as in the app. Measured with ten speakers in English and Chinese.

_MT_SAME, _MT_PROBABLY, _MT_BEFORE = 0.65, 0.5, 0.6
_MT_CLEAR, _MT_SHORT, _MT_LONG = 3000, 1500, 30000


def _mt_unit(values):
    size = math.sqrt(sum(x * x for x in values))
    return [x / size for x in values] if size > 0 else None


def _mt_alike(a, b):
    return sum(map(operator.mul, a, b)) if a and b and len(a) == len(b) else 0.0


def _mt_length(spans):
    return sum(b - a for a, b in spans)


def _mt_average(pieces):
    """The average voice of [(spans, print)]. Longer pieces count more, up to a point."""
    total = None
    for spans, one in pieces:
        if one and (total is None or len(total) == len(one)):
            weight = min(_mt_length(spans), _MT_LONG)
            total = [t + x * weight for t, x in zip(total or [0.0] * len(one), one)]
    return _mt_unit(total) if total else None


def _mt_group(pieces, expected=None, same_from=_MT_SAME):
    """Puts the pieces of each person together, the most talkative person first. The most alike groups join first, until
    none are alike enough or [expected] people are left. A short "yes" says little about a voice, so it decides nothing."""
    heard = [p for p in pieces if p[1]]
    clear = [p for p in heard if _mt_length(p[0]) >= _MT_CLEAR] or heard
    groups = [[p] for p in clear]
    prints = [p[1] for p in clear]
    alike = [[_mt_alike(a, b) for b in prints] for a in prints]
    while len(groups) > 1 and (expected is None or len(groups) > expected):
        best, i, j = max((alike[i][j], i, j) for i in range(len(groups)) for j in range(i + 1, len(groups)))
        if expected is None and best < same_from:
            break
        groups[i] += groups.pop(j)
        prints.pop(j)
        alike.pop(j)
        for row in alike:
            row.pop(j)
        prints[i] = _mt_average(groups[i])
        for k in range(len(groups)):
            alike[i][k] = alike[k][i] = _mt_alike(prints[i], prints[k])
    chosen = {id(p) for p in clear}
    for piece in heard:
        if id(piece) in chosen:
            continue
        near = max(range(len(prints)), key=lambda k: _mt_alike(prints[k], piece[1]))
        if _mt_alike(prints[near], piece[1]) >= min(_MT_PROBABLY, same_from) or _mt_length(piece[0]) < _MT_SHORT or expected is not None:
            groups[near].append(piece)
        else:
            groups.append([piece])
            prints.append(piece[1])
    groups += [[p] for p in pieces if not p[1]]      # without a sound to compare, everything stays a person of its own
    return sorted(groups, key=lambda g: -sum(_mt_length(p[0]) for p in g))


def _mt_same_from(usual, corrections):
    """How alike two voices have to be in this recording. What the user corrected counts more than the usual value."""
    same = min((c["alike"] for c in corrections if c["same"] and c.get("alike") is not None), default=None)
    other = max((c["alike"] for c in corrections if not c["same"] and c.get("alike") is not None), default=None)
    if same is not None and other is not None and same <= other:
        value = (same + other) / 2      # both cannot be right for one value
    else:
        value = min(usual, same - 0.02) if same is not None else usual
        value = max(value, other + 0.02) if other is not None else value
    return min(max(value, 0.35), 0.88)


def _mt_recognize(prints, known):
    """Who the groups are: [known voice or None]. Each one is given only once, to the group that sounds most like it."""
    found = [None] * len(prints)
    pairs = sorted(((_mt_alike(p, k["print"]), i, n) for i, p in enumerate(prints) for n, k in enumerate(known)), reverse=True)
    used = set()
    for alike, i, n in pairs:
        if alike < _MT_SAME:
            break
        if found[i] is None and n not in used:
            found[i] = known[n]
            used.add(n)
    return found


def _mt_pack(values):
    return base64.b64encode(array.array("f", values).tobytes()).decode()


def _mt_unpack(text):
    values = array.array("f")
    values.frombytes(base64.b64decode(text))
    return list(values)


def _mt_known(username, prints=True):
    """The voices this user had NOIR remember. How they sound is encrypted like a saved password."""
    with _gr_db() as db:
        rows = db.execute("SELECT * FROM meeting_voices WHERE username=? ORDER BY name", (username,)).fetchall()
    voices, master = [], _vault_master_key() if prints else None
    for row in rows:
        voice = {"id": row["id"], "name": row["name"], "heard": row["heard"]}
        if prints:
            try:
                voice["print"] = _mt_unpack(vault_decrypt(master, username, "voice-" + row["id"], row["print"]).decode())
            except Exception:
                continue        # the vault is locked, so nobody is recognized for now
        voices.append(voice)
    return voices


def _mt_remember(username, name, one, heard, voice_id=None):
    master = _vault_master_key()
    if master is None:
        raise _MtError("The place for saved passwords is locked, so voices cannot be stored right now.")
    old = next((v for v in _mt_known(username) if v["id"] == voice_id or v["name"].casefold() == name.casefold()), None)
    if old:
        one = _mt_average([([(0, max(old["heard"], 1))], old["print"]), ([(0, max(heard, 1))], one)]) or one
        voice_id, heard = old["id"], heard + old["heard"]
    voice_id = voice_id or os.urandom(8).hex()
    blob = vault_encrypt(master, username, "voice-" + voice_id, _mt_pack(one).encode())
    with _gr_db() as db:
        db.execute("INSERT OR REPLACE INTO meeting_voices (id, username, name, heard, print) VALUES (?,?,?,?,?)", (voice_id, username, name, heard, blob))
    return voice_id


# --- Who said what ---

_MT_PAUSE = 1500


def _mt_turns(groups, longest=None):
    """[(start, end, person)] in order, people from 1. Where two talk at once, the later one gets what remains."""
    spans = sorted((a, b, i + 1) for i, group in enumerate(groups) for piece in group for a, b in piece[0])
    out = []
    for a, b, who in spans:
        if out and out[-1][2] == who and a - out[-1][1] <= _MT_PAUSE and (longest is None or b - out[-1][0] <= longest):
            out[-1][1] = max(out[-1][1], b)
            continue
        a = max(a, out[-1][1] if out else 0)
        if b - a >= 300:
            out.append([a, b, who])
    if longest is None:
        return out
    parts = []
    for a, b, who in out:
        count = max(1, -(-(b - a) // longest))
        parts += [[a + (b - a) * i // count, a + (b - a) * (i + 1) // count, who] for i in range(count)]
    return parts


def _mt_assign(heard, voices):
    """Gives each text to whoever spoke most during it: [[start, end, person or None, text]]"""
    out = []
    for a, b, text, _ in heard:
        if not text.strip():
            continue
        spoke = {}
        for x, y, who in voices:
            if y > a and x < b:
                spoke[who] = spoke.get(who, 0) + min(y, b) - max(x, a)
        who = max(spoke, key=spoke.get) if spoke else min(voices, key=lambda v: min(abs(v[0] - b), abs(a - v[1])))[2] if voices else None
        out.append([a, b, who, text.strip()])
    return out


def _mt_glue(a, b):
    a, b = a.strip(), b.strip()
    return a + ("" if not a or not b or ord(a[-1]) >= 0x2E80 and ord(b[0]) >= 0x2E80 else " ") + b


def _mt_join(turns, longest=60000):
    """Joins sentences that one person said in a row, for reading."""
    out = []
    for a, b, who, text in sorted(turns, key=lambda t: t[0]):
        if out and out[-1][2] == who and a - out[-1][1] <= _MT_PAUSE and b - out[-1][0] <= longest:
            out[-1][1], out[-1][3] = max(out[-1][1], b), _mt_glue(out[-1][3], text)
        else:
            out.append([a, b, who, text])
    return out


# --- Names and words ---

_MT_NAME = r"([^\W\d_a-zß-öø-ÿ][^\W\d_]*(?:['’-][^\W\d_]+)*(?: [^\W\d_a-zß-öø-ÿ][^\W\d_]*(?:['’-][^\W\d_]+)*)?)"
_MT_SURE = [re.compile(r"(?i:(?<![^\W\d_])(?:%s)),? %s" % (p, _MT_NAME)) for p in (
    "my name is|my name's|the name is|the name's", "mein name ist|ich hei(?:ß|ss)e", "je m['’]appelle|mon nom est|je me nomme", "me llamo|mi nombre es",
    "me chamo|(?:o )?meu nome é", "mi chiamo|il mio nome è", "меня зовут|моё имя|мое имя", "tôi tên là|tên tôi là", "ik heet|mijn naam is",
    "nazywam się|mam na imię")]
_MT_IAM = r"(?i:i['’]m|i am|this is|ich bin|hier ist|je suis|c['’]est|soy|sou(?: o| a)?|io sono|ik ben)"
_MT_LIKELY = [
    re.compile(r"(?i:(?<![^\W\d_])(?:hi|hello|hey|good morning|good afternoon|good evening|hallo|guten morgen|guten tag|guten abend|bonjour|bonsoir|salut|hola"
               r"|buenos días|buenas tardes|olá|oi|bom dia|boa tarde|ciao|buongiorno)(?: (?:everyone|everybody|all|there|guys|team|zusammen|alle|à tous"
               r"|tout le monde|a todos|todos|gente|pessoal|a tutti))?)[,.!]? (?i:und |and |et |y |e )?" + _MT_IAM + " " + _MT_NAME),
    re.compile(r"(?<![^\W\d_])" + _MT_IAM + " " + _MT_NAME + r"(?=,? (?i:speaking|here|from|with the|with a|and i|and i['’]m|and i['’]ll|und ich|vom|von der"
               r"|von|aus dem|et je|y soy|y trabajo|e trabalho|e sou)(?![^\W\d_]))"),
    re.compile("^" + _MT_NAME + r" (?i:here|speaking)(?=[,.!])")]
# Written without spaces, so the name ends where the sentence does or a typical word follows.
_MT_ASIAN = [re.compile(p) for p in (
    r"(?:我叫|我的名字是|我的名字叫|我名叫)([\u4e00-\u9fff]{2,4})(?=[，。,.！!、]|$)",
    r"(?:私の名前は|名前は)([\u3040-\u30ff\u4e00-\u9fffー]{2,8}?)(?:です|と申します|と言います|といいます)",
    r"([\u30a0-\u30ff\u4e00-\u9fffー]{2,8})と申します",
    r"(?:제 이름은|저는) ?([가-힣]{2,4}?)(?:입니다|라고 합니다|이라고 합니다)")]
# Written with a capital letter and still no name.
_MT_NO_NAMES = set((
    "i not the a an so just sorry sure here there your our my his her their yes no ok okay god mr mrs ms dr doctor professor american british english german "
    "french spanish italian russian chinese japanese korean vietnamese arabic dutch polish portuguese brazilian canadian australian indian irish scottish "
    "european african asian christian catholic muslim jewish monday tuesday wednesday thursday friday saturday sunday deutscher deutsche arzt ärztin lehrer "
    "lehrerin chef chefin student studentin leiter leiterin entwickler entwicklerin mutter vater teil fan mitglied der die das ein eine le la les un une el los").split())


def _mt_spoken_name(text):
    """The name that someone gives as their own, or None. Only looks for what people say about themselves."""
    text = re.sub(r"\s+", " ", text)
    for pattern in _MT_SURE + _MT_LIKELY:
        for match in pattern.finditer(text):
            words = match[1].split(" ")
            if len(words[0]) < 2 or not words[0][0].isupper() or words[0].lower() in _MT_NO_NAMES:
                continue
            return words[0] if len(words) > 1 and (not words[1][0].isupper() or words[1].lower() in _MT_NO_NAMES) else " ".join(words)
    return next((m[1] for m in (p.search(text) for p in _MT_ASIAN) if m), None)


def _mt_name_people(meeting):
    """Names the people who said who they are. A name from the user or from a known voice always stays."""
    for person in meeting["people"]:
        if not person["name"]:
            said = [t[3] for t in meeting["turns"] if t[2] == person["id"]][:12]     # later it is more often somebody else's name
            name = next(filter(None, map(_mt_spoken_name, said)), None)
            if name:
                person.update(name=name[:60], said=True)


_MT_WORD = re.compile(r"[^\W_](?:[\w'’.-]*[^\W_])?")


def _mt_fixes(old, new):
    """What was heard wrong, as [(wrong, right)]. A sentence that was written anew says nothing about hearing."""
    a, b = _MT_WORD.findall(old), _MT_WORD.findall(new)
    out = []
    if max(len(a), len(b)) > 600:
        return out
    for kind, i, i2, j, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        wrong, right = " ".join(a[i:i2]), " ".join(b[j:j2])
        if kind != "replace" or i2 - i > 4 or j2 - j > 4 or not 3 <= len(wrong) <= 40 or not 2 <= len(right) <= 40:
            continue
        if not any(c.isupper() or c.isdigit() or ord(c) > 0x2E80 for c in right):       # names and terms are what models get wrong
            continue
        x, y = (re.sub(r"[\W_]", "", s.lower()) for s in (wrong, right))
        row = list(range(len(y) + 1))
        for n, c in enumerate(x):
            now = [n + 1]
            for m, d in enumerate(y):
                now.append(min(row[m + 1] + 1, now[m] + 1, row[m] + (c != d)))
            row = now
        if row[-1] <= max(len(x), len(y)) * 0.67 and [wrong, right] not in out:
            out.append([wrong, right])
    return out


def _mt_fix(text, words):
    for wrong, right in words:
        # "here" was heard for "Hera" once and is still right everywhere else, so it is only a hint for the model
        common = len(wrong) < 6 and " " not in wrong and not any(c.isupper() or c.isdigit() for c in wrong)
        if wrong in text and not common:
            text = re.sub(r"(?<![^\W_])" + "[ ,]+".join(map(re.escape, wrong.split(" "))) + r"(?![^\W_])", lambda _: right, text)
    return text


def _mt_learn(words, new):
    keep = [w for w in words if not any(w[0] == n[0] or w[1] == n[0] and w[0] == n[1] for n in new)]
    return (keep + new)[-200:]
