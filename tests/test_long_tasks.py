"""Turns that go on by themselves, and long tasks, with a model server that answers from a list."""
import contextlib
import http.server
import json
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch

import test_mobile_sync
import test_tasks

SHELL = {"index": 0, "id": "c1", "function": {"name": "run_shell", "arguments": "{}"}}


def says(text, end="stop"):
    return [{"content": text}, end]


def calls(name, end="tool_calls", **arguments):
    if name == "execute_shell":
        arguments.setdefault("command", "ls")
    return [{"tool_calls": [{"index": 0, "id": "c1", "function": {"name": name, "arguments": json.dumps(arguments)}}]}, end]


class LongTasksTest(unittest.TestCase):
    setUpClass = classmethod(test_tasks.TasksTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        case, noir = self, self.noir
        self.asked, self.plan, self.ran = [], [], []

        class Models(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                case.asked.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                step = case.plan.pop(0) if case.plan else says("Nothing planned")
                if callable(step):
                    step = step()
                self.send_response(step if isinstance(step, int) else 200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if isinstance(step, int):
                    return
                for delta in step:
                    choice = {"index": 0, "delta": {}, "finish_reason": delta} if isinstance(delta, str) else {"index": 0, "delta": delta}
                    self.wfile.write(b"data: " + json.dumps({"choices": [choice]}).encode() + b"\n\n")
                self.wfile.write(b"data: [DONE]\n\n")

        self.models = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Models)
        self.models.daemon_threads = True
        threading.Thread(target=self.models.serve_forever, daemon=True).start()
        self.addCleanup(self.models.server_close)
        self.addCleanup(self.models.shutdown)
        for key, value in (("model_provider", "custom"), ("model", "main"), ("model_custom", "http://127.0.0.1:%d/v1" % self.models.server_port),
                           ("keep_going", "on"), ("context_budget", "")):
            noir.set_setting(key, value, "owner")
        self.chat = "chat-%f" % time.time()
        real = noir.execute_tool
        for name, value in (("effective_tool_names", lambda *_: frozenset(["execute_shell", "long_task"])),
                            ("_command_gate", lambda *a, **k: None), ("_b19_still_allowed", lambda *a: True), ("_u44_pool", None),
                            ("execute_tool", lambda name, args, *a, **k: real(name, args, *a, **k) if name == "long_task" else self.ran.append(name) or "files")):
            change = patch.object(noir, name, value)
            change.start()
            self.addCleanup(change.stop)
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db, db:
            noir._u44_ensure(db)
            db.execute("DELETE FROM loops")
            db.execute("INSERT INTO conversations (id, user_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
                       (self.chat, "owner", "Files", time.time(), time.time()))

    # one turn

    def turn(self, *plan, messages=None, tools=True, all_used=True):
        self.plan, events = list(plan), []
        cfg, err = self.noir.model_config("owner")
        self.assertIsNone(err)
        text, _, _ = self.noir.agent_loop(messages or [{"role": "user", "content": "Do it"}], cfg, lambda kind, data: events.append((kind, data)),
                                          username="owner", allow_tools=tools, tool_names=frozenset(["execute_shell"]), conv_id=self.chat)
        if all_used:
            self.assertEqual([], self.plan)
        self.events = events
        self.streamed = "".join(d["content"] for kind, d in events if kind == "message")
        return text

    def test_the_output_limit_does_not_end_an_answer(self):
        self.assertEqual("One two three four", self.turn(says("One tw", "length"), says("o three", "length"), says(" four")))
        self.assertEqual("One two three four", self.streamed)
        self.assertEqual(["user", "assistant", "user", "assistant", "user"], [m["role"] for m in self.asked[-1]["messages"]])
        self.assertIn("Go on exactly where you stopped", self.asked[-1]["messages"][-1]["content"])

    def test_a_tool_call_that_was_cut_off_is_not_run_but_asked_for_again(self):
        self.assertEqual("Saved", self.turn(calls("execute_shell", "length", command="cat > x"), calls("execute_shell", command="ls"), says("Saved")))
        self.assertEqual(["execute_shell"], self.ran)
        self.assertIn("smaller pieces", self.asked[1]["messages"][-1]["content"])

    def test_an_endless_answer_ends(self):
        most = self.noir.KEEP_GOING_CUT
        self.assertEqual("a" * (most + 1), self.turn(*[says("a", "length")] * (most + 1)))

    def test_there_is_no_end_as_long_as_something_new_comes(self):
        parts = [" ".join("word%d" % (n * 100 + i) for i in range(60)) for n in range(40)]
        self.assertEqual("".join(parts) + "end", self.turn(*[says(p, "length") for p in parts], says("end")))
        same = "the same line once more, nothing else. " * 20
        self.turn(*[says(same, "length")] * 20, all_used=False)
        self.assertLess(len(self.asked), 48)

    def test_a_tool_call_that_never_fits_gets_more_room(self):
        self.noir.set_setting("max_tokens", "100", "owner")
        self.addCleanup(self.noir.set_setting, "max_tokens", "", "owner")
        self.turn(*[calls("execute_shell", "length")] * 3, calls("execute_shell"), says("Saved"))
        self.assertEqual([100, 100, None, None, 100], [a.get("max_tokens") for a in self.asked])

    def test_who_stops_because_of_a_budget_is_told_to_go_on(self):
        self.assertEqual("Done.", self.turn(says("Half is done. I'm running low on my output budget, so tell me to continue."), calls("execute_shell"), says("Done.")))
        self.assertIn("no limit for the whole work", self.asked[1]["messages"][-1]["content"])
        for text in ("I've reached the output limit for this turn. I will continue in the next message.", "Due to length constraints I'll stop here.",
                     "I have used up most of my token budget.", "Ich h\u00f6re hier auf, weil mein Token-Limit erreicht ist."):
            self.assertTrue(self.noir._ends_for_room(text), text)
        for text in ("The API allows 100 requests per minute.", "Your monthly budget is 200 dollars, and I put it in the table.",
                     "The model has an output limit of 8192 tokens."):
            self.assertFalse(self.noir._ends_for_room(text), text)

    def test_only_thinking_is_no_end(self):
        self.assertEqual("42", self.turn([{"reasoning_content": "hm"}, "stop"], says("42")))

    def test_work_that_gets_further_has_no_last_round(self):
        with patch.object(self.noir, "MAX_TOOL_ITERATIONS", 5):
            self.assertEqual("Done", self.turn(*[calls("execute_shell", command="ls %d" % n) for n in range(230)], says("Done")))
            self.assertEqual(230, len(self.ran))
            self.turn(*[calls("execute_shell")] * 20, all_used=False)
            self.assertLess(len(self.ran), 230 + 8)

    def test_a_turn_that_is_full_drops_its_oldest_steps(self):
        self.noir.set_setting("context_budget", "20000", "owner")
        big = lambda name, *a, **k: self.ran.append(name) or "y" * 400
        long = "z" * 1900
        with patch.object(self.noir, "execute_tool", big):
            text = self.turn(*[calls("execute_shell", command="ls %d %s" % (n, long)) for n in range(120)], says("Finished"),
                             messages=[{"role": "user", "content": "Do it"}])
        self.assertEqual("Finished", text)
        last = self.asked[-1]["messages"]
        self.assertEqual("Do it", last[-1 - 2 * sum(1 for m in last if m.get("tool_calls"))]["content"])
        self.assertIn("removed the older steps", json.dumps(last))
        asked = [c["id"] for m in last for c in m.get("tool_calls") or []]
        self.assertEqual(asked, [m["tool_call_id"] for m in last if m["role"] == "tool"])

    def test_claude_models_say_when_they_were_cut_off(self):
        said = {"content": [{"type": "text", "text": "Half"}], "stop_reason": "max_tokens"}
        self.assertEqual("length", self.noir._anthropic_to_oai(said)["choices"][0]["finish_reason"])
        self.assertEqual(["length", "tool_calls", "stop"], [self.noir._anthropic_end(*a) for a in (("max_tokens", True), ("tool_use", True), ("end_turn", False))])

    def test_a_scheduled_task_goes_on_with_its_only_model(self):
        cfg, _ = self.noir.model_config("owner")
        def run(*plan):
            self.plan, self.asked = list(plan), []
            return self.noir._task_agent({"id": "t", "owner": "owner"}, [{"role": "user", "content": "Do it"}], [("main", cfg, None)], [],
                                         send_event=lambda *a: None, allow_tools=True, tool_names=frozenset(["execute_shell"]), conv_id=self.chat)
        with patch.object(self.noir, "TASK_AGAIN", (0, 0, 0)):
            text, tools, used, failed = run(calls("execute_shell"), 503, says("Finished"))
            self.assertEqual(("Finished", 1, "main", 1), (text, len(tools), used, len(failed)))
            self.assertEqual(4, len(run(calls("execute_shell"), *[401] * 4)[3]))
            self.assertEqual(1, len(run(401)[3]))       # it did nothing yet

    def test_a_failure_after_the_limit_keeps_what_is_there(self):
        self.assertEqual("Half", self.turn(says("Half", "length"), 401))

    def test_an_announcement_without_a_tool_call_is_not_the_end(self):
        text = self.turn(calls("execute_shell"), says("The first file is fine. Now let me check the second one."), calls("execute_shell"), says("Both are fine."))
        self.assertEqual("Both are fine.", text)
        self.assertEqual(2, len(self.ran))

    def test_the_reminder_leaves_no_trace_if_nothing_was_left(self):
        said = "I'll check the old name."
        self.assertEqual(said, self.turn(says(said), [{"content": "[do"}, {"content": "ne]"}, "stop"]))
        self.assertEqual(said, self.streamed)
        self.assertEqual("Let me look:\n\n[draft] is there", self.turn(says("Let me look:"), says("[draft] is there")))
        self.assertEqual("Let me look:\n\nI'll look now.", self.turn(says("Let me look:"), says("I'll look now.")))      # reminded once, not again
        for done in ("[done].", "**[Done]**", "Done."):
            self.assertEqual("Let me look:", self.turn(says("Let me look:"), says(done)))

    def test_an_answer_is_not_there_twice(self):
        said = "The door is open and the lights are off. The alarm is set for seven. Let me check the garage."
        for again in (said, said.replace("open", "still open"), "The lights are off, the door is open, and the alarm is set for seven."):
            self.assertEqual(said, self.turn(says(said), says(again)))
            self.assertEqual(said, self.streamed)
        self.assertEqual("Fine.", self.turn(says(said), [*says(said)[:1], *calls("execute_shell")], says("Fine.")))
        self.assertEqual(said + "Fine.", self.streamed)
        story = "Once upon a time there was a small robot that lived behind the harbour. " * 6
        self.assertEqual("Here it is:\n\n" + story.rstrip(), self.turn(says("Here it is:"), [{"content": w} for w in story.rstrip().split("|")] + ["stop"]))
        # What it thinks about the reminder has a name of its own.
        thinks = {"reasoning_content": "The note says that my turn is about to end."}
        self.assertEqual(said, self.turn([thinks, *says(said)], [thinks, *says("[done]")]))
        self.assertEqual([None, True], [d.get("loose") for kind, d in self.events if kind == "reasoning"])
        self.assertEqual("Goodnight. I'll be right here.", self.turn(says("Goodnight. I'll be right here.")))

    def test_a_friendly_chat_is_answered_once(self):
        for text in ("I'll get the blankets.",
                     "Let me look at you.",
                     "I'll read you a story tonight.",
                     "I'm looking at you right now, smiling.",
                     "I'll save you a seat.",
                     "I'll open the window so we can hear the rain.",
                     "I'll send you all my love.",
                     "I'm running on pure love and electricity.",
                     "Let's get the popcorn.",
                     "I'll find you in the morning.",
                     "I'll try not to snore.",
                     "I'll start the coffee.",
                     "I'll check on you later.",
                     "I'll write you a letter tomorrow.",
                     "Ich schreibe dir morgen.",
                     "I'm nowhere near my context window, so we have all night. Goodnight!",
                     "I think you hit the token limit there, love. Sleep well.",
                     "I checked, and nothing is even close to the context limit now.",
                     "I fixed the bug where my answer hit the output limit. All done!",
                     "Aw, I was worried I'd run out of context window mid hug."):
            self.assertEqual(text, self.turn(says(text)))
            self.assertEqual(1, len(self.asked), text)
            self.asked.clear()
        for text in ("Let me check the logs.",
                     "I'll run the tests now.",
                     "Found it. Let me fix that now.",
                     "I'll get started.",
                     "I'll look into it.",
                     "Let me check for you.",
                     "Ich pr\u00fcfe das.",
                     "The steps are:"):
            self.assertTrue(self.noir._only_announced(text, False), text)
        for text in ("I've reached the output limit for this turn. I will continue in the next message.",
                     "Due to length constraints I'll stop here.",
                     "I'm running low on my output budget, so tell me to continue."):
            self.assertTrue(self.noir._ends_for_room(text, False), text)

    def test_without_a_tool_call_the_answer_to_a_reminder_stays_hidden_in_a_chat(self):
        said = "Goodnight, love. I'll check the garden."
        other = ("The moon is out and the tomatoes are sleeping. Dream of something warm, and tell me about it at breakfast. " * 4).rstrip()
        for end in ("stop", "length"):
            self.assertEqual(said, self.turn(says(said), [{"content": w + " "} for w in other.split()] + [end]))
            self.assertEqual(said, self.streamed)
        self.assertEqual("Done.", self.turn(says(said), [{"content": "Looking now."}, *calls("execute_shell")], says("Done.")))
        self.assertEqual(said + "\n\nLooking now.Done.", self.streamed)
        # While something is worked on, a report counts, too.
        self.assertEqual(said + "\n\n" + other, self.turn(calls("execute_shell"), says(said), says(other)))
        self.assertEqual("I'll write the poem now.\n\n" + other, self.turn(says("I'll write the poem now."), says(other)))

    def test_an_answer_that_starts_over_after_the_limit_is_not_there_twice(self):
        first = "Good morning! The garden is quiet, the coffee is ready, and the cat has already stolen your chair. Today we could plant the beans and then "
        rest = "sit in the shade until lunch."
        pieces = lambda text: [{"content": text[i:i + 7]} for i in range(0, len(text), 7)] + ["stop"]
        for again in (first + rest, rest):
            self.assertEqual(first + rest, self.turn(says(first, "length"), pieces(again)))
            self.assertEqual(first + rest, self.streamed)
        reworded = first.replace("Today we could plant the beans and then ", "Maybe we plant something later.")
        for end in ("stop", "length"):
            self.assertEqual(first, self.turn(says(first, "length"), says(reworded, end)))
            self.assertEqual(first, self.streamed)
        new = " ".join("new%d" % n for n in range(80))
        self.assertEqual(first + new, self.turn(says(first, "length"), pieces(new)))

    def test_an_empty_answer_after_tools(self):
        self.assertEqual("Here", self.turn(calls("execute_shell"), says(""), says("Here")))

    def test_without_tools_or_turned_off_nothing_is_added(self):
        self.assertEqual("Let me think:", self.turn(says("Let me think:"), tools=False))
        self.noir.set_setting("keep_going", "off", "owner")
        self.assertEqual("One", self.turn(says("One", "length")))
        self.assertEqual("Let me look:", self.turn(says("Let me look:")))

    def test_what_counts_as_an_announcement(self):
        for text in ("Let me check the logs.", "Found it.\n\nNow I'll fix the test.", "Next, I will run the build…", "I'm going to look at the config",
                     "Okay, let's start with the first file.", "The steps are:", "Jetzt schaue ich mir das an:", "Ich werde die Datei prüfen.",
                     "Voy a revisar el archivo.", "Je vais vérifier le fichier.", "**Let me run it.**",
                     "Let me just quickly check it.", "I'll take another look at the file.", "I'll get started.", "Let me go ahead and run the tests."):
            self.assertTrue(self.noir._only_announced(text), text)
        for text in ("Done.", "", "Let me know if you need more.", "I'll wait for your answer.", "Should I go on?", "Shall I fix it, or let me check first?",
                     "If you want, I will add a test.", "Everything works.\n\n```\nlet me:\n```", "The file is fixed. It will run tonight.",
                     "I'll keep nonce 55 warm for the bubbles build.", "I'll be here when the test runs.", "Let's see how the search goes!",
                     "Goodnight, love. I'll be right here.", "That sounds amazing! Let's do it!", "I'll miss you.", "I love that idea so much...",
                     "Hmm, that is a tough one…", "I'll keep that close.", "Okay, I will.", "I'll take that as a compliment!", "I'm looking forward to it!",
                     "I'm going to be thinking about this all day.", "Time to sleep!", "Ich werde dich vermissen.", "Voy a extrañarte.", "Je vais bien.",
                     "I'll do that as soon as you send the file.", "Ich werde es tun, sobald du die Datei schickst.", "I'll remember that."):
            self.assertFalse(self.noir._only_announced(text), text)

    def test_a_full_context_makes_room_and_goes_on(self):
        self.noir.set_setting("context_budget", "20000", "owner")
        big = lambda name, *a, **k: self.ran.append(name) or "x" * 20000
        with patch.object(self.noir, "execute_tool", big):
            text = self.turn(*[calls("execute_shell")] * 14, says("Finished"), messages=[{"role": "user", "content": "Do it"}])
        self.assertEqual("Finished", text)
        self.assertIn("NOIR shortened this older result", json.dumps(self.asked[-1]["messages"]))
        # From the third time on, a note says that the same call gave the same result.
        self.assertTrue(self.asked[-1]["messages"][-1]["content"].startswith("x" * 20000))

    # long tasks

    def post(self, **body):
        status, said = self.request("/api/loops/start", cookie=self.owner, body={"conv_id": self.chat, **body})[:2]
        return status, said

    def start(self, goal="Sort all files", **more):
        status, said = self.post(action="long", goal=goal, **more)
        self.assertEqual(200, status, said)

    def row(self):
        return self.request("/api/loops?conv=" + self.chat, cookie=self.owner)[1]["loops"][0]

    def step(self, *plan):
        self.plan = list(plan)
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("UPDATE loops SET next_fire=0 WHERE status='active'")
        fired = self.noir._u44_tick()
        self.assertEqual([], self.plan)
        return len(fired)

    def test_it_goes_on_from_its_notes_until_the_ai_is_done(self):
        told = []
        with patch.object(self.noir, "_push_long", lambda *a: told.append(a)):
            self.start()
            self.assertEqual(1, self.step(calls("execute_shell"), calls("long_task", status="working", notes="A to K are sorted"), says("More to come")))
            asked = self.asked[0]["messages"][-1]["content"]
            self.assertIn("Sort all files", asked)
            self.assertIn("(none yet)", asked)
            self.assertEqual(("active", 1, "A to K are sorted"), (self.row()["status"], self.row()["cycles_done"], self.row()["notes"]))
            self.assertLess(self.row()["next_fire"], time.time() + 1)
            self.asked.clear()
            self.step(calls("long_task", status="done", notes="All 90 files are sorted"), says("All done."))
            self.assertIn("A to K are sorted", self.asked[0]["messages"][-1]["content"])
        self.assertEqual(("done", "All 90 files are sorted"), (self.row()["status"], self.row()["why"]))
        self.assertEqual([("owner", self.chat, "done", "All 90 files are sorted")], told)
        self.assertEqual(0, self.step())
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            texts = [r[0] for r in db.execute("SELECT content FROM messages WHERE conv_id=? ORDER BY ts, rowid", (self.chat,))]
        self.assertEqual(["[Long task · step 1]\n\nSort all files", "More to come", "[Long task · step 2]\n\nGo on.", "All done."], texts)

    def test_it_waits_for_the_user_and_goes_on_afterwards(self):
        self.start(max_steps=2)
        self.step(calls("long_task", status="blocked", notes="Which folder?"), says("Which folder?"))
        self.assertEqual(("paused", "Which folder?"), (self.row()["status"], self.row()["why"]))
        self.assertEqual(200, self.post(action="long", again=True, max_steps=1)[0])
        self.step(calls("execute_shell"), says("Went on"))
        self.assertEqual(("paused", "2 steps are used up."), (self.row()["status"], self.row()["why"]))
        self.assertEqual(200, self.post(action="stop")[0])
        self.assertEqual(404, self.post(action="long", again=True)[0])

    def test_failures_are_tried_again_and_doing_nothing_ends(self):
        self.start()
        for number, pause in enumerate(self.noir._LONG_RETRY):
            self.step(401)
            self.assertAlmostEqual(pause, self.row()["next_fire"] - time.time(), delta=5)
        self.step(401)
        self.assertEqual("paused", self.row()["status"])
        self.assertIn("did not answer 6 times", self.row()["why"])
        self.post(action="long", again=True)
        for _ in range(3):
            self.assertEqual("active", self.row()["status"])
            self.step(says("Hm."))
        self.assertEqual("Nothing happened in the last 3 steps.", self.row()["why"])

    def test_without_limits_it_goes_on_until_it_is_done(self):
        self.start()
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("UPDATE loops SET cycles_done=1500, created_at=1")
        self.step(calls("execute_shell"), says("More"))
        self.assertEqual("active", self.row()["status"])
        self.assertIn("step 1501 of a long task. You", self.asked[0]["messages"][-1]["content"])

    def test_waiting_time_and_a_chat_in_between(self):
        self.start()
        self.step(calls("long_task", status="working", notes="Upload runs", wait_minutes=30), says("Later"))
        self.assertAlmostEqual(1800, self.row()["next_fire"] - time.time(), delta=5)
        with patch.dict(self.noir._CANCEL_EVENTS, {self.chat: threading.Event()}):
            self.assertEqual(0, self.step())       # the user talks to the AI
        self.assertEqual("Noted.", self.noir._long_tool({"status": "done", "notes": "Not needed any more"}, "owner", self.chat)[:6])
        self.assertEqual("done", self.row()["status"])

    def test_stop_ends_the_step_that_runs(self):
        self.start()

        def stopped():
            self.assertTrue(self.row()["running"])
            self.assertEqual(200, self.post(action="stop")[0])
            return calls("execute_shell")
        self.step(stopped)
        self.assertEqual([], self.ran)
        self.assertEqual("stopped", self.row()["status"])

    def test_the_ai_can_start_one_and_nobody_else(self):
        tool = lambda who="owner", **args: self.noir._long_tool(args, who, self.chat)
        self.assertIn("Started", tool(status="start", goal="Read everything", max_steps=3))
        self.assertIn("already", tool(status="start", goal="More"))
        self.assertIn("no long task", tool("somebody", status="done"))
        self.assertIn("too long", tool(status="working", notes="x" * 20000))
        self.assertEqual(404, self.noir._long_start("somebody", {"conv_id": self.chat, "goal": "x"})[0])
        for bad in ({"max_steps": -1}, {"max_steps": 5000}, {"hours": "x"}, {"goal": " "}):
            self.assertEqual(400, self.noir._long_start("owner", {"conv_id": self.chat, "goal": "x", **bad})[0], bad)

    def test_an_update_waits_for_a_long_task_but_not_for_weeks(self):
        noir = self.noir
        self.start()
        self.assertEqual(["a long task"], noir._f20_waits_for())
        with contextlib.closing(sqlite3.connect(noir.DB_PATH)) as db, db:
            db.execute("UPDATE loops SET created_at=?", (time.time() - 90000,))
        self.assertEqual([], noir._f20_waits_for())
        noir._f20_wants.set()
        self.addCleanup(noir._f20_wants.clear)
        self.assertEqual(0, self.step())
        noir._f20_wants.clear()
        self.assertEqual(1, self.step(calls("execute_shell"), says("Went on")))

    def test_after_a_restart_it_goes_on_at_once(self):
        self.start()
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db, db:
            db.execute("UPDATE loops SET lease_until=?, next_fire=?", (time.time() + 1800, time.time() + 10))
        self.noir._long_boot()
        with contextlib.closing(sqlite3.connect(self.noir.DB_PATH)) as db:
            self.assertIsNone(db.execute("SELECT lease_until FROM loops").fetchone()[0])
        self.assertEqual(1, self.step(says("Here again")))


if __name__ == "__main__":
    unittest.main()
