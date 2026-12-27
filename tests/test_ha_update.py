"""Updates of two servers, one after the other, and servers whose databases differ."""
import contextlib
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from ha_pair import SOURCE, one_file, Pair, variant
from test_updates import Publisher

FAST = [(r"(?m)^F18_TICK_SECONDS = \d+", "F18_TICK_SECONDS = 1"), (r"(?m)^_F20_EVERY = .*", "_F20_EVERY = 2"),
        (r"START_TIME < 300", "START_TIME < 0"), (r"good >= 6", "good >= 1"), (r'_ha_roll_step\(\), 3\)', "_ha_roll_step(), 0.5)")]


def packed():
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run([sys.executable, str(SOURCE), "--pack-release", folder + "/x.py"], check=True, capture_output=True, timeout=30)
        return Path(folder, "x.py").read_text(encoding="utf-8")


class UpdateTest(unittest.TestCase):
    def begin(self):
        self.source, self.pub = packed(), Publisher()
        self.addCleanup(self.pub.server.server_close)
        self.addCleanup(self.pub.server.shutdown)
        first = variant(self.source, "9.0", self.pub.pin, FAST)
        pair = Pair(self, (first, first))
        pair.connect()
        for key, value in (("update_url", self.pub.base + "manifest.json"), ("update_allow_lan", "1")):
            pair.a.sql("INSERT OR REPLACE INTO settings (username, key, value) VALUES ('owner',?,?)", (key, value))
        pair.a.add_chat("c", "Chat")
        return pair

    def follow(self, pair):
        """The roles and versions as they followed each other, until the update has ended."""
        seen, end = [], time.monotonic() + 50
        while time.monotonic() < end:
            with contextlib.suppress(OSError, ValueError, KeyError, AssertionError):
                rows = [(s.role, s.ha()["me"]["version"]) for s in (pair.a, pair.b)]
                if not seen or seen[-1] != rows:
                    seen.append(rows)
                states = [json.loads((s.state / "ha.json").read_text())["rolling"] for s in (pair.a, pair.b)]
                if states[0] and states[0] == states[1] and states[0]["step"] in ("done", "failed") and \
                        (states[0]["step"] == "done" or pair.a.role == "active"):
                    return seen, states[0]
            time.sleep(0.1)
        self.fail("%s\n%s\n--\n%s" % (seen, pair.a.log(), pair.b.log()))

    def test_one_after_the_other(self):
        pair = self.begin()
        self.pub.release("9.1", security=True, code=variant(self.source, "9.1", self.pub.pin, FAST))
        seen, end = self.follow(pair)
        self.assertEqual("done", end["step"], end)
        steps = [s for s in seen if {r for r, _ in s} == {"active", "standby"}]
        self.assertEqual([[("active", "9.0"), ("standby", "9.0")],      # A serves, B is checked
                          [("standby", "9.0"), ("active", "9.0")],      # B serves
                          [("standby", "9.1"), ("active", "9.0")],      # A is updated and checked by both
                          [("active", "9.1"), ("standby", "9.0")],      # A serves again
                          [("active", "9.1"), ("standby", "9.1")]], steps)
        pair.a.say("c", "after", "hello")
        pair.same()

    def broken(self, home):
        return [*FAST, (r"(?m)^    init_db\(\)\n    init_registry\(\)", '    if "/%s/" in str(DB_PATH) and DB_PATH.exists():\n'
                        '        raise ValueError("cannot read this")\n    init_db()\n    init_registry()' % home)]

    def test_the_first_one_fails(self):
        pair = self.begin()
        self.pub.release("9.2", security=True, code=variant(self.source, "9.2", self.pub.pin, self.broken("alpha")))
        seen, end = self.follow(pair)
        self.assertEqual("failed", end["step"])
        self.assertIn("The other server was not updated", end["note"])
        self.assertEqual({"9.0"}, {v for s in seen for _, v in s})
        time.sleep(6)                    # it looks for updates every two seconds, but does not try this one again
        self.assertEqual({"9.0"}, {s.ha()["me"]["version"] for s in (pair.a, pair.b)})
        self.assertEqual("failed", pair.a.ha()["rolling"]["step"])
        self.assertNotIn("update to 9.2", pair.b.log())
        self.assertIn("The update of both servers stopped", pair.a.send("GET", "/api/me")[1]["notice"])
        pair.a.say("c", "after", "hello")
        pair.same()

    def test_the_second_one_fails(self):
        pair = self.begin()
        self.pub.release("9.3", security=True, code=variant(self.source, "9.3", self.pub.pin, self.broken("beta")))
        seen, end = self.follow(pair)
        self.assertEqual("failed", end["step"])
        self.assertIn("The first server has the new version", end["note"])
        pair.until(lambda: pair.b.ha()["me"]["version"] == "9.0")
        self.assertEqual(("active", "9.3"), (pair.a.role, pair.a.ha()["me"]["version"]))
        pair.a.say("c", "after", "hello")       # the two versions go on together
        pair.same()


def with_tables(extra):
    return [(r"(?m)^    init_db\(\)\n    init_registry\(\)", "    init_db()\n    with sqlite3.connect(DB_PATH) as _t:\n        %s\n    init_registry()" % extra)]


class SchemaTest(unittest.TestCase):
    def swap(self, pair, server, code):
        server.kill()
        server.code.write_bytes(code)
        server.start()
        pair.until(lambda: server.ha()["contact"])

    def test_a_new_column_and_a_new_table(self):
        source = one_file()
        old = variant(source, "9.0")
        new = variant(source, "9.1", None, with_tables(
            'c = [x[1] for x in _t.execute("PRAGMA table_info(conversations)")]\n'
            '        "mood" in c or _t.execute("ALTER TABLE conversations ADD COLUMN mood TEXT DEFAULT \'calm\'")\n'
            '        _t.execute("CREATE TABLE IF NOT EXISTS pets(id TEXT PRIMARY KEY, name TEXT)")'))
        pair = Pair(self, (old, old), after=30)
        a, b = pair.a, pair.b
        a.add_chat("one", "One")
        pair.connect()
        self.swap(pair, b, new)                       # alpha is active and older
        a.add_chat("two", "Two")
        pair.until(lambda: b.sql("SELECT id, mood FROM conversations ORDER BY id") == [("one", "calm"), ("two", "calm")])
        a.ha("handover")
        pair.until(lambda: (a.role, b.role) == ("standby", "active"))
        b.sql("UPDATE conversations SET mood='happy', title='One!' WHERE id='one'")
        b.sql("INSERT INTO pets VALUES('p', 'Mo')")
        pair.until(lambda: a.sql("SELECT title FROM conversations WHERE id='one'") == [("One!",)])
        pair.until(lambda: a.ha()["contact"])          # it starts again after handing over
        a.ha("takeover")                              # the older one becomes active again and changes the same row
        pair.until(lambda: (a.role, b.role) == ("active", "standby"))
        a.sql("UPDATE conversations SET title='One?' WHERE id='one'")
        pair.until(lambda: b.sql("SELECT title, mood FROM conversations WHERE id='one'") == [("One?", "happy")])
        self.swap(pair, a, new)
        pair.until(lambda: a.sql("SELECT title, mood FROM conversations WHERE id='one'") == [("One?", "happy")])
        self.assertEqual([("Mo",)], a.sql("SELECT name FROM pets"))
        pair.same()

    def test_a_new_column_and_a_change_that_was_not_sent_yet(self):
        source = one_file()
        mood = ('c = [x[1] for x in _t.execute("PRAGMA table_info(conversations)")]\n'
                '        "mood" in c or _t.execute("ALTER TABLE conversations ADD COLUMN mood TEXT DEFAULT \'calm\'")')
        old, new = variant(source, "9.0"), variant(source, "9.1", None, with_tables(mood))
        pair = Pair(self, (old, old), after=30)
        a, b = pair.a, pair.b
        for name in ("one", "two", "three"):
            a.add_chat(name, name)
        pair.connect()
        self.swap(pair, b, new)
        # Both have asked once and told what they can store. That takes a moment after the servers were connected.
        for server in (a, b):
            pair.until(lambda: server.sql("SELECT count(*) FROM ha_state WHERE k IN ('peer_gen', 'peer_tables', 'columns')")
                       == [(3,)])
        b.kill()
        b.sql("INSERT OR REPLACE INTO ha_state VALUES('applying', '1')")      # as if the values had come long ago
        b.sql("UPDATE conversations SET mood='happy'")
        b.sql("DELETE FROM ha_state WHERE k='applying'")
        a.sql("UPDATE conversations SET title='One?' WHERE id='one'")          # alpha cannot send this any more
        a.kill()
        a.code.write_bytes(new)
        a.start()
        pair.until(lambda: a.sql("SELECT count(*) FROM pragma_table_info('conversations') WHERE name='mood'") == [(1,)])
        a.sql("UPDATE conversations SET mood='brave' WHERE id='two'")          # set here, before the others arrived
        b.start()
        want = [("one", "One?", "happy"), ("three", "three", "happy"), ("two", "two", "brave")]
        for server in (a, b):
            pair.until(lambda: server.sql("SELECT id, title, mood FROM conversations ORDER BY id") == want)
        pair.until(lambda: a.ha()["peer"].get("synced"))
        a.sql("UPDATE conversations SET mood='calm' WHERE id='one'")           # the default is a value like any other now
        pair.until(lambda: b.sql("SELECT mood FROM conversations WHERE id='one'") == [("calm",)])
        pair.same()

    def test_a_renamed_column(self):
        source = one_file()
        old = variant(source, "9.0", None, with_tables('_t.execute("CREATE TABLE IF NOT EXISTS pets(id TEXT PRIMARY KEY, name TEXT)")'))
        new = variant(source, "9.1", None, [*with_tables(
            '_t.execute("CREATE TABLE IF NOT EXISTS pets(id TEXT PRIMARY KEY, name TEXT)")\n'
            '        c = [x[1] for x in _t.execute("PRAGMA table_info(pets)")]\n'
            '        "title" in c or _t.execute("ALTER TABLE pets RENAME COLUMN name TO title")'),
            (r"(?m)^HA_DATA = 1$", "HA_DATA = 2"),
            (r"(?m)^_HA_UP = \{\}", '_HA_UP = {1: lambda db, table, key, row: [(table, key, {{"name": "title"}.get(k, k): v for k, v in row.items()}'
                                    ' if row and table == "pets" else row)]}')])
        pair = Pair(self, (old, old), after=30)
        a, b = pair.a, pair.b
        pair.connect()
        a.sql("INSERT INTO pets VALUES('p1', 'Mo')")
        pair.same()
        self.swap(pair, b, new)
        a.sql("INSERT INTO pets VALUES('p2', 'Mia')")
        a.sql("UPDATE pets SET name='Max' WHERE id='p1'")
        pair.until(lambda: b.sql("SELECT id, title FROM pets ORDER BY id") == [("p1", "Max"), ("p2", "Mia")])
        a.ha("handover")
        pair.until(lambda: (a.role, b.role) == ("standby", "active"))
        b.sql("INSERT INTO pets VALUES('p3', 'Tom')")
        b.sql("DELETE FROM pets WHERE id='p2'")
        time.sleep(3)
        self.assertEqual([("p1", "Max"), ("p2", "Mia")], a.sql("SELECT id, name FROM pets ORDER BY id"))    # waits, and breaks nothing
        status = b.send("POST", "/api/ha/handover", {})
        pair.until(lambda: "older database" in b.ha()["error"])
        self.assertEqual((200, "active"), (status[0], b.role))
        self.swap(pair, a, new)
        pair.until(lambda: a.sql("SELECT id, title FROM pets ORDER BY id") == [("p1", "Max"), ("p3", "Tom")])
        pair.same()


if __name__ == "__main__":
    unittest.main()
