"""Two real NOIR processes, connected through a "cable" that a test can cut, and the real witness."""
import contextlib
import functools
import http.client
import json
import os
import random
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

SOURCE = Path(__file__).resolve().parent.parent / "noir.py"
MAKE_OWNER = ("import sys, runpy; m = runpy.run_path(sys.argv[1]); m['init_db'](); m['init_registry']();"
              "m['registry_create_user'](sys.argv[2], 'fixture-password', sys.argv[2], 'NOIR', sys.argv[2], role='owner', status='active')")


def free_port(kind=socket.SOCK_STREAM):
    while True:         # below the numbers that Linux gives to outgoing connections, which come and go all the time
        with contextlib.closing(socket.socket(socket.AF_INET, kind)) as s, contextlib.suppress(OSError):
            s.bind(("127.0.0.1", random.randint(10000, 32000)))
            return s.getsockname()[1]


class Cable:
    """Passes TCP connections on until it is cut."""

    def __init__(self, target):
        self.target, self.whole, self.open = target, True, set()
        self.server = socket.create_server(("127.0.0.1", 0))
        self.address = "127.0.0.1:%d" % self.server.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        with contextlib.suppress(OSError):
            while True:
                here, _ = self.server.accept()
                if not self.whole:
                    here.close()
                    continue
                try:
                    there = socket.create_connection(("127.0.0.1", self.target), 5)
                except OSError:
                    here.close()
                    continue
                self.open |= {here, there}
                for a, b in ((here, there), (there, here)):
                    threading.Thread(target=self.copy, args=(a, b), daemon=True).start()

    def copy(self, a, b):
        with contextlib.suppress(OSError):
            while data := a.recv(65536):
                b.sendall(data)
        for s in (a, b):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)
            s.close()
            self.open.discard(s)

    def cut(self):
        self.whole = False
        for s in list(self.open):
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)

    def mend(self):
        self.whole = True


class Server:
    def __init__(self, test, root, name, source=None):
        self.test, self.name, self.home, self.root = test, name, root / name, root
        self.port, self.ha_port = free_port(), free_port()
        self.home.mkdir()
        self.code = self.home / "app" / "cairn.py"
        self.code.parent.mkdir()
        if source is None:
            shutil.copy(SOURCE, self.code)
            for folder in ("connectors", "server"):
                (self.code.parent / folder).symlink_to(SOURCE.parent / folder)
        else:
            self.code.write_bytes(source)
        self.env = dict(os.environ, NOIR_HOME=str(self.home / "data"), NOIR_REGISTRY=str(self.home / "users.db"), NOIR_HOST="127.0.0.1",
                        NOIR_PORT=str(self.port), NOIR_HA_PORT=str(self.ha_port), NOIR_HA_HOST="127.0.0.1", VAULT_KEY_PATH=str(root / "vault.key"))
        self.env.pop("NOIR_TLS_MODE", None)
        self.state = self.home / "data" / "state"
        self.process, self.cookie = None, ""

    def make_owner(self, name):
        subprocess.run([sys.executable, "-W", "ignore", "-c", MAKE_OWNER, str(self.code), name], env=self.env, check=True, capture_output=True, timeout=60)

    def start(self):
        out = open(self.home / "log", "ab")
        self.process = subprocess.Popen([sys.executable, "-W", "ignore", str(self.code)], env=self.env, stdout=out, stderr=out, cwd=self.home)
        out.close()
        self.test.addCleanup(self.kill)

    def kill(self):
        if self.process.poll() is None:
            self.process.send_signal(signal.SIGCONT)
            self.process.kill()
            self.process.wait(10)

    def send(self, method, path, body=None, raw=False):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        with contextlib.closing(client):
            client.request(method, path, None if body is None else json.dumps(body), {"Cookie": self.cookie, "Content-Type": "application/json"})
            answer = client.getresponse()
            data = answer.read()
            if path == "/api/login":
                self.cookie = answer.getheader("Set-Cookie", "").split(";")[0]
            return answer.status, data if raw else json.loads(data or b"null")

    def ha(self, action=None, **body):
        status, data = self.send("GET" if action is None else "POST", "/api/ha/" + (action or "status"), None if action is None else body)
        self.test.assertEqual(200, status, data)
        return data

    def login(self, name):
        self.test.assertEqual(200, self.send("POST", "/api/login", {"username": name, "password": "fixture-password"})[0])

    @property
    def role(self):
        return json.loads((self.state / "ha.json").read_text())["role"]

    def sql(self, text, args=(), db="c"):
        path = self.state / "conversations.db" if db == "c" else self.home / "users.db"
        with contextlib.closing(sqlite3.connect(path, timeout=30)) as c, c:
            return c.execute(text, args).fetchall()

    def add_chat(self, chat, title, user="owner"):
        self.sql("INSERT INTO conversations(id,title,created_at,updated_at,user_id) VALUES(?,?,?,?,?)", (chat, title, time.time(), time.time(), user))

    def say(self, chat, mid, text, role="user", **more):
        row = {"id": mid, "conv_id": chat, "role": role, "content": text, "ts": time.time(), **more}
        self.sql("INSERT INTO messages(%s) VALUES(%s)" % (",".join(row), ",".join("?" * len(row))), tuple(row.values()))

    def dump(self):
        """Everything that both servers must have in common."""
        out = {}
        skip = ("events", "user_quota", "share_presence", "ha_state", "ha_log", "ha_files", "ha_seen", "ha_held")
        for db, path in (("c", self.state / "conversations.db"), ("u", self.home / "users.db")):
            with contextlib.closing(sqlite3.connect(path, timeout=30)) as c:
                for (table,) in c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE '%fts%'"):
                    if table not in skip:
                        out[table] = sorted(c.execute('SELECT * FROM "%s"' % table).fetchall(), key=repr)
                if db == "c":
                    c.execute("INSERT INTO messages_fts(messages_fts) VALUES('integrity-check')")
                    c.rollback()
        for tree in ("identity", "secrets", "avatars", "uploads"):
            for path in sorted((self.home / "data" / tree).rglob("*")):
                if path.is_file() and not path.name.startswith("."):
                    out[str(path.relative_to(self.home / "data"))] = path.read_bytes()
        return out

    def log(self):
        return "\n".join(l for l in (self.home / "log").read_text(errors="replace").splitlines() if "HA:" in l or "Error" in l or "error" in l)[-3000:]


class Pair:
    def __init__(self, test, sources=(None, None), **settings):
        self.test = test
        self.root = Path(tempfile.mkdtemp(prefix="noir-ha-"))
        test.addCleanup(shutil.rmtree, self.root, True)
        (self.root / "vault.key").write_bytes(os.urandom(4096))
        os.chmod(self.root / "vault.key", 0o600)
        self.a, self.b = Server(test, self.root, "alpha", sources[0]), Server(test, self.root, "beta", sources[1])
        makers = [threading.Thread(target=s.make_owner, args=(n,)) for s, n in ((self.a, "owner"), (self.b, "stranger"))]
        for step in ("start", "join"):
            for maker in makers:
                getattr(maker, step)()
        self.to_a, self.to_b = Cable(self.a.ha_port), Cable(self.b.ha_port)
        self.settings = {"after": 5, **settings}

    def connect(self):
        a, b = self.a, self.b
        for server in (a, b):
            server.start()
        for server, name in ((a, "owner"), (b, "stranger")):
            self.until(lambda: server.send("GET", "/health")[0] == 200)
            server.login(name)
        code = a.ha("code", name="alpha", addresses=self.to_a.address)["code"]
        b.ha("join", name="beta", addresses=self.to_b.address, code=code, confirm=True)
        b.cookie = a.cookie           # sessions are copied as well
        self.until(lambda: a.ha()["peer"].get("synced") and b.send("GET", "/api/ha/status")[0] == 200)
        a.ha("settings", settings=self.settings)
        self.until(lambda: b.ha()["settings"] == a.ha()["settings"])
        self.same()

    def until(self, what, seconds=40):
        end, problem = time.monotonic() + seconds, None
        while time.monotonic() < end:
            try:
                if what():
                    return
            except (OSError, ValueError, KeyError, http.client.HTTPException, sqlite3.Error, AssertionError) as err:
                problem = err
            time.sleep(0.15)
        self.test.fail("not in time (%r)\n--- alpha\n%s\n--- beta\n%s" % (problem, self.a.log(), self.b.log()))

    def cut(self):
        self.to_a.cut()
        self.to_b.cut()

    def mend(self):
        self.to_a.mend()
        self.to_b.mend()

    def same(self, seconds=40):
        """Waits until both servers have the same data, and shows the difference if they never do."""
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            a, b = self.a.dump(), self.b.dump()
            if a == b:
                return a
            time.sleep(0.3)
        diff = [k for k in {*a, *b} if a.get(k) != b.get(k)]
        self.test.fail("different: %s\n%s\n--- alpha\n%s\n--- beta\n%s" % (
            diff, [[str(x)[:300] for x in (a.get(k), b.get(k))] for k in diff[:3]], self.a.log(), self.b.log()))


class Witness:
    def __init__(self, test, pair):
        self.test, self.folder, self.port = test, pair.root, free_port(socket.SOCK_DGRAM)
        self.program = pair.root / "noir-witness"
        subprocess.run(["cc", "-g", "-fsanitize=address,undefined", "-o", str(self.program), str(SOURCE.parent / "witness" / "noir_witness.c")],
                       check=True, timeout=60)
        self.process = None

    def start(self, key):
        (self.folder / "witness.key").write_text(key)
        self.process = subprocess.Popen([str(self.program), "-k", str(self.folder / "witness.key"), "-s", str(self.folder / "witness.state"),
                                         "-p", str(self.port), "-b", "127.0.0.1", "-t", "3"], stdout=subprocess.DEVNULL)
        self.test.addCleanup(self.stop)

    def stop(self):
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait(10)


@functools.lru_cache
def one_file():
    """The text of a release."""
    with tempfile.TemporaryDirectory() as folder:
        env = dict(os.environ, NOIR_HOME=folder + "/data", NOIR_REGISTRY=folder + "/users.db")
        subprocess.run([sys.executable, str(SOURCE), "--pack-release", folder + "/x.py"], env=env, check=True, capture_output=True, timeout=30)
        return Path(folder, "x.py").read_text(encoding="utf-8")


def variant(source, version, pin=None, changes=()):
    """The text of NOIR with some lines changed, like another release."""
    changes = [(r'(?m)^VERSION = "[^"]+"', 'VERSION = "%s"' % version), *changes]
    if pin:
        changes.append((r'(?m)^_F20_PIN_B64 = "[^"]+"', '_F20_PIN_B64 = "%s"' % pin))
    for old, new in changes:
        source, count = re.subn(old, lambda _: new, source, count=1)
        assert count == 1, old
    return source.encode()
