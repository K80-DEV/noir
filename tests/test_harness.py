"""What the model gets to see: tools, their results and the steps of earlier answers, with a model server that answers from a list."""
import http.client
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_long_tasks
from test_long_tasks import calls, says


def several(*asked, thought=None):
    """One round in which the model calls several tools: (name, arguments) each, arguments as a dict or as it wrote them."""
    parts = [{"index": n, "id": "c%d" % n, "function": {"name": name, "arguments": a if isinstance(a, str) else json.dumps(a)}}
             for n, (name, a) in enumerate(asked)]
    return ([{"reasoning_content": thought}] if thought else []) + [{"tool_calls": parts}, "tool_calls"]


class HarnessTest(unittest.TestCase):
    setUpClass = classmethod(test_long_tasks.LongTasksTest.setUpClass.__func__)
    request = classmethod(test_long_tasks.LongTasksTest.request.__func__)
    login = classmethod(test_long_tasks.LongTasksTest.login.__func__)

    def setUp(self):
        test_long_tasks.LongTasksTest.setUp(self)
        patch.stopall()
        self.real = self.noir._execute_tool_impl
        self.names = frozenset(t["function"]["name"] for t in self.noir.TOOLS)
        self.answer = None      # what a tool gives; None: the real one runs
        for name, value in (("effective_tool_names", lambda *_: self.names | self.noir._mcp_tool_names("owner")),
                            ("execute_tool", lambda name, args, *a, **k: self.ran.append((name, dict(args))) or (
                                self.real(name, args, *a, **k) if self.answer is None else self.answer(name, args)))):
            change = patch.object(self.noir, name, value)
            change.start()
            self.addCleanup(change.stop)
        for key in ("notebook", "server_tuning"):
            self.noir.set_setting(key, "", "owner")

    def turn(self, *plan, messages=None):
        self.plan, self.ran, self.asked[:], self.events = list(plan), [], [], []
        cfg, _ = self.noir.model_config("owner")
        self.messages = messages or [{"role": "user", "content": "Do it"}]
        return self.noir.agent_loop(self.messages, cfg, lambda kind, data: self.events.append((kind, data)), username="owner",
                                    tool_names=self.noir.effective_tool_names("owner"), conv_id=self.chat)[0]

    def results(self, request=-1):
        return [m["content"] for m in self.asked[request]["messages"] if m["role"] == "tool"]

    # the size of a request

    def test_tools_are_described_once(self):
        text = self.noir._tool_reference_block(self.names, True, "owner")
        self.assertLess(len(text), 600)
        self.assertNotIn("grep_files", text)
        self.assertLess(len(json.dumps([t for t in self.noir.TOOLS if t["function"]["name"] != "sandbox_run"])), 20500, "descriptions grow slowly; every message pays for them")

    def test_colours_progress_and_repeats_go(self):
        self.answer = lambda *a: "\x1b[32mok\x1b[0m\n 1%\r 50%\r100%\r\n" + "waiting\n" * 500 + "  done  \nend"
        self.turn(calls("execute_shell", command="x"), says("Done"))
        self.assertEqual(["ok\n100%\nwaiting\n[the same line 499 more times]\n  done\nend"], self.results())
        self.answer = lambda *a: "a  \na  \n\x1b[1m"
        self.turn(calls("read_file", path="/x"), says("Done"))
        self.assertEqual(["a  \na  \n\x1b[1m"], self.results(), "a file stays exactly as it is, or it could not be edited")

    def test_a_long_result_keeps_both_ends_and_the_rest_can_be_opened(self):
        whole = "\n".join("line %d" % n for n in range(9000)) + "\nError: the last line says why"
        self.answer = lambda *a: whole
        self.turn(calls("execute_shell", command="build"), says("Done"))
        seen = self.results()[0]
        self.assertLess(len(seen), 24200)
        self.assertTrue(seen.startswith("line 0\n") and seen.endswith("says why"))
        key, offset = self.noir.re.search(r'read_more\(id="(r\w+)", offset=(\d+)\)', seen).groups()
        more = lambda user="owner", chat=self.chat, **a: self.noir._tool_read_more(dict(a, id=key), user, chat)
        self.assertEqual(whole[int(offset):int(offset) + 100], more(offset=offset)[:100])
        self.assertIn("line 4321", more(find="LINE 4321"))
        self.assertIn("no longer kept", more(user="other"))
        self.assertIn("no longer kept", more(chat="another chat"))
        self.assertTrue(more(offset=len(whole) - 10).endswith("[the end]"))

    def test_the_length_can_be_chosen(self):
        self.noir.set_setting("notebook", json.dumps({"result": 5000}), "owner")
        self.answer = lambda *a: "x" * 90000
        self.turn(calls("execute_shell", command="x"), says("Done"))
        self.assertLess(len(self.results()[0]), 5200)
        self.assertIsNone(self.noir._lg_clean({"result": 10}))
        self.assertIsNone(self.noir._lg_clean({"steps": "sometimes"}))

    def test_outside_text_stays_outside_when_the_rest_is_opened(self):
        self.answer = lambda *a: "x" * 90000
        self.turn(calls("web_fetch", url="https://example.com"), says("Done"))
        key = self.noir.re.search(r'id="(r\w+)"', self.results()[0])[1]
        self.assertTrue(self.noir._reads_outside("read_more", {"id": key}))
        self.turn(calls("execute_shell", command="ls"), says("Done"))
        key = self.noir.re.search(r'id="(r\w+)"', self.results()[0])[1]
        self.assertFalse(self.noir._reads_outside("read_more", {"id": key}))

    # thinking and steps

    def test_thinking_stays_with_its_call_on_an_own_server(self):
        self.answer = lambda *a: "files"
        plan = several(("execute_shell", {"command": "ls"}), thought="First I look around."), several(("execute_shell", {"command": "id"}), thought="Now who I am."), says("Done")
        self.turn(*plan)
        self.assertEqual(["First I look around.", "Now who I am."], [m.get("reasoning_content") for m in self.asked[-1]["messages"] if m.get("tool_calls")])
        with patch.object(self.noir, "_sv_home", lambda address: False):
            self.turn(*plan)
        self.assertNotIn("reasoning_content", json.dumps(self.asked[-1]), "another service may refuse the field")

    def history(self):
        with self.noir.contextlib.closing(self.noir.sqlite3.connect(self.noir.DB_PATH)) as db:
            db.row_factory = self.noir.sqlite3.Row
            return db.execute("SELECT id, role, content, attachments, stopped FROM messages WHERE conv_id=? ORDER BY ts", (self.chat,)).fetchall()

    def built(self, **cfg):
        return self.noir.build_api_messages(self.chat, self.history(), dict(self.noir.model_config("owner")[0], **cfg), username="owner", tool_names=self.names)

    def answered(self, *plan, text="Do it"):
        """One turn as the server does it, with everything saved."""
        cfg = self.noir.model_config("owner")[0]
        with self.noir.contextlib.closing(self.noir.sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("INSERT INTO messages (id, conv_id, role, content, ts) VALUES (?,?,'user',?,?)", (self.noir.uuid.uuid4().hex, self.chat, text, time.time()))
        messages = self.built()
        start = len(messages)
        self.plan = list(plan)
        said, thought, log = self.noir.agent_loop(messages, cfg, lambda *a: None, username="owner", tool_names=self.names, conv_id=self.chat)
        with self.noir.contextlib.closing(self.noir.sqlite3.connect(self.noir.DB_PATH)) as db, db:
            key = self.noir.uuid.uuid4().hex
            db.execute("INSERT INTO messages (id, conv_id, role, content, reasoning, tool_calls, ts, stopped) VALUES (?,?,'assistant',?,?,?,?,0)",
                       (key, self.chat, said, thought or None, json.dumps(log) if log else None, time.time()))
            self.noir._steps_save(db, key, self.chat, "owner", cfg, messages[start:])
        return messages

    def test_the_next_message_starts_exactly_like_the_last_one(self):
        self.answer = lambda *a: "three files"
        self.noir._sv_save("owner", self.noir.model_config("owner")[0]["base"], check={"keeps": False, "keeps_with_thinking": True})
        for n in range(3):
            before = self.answered(several(("execute_shell", {"command": "ls %d" % n}), thought="Look."), [{"reasoning_content": "Fine."}] + says("There are three."))
            now = self.built()
            self.assertEqual(before, now[:len(before)][:-1] + [{k: v for k, v in now[len(before) - 1].items() if k != "reasoning_content"}])
            self.assertEqual("Fine.", now[-1]["reasoning_content"])
        self.assertEqual(3, sum(m["role"] == "tool" for m in now))

    def test_steps_stay_at_home_unless_the_user_wants_it(self):
        self.answer = lambda *a: "three files"
        self.answered(several(("execute_shell", {"command": "ls"}), thought="Look."), says("Three."))
        self.assertEqual(1, sum(m["role"] == "tool" for m in self.built()))
        self.assertNotIn("reasoning_content", json.dumps(self.built()), "it knows the chat without")
        self.assertEqual(0, sum(m["role"] == "tool" for m in self.built(base="https://api.example.com/v1")), "the ids belong to the server that made them")
        with patch.object(self.noir, "_sv_home", lambda address: False):
            self.assertEqual(0, sum(m["role"] == "tool" for m in self.built()))
            self.noir.set_setting("notebook", json.dumps({"steps": "always"}), "owner")
            self.assertEqual(1, sum(m["role"] == "tool" for m in self.built()))
        self.noir.set_setting("notebook", json.dumps({"steps": "never"}), "owner")
        self.assertEqual(0, sum(m["role"] == "tool" for m in self.built()))
        with self.noir.contextlib.closing(self.noir.sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("DELETE FROM messages WHERE conv_id=?", (self.chat,))
            self.assertEqual(0, db.execute("SELECT count(*) FROM turn_steps WHERE conv_id=?", (self.chat,)).fetchone()[0], "deleted is deleted")

    def test_steps_make_room_seldom(self):
        self.noir.set_setting("context_budget", "40000", "owner")
        self.answer = lambda *a: "x" * 8000
        kept = []
        for n in range(14):
            self.answered(calls("execute_shell", command="ls"), says("ok"))
            kept.append(sum(m["role"] == "tool" for m in self.built()))
        drops = sum(b < a for a, b in zip(kept, kept[1:]))
        self.assertTrue(1 <= drops <= 5 and max(kept) <= 5 and kept[-1] >= 1, kept)

    def test_a_call_without_result_is_left_out(self):
        call = lambda *ids: {"role": "assistant", "content": None, "tool_calls": [{"id": i} for i in ids]}
        done = lambda i: {"role": "tool", "tool_call_id": i, "content": "x"}
        whole = [call("a"), done("a")]
        self.assertEqual(whole, self.noir._steps_done(whole + [call("b", "c"), done("b")]))
        self.assertEqual(whole, self.noir._steps_done(whole + [{"role": "assistant", "content": "Fine"}]))
        self.assertEqual([], self.noir._steps_done([{"role": "assistant", "content": "Fine"}]))

    # mistakes of the model

    def test_small_mistakes_in_a_call_are_repaired(self):
        self.answer = lambda *a: "ok"
        for name, wrote, args in (("read_file", '{"path": "/a",}', {"path": "/a"}), ("read_file", "{'path': '/a'}", {"path": "/a"}),
                                  ("functions.read-file", '{"file_path": "/a", "start_line": "7"}', {"path": "/a", "start_line": 7}),
                                  ("write_file", '{"path": "/a", "content": "one\ntwo"}', {"path": "/a", "content": "one\ntwo"}),
                                  ("read_file", '"{\\"path\\": \\"/a\\"}"', {"path": "/a"}), ("Read_File", '```json\n{"path": "/a"}\n```', {"path": "/a"})):
            self.noir.set_setting("keep_going", "off", "owner")
            with patch.object(self.noir, "_command_gate", lambda *a, **k: None):
                self.turn(several((name, wrote)), says("Done"))
            self.assertEqual([args], [a for _, a in self.ran], wrote)
            json.loads(self.asked[-1]["messages"][1]["tool_calls"][0]["function"]["arguments"])

    def test_what_cannot_be_repaired_is_explained_and_not_run(self):
        self.answer = lambda *a: "ok"
        self.turn(several(("read_file", '{"path": "/a'), ("edit_file", {"path": "/a", "old_string": "x"}), ("read_fil", {"path": "/a"})), says("Done"))
        self.assertEqual([], self.ran)
        broken, missing, unknown = self.results()
        self.assertIn("valid JSON", broken)
        self.assertIn("new_string is missing", missing)
        self.assertIn("read_file", unknown)
        for call in self.asked[-1]["messages"][1]["tool_calls"]:
            json.loads(call["function"]["arguments"])

    def test_a_slightly_wrong_name_does_not_open_a_switched_off_tool(self):
        self.names = self.names - {"execute_shell"}
        self.turn(several(("functions.execute_shell", {"command": "id"})), says("Done"))
        self.assertEqual([], self.ran)
        self.assertIn("DENIED", self.results()[0])

    def test_the_same_call_again_and_again(self):
        self.answer = lambda *a: "nothing"
        self.turn(*[calls("grep_files", pattern="x")] * 4, says("Done"))
        self.assertEqual([False, False, True, True], ["Do something else" in r for r in self.results()])

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "settings.py")
            path.write_text("".join("    value_%d = %d\n" % (n, n) for n in range(5000)) + "last = 1\nlast = 1\n")
            do = lambda name, **a: self.real(name, a, "owner", conv_id=self.chat)
            self.assertIn("settings.py", do("read_file", path=folder + "/setings.py"))
            self.assertIn("settings.py", do("read_file", path=folder))
            part = do("read_file", path=str(path), start_line=100, lines=2)
            self.assertEqual("(lines 100-101, more follow - go on with start_line=102)\n    value_99 = 99\n    value_100 = 100\n", part)
            whole = do("read_file", path=str(path))
            self.assertIn("TRUNCATED", whole)
            self.assertLess(len(whole), 24000, "the header must not promise more than the model gets")
            self.assertIn("lines 8-9 differ only in spaces", do("edit_file", path=str(path), old_string="value_7 = 7\nvalue_8 = 8", new_string="x"))
            Path(folder, "small.py").write_text("def add(a, b):\n    return a + b\n")
            self.assertIn("nearest place is line 1:\ndef add(a, b):", do("edit_file", path=folder + "/small.py", old_string="def add(a, c):", new_string="x"))
            self.assertIn("1 more place", do("edit_file", path=str(path), old_string="last = 1", new_string="last = 2"))
            self.assertIn("empty", do("edit_file", path=str(path), old_string="", new_string="x"))
            Path(folder, "packed.js").write_text("find me " + "x" * 100000)
            self.assertLess(len(do("grep_files", pattern="find me", path=folder)), 600)

    # several at once, and many MCP tools

    def test_web_lookups_run_together(self):
        most, now, lock = [0], [0], threading.Lock()

        def slow(name, args):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.3)
            with lock:
                now[0] -= 1
            return args.get("query") or args.get("command") or args.get("url")
        self.answer = slow
        gate = patch.object(self.noir, "_command_gate", lambda *a, **k: None)      # it would ask, because there is outside text now
        gate.start()
        self.addCleanup(gate.stop)
        self.turn(several(*[("web_search", {"query": "q%d" % n}) for n in range(4)], ("execute_shell", {"command": "ls"}), ("web_search", {"query": "q9"})), says("Done"))
        self.assertEqual(4, most[0])
        self.assertEqual(["q0", "q1", "q2", "q3"], self.results()[:4])
        self.assertEqual("web_search", self.ran[-1][0], "nothing overtakes a command")

    def test_an_address_that_needs_a_question_waits_for_its_turn(self):
        self.answer, asked = lambda name, args: args.get("url"), []
        gate = lambda args, *a, quiet=False: (("ask" if quiet else asked.append(args["url"])) if "odd" in args["url"] else None)
        with patch.object(self.noir, "_link_gate", gate):
            self.turn(several(*[("web_fetch", {"url": u}) for u in ("https://a.example", "https://odd.example", "https://b.example")]), says("Done"))
        self.assertEqual(["https://odd.example"], asked)
        self.assertEqual(["https://a.example", "https://odd.example", "https://b.example"], self.results())
        self.assertEqual(3, len(self.ran))

    def slow_tools(self, **seconds):
        self.when, zero = [], time.time()

        def run(name, args):
            if name == "read_more":
                return self.real(name, args, "owner", conv_id=self.chat)
            self.when.append((name, round(time.time() - zero, 1)))
            time.sleep(seconds.get(name, 0))
            return name + " found it"
        self.answer = run
        for change in (patch.object(self.noir, "_command_gate", lambda *a, **k: None),
                       patch.object(self.noir, "_pace", lambda *a: {"read": 0, "write": 0, "round": 0.4})):
            change.start()
            self.addCleanup(change.stop)

    def test_different_lookups_run_together_and_a_change_waits(self):
        self.slow_tools(read_file=0.4, web_search=0.4, recall=0.4)
        begun = time.time()
        self.turn(several(("read_file", {"path": "/a"}), ("web_search", {"query": "b"}), ("recall", {"query": "c"}), ("write_file", {"path": "/a", "content": "x"}),
                          ("read_file", {"path": "/a"})), says("Done"))
        self.assertLess(time.time() - begun, 1.8)
        names = [n for n, _ in self.when]
        self.assertEqual({"read_file", "web_search", "recall"}, set(names[:3]))
        self.assertEqual(["write_file", "read_file"], names[3:])
        self.assertEqual([n + " found it" for n in ("read_file", "web_search", "recall", "write_file", "read_file")], self.results())

    def test_one_that_hangs_does_not_hold_up_the_rest(self):
        self.slow_tools(web_search=8)
        self.turn(several(("web_search", {"query": "news"}), ("recall", {"query": "c"})), says("Done"))
        first, second = self.results()
        self.assertIn("Still running", first)
        self.assertTrue(second.startswith("recall found it"))
        key = self.noir.re.search(r'id="(w\w+)"', first).group(1)
        self.assertIsNone(self.noir._slow_find({"id": key}, "owner", "another chat"))
        self.assertIsNone(self.noir._slow_find({"id": key}, "somebody", self.chat))
        self.turn(calls("read_more"), calls("read_more", id=key), says("Done"))
        self.assertIn(key + ": web_search", self.results()[0])
        self.assertEqual("web_search found it", self.results()[1])
        self.assertTrue(self.noir._reads_outside("read_more", {"id": key}), "what came from the web stays marked as that")
        self.assertEqual("", self.noir._slow_news("owner", self.chat))

    def test_what_comes_late_comes_to_the_chat_by_itself(self):
        cycles, over = [], threading.Event()
        self.slow_tools(web_search=8)
        with patch.object(self.noir, "_u44_cycle", lambda L: cycles.append(L) or over.set()):
            live = self.noir._go_new("chat", self.chat, "owner", threading.Event())
            self.plan, self.ran, self.events = [several(("web_search", {"query": "news"}), ("recall", {"query": "c"})), says("Not all is there yet")], [], []
            cfg, _ = self.noir.model_config("owner")
            self.noir.agent_loop([{"role": "user", "content": "Do it"}], cfg, lambda *a: None, live=live, username="owner",
                                 tool_names=self.noir.effective_tool_names("owner"), conv_id=self.chat)
            time.sleep(2.5)
            self.assertEqual([], cycles, "the answer is not stored yet")
            self.noir._go_gone(live)
            self.assertTrue(over.wait(6))
        self.assertEqual((1, "owner", self.chat, True), (len(cycles), cycles[0]["owner"], cycles[0]["conv_id"], cycles[0]["late"]))
        self.assertIn('web_search "news" (read_more id="w', cycles[0]["prompt"])
        self.assertNotIn("found it", cycles[0]["prompt"], "text from outside does not come as a message of the user")

    def test_a_patch_that_nearly_fits_shows_what_stands_there(self):
        hint = self.noir._edit_missed("notes.md", "# Notes\n- likes  tea\n", "- likes tea")
        self.assertIn("lines 2-2 differ only in spaces", hint)
        self.assertTrue(hint.endswith("- likes  tea"))

    def test_stopping_forgets_what_runs(self):
        run = self.noir._Lookup("list_tasks", {}, "owner", self.chat)
        self.noir._slow_put(run)
        self.noir._slow_after({"user": "owner", "conv": self.chat, "kind": "chat", "still": threading.Event()}, True)
        self.assertIsNone(self.noir._slow_find({"id": run.id}, "owner", self.chat))

    def test_lookups_begin_while_the_model_writes(self):
        noir, begun = self.noir, []
        names = noir.effective_tool_names("owner")
        defs = {t["function"]["name"]: t["function"]["parameters"] for t in noir.TOOLS}
        with patch.object(noir, "_lookup_begin", lambda call, *a: begun.append(call["name"]) or object() if call["name"] in noir._READ_TOOLS else None):
            running, written = {}, {}
            for idx, (name, args) in enumerate((("read_file", '{"path": "/a"}'), ("list_tasks", "{}"), ("recall", '{"query": "x"}'), ("write_file", '{"path": "/a", "content": "{}"}'),
                                                ("recall", '{"query": "y"}'))):
                written[idx] = {"id": "c", "name": name, "arguments": ""}
                for piece in args:
                    written[idx]["arguments"] += piece
                    noir._lookups_early(written, running, names, defs, "owner", self.chat, [], {})
                if idx == 1:
                    self.assertEqual(["read_file"], begun, "an empty object can still grow")
        self.assertEqual(["read_file", "list_tasks", "recall"], begun)

    def test_only_what_changes_nothing_counts_as_a_lookup(self):
        noir = self.noir
        reads = lambda name, **args: noir._reads_only(name, args, "owner")
        self.assertTrue(reads("memory", action="read") and reads("memory") and reads("profile", action="read"))
        for name, args in (("memory", {"action": "patch"}), ("profile", {"action": "set"}), ("execute_shell", {"command": "ls"}), ("write_file", {}), ("ssh_run", {}),
                           ("generate_image", {}), ("start_loop", {}), ("wait_for_job", {}), ("mcp__home__light", {}), ("unknown", {})):
            self.assertFalse(reads(name, **args), name)
        with patch.object(noir, "_mcp_servers_for", lambda u: [{"name": "home", "together": True}, {"name": "work"}]), patch.object(noir, "_MCP_CHANGES", {("home", "delete")}):
            self.assertTrue(reads("mcp__home__light"))
            self.assertFalse(reads("mcp__home__delete") or reads("mcp__work__light"))
        kept, _ = noir._mcp_valid_servers('[{"name":"a","command":"x","together":true},{"name":"b","url":"http://h.lan/mcp","together":"yes"}]')
        self.assertEqual([True, None], [s.get("together") for s in kept])

    def test_the_cost_of_a_round_follows_the_measured_speed(self):
        pace = self.noir._pace
        # 1,000 tokens a second to read and 50 to write; a long answer does not make the next round long
        home = pace(None, 0, 20, 120, {"in": 20000, "cached": 0, "out": 5000}, 0)
        self.assertAlmostEqual(20.2 + 16, home["round"], 1)
        again = pace(home, 200, 201, 203, {"in": 21000, "cached": 20000, "out": 100}, 0)
        self.assertAlmostEqual(0.2 + 2, again["round"], 1)
        busy = again
        for _ in range(4):
            busy = pace(busy, 300, 310, 330, {"in": 21000, "cached": 20000, "out": 100}, 0)
        self.assertGreater(busy["round"], 20)
        for _ in range(5):
            busy = pace(busy, 300, 301, 303, {"in": 21000, "cached": 20000, "out": 100}, 0)
        self.assertLess(busy["round"], 2.5)
        self.assertEqual(15.0, pace(None, 0, None, 1, None, 0)["round"])

    def test_many_mcp_tools_are_looked_up(self):
        schema = {"type": "object", "properties": {"room": {"type": "string", "description": "Name of the room " * 5}, "level": {"type": "integer"}}, "required": ["room"]}
        many = [("home", "light_%d" % n if n else "set_heating", "Switches a light" if n else "Sets the temperature of a room", schema) for n in range(40)]
        self.answer = lambda name, args: self.real(name, args, "owner") if name == "mcp_search_tools" else "warm"
        with patch.object(self.noir, "_mcp_tools_cached", lambda *a, **k: many):
            self.turn(calls("mcp_search_tools", query="temperature"), calls("mcp_call_tool", tool="mcp__home__set_heating", arguments={"room": "Kitchen", "level": "21"}),
                      calls("mcp_call_tool", tool="mcp__home__set_heating", arguments={}), calls("mcp_call_tool", tool="mcp__other__x", arguments={}), says("Done"))
            offered = [t["function"]["name"] for t in self.asked[0]["tools"] if t["function"]["name"].startswith("mcp")]
            self.assertEqual(["mcp_search_tools", "mcp_call_tool"], offered)
            self.assertIn("home: 40 tools", json.dumps(self.asked[0]["tools"]))
            self.assertIn("mcp__home__set_heating", self.results()[0].split("\n")[0])
            self.assertIn(("mcp__home__set_heating", {"room": "Kitchen", "level": 21}), self.ran)
            self.assertEqual(2, len(self.ran))
            self.assertIn("room is missing", self.results()[2])
            self.assertIn("DENIED", self.results()[3])
            self.assertIn("mcp__home__set_heating", [d["name"] for k, d in self.events if k == "tool_call"], "the user sees the real tool")
        with patch.object(self.noir, "_mcp_tools_cached", lambda *a, **k: many[:3]):
            self.turn(says("Done"))
            self.assertIn("mcp__home__light_1", [t["function"]["name"] for t in self.asked[0]["tools"]])


if __name__ == "__main__":
    unittest.main()
