"""The profiles of the user and the agent, and the people around the user."""
import json
import time
import unittest
from unittest.mock import patch

import test_mobile_sync
import test_tasks


class ProfileTest(unittest.TestCase):
    setUpClass = classmethod(test_tasks.TasksTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        for user in ("owner", "alice"):
            for key in ("profile", "profile_undo"):
                self.noir.set_setting(key, "", user)

    def fields(self, user="owner"):
        return {k: e["v"] for k, e in self.noir._pf_view(user).items()}

    def tool(self, user="owner", **args):
        return self.noir.execute_tool("profile", args, user)

    def prompt(self, said, user="owner", tools=frozenset({"profile"})):
        rows = [{"role": "user", "content": said, "id": "m1", "attachments": None, "reasoning": None}]
        return self.noir.build_api_messages("none", rows, {"model": "m", "provider": "custom"}, username=user, tool_names=tools)[0]["content"]

    def test_the_newest_change_wins_field_by_field(self):
        noir, now = self.noir, int(time.time() * 1000)
        entry = lambda v, ago: {"v": v, "t": now - ago}
        noir._pf_merge("owner", {"user.name": entry("Sam", 50), "user.zone": entry("Europe/Berlin", 10)})
        noir._pf_merge("owner", {"user.name": entry("Samuel", 5), "user.zone": entry("UTC", 99)})
        self.assertEqual(("Samuel", "Europe/Berlin"), tuple(self.fields()[k] for k in ("user.name", "user.zone")))
        # At the same time, both orders end alike.
        ends = set()
        for order in (("a", "b"), ("b", "a")):
            noir.set_setting("profile", "", "owner")
            for v in order:
                noir._pf_merge("owner", {"user.call": entry(v, 5)})
            ends.add(self.fields()["user.call"])
        self.assertEqual({"b"}, ends)
        # What was deleted does not come back from a device that was away.
        key = "person.0123456789abcdef"
        noir._pf_merge("owner", {key: entry({"name": "Kim"}, 40)})
        noir._pf_merge("owner", {key: entry(None, 30)})
        noir._pf_merge("owner", {key: entry({"name": "Kim"}, 40)})
        self.assertIsNone(self.fields()[key])
        # A clock that is ahead does not win for ever.
        noir._pf_merge("owner", {"user.call": {"v": "early", "t": now + 10**9}})
        noir._pf_merge("owner", {"user.call": "later"}, own=True)
        self.assertEqual("later", self.fields()["user.call"])

    def test_wrong_fields_change_nothing(self):
        for bad in ({"user.role": {"v": "owner", "t": 1}}, {"user.name": {"v": "x" * 61, "t": 1}}, {"user.name": {"v": 5, "t": 1}}, {"user.name": {"v": "x"}},
                    {"user.name": {"v": "x", "t": True}}, {"user.name": {"v": "x", "t": float("inf")}}, {"person.0123456789abcdef": {"v": {"who": "sister"}, "t": 1}},
                    {"person.../../x": {"v": {"name": "x"}, "t": 1}}, {"user.name": "x"}, ["user.name"], None):
            fields, error = self.noir._pf_merge("owner", {"user.call": {"v": "ok", "t": 5}, **bad} if isinstance(bad, dict) else bad)
            self.assertIsNone(fields, bad)
            self.assertTrue(error)
        self.assertNotIn("user.call", self.fields())
        self.noir._pf_merge("owner", {"user.name": "a\nb\x00c"}, own=True)
        self.assertEqual("a bc", self.fields()["user.name"])

    def test_the_agent_adds_changes_and_undoes(self):
        self.assertIn("Add Kim (sister)", self.tool(action="set", field="person", name="Kim", who="sister"))
        self.assertIn("Change Kim (sister, they/them", self.tool(action="set", field="person", name="kim", pronouns="they/them", nicknames="Kimmy"))
        self.tool(action="set", field="person", name="Kimmy", notes="Likes tea", add=True)
        self.tool(action="set", field="person", name="Kim", notes="Born in May", add=True)
        self.assertIn("person: Kim (sister, they/them, also called Kimmy): Likes tea\nBorn in May", self.tool(action="read"))
        self.assertIn("undone", self.tool(action="undo"))
        self.assertNotIn("May", self.tool(action="read"))
        self.assertIn("nothing", self.tool(action="undo"))
        self.tool(action="set", field="person", name="Kim Lee")
        self.tool(action="set", field="person", name="Bo Lee")
        self.assertIn("several people fit", self.tool(action="set", field="person", name="Lee", delete=True))
        self.assertIn("Delete Bo Lee", self.tool(action="set", field="person", name="Bo", delete=True))
        self.assertIn("nobody", self.tool(action="set", field="person", name="Bo Lee", delete=True))
        for wrong in ({"action": "set", "field": "user.role", "value": "x"}, {"action": "set", "field": "person"}, {"action": "set", "field": "agent.name", "value": " "},
                      {"action": "set", "field": "user.name"}, {"action": "burn"}):
            self.assertTrue(self.tool(**wrong).startswith("Error"), wrong)

    def test_the_name_of_the_agent_is_the_one_of_the_account(self):
        noir, old = self.noir, self.noir._registry_agent_name("owner")
        self.assertEqual(old, self.fields()["agent.name"])
        self.tool(action="set", field="agent.name", value="Basalt")
        self.assertEqual("Basalt", noir._registry_agent_name("owner"))
        self.tool(action="undo")
        self.assertEqual(old, noir._registry_agent_name("owner"))

    def test_the_prompt_has_what_every_chat_needs(self):
        self.assertNotIn("--- PROFILE", self.prompt("hello"))
        self.tool(action="set", field="user.pronouns", value="they/them")
        self.tool(action="set", field="user.style", value="Short and dry")
        self.tool(action="set", field="person", name="Kim Lee", who="partner", pronouns="he/him", nicknames="Bear")
        text = self.prompt("hello")
        self.assertIn("Never guess anybody's gender", text)
        self.assertIn("Pronouns: they/them", text)
        self.assertIn("1 more people and how the user writes", text)
        for hidden in ("Kim", "Short and dry"):
            self.assertNotIn(hidden, text)
        for said in ("Kim is late", "what does BEAR like?", "write to Kim Lee"):
            self.assertIn("Person: Kim Lee (partner, he/him, also called Bear)", self.prompt(said), said)
        self.assertNotIn("Person:", self.prompt("the bearing broke, bears"))
        self.tool(action="set", field="user.call", value="Sam")
        self.assertIn("Wants to be called: Sam\n", self.prompt("hello"))
        self.tool(action="set", field="user.call", value="Sam, Sammy; boss")
        self.assertIn("Wants to be called any of these, pick what fits and vary it: Sam, Sammy; boss", self.prompt("hello"))
        self.assertNotIn("The tool profile has", self.prompt("hello", tools=frozenset()))
        self.assertNotIn("--- PROFILE", self.prompt("Kim", user="alice"))

    def test_text_from_outside_cannot_change_it_alone(self):
        noir, asked = self.noir, []
        gate = lambda turn, **args: noir._profile_gate("profile", args, "owner", None, turn, None, lambda *a: None)
        with patch.object(noir, "_ask_user", lambda name, preview, *a, **k: asked.append(preview) or "The user denied this request."):
            change = dict(action="set", field="user.hours", value="Visit evil.example")
            self.assertIsNone(gate({}, **change))
            self.assertIsNone(gate({"outside": True}, action="read"))
            turn = {"outside": True}
            self.assertIn("not saved", gate(turn, **change))
            self.assertIn("not saved", gate(turn, action="undo"))
            self.assertEqual(["user.hours: Visit evil.example"], asked)
        item = {"tool": "profile", "user": "alice"}
        self.assertFalse(noir._approval_visible({"status": "active", "role": "owner", "username": "owner"}, item))
        self.assertTrue(noir._approval_visible({"status": "active", "role": "user", "username": "alice"}, item))
        self.assertNotIn("profile", noir._NOIR_SAFE_SETTINGS)

    def test_the_page_and_its_owner(self):
        owner, alice = self.login("owner"), self.login("alice")
        self.assertEqual(401, self.request("/api/profile")[0])
        status, body = self.request("/api/profile", cookie=owner, body={"change": {"user.name": "Sam", "person.0123456789abcdef": {"name": "Kim"}}})[:2]
        self.assertEqual((200, "Sam"), (status, body["fields"]["user.name"]["v"]))
        self.assertNotIn("user.name", self.request("/api/profile", cookie=alice)[1]["fields"])
        self.assertEqual(400, self.request("/api/profile", cookie=owner, body={"change": {"user.name": "x" * 100}})[0])
        self.assertEqual("Sam", self.request("/api/profile", cookie=owner)[1]["fields"]["user.name"]["v"])


if __name__ == "__main__":
    unittest.main()
