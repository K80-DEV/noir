"""What the model that sums up a long chat is given: words, and short notes for media."""
import json
import unittest
import uuid
from unittest.mock import patch

import test_mobile_sync
import test_tasks

PICTURE = {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}}
VIDEO = {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + "B" * 5000}}


class CompactionTest(unittest.TestCase):
    setUpClass = classmethod(test_tasks.TasksTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def message(self):
        block = "\n\n--- Attached file: plan.txt (text/plain, 6 B) ---\nFriday\n--- end of plan.txt ---"
        return {"role": "user", "_mid": "m0", "_text": "Look[image: a (1).png (image/png, 3 B)][video: trip.mp4 (video/mp4, 9 B)][attached file: plan.txt, inlined]",
                "content": [{"type": "text", "text": "Look"}, PICTURE, VIDEO, {"type": "text", "text": block}]}

    def compact(self, media):
        noir = self.noir
        noir.set_setting("compaction_media", media, "owner")
        self.addCleanup(noir.set_setting, "compaction_media", "", "owner")
        rows = [self.message()] + [{"role": "assistant", "content": "answer %d" % i, "_mid": "m%d" % (i + 1)} for i in range(noir.compact_keep_recent_for("owner"))]

        class Answer:
            def __enter__(self): return self
            def __exit__(self, *a): pass
        asked = []
        with patch.object(noir, "build_model_request", lambda cfg, payload: asked.append(payload)), \
                patch.object(noir, "_provider_urlopen", lambda *a, **k: Answer()), \
                patch.object(noir, "_p1h_read", lambda *a: json.dumps({"choices": [{"message": {"content": "sum"}}]})):
            self.assertEqual(noir.run_compaction(str(uuid.uuid4()), rows, {"model": "m", "native": False}, username="owner"), "sum")
        return asked[0]["messages"][0]["content"]

    def test_notes_instead_of_media(self):
        text = self.compact("")
        self.assertIsInstance(text, str)
        self.assertIn("[USER #1]\nLook\n\n[Picture: a (1).png (was here, not included)]\n\n[Video: trip.mp4 (was here, not included)]", text)
        self.assertIn("Friday", text)
        self.assertNotIn("base64", text)
        # This used to be thousands of letters for each picture.
        self.assertNotIn("xxxx", text)

    def test_each_kind_has_its_own_switch(self):
        parts = self.compact("videos,files")
        self.assertEqual([p["type"] for p in parts], ["text", "image_url", "text"])
        self.assertIn("[Video: trip.mp4 (was here", parts[2]["text"])
        self.assertIn("[File: plan.txt, 6 B (was here, not included)]", parts[2]["text"])
        self.assertNotIn("Friday", parts[2]["text"])
        self.assertEqual([p["type"] for p in self.compact("none")], ["text", "image_url", "text", "video_url", "text"])

    def test_text_only_requests_did_not_change(self):
        chunk = [("user", self.noir.compact_parts({"role": "user", "content": "Hi"}, set())), ("assistant", self.noir.compact_parts({"role": "assistant", "content": ""}, set()))]
        self.assertEqual(self.noir.compact_content("P\n", chunk), "P\n[USER]\nHi\n\n[ASSISTANT]\n(no text)")

    def test_settings(self):
        noir = self.noir
        cookie = self.login("owner")
        for sent, kept in ((["videos"], ["videos"]), ([], []), ("", ["pictures", "videos"])):
            self.assertEqual(self.request("/api/settings", cookie=cookie, body={"compaction_media": sent})[0], 200)
            self.assertEqual(self.request("/api/settings", cookie=cookie)[1]["compaction_media"], kept)
        self.assertEqual(self.request("/api/settings", cookie=cookie, body={"compaction_media": ["sounds"]})[0], 400)
        self.assertEqual(noir.compact_media_clean("files, pictures"), "pictures,files")
        self.assertEqual(noir.compact_media_clean("none"), "none")
        self.assertIsNone(noir.compact_media_clean("sounds"))
        self.assertEqual(noir._imp21_media({"switches": {"videos": False, "files": True, "tools": False}}), "pictures,files")
        self.assertEqual(noir._imp21_media({"switches": {"videos": False, "pictures": False}}), "none")

