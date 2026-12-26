"""tools/tune_server.py with a stand-in for llama.cpp on two unlike cards, and with one for any other server."""
import contextlib
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(os.path.dirname(HERE), "tools"), HERE]
import tune_server as tune  # noqa: E402

PROGRAM = """#!%s
import sys
sys.path.insert(0, %r)
from pretend_server import Pretend
a = sys.argv[1:]
LLAMA = %r
if "--version" in a:
    print("version 1"); sys.exit()
if "--help" in a:
    print(LLAMA or "  --port N   port\\n  --cache-gb N   cache"); sys.exit()
if "--list-devices" in a:
    print("Available devices:\\n  CUDA0: RTX 3070 (8192 MiB, 7800 MiB free)\\n  CUDA1: Quadro RTX 4000 (8192 MiB, 7600 MiB free)"); sys.exit()
def has(text): return text in " ".join(a)
if has("-sm tensor"):
    print("error: tensor split is not implemented for this model"); sys.exit(1)
read, write = 4000, 400
if has("-dev CUDA1,CUDA0"): read *= 0.6
if has("-ub 2048"): read *= 2
if has("-ub 4096"): read *= 3
if has("--moe-cache-mib 7700"): write *= 1.6
if has("--cache-gb 6"): read *= 2
server = Pretend("split", int(a[a.index("--port") + 1]), reads=read, writes=write)
server.wrong = has("-ub 4096")
server.serve_forever()
"""
STRATA = """
import json, sys
sys.path.insert(0, %r)
from pretend_server import Pretend
c = json.load(open(sys.argv[sys.argv.index("--config") + 1]))
assert c["api_key"] != "my-own-key"
a = " ".join(c["args"])
if "--pipeline-windows" in a:
    print("error: two cards of one kind are needed"); sys.exit(1)
read, write = 2000, 300
cut = str(c.get("layer_split"))
read *= {"24": 1.5, "26": 1.7, "20": 1.2}.get(cut, 1)
if "--prefill 2048" in a: read *= 1.5
if len(c["gpu"]) == 1: write /= 2
Pretend("split", c["port"], reads=read, writes=write).serve_forever()
"""
HELP = """
-np,   --parallel N                     number of slots
-dev,  --device <dev1,dev2,..>          devices
-ngl,  --gpu-layers, --n-gpu-layers N   layers
-sm,   --split-mode {none,layer,row,tensor}
-fa,   --flash-attn [on|off|auto]       flash
-b,    --batch-size N                   batch
-ub,   --ubatch-size N                  physical batch
-cmoe, --cpu-moe                        experts in memory
--moe-cache-mib N                       cache
--moe-cache-cpu-share F                 share
--host HOST                             address
--port PORT                             port
"""


class Tune(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.before = os.getcwd()
        os.chdir(self.dir)
        self.addCleanup(os.chdir, self.before)

    def program(self, text):
        path = os.path.join(self.dir, "server")
        with open(path, "w") as f:
            f.write(PROGRAM % (sys.executable, HERE, text))
        os.chmod(path, stat.S_IRWXU)
        return path

    def tune(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = tune.main(["--new", "1500", "--answer", "60", "--rounds", "1", *args])
        return code, out.getvalue()

    def test_two_unlike_cards(self):
        path = self.program(HELP)
        code, said = self.tune("--", path, "-m", "Qwen4.gguf", "--ubatch-size", "512", "--port", "8090")
        self.assertEqual(0, code, said)
        with open("start-fastest.sh") as f:
            script = f.read()
        self.assertIn("-ub 2048", script)
        self.assertNotIn("--ubatch-size", script, "the old value under its other name is gone")
        self.assertIn("--moe-cache-mib 7700", script)
        self.assertNotIn("-dev", script)
        self.assertIn("--port 8090", script)
        self.assertRegex(said, r"-sm tensor.*does not work here: the server stopped: error: tensor split")
        self.assertRegex(said, r"-ub 4096.*WRONG ANSWER")
        self.assertNotIn("spec-type", said, "what the program does not know is not tried")
        with mock.patch.object(tune, "measure", side_effect=lambda command, a: self.fail("measured again")) as again:
            again.side_effect = lambda command, a: {"read": 1, "write": 1, "right": True}
            self.tune("--", path, "-m", "Qwen4.gguf", "--ubatch-size", "512", "--port", "8090")
            self.assertEqual(2, again.call_count, "only the last comparison, the rest is known")

    def test_strata(self):
        os.makedirs("serve")
        with open("engine", "wb") as f:       # only its text counts: which settings it knows
            f.write(b"\\0--pipeline-windows\\0--prefill\\0--spec-min-p\\0STRATA_SPLIT_OWN\\0--kv\\0")
        with open("serve/server.py", "w") as f:
            f.write(STRATA % HERE)
        mine = {"exe": "engine", "gpu": [1, 0], "gpu_roles": {"0": "main", "1": "helper"}, "api_key": "my-own-key", "model_name": "Qwen4-35B-A3B", "args": ["--prefill", "auto"]}
        with open("mine.json", "w") as f:
            json.dump(mine, f)
        code, said = self.tune("--strata", "mine.json", "--folder", ".")
        self.assertEqual(0, code, said)
        with open("strata-fastest.json") as f:
            best = json.load(f)
        self.assertEqual("26", best["layer_split"], said)         # 24 of the first round, then 2 further
        self.assertEqual(["--prefill", "2048"], best["args"])
        self.assertEqual("my-own-key", best["api_key"])
        self.assertNotIn("port", best)
        self.assertRegex(said, r"--pipeline-windows 2 .*does not work here: the server stopped: error: two cards")
        self.assertRegex(said, r"Not in this engine: .*--peer-device.*--spec,")
        self.assertIn("No draft layer", said)
        with open("mine.json") as f:
            self.assertEqual(mine, json.load(f))
        with open("strata-fastest.json.measured") as f:
            self.assertNotIn("my-own-key", f.read())
        self.assertFalse([f for f in os.listdir(tempfile.gettempdir()) if f.startswith("strata-tune-")])
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            self.tune("--strata", "mine.json", "--folder", ".", "--out", "mine.json")

    def test_any_other_server(self):
        path = self.program("")
        code, said = self.tune("--try", "cache: --cache-gb 6 | --unknown 3", "--", path, "--port", "{port}", "--cache-gb", "4")
        self.assertEqual(0, code, said)
        with open("start-fastest.sh") as f:
            self.assertRegex(f.read(), r"exec \S+ --port 8080 --cache-gb 6\n")
        self.assertNotIn("--unknown 3", said)
        code, said = self.tune("--", path, "--port", "{port}")
        self.assertEqual(1, code)
        self.assertIn("--cache-gb", said, "it shows what the program offers")

    def test_replacing_options(self):
        known = tune.options_of(HELP + "-t,    --threads N      threads\n")
        self.assertEqual({"-ub", "--ubatch-size"}, known["-ub"])
        self.assertEqual(["s", "-m", "x", "-ub", "1"], tune.with_options(["s", "-ub", "5", "-m", "x", "--ubatch-size=7"], ["-ub", "1"], known))
        self.assertEqual(["s", "-cmoe", "-np", "1"], tune.with_options(["s", "--cpu-moe", "-np", "1"], ["-cmoe", "-np", "1"], known))


if __name__ == "__main__":
    unittest.main()
