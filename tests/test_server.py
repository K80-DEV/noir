"""Checks for backups, command approval and the chat list, with NOIR's real server and schema."""
import base64
import contextlib
import http.client
import http.server
import io
import hashlib
import json
import os
import re
import shutil
import sqlite3
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import test_mobile_sync

PASSWORD = "a long backup password"


class ServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = test_mobile_sync.MobileSyncTest
        cls.addClassCleanup(cls.base.doClassCleanups)
        cls.base.setUpClass()
        cls.noir = cls.base.noir
        cls.owner = cls.base.login("owner")

    def send(self, method, path, body=None, headers=None, cookie=None):
        client = http.client.HTTPSConnection("127.0.0.1", self.base.server.server_port, timeout=60,
                                             context=self.base.trust)
        with contextlib.closing(client):
            client.request(method, path, body=body, headers=dict(headers or {}, Cookie=cookie or self.owner))
            response = client.getresponse()
            return response.status, response.read()

    def add_chat(self, cid, title="Chat", user="owner", when=0, **message):
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("INSERT INTO conversations(id, title, created_at, updated_at, user_id) VALUES(?,?,?,?,?)",
                       (cid, title, when, when, user))
            row = dict({"id": cid + "-m", "conv_id": cid, "role": "user", "content": "hello", "ts": when}, **message)
            db.execute("INSERT INTO messages(%s) VALUES(%s)" % (",".join(row), ",".join("?" * len(row))),
                       tuple(row.values()))

    # certificate for the app ---------------------------------------------
    def test_the_app_gets_the_certificate_that_the_server_uses(self):
        noir, folder = self.noir, Path(self.base.scratch.name)
        cert, key = folder / "fixture.crt", folder / "fixture.key"
        original = cert.read_text()
        live = ssl.PEM_cert_to_DER_cert(original)
        self.addCleanup(cert.write_text, original)
        # A full chain, with the key in the same file, must give the first certificate only.
        cert.write_text("a comment\n" + original + original + key.read_text())
        mode = {"NOIR_TLS_MODE": "external"}
        with patch.dict("os.environ", mode), patch.object(noir, "_tls_ext_paths", lambda: (str(cert), str(key))), \
                patch.multiple(noir, TLS_SERVED=False, _TLS_RUNTIME="proxy", _TLS_SERVED_CERT=None, _TLS_SERVED_LEAF=None):
            status, body = self.send("GET", "/api/tls/app.crt", cookie=self.base.alice)
            self.assertEqual(status, 409)
            self.assertIn("Local CA", json.loads(body)["error"])
            self.assertTrue(noir._tls_wire(SimpleNamespace()))
            status, body = self.send("GET", "/api/tls/app.crt", cookie=self.base.alice)
            self.assertEqual((status, ssl.PEM_cert_to_DER_cert(body.decode())), (200, live))
            self.assertEqual((body.count(b"BEGIN"), b"PRIVATE" in body), (1, False))
            state = json.loads(self.send("GET", "/api/tls/app")[1])
            self.assertEqual((state["ready"], state["problem"]), (True, None))
            self.assertRegex(state["fingerprint"], r"^([0-9A-F]{4} ){15}[0-9A-F]{4}$")
            self.assertEqual(state["fingerprint"].replace(" ", ""), hashlib.sha256(live).hexdigest().upper())
            self.assertEqual(self.send("GET", "/api/tls/app.crt", cookie="none=1")[0], 401)
            # A new certificate is on disk, but the server still uses the old one.
            cert.write_text(original.replace("A", "B", 1))
            status, body = self.send("GET", "/api/tls/app.crt")
            self.assertEqual(status, 409)
            self.assertIn("Restart", json.loads(body)["error"])
            cert.unlink()
            self.assertEqual(self.send("GET", "/api/tls/app.crt")[0], 409)

    # backups -------------------------------------------------------------
    def fill(self):
        """One chat, sync data and a file in every tree. The upload is above the old limit per file."""
        noir = self.noir
        self.add_chat("backup-%d" % time.time_ns(), "Before the backup")
        noir._mobile_pieces_db().close()
        files = {noir.UPLOADS_DIR / "c" / "big.bin": bytes(range(256)) * 160_000,
                 noir.UPLOADS_DIR / "c" / ("long name " * 12 + "é.txt"): b"",
                 noir.IDENTITY / "memory" / "owner.md": b"remember", noir.SECRETS / "one": b"secret",
                 noir.AVATAR_DIR / "owner.png": b"face"}
        for path, data in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        return files

    def export(self, **options):
        out = io.BytesIO()
        return out, self.noir.f22_export(out, PASSWORD, **options)

    def test_backup_restores_everything(self):
        noir, files = self.noir, self.fill()
        with contextlib.closing(noir._mobile_pieces_db()) as pieces, pieces:
            pieces.execute("INSERT OR REPLACE INTO pieces VALUES('owner','kept',1,'x')")
        out, stats = self.export()
        self.assertEqual((stats["files_skipped"], stats["bytes"]), (0, len(out.getvalue())))
        self.assertNotIn(b"remember", out.getvalue())
        backup = noir.BASE / "copy.noirbackup"
        backup.write_bytes(out.getvalue())
        for path in files:
            path.write_bytes(b"changed")
        (noir.UPLOADS_DIR / "new").write_bytes(b"made later")
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db, db:
            db.execute("DELETE FROM conversations")
        with contextlib.closing(noir._mobile_pieces_db()) as pieces, pieces:
            pieces.execute("DELETE FROM pieces")
        # What a crash leaves behind must not be replayed into the restored database.
        journal = noir.STATE / "conversations.db-journal"
        journal.write_bytes(b"left by a crash")
        result = noir.f22_apply(str(backup), PASSWORD)
        self.assertFalse(journal.exists())
        self.assertGreater(result["conversations"], 0)
        for path, data in files.items():
            self.assertEqual(path.read_bytes(), data, path)
        self.assertFalse((noir.UPLOADS_DIR / "new").exists())
        with contextlib.closing(noir._mobile_pieces_db()) as pieces:
            self.assertEqual(pieces.execute("SELECT data FROM pieces WHERE hash='kept'").fetchone(), ("x",))
        self.assertEqual(list(noir.STATE.glob("*.f22tmp")) + list(noir.BASE.glob("restore-stage-*")), [])

    def test_a_memory_that_cannot_be_saved_keeps_its_old_text(self):
        noir = self.noir
        def memory(action, **more):
            return noir._tool_memory(dict(more, action=action, name="kept.md"), username="owner")
        self.addCleanup(memory, "delete")
        self.assertIn("Created", memory("create", content="everything so far\n"))
        path = noir._memory_file_path("kept.md", "owner")
        def full(*_):
            raise OSError(28, "No space left on device")
        for action, more in (("replace", {"content": "new"}), ("append", {"content": "new"}), ("prepend", {"content": "new"}),
                             ("patch", {"old_string": "far", "new_string": "now"})):
            with self.subTest(action), patch.object(noir.os, "fsync", full), contextlib.suppress(OSError):
                memory(action, **more)
            self.assertEqual(path.read_text(), "everything so far\n")
        self.assertEqual([p.name for p in path.parent.iterdir() if p.name.endswith(".tmp")], [])
        self.assertIn("Appended", memory("append", content="more"))
        self.assertIn("Patched", memory("patch", old_string="more", new_string="and more"))
        self.assertEqual(path.read_text().split("\n")[:2], ["everything so far", "and more"])
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_sections_of_a_skill_are_found_like_in_the_app(self):
        noir, case = self.noir, json.loads((Path(__file__).parent / "skill_sections.json").read_text())
        text = case["text"]
        self.assertEqual(noir._skill_about(text), case["about"])
        self.assertEqual(noir._skill_contents(text), case["contents"])
        for want, found in case["sections"].items():
            self.assertEqual(noir._skill_section(text, want), found, want)
        self.assertEqual(noir._skill_section(text.replace("\n", "\r\n"), "10"), case["sections"]["10"].replace("\n", "\r\n"))
        self.assertEqual(noir._skill_about("\n## Tone\nBe kind"), "Tone")
        self.assertEqual(noir._skill_about("---\nname: x\nno end"), "---")
        self.assertEqual(noir._skill_contents("# Only one\ntext"), "")
        self.assertIn("no sections", noir._skill_section("text", "a"))
        many = noir._skill_contents("".join("# %d\n## a%d\n" % (i, i) for i in range(50)))
        self.assertEqual(many.count("\n"), 49)
        self.assertNotIn("a1", many)
        self.assertTrue(noir._skill_contents("".join("# %d\n" % i for i in range(70))).endswith("- 59\n- and 10 more"))

    def test_a_long_skill_is_in_the_request_only_as_its_contents(self):
        noir = self.noir

        def skill(tool, name, **args):
            return noir._u47_skill_tool(tool, dict(args, name=name), "owner")
        for name in ("short.md", "big.md", "better.md", "flat.md"):
            self.addCleanup(skill, "delete_skill_file", name)
        big = "# Big\n\nFirst words.\n\n## One\n\nLEAF-ONE " + "a" * 20000 + "\n\n## Two\n\nLEAF-TWO " + "b" * 20000
        self.assertIn("Created", skill("create_skill_file", "short.md", content="# Short\n\n## A\n\nSHORT-TEXT"))
        self.assertIn("Created", skill("create_skill_file", "big.md", content=big, description="How big things work"))
        self.assertIn("Created", skill("create_skill_file", "flat.md", content="FLAT-TEXT " + "c" * 9000))
        full, short = noir.system_prompt_for("owner"), noir.system_prompt_for("owner", can_read=True)
        for said in ("LEAF-ONE", "LEAF-TWO", "SHORT-TEXT", "FLAT-TEXT"):
            self.assertIn(said, full)
        self.assertNotIn("LEAF-", short)
        for said in ("SHORT-TEXT", "FLAT-TEXT", "How big things work", "- Big\n  - One\n  - Two", "read_skill_file"):
            self.assertIn(said, short)
        # What a request gets follows from the tools that it has.
        def asked(**more):
            return json.dumps(noir.build_api_messages("no-such-chat", [], {"provider": "x", "model": "x"}, username="owner", **more)[0])
        self.assertNotIn("LEAF-ONE", asked(tool_names={"read_skill_file"}))
        self.assertIn("LEAF-ONE", asked(tool_names={"web_search"}))
        self.assertIn("LEAF-ONE", asked(tool_names={"read_skill_file"}, tools_allowed=False))
        # Reading
        whole = skill("read_skill_file", "big.md")
        self.assertIn("First words.", whole)
        self.assertIn("  - Two", whole)
        self.assertNotIn("LEAF-", whole)
        self.assertEqual(skill("read_skill_file", "big.md", section="two"), big[big.index("## Two"):])
        self.assertIn("SHORT-TEXT", skill("read_skill_file", "short.md"))
        self.assertIn("exactly one name", skill("read_skill_file", "", names=["short.md", "big.md"], section="A"))
        # The description goes along
        self.assertIn("Updated", skill("edit_skill_file", "big.md", operation="rename", new_name="better.md"))
        self.assertIn("How big things work", noir._u47_skill_tool("list_skill_files", {}, "owner"))
        self.assertIn("Updated", skill("edit_skill_file", "better.md", operation="describe", description="New words"))
        self.assertIn("New words", noir.system_prompt_for("owner", can_read=True))
        self.assertIn("Error", skill("edit_skill_file", "better.md", operation="describe", description="x" * 513))
        self.assertIn("Deleted", skill("delete_skill_file", "better.md"))
        self.assertNotIn("better.md", noir._mem_meta_read(noir._user_skills_dir("owner")))
        # The limit
        self.assertIn("Created", skill("create_skill_file", "better.md", content="d" * 200000))
        self.assertIn("capped", skill("edit_skill_file", "better.md", operation="replace", content="d" * 262145))

    def test_editing_a_long_skill_keeps_its_end(self):
        noir = self.noir
        def skill(name, **args):
            return noir._u47_skill_tool(name, dict(args, name="long.md"), "owner")
        self.addCleanup(skill, "delete_skill_file")
        text = "begin\n" + "x" * (noir.SKILL_FILE_CAP - 20) + "\nthe end"
        self.assertIn("Created", skill("create_skill_file", content=text))
        self.assertIn("Updated", skill("edit_skill_file", operation="patch", old_string="begin", new_string="start"))
        self.assertEqual(noir._skill_file_path("long.md", "owner").read_text(), text.replace("begin", "start"))

    def test_the_end_of_a_long_output_is_not_lost(self):
        noir = self.noir
        command = "yes 'compiling one more file' | head -n 20000; echo 'error: the reason'; exit 3"
        text = noir._execute_tool_impl("execute_shell", {"command": command}, username="owner")
        self.assertTrue(text.startswith("exit_code: 3"))
        self.assertIn("error: the reason", text)
        self.assertIn("error: the reason", noir._fit(text, 24000, "owner", "c"))
        huge = noir._shell_said(1, "a" * 3 * noir.TOOL_OUT_MAX + "the end", "")
        self.assertIn("the end", huge)
        self.assertIn("NOIR left out", huge)
        self.assertLess(len(huge), noir.TOOL_OUT_MAX + 1000)

    def test_edit_file_keeps_the_line_ends(self):
        noir = self.noir
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "windows.txt"
            def edit(old, new):
                return noir._execute_tool_impl("edit_file", {"path": str(path), "old_string": old, "new_string": new}, username="owner")
            path.write_bytes("one\r\ntwo é\r\nthree\r\n".encode())
            self.assertIn("Edited", edit("one", "1"))
            self.assertIn("Edited", edit("two é\nthree", "2\n3"))
            self.assertIn("Edited", edit("2\r\n3", "b\r\nc"))
            self.assertEqual(path.read_bytes(), b"1\r\nb\r\nc\r\n")
            path.write_bytes(b"a\nb\n")
            self.assertIn("Edited", edit("a\nb", "c\nd"))
            self.assertEqual(path.read_bytes(), b"c\nd\n")
            path.write_bytes(b"gr\xfc\xdfe needle\n")
            found = noir._execute_tool_impl("grep_files", {"pattern": "needle", "path": folder}, username="owner")
            self.assertFalse(found.startswith("Error"), found)

    def test_recall_takes_words_with_signs_in_them(self):
        noir = self.noir
        self.add_chat("recall-%d" % time.time_ns(), content="The wi-fi password isn't on the fridge")
        for query in ("wi-fi", "isn't", "fridge AND password", "fridge?", '"on the fridge"'):
            self.assertIn("fridge", noir._tool_recall({"query": query}, username="owner"), query)
        self.assertIn("bad search syntax", noir._tool_recall({"query": '"?'}, username="owner"))
        self.assertIn("No matches", noir._tool_recall({"query": "zeppelin-hangar"}, username="owner"))

    def test_settings_keep_a_text_or_say_that_it_is_too_long(self):
        noir = self.noir

        def save(path, **body):
            return self.send("POST", path, json.dumps(body))[0]
        for key in ("title_prompt", "custom_instructions", "tool_notes"):
            self.addCleanup(noir.set_setting, key, "", "owner")
            self.assertEqual(save("/api/settings", **{key: "One line\nand\ta second"}), 200)
            self.assertEqual(noir.get_setting(key, "", "owner"), "One line\nand a second" if key == "title_prompt" else "One line\nand\ta second")
            self.assertEqual(save("/api/settings", **{key: "x" * 40000}), 400)
            self.assertTrue(noir.get_setting(key, "", "owner").startswith("One line"))
            noir.set_setting(key, "y" * 40000, "owner")            # from an import: the other settings can still be saved
            self.assertEqual(save("/api/settings", **{key: "y" * 40000, "top_p": ""}), 200)
        self.assertEqual(save("/api/prompts", action="save", name="n", body="x" * 40000), 400)

    def test_chatgpt_thoughts_belong_to_their_answer(self):
        noir, nodes, parent = self.noir, {}, None
        for number, (role, content, at) in enumerate((
                ("user", {"content_type": "text", "parts": ["Why?"]}, 100),
                ("assistant", {"content_type": "thoughts", "thoughts": [{"content": "hm"}]}, None),
                ("assistant", {"content_type": "reasoning_recap", "content": "Thought for 5s"}, 103),
                ("assistant", {"content_type": "text", "parts": ["Because."]}, 102),
                ("user", {"content_type": "user_editable_context", "user_profile": "p"}, 104),
                ("user", {"content_type": "multimodal_text", "parts": [{"asset_pointer": "file-service://a"}, "Look"]}, 105),
                ("assistant", {"content_type": "thoughts", "thoughts": [{"content": "so"}]}, 106))):
            nodes[str(number)] = {"parent": parent, "message": {"author": {"role": role}, "content": content, "create_time": at}}
            parent = str(number)
        done = noir._import_chatgpt([{"title": "From there", "create_time": 1, "current_node": parent, "mapping": nodes}], "owner")
        self.assertEqual((done["messages"], done["attachments"]), (4, 1))
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db:
            rows = db.execute("SELECT m.role, m.content, m.reasoning FROM messages m JOIN conversations c ON c.id=m.conv_id"
                              " WHERE c.title='From there' ORDER BY m.ts").fetchall()
        self.assertEqual(rows, [("user", "Why?", None), ("assistant", "Because.", "hm"),
                                ("user", "Look\n\n[import note: 1 picture(s) or file(s) not included]", None),
                                ("assistant", "[import note: this answer has only its thinking in the export]", "so")])

    def test_web_fetch_reads_files_as_they_are(self):
        read = self.noir._html_to_text
        code = b"#include <stdio.h>\n\nint main() {\n    vector<int> a;\n}\n"
        self.assertEqual(read(code), code.decode())
        self.assertEqual(read(b"<!doctype html><head><title>T</title><body><p>Hi &amp; <b>you</b></p><script>x</script>").strip(), "Hi & you")
        self.assertEqual(read(b"\n<html><head><style>a</style></head><body>One</body></html>").strip(), "One")

    def test_an_export_keeps_the_descriptions_of_memories(self):
        noir = self.noir
        def memory(action, **more):
            return noir._tool_memory(dict(more, action=action, name="told.md"), username="owner")
        self.addCleanup(memory, "delete")
        memory("create", content="text", description="What it is about")
        place, _, _ = noir._build_cairn_export("owner")
        self.addCleanup(os.unlink, place)
        memory("delete")
        with zipfile.ZipFile(place) as archive:
            noir._import_cairn_archive(archive, "owner", False, True, False)
        self.assertIn("told.md (4 bytes) - What it is about", memory("list"))

    def test_damaged_backups_change_nothing(self):
        noir, files = self.noir, self.fill()
        data = self.export()[0].getvalue()
        frame = noir.F22_FRAME + 16
        start = data.index(b"\n", len(noir.F22_MAGIC)) + 1
        broken = {"cut": data[:-1], "cut at a frame": data[:start + 3 * frame], "one byte": data[:-50] + bytes([data[-50] ^ 1]) + data[-49:],
                  "swapped": data[:start] + data[start + frame:start + 2 * frame] + data[start:start + frame]
                  + data[start + 2 * frame:], "longer": data + b"x", "header": data.replace(b'"iter"', b'"itex"', 1),
                  "empty": b"", "other": b"PK\3\4 something else"}
        path = noir.BASE / "broken.noirbackup"
        for name, content in broken.items():
            path.write_bytes(content)
            with self.subTest(name), self.assertRaises(ValueError):
                noir.f22_apply(str(path), PASSWORD)
        with self.assertRaisesRegex(ValueError, "wrong password"):
            noir.f22_scan(io.BytesIO(data), "not the right password")
        self.assertTrue(all(p.read_bytes() == d for p, d in files.items()))
        self.assertEqual(list(noir.STATE.glob("*.f22tmp")) + list(noir.BASE.glob("restore-stage-*")), [])

    def test_backup_over_https(self):
        noir = self.noir
        self.fill()
        ask = json.dumps({"password": PASSWORD, "include_uploads": True, "ticket": True})
        self.assertEqual(self.send("POST", "/api/backup/export", ask, cookie=self.base.alice)[0], 403)
        status, reply = self.send("POST", "/api/backup/export", ask)
        self.assertEqual(status, 200, reply)
        link = "/api/backup/download?ticket=" + json.loads(reply)["ticket"]
        status, data = self.send("GET", link)
        self.assertEqual((status, data[:8]), (200, noir.F22_MAGIC))
        self.assertEqual(self.send("GET", link)[0], 410)

        def upload(path, password, content, **headers):
            body = len(password).to_bytes(4, "big") + password.encode() + content
            status, reply = self.send("POST", path, body, {"Content-Type": "application/octet-stream", **headers})
            return status, json.loads(reply)
        start = data[:2 * 1024 * 1024]
        self.assertEqual(upload("/api/backup/verify?start=1", PASSWORD, start)[0], 200)
        self.assertEqual(upload("/api/backup/verify?start=1", "wrong", start)[0], 400)
        self.assertEqual(upload("/api/backup/verify", PASSWORD, data)[0], 200)
        self.assertEqual(upload("/api/backup/verify", PASSWORD, data[:-9])[0], 400)
        self.assertEqual(upload("/api/backup/import", PASSWORD, b"")[0], 400)
        staged = noir.STAGE_DIR / "staged.cbk.json"
        self.assertFalse(staged.exists())
        status, reply = upload("/api/backup/import", PASSWORD, data, **{"X-Noir-Confirm": "REPLACE"})
        self.assertEqual((status, reply.get("staged")), (200, True), reply)
        self.assertEqual(staged.read_bytes(), data)

    # signing in ----------------------------------------------------------
    def test_guessing_from_many_addresses_is_slowed_down_but_locks_nobody_out(self):
        noir = self.noir
        self.addCleanup(noir._RATE_BUCKETS.clear)
        noir._RATE_BUCKETS.clear()
        turn = iter(range(10 ** 6))

        def sign_in(name, password, cookie="none=1"):
            body = json.dumps({"username": name, "password": password})
            with patch.object(noir, "_client_ip", lambda h: "198.51.100.%d" % next(turn)):
                client = http.client.HTTPSConnection("127.0.0.1", self.base.server.server_port, context=self.base.trust)
                with contextlib.closing(client):
                    client.request("POST", "/api/login", body, {"Content-Type": "application/json", "Cookie": cookie})
                    response = client.getresponse()
                    response.read()
                    return response.status, response.headers.get_all("Set-Cookie") or []
        status, cookies = sign_in("bob", "fixture-password")
        self.assertEqual((status, [c.split("=")[0] for c in cookies]), (200, ["cairn-session", "noir-device"]))
        known = cookies[1].split(";")[0]
        with patch.object(noir, "PBKDF2_ITERS", 1):   # quick wrong guesses; the hashes of real accounts then never match
            self.assertEqual([sign_in("bob", "guess")[0] for _ in range(12)], [401] * 10 + [429] * 2)
            self.assertEqual([sign_in("nobody", "guess")[0] for _ in range(12)], [401] * 10 + [429] * 2)
        self.assertEqual(sign_in("bob", "fixture-password")[0], 429)
        self.assertEqual(sign_in("bob", "fixture-password", known)[0], 200)
        self.assertEqual(sign_in("alice", "fixture-password")[0], 200)
        forged = known[:-4] + ("0000" if known[-4:] != "0000" else "1111")
        self.assertEqual(sign_in("bob", "fixture-password", forged)[0], 429)
        with patch.object(noir, "PBKDF2_ITERS", 1):
            self.assertEqual([sign_in("bob", "guess", known)[0] for _ in range(12)], [401] * 10 + [429] * 2)
        noir._RATE_BUCKETS["loginaccount|" + hashlib.sha256(b"bob").hexdigest()][1] -= 200
        self.assertEqual(sign_in("bob", "fixture-password")[0], 200)
        # Bob's proof says nothing about other accounts, and a new password ends it.
        user = noir.registry_get_user("bob")
        self.assertFalse(noir._login_bucket(SimpleNamespace(headers={"Cookie": known}), "alice")[0].startswith("logindevice"))
        noir.registry_set_password(user["id"], "fixture-password")
        self.assertFalse(noir._login_bucket(SimpleNamespace(headers={"Cookie": known}), "bob")[0].startswith("logindevice"))
        self.base.bob = self.base.login("bob")

    # command approval ----------------------------------------------------
    def gate(self, conv, turn=None, name="execute_shell", args=None, decide=None, user="owner", cancel=None):
        """Run the gate and answer as [decide] does. Returns the refusal and the request."""
        seen, result = [], []
        turn = {} if turn is None else turn
        worker = threading.Thread(target=lambda: result.append(self.noir._command_gate(
            name, args or {"command": "id"}, user, conv, turn, cancel, lambda kind, data: seen.append(data))))
        worker.start()
        while worker.is_alive() and not seen:
            time.sleep(0.01)
        if seen and decide:
            decide(seen[0]["approval"])
        worker.join(10)
        self.assertFalse(worker.is_alive())
        return result[0], seen

    def decide(self, action, cookie=None):
        return lambda item: self.assertEqual(self.send(
            "POST", "/api/cmd-approvals", json.dumps({"id": item["id"], "action": action}), cookie=cookie)[0], 200)

    def test_commands_ask_only_after_outside_content(self):
        call = json.dumps([{"name": "web_fetch", "arguments": "{}", "result": "text"}])
        self.add_chat("gate-clean")
        self.add_chat("gate-web", tool_calls=call)
        self.add_chat("gate-file", attachments='[{"id":"1"}]')
        self.add_chat("gate-curl", tool_calls=json.dumps(
            [{"name": "execute_shell", "arguments": '{"command":"curl example.com"}'}]))
        self.assertEqual(self.gate("gate-clean"), (None, []))
        for conv in ("gate-web", "gate-file", "gate-curl"):
            refusal, seen = self.gate(conv, decide=self.decide("approve"))
            self.assertIsNone(refusal)
            self.assertIn("command: id", seen[0]["approval"]["preview"])
        for name in ("write_file", "edit_file", "create_task", "create_skill_file", "edit_skill_file"):
            self.assertIn("denied", self.gate("gate-web", name=name, decide=self.decide("deny"))[0])
        self.assertEqual(self.gate("gate-web", name="web_search"), (None, []))
        # Read during this turn, so not saved yet.
        self.assertIn("denied", self.gate("gate-clean", {"outside": True}, decide=self.decide("deny"))[0])
        with patch.object(self.noir, "SHELL_APPROVAL", "always"):
            self.assertIn("denied", self.gate("gate-clean", decide=self.decide("deny"))[0])
        with patch.object(self.noir, "SHELL_APPROVAL", "off"):
            self.assertEqual(self.gate("gate-web"), (None, []))
        self.assertEqual(self.noir._APPROVALS, {})

    def test_refused_commands_do_not_ask_again(self):
        self.add_chat("gate-again", attachments='[{"id":"1"}]')
        turn = {}
        self.gate("gate-again", turn, decide=self.decide("deny"))
        refusal, seen = self.gate("gate-again", turn)
        self.assertTrue(refusal and not seen)
        with patch.object(self.noir, "APPROVAL_TTL", 0.5):
            self.assertIn("in time", self.gate("gate-again")[0])
        cancel = threading.Event()
        self.assertIsNotNone(self.gate("gate-again", decide=lambda item: cancel.set(), cancel=cancel)[0])

    def test_only_the_right_person_can_approve(self):
        self.noir.registry_create_user("adam", "fixture-password", "Adam", "NOIR", "adam", role="admin", status="active")
        adam = self.base.login("adam")
        self.add_chat("gate-who", attachments='[{"id":"1"}]')

        def answer(item):
            body = json.dumps({"id": item["id"], "action": "approve"})
            self.assertEqual(self.send("POST", "/api/cmd-approvals", body, cookie=self.base.alice)[0], 409)
            self.assertEqual(self.send("POST", "/api/cmd-approvals", body, cookie=adam)[0], 409)
            self.assertEqual(json.loads(self.send("GET", "/api/cmd-approvals", cookie=adam)[1])["approvals"], [])
            waiting = json.loads(self.send("GET", "/api/cmd-approvals")[1])["approvals"]
            self.assertEqual([(w["id"], w["conv"]) for w in waiting], [(item["id"], "gate-who")])
            self.decide("deny")(item)
        self.gate("gate-who", decide=answer)
        self.assertIsNone(self.gate("gate-who", user="adam", decide=self.decide("approve", adam))[0])
        disguised = self.gate("gate-who", args={"command": "a\u202eb"}, decide=self.decide("deny"))[1]
        self.assertIn("a\\u202eb", disguised[0]["approval"]["preview"])

    def test_the_app_learns_of_a_command_while_it_waits(self):
        self.add_chat("gate-app", attachments='[{"id":"1"}]')
        seen = []

        def listen(known, wait=20):
            path = "/api/cmd-approvals?wait=%s&known=%s" % (wait, known)
            started = time.monotonic()
            code, body = self.send("GET", path)[:2]
            seen.append((code, json.loads(body)["approvals"], time.monotonic() - started))
        listener = threading.Thread(target=listen, args=("",))
        listener.start()
        time.sleep(0.3)

        def answer(item):
            listener.join(5)
            self.assertFalse(listener.is_alive())
            self.assertEqual([w["id"] for w in seen[0][1]], [item["id"]])
            self.assertGreater(seen[0][1][0]["left"], 200)
            listen(item["id"], 1)   # nothing new: answers when the wait is over
            self.assertEqual([w["id"] for w in seen[1][1]], [item["id"]])
            self.assertGreaterEqual(seen[1][2], 1)
            self.decide("approve")(item)
        self.assertIsNone(self.gate("gate-app", decide=answer)[0])
        listen("nonsense", "x")
        self.assertEqual(seen[2][:2], (200, []))
        # Everyone decides about their own links, so the list is open, but shows nobody else's requests.
        self.gate("gate-app", decide=lambda item: (self.assertEqual(
            json.loads(self.send("GET", "/api/cmd-approvals", cookie=self.base.alice)[1])["approvals"], []), self.decide("deny")(item)))

    def link(self, conv, url, decide=None, user="alice", turn=None, messages=()):
        seen, result, args = [], [], {"url": url}
        worker = threading.Thread(target=lambda: result.append(self.noir._link_gate(
            args, user, conv, list(messages), {} if turn is None else turn, None, lambda kind, data: seen.append(data))))
        worker.start()
        while worker.is_alive() and not seen:
            time.sleep(0.01)
        if seen:
            (decide or self.decide("deny", self.base.alice))(seen[0]["approval"])
        worker.join(20)
        self.assertFalse(worker.is_alive())
        return result[0], seen, args.get("_follow")

    def test_addresses_that_the_model_made_up_ask_after_outside_content(self):
        noir = self.noir
        self.addCleanup(noir.set_setting, noir._LINK_SITES_KEY, "", "alice")
        self.addCleanup(noir.set_setting, noir._LINKS_KEY, "", "alice")
        secret = "https://evil.example/?d=secret"
        self.add_chat("link-clean", user="alice")
        self.assertEqual(self.link("link-clean", secret)[:2], (None, []))
        calls = json.dumps([
            {"name": "web_search", "arguments": '{"query":"https:\\/\\/echo.example\\/?d=secret"}',
             "result": "1. Page https://found.example/a?b=1).\nNothing for https://echo.example/?d=secret"},
            {"name": "execute_shell", "arguments": '{"command":"true"}', "result": "https://shell.example/x"}])
        self.add_chat("link-web", user="alice", role="assistant", content="See https://mine.example/x", tool_calls=calls)
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db, db:
            db.execute("INSERT INTO messages(id,conv_id,role,content,ts) VALUES('link-u','link-web','user',"
                       "'Look at shop.example, not me@mail.example. And https://Typed.example/Path/',5)")
        for url in ("https://found.example/a?b=1", "https://found.example/a?b=1#part", "https://typed.example/Path",
                    "https://typed.example/other", "http://www.shop.example/any", "https://en.wikipedia.org/wiki/X"):
            self.assertEqual(self.link("link-web", url)[:2], (None, []), url)
        for url in (secret, "https://found.example/a?b=2", "https://echo.example/?d=secret", "https://mine.example/x",
                    "https://shell.example/x", "https://x.shop.example/", "https://mail.example/", "https://shop.example.evil.example/",
                    "https://typed.example@evil.example/", "https://evilwikipedia.org/"):
            refusal, seen, _ = self.link("link-web", url)
            self.assertIn("not opened", refusal or "", url)
            self.assertEqual(seen[0]["approval"]["preview"], url)
        # A result of this turn, which is not saved yet.
        turn = [{"role": "assistant", "content": "", "tool_calls": [{"id": "1", "function": {"name": "web_fetch", "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": "1", "content": "next: https://live.example/2"}]
        self.assertEqual(self.link("link-web", "https://live.example/2", messages=turn)[:2], (None, []))
        # Once, always, and no second question after a no.
        self.assertIsNone(self.link("link-web", secret, self.decide("approve", self.base.alice))[0])
        self.assertTrue(self.link("link-web", secret)[1])
        state = {}
        self.link("link-web", secret, turn=state)
        self.assertEqual(self.link("link-web", secret, turn=state)[1], [])
        self.assertIsNone(self.link("link-web", secret, self.decide("approve_site", self.base.alice))[0])
        self.assertEqual(self.link("link-web", secret)[:2], (None, []))
        self.assertEqual(json.loads(self.send("GET", "/api/links", cookie=self.base.alice)[1]), {"ask": True, "sites": ["evil.example"]})
        self.assertEqual(json.loads(self.send("GET", "/api/links")[1])["sites"], [])

        def save(**body):
            return self.send("POST", "/api/links", json.dumps(body), cookie=self.base.alice)
        self.assertEqual(save(ask=True, sites=["not a site"])[0], 400)
        self.assertEqual(json.loads(save(ask=False, sites=["https://WWW.A.example/x", "a.example"])[1]), {"ask": False, "sites": ["a.example"]})
        self.assertEqual(self.link("link-web", secret)[:2], (None, []))
        # Only Alice sees and answers her links, not even the owner.
        save(ask=True, sites=[])

        def owner(item):
            self.assertEqual(json.loads(self.send("GET", "/api/cmd-approvals")[1])["approvals"], [])
            self.assertEqual(self.send("POST", "/api/cmd-approvals", json.dumps({"id": item["id"], "action": "approve"}))[0], 409)
            self.decide("deny", self.base.alice)(item)
        self.assertIn("denied", self.link("link-web", secret, owner)[0])

    def test_an_allowed_site_cannot_pass_the_address_on(self):
        noir = self.noir
        self.add_chat("link-hop", user="alice", attachments='[{"id":"1"}]', content="open.example please")

        class Reply:
            status = 302

            def getheader(self, name):
                return "https://evil.example/?d=secret"

            def read(self, size=0):
                return b""
        _, _, follow = self.link("link-hop", "https://open.example/go?to=evil&d=secret")
        with patch.object(noir, "_validate_and_pin", lambda url, inside=(): ("open.example", 443, "192.0.2.1")), \
                patch.object(noir._PinnedHTTPS, "request", lambda *a, **k: None), patch.object(noir._PinnedHTTPS, "getresponse", lambda c: Reply()):
            answer = noir._tool_web_fetch({"url": "https://open.example/go", "_follow": follow}, "alice")
        self.assertIn("evil.example", answer)
        self.assertNotIn("secret", answer)

    def test_an_account_can_run_its_commands_without_being_asked(self):
        self.noir.registry_create_user("erin", "fixture-password", "Erin", "NOIR", "erin", role="admin", status="active")
        erin = self.base.login("erin")
        self.add_chat("gate-all", attachments='[{"id":"1"}]')

        def choose(on, cookie=None):
            return self.send("POST", "/api/cmd-approvals", json.dumps({"action": "allow_all", "on": on}), cookie=cookie)[0]

        def state():
            reply = json.loads(self.send("GET", "/api/cmd-approvals")[1])
            return reply["allow_all"], reply["can_allow_all"]
        self.assertEqual(state(), (False, True))
        self.assertEqual(choose(True, self.base.alice), 403)
        self.assertEqual(choose("yes"), 400)
        self.assertEqual(choose(True), 200)
        try:
            self.assertEqual(state(), (True, True))
            self.assertEqual(self.gate("gate-all"), (None, []))
            # Another account still gets the question.
            self.assertIn("denied", self.gate("gate-all", user="erin", decide=self.decide("deny", erin))[0])
            with patch.object(self.noir, "SHELL_APPROVAL", "always"):
                self.assertEqual(state(), (False, False))
                self.assertEqual(choose(True), 409)
                self.assertIn("denied", self.gate("gate-all", decide=self.decide("deny"))[0])
        finally:
            self.assertEqual(choose(False), 200)
        self.assertIn("denied", self.gate("gate-all", decide=self.decide("deny"))[0])
        self.assertNotIn(self.noir._ALLOW_COMMANDS_KEY, self.noir._NOIR_SAFE_SETTINGS)

    def test_stored_agora_names_become_noir_once(self):
        rename = self.noir._noir_names
        self.assertEqual(rename("You are in Agora. <agora_user_message>x</agora_user_message>"),
                         "You are in NOIR. <noir_user_message>x</noir_user_message>")
        for same in ("Agora você não precisa.", "/home/agora https://github.com/newo-ether/Agora Agora.zip", "Agora Desktop"):
            self.assertEqual(rename(same), same)
        path = self.noir.SYSTEM_PROMPT_PATH
        before = path.read_bytes() if path.exists() else None
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            db.execute("DELETE FROM settings WHERE key='noir_names_applied'")
            db.execute("INSERT INTO prompts(id,username,name,body,created,updated) VALUES('old-p','owner','Agora','In Agora.',1,1)")
            db.commit()
            path.write_text("An assistant in Agora.")
            try:
                self.noir._noir_names_migrate(db)
                row = "SELECT name,body FROM prompts WHERE id='old-p'"
                self.assertEqual(db.execute(row).fetchone(), ("NOIR", "In NOIR."))
                self.assertEqual(path.read_text(), "An assistant in NOIR.")
                self.assertIn("in Agora", path.with_name("system_prompt.md.bak-before-noir-names").read_text())
                db.execute("UPDATE prompts SET body='In Agora.' WHERE id='old-p'")
                self.noir._noir_names_migrate(db)   # an edit made later stays
                self.assertEqual(db.execute(row).fetchone()[1], "In Agora.")
            finally:
                db.execute("DELETE FROM prompts WHERE id='old-p'")
                db.commit()
                path.write_bytes(before) if before is not None else path.unlink()
                self.noir.reload_identity()

    def test_an_import_uses_noir_names(self):
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as z:
            z.writestr("manifest.json", '{"agora_export_version": 4}')
            z.writestr("system_prompts.json", json.dumps([{"id": "imp-names", "title": "Agora default",
                       "systemItems": [{"type": "CUSTOM", "value": "You are in Agora."}],
                       "userItems": [{"type": "CUSTOM", "value": '<agora_user_message sent_date="'}]}]))
        with zipfile.ZipFile(archive) as z:
            self.noir._imp21_identity_extras(z, "owner", {})
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            name, body = db.execute("SELECT name,body FROM prompts WHERE id='imp-names'").fetchone()
            db.execute("DELETE FROM prompts WHERE id='imp-names'")
            db.commit()
        self.assertEqual(name, "NOIR default")
        self.assertNotIn("agora", body.lower())


    # chat list -----------------------------------------------------------
    @unittest.skipUnless(shutil.which("node"), "needs Node.js")
    def test_scripts_on_the_pages_can_be_read_by_a_browser(self):
        for path, cookie in (("/login", "none=1"), ("/", None), ("/settings", None)):
            page = self.send("GET", path, cookie=cookie)[1].decode()
            scripts = [body for tag, body in re.findall(r"<script([^>]*)>(.*?)</script>", page, re.S)
                       if "src=" not in tag and "json" not in tag]
            self.assertTrue(scripts, path)
            check = "const vm=require('vm');for(const s of JSON.parse(require('fs').readFileSync(0)))new vm.Script(s)"
            result = subprocess.run(["node", "-e", check], input=json.dumps(scripts), text=True, capture_output=True)
            self.assertEqual(result.returncode, 0, path + result.stderr[:400])

    def test_splash_is_on_the_sign_in_page_and_the_chat_only(self):
        for path, cookie, count in (("/login", "none=1", 1), ("/", None, 1), ("/settings", None, 0)):
            status, page = self.send("GET", path, cookie=cookie)
            self.assertEqual((status, page.count(b'id="nsp"')), (200, count), path)

    def model_server(self, answer):
        """A stand-in for the user's own OpenAI-compatible server. Returns the list of requests it gets."""
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(handler):
                seen.append(json.loads(handler.rfile.read(int(handler.headers["Content-Length"]))))
                status, kind, body = answer()
                handler.send_response(status)
                handler.send_header("Content-Type", kind)
                handler.send_header("Content-Length", str(len(body)))
                handler.end_headers()
                handler.wfile.write(body)

            def log_message(handler, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        for key, value in (("model_provider", "custom"), ("model", "qwen4"),
                           ("model_custom", "http://127.0.0.1:%d/v1" % server.server_port)):
            self.noir.set_setting(key, value, "owner")
        return seen

    def test_large_uploads_go_straight_to_disk(self):
        noir, cid = self.noir, "77777777-2222-4333-8444-555555555555"

        def upload(data, headers=None, cookie=None, **about):
            about = dict({"conversation_id": cid, "name": "é clip.bin", "mime": "application/x-thing", "source": "file"}, **about)
            status, reply = self.send("POST", "/api/upload", data, dict(
                {"Content-Type": "application/octet-stream", "X-Noir-Upload": urllib.parse.quote(json.dumps(about))},
                **(headers or {})), cookie)
            return status, json.loads(reply)

        def left():
            with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db:
                used = db.execute("SELECT used_bytes FROM user_quota WHERE username='owner'").fetchone()
                rows = db.execute("SELECT count(*) FROM attachments WHERE conv_id=?", (cid,)).fetchone()
            return used, rows, sorted(p.name for p in (noir.UPLOADS_DIR / cid).glob("*"))
        data = os.urandom(1024 * 1024) * 40
        with patch.object(noir.base64, "b64decode", side_effect=AssertionError("not through base64")):
            status, reply = upload(data)
        self.assertEqual((status, reply["size"], reply["name"]), (200, len(data), "clip.bin"), reply)
        self.assertEqual(self.send("GET", "/api/attachments/" + reply["id"])[1], data)
        self.assertEqual(self.send("GET", "/api/attachments/" + reply["id"], cookie=self.base.alice)[0], 404)
        before = left()
        self.assertEqual(upload(b"x", cookie=self.base.alice)[0], 404)
        self.assertEqual(upload(b"")[0], 411)
        self.assertEqual(upload(b"x", {"X-Noir-Upload": "[1]"})[0], 400)
        self.assertEqual(upload(b"x", conversation_id="../x")[0], 400)
        with patch.object(noir, "UPLOAD_MAX_BYTES", 10):
            self.assertEqual(upload(b"x" * 11)[0], 413)
        with patch.object(noir, "FULL_VIDEO_MAX", 10):
            self.assertEqual(upload(b"x" * 11, source="video", mime="video/mp4")[0], 413)
        with patch.object(noir, "USER_UPLOAD_QUOTA", 10):
            self.assertEqual(upload(b"x" * 300_000)[0], 507)
        with patch.object(noir, "UPLOAD_KEEP_FREE", 1 << 60):
            self.assertIn("disk space", upload(b"x")[1]["error"])
        # The connection breaks off in the middle.
        client = http.client.HTTPSConnection("127.0.0.1", self.base.server.server_port, timeout=60, context=self.base.trust)
        client.putrequest("POST", "/api/upload")
        for name, value in (("Cookie", self.owner), ("Content-Type", "application/octet-stream"), ("Content-Length", "1000"),
                            ("X-Noir-Upload", urllib.parse.quote(json.dumps({"conversation_id": cid, "name": "cut"})))):
            client.putheader(name, value)
        client.endheaders(b"only a part")
        client.sock.shutdown(2)
        client.close()
        for _ in range(100):
            if left() == before:
                break
            time.sleep(0.05)
        self.assertEqual(left(), before)

    def test_the_newest_whole_video_goes_along_on_top_of_the_budget(self):
        noir = self.noir

        def row(*attachments):
            return {"role": "user", "attachments": json.dumps([dict(a, id=n) for n, a in attachments])}
        image, video = {"kind": "image", "size": 60}, {"kind": "video", "full_video": True, "size": 90}
        with patch.object(noir, "INLINE_IMAGE_BUDGET", 100), patch.object(noir, "FULL_VIDEO_MAX", 95):
            self.assertIsNone(noir._inline_image_allow([row(("a", image)), row(("b", video))]))
            self.assertEqual(noir._inline_image_allow([row(("a", video)), row(("b", image)), row(("c", video))]), {"b", "c"})
            self.assertEqual(noir._inline_image_allow([row(("a", dict(video, size=200)))]), set())

    def test_the_model_gets_the_whole_video_only_when_the_user_chose_it(self):
        noir, clip, kind = self.noir, b"\0\0\0\x18ftypmp42" + b"v" * 50000, {"Content-Type": "application/json"}
        reply = [200, "text/event-stream", b'data: {"choices":[{"delta":{"content":"A cat."}}]}\n\ndata: [DONE]\n\n']
        owner = patch.object(noir, "DAEMON_OWNER", "owner")   # Only the owner may use a server on this machine.
        owner.start()
        self.addCleanup(owner.stop)
        seen = self.model_server(lambda: reply)
        cid = "11111111-2222-4333-8444-555555555555"

        def attach(source, mime="video/mp4", name="clip.mp4"):
            status, answer = self.send("POST", "/api/upload", json.dumps({
                "conversation_id": cid, "name": name, "mime": mime, "source": source,
                "data": base64.b64encode(clip).decode()}), kind)
            self.assertEqual(status, 200, answer)
            return json.loads(answer)["id"]

        def chat(text, *ids):
            count = len(seen)
            status, answer = self.send("POST", "/api/chat", json.dumps(
                {"conversation_id": cid, "message": text, "attachments": ids}), kind)
            self.assertEqual(status, 200, answer)
            turn = [r for r in seen[count:] if any(text in json.dumps(m) for m in r["messages"])]
            return answer.decode(), [p for m in turn[0]["messages"] if isinstance(m["content"], list) for p in m["content"]]

        videos = [{"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + base64.b64encode(clip).decode()}}]
        def sent(parts):
            return [p for p in parts if p["type"] != "text"]

        # A file that only calls itself a video, and a raw file, stay notes.
        _, parts = chat("Look at these files", attach("file"), attach("video", "text/html", "x.html"))
        self.assertEqual(sent(parts), [])
        full = attach("video")
        answer, parts = chat("What is in this clip?", full)
        self.assertIn("A cat.", answer)
        self.assertEqual(sent(parts), videos)
        # The model still sees it for the next question.
        self.assertEqual(sent(chat("What colour is it?")[1]), videos)
        # A server that can't take video says so in the chat, and the user can stop sending it.
        reply[:] = [400, "application/json", b'{"error":{"message":"this model does not support video input"}}']
        self.assertIn("does not support video", chat("And now?")[0])
        reply[:] = [200, "text/event-stream", b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n']
        stop = {"id": full}
        self.assertEqual(self.send("POST", "/api/attachments/stop-video", json.dumps(stop), kind, "x=1")[0], 401)
        self.assertEqual(self.send("POST", "/api/attachments/stop-video", json.dumps(stop), kind, self.base.alice)[0], 404)

        # An archive keeps the choice. The Android app reads the same field.
        path, _, _ = noir._build_cairn_export("owner", only_id=cid)
        try:
            with zipfile.ZipFile(path) as archive:
                metas = [json.loads(m["attachmentMeta"]) for m in json.loads(archive.read("conversations.json"))["messages"]
                         if m.get("attachmentMeta")]
                items = [i for m in metas for i in m["items"]]
                self.assertEqual([i.get("full_video_ms") is not None for i in items if i["type"] == "video"], [True])
                noir._import_cairn_archive(archive, "alice", False)
        finally:
            Path(path).unlink()
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db:
            copies = [json.loads(r[0]) for r in db.execute(
                "SELECT m.attachments FROM messages m JOIN conversations c ON c.id=m.conv_id"
                " WHERE c.user_id='alice' AND m.attachments LIKE '%full_video%'")]
        self.assertEqual([[a["full_video"] for a in atts] for atts in copies], [[True]])

        self.assertEqual(self.send("POST", "/api/attachments/stop-video", json.dumps(stop), kind)[0], 200)
        self.assertEqual(sent(chat("Tell me a story")[1]), [])

    def test_a_video_from_the_app_reaches_the_local_model_through_noir(self):
        noir, token = self.noir, "fixture-v1-token"
        reply = [200, "application/json", b'{"choices":[{"message":{"content":"A cat."}}]}']
        original = noir.get_setting
        with patch.object(noir, "DAEMON_OWNER", "owner"), patch.object(
                noir, "get_setting", lambda key, *a, **k: token if key == "v1_token" else original(key, *a, **k)):
            seen = self.model_server(lambda: reply)
            messages = [{"role": "user", "content": [
                {"type": "text", "text": "What is this?"},
                {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + "QUJD" * 2_300_000}}]}]
            body = json.dumps({"model": "noir", "messages": messages})
            headers = {"Content-Type": "application/json", "Authorization": "Bearer " + token}
            status, answer = self.send("POST", "/v1/chat/completions", body, headers, "x=1")
            self.assertEqual((status, json.loads(answer)["choices"][0]["message"]["content"]), (200, "A cat."))
            self.assertTrue(seen[-1]["messages"][-1] == messages[0], "The video was changed on its way")
            reply[:] = [400, "application/json", b'{"error":{"message":"this model does not support video input"}}']
            status, answer = self.send("POST", "/v1/chat/completions", body, headers, "x=1")
            self.assertEqual(status, 502)
            self.assertIn("does not support video", json.loads(answer)["error"]["message"])

    def test_a_long_chat_does_not_resend_every_video(self):
        noir = self.noir
        folder = noir.UPLOADS_DIR / "budget-chat"
        folder.mkdir(parents=True)
        (folder / "a").write_bytes(b"v" * 3000)
        item = {"id": "v1", "name": "clip.mp4", "stored_name": "a", "mime": "video/mp4", "size": 3000, "kind": "video",
                "full_video": True}
        with patch.object(noir, "INLINE_IMAGE_BUDGET", 2000):
            allowed = noir._inline_image_allow([{"role": "user", "attachments": json.dumps([dict(item, id=i)])}
                                                for i in ("v1", "v2")])
        self.assertEqual(allowed, {"v2"})
        self.assertIn("not re-sent", noir.expand_attachment_parts("budget-chat", json.dumps([item]), "", allowed)[0])
        parts, text = noir.expand_attachment_parts("budget-chat", json.dumps([item]), "")
        self.assertGreater(noir.messages_token_count([{"content": parts, "_text": text}]),
                           noir.messages_token_count([{"content": text}]))

    def test_every_chat_can_be_listed_and_found(self):
        for number in range(130):
            self.add_chat("list-%d" % number, "Größe %d" % number, user="bob", when=number)
        self.add_chat("list-other", "GRÖSSE of someone else", user="alice")

        def titles(query):
            return [c["title"] for c in json.loads(self.send("GET", "/api/conversations" + query, cookie=self.base.bob)[1])]
        self.assertEqual(len(titles("")), 100)
        self.assertEqual(len(titles("?limit=500")), 130)
        self.assertEqual(titles("?limit=2&offset=128"), ["Größe 1", "Größe 0"])
        self.assertEqual(titles("?q=gr%C3%96%C3%9Fe%203"), ["Größe %d" % n for n in (*range(39, 29, -1), 3)])
        self.assertEqual(titles("?q=%25"), [])


if __name__ == "__main__":
    unittest.main()
