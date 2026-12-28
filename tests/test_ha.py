"""Two servers as one: copying, handing over, both alone, and merging."""
import contextlib
import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
import unittest

from ha_pair import Pair


class CopyTest(unittest.TestCase):
    def test_copy_hand_over_and_back(self):
        pair = Pair(self)
        a, b = pair.a, pair.b
        a.add_chat("old", "Before the second server")
        a.say("old", "old-1", "Hello “world”\n\u0000 \U0001f642", tool_calls='[{"name":"x"}]')
        a.sql("INSERT INTO vault VALUES('owner','token','secret','CV1:abc',3,1.5)")
        a.sql("CREATE TABLE odd(x REAL, y BLOB, z TEXT, PRIMARY KEY(x, z))")
        a.sql("INSERT INTO odd VALUES(1790000000.25, ?, 'a\"b')", (bytes(range(256)),))
        memory = a.home / "data" / "identity" / "memory" / "owner"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / "cat.md").write_text("The cat is called Mo.")
        (memory / "umlaut äöü.md").write_text("ä")
        chat = a.home / "data" / "uploads" / "old"
        chat.mkdir(parents=True)
        (chat / "big.bin").write_bytes(bytes(range(256)) * 40000)
        a.sql("INSERT INTO attachments(id,conv_id,name,stored_name,size,ts) VALUES('att','old','big','big.bin',10240000,1)")
        b.add_chat("strange", "Was on the second server", "stranger")
        pair.connect()
        self.assertEqual([], b.sql("SELECT id FROM users WHERE username='stranger'", db="u"))
        self.assertTrue(list((b.home / "data" / "backups").glob("ha-*before-copy/conversations.db")))

        # The second server does not serve, and says who does.
        self.assertEqual((503, 200), (b.send("GET", "/", raw=True)[0], a.send("GET", "/health/active")[0]))
        self.assertIn(b"alpha", b.send("GET", "/", raw=True)[1])
        self.assertEqual(503, b.send("GET", "/health/active")[0])
        self.assertEqual(503, b.send("POST", "/api/chat", {"message": "x"})[0])

        # Changes, renames and deletions arrive.
        a.say("old", "old-2", "second")
        a.sql("UPDATE conversations SET title='Renamed' WHERE id='old'")
        a.sql("DELETE FROM vault")
        a.sql("UPDATE odd SET x=2.5")
        a.sql("CREATE TABLE IF NOT EXISTS later(id TEXT PRIMARY KEY, n INTEGER)")
        a.sql("INSERT INTO later VALUES('new table', 1)")
        (memory / "cat.md").write_text("The cat is called Mia.")
        (memory / "umlaut äöü.md").unlink()
        b.sql("CREATE TABLE IF NOT EXISTS later(id TEXT PRIMARY KEY, n INTEGER)")
        data = pair.same()
        self.assertEqual([("new table", 1)], data["later"])
        self.assertEqual(b"The cat is called Mia.", data["identity/memory/owner/cat.md"])

        # Hand over and back. The session goes on, and what is saved on the new active server comes back.
        a.ha("handover")
        pair.until(lambda: (a.role, b.role) == ("standby", "active"))
        self.assertEqual(200, b.send("GET", "/health/active")[0])
        self.assertEqual(503, a.send("GET", "/health/active")[0])
        self.assertEqual("owner", b.send("GET", "/api/me")[1]["username"])
        b.say("old", "old-3", "on beta")
        pair.same()
        a.ha("takeover")            # pressed on the server that stands by: the same planned change
        pair.until(lambda: (a.role, b.role) == ("active", "standby"))
        a.say("old", "old-4", "on alpha")
        self.assertEqual(4, len(pair.same()["messages"]))
        self.assertEqual([], a.sql("SELECT * FROM ha_splits"))

        # With "safe", an answer waits for both. A stopped second server only delays it.
        a.ha("settings", settings={"safe": True})
        self.assertEqual(200, a.send("POST", "/api/prompts", {"action": "save", "name": "p", "body": "text"})[0])
        self.assertEqual([("p",)], b.sql("SELECT name FROM prompts"))

        # An older database is put back on the active server: the second server gets everything anew.
        with contextlib.closing(sqlite3.connect(a.state / "conversations.db")) as db, \
                contextlib.closing(sqlite3.connect(pair.root / "older.db")) as older:
            db.backup(older)
        a.say("old", "old-5", "after the backup")
        pair.same()
        a.kill()
        subprocess.run([sys.executable, "-W", "ignore", "-c", "import runpy, sys; runpy.run_path(sys.argv[1])['_ha_forget'](sys.argv[2])",
                        str(a.code), str(pair.root / "older.db")], env=a.env, check=True, capture_output=True, timeout=30)
        shutil.copy(pair.root / "older.db", a.state / "conversations.db")
        for end in ("-wal", "-shm"):          # as ROLLBACK.txt says: the log belongs to the replaced file
            (a.state / ("conversations.db" + end)).unlink(missing_ok=True)
        a.start()
        pair.until(lambda: b.sql("SELECT count(*) FROM messages") == [(4,)])
        pair.until(lambda: a.ha()["contact"] and b.ha()["contact"])
        a.say("old", "old-6", "after the restore")
        self.assertEqual(5, len(pair.same()["messages"]))
        a.ha("leave")
        pair.until(lambda: not a.ha()["on"] and not b.ha()["on"])
        for server in (a, b):
            # "Off" is shown just before the last things of it are taken out.
            pair.until(lambda: not server.sql("SELECT name FROM sqlite_master WHERE name LIKE 'ha~_i~_%' ESCAPE '~' OR name='ha_log'"))
            self.assertEqual(5, server.sql("SELECT count(*) FROM messages")[0][0])


class PortTest(unittest.TestCase):
    def test_a_port_that_is_taken(self):
        pair = Pair(self)
        a, b = pair.a, pair.b
        taken = socket.create_server(("127.0.0.1", b.ha_port))
        for server in (a, b):
            server.start()
        for server, name in ((a, "owner"), (b, "stranger")):
            pair.until(lambda: server.send("GET", "/health")[0] == 200)
            server.login(name)
        code = a.ha("code", name="alpha", addresses=pair.to_a.address)["code"]
        body = {"name": "beta", "addresses": pair.to_b.address, "code": code}
        status, answer = b.send("POST", "/api/ha/join", body)
        self.assertEqual((409, True), (status, "confirm" in answer["error"]))
        status, answer = b.send("POST", "/api/ha/join", {**body, "confirm": True})
        self.assertEqual((409, True), (status, "annot listen" in answer["error"]), answer)
        self.assertFalse((b.state / "ha.json").exists())
        taken.close()
        b.ha("join", **body, confirm=True)
        b.cookie = a.cookie
        pair.same()
        # The port is taken at a start: NOIR runs, tells it, and tries again.
        a.kill()
        taken = socket.create_server(("127.0.0.1", a.ha_port))
        a.start()
        pair.until(lambda: "cannot be used" in a.ha()["error"])
        taken.close()
        pair.until(lambda: b.ha()["contact"] and a.ha()["contact"])
        # A code works once.
        self.assertEqual(409, a.send("POST", "/api/ha/code", {"name": "x", "addresses": "10.0.0.1"})[0])


class SplitTest(unittest.TestCase):
    def test_both_go_on_alone_and_merge(self):
        pair = Pair(self)
        a, b = pair.a, pair.b
        for chat in ("both", "one", "deleted-a", "deleted-b", "gone"):
            a.add_chat(chat, chat.title())
            a.say(chat, chat + "-1", "shared")
        a.sql("INSERT INTO settings VALUES('owner','theme','old')")
        a.sql("INSERT INTO usage_days VALUES('owner','2026-12-25','p','m',10,100,0,0,5)")
        a.sql("INSERT INTO prompts VALUES('p1','owner','Prompt','old',1,1)")
        a.sql("INSERT INTO sessions(token,username,created_at) VALUES('stolen','owner',1)", db="u")
        memory = a.home / "data" / "identity" / "memory" / "owner"
        memory.mkdir(parents=True, exist_ok=True)
        (memory / "cat.md").write_text("old")
        for name in ("both", "deleted-a"):
            folder = a.home / "data" / "uploads" / name
            folder.mkdir(parents=True)
            (folder / "shared.txt").write_text("shared file")
            a.sql("INSERT INTO attachments(id,conv_id,name,stored_name,size,ts) VALUES(?,?,'s','shared.txt',11,1)", ("s-" + name, name))
        a.sql("UPDATE messages SET attachments=? WHERE id='both-1'", (json.dumps([{"id": "s-both", "stored_name": "shared.txt"}]),))
        pair.connect()
        pair.cut()
        pair.until(lambda: a.ha()["failure"] and b.ha()["failure"])
        self.assertEqual(503, b.send("POST", "/api/signup", {})[0])
        self.assertIn("beta has not answered", a.send("GET", "/api/me")[1]["notice"])
        b.ha("takeover")
        self.assertEqual("active", b.role)

        # Alone on both sides. Beta is later everywhere.
        def alone(s, n):
            s.say("both", "both-" + s.name, "continued on " + s.name, "assistant",
                  attachments=json.dumps([{"id": "att-" + s.name, "stored_name": s.name + ".txt"}]))
            folder = s.home / "data" / "uploads" / "both"
            (folder / (s.name + ".txt")).write_text(s.name)
            s.sql("INSERT INTO attachments(id,conv_id,name,stored_name,size,ts) VALUES(?,'both','n',?,5,1)", ("att-" + s.name, s.name + ".txt"))
            s.add_chat("new-" + s.name, "New")
            s.say("new-" + s.name, "new-m-" + s.name, "x")
            s.sql("UPDATE settings SET value=? WHERE key='theme'", (s.name,))
            s.sql("UPDATE usage_days SET requests=requests+?, input=input+?", (n, 10 * n))
            (s.home / "data" / "identity" / "memory" / "owner" / "cat.md").write_text("from " + s.name)
            s.sql("DELETE FROM messages WHERE conv_id='gone'")
            s.sql("DELETE FROM conversations WHERE id='gone'")

        def delete(s, chat):
            for table, column in (("messages", "conv_id"), ("attachments", "conv_id"), ("conversations", "id")):
                s.sql("DELETE FROM %s WHERE %s=?" % (table, column), (chat,))
            folder = s.home / "data" / "uploads" / chat
            for file in folder.glob("*"):
                file.unlink()

        alone(a, 1)
        a.say("one", "one-alpha", "only here")
        delete(a, "deleted-a")
        a.say("deleted-b", "db-2", "went on on alpha")
        a.sql("DELETE FROM sessions WHERE token='stolen'", db="u")
        a.sql("DELETE FROM prompts")
        time.sleep(0.05)
        alone(b, 5)
        delete(b, "deleted-b")
        b.say("deleted-a", "da-2", "went on on beta")
        b.sql("UPDATE sessions SET last_seen=5 WHERE token='stolen'", db="u")
        b.sql("UPDATE prompts SET body='new on beta'")
        time.sleep(3)                # the files are looked at every two seconds
        pair.mend()
        pair.until(lambda: (a.role, b.role) == ("standby", "active") and b.sql("SELECT * FROM ha_splits"))
        data = pair.same()
        pair.until(lambda: not a.ha()["failure"] and not b.ha()["failure"])

        chats = {row[0]: row[1] for row in data["conversations"]}
        texts = {}
        for row in b.sql("SELECT conv_id, content FROM messages ORDER BY ts, rowid"):
            texts.setdefault(row[0], []).append(row[1])
        self.assertEqual(["shared", "continued on beta"], texts["both"])
        second = next(c for c, t in chats.items() if t == "Both (alpha)")
        self.assertEqual(["shared", "continued on alpha"], texts[second])
        self.assertEqual({"both", second, "one", "deleted-a", "deleted-b", "new-alpha", "new-beta"}, set(chats))
        self.assertEqual(["shared", "only here"], texts["one"])
        self.assertEqual(["shared", "went on on beta"], texts["deleted-a"])
        self.assertEqual(["shared", "went on on alpha"], texts["deleted-b"])
        self.assertEqual([("both", "beta.txt"), ("both", "shared.txt"), ("deleted-a", "shared.txt"), (second, "alpha.txt"), (second, "shared.txt")],
                         sorted((r[1], r[3]) for r in data["attachments"]) if second > "deleted" else sorted(
                             ((r[1], r[3]) for r in data["attachments"]), key=lambda x: (x[0] == second, x)))
        for chat, name, text in ((second, "alpha.txt", b"alpha"), (second, "shared.txt", b"shared file"), ("both", "beta.txt", b"beta"),
                                 ("deleted-a", "shared.txt", b"shared file")):
            self.assertEqual(text, data["uploads/%s/%s" % (chat, name)])
        ids = {r[0] for r in data["attachments"]}
        for (text,) in b.sql("SELECT attachments FROM messages WHERE conv_id=? AND attachments IS NOT NULL", (second,)):
            self.assertLess({x["id"] for x in json.loads(text)}, ids)
        self.assertEqual([(16, 160)], b.sql("SELECT requests, input FROM usage_days"))
        self.assertEqual([], b.sql("SELECT * FROM sessions WHERE token='stolen'", db="u"))
        self.assertEqual([("beta",)], b.sql("SELECT value FROM settings WHERE key='theme'"))
        self.assertEqual(b"from beta", data["identity/memory/owner/cat.md"])
        self.assertEqual([("new on beta",)], b.sql("SELECT body FROM prompts"))

        # The questions, and the other choice. It counts on both servers.
        status = b.ha()
        labels = sorted(q["label"] for q in status["questions"])
        self.assertEqual(3, len(labels), labels)
        self.assertEqual((1, 2), (status["splits"][0]["twice"], status["splits"][0]["restored"]))
        for question in status["questions"]:
            b.ha("choose", id=question["id"], swap=True)
        data = pair.same()
        self.assertEqual(b"from alpha", data["identity/memory/owner/cat.md"])
        self.assertEqual([("alpha",)], b.sql("SELECT value FROM settings WHERE key='theme'"))
        self.assertEqual([], data["prompts"])
        self.assertEqual([], b.ha()["questions"])
        self.assertTrue(list((a.home / "data" / "backups").glob("ha-*before-merge")))


if __name__ == "__main__":
    unittest.main()
