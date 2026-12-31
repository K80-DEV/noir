# A closed room for commands. A part of NOIR: noir.py says how the parts belong together.
# execute_shell works on the server itself. sandbox_run does not: bubblewrap (bwrap) gives a command the programs of this
# system to read, one folder of its own to write in, and nothing else. It sees no data of NOIR, no keys, no other files and
# no other processes. The folder is /home/noir, as in the sandbox of the app, and the endpoints for keeping both the same are ready.
#
# Without the internet switched on, there is no network at all. With it, there is one way out: a proxy in NOIR that opens only
# public addresses, never this machine or the network at home.

_BOX_DIR = STATE / "sandbox"
_BOX_HOME = "/home/noir"
_BOX_QUOTA = _env_bytes("NOIR_SANDBOX_QUOTA_BYTES", 10 * 1024 ** 3)       # for each account
_BOX_MEMORY = _env_bytes("NOIR_SANDBOX_MEMORY_BYTES", 2 * 1024 ** 3)      # all processes of one command
_BOX_SECONDS = 600
_BOX_FREE = 1024 ** 3               # what always stays free on the disk of the server
_BOX_KEPT = 200_000                 # characters of the output at the beginning, and as many at the end
_BOX_LINES = 64                     # connections at the same time
_BOX_SYNC_FILE = 64 * 1024 * 1024   # larger files are not synced
_BOX_SYNC_FILES = 20_000
# Made for one processor, made again at any time, or logins that belong to one device.
_BOX_NOT_SYNCED = frozenset((".cache", "node_modules", "__pycache__", ".venv", "venv", ".npm", ".cargo", ".rustup", ".gradle", ".local", ".tmp",
                             ".ssh", ".gnupg", ".aws", ".kube", ".docker", ".netrc", ".git-credentials", ".pypirc", ".npmrc", ".config",
                   # run by themselves on the other side, or remember what was typed
                   ".profile", ".bashrc", ".bash_profile", ".bash_login", ".bash_logout", ".bash_aliases", ".zshrc", ".zshenv", ".zprofile",
                   ".zlogin", ".ashrc", ".inputrc", ".gitconfig", ".envrc", ".bash_history", ".ash_history", ".zsh_history", ".python_history", ".node_repl_history", ".lesshst", ".viminfo"))
_box_state = {"at": 0.0, "problem": None}
_box_lock = Lock()
_box_hashes = {}                    # (account, path) -> (what the file looked like, its hash)

# Runs inside: gives the programs a proxy at an address that they can use and passes everything on to the socket of NOIR.
_BOX_BRIDGE = """
import socket, subprocess, sys, threading
s = socket.create_server(("127.0.0.1", 3128))
def copy(a, b):
    try:
        while True:
            d = a.recv(65536)
            if not d: break
            b.sendall(d)
    except OSError: pass
    for x in (a, b):
        try: x.shutdown(socket.SHUT_RDWR)
        except OSError: pass
def serve():
    while True:
        a, _ = s.accept()
        b = socket.socket(socket.AF_UNIX)
        try: b.connect("/run/noir/net")
        except OSError: a.close(); continue
        for x, y in ((a, b), (b, a)): threading.Thread(target=copy, args=(x, y), daemon=True).start()
threading.Thread(target=serve, daemon=True).start()
sys.exit(subprocess.call(sys.argv[1:]) & 255)
"""


class _BoxError(Exception):
    pass


def _box_owner_setting(key):
    return str(get_setting(key, "", DAEMON_OWNER) or "") == "1"


def _box_python():
    """A Python that can also be seen inside, or None."""
    return next((p for p in (os.path.realpath(sys.executable), "/usr/bin/python3") if p.startswith("/usr/") and os.path.exists(p)), None)


def _box_problem():
    """None if commands can run in the closed room here, else why not. Tried for real, and again after ten minutes."""
    with _box_lock:
        if time.time() - _box_state["at"] < 600:
            return _box_state["problem"]
    problem = None
    if not shutil.which("bwrap"):
        problem = "The program bubblewrap is missing. Install it on the server, for example with: sudo apt install bubblewrap"
    elif any(os.path.realpath(p).startswith("/usr/") for p in (STATE, BASE)):
        problem = "NOIR keeps its data below /usr, which the sandbox can read."
    else:
        try:
            p = subprocess.run([*_box_walls(), "/bin/sh", "-c", "exit 7"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
            if p.returncode != 7:
                problem = "This system does not allow it: " + (p.stderr.strip()[-300:] or "exit code %d" % p.returncode)
        except (OSError, subprocess.TimeoutExpired) as err:
            problem = "bubblewrap could not start: %s" % str(err)[:300]
    with _box_lock:
        _box_state.update(at=time.time(), problem=problem)
    return problem


def _box_ready():
    return _box_owner_setting("sandbox") and _box_problem() is None


def _box_home(username, create=True):
    home = _BOX_DIR / hashlib.sha256(username.encode()).hexdigest()[:32]
    if create:
        _BOX_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        with contextlib.suppress(FileExistsError):
            home.mkdir(mode=0o700)
            # Tells the app that this is a new sandbox, not one in which everything was deleted.
            set_setting("sandbox_id", uuid.uuid4().hex, username)
    return home


def _box_walls(home=None, net=None):
    """The command line of bwrap. What is not named here does not exist inside."""
    walls = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv", "--cap-drop", "ALL", "--uid", "1000", "--gid", "1000",
             "--hostname", "sandbox", "--ro-bind", "/usr", "/usr"]
    for name in ("bin", "sbin", "lib", "lib32", "lib64", "libx32"):
        if os.path.islink("/" + name):
            walls += ["--symlink", "usr/" + name, "/" + name]
        elif os.path.isdir("/" + name):
            walls += ["--ro-bind", "/" + name, "/" + name]
    # Nothing of /etc but what programs need to start. No users, no hosts, no settings of this server.
    for path in ("/etc/ld.so.cache", "/etc/alternatives", "/etc/ssl/certs", "/etc/ca-certificates.conf", "/etc/localtime", "/etc/mime.types"):
        if os.path.exists(path):
            walls += ["--ro-bind", os.path.realpath(path) if os.path.islink(path) else path, path]
    walls += ["--proc", "/proc", "--dev", "/dev", "--size", str(_BOX_MEMORY), "--tmpfs", "/dev/shm", "--remount-ro", "/dev",
              "--size", str(_BOX_MEMORY), "--tmpfs", "/tmp", "--size", str(16 * 1024 * 1024), "--tmpfs", "/run", "--dir", _BOX_HOME, "--symlink", "noir", "/home/agora"]
    env = {"HOME": _BOX_HOME, "USER": "noir", "LOGNAME": "noir", "LANG": "C.UTF-8", "TERM": "dumb", "TMPDIR": "/tmp", "PYTHONUNBUFFERED": "1",
           "PATH": _BOX_HOME + "/.local/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", "PIP_BREAK_SYSTEM_PACKAGES": "1", "PIP_USER": "1",
           "NPM_CONFIG_PREFIX": _BOX_HOME + "/.local"}
    if home is not None:
        walls += ["--bind", str(home), _BOX_HOME, "--chdir", _BOX_HOME]
    if net:
        walls += ["--ro-bind", net, "/run/noir"]
        for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY"):
            env[key] = "http://127.0.0.1:3128"
    for key, value in env.items():
        walls += ["--setenv", key, value]
    return walls


# --- the way out ---

def _box_line(client):
    """One connection of a program inside. The address is looked up once, checked, and exactly that one is opened."""
    import socket
    out = None
    try:
        client.settimeout(30)
        head = b""
        while b"\r\n\r\n" not in head:
            piece = client.recv(8192)
            if not piece or len(head) > 65536:
                return
            head += piece
        first, rest = head.split(b"\r\n", 1)
        method, target, _ = first.decode("latin-1").split(" ", 2)
        if method == "CONNECT":
            parts = urllib.parse.urlsplit("//" + target)
        else:
            parts = urllib.parse.urlsplit(target)
            if parts.scheme != "http":
                raise ValueError
        port = parts.port or (443 if method == "CONNECT" else 80)
        if port not in (80, 443):
            raise urllib.error.URLError("only the ports 80 and 443 are open")
        addresses, problem = _p1j_vet(parts.hostname, port, "public"), None
        for address in addresses:
            try:
                out = socket.create_connection((address, port), 15)
                break
            except OSError as err:
                problem = err
        if out is None:
            raise problem
        if method == "CONNECT":
            client.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            if rest.split(b"\r\n\r\n", 1)[1:]:
                out.sendall(rest.split(b"\r\n\r\n", 1)[1])
        else:
            path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
            # One request for each connection, so that a second one cannot name another address.
            fields = [f for f in rest.split(b"\r\n\r\n", 1)[0].split(b"\r\n") if not f.lower().startswith((b"proxy-", b"connection:"))]
            out.sendall(("%s %s HTTP/1.1\r\n" % (method, path)).encode("latin-1") + b"\r\n".join(fields + [b"Connection: close"]) + b"\r\n\r\n"
                        + rest.split(b"\r\n\r\n", 1)[1])
        for end in (client, out):
            end.settimeout(300)
        back = Thread(target=_box_copy, args=(out, client), daemon=True)
        back.start()
        _box_copy(client, out)
        back.join(300)
    except (ValueError, OSError, UnicodeError) as err:
        with contextlib.suppress(OSError):
            text = "NOIR did not open this address: %s\n" % getattr(err, "reason", err)
            client.sendall(("HTTP/1.1 403 Forbidden\r\nContent-Type: text/plain\r\nContent-Length: %d\r\nConnection: close\r\n\r\n%s"
                            % (len(text.encode()), text)).encode())
    finally:
        for end in (client, out):
            if end is not None:
                end.close()


def _box_copy(source, target):
    import socket
    with contextlib.suppress(OSError):
        while piece := source.recv(65536):
            target.sendall(piece)
    with contextlib.suppress(OSError):
        target.shutdown(socket.SHUT_WR)


@contextlib.contextmanager
def _box_way_out():
    """A folder with the socket of the proxy, as long as one command runs."""
    import socket
    with tempfile.TemporaryDirectory(prefix="noir-net-") as folder:
        door, free = socket.socket(socket.AF_UNIX), threading.BoundedSemaphore(_BOX_LINES)
        door.bind(folder + "/net")
        door.listen(64)
        live = WeakSet()

        def serve(client):
            try:
                _box_line(client)
            finally:
                free.release()

        def accept():
            while True:
                try:
                    client, _ = door.accept()
                except OSError:
                    return
                if not free.acquire(timeout=30):
                    client.close()
                    continue
                live.add(client)
                Thread(target=serve, args=(client,), daemon=True).start()
        Thread(target=accept, name="sandbox-net", daemon=True).start()
        try:
            yield folder
        finally:
            with contextlib.suppress(OSError):
                door.shutdown(socket.SHUT_RDWR)
            door.close()
            for client in list(live):
                with contextlib.suppress(OSError):
                    client.shutdown(socket.SHUT_RDWR)


# --- running ---

def _box_family_memory(pid):
    """Bytes in memory of a process and everything below it, with the files that they keep there."""
    parents, sizes, rooms = {}, {}, {}
    page = os.sysconf("SC_PAGE_SIZE")
    for entry in os.listdir("/proc"):
        if entry.isdigit():
            with contextlib.suppress(OSError, ValueError, IndexError):
                with open("/proc/%s/stat" % entry) as f:
                    fields = f.read().rsplit(")", 1)[1].split()
                parents[int(entry)], sizes[int(entry)] = int(fields[1]), int(fields[21]) * page
    total = 0
    for each in sizes:
        at = each
        while at and at != pid:
            at = parents.get(at)
        if at == pid:
            total += sizes[each]
            rooms.setdefault(parents[each], each)
    # The folders /tmp and /dev/shm are memory too, seen through a process that lives in the room.
    seen = set()
    for each in rooms.values():
        for name in ("tmp", "dev/shm"):
            with contextlib.suppress(OSError):
                path = "/proc/%d/root/%s" % (each, name)
                device = os.stat(path).st_dev
                if device not in seen and device not in _box_own_devices():
                    seen.add(device)
                    room = os.statvfs(path)
                    total += (room.f_blocks - room.f_bfree) * room.f_frsize
    return total


def _box_own_devices():
    """The folders of the server itself. What is in those does not count."""
    found = set()
    for name in ("/tmp", "/dev/shm", "/"):
        with contextlib.suppress(OSError):
            found.add(os.stat(name).st_dev)
    return found


class _BoxDisk:
    """Watches how much a running command writes. Counting a large folder takes a while, so it is done rarely, and at once if the disk fills up quickly."""

    def __init__(self, home, used):
        self.home, self.used, self.free, self.next = home, used, shutil.disk_usage(home).free, time.time() + 2

    def full(self):
        free = shutil.disk_usage(self.home).free
        if free < _BOX_FREE:
            return "It was stopped because the disk of the server is nearly full."
        begun = time.time()
        if begun < self.next and self.free - free < _BOX_QUOTA - self.used:
            return ""
        self.used, self.free = _box_used(self.home), free
        self.next = time.time() + max(2, 20 * (time.time() - begun))
        return "It was stopped because the folder of the sandbox is full (%.1f GB)." % (_BOX_QUOTA / 1024 ** 3) if self.used > _BOX_QUOTA else ""


def _box_used(home):
    used = 0
    for folder, _, files in os.walk(home):
        for name in files:
            with contextlib.suppress(OSError):
                used += os.lstat(os.path.join(folder, name)).st_blocks * 512
    return used


def _box_run(username, command, timeout, workdir=""):
    """(exit code, output, what stopped it or "")."""
    home = _box_home(username)
    used = _box_used(home)
    if used > _BOX_QUOTA:
        raise _BoxError("The folder of the sandbox is full (%d GB). Delete something there first." % (_BOX_QUOTA // 1024 ** 3))
    if shutil.disk_usage(home).free < _BOX_FREE:
        raise _BoxError("The disk of the server is nearly full.")
    shell = "/bin/bash" if os.path.exists("/bin/bash") else "/bin/sh"
    # The limits hold for everything that the command starts, and nobody inside can lift them.
    start = "echo 1000 > /proc/self/oom_score_adj; ulimit -c 0; ulimit -f 4194304; ulimit -u 2048 2>/dev/null; cd -- \"$2\" || exit 1; exec %s -c \"$1\"" % shell
    inside = [shell, "-c", start, "sandbox", command, workdir or _BOX_HOME]
    python = _box_python() if _box_owner_setting("sandbox_net") else None
    with (_box_way_out() if python else contextlib.nullcontext()) as net:
        line = [*_box_walls(home, net), *([python, "-c", _BOX_BRIDGE] if net else []), *inside]
        process = subprocess.Popen(line, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        first, last, seen = bytearray(), bytearray(), [0]

        def listen():
            while piece := process.stdout.read1(65536):
                seen[0] += len(piece)
                room = _BOX_KEPT - len(first)
                first.extend(piece[:max(0, room)])
                last.extend(piece[max(0, room):])
                if len(last) > 2 * _BOX_KEPT:
                    del last[:-_BOX_KEPT]
        reader = Thread(target=listen, daemon=True)
        reader.start()
        until, stopped, disk = time.time() + timeout, "", _BoxDisk(home, used)
        while True:
            try:
                process.wait(0.5)
                break
            except subprocess.TimeoutExpired:
                if time.time() > until:
                    stopped = "It was stopped after %d seconds." % timeout
                elif _box_family_memory(process.pid) > _BOX_MEMORY:
                    stopped = "It was stopped because it used more than %.1f GB of memory." % (_BOX_MEMORY / 1024 ** 3)
                else:
                    stopped = disk.full()
                if stopped:
                    # The first process of the room dies with bwrap, and with it everything inside.
                    with contextlib.suppress(OSError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait(10)
                    break
        reader.join(5)
        process.stdout.close()
    left_out = seen[0] - len(first) - len(last[-_BOX_KEPT:])
    text = first.decode("utf-8", "replace") + ("\n[%d bytes left out]\n" % left_out if left_out > 0 else "") + last[-_BOX_KEPT:].decode("utf-8", "replace")
    return process.returncode, text, stopped


def _box_mixed(username):
    """Whether something from outside may be in the folder: from the internet, from an attachment or from the app."""
    return get_setting("sandbox_mixed", "", username) == "1"


def _box_mix(username):
    if not _box_mixed(username):
        set_setting("sandbox_mixed", "1", username)


def _box_take(username, paths):
    """Copies attachments of the user into the folder. The names that they have there."""
    names = []
    for text in ([paths] if isinstance(paths, str) else paths or [])[:20]:
        path = Path(os.path.realpath(str(text)))
        if path.parent.parent != Path(os.path.realpath(UPLOADS_DIR)) or not path.is_file():
            raise _BoxError("%s is not an attachment of a chat." % str(text)[:200])
        with contextlib.closing(sqlite3.connect(DB_PATH, timeout=DB_WAIT)) as db:
            row = db.execute("SELECT a.name FROM attachments a JOIN conversations c ON c.id=a.conv_id WHERE a.conv_id=? AND a.stored_name=? AND c.user_id=?",
                             (path.parent.name, path.name, username)).fetchone()
        if row is None:
            raise _BoxError("%s is not an attachment of a chat." % str(text)[:200])
        name = _f15_safe(row[0])
        with _box_folder(username, []) as fd:
            part = ".noir-" + uuid.uuid4().hex
            with path.open("rb") as source, os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=fd), "wb") as f:
                shutil.copyfileobj(source, f, 1024 * 1024)
            try:
                os.replace(part, name, src_dir_fd=fd, dst_dir_fd=fd)
            except OSError:
                os.unlink(part, dir_fd=fd)
                raise _BoxError("A folder in the sandbox already has the name %s." % name) from None
        names.append(name)
    if names:
        _box_mix(username)
    return names


def _box_file(username, path, most):
    """The bytes of a file that a command left in the folder, for send_file. None if the path leads elsewhere."""
    inside = next((path[len(h):] for h in (_BOX_HOME + "/", "/home/agora/") if path.startswith(h)), None)
    if inside is None or not _box_ready():
        return None
    *folders, name = [p for p in inside.split("/") if p not in ("", ".")] or [""]
    if ".." in folders or name in ("", ".."):
        raise _BoxError("file not found: %s" % path[:200])
    try:
        with _box_folder(username, folders) as fd, _box_open(name, fd) as f:
            if os.fstat(f.fileno()).st_size > most:
                raise _BoxError("file too large (cap %d)" % most)
            return f.read(most)
    except OSError:
        raise _BoxError("file not found: %s" % path[:200]) from None


_BOX_NO_NET = re.compile(r"Could not resolve|Temporary failure in name resolution|Network is unreachable|Name or service not known|EAI_AGAIN|Failed to establish a new connection")


def _tool_sandbox(args, username):
    if not username or _is_share_principal(username) or not _box_ready():
        return "Error: the sandbox is not switched on."
    command = str(args.get("command") or "")
    if not command.strip():
        return "Error: need command"
    where = os.path.normpath(os.path.join(_BOX_HOME, str(args.get("workdir") or "")))
    try:
        _box_take(username, args.get("files"))
        if _box_owner_setting("sandbox_net"):
            _box_mix(username)
        code, text, stopped = _box_run(username, command, _p1i_bint(args.get("timeout"), 1, _BOX_SECONDS, 60), where)
    except _BoxError as err:
        return "Error: %s" % err
    if not _box_owner_setting("sandbox_net") and _BOX_NO_NET.search(text):
        stopped += "The sandbox has no internet access. The owner can switch it on in Settings, Tools."
    return "exit_code: %d\n%s%s" % (code, stopped + "\n" if stopped else "", text)


# --- the folder and the app ---
# A program inside can put a link anywhere, also one that points to a file of NOIR. So from outside, every step of a path is
# opened by itself, and never through a link.

def _box_path(text):
    parts = str(text or "").split("/")
    if (len(str(text)) > 1000 or len(parts) > 40 or any(p in ("", ".", "..") or len(p.encode()) > 255 or not p.isprintable() for p in parts)
            or any(p in _BOX_NOT_SYNCED for p in parts)):
        raise _MobileSyncError(400, "this file is not synced")
    return parts


@contextlib.contextmanager
def _box_folder(username, parts, create=False):
    fd = os.open(_box_home(username), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in parts:
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, 0o755, dir_fd=fd)
            below = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = below
        yield fd
    finally:
        os.close(fd)


def _box_open(name, fd):
    file = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
    if not stat.S_ISREG(os.fstat(file).st_mode):
        os.close(file)
        raise FileNotFoundError(name)
    return os.fdopen(file, "rb")


def _box_hash(username, path, name, fd):
    """(hash, size, time in milliseconds, whether it can be run) or None. Only read again if it looks different."""
    try:
        with _box_open(name, fd) as f:
            info = os.fstat(f.fileno())
            if info.st_size > _BOX_SYNC_FILE:
                return None
            looks, kept = (info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns), _box_hashes.get((username, path))
            sha = kept[1] if kept and kept[0] == looks else hashlib.file_digest(f, "sha256").hexdigest()
            _box_hashes[(username, path)] = (looks, sha)
            return sha, info.st_size, info.st_mtime_ns // 1000000, bool(info.st_mode & 0o100)
    except OSError:
        return None


def _box_files(username):
    """Everything that syncs: path -> [hash, size, time, can be run], the names of what is there but does not sync, and
    how much more there may be that has no name here. The app must not take any of that for deleted."""
    found, skipped, unknown = {}, [], []
    for folder, folders, names, fd in os.fwalk(_box_home(username), follow_symlinks=False, onerror=unknown.append):
        inside = os.path.relpath(folder, _box_home(username))
        folders[:] = [f for f in folders if f not in _BOX_NOT_SYNCED and f.isprintable()]
        for name in names + [f for f in folders if stat.S_ISLNK(os.stat(f, dir_fd=fd, follow_symlinks=False).st_mode)]:
            path = name if inside == "." else inside + "/" + name
            try:
                _box_path(path)
            except _MobileSyncError:
                continue
            about = _box_hash(username, path, name, fd)
            if about is None or len(found) >= _BOX_SYNC_FILES:
                skipped.append(path)
            else:
                found[path] = list(about)
    for key in [k for k in _box_hashes if k[0] == username and k[1] not in found]:
        _box_hashes.pop(key, None)
    return found, skipped, len(unknown)


def _box_put(username, path, body, base, at, run):
    """Writes a file whole or not at all, and only if it is still what the app knows. base "" = there was none."""
    *folders, name = _box_path(path)
    if _box_used(_box_home(username)) + len(body) > _BOX_QUOTA:
        raise _MobileSyncError(507, "the sandbox on the NOIR server is full")
    _mobile_need_space(len(body))
    try:
        with _box_folder(username, folders, create=True) as fd:
            now = _box_hash(username, path, name, fd)
            if now is None:
                with contextlib.suppress(FileNotFoundError):
                    os.stat(name, dir_fd=fd, follow_symlinks=False)
                    raise _MobileSyncError(409, "something else has this name")
            if (now[0] if now else "") not in (base, hashlib.sha256(body).hexdigest()):
                raise _MobileSyncError(409, "the file changed on the server")
            part = ".noir-" + uuid.uuid4().hex
            try:
                with os.fdopen(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd), "wb") as f:
                    f.write(body)
                    os.fchmod(f.fileno(), 0o755 if run else 0o644)
                    f.flush()
                    os.utime(f.fileno(), (at / 1000, at / 1000))
                os.replace(part, name, src_dir_fd=fd, dst_dir_fd=fd)
            except OSError:
                with contextlib.suppress(OSError):
                    os.unlink(part, dir_fd=fd)
                raise
    except (NotADirectoryError, IsADirectoryError, FileExistsError):
        raise _MobileSyncError(409, "something else has this name") from None
    except OSError as err:
        if err.errno == 40:         # a link in the path
            raise _MobileSyncError(409, "something else has this name") from None
        raise


def _box_remove(username, path, base):
    *folders, name = _box_path(path)
    try:
        with _box_folder(username, folders) as fd:
            now = _box_hash(username, path, name, fd)
            if now is None:
                return
            if now[0] != base:
                raise _MobileSyncError(409, "the file changed on the server")
            os.unlink(name, dir_fd=fd)
        # A folder goes with its last file.
        while folders:
            *folders, name = folders
            with _box_folder(username, folders) as fd:
                os.rmdir(name, dir_fd=fd)
    except OSError:
        return


def _box_handler(handler, username, action, query, write):
    """/sandbox of the app."""
    try:
        if not _box_ready():
            raise _MobileSyncError(403, "the sandbox of this NOIR server is switched off")
        if not allow_tools_for(registry_get_user(username)):
            raise _MobileSyncError(403, "this account may not use the sandbox")
        if action == "" and not write:
            files, skipped, unknown = _box_files(username)
            return handler._json(200, {"files": files, "skipped": skipped, "left_out": unknown, "id": get_setting("sandbox_id", "", username)})
        if action == "file" and not write:
            *folders, name = _box_path(query.get("path"))
            try:
                with _box_folder(username, folders) as fd, _box_open(name, fd) as f:
                    data = f.read(_BOX_SYNC_FILE + 1)
            except OSError:
                raise _MobileSyncError(404, "this file is not there any more") from None
            if len(data) > _BOX_SYNC_FILE:
                raise _MobileSyncError(413, "this file is too large")
            return _mobile_send(handler, data, "application/octet-stream")
        if not write or action not in ("file", "delete"):
            raise _MobileSyncError(404, "unknown mobile sync route")
        base = query.get("base", "")
        if not re.fullmatch(r"(?:[0-9a-f]{64})?", base):
            raise _MobileSyncError(400, "invalid base revision")
        body = handler._read_body(_BOX_SYNC_FILE)
        if body is None:
            return None
        if action == "delete":
            _box_remove(username, query.get("path"), base)
        else:
            if hashlib.sha256(body).hexdigest() != handler.headers.get("X-Noir-Sha256", ""):
                raise _MobileSyncError(400, "the file did not arrive as it was sent")
            at = query.get("at", "")
            _box_mix(username)
            _box_put(username, query.get("path"), body, base, int(at) if re.fullmatch(r"\d{1,14}", at) else int(time.time() * 1000), query.get("run") == "1")
        handler._json(200, {"ok": True})
    except _MobileSyncError as err:
        handler._json(err.status, {"error": str(err)})
    except OSError as err:
        log.warning("Sandbox sync: %s", err)
        handler._json(500, {"error": "the NOIR server could not read or write the file"})


def _box_page(handler, body=None):
    """/api/sandbox: the switches of the owner."""
    user = handler._need_user()
    if user is None:
        return
    if user["role"] != "owner":
        return handler._json(403, {"error": "only the owner of this server can change this"})
    if body is not None:
        for key in ("sandbox", "sandbox_net"):
            if isinstance(body.get(key), bool):
                set_setting(key, "1" if body[key] else "", DAEMON_OWNER)
        if body.get("again") is True or body.get("sandbox") is True:
            _box_state["at"] = 0.0
        if body.get("empty") is True:
            shutil.rmtree(_box_home(user["username"], create=False), ignore_errors=True)
            set_setting("sandbox_mixed", "", user["username"])
    home = _box_home(user["username"], create=False)
    handler._json(200, {"sandbox": _box_owner_setting("sandbox"), "sandbox_net": _box_owner_setting("sandbox_net"), "problem": _box_problem(),
                        "net_problem": None if _box_python() else "Python is not below /usr, so there is no internet in the sandbox.",
                        "used": _box_used(home) if home.exists() else 0, "limit": _BOX_QUOTA})
