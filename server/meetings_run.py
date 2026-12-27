# Meetings: listening and writing. A part of NOIR: noir.py says how the parts belong together.

# --- Programs on this server ---

# Runs in the Python environment of the speech models. One line of JSON is a question, one line is the answer.
_MT_HELPER = r'''
import json, os, sys
answers = os.fdopen(os.dup(1), "w")
os.dup2(2, 1)
import numpy as np
import sherpa_onnx as so
RATE = 16000
loaded = {}
def once(name, make):
    if name not in loaded:
        loaded[name] = make()
    return loaded[name]
def sound(path, spans):
    all = np.memmap(path, dtype="<i2", mode="r")
    parts = [all[max(0, int(a * 16)):max(0, int(b * 16))] for a, b in spans]
    return (np.concatenate(parts) if parts else np.zeros(0, "<i2")).astype(np.float32) / 32768
def provider(q):
    return "cuda" if q["gpu"] else "cpu"
def embedding(q):
    return so.SpeakerEmbeddingExtractorConfig(model=q["voices"] + "/voice.onnx", num_threads=q["threads"], provider=provider(q))
def separate(q):
    tool = once("separate", lambda: so.OfflineSpeakerDiarization(so.OfflineSpeakerDiarizationConfig(
        segmentation=so.OfflineSpeakerSegmentationModelConfig(
            pyannote=so.OfflineSpeakerSegmentationPyannoteModelConfig(model=q["voices"] + "/segmentation.onnx"), num_threads=q["threads"]),
        embedding=embedding(q), clustering=so.FastClusteringConfig(num_clusters=-1, threshold=0.5), min_duration_on=0.3, min_duration_off=0.5)))
    samples = sound(q["path"], [[q["start"], q["end"]]])
    who = {}
    for x in (tool.process(samples).sort_by_start_time() if len(samples) >= RATE // 2 else []):
        who.setdefault(x.speaker, []).append([int(x.start * 1000) + q["start"], int(x.end * 1000) + q["start"]])
    return list(who.values())
def prints(q):
    tool = once("print", lambda: so.SpeakerEmbeddingExtractor(embedding(q)))
    out = []
    for spans in q["people"]:
        samples = sound(q["path"], spans)
        if len(samples) < RATE // 2:
            out.append(None)
            continue
        stream = tool.create_stream()
        stream.accept_waveform(RATE, samples)
        stream.input_finished()
        out.append([float(x) for x in tool.compute(stream)] if tool.is_ready(stream) else None)
    return out
def ear(q):
    at, n = q["model"], q["threads"]
    if q["kind"] == "parakeet":
        return so.OfflineRecognizer.from_transducer(encoder=at + "/encoder.int8.onnx", decoder=at + "/decoder.int8.onnx",
            joiner=at + "/joiner.int8.onnx", tokens=at + "/tokens.txt", num_threads=n, model_type="nemo_transducer", provider=provider(q))
    if q["kind"] == "sense":
        return so.OfflineRecognizer.from_sense_voice(model=at + "/model.int8.onnx", tokens=at + "/tokens.txt", num_threads=n, use_itn=True,
            language=q["language"] if q["language"] in ("zh", "en", "ja", "ko", "yue") else "auto", provider=provider(q))
    return so.OfflineRecognizer.from_qwen3_asr(conv_frontend=at + "/conv_frontend.onnx", encoder=at + "/encoder.int8.onnx",
        decoder=at + "/decoder.int8.onnx", tokenizer=at + "/tokenizer", num_threads=n, hotwords=",".join(q["words"]), provider=provider(q))
def text(q):
    tool = once("ear", lambda: ear(q))
    out = []
    for span in q["spans"]:
        samples = sound(q["path"], [span])
        if len(samples) < 1600:
            out.append("")
            continue
        stream = tool.create_stream()
        stream.accept_waveform(RATE, samples)
        tool.decode_stream(stream)
        out.append(stream.result.text)
    return out
def clean(q):
    tool = once("clean", lambda: so.OfflineSpeechDenoiser(so.OfflineSpeechDenoiserConfig(model=so.OfflineSpeechDenoiserModelConfig(
        gtcrn=so.OfflineSpeechDenoiserGtcrnModelConfig(model=q["noise"] + "/gtcrn.onnx"), num_threads=q["threads"]))))
    length = q["end"] - q["start"]
    before = min(500, q["start"])          # the filter needs a moment to get used to the noise
    samples = sound(q["path"], [[q["start"] - before, q["end"]]])
    out = np.zeros(length * 16, np.float32)
    if len(samples):
        done = np.asarray(tool.run(samples, RATE).samples, np.float32)[before * 16:][:len(out)]
        out[:len(done)] = done
    with open(q["out"], "ab" if q["more"] else "wb") as f:
        f.write((np.clip(out, -1, 1) * 32767).astype("<i2").tobytes())
    return True
for line in sys.stdin:
    q = json.loads(line)
    try:
        answer = {"ok": {"separate": separate, "prints": prints, "text": text, "clean": clean, "hello": lambda q: so.__version__}[q["do"]](q)}
    except Exception as e:
        answer = {"error": "%s: %s" % (type(e).__name__, str(e)[:300])}
    answers.write(json.dumps(answer) + "\n")
    answers.flush()
'''


def _mt_python():
    return _MT_HOME / "python" / "bin" / "python"


def _mt_model_dir(name):
    return _MT_HOME / name


def _mt_has(name):
    return (_mt_model_dir(name) / "ready").is_file()


def _mt_whispers():
    """{file name: path} of the models for whisper.cpp on this server."""
    if not Path(F14_WHISPER).is_file():
        return {}
    found = {}
    for folder in (Path(F14_WHISPER_MODEL).parent, _mt_model_dir("whisper")):
        with contextlib.suppress(OSError):
            for path in sorted(folder.glob("ggml-*.bin")):
                if "silero" not in path.name and "for-tests" not in path.name:
                    found.setdefault(path.name, path)
    return found


def _mt_threads():
    return max(1, min(8, (os.cpu_count() or 2) - 1))


class _MtTools:
    """The speech models in their own process. A crash there does not touch NOIR."""

    def __init__(self, options, words, stop):
        self.options, self.words, self.stop, self.process = options, words, stop, None

    def _start(self):
        if not _mt_python().is_file():
            raise _MtError("The speech models for this server are not installed. An admin can do that in the options of the meetings.")
        env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "LANG", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES")}
        self.process = subprocess.Popen([str(_mt_python()), "-I", "-c", _MT_HELPER], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                        stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8",
                                        preexec_fn=lambda: os.nice(5))       # chats come first

    def ask(self, do, **more):
        if self.process is None:
            self._start()
        gpu = self.options["compute"] != "cpu" and (_MT_HOME / "gpu").is_file()
        question = dict(more, do=do, gpu=gpu, threads=_mt_threads(), voices=str(_mt_model_dir("voices")), noise=str(_mt_model_dir("noise")))
        try:
            self.process.stdin.write(json.dumps(question) + "\n")
            self.process.stdin.flush()
            while not select.select([self.process.stdout], [], [], 0.5)[0]:
                if self.stop.is_set():
                    raise _MtStopped()
            line = self.process.stdout.readline()
        except OSError:
            line = ""
        if not line:
            code = self.process.wait()
            self.process = None
            raise _MtError("The speech models stopped (code %s). This server may be out of memory, so try a smaller model." % code)
        answer = json.loads(line)
        if "error" in answer:
            raise _MtError("The speech models failed: " + answer["error"])
        return answer["ok"]

    def prints(self, path, people):
        """How each of [spans] sounds. The longest spans of a voice are the clearest."""
        chosen = []
        for spans in people:
            some, length = [], 0
            for a, b in sorted(spans, key=lambda s: s[0] - s[1]):
                some.append([a, min(b, a + _MT_LONG)])
                length += b - a
                if length >= _MT_LONG:
                    break
            chosen.append(some)
        return [_mt_unit(p) if p else None for p in self.ask("prints", path=str(path), people=chosen)]

    def close(self):
        if self.process is not None:
            self.process.kill()
            self.process.wait()
            self.process.stdin.close()
            self.process.stdout.close()
            self.process = None


def _mt_run(command, stop, timeout, what):
    """Runs a program that can be stopped."""
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, preexec_fn=lambda: os.nice(5))
    until, tail = time.monotonic() + timeout, []
    reader = threading.Thread(target=lambda: [tail.append(x) or len(tail) > 5 and tail.pop(0) for x in process.stderr], daemon=True)
    reader.start()
    try:
        while True:
            try:
                code = process.wait(0.5)
                break
            except subprocess.TimeoutExpired:
                if stop.is_set():
                    raise _MtStopped()
                if time.monotonic() > until:
                    raise _MtError("%s took too long." % what)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
        reader.join(2)
        process.stderr.close()
    if code:
        raise _MtError("%s failed: %s" % (what, b"".join(tail).decode("utf-8", "replace").strip()[-200:] or "code %d" % code))


# What may be read. Playlists are not in it, because those can point to other files.
_MT_FORMATS = "aac,ac3,aiff,amr,asf,caf,flac,flv,matroska,webm,mov,mp4,m4a,3gp,3g2,mj2,mp3,mpeg,mpegts,ogg,wav,w64,avi"


def _mt_decode(source, pcm, stop):
    part = pcm.with_suffix(".part")
    _mt_run([F14_FFMPEG, "-nostdin", "-v", "error", "-y", "-protocol_whitelist", "file", "-format_whitelist", _MT_FORMATS, "-i", str(source),
             "-map", "0:a:0", "-ac", "1", "-ar", str(_MT_RATE), "-f", "s16le", str(part)], stop, 7200, "Reading the recording")
    os.replace(part, pcm)


def _mt_encode(pcm, out, stop, start=None, end=None):
    cut = ["-ss", "%.3f" % (start / 1000), "-t", "%.3f" % ((end - start) / 1000)] if end is not None else []
    _mt_run([F14_FFMPEG, "-nostdin", "-v", "error", "-y", "-f", "s16le", "-ar", str(_MT_RATE), "-ac", "1", *cut, "-i", str(pcm),
             "-c:a", "aac", "-b:a", "32k", "-movflags", "+faststart", "-f", "mp4", str(out)], stop, 7200, "Making the sound smaller")


def _mt_quietest(pcm, start, end):
    """The quietest moment between two times, so that no word is cut in half."""
    with open(pcm, "rb") as f:
        f.seek(start * _MT_MS)
        samples = array.array("h", f.read((end - start) * _MT_MS // 2 * 2))
    if sys.byteorder == "big":
        samples.byteswap()
    step = _MT_RATE // 5       # 200 ms
    loud = [sum(map(abs, samples[i:i + step:8])) for i in range(0, max(1, len(samples) - step), step // 2)]
    return start + loud.index(min(loud)) * 100 + 100 if loud else end


def _mt_parts(pcm, length, longest, search):
    """[(start, end)] of parts that are not longer than [longest]."""
    parts, at = [], 0
    while length - at > longest:
        cut = _mt_quietest(pcm, at + longest - search, at + longest)
        parts.append((at, cut))
        at = cut
    return parts + ([(at, length)] if length > at else [])


# --- What writes ---

def _mt_ears(username):
    """What this user can choose, for the page."""
    source = _family_source(username)[0]
    local = [{"id": "local:" + k, "title": _MT_MODELS[k][0], "note": _MT_MODELS[k][1], "ready": _mt_has(k) and _mt_python().is_file(),
              "size": sum(f[2] for f in _MT_MODELS[k][2])} for k in ("parakeet", "sense", "qwen3")]
    whispers = _mt_whispers()
    local += [{"id": "whisper:" + n, "title": "Whisper " + n[5:-4], "note": "English only" if ".en" in n else "About 100 languages", "ready": True, "size": 0}
              for n in whispers]
    if whispers or Path(F14_WHISPER).is_file():
        if not _mt_has("whisper"):
            local.append({"id": "whisper:" + _MT_MODELS["whisper"][2][0][0], "title": _MT_MODELS["whisper"][0], "note": _MT_MODELS["whisper"][1],
                          "ready": False, "size": _MT_MODELS["whisper"][2][0][2], "load": "whisper"})
    cloud = [{"id": "cloud:" + k, "title": t, "models": list(models), "ready": bool(get_setting("model_key_" + k, "", source)),
              "voices": _mt_hearing(k, models[0])[0] == "speakers"} for k, (t, _, models) in _MT_CLOUD.items()]
    return {"local": local, "cloud": cloud, "own": bool(get_setting("model_key_meetings", "", username))}


class _MtEar:
    """Turns sound into text. [times] is how many minutes fit into one request that also says when something was said, or None."""

    def __init__(self, username, options, words, tools, stop):
        self.username, self.options, self.words, self.tools, self.stop = username, options, words, tools, stop
        kind, _, name = options["ear"].partition(":")
        self.kind, self.name, self.speaks, self.times, self.parallel = kind, name, False, None, 1
        hints = [w[1] for w in words] + [v["name"] for v in _mt_known(username, prints=False)]
        self.hints = list(dict.fromkeys(h for h in hints if h))[-80:]
        if kind == "local" and name in ("parakeet", "sense", "qwen3"):
            if not _mt_has(name):
                raise _MtError("%s is not on this server yet. An admin can download it in the options of the meetings." % _MT_MODELS[name][0])
            self.title = _MT_MODELS[name][0]
        elif kind == "whisper":
            self.path = _mt_whispers().get(name)
            if self.path is None:
                raise _MtError("The model %s is not on this server." % name)
            self.title, self.times = "Whisper " + name[5:-4], 10
        elif kind == "cloud" and name in _MT_CLOUD or kind == "own":
            if kind == "own":
                self.title, self.base, self.model = "your server", options["url"].rstrip("/"), options["model"] or "whisper-1"
                self.key, name = get_setting("model_key_meetings", "", username) or "", "own"
                if not re.match(r"https?://[^/\s]", self.base):
                    raise _MtError("Your server needs an address that starts with http:// or https://.")
                refused = username != DAEMON_OWNER and _custom_base_blocked(self.base)
                if refused:
                    raise _MtError("This address is refused (%s). Only the owner can use servers in the local network." % refused)
            else:
                title, self.base, models = _MT_CLOUD[name]
                self.model = options["model"] or models[0]
                self.title, self.key = "%s %s" % (title, self.model), get_setting("model_key_" + name, "", _family_source(username)[0]) or ""
                if not self.key:
                    raise _MtError("There is no API key for %s." % title)
            self.service = name
            hearing, minutes = _mt_hearing(name, self.model)
            self.speaks, self.times = hearing == "speakers", minutes if hearing != "text" else None
            self.parallel = 4
        else:
            raise _MtError("First choose what writes down your meetings.")
        self.id = json.dumps([options["ear"], options["model"], options["url"], options["language"]])
        self.folder = None

    # The next two return what was heard: [text, ...] for spans, or [[start, end, text, speaker], ...] for a part.
    def texts(self, pcm, spans):
        if self.kind == "local":
            return self.tools.ask("text", path=str(pcm), spans=spans, model=str(_mt_model_dir(self.name)), kind=self.name, language=self.options["language"],
                                  words=self.hints)
        if self.kind == "whisper":
            return [" ".join(h[2] for h in self._whisper(pcm, a, b)) for a, b in spans]
        if len(spans) == 1:
            return [self._plain(pcm, *spans[0], 0)]
        with concurrent.futures.ThreadPoolExecutor(self.parallel) as pool:
            return list(pool.map(lambda x: self._plain(pcm, *x[1], x[0]), enumerate(spans)))

    def timed(self, pcm, start, end, expected):
        """None if it cannot say when something was said, although that was expected."""
        if self.kind == "whisper":
            heard = self._whisper(pcm, start, end)
        else:
            sound = self.folder / "request.m4a"
            _mt_encode(pcm, sound, self.stop, start, end)
            try:
                answer = self._send(sound.read_bytes(), True, expected)
            finally:
                sound.unlink(missing_ok=True)
            heard = _mt_heard(self.service, answer)
            if heard is None:
                return None
        return [[a + start, min(max(b, a) + start, end), text, who] for a, b, text, who in heard]

    def _whisper(self, pcm, start, end):
        wav, out = self.folder / "whisper.wav", self.folder / "whisper"
        with open(pcm, "rb") as f, wave.open(str(wav), "wb") as w:
            w.setparams((1, 2, _MT_RATE, 0, "NONE", ""))
            f.seek(start * _MT_MS)
            left = (end - start) * _MT_MS
            while left > 0:
                block = f.read(min(left, 1 << 20))
                if not block:
                    break
                w.writeframes(block)
                left -= len(block)
        language = "en" if ".en" in self.name else self.options["language"].split("-")[0] or "auto"
        command = [F14_WHISPER, "-m", str(self.path), "-f", str(wav), "-oj", "-of", str(out), "-np", "-l", language, "-t", str(_mt_threads())]
        command += ["-ng"] if self.options["compute"] == "cpu" else []
        command += ["--prompt", ", ".join(self.hints)] if self.hints else []
        try:
            _mt_run(command, self.stop, 7200, "whisper.cpp")
            data = json.loads(out.with_suffix(".json").read_text("utf-8", "replace"))
            heard = [[s["offsets"]["from"], s["offsets"]["to"], s["text"].strip(), None] for s in data["transcription"]]
        except (OSError, ValueError, KeyError, TypeError):
            raise _MtError("whisper.cpp gave no answer that NOIR understands.")
        finally:
            wav.unlink(missing_ok=True)
            out.with_suffix(".json").unlink(missing_ok=True)
        # "[BLANK_AUDIO]" and "(music)" are descriptions
        return [h for h in heard if h[2] and not re.fullmatch(r"\[[^\]]*\]|\([^)]*\)|\*[^*]*\*", h[2])]

    def _plain(self, pcm, start, end, number):
        sound = self.folder / ("request-%d.m4a" % number)
        _mt_encode(pcm, sound, self.stop, start, end)
        try:
            answer = self._send(sound.read_bytes(), False, None)
        finally:
            sound.unlink(missing_ok=True)
        text = answer.get("text")
        if not isinstance(text, str):
            raise _MtError("%s gave no answer that NOIR understands." % self.title)
        return text

    def _send(self, sound, timed, expected):
        url, headers, body = _mt_request(self.service, self.base, self.model, self.key, sound, timed, expected, self.options["language"], self.hints)
        problem = ""
        for attempt in range(4):
            if attempt and self.stop.wait(2 ** attempt * 2):
                raise _MtStopped()
            request = urllib.request.Request(url, data=body, headers=headers, method="POST")
            try:
                with _provider_urlopen({"username": self.username if self.kind == "own" else ""}, request, timeout=900) as answer:
                    raw = answer.read(64 * 1024 * 1024)
                data = json.loads(raw)
                if not isinstance(data, dict):
                    raise ValueError
                return data
            except urllib.error.HTTPError as err:
                text = err.read(2000).decode("utf-8", "replace")
                with contextlib.suppress(ValueError, AttributeError):
                    inner = json.loads(text)
                    inner = inner.get("error", inner.get("detail", inner.get("err_msg", inner)))
                    text = str(inner.get("message", inner) if isinstance(inner, dict) else inner)
                problem = "%s refused it (HTTP %d): %s" % (self.title, err.code, _mt_hide(text, self.key)[:200])
                if err.code != 429 and err.code < 500:
                    break
            except ValueError:
                raise _MtError("%s gave no answer that NOIR understands." % self.title)
            except OSError as err:
                problem = "%s cannot be reached: %s" % (self.title, _mt_hide(str(getattr(err, "reason", err)), self.key)[:200])
        raise _MtError(problem)


def _mt_hide(text, key):
    return text.replace(key, "[key]") if key else text


def _mt_form(fields, sound):
    edge = "noir" + os.urandom(12).hex()
    parts = [("--%s\r\nContent-Disposition: form-data; name=\"%s\"\r\n\r\n%s\r\n" % (edge, k, v)).encode() for k, v in fields]
    parts += [("--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"meeting.m4a\"\r\nContent-Type: audio/m4a\r\n\r\n" % edge).encode(), sound,
              ("\r\n--%s--\r\n" % edge).encode()]
    return "multipart/form-data; boundary=" + edge, b"".join(parts)


def _mt_request(service, base, model, key, sound, timed, expected, language, hints):
    """(address, headers, body) for one service. With [timed], the answer says who spoke when, or at least when."""
    short = language.split("-")[0]
    if service == "deepgram":
        query = [("model", model), ("smart_format", "true"), ("punctuate", "true"), ("diarize_model", "latest"), ("utterances", "true"),
                 ("language", language or "multi")] + [("keyterm", h) for h in hints]
        return base + "/listen?" + urllib.parse.urlencode(query), {"Authorization": "Token " + key, "Content-Type": "audio/m4a"}, sound
    if service == "elevenlabs":
        fields = [("model_id", model), ("tag_audio_events", "false"), ("diarize", "true"), ("timestamps_granularity", "word")]
        fields += [("num_speakers", min(expected, 32))] if expected else []
        fields += [("language_code", short)] if short else []
        kind, body = _mt_form(fields + [("keyterms", h) for h in hints], sound)
        return base + "/speech-to-text", {"xi-api-key": key, "Content-Type": kind}, body
    if service == "chutes":
        body = dict({"audio_b64": base64.b64encode(sound).decode(), "return_timestamps": timed}, **({"language": short} if short else {}))
        return base + "/stt/whisper", {"Authorization": "Bearer " + key, "Content-Type": "application/json"}, json.dumps(body).encode()
    if service == "gemini":
        how = {"language_codes": [language] if language else [],
               "mode": {"type": "verbatim", "diarization_mode": "speaker", "timestamp_granularities": ["word"]}}
        how.update({"custom_vocabulary": hints} if hints else {})
        body = {"model": model if model.startswith("models/") else "models/" + model,
                "input": [{"type": "audio", "data": base64.b64encode(sound).decode(), "mime_type": "audio/m4a"}],
                "generation_config": {"transcription_config": how}}
        return base + "/interactions", {"x-goog-api-key": key, "Content-Type": "application/json"}, json.dumps(body).encode()
    fields = [("model", model)]
    if timed and "voxtral" in model.lower():
        fields += [("diarize", "true"), ("timestamp_granularities", "segment")] + [("context_bias", h) for h in hints]
    else:
        if timed and "diarize" in model.lower():
            fields += [("response_format", "diarized_json"), ("chunking_strategy", "auto")]
        else:
            fields += [("response_format", "verbose_json"), ("timestamp_granularities[]", "segment")] if timed else [("response_format", "json")]
            fields += [("prompt", ", ".join(hints))] if hints else []
        fields += [("language", short)] if short else []
    kind, body = _mt_form(fields, sound)
    return base + "/audio/transcriptions", dict({"Content-Type": kind}, **({"Authorization": "Bearer " + key} if key else {})), body


def _mt_time(value):
    """Milliseconds from seconds, as a number or like "1.5s"."""
    try:
        value = float(str(value).removesuffix("s"))
    except ValueError:
        return None
    return int(value * 1000) if math.isfinite(value) and value >= 0 else None


def _mt_heard(service, answer):
    """[[start, end, text, speaker]], or None if the answer has no times, which older or simpler servers ignore."""
    items = lambda x, key: [i for i in x.get(key) or [] if isinstance(i, dict)] if isinstance(x, dict) else []

    def read(found, start, end, text, *who):
        out = []
        for item in found:
            a, b = _mt_time(item.get(start)), _mt_time(item.get(end))
            if a is not None and isinstance(item.get(text), str):
                speaker = next((item[w] for w in who if item.get(w) is not None), None)
                out.append([a, max(a, b or a), item[text], None if speaker is None else str(speaker)])
        return out
    if service == "deepgram":
        results = answer.get("results")
        if not isinstance(results, dict) or not isinstance(results.get("utterances"), list):
            return None
        heard = read(items(results, "utterances"), "start", "end", "transcript", "speaker")
    elif service == "elevenlabs":
        if not isinstance(answer.get("words"), list):
            return None
        heard = _mt_sentences(read([w for w in items(answer, "words") if w.get("type") != "audio_event"], "start", "end", "text", "speaker_id"), True)
    elif service == "gemini":
        words = [a for s in items(answer, "steps") for c in items(s, "content") for a in items(c, "annotations") if a.get("type") == "word_info"]
        if not words:
            return None
        heard = _mt_sentences(read(words, "start_offset", "end_offset", "text", "speaker"), False)
    elif service == "chutes":
        if not isinstance(answer.get("chunks"), list):
            return None
        chunks = [dict(c, start=c["timestamp"][0], end=c["timestamp"][1]) for c in items(answer, "chunks") if isinstance(c.get("timestamp"), list) and len(c["timestamp"]) == 2]
        heard = read(chunks, "start", "end", "text")
    else:
        if not isinstance(answer.get("segments"), list):
            return None
        heard = read(items(answer, "segments"), "start", "end", "text", "speaker_id", "speaker")
    return [[a, b, t.strip(), who] for a, b, t, who in heard if t.strip()]


def _mt_sentences(words, spaced):
    """Words become a sentence until somebody else speaks, a sentence ends, or there is a pause."""
    out = []
    for a, b, text, who in words:
        last = out[-1] if out else None
        blank = not text.strip()
        ended = last and last[2].rstrip()[-1:] in tuple(".?!。？！") and (blank or a > last[1] or not spaced)
        if last is None or not blank and (who != last[3] or a - last[1] > 1000 or ended):
            if not blank:
                out.append([a, b, text.lstrip(), who])
            continue
        gap = "" if spaced or text.startswith(" ") or not last[2] or ord(last[2][-1]) >= 0x2E80 or not text or ord(text[0]) >= 0x2E80 or text[0] in ".,!?;:)" else " "
        last[2] += gap + text
        if not blank:
            last[1] = max(last[1], b)
    return out


# --- Writing down a recording ---

def _mt_measure(tools, pcm, corrections, prints):
    """How alike the corrected voices are, where nobody calculated that yet. Half a second of "yes" would only mislead."""
    for c in corrections:
        if c.get("alike") is None and not c["same"] and c["end"] - c["start"] >= 1000 and prints.get(str(c["from"])):
            one = tools.prints(pcm, [[[c["start"], c["end"]]]])[0]
            c["alike"] = _mt_alike(_mt_unpack(prints[str(c["from"])]), one) if one else None


class _MtWriter:
    """Finds the voices, gets the text and puts both together. Everything is done in parts, and what is done is kept."""

    def __init__(self, key, stop, report):
        self.key, self.stop, self.report = key, stop, report
        self.folder = _mt_folder(key)
        self.pcm = self.folder / "sound.pcm"

    def _keep(self, **more):
        self.done.update(more)
        part = self.folder / "done.part"
        part.write_text(json.dumps(self.done), "utf-8")
        os.replace(part, self.folder / "done.json")

    def _check(self):
        if self.stop.is_set():
            raise _MtStopped()

    def sound(self):
        """Makes the raw sound, and the small file that is kept."""
        self.folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        raw, small = self.folder / "raw", _mt_sound(self.key)
        if not self.pcm.is_file():
            source = raw if raw.is_file() else small
            if not source.is_file():
                raise _MtError("The sound of this meeting is gone.")
            try:
                _mt_decode(source, self.pcm, self.stop)
            except _MtError as err:
                raise _MtError("This file has no sound that can be read. " + str(err))
        length = self.pcm.stat().st_size // _MT_MS
        if length < 300:
            raise _MtError("This recording is empty.")
        _mt_change(self.key, lambda m: m.update(length=length))
        if not small.is_file():
            made = self.folder / "small.m4a"
            _mt_encode(self.pcm, made, self.stop)
            small.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            shutil.move(made, small)
            meeting = _mt_get(self.key)
            # "sync" does not count for the limit of uploads. The rules for recordings take care of those.
            with _gr_db() as db:
                db.execute("INSERT OR REPLACE INTO attachments (id, conv_id, name, stored_name, mime, size, source, kind, ts, user_id)"
                           " VALUES (?,?,?,?,?,?,?,?,?,?)", ("meeting-" + self.key, "meeting-" + self.key, "sound.m4a", "sound.m4a", "audio/mp4",
                                                             small.stat().st_size, "sync", "binary", meeting["started"], meeting["username"]))
        raw.unlink(missing_ok=True)
        return length

    def write(self):
        self.report("prepare")
        length = self.sound()
        meeting = _mt_get(self.key)
        options, words = _mt_options(meeting["username"])
        options.update(meeting["ear"] or {})
        options["language"] = meeting["language"] or options["language"]
        self.expected = meeting["expected"]
        tools = _MtTools(options, words, self.stop)
        try:
            ear = _MtEar(meeting["username"], options, words, tools, self.stop)
            ear.folder = self.folder
            own_voices = options["voices"] != "off" and _mt_has("voices") and _mt_python().is_file()
            if options["voices"] == "here" and not own_voices:
                raise _MtError("The models that tell voices apart are not on this server.")
            try:
                self.done = json.loads((self.folder / "done.json").read_text("utf-8"))
            except (OSError, ValueError):
                self.done = {}
            clear = self._clean(tools, length) if options["clean"] else self.pcm
            timed = self._timed(ear, clear, length) if ear.times else None
            labels = options["voices"] == "auto" and timed is not None and any(h[3] for part in timed for h in part)
            corrections = meeting["corrections"]
            if own_voices:
                _mt_measure(tools, self.pcm, corrections, meeting["prints"])
            same = _mt_same_from(_MT_SAME, corrections)
            if options["voices"] == "off" or not (labels or own_voices):
                groups = []
            else:
                groups = _mt_group(self._labelled(tools if own_voices else None, timed) if labels else self._voices(tools, length), self.expected, same)
            voices = _mt_turns(groups, None if timed is not None else 30000)
            if timed is not None:
                turns = _mt_assign([h for part in timed for h in part], voices)
            else:
                turns = self._texts(ear, clear, voices if groups or own_voices and options["voices"] != "off" else
                                    [[a, b, None] for a, b in _mt_parts(self.pcm, length, 30000, 10000)], length)
            self.report("finish")
            self._finish(ear, turns, groups, words, corrections)
        finally:
            tools.close()
        if not options["keep_sound"]:
            with _gr_db() as db:
                _mt_drop_sound(db, self.key)
        shutil.rmtree(self.folder, ignore_errors=True)

    def _clean(self, tools, length):
        """For the text only. A filter takes away noise, but voices are harder to tell apart afterwards."""
        if not _mt_has("noise"):
            raise _MtError("The model that removes noise is not on this server. Turn it off, or have an admin download it.")
        clean, part = self.folder / "clean.pcm", self.folder / "clean.part"
        if not clean.is_file():
            for at in range(0, length, 60000):
                self.report("clean", at / length)
                self._check()
                tools.ask("clean", path=str(self.pcm), start=at, end=min(at + 60000, length), out=str(part), more=at > 0)
            os.replace(part, clean)
        return clean

    def _timed(self, ear, clear, length):
        longest = ear.times * 60000
        parts = _mt_parts(self.pcm, length, longest, min(longest // 4, 60000))
        plan = "timed %s %s %s %d" % (ear.id, clear.name, self.expected, len(parts))
        heard = self.done.get("heard", []) if self.done.get("plan") == plan else []
        for number in range(len(heard), len(parts)):
            self.report("text", number / len(parts))
            self._check()
            one = ear.timed(clear, *parts[number], self.expected)
            if one is None:
                return None
            heard.append(one)
            self._keep(plan=plan, heard=heard)
        return heard

    def _voices(self, tools, length):
        parts = _mt_parts(self.pcm, length, 300000, 20000)
        found = self.done.get("voices", [])
        for number in range(len(found), len(parts)):
            self.report("voices", number / len(parts))
            self._check()
            people = tools.ask("separate", path=str(self.pcm), start=parts[number][0], end=parts[number][1])
            found.append(list(zip(people, tools.prints(self.pcm, people))) if people else [])
            self._keep(voices=found)
        return [(spans, one) for part in found for spans, one in part]

    def _labelled(self, tools, timed):
        """The labels of a service start again in every part, so the voices of two parts still have to be compared."""
        people = []
        for part in timed:
            by = {}
            for a, b, _, who in part:
                by.setdefault(who, []).append([a, b])
            people += by.values()
        if tools is None and len(timed) == 1:
            return [(spans, None) for spans in people]
        return list(zip(people, tools.prints(self.pcm, people) if tools else [None] * len(people)))

    def _texts(self, ear, clear, turns, length):
        plan = "text %s %s %s" % (ear.id, clear.name, hashlib.sha256(json.dumps(turns).encode()).hexdigest())
        texts = self.done.get("heard", []) if self.done.get("plan") == plan else []
        saved = time.monotonic()
        while len(texts) < len(turns):
            self.report("text", len(texts) / len(turns))
            self._check()
            # a little more on both sides, because the first and last sound of a word are easily lost
            texts += ear.texts(clear, [[max(0, a - 150), min(length, b + 150)] for a, b, _ in turns[len(texts):len(texts) + ear.parallel]])
            if time.monotonic() - saved > 4:
                saved = time.monotonic()
                self._keep(plan=plan, heard=texts)
        self._keep(plan=plan, heard=texts)
        return [[a, b, who, text.strip()] for (a, b, who), text in zip(turns, texts) if text.strip()]

    def _finish(self, ear, turns, groups, words, corrections):
        turns = [[a, b, who, _mt_fix(text, words)] for a, b, who, text in _mt_join(turns)]
        speaks = {t[2] for t in turns}
        prints = [_mt_average(g) for g in groups]

        def change(meeting):
            # Who already had a name in this recording keeps it, also if everything is written down again.
            known = _mt_known(meeting["username"])
            known += [{"id": None, "name": p["name"], "print": _mt_unpack(meeting["prints"][str(p["id"])])} for p in meeting["people"]
                      if p["name"] and str(p["id"]) in meeting["prints"] and all(k["name"] != p["name"] for k in known)]
            names = _mt_recognize(prints, known)
            people = [{"id": i + 1, "name": v["name"] if v else "", "voice": v["id"] if v else None} for i, v in enumerate(names) if i + 1 in speaks]
            meeting.update(state="done", problem="", people=people, turns=turns, by=ear.title, corrections=[c for c in corrections if c.get("alike") is not None],
                           prints={str(p["id"]): _mt_pack(prints[p["id"] - 1]) for p in people if prints[p["id"] - 1]})
            _mt_name_people(meeting)
        _mt_change(self.key, change)


# --- While it is still being recorded ---

class _MtRecording:
    """Takes the sound from the browser. ffmpeg turns it into raw sound at once, and a thread writes along."""

    def __init__(self, key, username, live):
        self.key, self.username, self.lock, self.seen = key, username, threading.Lock(), time.monotonic()
        self.folder = _mt_folder(key)
        self.raw, self.pcm = self.folder / "raw", self.folder / "live.pcm"
        self.size, self.stop, self.last, self.problem, self.live, self.process = 0, threading.Event(), threading.Event(), "", None, None
        if live:
            self.process = subprocess.Popen([F14_FFMPEG, "-v", "error", "-y", "-protocol_whitelist", "pipe,file", "-format_whitelist", _MT_FORMATS, "-i", "pipe:0",
                                             "-ac", "1", "-ar", str(_MT_RATE), "-flush_packets", "1", "-f", "s16le", str(self.pcm)],
                                            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.live = threading.Thread(target=self._write, name="meeting-live", daemon=True)
            self.live.start()

    def add(self, at, data):
        """Returns how much is here. A piece that was sent twice is taken once."""
        with self.lock:
            self.seen = time.monotonic()
            if at != self.size or not data:
                return self.size
            with open(self.raw, "ab") as f:
                f.write(data)
            self.size += len(data)
            if self.process is not None:
                try:
                    self.process.stdin.write(data)
                    self.process.stdin.flush()
                except OSError:
                    self.process = None
                    self.problem = "The sound cannot be read while it is being recorded."
            return self.size

    def finish(self):
        """No more sound. Waits until everything that was said is written down, for the thread that calls it."""
        if self.process is not None:
            with contextlib.suppress(OSError):
                self.process.stdin.close()
            with contextlib.suppress(subprocess.TimeoutExpired):
                self.process.wait(60)
        self.last.set()
        if self.live:
            self.live.join()
        self.close()
        return bool(self.live) and not self.problem

    def close(self):
        self.stop.set()
        if self.process is not None and self.process.poll() is None:
            self.process.kill()
            self.process.wait()

    def _write(self):
        tools = None
        try:
            options, words = _mt_options(self.username)
            tools = _MtTools(options, words, self.stop)
            meeting = _mt_get(self.key)
            options.update(meeting["ear"] or {})
            options["language"] = meeting["language"] or options["language"]
            ear = _MtEar(self.username, options, words, tools, self.stop)
            ear.folder = self.folder
            writer = _MtLive(self, ear, tools, options)
            while not self.stop.is_set():
                last = self.last.is_set()
                if not writer.step(last):
                    if last:
                        break
                    self.last.wait(1)
        except _MtStopped:
            pass
        except _MtError as err:
            self.problem = str(err)
        except Exception:
            log.exception("meeting: writing along failed")
            self.problem = "Something went wrong on the server."
        finally:
            if tools:
                tools.close()


class _MtLive:
    """Writes the next 20 seconds. What it wrote is not touched again, so names and words can be corrected at once."""
    PART, SEARCH, LATE = 20000, 5000, 120000

    def __init__(self, recording, ear, tools, options):
        self.r, self.ear, self.tools, self.options = recording, ear, tools, options
        self.key, self.pcm, self.done, self.voices, self.times = recording.key, recording.pcm, 0, {}, bool(ear.times)
        self.own = options["voices"] != "off" and _mt_has("voices") and _mt_python().is_file()
        self.same = _MT_BEFORE

    def step(self, last):
        length = self.pcm.stat().st_size // _MT_MS if self.pcm.is_file() else 0
        waiting = length - self.done
        if waiting < (300 if last else self.PART + self.SEARCH):
            return False
        end = length
        if waiting > self.PART + self.SEARCH or not last:
            end = self.done + (self.LATE if waiting > self.LATE else self.PART + self.SEARCH)
            end = _mt_quietest(self.pcm, end - self.SEARCH, end)
        self._learn()
        words = _mt_options(self.r.username)[1]
        turns = self._turns(self.done, end)

        def change(meeting):
            same = {c["from"]: c["to"] for c in meeting["corrections"] if c["same"]}
            for turn in turns:
                for _ in same:
                    turn[2] = same.get(turn[2], turn[2])
                turn[3] = _mt_fix(turn[3], words)
            meeting["turns"] = meeting["turns"][:-1] + _mt_join(meeting["turns"][-1:] + turns)
            there = {p["id"] for p in meeting["people"]}
            meeting["people"] += [{"id": i, "name": "", "voice": None} for i in dict.fromkeys(t[2] for t in meeting["turns"]) if i is not None and i not in there]
            meeting.update(by=self.ear.title, length=end, prints={str(i): _mt_pack(v[0]) for i, v in self.voices.items() if v[0]})
            _mt_name_people(meeting)
        _mt_change(self.key, change)
        self.done = end
        return True

    def _turns(self, start, end):
        clear, clean = self.pcm, self.pcm.with_name("live-clean.pcm")
        shift = 0
        if self.options["clean"] and _mt_has("noise"):
            self.tools.ask("clean", path=str(self.pcm), start=start, end=end, out=str(clean), more=False)
            clear, shift = clean, start
        if self.times:
            heard = self.ear.timed(clear, start - shift, end - shift, None)
            if heard is not None:
                heard = [[a + shift, b + shift, t, who] for a, b, t, who in heard]
                people = []
                if self.options["voices"] == "auto" and any(h[3] for h in heard):
                    by = {}
                    for a, b, _, who in heard:
                        by.setdefault(who, []).append([a, b])
                    people = list(by.values())
                elif self.own:
                    people = self.tools.ask("separate", path=str(self.pcm), start=start, end=end)
                return _mt_assign(heard, self._people(people, None))
            self.times = False
        if self.own:
            turns = self._people(self.tools.ask("separate", path=str(self.pcm), start=start, end=end), 30000)
        else:
            turns = [[start, end, None]]
        texts = []
        for i in range(0, len(turns), self.ear.parallel):
            texts += self.ear.texts(clear, [[max(start, a - 150) - shift, min(end, b + 150) - shift] for a, b, _ in turns[i:i + self.ear.parallel]])
        return [[a, b, who, text.strip()] for (a, b, who), text in zip(turns, texts) if text.strip()]

    def _people(self, people, longest):
        prints = self.tools.prints(self.pcm, people) if people and self.own else [None] * len(people)
        order = sorted(zip(people, prints), key=lambda p: -_mt_length(p[0]))
        numbers = [self._person(spans, one) for spans, one in order]
        return [[a, b, numbers[who - 1]] for a, b, who in _mt_turns([[p] for p in order], longest)]

    def _person(self, spans, one):
        """Someone heard before, someone the user had NOIR remember, or somebody new."""
        length = _mt_length(spans)
        near = max(self.voices, key=lambda i: _mt_alike(self.voices[i][0], one), default=None) if one else None
        if near is not None and (_mt_alike(self.voices[near][0], one) >= self.same or length < _MT_CLEAR):
            if length >= _MT_SHORT:
                before, heard = self.voices[near]
                self.voices[near] = (_mt_average([([(0, min(heard, _MT_LONG))], before), (spans, one)]) or before, heard + length)
            return near
        known = _mt_recognize([one], _mt_known(self.r.username))[0] if one else None
        number = []

        def change(meeting):
            number.append(max([p["id"] for p in meeting["people"]] + list(self.voices) + [0]) + 1)
            meeting["people"].append({"id": number[0], "name": known["name"] if known else "", "voice": known["id"] if known else None})
        _mt_change(self.key, change)
        if one:
            self.voices[number[0]] = (one, length)
        return number[0]

    def _learn(self):
        """The user can say that a passage was somebody else, or that two are one person. From then on that is what counts."""
        meeting = _mt_get(self.key)
        if not self.own or not meeting["corrections"]:
            return
        new = [c for c in meeting["corrections"] if c.get("alike") is None]
        _mt_measure(self.tools, self.pcm, new, {str(i): _mt_pack(v[0]) for i, v in self.voices.items()})
        self.same = _mt_same_from(_MT_BEFORE, meeting["corrections"])
        there = {p["id"] for p in meeting["people"]}
        self.voices = {i: v for i, v in self.voices.items() if i in there}
        for person in there - set(self.voices):
            spans = sorted(([a, min(b, a + 10000)] for a, b, who, _ in meeting["turns"] if who == person), key=lambda s: s[0] - s[1])[:3]
            if _mt_length(spans) >= 1000:
                one = self.tools.prints(self.pcm, [spans])[0]
                if one:
                    self.voices[person] = (one, _mt_length(spans))

        def change(now):
            now["corrections"] = meeting["corrections"] + now["corrections"][len(meeting["corrections"]):]
        _mt_change(self.key, change)


def _mt_end(key, written=False):
    """Closes a recording. What was written along stays if the page asks for that and it worked."""
    recording = _mt_open.pop(key, None)
    fine = recording.finish() if recording else False
    problem = recording.problem if recording else ""

    def change(meeting):
        options = _mt_options(meeting["username"])[0]
        ready = fine and meeting["turns"]
        meeting["state"] = "sound" if ready else "waits" if options["auto"] and options["ear"] else "new"
        meeting["problem"] = "" if ready else problem if meeting["state"] == "new" else ""
        if not ready:
            meeting["turns"] = []
    with contextlib.suppress(_MtError):
        _mt_change(key, change)
    _mt_wake.set()
