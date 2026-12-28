"""Rules of two servers that need no second process: scheduled tasks, database changes, settings, and the witness."""
import contextlib
import hashlib
import hmac
import json
import os
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync
from ha_pair import SOURCE, free_port

SCHEMA = Path(__file__).with_name("ha_schema.json")


class RulesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = test_mobile_sync.MobileSyncTest
        cls.addClassCleanup(cls.base.doClassCleanups)
        cls.base.setUpClass()
        cls.noir, cls.owner = cls.base.noir, cls.base.login("owner")

    def setUp(self):
        noir = self.noir
        cfg = noir._ha_new_config(id="a", node=1, name="alpha", key="", role="active", epoch=3, peer={"id": "b", "name": "beta", "links": ["10.0.0.2:8471"]})
        noir._ha.cfg = cfg
        noir._ha.repairs.clear()
        noir._ha.latch.clear()
        self.addCleanup(setattr, noir._ha, "cfg", None)
        noir._ha_track("c")
        noir._ha_track("u")
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db, db:
            noir._f18_ensure_tasks(db)
            db.execute("DELETE FROM tasks")

    def task(self, tid, **ha):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("INSERT INTO tasks(id,owner,name,cron,prompt,enabled,runs_on,created_at,ha) VALUES(?,'owner',?,'* * * * *','go',1,'server',1,?)",
                       (tid, tid, json.dumps(ha) if ha else None))
        return {"id": tid, "owner": "owner", "ha": json.dumps(ha) if ha else None}

    def test_a_stolen_key_does_not_open_old_messages(self):
        noir, ha = self.noir, self.noir._ha
        ha.cfg["key"] = noir.base64.b64encode(os.urandom(32)).decode()
        listener = noir._HaServer(("127.0.0.1", 0), noir._HaHandler)
        noir._ha_th.Thread(target=listener.serve_forever, daemon=True).start()
        self.addCleanup(listener.server_close)
        self.addCleanup(listener.shutdown)
        ha.cfg["peer"]["links"] = ["127.0.0.1:%d" % listener.server_address[1]]
        ha.hello, ha.peer_dh, ha.dh, wire, run = True, b"", [], [], []
        receive = noir._ha_receive

        def tap(sealed):
            answer = receive(sealed)
            wire.append((sealed, answer))
            return answer
        with patch.object(noir, "_ha_receive", tap), patch.dict(noir._HA_OPS, probe=lambda word: (run.append(word) or "ok " + word, b"data of " + word.encode())):
            say = lambda word: noir._ha_call("probe", word=word, payload=b"more " + word.encode())
            self.assertEqual(("ok one", b"data of one"), say("one"))
            self.assertEqual(2, len(wire))
            key = noir._ha_key()
            self.assertNotIn(b"one", noir._ha_open(key, b"q", wire[0][0]), "the first question has no content")
            question, answer = wire[1]
            self.assertTrue(question.startswith(noir._HA_NEW) and answer[:1] == b"D")
            for way, text in ((b"q", question), (b"q", question[72:-32]), (b"a" + question[:40], answer[1:]), (b"a" + question[:16], answer)):
                with self.assertRaises(noir._HaError):
                    noir._ha_open(key, way, text)
            self.assertIsNone(receive(question), "each message only once")
            self.assertIsNone(receive(question[:-1] + bytes([question[-1] ^ 1])))
            self.assertIsNone(receive(question[:40] + os.urandom(32) + question[72:]), "a stranger learns nothing")
            # The private number goes after a while, and with it the recorded message.
            with patch.object(noir, "_HA_DH_TIME", -1):
                old = ha.dh[0][0]
                self.assertEqual("ok two", say("two")[0])
                self.assertNotIn(old, [one[0] for one in ha.dh])
            self.assertEqual(b"", noir._ha_new_open(key, question)[0])
            # The other server goes back to a version without all this, and is updated again.
            def older(sealed):
                if sealed.startswith(noir._HA_NEW):
                    return None
                answer = receive(sealed)
                way = b"a" + sealed[:16]
                head, data = noir._ha_unpack(noir._ha_open(key, way, answer))
                head.pop("dh", None)
                return noir._ha_seal(key, way, noir._ha_pack(head, data))
            with patch.object(noir, "_ha_receive", older):
                self.assertEqual(["ok three", "ok four"], [say(w)[0] for w in ("three", "four")])
                self.assertEqual(b"", ha.peer_dh)
            self.assertEqual("ok five", say("five")[0])
            self.assertEqual(32, len(ha.peer_dh))
            del wire[:]
            self.assertEqual("ok six", say("six")[0])
            self.assertTrue(wire[0][0].startswith(noir._HA_NEW))
        self.assertEqual(["one", "two", "three", "four", "five", "six"], run, "nothing runs twice")

    def test_a_server_that_took_over_waits_with_its_tasks(self):
        noir, cfg = self.noir, self.noir._ha.cfg
        plain, urgent = self.task("plain"), self.task("urgent", now=True)
        skip, repair = self.task("skip", missed="skip"), self.task("repair", run="failure")
        self.assertEqual((True, False), (noir._ha_task_now(plain), noir._ha_task_now(repair)))
        cfg.update(planned=False, since=time.time(), failure={"since": time.time()})
        self.assertEqual([False, True, False, True], [noir._ha_task_now(t) for t in (plain, urgent, skip, repair)])
        self.assertEqual([True, True, False], [noir._ha_task_now(repair) for _ in range(3)])        # three times per failure
        self.assertFalse(noir._ha_was_missed("plain"))                                            # still waiting
        cfg["since"] -= 3601
        self.assertEqual([True, False, False], [noir._ha_was_missed(x) for x in ("plain", "plain", "skip")])
        self.assertTrue(noir._ha_task_now(skip))

    def test_tasks_during_a_split(self):
        noir, cfg = self.noir, self.noir._ha.cfg
        with patch.object(noir, "_ha_contact", lambda: False):
            cfg["failure"] = {"since": time.time()}
            self.assertTrue(noir._ha_runs_jobs())
            self.assertIn("“beta” has not answered since", noir._ha_task_note({}))
            cfg["settings"].update(tasks=False, tell=False)
            self.assertEqual((False, ""), (noir._ha_runs_jobs(), noir._ha_task_note({})))
            self.assertIn("(test, nothing has really failed)", noir._ha_task_note({"ha_test": True}))
            # The one that stands by runs only what is meant for it.
            for tid, ha in (("one", {}), ("both", {"run": "both"}), ("repair", {"run": "failure"})):
                self.task(tid, **ha)
            cfg["role"], started = "standby", []
            with patch.object(noir, "_ha_behind", lambda: ""), patch.object(noir, "_f18_worker", lambda t, *a: started.append(t["id"])):
                noir._ha_standby_tasks()
                noir._ha_standby_tasks()       # the same minute
                time.sleep(0.2)
            self.assertEqual(["both", "repair"], sorted(started))
            self.assertFalse(noir._ha_runs_jobs())
            noir._f18_inflight.clear()

    def test_task_choices_are_saved_and_checked(self):
        task = {"name": "t", "cron": "0 9 * * *", "prompt": "p", "ha": {"run": "both", "missed": "skip"}}
        with patch.object(self.noir, "_ha_gate", lambda h, w: False), patch.object(self.noir, "_ha_confirm", lambda: None):
            status, answer, _ = self.base.request("/api/tasks", cookie=self.owner, body=task)
            self.assertEqual(200, status, answer)
            tasks = self.base.request("/api/tasks", cookie=self.owner)[1]["tasks"]
            self.assertEqual({"run": "both", "now": False, "missed": "skip"}, tasks[0]["ha"])
            for wrong in ({"run": "never"}, {"now": 1}, []):
                self.assertEqual(400, self.base.request("/api/tasks", cookie=self.owner, body=dict(task, ha=wrong))[0])

    def test_settings_are_checked(self):
        noir = self.noir
        for wrong in ({"after": 1}, {"after": "9"}, {"takeover": "maybe"}, {"takeover": "auto"}, {"address": "10.0.0.5"}, {"hook": "rm -rf /"},
                      {"devices": ["-f"]}, {"devices": ["a b"]}, {"other": 1}, {"safe": 1}, {"witness": "a b"}):
            with self.assertRaises(noir._HaError, msg=str(wrong)):
                noir._ha_change(wrong)
        noir._ha_change({"witness": "10.0.0.1", "takeover": "auto", "safe": True})
        self.assertEqual(("10.0.0.1:8472", 2), (noir._ha_set("witness"), noir._ha.cfg["rev"]))
        for path, body in (("/api/ha/settings", {"settings": {}}), ("/api/ha/leave", {}), ("/api/ha/witness", {}), ("/api/ha/join", {}), ("/api/ha/code", {})):
            self.assertEqual(403, self.base.request(path, cookie=self.base.alice, body=body)[0], path)
        shown = self.base.request("/api/ha/status", cookie=self.base.alice)[1]
        self.assertEqual({"on", "questions", "told"}, set(shown))
        self.assertEqual(401, self.base.request("/api/ha/status")[0])

    def test_nobody_decides_for_somebody_else(self):
        noir = self.noir
        with noir._ha_write("c") as db:
            db.execute("DELETE FROM ha_conflicts")
            for name in ("alice", "bob", ""):
                db.execute("INSERT INTO ha_conflicts VALUES(?,?,1,?,'settings','[]','x','mine','null','open')", ("id" + name, "s", name))
        with self.assertRaises(noir._HaError):
            noir._ha_choose("idbob", "alice", False, False)
        with self.assertRaises(noir._HaError):
            noir._ha_choose("id", "alice", False, False)
        self.assertEqual(["idalice"], [q["id"] for q in noir._ha_status({"role": "user", "username": "alice"})["questions"]])

    def test_database_changes_are_known_to_both_servers(self):
        """Fails when a column or table that servers exchange was renamed or removed without a new HA_DATA.

        A new column or table needs nothing but a new snapshot: python3 test_ha_rules.py --snapshot
        """
        noir, known = self.noir, json.loads(SCHEMA.read_text())
        self.assertEqual(set(range(1, noir.HA_DATA)), set(noir._HA_UP), "every step from an older HA_DATA needs a function in _HA_UP")
        now = snapshot(noir)
        if now == known:
            return
        lost = ["%s.%s.%s" % (d, t, c) for d in ("u", "c") for t, (columns, _) in known[d].items() for c in columns if c not in now[d].get(t, [[]])[0]]
        keys = ["%s.%s" % (d, t) for d in ("u", "c") for t, (_, key) in known[d].items() if t in now[d] and now[d][t][1] != key]
        if known["data"] == noir.HA_DATA:
            self.assertEqual(([], []), (lost, keys), "raise HA_DATA and translate the old rows in _HA_UP")
        self.fail("the tables have changed; look at the text of this test, then make a new snapshot")


def snapshot(noir):
    out = {"data": noir.HA_DATA}
    for name in ("u", "c"):
        with noir._ha_db(name) as db:
            out[name] = {t: [sorted(c), k] for t, (c, k) in sorted(noir._ha_tables(name, db).items())}
    return out


class WitnessTest(unittest.TestCase):
    """The small program on the third device, asked with messages that no NOIR would send."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.key, self.port = Path(folder.name), os.urandom(32), free_port(socket.SOCK_DGRAM)
        subprocess.run(["cc", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-o", str(self.folder / "w"),
                        str(SOURCE.parent / "witness" / "noir_witness.c")], check=True, timeout=60)
        (self.folder / "key").write_text(self.key.hex() + "\n")
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.addCleanup(self.socket.close)
        self.socket.settimeout(0.3)
        self.number, self.process = 1, None
        self.begin()

    def begin(self):
        self.process = subprocess.Popen([str(self.folder / "w"), "-k", str(self.folder / "key"), "-s", str(self.folder / "state"), "-p", str(self.port),
                                         "-b", "127.0.0.1", "-t", "3"], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        self.addCleanup(self.end)
        for _ in range(50):
            self.boot = b"\0" * 16
            answer = self.ask(1)
            if answer:
                return
            time.sleep(0.05)
        self.fail("the witness did not start")

    def end(self):
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait(5)
        self.process.stderr.close()

    def message(self, kind, node=1, epoch=0, key=None):
        self.number += 1
        text = struct.pack(">6sBBQQ16s16sQ", b"NOIRW1", kind, node, epoch, self.number, self.boot, os.urandom(16), 0)
        return text + hmac.new(key or self.key, text, hashlib.sha256).digest()

    def raw(self, data):
        self.socket.sendto(data, ("127.0.0.1", self.port))
        try:
            return self.socket.recv(500)
        except (TimeoutError, ConnectionRefusedError):
            return None

    def ask(self, kind, node=1, epoch=0):
        """(kind of the answer, who is active, epoch)"""
        for _ in range(2):
            answer = self.raw(self.message(kind, node, epoch))
            if answer is None:
                return None
            self.assertEqual(hmac.new(self.key, answer[:64], hashlib.sha256).digest(), answer[64:])
            if answer[6] != 0x84:
                return answer[6], answer[7], int.from_bytes(answer[8:16], "big")
            self.boot = answer[24:40]
        return None

    def test_who_is_active(self):
        time.sleep(3.2)                                          # after a start it first listens whether somebody is active
        self.assertEqual((0x82, 1, 5), self.ask(2, 1, 5))
        self.assertEqual((0x83, 1, 5), self.ask(2, 2, 6))        # the first one was heard just now
        time.sleep(3.3)
        self.assertEqual((0x82, 2, 6), self.ask(2, 2, 6))
        self.assertEqual(0x83, self.ask(2, 1, 5)[0])
        self.ask(3, 2, 7)                                         # released on purpose: the other one gets it at once
        self.assertEqual((0x82, 1, 7), self.ask(2, 1, 7))
        self.end()
        self.begin()
        self.assertEqual(7, self.ask(1)[2])                       # it remembers across a restart
        self.assertEqual(0x83, self.ask(2, 2, 8)[0])

    def test_wrong_messages(self):
        time.sleep(3.2)
        good = self.message(2, 1, 5)
        self.assertEqual(0x82, self.raw(good)[6])
        again = self.raw(good)
        self.assertTrue(again is None or again[6] == 0x85)
        self.assertIsNone(self.raw(self.message(2, 2, 99, key=os.urandom(32))))
        for size in (0, 1, 63, 95, 97, 500, 1400):
            self.assertIsNone(self.raw(os.urandom(size)))
        for i in range(0, 96, 5):
            bad = bytearray(self.message(2, 2, 99))
            bad[i] ^= 1
            self.assertIsNone(self.raw(bytes(bad)) if i % 20 == 0 else self.socket.sendto(bytes(bad), ("127.0.0.1", self.port)) and None)
        for kind, node in ((0, 1), (9, 1), (2, 0), (2, 3), (255, 255)):
            answer = self.raw(self.message(kind, node, 99))
            self.assertTrue(answer is None or answer[6] != 0x82, (kind, node))
        for _ in range(3000):
            self.socket.sendto(os.urandom(int.from_bytes(os.urandom(1), "big")), ("127.0.0.1", self.port))
        time.sleep(0.3)
        self.assertIsNone(self.process.poll())
        self.assertEqual((1, 5), self.ask(1)[1:])


if __name__ == "__main__":
    if "--snapshot" in sys.argv:
        RulesTest.setUpClass()
        try:
            for part in ("c", "u"):
                RulesTest.noir._ha_track(part)
            with contextlib.closing(sqlite3.connect(RulesTest.noir.DB_PATH)) as base, base:
                RulesTest.noir._f18_ensure_tasks(base)
            SCHEMA.write_text(json.dumps(snapshot(RulesTest.noir), indent=1) + "\n")
        finally:
            RulesTest.doClassCleanups()
    else:
        unittest.main()
