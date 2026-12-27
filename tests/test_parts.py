"""NOIR in parts, the one file made of them for a release, and the optional Rust part."""
import ast
import importlib.util
import os
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent


def load(path, name, folder):
    env = dict(os.environ, NOIR_HOME=str(folder / "data"), NOIR_REGISTRY=str(folder / "users.db"))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(os.environ, env):
        spec.loader.exec_module(module)
    return module


def names(tree):
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            yield node.name


class PartsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.folder)
        cls.noir = load(ROOT / "noir.py", "noir_parts", cls.folder)
        cls.env = dict(os.environ, NOIR_HOME=str(cls.folder / "data"), NOIR_REGISTRY=str(cls.folder / "users.db"))
        cls.release = cls.folder / "cairn.py"
        cls.pack(ROOT / "noir.py", cls.release)

    @classmethod
    def pack(cls, code, target):
        subprocess.run([sys.executable, str(code), "--pack-release", str(target)], env=cls.env, check=True, capture_output=True, timeout=60)

    def load(self, path, name):
        return load(path, name, self.folder)

    def test_every_file_is_listed_once(self):
        self.assertEqual(sorted(p.stem for p in (ROOT / "server").glob("*.py")), sorted(self.noir._PARTS))
        used = re.findall(r'\b_web\("([^"]+)"', "".join(p.read_text(encoding="utf-8") for p in (ROOT / "server").glob("*.py")))
        self.assertEqual(sorted(p.name for p in (ROOT / "server" / "web").iterdir()), sorted(used))

    def test_no_name_is_taken_twice(self):
        # The parts share their names: a second function of the same name would silently replace the first.
        where = {}
        for part in self.noir._PARTS:
            for name in names(ast.parse((ROOT / "server" / (part + ".py")).read_text(encoding="utf-8"))):
                self.assertNotIn(name, where, "%s is in %s and in %s" % (name, where.get(name), part))
                where[name] = part

    def test_a_release_is_the_same_program(self):
        shutil.copytree(ROOT / "server", self.folder / "source" / "server")
        os.symlink(ROOT / "connectors", self.folder / "source" / "connectors")
        shutil.copy(ROOT / "noir.py", self.folder / "source" / "cairn.py")
        source, release = self.load(self.folder / "source" / "cairn.py", "noir_source"), self.load(self.release, "noir_release")
        only_source = {"_PARTS", "_part_file", "_load_parts", "_web"}
        self.assertEqual({n for n in vars(source) if not n.startswith("__")} - only_source, {n for n in vars(release) if not n.startswith("__")})
        pages = [n for n, v in vars(source).items() if isinstance(v, str) and len(v) > 3000 and n != "_CX_BUNDLE"]
        self.assertGreater(len(pages), 10)
        for name in pages:
            self.assertEqual(getattr(source, name), getattr(release, name), name)
            self.assertNotIn("@@", re.sub(r"@@ -\d", "", getattr(source, name)), name)
        for name in dir(source.MaraHandler):
            self.assertTrue(hasattr(release.MaraHandler, name), name)
        self.pack(ROOT / "noir.py", self.folder / "again.py")
        self.assertEqual(self.release.read_bytes(), (self.folder / "again.py").read_bytes())

    def test_a_changed_part_changes_the_fingerprint(self):
        copy = self.folder / "changed"
        shutil.copytree(ROOT / "server", copy / "server")
        os.symlink(ROOT / "connectors", copy / "connectors")
        shutil.copy(ROOT / "noir.py", copy)
        before = self.load(copy / "noir.py", "noir_before").DAEMON_BUILD_SHA
        with open(copy / "server" / "web" / "chat.html", "a", encoding="utf-8") as page:
            page.write("<!-- -->")
        self.assertNotEqual(before, self.load(copy / "noir.py", "noir_after").DAEMON_BUILD_SHA)

    def test_what_cannot_work_says_so(self):
        alone = self.folder / "alone.py"
        shutil.copy(ROOT / "noir.py", alone)
        said = subprocess.run([sys.executable, str(alone), "--pack-release", "x"], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(1, said.returncode)
        self.assertIn("--pack-release cairn.py", said.stderr)
        self.assertNotIn("Traceback", said.stderr)
        said = subprocess.run([sys.executable, str(self.release), "--pack-release", "x"], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertIn("packed already", said.stderr)


class NearnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, folder)
        cls.noir = load(ROOT / "noir.py", "noir_near", folder)

    def rows(self, size):
        dice = random.Random(size)
        return [[dice.gauss(0, 1) / size ** 0.5 for _ in range(size)] for _ in range(6)]

    def check(self, near_of):
        for size in (16, 100, 1024, 4096):
            question, *stored = self.rows(size)
            near = near_of(question)
            for row in stored:
                packed = self.noir._vec_pack(row)
                want = sum(a * b for a, b in zip(question, struct.unpack("<%df" % size, packed)))
                self.assertAlmostEqual(want, near(packed), places=5)

    def test_python(self):
        with patch.object(self.noir, "_VEC_NATIVE", None):
            self.check(self.noir._vec_near)
            with patch.object(self.noir.sys, "byteorder", "big"):
                self.check(self.noir._vec_near)

    @unittest.skipUnless(shutil.which("rustc"), "needs rustc")
    def test_rust(self):
        with tempfile.TemporaryDirectory() as folder:
            source, library = ROOT / "native" / "noir_native.rs", Path(folder, "noir_native.so")
            subprocess.run(["rustc", "-O", "-C", "panic=abort", "-C", "strip=symbols", "--crate-type", "cdylib", str(source), "-o", str(library)],
                           check=True, capture_output=True, timeout=100)
            with patch.object(self.noir, "__file__", folder + "/cairn.py"):
                native = self.noir._vec_native()
                self.assertIsNotNone(native)
                with patch.object(self.noir, "_VEC_NATIVE", native):
                    self.check(self.noir._vec_near)
                    with self.assertRaises(ValueError):     # never read past the end of a short row
                        self.noir._vec_near([0.5] * 32)(b"\0" * 64)
                Path(folder, "broken").mkdir()     # a folder of its own: a path that was loaded once stays loaded
                Path(folder, "broken", "noir_native.so").write_bytes(b"not a library")
                with patch.object(self.noir, "__file__", folder + "/broken/cairn.py"), self.assertLogs("cairn", "WARNING"):
                    self.assertIsNone(self.noir._vec_native())

    def test_without_the_library(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(self.noir, "__file__", folder + "/cairn.py"):
            self.assertIsNone(self.noir._vec_native())


if __name__ == "__main__":
    unittest.main()
