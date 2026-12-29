"""How messages are written and signed: which rule wins, what the user reads before a mail goes out, and what stays stored."""
import json
import unittest

import test_mobile_sync
import test_profile
import test_tasks

LINE = "Sent via NOIR, my personal AI assistant"
OWN = "sign.0123456789abcdef"


class SendingTest(unittest.TestCase):
    setUpClass = classmethod(test_tasks.TasksTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)
    setUp, tool = test_profile.ProfileTest.setUp, test_profile.ProfileTest.tool

    def signed(self, *args, **kw):
        return self.noir._sn_signed("owner", *args, **kw)

    def test_the_narrowest_rule_wins(self):
        self.tool(action="set", field="agent.name", value="Nova")
        self.assertEqual("Hi\n\n%s\n- Nova" % LINE, self.signed("Hi  \n"))
        self.tool(action="set", field="user.call", value="Sam, boss")
        self.assertEqual("Hi\n\n%s\n- Nova for Sam" % LINE, self.signed("Hi"))
        for target, sign in (("all", "none"), ("E-Mail", "name"), ("Me@Example.org", "line"), ("Kim Lee", "Bye\n[agent], for [NAME]")):
            self.assertIn("Saved.", self.tool(action="set", field="sending", signoff=sign, **{"for": target}))
        self.assertEqual("Hi", self.signed("Hi", "whatsapp"))
        self.assertEqual("Hi\n\n- Nova for Sam", self.signed("Hi", "email", ["you@example.org"]))
        self.assertEqual("Hi\n\n" + LINE, self.signed("Hi", "email", ["ME@example.org"]))
        self.assertEqual("Hi\n\nBye\nNova, for Sam", self.signed("Hi", "email", ["me@example.org"], ["kim  lee"]))
        self.assertEqual("Hi", self.signed("Hi", "sms", (), ["Kim"]))
        # Only this message, and never twice.
        self.assertEqual("Hi\n\n" + LINE, self.signed("Hi", "sms", wanted="Line"))
        self.assertEqual("Hi\n\nCheers", self.signed("Hi\n\nCheers", "sms", wanted="Cheers"))
        self.tool(action="set", field="person", name="Kim Lee", nicknames="Bear")
        self.assertIn("Bye", self.signed("Hi", "sms", (), ["bear"]))

    def test_for_all_names_the_exceptions_and_undo_brings_them_back(self):
        self.tool(action="set", field="sending", signoff="name", style="Formal", **{"for": "me@example.org"})
        self.tool(action="set", field="sending", style="Warm", **{"for": "Kim, Lee"})
        said = self.tool(action="set", field="sending", signoff="line", **{"for": "all"})
        self.assertIn("me@example.org: sign-off: - [Agent] for [Name]", said)
        self.assertNotIn("kim", said)
        self.assertIn("exceptions=true", said)
        said = self.tool(action="set", field="sending", signoff="line", exceptions=True, **{"for": "all"})
        self.assertIn("1 rules", said)
        self.assertEqual("Hi\n\n" + LINE, self.signed("Hi", "email", ["me@example.org"]))
        rules = self.noir._sn_rules(self.noir._pf_view("owner"))
        self.assertEqual({"style": "Formal"}, rules["send.account:me@example.org"])
        self.assertEqual({"style": "Warm"}, rules["send.contact:lee"])
        self.tool(action="undo")
        self.assertIn("- ", self.signed("Hi", "email", ["me@example.org"]))
        self.assertIn("no rule of its own", self.tool(action="set", field="sending", delete=True, **{"for": "Kim"}))
        read = self.tool(action="read")
        self.assertIn("sending, lee: style: Warm", read)
        self.assertNotIn("sending, kim", read)
        self.assertIn("Error", self.tool(action="set", field="sending", **{"for": "all"}))

    def test_only_rules_are_stored(self):
        merge = lambda **f: self.noir._pf_merge("owner", {k.replace("__", ":").replace("_", "."): v for k, v in f.items()}, own=True)[1]
        self.assertIsNone(merge(sign_0123456789abcdef="Bye", send_all={"sign": OWN, "more": 1}))
        self.assertEqual({"sign": OWN}, self.noir._pf_view("owner")["send.all"]["v"])
        self.assertEqual("Hi\n\nBye", self.signed("Hi"))
        for wrong in ({"send_all": "none"}, {"send_all": {"sign": "x"}}, {"send_app__SMS": {"sign": "none"}}, {"send_who__x": {"sign": "none"}}, {"sign_0123456789abcdef": "x" * 501}):
            self.assertIsNotNone(merge(**wrong), wrong)
        self.assertIsNone(merge(sign_0123456789abcdef=None))
        self.assertIn(LINE, self.signed("Hi"))

    def test_the_user_approves_the_mail_with_its_signoff(self):
        noir = self.noir
        catalogue, engine, _net = noir._cx()
        for service, action, args in (("email", "send", {"to": "Kim <kim@example.org>", "subject": "Hi"}), ("google", "gmail_send", {"to": "kim@example.org", "subject": "Hi"}),
                                      ("microsoft", "mail_reply", {"id": "1"}), ("fastmail", "mail_send", {"to": "kim@example.org", "subject": "Hi"})):
            c = {"id": service, "service": service, "title": service, "label": "", "address": "", "user": "me@example.org", "account": "", "permissions": engine.permissions({})
                 if hasattr(engine, "permissions") else {"kinds": {k: "ask" for k in engine.KINDS}, "areas": {}}}
            call, _mode = noir._cx_resolve(c, {"action": action, "args": json.dumps(args), "text": "On my way"}, "owner")
            self.assertTrue(call.args["text"].startswith("On my way\n\n" + LINE), service)
            self.assertIn(LINE, call.preview())
            call, _mode = noir._cx_resolve(c, {"action": action, "args": json.dumps(dict(args, signoff="none")), "text": "On my way"}, "owner")
            self.assertEqual("On my way", call.args["text"])
            self.assertIn("signoff in args", engine.tool(catalogue.service(service), service, c["permissions"])["function"]["description"])
        call, _mode = noir._cx_resolve(c, {"action": "mail_search", "args": '{"words": "x"}'}, "owner")
        self.assertNotIn("text", call.args)


if __name__ == "__main__":
    unittest.main()
