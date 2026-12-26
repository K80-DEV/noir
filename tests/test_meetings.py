"""Meetings: recording, writing down, telling voices apart, correcting, cleaning up, and what other users must not do.

The speech models are only used if NOIR_SPEECH_HOME names a folder with them. Everything else runs with stand-ins."""
import base64
import http.client
import http.server
import json
import math
import os
import shutil
import sqlite3
import stat
import struct
import subprocess
import threading
import time
import unittest
import urllib.parse
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync

FFMPEG = shutil.which("ffmpeg")


class Base(unittest.TestCase):
    request, login = classmethod(test_mobile_sync.MobileSyncTest.request.__func__), classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)
        cls.owner = cls.login("owner")
        with cls.noir._gr_db() as db:
            cls.noir._mt_tables(db)

    def setUp(self):
        with self.noir._gr_db() as db:
            db.execute("DELETE FROM meetings")
            db.execute("DELETE FROM settings WHERE key='meetings' OR key LIKE 'model_key_%'")
        self.master = os.urandom(32)
        self.enterContext(patch.object(self.noir, "_vault_master_key", lambda: self.master))

    def call(self, path, body=None, who=None, status=200):
        """One request as JSON."""
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=60, context=self.trust)
        raw = isinstance(body, bytes)
        try:
            client.request("GET" if body is None else "POST", "/api/meetings" + path, body if raw or body is None else json.dumps(body),
                           {"Cookie": who or self.alice, "Content-Type": "application/octet-stream" if raw else "application/json"})
            answer = client.getresponse()
            data = answer.read()
        finally:
            client.close()
        self.assertEqual(answer.status, status, data[:300])
        return json.loads(data) if "json" in answer.headers["Content-Type"] else data

    def meeting(self, turns, people, username="alice", state="done", sound=False, started=None, prints=None):
        noir = self.noir
        one = noir._mt_new(username, "Plan", state, started)
        one.update(turns=turns, people=[{"id": i, "name": n, "voice": None} for i, n in people.items()], length=60000,
                   prints={str(k): noir._mt_pack(noir._mt_unit(v)) for k, v in (prints or {}).items()})
        with noir._gr_db() as db:
            noir._mt_store(db, one)
        if sound:
            noir._mt_sound(one["id"]).parent.mkdir(parents=True)
            noir._mt_sound(one["id"]).write_bytes(bytes(range(256)) * 4)
        return one["id"]

    def work(self):
        while self.noir._mt_step():
            pass

    def until(self, key, state="done"):
        for _ in range(600):
            one = self.call("/" + key)
            if one["state"] == state:
                return one
            self.work()
            time.sleep(0.1)
        self.fail(one)


class LogicTest(Base):
    def test_voices_become_people(self):
        noir = self.noir
        a, b, c = [1.0, 0, 0], [0, 1.0, 0], [0, 0, 1.0]
        near = lambda v, w: noir._mt_unit([x + 0.3 * y for x, y in zip(v, w)])
        pieces = [([[0, 9000]], a), ([[9000, 15000]], b), ([[20000, 26000]], near(a, c)), ([[30000, 34000]], near(b, a)), ([[40000, 40800]], c)]
        groups = noir._mt_group(pieces)
        self.assertEqual([[p[0][0][0] for p in g] for g in groups][0][:2], [0, 20000])
        self.assertEqual(len(groups), 2)            # the short one decides nothing
        self.assertEqual(len(noir._mt_group(pieces, expected=1)), 1)
        self.assertEqual(len(noir._mt_group([([[0, 9000]], None), ([[9000, 15000]], None)])), 2)
        turns = noir._mt_turns([[([[0, 1000], [2000, 3000]], a)], [([[2500, 5000]], b)]])
        self.assertEqual(turns, [[0, 3000, 1], [3000, 5000, 2]])
        self.assertEqual([t[2] for t in noir._mt_turns([[([[0, 70000]], a)]], 30000)], [1, 1, 1])
        self.assertEqual(noir._mt_assign([[0, 900, " Hi ", None], [4900, 6000, "Yes", None], [9, 9, " ", None]], turns), [[0, 900, 1, "Hi"], [4900, 6000, 2, "Yes"]])
        self.assertEqual(noir._mt_join([[0, 900, 1, "Hi"], [1000, 2000, 1, "there"], [2000, 3000, 2, "你"], [3000, 4000, 2, "好"]]),
                         [[0, 2000, 1, "Hi there"], [2000, 4000, 2, "你好"]])

    def test_corrections_move_the_threshold(self):
        same = self.noir._mt_same_from
        fix = lambda s, alike: {"same": s, "alike": alike}
        self.assertEqual(same(0.65, []), 0.65)
        self.assertAlmostEqual(same(0.65, [fix(True, 0.5)]), 0.48)
        self.assertAlmostEqual(same(0.65, [fix(False, 0.7)]), 0.72)
        self.assertAlmostEqual(same(0.65, [fix(True, 0.5), fix(False, 0.6)]), 0.55 if 0.5 <= 0.6 else 0)
        self.assertEqual(same(0.65, [fix(False, 0.99)]), 0.88)
        self.assertEqual(same(0.65, [fix(True, None)]), 0.65)

    def test_names_that_people_say(self):
        name = self.noir._mt_spoken_name
        for text, want in {"Hello everyone, I'm Dana from sales.": "Dana", "my name is Jean-Luc Moreau, hi": "Jean-Luc Moreau", "Ich heiße Jürgen und": "Jürgen",
                           "меня зовут Анна и я": "Анна", "меня зовут так": None, "I'm German": None, "I'm sorry": None, "Hi, I'm Sorry": None, "我叫王小明。": "王小明",
                           "Sam here, can you hear me?": "Sam", "I'm Dana Monday": None, "My name is Dana Monday works": "Dana", "제 이름은 김민수입니다": "김민수"}.items():
            self.assertEqual(name(text), want, text)

    def test_words_are_learned(self):
        noir = self.noir
        self.assertEqual(noir._mt_fixes("we ask cube net is today", "we ask Kubernetes today"), [["cube net is", "Kubernetes"]])
        self.assertEqual(noir._mt_fixes("a nice day", "the nice day"), [])
        self.assertEqual(noir._mt_fixes("we go home now", "Completely Different Sentence About Budget"), [])
        words = [["cube net is", "Kubernetes"], ["here", "Hera"]]
        self.assertEqual(noir._mt_fix("The cube net is here, cube netis", words), "The Kubernetes here, cube netis")
        self.assertEqual(noir._mt_learn([["a1", "B"]], [["B", "a1"]]), [["B", "a1"]])

    def test_answers_of_services(self):
        heard = self.noir._mt_heard
        self.assertEqual(heard("deepgram", {"results": {"utterances": [{"start": 0.5, "end": 1.25, "transcript": "Hi.", "speaker": 0}]}}), [[500, 1250, "Hi.", "0"]])
        words = [{"text": t, "start": s, "end": s + 0.2, "type": k, "speaker_id": w} for t, s, k, w in
                 (("Hi", 0, "word", "a"), (" ", 0.2, "spacing", "a"), ("Bo.", 0.3, "word", "a"), (" ", 0.5, "spacing", "a"), ("Yes", 0.6, "word", "b"), ("(laughs)", 0.8, "audio_event", "b"))]
        self.assertEqual([h[2:] for h in heard("elevenlabs", {"words": words})], [["Hi Bo.", "a"], ["Yes", "b"]])
        info = [{"type": "word_info", "text": t, "start_offset": s, "end_offset": e, "speaker": "1"} for t, s, e in (("One", "0s", "0.4s"), ("two", "0.5s", "0.9s"), (".", "0.9s", "1s"))]
        self.assertEqual(heard("gemini", {"steps": [{"content": [{"annotations": info}]}]}), [[0, 1000, "One two.", "1"]])
        self.assertEqual(heard("own", {"segments": [{"start": 1, "end": 2, "text": " Hey "}]}), [[1000, 2000, "Hey", None]])
        for service in ("deepgram", "elevenlabs", "gemini", "openai"):
            self.assertIsNone(heard(service, {"text": "only text"}))
        self.assertEqual(heard("own", {"segments": [{"start": "x", "text": 4}, 5]}), [])

    def test_requests_to_services(self):
        ask = lambda service, model, **more: self.noir._mt_request(service, "https://x/v1", model, "KEY", b"SOUND", **dict(
            dict(timed=True, expected=3, language="de-DE", hints=["Hera", "NOIR"]), **more))
        url, headers, body = ask("deepgram", "nova-3")
        self.assertIn("diarize_model=latest&utterances=true&language=de-DE&keyterm=Hera&keyterm=NOIR", url)
        self.assertEqual((headers["Authorization"], body), ("Token KEY", b"SOUND"))
        url, headers, body = ask("elevenlabs", "scribe_v3")
        self.assertIn(b'name="num_speakers"\r\n\r\n3\r\n', body)
        self.assertEqual((url, headers["xi-api-key"]), ("https://x/v1/speech-to-text", "KEY"))
        url, _, body = ask("gemini", "gemini-3.5-transcribe")
        self.assertEqual(json.loads(body)["input"][0]["data"], base64.b64encode(b"SOUND").decode())
        self.assertNotIn("KEY", url)
        self.assertIn(b"diarized_json", ask("openai", "gpt-4o-transcribe-diarize")[2])
        self.assertIn(b"verbose_json", ask("groq", "whisper-large-v3")[2])
        self.assertIn(b"context_bias", ask("mistral", "voxtral-small-transcribe-3")[2])
        self.assertNotIn("Authorization", self.noir._mt_request("own", "http://x", "m", "", b"", True, None, "", [])[1])


class PageTest(Base):
    TURNS = [[0, 4000, 1, "Hello from cube net is"], [5000, 9000, 2, "Yes"], [9500, 12000, 1, "Good"], [20000, 21000, 3, "Bye"]]

    def make(self, **more):
        return self.meeting([list(t) for t in self.TURNS], {1: "", 2: "Bo", 3: ""}, prints={1: [1.0, 0, 0], 2: [0, 1.0, 0], 3: [0.9, 0.3, 0]}, **more)

    def test_only_mine(self):
        key = self.make(sound=True)
        self.assertEqual(len(self.call("")["meetings"]), 1)
        self.assertEqual(self.call("", who=self.bob)["meetings"], [])
        for path in ("", "/sound", "/text.md"):
            self.call("/" + key + path, who=self.bob, status=404)
        for action in ("rename", "person", "merge", "turn", "again", "halt", "delete", "keep", "stop", "mark"):
            body = {"id": key, "title": "x", "person": 1, "to": 2, "start": 0, "text": "x", "at": 1}
            self.assertIn("does not exist", self.call("/" + action, body, who=self.bob, status=400)["error"])
        self.call("/sound?id=" + key, b"abc", who=self.bob, status=400)
        self.assertNotIn("prints", self.call("/" + key))
        self.assertEqual(self.call("/../../x", status=404)["error"], "This meeting does not exist.")
        one = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=5, context=self.trust)
        one.request("GET", "/api/meetings")
        self.assertEqual(one.getresponse().status, 401)
        one.close()

    def test_correcting(self):
        key = self.make()
        self.call("/turn", {"id": key, "start": 0, "text": "Hello from Kubernetes"})
        self.assertEqual(self.call("/settings")["words"], [["cube net is", "Kubernetes"]])
        self.call("/person", {"id": key, "person": 1, "name": "Ada", "remember": True})
        self.assertEqual([(v["name"], v["heard"]) for v in self.call("/settings")["voices"]], [("Ada", 6500)])
        with sqlite3.connect(self.noir.DB_PATH) as db:
            self.assertTrue(db.execute("SELECT print FROM meeting_voices").fetchone()[0].startswith("CV1."))
        self.assertEqual(self.call("/settings", who=self.bob)["voices"], [])
        self.call("/merge", {"id": key, "person": 3, "to": 1})
        one = self.call("/turn", {"id": key, "start": 5000, "person": 0, "name": "Cy"})
        self.assertEqual([t[2] for t in one["turns"]], [1, 3, 1, 1])
        self.assertEqual({p["id"]: p["name"] for p in one["people"]}, {1: "Ada", 2: "Bo", 3: "Cy"})
        fixes = self.noir._mt_get(key)["corrections"]
        self.assertAlmostEqual(fixes[0]["alike"], 0.9 / math.sqrt(0.9), 5)
        self.assertEqual((fixes[1]["from"], fixes[1]["to"], fixes[1]["same"]), (2, 3, False))
        for body in ({"person": 9, "name": "x"}, {"person": True, "name": "x" * 61}, {"person": 2, "name": "", "remember": True}):
            self.call("/person", dict(body, id=key), status=400)
        self.call("/turn", {"id": key, "start": 77, "text": "x"}, status=400)
        voice = self.call("/settings")["voices"][0]["id"]
        self.call("/forget", {"voice": voice}, who=self.bob)
        self.assertEqual(len(self.call("/settings")["voices"]), 1)
        self.assertEqual(self.call("/forget", {"voice": voice})["voices"], [])
        self.assertEqual(self.call("/forget", {"word": "cube net is"})["words"], [])

    def test_exports_and_sound(self):
        key = self.make(sound=True)
        self.call("/mark", {"id": key, "at": 9400})
        text = self.call("/" + key + "/text.md").decode()
        self.assertIn("**0:05 Bo:** Yes\n\n**0:09 Marked**\n\n**0:09 Person 1:** Good", text)
        self.assertIn("1\n00:00:00,000 --> 00:00:04,000\nPerson 1: Hello", self.call("/" + key + "/text.srt").decode())
        client = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=5, context=self.trust)
        for wish, status, size, first in ((None, 200, 1024, 0), ("bytes=10-19", 206, 10, 10), ("bytes=1000-", 206, 24, 232), ("bytes=-6", 206, 6, 250), ("bytes=5000-", 416, 0, None)):
            client.request("GET", "/api/meetings/%s/sound" % key, headers=dict({"Cookie": self.alice}, **({"Range": wish} if wish else {})))
            answer = client.getresponse()
            data = answer.read()
            self.assertEqual((answer.status, len(data), data[0] if data else None), (status, size, first), wish)
        client.close()
        self.call("/delete", {"id": key, "only_sound": True})
        self.assertFalse(self.call("/" + key)["sound"])
        self.call("/again", {"id": key}, status=400)
        self.call("/delete", {"id": key})
        self.call("/" + key, status=404)

    def test_options(self):
        for body in ({"ear": "local:../x"}, {"ear": "cloud:nope"}, {"keep_last": -1}, {"keep_last": True}, {"clean": 1}, {"voices": "x"}, {"language": "a b"}, {"url": "x\ny"}):
            self.call("/settings", body, status=400)
        self.call("/load", {"what": "voices"}, status=400)                    # alice is no admin
        self.assertIn("Only the owner", self.call("/settings", {"ear": "own", "url": "http://127.0.0.1:9/v1"}, status=400)["error"])
        got = self.call("/settings", {"ear": "own", "url": "http://192.168.1.5/v1", "key": "SECRET-1"}, who=self.owner)
        self.assertTrue(got["ears"]["own"])
        self.assertNotIn("SECRET-1", json.dumps(got))
        self.assertFalse(self.call("/settings", {"url": "http://192.168.1.6/v1"}, who=self.owner)["ears"]["own"])     # not sent to the new address
        got = self.call("/settings", {"ear": "cloud:deepgram", "key": "SECRET-2"}, who=self.owner)
        self.assertTrue(next(c for c in got["ears"]["cloud"] if c["id"] == "cloud:deepgram")["ready"])

    def test_old_ones_go(self):
        day = 86400
        keys = [self.make(sound=True, started=time.time() - n * day) for n in (1, 20, 40, 60)]
        self.call("/keep", {"id": keys[3], "keep": True})
        self.assertEqual(self.call("/tidy", {"keep_last": 0, "delete_days": 30, "delete_text": False})["count"], 1)
        self.call("/settings", {"delete_days": 30})
        self.noir._mt_tidy()
        self.assertEqual([m["sound"] for m in self.call("")["meetings"]], [True, True, False, True])
        self.call("/settings", {"delete_days": 0, "keep_last": 1, "delete_text": True})
        self.noir._mt_tidy()
        self.assertEqual([m["id"] for m in self.call("")["meetings"]], [keys[0], keys[3]])

    def test_downloads_are_checked(self):
        noir, folder = self.noir, Path(self.scratch.name) / "load"
        source = Path(self.scratch.name) / "model"
        source.write_bytes(b"model")
        state = {"done": 0}
        with self.assertRaisesRegex(noir._MtError, "did not arrive as expected"):
            noir._mt_fetch(source.as_uri(), folder / "m", 5, "0" * 64, state)
        self.assertEqual(list(folder.iterdir()), [])
        noir._mt_fetch(source.as_uri(), folder / "m", 5, noir.hashlib.sha256(b"model").hexdigest(), {"done": 0})
        self.assertEqual((folder / "m").read_bytes(), b"model")


def tone(path, seconds, kind):
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "lavfi", "-i", "sine=frequency=300:duration=%d" % seconds, *kind, str(path)], check=True)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class SoundTest(Base):
    """With the real ffmpeg, a stand-in for whisper.cpp and one for a service."""
    def setUp(self):
        super().setUp()
        case, self.asked, self.plan = self, [], []
        home = Path(self.scratch.name) / "whisper"
        home.mkdir(exist_ok=True)
        cli = home / "whisper-cli"
        cli.write_text("#!/usr/bin/env python3\nimport json,sys,wave\na=sys.argv\nw=wave.open(a[a.index('-f')+1])\nms=w.getnframes()*1000//w.getframerate()\n"
                       "open(a[a.index('-of')+1]+'.json','w').write(json.dumps({'transcription':[{'offsets':{'from':0,'to':ms//2},'text':' Hi, my name is Dana.'},"
                       "{'offsets':{'from':ms//2,'to':ms},'text':' [MUSIC]'}]}))\nopen(%r,'a').write(' '.join(a[1:])+chr(10))\n" % str(home / "calls"))
        cli.chmod(cli.stat().st_mode | stat.S_IXUSR)
        (home / "ggml-tiny.bin").write_bytes(b"")
        self.calls = home / "calls"
        self.calls.unlink(missing_ok=True)
        self.enterContext(patch.object(self.noir, "F14_WHISPER", str(cli)))
        self.enterContext(patch.object(self.noir, "F14_WHISPER_MODEL", str(home / "ggml-tiny.bin")))
        self.enterContext(patch.object(self.noir, "F14_FFMPEG", FFMPEG))

        class Service(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                case.asked.append((self.path, dict(self.headers), body))
                status, answer = case.plan.pop(0) if case.plan else (200, {"text": "Fine."})
                data = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
        self.service = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=self.service.serve_forever, daemon=True).start()
        self.addCleanup(self.service.server_close)
        self.addCleanup(self.service.shutdown)

    def add(self, name, kind, seconds=4, who=None):
        path = Path(self.scratch.name) / name
        tone(path, seconds, kind)
        return self.call("/add?title=" + urllib.parse.quote("Old meeting") + "&at=1700000000000", path.read_bytes(), who=who)["id"]

    def test_a_recording_is_taken_in_and_written_down(self):
        self.call("/settings", {"ear": "whisper:ggml-tiny.bin", "language": "de"})
        for name, kind in (("a.mp3", []), ("b.mp4", ["-f", "mp4"]), ("c.webm", ["-c:a", "libopus"])):
            one = self.until(self.add(name, kind))
            self.assertEqual([t[2:] for t in one["turns"]], [[None, "Hi, my name is Dana."]])
            self.assertEqual((one["title"], int(one["started"]), one["sound"], one["by"]), ("Old meeting", 1700000000, True, "Whisper tiny"))
            self.assertAlmostEqual(one["length"], 4000, delta=150)
            self.assertFalse(self.noir._mt_folder(one["id"]).exists())
        self.assertIn("-l de", self.calls.read_text())
        self.assertNotIn("-ng", self.calls.read_text())
        self.call("/settings", {"compute": "cpu"})
        self.call("/again", {"id": one["id"], "expected": 2})
        self.assertEqual(self.until(one["id"])["expected"], 2)
        self.assertIn("-ng", self.calls.read_text())
        with sqlite3.connect(self.noir.DB_PATH) as db:         # what backups, the second server and the cleaning of uploads go by
            self.assertEqual(db.execute("SELECT count(*) FROM attachments WHERE conv_id=?", ("meeting-" + one["id"],)).fetchone()[0], 1)
            self.noir._v15_upload_hygiene(db)
        os.utime(self.noir._mt_sound(one["id"]).parent, (1, 1))
        with sqlite3.connect(self.noir.DB_PATH) as db:
            self.noir._v15_orphan_upload_dirs(db)
        self.assertTrue(self.noir._mt_sound(one["id"]).is_file())

    def test_files_that_are_no_sound(self):
        self.call("/settings", {"ear": "whisper:ggml-tiny.bin"})
        secret = Path(self.scratch.name) / "secret.wav"
        tone(secret, 2, [])
        for bad in (b"hello", b"#EXTM3U\n#EXTINF:2,\nfile://%s\n#EXT-X-ENDLIST\n" % str(secret).encode(), b"ffconcat version 1.0\nfile %s\n" % str(secret).encode()):
            key = self.call("/add?title=x", bad)["id"]
            one = self.until(key, "stopped")
            self.assertIn("no sound that can be read", one["problem"])
            self.assertFalse(one["sound"])
        self.call("/add?title=x", b"", status=413)

    def test_recording_piece_by_piece(self):
        self.call("/settings", {"ear": "whisper:ggml-tiny.bin"})
        path = Path(self.scratch.name) / "live.webm"
        tone(path, 60, ["-c:a", "libopus", "-cluster_time_limit", "2000", "-live", "1"])
        data = path.read_bytes()
        key = self.call("/start", {"title": "Now"})["id"]
        at = 0
        for start in range(0, len(data), 40000):
            piece = data[start:start + 40000]
            self.assertEqual(self.call("/sound?id=%s&at=%d" % (key, at), piece)["size"], at + len(piece))
            self.assertEqual(self.call("/sound?id=%s&at=%d" % (key, at), piece)["size"], at + len(piece))       # sent twice, taken once
            at += len(piece)
        for _ in range(300):
            one = self.call("/" + key)
            if len(one["turns"]):
                break
            time.sleep(0.1)
        self.assertEqual(one["state"], "records")
        self.assertIn("Dana", one["turns"][0][3], one)
        self.call("/turn", {"id": key, "start": one["turns"][0][0], "text": "Hi, my name is Dina."})
        self.call("/stop", {"id": key})
        one = self.until(key)
        self.assertEqual(one["turns"][0][3], "Hi, my name is Dina.")            # what was corrected on the way stays
        self.assertAlmostEqual(one["length"], 60000, delta=300)
        self.assertTrue(one["sound"])
        self.assertEqual(self.noir._mt_open, {})
        self.call("/sound?id=" + key, b"more", status=410)

    def test_a_recording_survives_the_end_of_the_server(self):
        self.call("/settings", {"ear": "whisper:ggml-tiny.bin", "live": False})
        path = Path(self.scratch.name) / "cut.webm"
        tone(path, 6, ["-c:a", "libopus"])
        key = self.call("/start", {})["id"]
        self.call("/sound?id=%s&at=0" % key, path.read_bytes()[:-500])
        self.noir._mt_open.clear()                       # as after a crash
        self.noir._mt_end(key)
        self.assertGreater(self.until(key)["length"], 4000)

    def test_own_server_with_and_without_times(self):
        self.call("/settings", {"ear": "own", "url": "http://127.0.0.1:%d/v1" % self.service.server_port, "model": "m1", "key": "TOP"}, who=self.owner)
        self.plan = [(503, {}), (200, {"segments": [{"start": 0, "end": 2, "text": "One."}, {"start": 2, "end": 3, "text": "Two."}]})]
        with patch.object(self.noir.threading.Event, "wait", lambda self, timeout=None: self.is_set()):
            self.noir._mt_wake.set()
            key = self.add("own.mp3", [], who=self.owner)
            self.work()
        one = self.call("/" + key, who=self.owner)
        self.assertEqual(one["turns"], [[0, 3000, None, "One. Two."]], one)
        self.assertEqual(self.asked[0][0], "/v1/audio/transcriptions")
        self.assertEqual(self.asked[0][1]["Authorization"], "Bearer TOP")
        self.asked.clear()
        self.call("/again", {"id": key}, who=self.owner)
        self.work()
        self.assertEqual(self.call("/" + key, who=self.owner)["turns"][0][3], "Fine.")
        self.assertEqual(len(self.asked), 2)                      # the first one asked for times and got none
        self.plan = [(401, {"error": {"message": "Bad key TOP"}})]
        self.call("/again", {"id": key}, who=self.owner)
        self.work()
        one = self.call("/" + key, who=self.owner)
        self.assertEqual((one["state"], one["problem"]), ("stopped", "your server refused it (HTTP 401): Bad key [key]"))
        self.assertEqual(one["turns"][0][3], "Fine.")             # nothing is lost

    def test_the_sound_does_not_have_to_stay(self):
        self.call("/settings", {"ear": "whisper:ggml-tiny.bin", "keep_sound": False, "auto": False})
        key = self.add("gone.mp3", [])
        self.work()
        self.assertEqual(self.call("/" + key)["state"], "new")
        self.call("/again", {"id": key})
        one = self.until(key)
        self.assertEqual((one["sound"], len(one["turns"])), (False, 1))


SPEECH = os.environ.get("NOIR_SPEECH_HOME")


@unittest.skipUnless(SPEECH and FFMPEG, "needs the speech models")
class ModelTest(SoundTest):
    """The same with real models: python/, voices/, noise/, sense/ and sample.wav, where 4 people speak."""
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(self.noir, "_MT_HOME", Path(SPEECH)))
        self.sample = (Path(SPEECH) / "sample.wav").read_bytes()

    def test_four_people(self):
        for clean in (False, True):
            self.call("/settings", {"ear": "local:sense", "clean": clean})
            one = self.until(self.call("/add?title=x", self.sample)["id"])
            self.assertEqual(len(one["people"]), 4, one)
            self.assertGreater(len(one["turns"]), 5)
        self.call("/person", {"id": one["id"], "person": 1, "name": "Li", "remember": True})
        one = self.until(self.call("/add?title=y", self.sample)["id"])
        self.assertEqual([p["name"] for p in one["people"]], ["Li", "", "", ""])
        self.call("/again", {"id": one["id"], "expected": 2})
        self.assertEqual(len(self.until(one["id"])["people"]), 2)

    def test_whisper_with_voices_of_this_server(self):
        self.call("/settings", {"ear": "whisper:ggml-tiny.bin"})
        one = self.until(self.call("/add?title=x", self.sample)["id"])
        self.assertEqual([p["name"] for p in one["people"]], ["Dana"])

    def test_writing_along(self):
        self.call("/settings", {"ear": "local:sense"})
        path = Path(self.scratch.name) / "talk.webm"
        subprocess.run([FFMPEG, "-v", "error", "-y", "-i", str(Path(SPEECH) / "sample.wav"), "-c:a", "libopus", "-cluster_time_limit", "2000", str(path)], check=True)
        key = self.call("/start", {})["id"]
        self.call("/sound?id=%s&at=0" % key, path.read_bytes())
        self.call("/stop", {"id": key})
        one = self.until(key)
        self.assertIn(len(one["people"]), (3, 4, 5), one)
        self.assertGreater(len(one["turns"]), 5)


if __name__ == "__main__":
    unittest.main()
