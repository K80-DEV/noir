"""The keys of AI services, sealed with the key of the vault."""
import contextlib
import json
import os
import sqlite3
import unittest
from unittest.mock import patch

import test_mobile_sync

SECRETS = "/api/mobile-sync/v1/secrets"


class KeySealTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        n = self.noir
        self.key = os.path.join(str(n.BASE), "vault.key")
        with open(self.key, "wb") as f:
            f.write(os.urandom(n.VAULT_KEY_BYTES))
        self.addCleanup(self.tidy)
        spot = patch.object(n, "_vault_key_candidates", lambda: [self.key])
        spot.start()
        self.addCleanup(spot.stop)
        os.environ.pop("VAULT_KEY_PATH", None)

    def tidy(self):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("DELETE FROM settings WHERE key LIKE '%_key_%' OR key IN ('v1_token','keys_sealed','model_provider')")
        with contextlib.suppress(OSError):
            os.unlink(self.key)

    def row(self, key, user="bob"):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            return db.execute("SELECT value FROM settings WHERE username=? AND key=?", (user, key)).fetchone()[0]

    def plain(self, key, value, user="bob"):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("INSERT OR REPLACE INTO settings (username,key,value) VALUES (?,?,?)", (user, key, value))

    def disk(self):
        return b"".join(open(str(self.noir.DB_PATH) + end, "rb").read() for end in ("", "-wal") if os.path.exists(str(self.noir.DB_PATH) + end))

    def test_old_keys_are_sealed_and_leave_the_file(self):
        n = self.noir
        for key in ("model_key_openai", "search_key_brave", "model_key_embed", "model_key_media", "v1_token"):
            self.plain(key, "sk-findme-" + key)
        self.plain("model_provider", "openai")
        self.assertEqual(n._keys_waits(), "", "a key in NOIR's own folder: by itself")
        self.assertEqual(n._keys_all(True), 5)
        self.assertNotIn(b"sk-findme-", self.disk())
        self.assertEqual(n.get_setting("search_key_brave", "", "bob"), "sk-findme-search_key_brave")
        self.assertEqual(self.row("model_provider"), "openai")
        self.assertEqual(n._keys_all(True), 0)
        n.set_setting("model_key_groq", "gsk-new", "bob")
        self.assertTrue(self.row("model_key_groq").startswith("CV1."))
        self.assertEqual(n.get_setting("model_key_groq", "", "bob"), "gsk-new")
        n.set_setting("model_key_groq", "", "bob")
        self.assertEqual(self.row("model_key_groq"), "")

    def test_a_sealed_key_belongs_to_one_place(self):
        n = self.noir
        n.set_setting("model_key_openai", "sk-1", "bob")
        self.plain("model_key_openai", self.row("model_key_openai"), "alice")
        self.plain("model_key_groq", self.row("model_key_openai"))
        self.assertEqual((n.get_setting("model_key_openai", "", "alice"), n.get_setting("model_key_groq", "", "bob")), ("", ""))

    def test_without_the_key_of_the_vault(self):
        n = self.noir
        n.set_setting("model_provider", "openai", "bob")
        n.set_setting("model_key_openai", "sk-1", "bob")
        cookie = self.login("bob")
        self.request(SECRETS + "/allow", cookie=cookie, body={"password": "fixture-password"})
        self.assertEqual(self.request(SECRETS, cookie=cookie)[1]["entries"]["model:openai"], "sk-1")
        away = self.key + ".away"
        os.rename(self.key, away)
        self.assertEqual(n.get_setting("model_key_openai", "", "bob"), "", "not from memory either")
        reply = self.request(SECRETS, cookie=cookie)[1]
        self.assertEqual((reply["entries"], reply["locked"]), ({}, ["model:openai"]))
        settings = self.request("/api/settings", cookie=cookie)[1]
        self.assertTrue(settings["model_key_locked"])
        self.assertIn("locked", n.model_config("bob")[1])
        self.assertEqual(n._f22_vault_reseal()[2], 1, "a backup says that something is missing")
        with open(self.key, "wb") as f:
            f.write(os.urandom(n.VAULT_KEY_BYTES))
        self.assertIsNone(n._vault_master_key(), "another key is not taken")
        n.set_setting("model_key_openai", "sk-2", "bob")
        self.assertEqual(n.get_setting("model_key_openai", "", "bob"), "sk-2", "a new one works at once")
        os.replace(away, self.key)
        self.assertEqual(n._keys_all(True), 1)

    def test_a_key_that_may_be_missing_needs_a_word(self):
        n = self.noir
        self.plain("model_key_openai", "sk-1")
        with patch.dict(os.environ, VAULT_KEY_PATH=self.key):
            self.assertEqual(n._keys_waits(), "off")
            n.set_setting("model_key_groq", "gsk", "bob")
            self.assertEqual(self.row("model_key_groq"), "gsk")
            self.assertIn(self.request("/api/vault-key/keys", cookie=self.login("bob"), body={"on": True})[0], (401, 403))
            owner = self.login(n.DAEMON_OWNER)
            reply = self.request("/api/vault-key/keys", cookie=owner, body={"on": True})
            self.assertEqual((reply[0], reply[1]["keys"]), (200, {"sealed": 2, "plain": 0, "waits": "", "locked": 0}))
            self.assertEqual(self.request("/api/vault-key/status", cookie=owner)[1]["keys"]["sealed"], 2)
            reply = self.request("/api/vault-key/keys", cookie=owner, body={"on": False})[1]["keys"]
            self.assertEqual((reply["sealed"], reply["plain"], self.row("model_key_openai")), (0, 2, "sk-1"))

    def test_waits_for_updates_and_for_the_second_server(self):
        n = self.noir
        self.plain("model_key_openai", "sk-1")
        n._F20_TRIAL.parent.mkdir(parents=True, exist_ok=True)
        n._F20_TRIAL.write_text("{}")
        try:
            self.assertIn("update", n._keys_waits())
        finally:
            n._F20_TRIAL.unlink()
        with patch.object(n, "_ha_on", lambda: True), patch.object(n, "_ha_active", lambda: True):
            for mark in (None, "", "0" * 32):
                with patch.object(n._ha, "peer", {"vault": mark}):
                    self.assertIn("second server", n._keys_waits())
            with patch.object(n._ha, "peer", {"vault": n._keys_mark()}):
                self.assertEqual(n._keys_waits(), "")
            with patch.object(n, "_ha_active", lambda: False):
                self.assertIn("active", n._keys_waits())

    def test_nothing_is_lost_if_sealing_goes_wrong(self):
        n = self.noir
        self.plain("model_key_openai", "sk-1")
        good = n.vault_decrypt
        with patch.object(n, "vault_decrypt", lambda *a: good(*a) + b"x"):
            self.assertEqual(n._keys_all(True), 0)
            n.set_setting("model_key_groq", "gsk", "bob")
        self.assertEqual((self.row("model_key_openai"), self.row("model_key_groq")), ("sk-1", "gsk"))
        calls = []
        def later(*a):
            calls.append(1)
            return good(*a) if len(calls) == 1 else b"other"
        with patch.object(n, "vault_decrypt", later), self.assertRaises(ValueError):
            n._keys_all(True)
        self.assertEqual(self.row("model_key_openai"), "sk-1")

    def test_a_backup_and_an_older_noir_get_open_keys(self):
        n = self.noir
        n.set_setting("model_key_openai", "sk-1", "bob")
        copy = os.path.join(self.scratch.name, "copy.db")
        with contextlib.closing(sqlite3.connect(n.DB_PATH)) as a, contextlib.closing(sqlite3.connect(copy)) as b:
            a.backup(b)
        n._keys_open_copy(copy)
        with contextlib.closing(sqlite3.connect(copy)) as db:
            self.assertEqual(db.execute("SELECT value FROM settings WHERE key='model_key_openai'").fetchone()[0], "sk-1")
        self.assertTrue(self.row("model_key_openai").startswith("CV1."))
        self.assertEqual(n._keys_cli(), 0)
        self.assertEqual((self.row("model_key_openai"), n._keys_waits()), ("sk-1", "off"))


if __name__ == "__main__":
    unittest.main()
