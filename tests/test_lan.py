"""What somebody in the same network can do: hold every place of a port, or read a key on its way."""
import contextlib
import http.client
import socket
import threading
import time
import unittest
import urllib.error
import urllib.request
from types import SimpleNamespace
from unittest.mock import patch

import test_mobile_sync


class LanTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base = test_mobile_sync.MobileSyncTest
        cls.addClassCleanup(base.doClassCleanups)
        base.setUpClass()
        cls.noir = base.noir

    def hold(self, port, source, count):
        """Connections that send the beginning of a message and then nothing."""
        out = []
        for _ in range(count):
            with contextlib.suppress(OSError):
                s = socket.create_connection(("127.0.0.1", port), 3, (source, 0))
                self.addCleanup(s.close)
                s.sendall(b"POST / HTTP/1.1\r\nContent-Length: 1000\r\n\r\nx")
                out.append(s)
        time.sleep(0.3)
        return out

    def listener(self):
        noir = self.noir
        noir._ha.cfg = noir._ha_new_config(id="a", node=1, name="alpha", key="", role="active", epoch=3,
                                           peer={"id": "b", "name": "beta", "links": ["127.0.0.1:8471"]})
        self.addCleanup(setattr, noir._ha, "cfg", None)
        server = noir._HaServer(("0.0.0.0", 0), noir._HaHandler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def test_strangers_cannot_separate_two_servers(self):
        port = self.listener()
        self.hold(port, "127.0.0.9", 60)
        with patch.object(self.noir, "_ha_receive", lambda sealed: b"answer"):
            client = http.client.HTTPConnection("127.0.0.1", port, timeout=4)
            self.addCleanup(client.close)
            client.request("POST", "/", b"x" * 40)
            answer = client.getresponse()
            self.assertEqual((200, b"answer"), (answer.status, answer.read()))

    def test_a_message_that_drips_in_is_cut_off(self):
        with patch.object(self.noir, "_HA_ARRIVE", 1):
            held = self.hold(self.listener(), "127.0.0.9", 1)[0]
            held.settimeout(6)
            start = time.monotonic()
            with contextlib.suppress(ConnectionError):
                while time.monotonic() - start < 5:
                    held.sendall(b"x")
                    time.sleep(0.4)
            self.assertLess(time.monotonic() - start, 5)

    def test_one_ipv6_network_holds_few_places_of_a_group(self):
        noir, taken = self.noir, []
        server = SimpleNamespace(places={}, places_lock=threading.Lock(), _worker_sem=threading.BoundedSemaphore(96), work=None,
                                 shutdown_request=lambda request: None)
        server.left = lambda ip: noir._GrServer.left(server, ip)
        with patch.object(noir.threading, "Thread", lambda **k: SimpleNamespace(start=lambda: taken.append(k["args"]))), patch.object(noir, "_gr_internet", lambda: True):
            for n in range(200):
                noir._GrServer.process_request(server, None, ("2001:db8:1:2::%x" % (n + 1), 1, 0, 0))
            self.assertEqual(32, len(taken))
            noir._GrServer.process_request(server, None, ("2001:db8:1:3::1", 1, 0, 0))
            self.assertEqual(33, len(taken))
        for _, client in taken:
            server.left(client[0])
        self.assertEqual({}, server.places)

    def test_a_key_does_not_travel_unencrypted_over_the_internet(self):
        noir = self.noir
        def ask(address, url, headers):
            sent = SimpleNamespace(open=lambda req, timeout: "sent")
            found = [(2, 1, 6, "", (address, 80))]
            with patch.object(noir, "_p1j_build_opener", lambda *a: sent), patch("socket.getaddrinfo", lambda *a, **k: found):
                return noir._provider_urlopen({"username": noir.DAEMON_OWNER}, urllib.request.Request(url, headers=headers))
        key = {"Authorization": "Bearer k"}
        for address in ("127.0.0.1", "192.168.1.5", "100.100.1.2", "fd7a:115c:a1e0::5"):
            self.assertEqual("sent", ask(address, "http://models.example/v1", key))
        self.assertEqual("sent", ask("8.8.8.8", "https://models.example/v1", key))
        self.assertEqual("sent", ask("8.8.8.8", "http://models.example/v1", {}))
        for name in ("Authorization", "x-api-key", "x-goog-api-key"):
            with self.assertRaisesRegex(urllib.error.URLError, "https"):
                ask("8.8.8.8", "http://models.example/v1", {name: "k"})

    def test_the_ai_is_told_about_another_site(self):
        noir = self.noir
        def fetch(asked, final):
            with patch.object(noir, "_web_request", lambda url, **k: (200, final, b"<p>hello</p>")):
                return noir._tool_web_fetch({"url": asked})
        moved = fetch("https://short.example/x", "https://other.example/y")
        self.assertIn("[REDIRECT: short.example sent this request on to another site, other.example.", moved)
        self.assertLess(moved.index("REDIRECT"), moved.index("hello"))
        for final in ("https://short.example/z", "https://www.short.example/x"):
            self.assertNotIn("REDIRECT", fetch("http://short.example/x", final))

    # the own network
    def visit(self, url, pages, inside=frozenset(), dns=None):
        """Opens an address on a pretended internet. Returns the answer and what was contacted."""
        noir, contacted = self.noir, []
        class Line:
            def __init__(self, host, port, timeout): self.host = host
            def request(self, method, target, body=None, headers=None):
                contacted.append((self.host, self.pinned))
                self.answer = pages[self.host + target]
            def getresponse(self):
                kind, value = self.answer
                parts = [] if kind == 302 else [value.encode()]
                return SimpleNamespace(status=kind, getheader=lambda name, default=None: value if name == "Location" and kind == 302 else default,
                                       read=lambda n=-1: parts.pop() if parts else b"")
            def close(self): pass
        names = {"evil.example": "8.8.8.8", "sneaky.example": "192.168.1.1", **(dns or {})}
        def find(host, port, *a, **k):
            return [(2, 1, 6, "", (names.get(host, host), port or 0))]
        with patch.object(noir, "_PinnedHTTP", Line), patch.object(noir, "_PinnedHTTPS", Line), patch("socket.getaddrinfo", find):
            return noir._tool_web_fetch({"url": url, "_inside": inside}), contacted

    def test_a_page_cannot_send_the_ai_into_the_own_network(self):
        pages = {"evil.example/": (302, "http://192.168.1.1/reboot"), "192.168.1.1/reboot": (200, "router"), "sneaky.example/": (200, "router"),
                 "evil.example/me": (302, "http://127.0.0.1:8470/"), "evil.example/meta": (302, "http://169.254.169.254/"), "192.168.1.1/": (302, "http://10.0.0.9/")}
        said, contacted = self.visit("https://evil.example/", pages)
        self.assertEqual([("evil.example", "8.8.8.8")], contacted)
        for part in ("STOPPED", "evil.example sent this request on to http://192.168.1.1/reboot", "Nothing was sent to it", "call web_fetch with exactly this address"):
            self.assertIn(part, said)
        for url in ("http://sneaky.example/", "https://evil.example/me", "https://evil.example/meta"):
            said, contacted = self.visit(url, pages, inside=None if "sneaky" in url else frozenset({"127.0.0.1", "169.254.169.254"}))
            self.assertNotIn("router", said)
            self.assertNotIn("192.168.1.1", [ip for _, ip in contacted])
            self.assertFalse({"127.0.0.1", "169.254.169.254"} & {ip for _, ip in contacted})
        # agreed to, it opens; but this device cannot send the AI on to the next one
        self.assertIn("router", self.visit("http://192.168.1.1/reboot", pages, inside=frozenset({"192.168.1.1"}))[0])
        pages["router.example/"] = (302, "http://192.168.1.1/reboot")
        self.assertIn("router", self.visit("http://router.example/", pages, inside=frozenset({"router.example"}), dns={"router.example": "192.168.1.1"})[0])
        said, contacted = self.visit("http://192.168.1.1/", pages, inside=frozenset({"192.168.1.1"}))
        self.assertIn("http://10.0.0.9/", said)
        self.assertEqual(1, len(contacted))

    def test_only_the_owner_opens_devices_and_is_asked(self):
        noir, asked = self.noir, []
        self.addCleanup(noir.set_setting, noir._LINK_SITES_KEY, "", "owner")
        def gate(url, user="owner", said="hello", answer=None, turn=None, quiet=False):
            args = {"url": url, "_inside": frozenset({"10.0.0.9"}), "_follow": "x"}
            asked.clear()
            def ask(*a, **more):
                asked.append(more)
                return answer
            with patch.object(noir, "_ask_user", ask):
                refusal = noir._link_gate(args, user, None, [{"role": "user", "content": said}], {} if turn is None else turn, None, None, quiet=quiet)
            return refusal, args.get("_inside"), len(asked)
        router = "http://192.168.1.1/x"
        self.assertEqual((None, frozenset({"192.168.1.1"}), 1), gate(router))
        self.assertEqual({"site": "192.168.1.1", "inside": "192.168.1.1"}, asked[0])
        self.assertEqual((None, frozenset({"192.168.1.1"}), 0), gate(router, said="is 192.168.1.1 up?"))
        self.assertEqual(1, gate(router, said="is 192.168.1.10 up?")[2])
        turn = {}
        refusal, inside, count = gate(router, answer="The user denied this request.", turn=turn)
        self.assertIn("own network", refusal)
        self.assertEqual((frozenset(), 1), (inside, count))
        self.assertEqual(0, gate(router, turn=turn)[2])
        self.assertEqual(("it has to ask", 0), gate(router, quiet=True)[::2])
        self.assertEqual((None, None, 0), gate(router, user="alice"))          # web_fetch then refuses it
        # whatever the user names is meant, but not a name that comes from somewhere else
        with patch.object(noir, "_own_network_address", lambda host: "192.168.1.1"):
            self.assertEqual(0, gate("http://router.example/", said="go to my router at router.example")[2])
            self.assertEqual(0, gate("http://nas/", said="look at http://nas/")[2])
            self.assertEqual(1, gate("http://other.example/", said="go to my router at router.example")[2])
        noir.set_setting(noir._LINK_SITES_KEY, '["192.168.1.1"]', "owner")
        self.assertEqual(0, gate(router)[2])


if __name__ == "__main__":
    unittest.main()
