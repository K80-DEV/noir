"""One of two servers is killed, frozen or cut off, with and without the witness."""
import contextlib
import http.client
import os
import signal
import socket
import threading
import time
import unittest

from ha_pair import Pair, Witness, free_port


def prompt(server, number, pid=""):
    return server.send("POST", "/api/prompts", {"action": "save", "id": pid, "name": "counter", "body": str(number)})


class WitnessTest(unittest.TestCase):
    def test_killed_frozen_and_cut(self):
        pair = Pair(self, takeover="manual", safe=True)
        a, b = pair.a, pair.b
        pair.connect()
        witness = Witness(self, pair)
        witness.start(a.ha("witness")["key"])
        a.ha("settings", settings={"witness": "127.0.0.1:%d" % witness.port, "takeover": "auto"})
        pair.until(lambda: a.ha()["witness"]["ok"] and b.ha()["witness"]["ok"] and b.ha()["settings"]["takeover"] == "auto")
        self.assertEqual((1, 1), (a.ha()["witness"]["holder"], b.ha()["witness"]["holder"]))

        # Only the cables are cut: the witness knows that alpha lives, so nothing changes.
        pair.cut()
        pair.until(lambda: b.ha()["failure"])
        time.sleep(7)
        self.assertEqual(("active", "standby"), (a.role, b.role))
        pair.mend()
        pair.until(lambda: not b.ha()["failure"] and not a.ha()["failure"])

        # Killed while it saves: everything that alpha confirmed is on beta.
        pid, last = prompt(a, 0)[1]["id"], [0]

        def write():
            with contextlib.suppress(OSError, http.client.HTTPException, ValueError):
                while True:
                    if prompt(a, last[0] + 1, pid)[0] != 200:
                        return
                    last[0] += 1
        writer = threading.Thread(target=write)
        writer.start()
        time.sleep(2)
        a.process.kill()
        a.process.wait(10)
        writer.join(30)
        self.assertGreater(last[0], 5)
        pair.until(lambda: b.role == "active", 25)
        self.assertGreaterEqual(int(b.sql("SELECT body FROM prompts")[0][0]), last[0])
        self.assertEqual(200, b.send("GET", "/health/active")[0])
        prompt(b, 100000, pid)
        a.start()
        pair.until(lambda: a.role == "standby" and a.ha()["contact"] and not a.ha()["me"]["offer"])
        pair.same()
        self.assertEqual("100000", a.sql("SELECT body FROM prompts")[0][0])

        # Frozen, for example by its hypervisor: beta was active, alpha takes over, and beta notices when it wakes up.
        b.process.send_signal(signal.SIGSTOP)
        pair.until(lambda: a.role == "active", 25)
        prompt(a, 200000, pid)
        b.process.send_signal(signal.SIGCONT)
        pair.until(lambda: b.role == "standby" and not b.ha()["me"]["offer"])
        pair.same()
        self.assertEqual("200000", b.sql("SELECT body FROM prompts")[0][0])


class LastOneTest(unittest.TestCase):
    def test_without_a_witness_the_network_decides(self):
        pair = Pair(self)
        a, b = pair.a, pair.b
        pair.connect()
        silent = free_port(socket.SOCK_DGRAM)
        with contextlib.closing(socket.create_server(("127.0.0.1", 0))) as device:
            status, answer = a.send("POST", "/api/ha/settings", {"settings": {"takeover": "auto"}})
            self.assertEqual(409, status, answer)
            # This name never exists, so for beta it looks as if its own network were gone.
            a.ha("settings", settings={"takeover": "auto", "witness": "127.0.0.1:%d" % silent, "last": True, "devices": ["nothing.invalid:9"]})
            pair.until(lambda: b.ha()["settings"]["last"])
            a.process.send_signal(signal.SIGSTOP)
            pair.until(lambda: b.ha()["failure"])
            time.sleep(9)
            self.assertEqual("standby", b.role)
            a.process.send_signal(signal.SIGCONT)
            pair.until(lambda: not b.ha()["failure"])
            a.ha("settings", settings={"devices": ["nothing.invalid:9", "127.0.0.1:%d" % device.getsockname()[1]]})
            pair.until(lambda: len(b.ha()["settings"]["devices"]) == 2)
            a.process.send_signal(signal.SIGSTOP)
            pair.until(lambda: b.role == "active", 40)
            a.process.send_signal(signal.SIGCONT)
            pair.until(lambda: a.role == "standby" and not a.ha()["me"]["offer"])
            pair.same()

    def test_only_one_may_save(self):
        pair = Pair(self, only_one=True)
        a, b = pair.a, pair.b
        pair.connect()
        self.assertEqual(200, prompt(a, 1)[0])
        pair.cut()
        pair.until(lambda: a.ha()["failure"] and b.ha()["failure"])
        self.assertEqual((503, 503), (prompt(a, 2)[0], prompt(b, 2)[0]))
        self.assertEqual(200, a.send("GET", "/", raw=True)[0])
        pair.mend()
        pair.until(lambda: prompt(a, 3)[0] == 200)


class StrangerTest(unittest.TestCase):
    def test_nobody_else_gets_an_answer(self):
        pair = Pair(self)
        pair.connect()
        seen = []
        real = pair.to_b.copy

        def listen(x, y):          # someone in the network records what alpha sends to beta
            data = b""
            with contextlib.suppress(OSError):
                while part := x.recv(65536):
                    data += part
                    y.sendall(part)
            seen.append(data)
            for s in (x, y):
                s.close()
        pair.to_b.copy = listen
        pair.until(lambda: any(d.startswith(b"POST") for d in seen))
        pair.to_b.copy = real
        message = next(d for d in seen if d.startswith(b"POST"))
        self.assertNotIn(b"beat", message)
        for data in (message, message[:-1] + b"x", b"POST / HTTP/1.1\r\nContent-Length: 40\r\n\r\n" + os.urandom(40),
                     b"POST / HTTP/1.1\r\nContent-Length: 999999999\r\n\r\n", b"GET / HTTP/1.1\r\n\r\n"):
            with contextlib.closing(socket.create_connection(("127.0.0.1", pair.b.ha_port), 5)) as s:
                s.sendall(data)
                answer = s.recv(65536)
            self.assertRegex(answer, rb"^HTTP/1\.\d (403|501)")
        self.assertTrue(pair.a.ha()["contact"])


if __name__ == "__main__":
    unittest.main()
