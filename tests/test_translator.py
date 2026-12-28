"""The live translator, and the services that speak."""
import array
import base64
import io
import json
import math
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync
import test_tasks


def tone(seconds=1.0, rate=16000):
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((1, 2, rate, 0, "NONE", ""))
        w.writeframes(array.array("h", [int(9000 * math.sin(i / 8)) for i in range(int(seconds * rate))]).tobytes())
    return out.getvalue()


class TranslatorTest(unittest.TestCase):
    setUpClass = classmethod(test_tasks.TasksTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        self.cookie = self.login("owner")
        self.addCleanup(self.noir.set_setting, "translator", "", "owner")

    def post(self, path, body):
        return self.request("/api/translator/" + path, cookie=self.cookie, body=body)[:2]

    def test_who_said_it(self):
        read = self.noir._tl_read
        self.assertEqual(read('{"from":"A","language":"de","text":"Hello"}', "de", "en"), {"from": "a", "language": "de", "text": "Hello"})
        self.assertEqual(read('```json\n{"from":"A","language":"en","text":"Hallo"}\n```', "de", "en")["from"], "b")
        self.assertEqual(read('{"from":"A","language":"fr-FR","text":"Hallo"}', "de", ""), {"from": "b", "language": "fr", "text": "Hallo"})
        self.assertEqual(read('{"from":"B","language":"","text":"x"}', "de", "en")["language"], "en")
        for wrong in ("Hallo", "{}", '{"text": 3}', "{broken"):
            self.assertIsNone(read(wrong, "de", "en"))

    def test_translate(self):
        asked = []

        def once(username, options, messages, most=1500):
            asked.append(messages)
            return '{"from":"B","language":"es","text":"Good morning"}'
        with patch.object(self.noir, "_tl_once", once):
            status, answer = self.post("text", {"text": "Buenos días", "a": "en", "b": "", "before": [["A", "Hi"], ["X", "no"], "odd"]})
            self.assertEqual((status, answer), (200, {"from": "b", "language": "es", "text": "Good morning"}))
            self.assertIn("A: Hi", asked[0][1]["content"])
            self.assertNotIn("X: no", asked[0][1]["content"])
            self.assertEqual(self.post("text", {"text": "x", "a": "en", "b": "es", "side": "a"})[1]["from"], "a")
            for wrong in ({"text": "x", "a": "en", "b": "en"}, {"text": "", "a": "en"}, {"text": "x"}, {"text": "x", "a": "klingon"}):
                self.assertEqual(self.post("text", wrong)[0], 400, wrong)
        with patch.object(self.noir, "_tl_once", lambda *a: "I will not answer in JSON"):
            self.assertEqual(self.post("text", {"text": "x", "a": "en", "b": "es"})[0], 400)
        self.assertEqual(self.request("/api/translator/text", body={"text": "x"})[0], 401)

    def test_typed_text(self):
        asked = []

        def once(username, options, messages, most=1500):
            asked.append(messages)
            return "<text>\nHallo\n</text></s>"
        text = ("A sentence. " * 100 + "\n\n") * 6 + "x" * 4000
        self.assertEqual("".join(self.noir._tl_pieces(text)), text)
        self.assertTrue(all(len(p) <= 3000 for p in self.noir._tl_pieces(text)))
        with patch.object(self.noir, "_tl_once", once):
            self.assertEqual(self.post("write", {"text": " Hello **you** ", "to": "de"}), (200, {"text": "Hallo", "to": "de"}))
            self.assertIn("Deutsch (de)", asked[0][0]["content"])
            self.assertIn("Hello **you**", asked[0][1]["content"])
            for wrong in ({"text": "x"}, {"text": " ", "to": "de"}, {"text": "x", "to": "klingon"}, {"text": "x" * 60_001, "to": "de"}):
                self.assertEqual(self.post("write", wrong)[0], 400, str(wrong)[:60])

    def test_options(self):
        status, view = self.post("options", {"voice": "featherless", "provider": "openai", "brain": "small", "odd": 1})
        self.assertEqual((status, view["options"]["voice"], view["options"]["brain"]), (200, "featherless", "small"))
        self.assertNotIn("odd", view["options"])
        self.assertIn("af_heart", [v["id"] for x in view["voices"] if x["id"] == "featherless" for v in x["voices"]["hexgrad/Kokoro-82M"]])
        for wrong in ({"voice": "nobody"}, {"provider": "nobody"}, {"brain": 5}, {"brain": "a\nb"}):
            self.assertEqual(self.post("options", wrong)[0], 400, wrong)
        self.assertEqual(self.request("/api/translator/view", cookie=self.cookie)[1]["options"]["voice"], "featherless")

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is not here")
    def test_hear(self):
        noir, heard = self.noir, []

        def hear(username, options, pcm, length):
            heard.append((options["ear"], options["language"], length, pcm.stat().st_size))
            return "Hola"
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "in").write_bytes(tone())
            noir._mt_decode(Path(folder, "in"), Path(folder, "out.pcm"), noir.threading.Event())
        import http.client
        with patch.object(noir._tl_tools, "hear", hear):
            def send(path):
                c = http.client.HTTPSConnection("127.0.0.1", self.server.server_port, timeout=30, context=self.trust)
                c.request("POST", path, tone(), {"Cookie": self.cookie, "Content-Type": "application/octet-stream"})
                r = c.getresponse()
                return r.status, json.loads(r.read())
            self.assertEqual(send("/api/translator/hear")[0], 400)          # nothing is chosen yet
            self.post("options", {"ear": "local:sense"})
            self.assertEqual(send("/api/translator/hear?language=es"), (200, {"text": "Hola"}))
            self.assertEqual(send("/api/translator/hear?language=xx")[0], 400)
        self.assertEqual(heard, [("local:sense", "es", 1000, 32000)])

    def test_every_service_that_speaks(self):
        noir, wav = self.noir, tone(0.1, 24000)
        pcm = base64.b64encode(b"\0\1" * 50).decode()
        answers = {"gemini": json.dumps({"steps": [{"content": [{"type": "audio", "data": pcm}]}]}).encode(),
                   "mistral": json.dumps({"audio_data": base64.b64encode(b"ID3x").decode()}).encode(), "groq": wav, "chutes": wav}
        for service, (title, base, how, models) in noir._SAY_CLOUD.items():
            asked = []

            def http(url, body, headers, timeout, most):
                asked.append((url, json.loads(body), headers))
                return answers.get(service, b"ID3sound"), None
            with patch.object(noir, "_f17_http", http):
                sound, err = noir._say(how, base, "k", models[0], "", "Hello.")
            self.assertIsNone(err, service)
            self.assertTrue(sound, service)
            url, body, headers = asked[0]
            self.assertTrue(url.startswith(base), service)
            self.assertIn("k", " ".join(headers.values()), service)
            voices = noir._say_voices(models[0])
            self.assertTrue(voices, service)
            self.assertIn(voices[0], url + json.dumps(body), service)
        self.assertEqual(noir._say_kind(wav), ("wav", "audio/wav"))

    def test_voices_from_the_service(self):
        noir, asked = self.noir, []
        self.assertEqual(noir._say_ask("openai", "https://api.featherless.ai/v1", "a/b")[0], "https://api.featherless.ai/v1/audio/voices?model=a%2Fb")
        self.assertEqual(noir._say_ask("openai", "https://openrouter.ai/api/v1", "m"), ["https://openrouter.ai/api/v1/models?output_modalities=speech"])
        self.assertEqual(noir._say_ask("gemini", "https://x", "m"), [])
        found = lambda answer: noir._say_found(answer, "m")
        self.assertEqual(found({"data": [{"id": "x", "supported_voices": ["a"]}, {"id": "M", "supported_voices": ["b", "b"]}]}), [{"id": "b", "name": "b"}])
        self.assertEqual(found({"voices": [{"voice_id": "Cw", "name": "Roger", "labels": {"gender": "male"}}]}), [{"id": "Cw", "name": "Roger \u00b7 male"}])
        self.assertEqual(found({"object": "list", "data": [{"id": "gpt", "object": "model"}]}), [])
        self.assertEqual(found("nothing"), [])
        noir.set_setting("model_key_elevenlabs", "sk-secret", noir.DAEMON_OWNER)

        def http(url, body, headers, timeout, most):
            asked.append((url, body, headers))
            return answer
        with patch.object(noir, "_f17_http", http):
            answer = json.dumps({"voices": [{"voice_id": "mine", "name": "My own"}]}).encode(), None
            status, view = self.request("/api/voices?service=elevenlabs&model=eleven_v4", cookie=self.cookie)[:2]
            self.assertEqual(status, 200)
            self.assertEqual(view["voices"][0], {"id": "mine", "name": "My own"})
            self.assertIn("George", [v["name"] for v in view["voices"]])
            self.assertEqual(asked[0][:2], ("https://api.elevenlabs.io/v1/voices", None))
            self.assertEqual(asked[0][2]["xi-api-key"], "sk-secret")
            answer = None, "provider returned HTTP 401: bad key sk-secret"
            view = noir._say_view(noir.DAEMON_OWNER, "elevenlabs", "")
            self.assertFalse(view["loaded"])
            self.assertTrue(view["voices"])
            self.assertNotIn("sk-secret", json.dumps(view))
        self.assertIn("save", noir._say_view(noir.DAEMON_OWNER, "https://evil.example", "m")["problem"])
        self.assertEqual(self.request("/api/voices?service=groq")[0], 401)

    def test_long_text_in_pieces(self):
        noir, asked = self.noir, []
        text = "This is a sentence of some length. " * 20

        def http(url, body, *a):
            asked.append(json.loads(body)["input"])
            return tone(0.5, 24000), None
        with patch.object(noir, "_f17_http", http):
            sound, err = noir._say("wav", "https://x", "k", "canopylabs/orpheus-v1-english", "", text.strip())
        self.assertIsNone(err)
        self.assertGreater(len(asked), 3)
        self.assertTrue(all(len(a) <= 200 for a in asked))
        self.assertEqual(" ".join(asked), text.strip())
        with wave.open(io.BytesIO(sound)) as w:
            self.assertEqual(w.getnframes(), 12000 * len(asked))
        self.assertEqual(["x" * 200, "x" * 50], noir._say_parts("x" * 250))

    def test_pictures_and_speech_with_a_saved_key(self):
        noir = self.noir
        for key in ("audiogen_mode", "audiogen_model", "model_key_featherless", "imagegen_mode", "model_key_together"):
            self.addCleanup(noir.set_setting, key, "", "owner")
        self.assertEqual(self.request("/api/settings", cookie=self.cookie, body={"audiogen_mode": "featherless", "audiogen_model": "", "imagegen_mode": "together"})[0], 200)
        noir.set_setting("model_key_featherless", "", "owner")
        self.assertIn("no API key for Featherless", noir._f17_resolved("audiogen", "owner")[4])
        noir.set_setting("model_key_featherless", "fk", "owner")
        self.assertEqual(noir._f17_resolved("audiogen", "owner"), ("https://api.featherless.ai/v1", "fk", "openai", "hexgrad/Kokoro-82M", None))
        noir.set_setting("model_key_together", "tk", "owner")
        self.assertEqual(noir._f17_resolved("imagegen", "owner")[:2], ("https://api.together.xyz/v1", "tk"))
        view = self.request("/api/settings", cookie=self.cookie)[1]["mediagen"]
        self.assertEqual(view["audio_mode"], "featherless")
        self.assertTrue([s for s in view["services"]["audiogen"] if s["id"] == "featherless"][0]["ready"])
        self.assertNotIn("fk", json.dumps(view))
        self.request("/api/settings", cookie=self.cookie, body={"audiogen_mode": "nobody"})
        self.assertEqual(noir._f17_mode("audiogen", "owner"), "off")

    def test_chutes_listens(self):
        noir = self.noir
        url, headers, body = noir._mt_request("chutes", "https://c", "m", "k", b"snd", True, None, "de", [])
        self.assertEqual((url, json.loads(body)["language"], json.loads(body)["return_timestamps"]), ("https://c/stt/whisper", "de", True))
        self.assertEqual(noir._mt_heard("chutes", {"text": "Hi", "chunks": [{"timestamp": [0.5, 1.5], "text": " Hi"}, {"timestamp": None, "text": "x"}]}), [[500, 1500, "Hi", None]])
        self.assertIsNone(noir._mt_heard("chutes", {"text": "Hi"}))


if __name__ == "__main__":
    unittest.main()
