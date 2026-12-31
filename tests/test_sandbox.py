"""The closed room for commands: what can be reached from inside, what the app may sync, and who may use it."""
import hashlib
import json
import os
import shutil
import socket
import threading
import time
import unittest
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

import test_mobile_sync


@unittest.skipUnless(shutil.which("bwrap"), "bubblewrap is not installed")
class SandboxTest(unittest.TestCase):
    setUpClass = classmethod(test_mobile_sync.MobileSyncTest.setUpClass.__func__)
    request = classmethod(test_mobile_sync.MobileSyncTest.request.__func__)
    login = classmethod(test_mobile_sync.MobileSyncTest.login.__func__)
    sync_request = test_mobile_sync.MobileSyncTest.sync_request

    def setUp(self):

        self.noir.set_setting("sandbox", "1", self.noir.DAEMON_OWNER)
        self.noir.set_setting("sandbox_net", "", self.noir.DAEMON_OWNER)
        for name in ("alice", "bob"):
            self.noir.set_setting("sandbox_mixed", "", name)
        shutil.rmtree(self.noir._BOX_DIR, ignore_errors=True)
        self.noir._box_state["at"] = 0.0
        if self.noir._box_problem():
            self.skipTest(self.noir._box_problem())
        fence = patch.object(self.noir, "allow_tools_for", lambda user: True)
        fence.start()
        self.addCleanup(fence.stop)

    def run_in(self, command, name="alice", **more):
        return self.noir._tool_sandbox({"command": command, **more}, name)

    # what is inside

    def test_only_its_own_folder_and_programs_exist(self):
        secret = Path(self.scratch.name) / "secret.txt"
        secret.write_text("the key")
        with patch.dict(os.environ, {"NOIR_SECRET": "in the environment"}):
            out = self.run_in("cat %s; ls %s; env; id -u; ls -a /; ls /home /etc /root; ls /proc | grep -c '^[0-9]'; pwd; touch /usr/x; echo done" % (secret, self.scratch.name))
        self.assertIn("done", out)
        for word in ("the key", "in the environment", "NOIR_", "users.db", "passwd", "shadow", "hosts"):
            self.assertNotIn(word, out)
        self.assertIn("Read-only file system", out)
        self.assertIn("\n1000\n", out)
        self.assertIn("\n/home/noir\n", out)

    def test_files_stay_and_each_account_has_its_own(self):
        self.assertIn("exit_code: 3", self.run_in("echo mine > a.txt; exit 3"))
        self.assertIn("mine", self.run_in("cat /home/agora/a.txt"))
        self.assertNotIn("mine", self.run_in("cat a.txt", "bob"))
        self.assertIn("mine", self.run_in("cat ../a.txt; pwd", workdir="/home/noir/") + self.run_in("mkdir -p b; cd b; cat ../a.txt"))

    def test_no_network_and_no_way_to_the_server(self):
        server = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(server.close)
        out = self.run_in("exec 3<>/dev/tcp/127.0.0.1/%d && echo reached; python3 -c \"import socket; socket.create_connection(('1.1.1.1', 443), 3)\" && echo out; echo done"
                          % server.getsockname()[1])
        self.assertIn("done", out)
        self.assertNotIn("reached", out)
        self.assertNotIn("\nout", out)
        self.assertIn("switch it on in Settings", out)

    def test_time_and_memory_end_a_command_with_everything_it_started(self):
        begun, mark = time.time(), "31%d" % (os.getpid() % 100000)
        out = self.run_in("sleep %s & sleep %s" % (mark, mark), timeout=1)
        self.assertIn("stopped after 1 seconds", out)
        self.assertLess(time.time() - begun, 8)
        time.sleep(0.5)
        running = [p for p in Path("/proc").glob("[0-9]*/cmdline") if self.words(p) == ["sleep", mark]]
        self.assertEqual([], running)
        with patch.object(self.noir, "_BOX_MEMORY", 100 * 1024 * 1024):
            out = self.run_in("python3 -c \"import time; x = b'1' * 300000000; time.sleep(20)\"")
        self.assertIn("more than 0.1 GB of memory", out)

    @staticmethod
    def words(path):
        try:
            return path.read_bytes().decode().split("\0")[:2]
        except OSError:
            return []

    def test_long_output_keeps_both_ends_and_a_full_folder_says_so(self):
        out = self.run_in("echo first; head -c 3000000 /dev/zero | tr '\\0' x; echo; echo last")
        self.assertLess(len(out), 600_000)
        self.assertIn("first", out)
        self.assertIn("last", out)
        self.assertIn("bytes left out", out)
        self.run_in("head -c 3000000 /dev/zero > big")
        with patch.object(self.noir, "_BOX_QUOTA", 1_000_000):
            self.assertIn("is full", self.run_in("echo x"))

    def test_files_in_memory_count_and_the_folder_cannot_be_overfilled_by_one_command(self):
        with patch.object(self.noir, "_BOX_MEMORY", 100 * 1024 * 1024):
            for place in ("/tmp", "/dev/shm"):
                out = self.run_in("head -c 60000000 /dev/zero > %s/a; python3 -c \"import time; x = b'1' * 60000000; time.sleep(20)\"" % place)
                self.assertIn("more than 0.1 GB of memory", out, place)
                self.assertNotIn("passed", self.run_in("head -c 300000000 /dev/zero > %s/a && echo passed; sleep 1" % place))
        self.assertIn("Read-only", self.run_in("echo x > /dev/file"))
        self.assertIn("fine", self.run_in("echo x > /dev/null && head -c 4 /dev/urandom > /tmp/x && python3 -c 'import multiprocessing; multiprocessing.Lock()' && echo fine"))
        with patch.object(self.noir, "_BOX_QUOTA", 20_000_000):
            begun = time.time()
            out = self.run_in("for i in $(seq 60); do head -c 5000000 /dev/zero > f$i; sleep 0.2; done; echo passed")
            self.assertIn("folder of the sandbox is full", out)
            self.assertNotIn("passed", out)
            self.assertLess(time.time() - begun, 10)
        self.assertLess(self.noir._box_used(self.noir._box_home("alice")), 60_000_000)

    # the way out

    def test_internet_goes_through_the_proxy_and_only_to_public_addresses(self):
        class Site(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()
                self.wfile.write(("hello from %s %s" % (self.headers["Host"], self.path)).encode())

            def log_message(self, *a):
                pass
        site = HTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=site.serve_forever, daemon=True).start()
        self.addCleanup(site.server_close)
        self.addCleanup(site.shutdown)
        self.noir.set_setting("sandbox_net", "1", self.noir.DAEMON_OWNER)
        get = "python3 -c \"import urllib.request as u; print(u.urlopen('%s', timeout=10).read().decode())\" 2>&1 | tail -1; "
        for address in ("http://127.0.0.1", "http://localhost", "https://192.168.1.1", "http://169.254.169.254/x", "http://[::1]", "http://10.0.0.1", "http://100.64.0.1",
                        "http://127.0.0.1:%d" % site.server_port):
            out = self.run_in(get % address)
            self.assertIn("403", out, address)
            self.assertNotIn("hello", out)
        real, vet = socket.create_connection, self.noir._p1j_vet
        with patch.object(self.noir, "_p1j_vet", lambda host, port, policy: ["203.0.113.5"] if host == "example.test" else vet(host, port, policy)), \
                patch("socket.create_connection", lambda address, *a, **k: real(("127.0.0.1", site.server_port) if address[0] == "203.0.113.5" else address, *a, **k)):
            self.assertIn("hello from example.test /page?a=1", self.run_in(get % "http://example.test/page?a=1"))
        self.assertTrue(self.noir._box_mixed("alice"))

    # when NOIR asks

    def test_questions_come_only_where_something_could_leave(self):
        gate = lambda turn: self.noir._command_gate("sandbox_run", {"command": "ls"}, "alice", None, turn, None, None)
        with patch.object(self.noir, "_ask_user", lambda *a, **k: "Asked."), patch.object(self.noir, "_commands_allowed", lambda *a: False):
            self.assertIsNone(gate({"outside": True}))
            self.noir.set_setting("sandbox_net", "1", self.noir.DAEMON_OWNER)
            self.assertIn("Asked.", gate({"outside": True}))
            self.assertIsNone(gate({}))
            self.noir.set_setting("sandbox_net", "", self.noir.DAEMON_OWNER)
            with patch.object(self.noir, "SHELL_APPROVAL", "always"):
                self.assertIn("Asked.", gate({}))
        self.assertFalse(self.noir._reads_outside("sandbox_run", {"command": "ls"}, "alice"))
        self.assertTrue(self.noir._reads_outside("sandbox_run", {"command": "ls", "files": ["x"]}, "alice"))
        self.noir._box_mix("alice")
        self.assertTrue(self.noir._reads_outside("sandbox_run", {"command": "ls"}, "alice"))

    def test_it_is_only_offered_when_it_is_on(self):
        self.assertIn("sandbox_run", self.noir.effective_tool_names("alice"))
        self.noir.set_setting("sandbox", "", self.noir.DAEMON_OWNER)
        self.assertNotIn("sandbox_run", self.noir.effective_tool_names("alice"))
        self.assertIn("not switched on", self.run_in("echo x"))
        self.assertEqual(403, self.sync_request("sandbox", self.alice)[0])
        self.assertEqual(403, self.request("/api/sandbox", cookie=self.bob)[0])
        self.assertEqual(401, self.request("/api/sandbox")[0])

    # files that go in and out

    def test_send_file_takes_a_file_but_never_through_a_link(self):
        secret = Path(self.scratch.name) / "secret2.txt"
        secret.write_text("the key")
        self.run_in("mkdir -p out; echo result > out/r.txt; ln -s %s out/link; ln -s %s dir" % (secret, self.scratch.name))
        self.assertEqual(b"result\n", self.noir._box_file("alice", "/home/noir/out/r.txt", 1000))
        self.assertEqual(b"result\n", self.noir._box_file("alice", "/home/agora/out/r.txt", 1000))
        self.assertIsNone(self.noir._box_file("alice", "/etc/passwd", 1000))
        for bad in ("out/link", "dir/secret2.txt", "../x", "out/../../x", "out", ""):
            with self.assertRaises(self.noir._BoxError, msg=bad):
                self.noir._box_file("alice", "/home/noir/" + bad, 1000)
        with self.assertRaises(self.noir._BoxError):
            self.noir._box_take("alice", [str(secret)])

    def put(self, path, data, base="", cookie=None, digest=None, run=""):
        return self.sync_request("sandbox/file?" + urllib.parse.urlencode({"path": path, "base": base, "at": 1700000000000, "run": run}), cookie or self.alice, data,
                                 {"X-Noir-Sha256": digest or hashlib.sha256(data).hexdigest()})[0]

    def files(self, cookie=None):
        return json.loads(self.sync_request("sandbox", cookie or self.alice)[1])["files"]

    def test_the_app_and_the_server_exchange_files(self):
        one, two = b"print('one')\n", b"print('two')\n"
        sha = lambda data: hashlib.sha256(data).hexdigest()
        self.assertEqual(200, self.put("work/a.py", one, run="1"))
        self.assertEqual({"work/a.py": [sha(one), len(one), 1700000000000, True]}, self.files())
        self.assertEqual({}, self.files(self.bob))
        self.assertIn("one", self.run_in("python3 work/a.py; ./work/a.py"))
        self.assertEqual(200, self.put("work/a.py", one), "the same again is no conflict")
        self.assertEqual(409, self.put("work/a.py", two), "somebody else made this file")
        self.run_in("echo changed > work/a.py")
        self.assertEqual(409, self.put("work/a.py", two, sha(one)))
        self.assertEqual(409, self.sync_request("sandbox/delete?path=work/a.py&base=" + sha(one), self.alice, b"")[0])
        self.assertEqual(200, self.put("work/a.py", two, sha(b"changed\n")))
        self.assertEqual((200, two), self.sync_request("sandbox/file?path=work/a.py", self.alice)[:2])
        self.assertEqual(200, self.sync_request("sandbox/delete?path=work/a.py&base=" + sha(two), self.alice, b"")[0])
        self.assertEqual({}, self.files())
        self.assertEqual(400, self.put("b", one, digest="0" * 64))

    def test_a_folder_goes_with_its_last_file_and_what_does_not_sync_has_a_name(self):
        def put(path):
            data = path.encode()
            return self.sync_request("sandbox/file?" + urllib.parse.urlencode({"path": path, "at": 1700000000000}), self.alice, data,
                                     {"X-Noir-Sha256": hashlib.sha256(data).hexdigest()})[0]
        self.assertEqual([200, 200], [put("away/deep/a"), put("away/b")])
        self.run_in("ln -s /etc away/way; ln -s b away/link")
        listing = json.loads(self.sync_request("sandbox", self.alice)[1])
        self.assertLessEqual({"away/way", "away/link"}, set(listing["skipped"]))
        self.assertEqual(0, listing["left_out"])
        self.run_in("rm away/way away/link")
        for path, left in (("away/deep/a", ["b"]), ("away/b", None)):
            self.sync_request("sandbox/delete?path=%s&base=%s" % (path, hashlib.sha256(path.encode()).hexdigest()), self.alice, b"")
            folder = self.noir._box_home("alice") / "away"
            self.assertEqual(left, [p.name for p in folder.iterdir()] if folder.exists() else None)

    def test_a_new_sandbox_has_another_id_than_an_emptied_one(self):
        which = lambda: json.loads(self.sync_request("sandbox", self.alice)[1])["id"]
        self.run_in("mkdir -p work; echo x > work/a")
        first = which()
        self.assertTrue(first)
        self.run_in("rm -rf /home/noir/* /home/noir/.[!.]*")
        self.assertEqual((first, {}), (which(), self.files()))
        shutil.rmtree(self.noir._BOX_DIR)
        self.assertNotEqual(first, which())

    def test_sync_never_leaves_the_folder(self):
        outside = Path(self.scratch.name) / "outside"
        outside.mkdir(exist_ok=True)
        (outside / "key").write_text("the key")
        self.run_in("ln -s %s way; ln -s %s/key link; mkfifo pipe; mkdir -p .ssh node_modules/x; echo k > .ssh/id; echo m > node_modules/x/m; echo ok > ok" % (outside, outside))
        self.assertEqual(["ok"], list(self.files()))
        for path in ("way/key", "link", "pipe", ".ssh/id", ".bashrc", "work/.profile"):
            self.assertIn(self.sync_request("sandbox/file?path=" + path, self.alice)[0], (400, 404), path)
        for path in ("way/new", "link", "pipe", "ok/below"):
            self.assertEqual(409, self.put(path, b"x"), path)
        for path in ("../x", "/etc/x", "a//b", "", ".", "a/../b", "node_modules/y", "x\ny", "a/" * 60 + "b"):
            self.assertEqual(400, self.put(path, b"x"), path)
        self.sync_request("sandbox/delete?path=way/key&base=" + hashlib.sha256(b"the key").hexdigest(), self.alice, b"")
        self.assertEqual(["key"], [p.name for p in outside.iterdir()])
        self.assertEqual("the key", (outside / "key").read_text())


if __name__ == "__main__":
    unittest.main()
