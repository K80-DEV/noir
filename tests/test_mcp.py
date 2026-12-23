"""MCP servers: a program on this machine, Streamable HTTP and the older SSE transport."""
import http.server
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync

PROGRAM = '''
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m: continue
    r = {"tools": [{"name": "echo"}]} if m["method"] == "tools/list" else {"protocolVersion": "2024-11-05"}
    if m["method"] == "tools/call": r = {"content": [{"type": "text", "text": "pipe " + m["params"]["arguments"]["say"]}]}
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


def answer(message):
    method, params = message["method"], message.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": "2025-03-26", "capabilities": {}}
    if method == "tools/list":
        if params.get("cursor") == "more":
            return {"tools": [{"name": "second"}]}
        return {"tools": [{"name": "do__it", "description": "Does it"}], "nextCursor": "more"}
    return {"content": [{"type": "text", "text": params["name"] + " " + params["arguments"]["say"]}]}


class McpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        test_mobile_sync.MobileSyncTest.setUpClass.__func__(cls)

    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)

    def setUp(self):
        self.seen, self.mode, self.stream = [], "json", []
        case = self

        class Server(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def reply(self, status, body=b"", kind="application/json", **headers):
                self.send_response(status)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                for name, value in headers.items():
                    self.send_header(name.replace("_", "-"), value)
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                case.seen.append(("GET", self.path, dict(self.headers), None))
                if case.mode not in ("old", "elsewhere"):
                    return self.reply(405)
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Connection", "close")
                self.end_headers()
                box = queue.Queue()
                case.stream.append(box)
                target = "/messages?s=%d" % (len(case.stream) - 1)
                if case.mode == "elsewhere":
                    target = "http://127.0.0.1:1/messages"
                self.wfile.write(("event: endpoint\ndata: %s\n\n" % target).encode())
                self.wfile.flush()
                while True:
                    message = box.get(timeout=20)
                    if message is None:
                        return
                    try:
                        self.wfile.write((": ping\r\nevent: message\r\ndata: " + message + "\r\n\r\n").encode())
                        self.wfile.flush()
                    except OSError:
                        return

            def do_DELETE(self):
                case.seen.append(("DELETE", self.path, dict(self.headers), None))
                self.reply(200)

            def do_POST(self):
                message = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                case.seen.append(("POST", self.path, dict(self.headers), message))
                if case.mode == "login":
                    return self.reply(401)
                if case.mode == "moved":
                    return self.reply(307, Location="http://127.0.0.1:1/")
                if case.mode in ("old", "elsewhere") and self.path == "/mcp":
                    return self.reply(405)
                if "id" not in message:
                    return self.reply(202)
                text = json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": answer(message)})
                if case.mode == "old":
                    case.stream[int(self.path.split("=")[1])].put(text)
                    return self.reply(202)
                if case.mode == "drip":
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.end_headers()
                    try:
                        for _ in range(100):
                            self.wfile.write(b"x")
                            self.wfile.flush()
                            time.sleep(0.05)
                    except OSError:
                        pass
                    self.close_connection = True
                    return None
                if case.mode == "page":
                    return self.reply(200, b"<html>hello</html>", "text/html")
                if case.mode == "events":
                    other = json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {}})
                    split = text.replace(', "id"', ',\ndata:  "id"', 1)
                    return self.reply(200, ("data: %s\n\nid: 7\ndata: %s\n\n" % (other, split)).encode(),
                                      "text/event-stream", Mcp_Session_Id="abc")
                return self.reply(200, text.encode(), Mcp_Session_Id="abc")

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d/mcp" % self.server.server_port

    def tearDown(self):
        for box in self.stream:
            box.put(None)
        self.server.shutdown()
        self.server.server_close()

    def use(self, *servers):
        noir = self.noir
        checked, why = noir._mcp_valid_servers(json.dumps(servers))
        self.assertEqual("", why)
        noir._MCP_TOOL_CACHE.clear()
        return patch.object(noir, "_mcp_servers_for", return_value=checked)

    def check_both_ways(self, **more):
        noir = self.noir
        with self.use(dict(name="far", url=self.url, **more)):
            self.assertEqual({"mcp__far__do_it", "mcp__far__second"}, set(noir._mcp_tool_names("someone")))
            self.assertEqual("do__it now", noir._mcp_execute("mcp__far__do_it", {"say": "now"}, "someone"))

    def test_streamable_http_with_a_session_and_headers(self):
        self.check_both_ways(headers={"Authorization": "Bearer secret"})
        posts = [x for x in self.seen if x[0] == "POST"]
        self.assertTrue(all(x[2]["Authorization"] == "Bearer secret" for x in self.seen))
        self.assertNotIn("Mcp-Session-Id", posts[0][2])
        self.assertEqual(("abc", "2025-03-26"), (posts[1][2]["Mcp-Session-Id"], posts[1][2]["MCP-Protocol-Version"]))
        self.assertEqual(2, sum(x[0] == "DELETE" for x in self.seen), "each session is ended")

    def test_answers_as_events(self):
        self.mode = "events"
        self.check_both_ways()

    def test_the_older_transport_is_found_or_chosen(self):
        self.mode = "old"
        self.check_both_ways()
        self.assertEqual("/messages?s=1", [x for x in self.seen if x[0] == "POST"][-1][1])
        self.seen.clear()
        self.check_both_ways(transport="sse")
        self.assertEqual("GET", self.seen[0][0])

    def test_failures_are_short_and_never_show_a_header(self):
        for mode, words in (("login", "put its key into headers"), ("moved", "redirects"), ("page", "not an MCP server"),
                            ("elsewhere", "HTTP 405")):
            self.mode = mode
            with self.use({"name": "far", "url": self.url, "headers": {"X-Key": "secret"}}):
                said = self.noir._mcp_execute("mcp__far__x", {}, "someone")
                self.assertIn(words, said)
                self.assertNotIn("secret", said)
        self.assertFalse([x for x in self.seen if x[1] != "/mcp"])

    def test_a_server_that_drips_cannot_hold_a_turn(self):
        self.mode = "drip"
        noir, start = self.noir, time.monotonic()
        with self.use({"name": "far", "url": self.url}), patch.object(noir, "MCP_TIMEOUT_INIT", 0.3), \
                patch.object(noir, "MCP_TIMEOUT_CALL", -4.5):
            self.assertTrue(noir._mcp_execute("mcp__far__x", {}, "someone").startswith("Error"))
        self.assertLess(time.monotonic() - start, 3)

    def test_headers_do_not_cross_the_internet_unencrypted(self):
        noir = self.noir
        for ip, local in (("127.0.0.1", 1), ("192.168.1.5", 1), ("100.100.1.1", 1), ("fd00::1", 1), ("::ffff:10.0.0.1", 1),
                          ("8.8.8.8", 0), ("100.128.0.1", 0), ("::ffff:8.8.8.8", 0), ("2606:4700::1", 0)):
            self.assertEqual(bool(local), noir._mcp_local_address(ip), ip)
        found = [(2, 1, 6, "", ("8.8.8.8", 80))]
        with patch.object(noir._nc_sock, "getaddrinfo", return_value=found), \
                patch.object(noir._nc_sock, "create_connection", side_effect=AssertionError("must not connect")), \
                self.use({"name": "far", "url": "http://mcp.example/x", "headers": {"X-Key": "secret"}}):
            self.assertIn("use https", noir._mcp_execute("mcp__far__x", {}, "someone"))

    def test_an_unknown_certificate_is_refused(self):
        import ssl
        with tempfile.TemporaryDirectory() as folder:
            subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=localhost",
                            "-keyout", folder + "/k", "-out", folder + "/c"], check=True, capture_output=True)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(folder + "/c", folder + "/k")
        self.server.socket = context.wrap_socket(self.server.socket, server_side=True)
        with self.use({"name": "far", "url": self.url.replace("http:", "https:"), "headers": {"X-Key": "secret"}}):
            self.assertIn("certificate this server does not trust", self.noir._mcp_execute("mcp__far__x", {}, "someone"))
        self.assertEqual([], self.seen)

    def test_programs_still_work(self):
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder, "p.py")
            program.write_text(PROGRAM)
            with self.use({"name": "near", "command": sys.executable, "args": [str(program)]}):
                self.assertEqual({"mcp__near__echo"}, set(self.noir._mcp_tool_names("someone")))
                self.assertEqual("pipe hi", self.noir._mcp_execute("mcp__near__echo", {"say": "hi"}, "someone"))

    def test_only_sound_settings_are_saved(self):
        check = self.noir._mcp_valid_servers
        good = {"name": "a", "url": "https://x.example/mcp?k=1", "headers": {"X-Key": "v"}}
        self.assertEqual([dict(good)], check([good])[0])
        self.assertEqual([{"name": "a", "url": "http://[fd00::1]:81/", "headers": {}, "transport": "sse"}],
                         check([{"name": "a", "url": "http://[fd00::1]:81/", "transport": "SSE"}])[0])
        for bad in ({"url": "ftp://x"}, {"url": "https://"}, {"url": "https://u:p@x/"}, {"url": "https://x/ y"},
                    {"url": "https://x:99999/"}, {"url": "https://x/#a"}, {"url": "https://x", "command": "npx"},
                    {"url": "https://x", "headers": {"Host": "y"}}, {"url": "https://x", "headers": {"A": "b\r\nC: d"}},
                    {"url": "https://x", "headers": {"A b": "c"}}, {"url": "https://x", "headers": {"A": "1", "a": "2"}},
                    {"url": "https://x", "headers": []}, {"url": "https://x", "transport": "ws"}, {}):
            servers, why = check([dict(bad, name="a")])
            self.assertIsNone(servers, bad)
            self.assertTrue(why)


if __name__ == "__main__":
    unittest.main()
