"""The help: every topic can be opened, every link leads somewhere, and names of settings exist."""
import re
import unittest

import noir


class HelpTest(unittest.TestCase):
    def test_every_topic_is_complete(self):
        topics = [slug for slug, _, _ in noir.HELP_INDEX]
        self.assertEqual(len(topics), len(set(topics)))
        grouped = [slug for _, slugs in noir.HELP_GROUPS for slug in slugs]
        self.assertEqual(sorted(topics), sorted(grouped))
        for slug in topics:
            if slug != "logs":
                self.assertGreater(len(noir.HELP_BODIES[slug]), 300, slug)

    def test_links_lead_somewhere(self):
        topics = {slug for slug, _, _ in noir.HELP_INDEX}
        pages = [*noir.HELP_BODIES.values(), noir.WEB_UI_CHAT, noir.WEB_UI_SETTINGS, noir.WEB_UI_GROUPS, noir.WEB_UI_MEETINGS, noir.WEB_UI_SHARES]
        for page in pages:
            for slug in re.findall(r'href="/?help/([a-z0-9-]+)["?#]', page):
                self.assertIn(slug, topics)

    def test_names_of_settings_exist(self):
        cards = ("Context limits", "Spending limits", "Long chats", "Model shortcuts", "Prompt library", "Your persona",
                 "Memory files", "Only check this file", "Automatic backups", "Copy in Nextcloud", "Backup to this device",
                 "Token for other apps", "Log out all devices", "Connection &amp; TLS", "Server, then phone")
        text = "".join(noir.HELP_BODIES.values())
        for name in cards:
            self.assertIn(name, text)
            self.assertIn(name.replace("&amp;", "&"), noir.WEB_UI_SETTINGS.replace("&amp;", "&"))

    def test_version_only_for_people_who_are_signed_in(self):
        self.assertNotIn(noir.VERSION, noir._help_page("x", "X", "<p></p>"))
        user = {"agent_name": "", "display_name": "", "username": "a"}
        self.assertIn("v%s //" % noir.VERSION, noir._help_page("x", "X", "<p></p>", user))
        for page in (noir.WEB_UI_CHAT, noir.WEB_UI_SETTINGS, noir.WEB_UI_GROUPS, noir.WEB_UI_MEETINGS, noir.WEB_UI_SHARES):
            self.assertIn("__NOIR_VER__", page)


if __name__ == "__main__":
    unittest.main()
