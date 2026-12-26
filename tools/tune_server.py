#!/usr/bin/env python3
"""Finds the fastest settings of a model server on this computer, for one graphics card or for several different ones.

It starts your own command again and again with other settings, measures reading (prefill) and writing (decode), keeps what is
faster, and writes the winner to a start script. It changes nothing else: not your files, not the server's program.

  llama.cpp    python3 tune_server.py -- ./llama-server -m Qwen4.gguf -c 65536
  Strata       python3 tune_server.py --strata strata-qwen4.json --folder STRATA/terminal
  any other    python3 tune_server.py --try "cache: --cache-gb 4 | --cache-gb 6" -- ./server --model Qwen4 --port {port}

Stop your normal server first, so that the graphics cards are free. {port} stands for the port that the test uses.
Settings that the program does not know are never tried: it is asked with --help first, and Strata's engine file is searched
for their names. So this goes on working when the server is updated, and nothing in the server is patched. What was measured is
kept in a file: an interrupted run goes on where it stopped, and after an update of the server it starts over.
Part of NOIR, AGPL-3.0-or-later. Needs nothing but Python 3.9.
"""
import argparse
import copy
import hashlib
import json
import os
import random
import re
import secrets
import shlex
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

WINDOWS = sys.platform == "win32"
LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))
THINGS = ("lamp", "table", "clock", "chair", "mirror", "carpet", "shelf", "vase", "piano", "bench")
COLOURS = ("blue", "green", "red", "yellow", "white", "black", "brown", "grey")
STORIES = ("a lighthouse", "a night train", "a clockmaker", "an old library", "a small island", "a radio station")


def run(command, seconds=60):
    try:
        done = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=seconds, stdin=subprocess.DEVNULL)
        return done.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ""


# ── What the program can do, and what the computer has ──

def options_of(text):
    """--help -> {every spelling of an option: all its spellings}."""
    known = {}
    for line in text.splitlines():
        if re.match(r"\s{0,8}-", line):
            head = re.split(r"\s{2,}", re.sub(r",\s+", ",", line.strip()))[0]
            names = [n for n in re.split(r"[,\s]", head) if re.fullmatch(r"--?[A-Za-z][\w-]*", n)]
            for n in names:
                known.setdefault(n, set()).update(names)
    return known


def devices_of(program):
    """llama.cpp's own list: [(name, free MiB)]."""
    return [(m[1], int(m[2])) for m in re.finditer(r"^\s+(\w+): .*?(\d+) MiB free", run([program, "--list-devices"]), re.M)]


def cards():
    out = run(["nvidia-smi", "--query-gpu=index,name,memory.total,memory.used,pcie.link.gen.max,pcie.link.width.current,pcie.link.width.max", "--format=csv,noheader,nounits"])
    return [[p.strip() for p in line.split(",")] for line in out.splitlines() if line.count(",") == 6]


def open_text(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


def cores():
    """Physical cores. Two threads on one core only get in each other's way here."""
    seen = set()
    try:
        for block in open_text("/proc/cpuinfo").split("\n\n"):
            pair = tuple(re.findall(r"^(?:physical id|core id)\s*:\s*(\d+)", block, re.M))
            if len(pair) == 2:
                seen.add(pair)
    except OSError:
        pass
    return len(seen) or max(1, (os.cpu_count() or 2) // (1 if sys.platform == "darwin" else 2))


# ── Commands ──

def with_options(command, change, known):
    """The command with these options instead of its own. Another spelling of the same option is replaced as well."""
    out, names = list(command), [w for w in change if re.match(r"--?[A-Za-z]", w)]
    for name in names:
        for spelling in known.get(name, {name}):
            while spelling in out[1:]:
                at = out.index(spelling, 1)
                end = at + 1
                while end < len(out) and not re.match(r"--?[A-Za-z]", out[end]):
                    end += 1
                del out[at:end]
            out = out[:1] + [w for w in out[1:] if not w.startswith(spelling + "=")] if spelling.startswith("--") else out
    return out + list(change)


def llama_ideas(known, devices):
    """What is worth trying with llama.cpp, the most important first. Each group keeps its best before the next one starts."""
    n, names, free = cores(), [d[0] for d in devices], sum(d[1] for d in devices)
    ideas = [("one chat at a time, so that everything goes to it", ["-np 1"])]
    if len(names) > 1:
        # The first card gets the layers whose experts stay in memory. It should be the one with the faster slot.
        ideas.append(("order of the cards", ["-dev " + ",".join(names[i:] + names[:i]) for i in range(1, len(names))]))
        ideas.append(("only one card", ["-dev " + name for name in names]))
        ideas.append(("both cards on every layer", ["-sm tensor -fa on"]))
    if names:
        ideas.append(("how the model is loaded", ["-lm none", "-lm dio"]))
        ideas.append(("space left free on each card", ["-fitt 512", "-fitt 256"]))
        ideas.append(("most used experts on the cards", ["-cmoe --moe-cache-mib %d --moe-cache-cpu-share %s" % (free * part // 100, share)
                                                          for part in (50, 70) for share in ("0", "0.5")]))
    ideas.append(("how much is read in one go", ["-b 2048 -ub 1024", "-b 2048 -ub 2048", "-b 4096 -ub 4096"]))
    ideas.append(("threads for writing", ["-t %d" % t for t in sorted({n, max(1, n * 3 // 4), max(1, n // 2)}, reverse=True)]))
    ideas.append(("threads for reading", ["-tb %d" % t for t in sorted({n, os.cpu_count() or n})]))
    ideas.append(("guessing ahead", ["--spec-type draft-mtp", "--spec-type ngram-mod", "--spec-type draft-mtp,ngram-mod"]))
    return ideas


# ── Strata: the settings are in a file, and the ones for several cards are off unless somebody asks for them ──

def strata_with(setup, change):
    """change: {"flags": {name: value, True or None = remove}, "env": {...}, "set": {...}}. The original is not touched."""
    command, config = setup[0], copy.deepcopy(setup[1])
    args = [str(w) for w in config.get("args") or []]
    for name, value in (change.get("flags") or {}).items():
        while name in args:
            at = args.index(name)
            end = at + 1
            while end < len(args) and not args[end].startswith("--"):
                end += 1
            del args[at:end]
        if value is not None:
            args += [name] if value is True else [name, str(value)]
    config["args"] = args
    if change.get("env"):
        config["env"] = dict(config.get("env") or {}, **change["env"])
    for name, value in (change.get("set") or {}).items():
        if value is None:
            config.pop(name, None)
        else:
            config[name] = value
    return command, config


def strata_ideas(config, answers=False):
    """What Strata offers for several unlike cards, from its own MULTI_GPU.md, and the few settings that its own tuner found worth it."""
    gpu = config.get("gpu")
    gpus = [g for g in gpu if g is not None] if isinstance(gpu, list) else []
    args = [str(w) for w in config.get("args") or []]
    layers = 40 if "qwen4" in json.dumps([config.get(k) for k in ("arch", "family", "model_name", "exe", "args")]).lower() else 48

    def flags(**values):
        return {"flags": {"--" + k.replace("_", "-"): v for k, v in values.items()}}

    def cut_near(setup):
        """Once more, close to the best cut so far."""
        try:
            best = int(setup[1].get("layer_split"))
        except (TypeError, ValueError):
            return []
        return [{"set": {"layer_split": str(k)}} for k in (best - 2, best + 2) if 2 <= k < layers - 1]

    ideas = []
    if len(gpus) > 1:
        # The last card is the main one: it runs the end of every step and the guesses. The faster card belongs there.
        ideas.append(("which card is the main one", [{"set": {"gpu": gpus[i:] + gpus[:i], "gpu_order": "as_given", "gpu_roles": None, "layer_split": "auto"}} for i in range(len(gpus))]))
        if len(gpus) == 2:
            ideas.append(("where the model is cut between the cards", [{"set": {"layer_split": str(round(layers * part))}} for part in (0.3, 0.4, 0.5, 0.6, 0.7)]))
            ideas.append(("the cut, more exactly", cut_near))
            ideas.append(("both cards at work at the same time", [flags(pipeline_windows=2)]))
        ideas.append(("the second card only as a store for experts", [dict(flags(peer_device=1), set={"layer_split": None})]))
        ideas.append(("only one card", [{"set": {"gpu": [g], "layer_split": None, "gpu_roles": None}} for g in gpus]))
        ideas.append(("how the cards read a prompt together", [{"env": {name: "1"}} for name in ("STRATA_SPLIT_OWN", "STRATA_PREFILL_HELP", "STRATA_SPLIT_MTP_BATCH", "STRATA_SPLIT_OVERLAP")]))
        ideas.append(("pieces of a prompt that fit the pipeline", [flags(prefill_pipe=1), flags(prefill_pipe=1024)]))
    ideas.append(("how much is read in one go", [flags(prefill=v) for v in ("auto", 1024, 2048, 4096)]))
    ideas.append(("how many words are guessed ahead", [flags(spec=v) for v in (2, 3, 4)] + [flags(spec_min_p=v) for v in (0.5, 0.7)]))
    ideas.append(("how fast the cards learn which experts are used", [flags(adapt_every=1, adapt_swaps=80, adapt_decay=0.97), flags(adapt_decay=0.9)]))
    reserve = args[args.index("--vram-reserve-mib") + 1] if "--vram-reserve-mib" in args[:-1] else ""
    if reserve.isdigit() and int(reserve) > 512:
        ideas.append(("space left free on each card", [flags(vram_reserve_mib=512)]))
    if answers:
        ideas.append(("smaller memory of the chat, which can change answers a little", [flags(kv="int8")]))
    return ideas


def strata_knows(exe, names):
    """The names that stand in the engine's program file or in a library beside it. Nothing is started for this."""
    files = [exe]
    try:
        files += [os.path.join(os.path.dirname(exe), f) for f in os.listdir(os.path.dirname(exe) or ".") if re.search(r"\.(so|dll)(\.|$)", f)]
    except OSError:
        pass
    found, longest = set(), max(map(len, names))
    for path in files:
        try:
            with open(path, "rb") as f:
                tail = b""
                while block := f.read(1 << 24):
                    # The whole name: "--spec" must not be found in "--spec-min-p".
                    found.update(n for n in names if n not in found and re.search(re.escape(n.encode()) + rb"(?![\w-])", tail + block))
                    tail = block[-longest - 1:]
        except OSError:
            continue
    return found


def names_in(change):
    return [*(change.get("flags") or {}), *(change.get("env") or {})]


def words(change):
    """A change as it is shown."""
    if not isinstance(change, dict):
        return shlex.join(change)
    parts = ["%s %s" % (k, "" if v is True else v) for k, v in (change.get("flags") or {}).items()] + ["%s=%s" % kv for kv in (change.get("env") or {}).items()]
    parts += ["%s %s" % (k, json.dumps(v)) for k, v in (change.get("set") or {}).items() if v is not None and k != "gpu_order"]
    return ", ".join(p.strip() for p in parts)


def usable(ideas, known):
    out = []
    for name, choices in ideas:
        good = [c for c in map(shlex.split, choices) if all(w in known for w in c if re.match(r"--?[A-Za-z]", w))]
        if good:
            out.append((name, good))
    return out


# ── Measuring ──

class Failed(Exception):
    pass


class Server:
    def __init__(self, setup, wait, folder=None):
        command, config = setup if isinstance(setup, tuple) else (setup, None)
        self.key, self.folder, self.config = secrets.token_hex(16), folder, None
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = "http://127.0.0.1:%d" % self.port
        self.wait, self.log = wait, tempfile.TemporaryFile()
        if config is not None:      # Strata reads its settings from a file. It gets a copy, with a key that only this run knows.
            handle, self.config = tempfile.mkstemp(".json", "strata-tune-")
            with open(handle, "w", encoding="utf-8") as f:
                json.dump(dict(config, port=self.port, host="127.0.0.1", api_key=self.key, open_browser=False), f)
        self.command = [w.replace("{port}", str(self.port)).replace("{config}", self.config or "") for w in command]

    def __enter__(self):
        extra = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {"start_new_session": True}
        env = {k: v for k, v in os.environ.items() if self.config is None or k != "STRATA_API_KEY"}
        env.update({"STRATA_NO_PRESET": "1"} if self.config else {})
        try:
            self.process = subprocess.Popen(self.command, stdout=self.log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, cwd=self.folder, env=env, **extra)
        except OSError as err:
            self.clean()
            raise Failed("it could not be started: %s" % err)
        end = time.monotonic() + self.wait
        try:
            while time.monotonic() < end:
                if self.process.poll() is not None:
                    raise Failed("the server stopped: " + self.last_words())
                for path in ("/health", "/v1/models"):
                    try:
                        with self.open(path, 5):
                            return self
                    except urllib.error.HTTPError as err:
                        if err.code != 404:
                            break           # it is still loading
                    except OSError:
                        break
                time.sleep(0.5)
            raise Failed("the server was not ready after %d s" % self.wait)
        except BaseException:
            self.__exit__()
            raise

    def open(self, path, seconds, body=None):
        return LOCAL.open(urllib.request.Request(self.url + path, body, {"Content-Type": "application/json", "Authorization": "Bearer " + self.key}), timeout=seconds)

    def clean(self):
        self.log.close()
        if self.config:
            os.unlink(self.config)
            self.config = None

    def last_words(self):
        self.log.seek(0, 2)
        self.log.seek(max(0, self.log.tell() - 4000))
        lines = [li.strip() for li in self.log.read().decode("utf-8", "replace").splitlines() if li.strip()]
        return (next((li for li in reversed(lines) if re.search(r"error|fail|out of memory|invalid|unknown|not ", li, re.I)), lines[-1] if lines else "no message"))[:200]

    def __exit__(self, *a):
        """Only what was started here is stopped, with everything it started itself."""
        for how in (signal.SIGTERM, None):
            if self.process.poll() is None:
                try:
                    if WINDOWS:
                        self.process.terminate() if how else self.process.kill()
                    else:
                        os.killpg(self.process.pid, how or signal.SIGKILL)
                except OSError:
                    pass
                try:
                    self.process.wait(30)
                except subprocess.TimeoutExpired:
                    pass
        self.clean()

    def ask(self, text, tokens, thinking=None, seconds=1800):
        body = {"model": self.model(), "messages": [{"role": "user", "content": text}], "max_tokens": tokens, "stream": True, "temperature": 0,
                "stream_options": {"include_usage": True}}
        if thinking is not None:
            body["chat_template_kwargs"] = {"enable_thinking": thinking}
        start, first, last, pieces, usage, said = time.monotonic(), None, None, 0, {}, []
        try:
            with self.open("/v1/chat/completions", seconds, json.dumps(body).encode()) as answer:
                for line in answer:
                    if not line.startswith(b"data: {"):
                        continue
                    data = json.loads(line[6:])
                    if data.get("error"):
                        raise Failed("the server said: %s" % str(data["error"])[:200])
                    usage = data.get("usage") or usage
                    delta = (data.get("choices") or [{}])[0].get("delta") or {}
                    word = (delta.get("reasoning_content") or delta.get("reasoning") or "") + (delta.get("content") or "")
                    if word:
                        last, pieces = time.monotonic(), pieces + 1
                        first = first or last
                        said.append(word)
        except urllib.error.HTTPError as err:
            raise Failed("the server refused a request (HTTP %d): %s" % (err.code, err.read(200).decode("utf-8", "replace")))
        except (OSError, ValueError) as err:
            raise Failed("the connection broke: %s %s" % (type(err).__name__, self.last_words()))
        if first is None:
            raise Failed("the server answered nothing")
        read, wrote = usage.get("prompt_tokens") or len(text) // 4, usage.get("completion_tokens") or pieces
        return {"read": read / max(first - start, 1e-6), "write": (wrote - 1) / max(last - first, 1e-6) if wrote > 1 else None, "tokens": read, "said": "".join(said)}

    def model(self):
        if not hasattr(self, "_model"):
            try:
                with self.open("/v1/models", 30) as answer:
                    self._model = json.load(answer)["data"][0]["id"]
            except (OSError, ValueError, LookupError, TypeError):
                self._model = "model"
        return self._model


def book(tokens, seed):
    """An invented list, different every time from the first line on, with one word hidden in the middle."""
    pick = random.Random(seed)
    lines = ["%d. The %s %s costs %d coins and stands in room %d." % (pick.randrange(10000), pick.choice(COLOURS), pick.choice(THINGS), pick.randrange(900),
             pick.randrange(99)) for _ in range(max(10, tokens // 21))]
    word = "".join(pick.choice("bdfgklmnprst") + pick.choice("aeiou") for _ in range(4))
    lines.insert(len(lines) // 2, "The secret word is %s." % word)
    return "\n".join(lines), word


def measure(command, a):
    """{"read", "write"} in tokens per second and whether the answer was right. The model has to find a word in a long text: a setting
    that is quick but wrong must not win."""
    with Server(command, a.wait, a.folder) as server:
        server.ask("Say hello.", 16)
        read, write, right = [], [], True
        for turn in range(a.rounds):
            for attempt in range(2):        # a small model may slip once, a broken setting fails every time
                text, word = book(a.new, "%s %s" % (time.time_ns(), attempt))
                got = server.ask(text + "\n\nWhat is the secret word? Answer with this word only.", 400, thinking=False)
                read.append(got["read"])
                found = word in got["said"].lower()
                if found:
                    break
            right = right and found
            story = server.ask("Write a long story about %s, at least 800 words." % STORIES[turn % len(STORIES)], a.answer)
            if story["write"] is None:
                raise Failed("the answer was too short to measure")
            write.append(story["write"])
    # The harmonic mean: total tokens by total time.
    return {"read": len(read) / sum(1 / r for r in read), "write": len(write) / sum(1 / w for w in write), "right": right}


def seconds(result, a):
    """How long one usual message takes. This is the only figure that decides."""
    return a.new / result["read"] + a.answer / result["write"]


def line(result, a):
    return "reads %6.0f/s, writes %5.1f/s, a message takes %5.1f s" % (result["read"], result["write"], seconds(result, a))


# ── The search ──

def search(start, groups, known, a, notes, say=print):
    def look(command):
        # A digest, because a run config can hold a key and the notes are a plain file.
        key = hashlib.sha256(json.dumps([command, a.new, a.answer, a.rounds], sort_keys=True).encode()).hexdigest()
        if key not in notes:
            try:
                notes[key] = measure(command, a)
            except Failed as err:
                notes[key] = {"failed": str(err)}
            notes.save()
        return notes[key]

    first = best = look(start)
    if "failed" in first:
        raise SystemExit("Your own command does not work here: " + first["failed"])
    command, check = start, first["right"]
    say("your command: " + line(first, a) + ("" if check else "\n  (The model does not solve the test question, so answers are not compared.)"))
    for name, choices in groups:
        say("\n" + name)
        base = command
        for change in choices(base) if callable(choices) else choices:
            candidate = strata_with(base, change) if isinstance(change, dict) else with_options(base, change, known)
            if candidate == base:
                continue
            got = look(candidate)
            if "failed" in got:
                verdict = "does not work here: " + got["failed"]
            elif check and not got["right"]:
                verdict = line(got, a) + "  WRONG ANSWER, not used"
            else:
                better = seconds(got, a) < seconds(best, a) * 0.97      # less than 3 % is noise
                verdict = line(got, a) + ("  <- better" if better else "")
                if better:
                    command, best = candidate, got
            say("  %-48s %s" % (words(change), verdict))
    if command != start:
        say("\nMeasuring both again, to be sure …")
        again, last = measure(start, a), measure(command, a)
        say("  your command: %s\n  the winner:   %s" % (line(again, a), line(last, a)))
        if seconds(last, a) >= seconds(again, a) * 0.99 or check and not last["right"]:
            say("  The gain did not last, so your command stays.")
            return start, again, again
        return command, again, last
    return start, first, first


class Notes(dict):
    def __init__(self, path, version):
        super().__init__()
        self.path, self.version = path, version
        try:
            with open(path, encoding="utf-8") as f:
                old = json.load(f)
            if old.get("version") == version:
                self.update(old["measured"])
        except (OSError, ValueError, KeyError, AttributeError):
            pass

    def save(self):
        with open(self.path + ".new", "w", encoding="utf-8") as f:
            json.dump({"version": self.version, "measured": self}, f, indent=1)
        os.replace(self.path + ".new", self.path)


def advice(found):
    for index, name, total, used, gen, width, most in found:
        print("  card %s: %s, %s MiB (%s in use), PCIe %s x%s" % (index, name, total, used, gen, width))
        if used.isdigit() and int(used) > 1500:
            print("    Something is using this card. Stop it first, or the result is worth little.")
        if width.isdigit() and most.isdigit() and int(width) < int(most):
            print("    It has only %s of %s lanes. In another slot it would read faster, because experts are sent over them." % (width, most))


def strata(a, command, p):
    try:
        with open(a.strata, encoding="utf-8") as f:
            config = json.load(f)
        exe = os.path.join(a.folder or ".", os.path.expanduser(str(config["exe"])))
    except (OSError, ValueError, KeyError, TypeError) as err:
        p.error("%s is not a run config of Strata: %r" % (a.strata, err))
    command = command or [sys.executable, "-m", "serve.server", "--engine", "strata", "--config", "{config}", "--host", "127.0.0.1", "--port", "{port}"]
    if not command[0:1] or not any("{config}" in w for w in command):
        p.error("write {config} where your command names the run config")
    ideas = strata_ideas(config, a.also_answers)
    names = sorted({n for _, choices in ideas if not callable(choices) for c in choices for n in names_in(c)})
    known = strata_knows(exe, names)
    if not known:
        print("The engine %s could not be searched, so everything is tried." % exe)
        known = set(names)
    groups = []
    for name, choices in ideas:
        good = choices if callable(choices) else [c for c in choices if known.issuperset(names_in(c))]
        if good and (not a.only or a.only.lower() in name.lower()):
            groups.append((name, good))
    print("%d settings to try.%s" % (sum(0 if callable(c) else len(c) for _, c in groups),
                                     " Not in this engine: " + ", ".join(sorted(set(names) - known)) if set(names) - known else ""))
    advice(cards())
    args = " ".join(str(w) for w in config.get("args") or [])
    if "--mtp" not in args and not config.get("qwen4_mtp") and config.get("drafting") in (None, "off"):
        print("  No draft layer is set up. Strata's own measurements put it at 15 to 27 % more writing speed: switch Drafting to Auto, then run this again.")
    if a.plan:
        for name, choices in groups:
            print("\n" + name + ("\n  (depends on the step before)" if callable(choices) else "".join("\n  " + words(c) for c in choices)))
        return 0
    try:
        stamp = "%s %s" % (os.path.getsize(exe), os.path.getmtime(exe))
    except OSError:
        stamp = "?"
    out = a.out if a.out.endswith(".json") else "strata-fastest.json"
    if os.path.exists(out) and os.path.samefile(out, a.strata):
        p.error("--out names your own run config. It is not overwritten")
    start = (command, config)
    best, before, after = search(start, groups, {}, a, Notes(out + ".measured", hashlib.sha256((exe + stamp).encode()).hexdigest()))
    if best == start:
        print("\nYour own settings are already the fastest of these.")
        return 0
    with open(os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:       # it may hold your key
        json.dump(best[1], f, indent=2)
    print("\nReading %+.0f %%, writing %+.0f %%, a whole message %.1f times as fast.\nThe settings are in %s. Start Strata with it; your own file is unchanged." % (
        (after["read"] / before["read"] - 1) * 100, (after["write"] / before["write"] - 1) * 100, seconds(before, a) / seconds(after, a), out))
    return 0


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--new", type=int, default=4000, help="tokens that are new in a usual message (default 4000)")
    p.add_argument("--answer", type=int, default=300, help="tokens of a usual answer (default 300)")
    p.add_argument("--rounds", type=int, default=2, help="measurements for each setting (default 2)")
    p.add_argument("--wait", type=int, default=900, help="longest time for loading the model, in seconds")
    p.add_argument("--try", action="append", default=[], dest="more", metavar='"NAME: OPTIONS | OPTIONS"', help="more settings to try, for any server")
    p.add_argument("--strata", metavar="CONFIG.json", help="your run config of Strata (strata-....json). It is read, never changed")
    p.add_argument("--folder", help="the folder in which the command runs; for Strata the one that contains serve/")
    p.add_argument("--also-answers", action="store_true", help="Strata: also try settings that can change answers a little")
    p.add_argument("--only", metavar="TEXT", help="only groups with this text in their name")
    p.add_argument("--plan", action="store_true", help="show what would be tried and stop")
    p.add_argument("--out", default="start-fastest" + (".bat" if WINDOWS else ".sh"), help="where the winner goes")
    p.add_argument("command", nargs=argparse.REMAINDER, help="-- and then your own command")
    a = p.parse_args(argv)
    command = a.command[1:] if a.command[:1] == ["--"] else a.command
    if a.strata:
        return strata(a, command, p)
    if not command:
        p.error("your command is missing, after --")
    text = run([command[0], "--help"])
    if not text:
        p.error("%s could not be started" % command[0])
    known, llama = options_of(text), "--n-gpu-layers" in text and "--ubatch-size" in text
    if llama:
        command = with_options(command, ["--port", "{port}", "--host", "127.0.0.1"], known)
    elif not any("{port}" in w for w in command):
        p.error("write {port} where your command names its port")
    ideas = llama_ideas(known, devices_of(command[0])) if llama else []
    for more in a.more:
        name, _, choices = more.partition(":")
        ideas.append((name.strip(), [c.strip() for c in choices.split("|") if c.strip()]))
    groups = [g for g in usable(ideas, known) if not a.only or a.only.lower() in g[0].lower()]
    skipped = [c for g in ideas for c in g[1] if shlex.split(c) not in [c2 for g2 in usable([g], known) for c2 in g2[1]]]
    print("%d settings to try. This program does not know %d others." % (sum(len(g[1]) for g in groups), len(skipped)))
    if not llama and not a.more:
        print('This is not llama.cpp, so name what to try with --try. The program itself offers:\n  ' + " ".join(sorted(n for n in known if n.startswith("--"))))
        return 1
    advice(cards())
    if a.plan:
        for name, choices in groups:
            print("\n" + name + "".join("\n  " + shlex.join(c) for c in choices))
        return 0
    version = hashlib.sha256((run([command[0], "--version"]) + text).encode()).hexdigest()
    best, before, after = search(command, groups, known, a, Notes(a.out + ".json", version))
    if best == command:
        print("\nYour own command is already the fastest of these.")
        return 0
    port = next((a.command[i + 1] for i, w in enumerate(a.command[:-1]) if w == "--port" and "{" not in a.command[i + 1]), "8080")
    host = next((a.command[i + 1] for i, w in enumerate(a.command[:-1]) if w == "--host"), "127.0.0.1")
    final = [w.replace("{port}", port) for w in (with_options(best, ["--host", host], known) if llama else best)]
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("@echo off\r\n" + subprocess.list2cmdline(final) + "\r\n" if WINDOWS else "#!/bin/sh\nexec " + shlex.join(final) + "\n")
    os.chmod(a.out, 0o755)
    print("\nReading %+.0f %%, writing %+.0f %%, a whole message %.1f times as fast.\nThe command is in %s." % (
        (after["read"] / before["read"] - 1) * 100, (after["write"] / before["write"] - 1) * 100, seconds(before, a) / seconds(after, a), a.out))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("\nStopped. What was measured is kept, so the next run goes on from here.")
