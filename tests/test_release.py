"""The check before a release, and the database while somebody writes."""
import base64
import hashlib
import importlib.util
import json
import sqlite3
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import test_mobile_sync

spec = importlib.util.spec_from_file_location("release_check", Path(__file__).parent.parent / "tools" / "release_check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


class Release(unittest.TestCase):
    def test_a_receipt(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
        key = Ed25519PrivateKey.generate()
        pin = base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode()
        code = check.from_source()
        version = check.constant("VERSION")
        def manifest(**more):
            m = dict({"version": version, "nonce": 9, "files": [{"path": "cairn.py", "bytes": len(code), "sha256": hashlib.sha256(code).hexdigest()}]}, **more)
            m["sig"] = base64.b64encode(key.sign(json.dumps(m, sort_keys=True, ensure_ascii=True, separators=(",", ":")).encode())).decode()
            return m
        real = check.constant
        with patch.object(check, "constant", lambda name: pin if name == "_F20_PIN_B64" else real(name)):
            wrong = lambda m, c=code, **k: [n for n, ok in check.receipt(m, c, source=code, **k)["checks"].items() if not ok]
            self.assertEqual([], wrong(manifest(), before={"nonce": 8}))
            self.assertTrue(check.receipt(manifest(), code, source=code)["ok"])
            self.assertEqual(["nonce_is_higher"], wrong(manifest(), before={"nonce": 9}))
            self.assertEqual(["version"], wrong(manifest(version="0.1")))
            self.assertEqual(["signature"], wrong(dict(manifest(), nonce=10)))
            self.assertEqual({"sha256", "bytes", "same_as_source"}, set(wrong(manifest(), code + b"#")))
        self.assertIn("signature", [n for n, ok in check.receipt(manifest(), code, source=code)["checks"].items() if not ok])


class Database(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = test_mobile_sync.MobileSyncTest
        cls.addClassCleanup(cls.base.doClassCleanups)
        cls.base.setUpClass()

    def test_reading_and_writing_during_a_large_change(self):
        noir = self.base.noir
        large = sqlite3.connect(noir.DB_PATH, timeout=5)
        self.addCleanup(large.close)
        self.assertEqual("wal", large.execute("PRAGMA journal_mode").fetchone()[0])
        large.execute("BEGIN IMMEDIATE")
        large.execute("INSERT INTO settings(username, key, value) VALUES('zz', 'large', '1')")
        self.assertIsNone(noir.get_setting("nothing", None, "owner"))            # reading goes on
        done = []
        other = threading.Thread(target=lambda: (noir.set_setting("small", "2", "owner"), done.append(1)))
        other.start()
        other.join(6)            # longer than the old limit of 5 seconds
        self.assertEqual([], done)
        large.commit()
        other.join(10)
        self.assertEqual([1], done)
        self.assertEqual("2", noir.get_setting("small", None, "owner"))

    def test_leftovers_of_a_separation_do_not_stop_noir(self):
        noir = self.base.noir
        path = noir.STATE / "leftover.db"
        self.addCleanup(path.unlink)
        db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(db.close)
        db.execute("CREATE TABLE t(id TEXT PRIMARY KEY)")
        db.execute("CREATE TRIGGER ha_i_t AFTER INSERT ON t WHEN NOT EXISTS(SELECT 1 FROM ha_state WHERE k='applying') BEGIN SELECT 1; END")
        with self.assertRaises(sqlite3.OperationalError):
            db.execute("INSERT INTO t VALUES('a')")
        noir._ha_heal(path)
        db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(db.close)
        db.execute("INSERT INTO t VALUES('a')")
        # Triggers of a pairing that is alive stay. Another NOIR on this machine may use the same accounts.
        db.execute("CREATE TABLE ha_state(k TEXT PRIMARY KEY, v TEXT)")
        db.execute("CREATE TRIGGER ha_i_t AFTER INSERT ON t BEGIN SELECT 1; END")
        noir._ha_heal(path)
        self.assertEqual(1, db.execute("SELECT count(*) FROM sqlite_master WHERE type='trigger'").fetchone()[0])

    def test_a_late_thread_brings_no_triggers_back(self):
        noir = self.base.noir
        with patch.object(noir._ha, "cfg", None), patch.dict(noir._ha.schema, clear=True):
            noir._ha_track("c")
        with sqlite3.connect(noir.DB_PATH) as db:
            self.assertEqual([], db.execute("SELECT name FROM sqlite_master WHERE name LIKE 'ha~_%' ESCAPE '~'").fetchall())


if __name__ == "__main__":
    unittest.main()
