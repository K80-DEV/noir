"""Copies of files in the user's own Nextcloud: sign-in, sending in parts, listing and deleting."""
import base64, hashlib, json, os, time
import urllib.parse as up
import xml.etree.ElementTree as et

net = None  # net.py next to this file; whoever loads this one sets it

PART = 16 * 1024 * 1024      # proxies in front of a Nextcloud often refuse more than 100 MB at once
PARTS = 9000                 # Nextcloud takes up to 10000
MOVE_WAIT = 1800             # putting a large file together takes a while
AGENT = "NOIR backups"       # the name of the app password in Nextcloud


class AwayError(Exception):
    """For people; holds no password."""


def address(typed):
    """The address of the Nextcloud, also if somebody copied it from the address bar of the browser."""
    text = net.address(str(typed or "").strip().split("?")[0].split("#")[0])
    p = up.urlsplit(text)
    path = p.path + "/"
    for end in ("/index.php/", "/apps/", "/login/", "/remote.php/", "/settings/", "/f/", "/s/"):
        path = path.split(end)[0] + "/"
    return p.scheme + "://" + p.netloc + path.rstrip("/")


def folder(typed):
    parts = [x.strip() for x in str(typed or "").strip().strip("/").split("/")]
    if not all(parts) or any(x in (".", "..") or len(x) > 100 or set(x) & set('\\<>:"|?*') or not x.isprintable() for x in parts) or len(parts) > 8:
        raise AwayError("the folder must be a name such as NOIR or Backups/NOIR")
    return "/".join(parts)


def _call(method, url, headers=None, body=None, trusted="", pin="", **limits):
    try:
        return net.request(method, url, {"User-Agent": AGENT, **(headers or {})}, body, trusted=trusted, pin=pin, **limits)
    except net.NetError as e:
        raise AwayError(str(e))


def _json(data):
    try:
        found = json.loads(data)
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------- sign-in ----
def sign_in(base, trusted="", pin=""):
    """(page for the browser, token). Nextcloud makes an app password when the user agrees on that page."""
    status, _, data = _call("POST", base + "/index.php/login/v2", {}, b"", trusted, pin)
    found = _json(data)
    page, token = found.get("login"), (found.get("poll") or {}).get("token") if isinstance(found.get("poll"), dict) else None
    if status != 200 or not isinstance(page, str) or not page.startswith(("https://", "http://")) or not isinstance(token, str):
        raise AwayError("there is no Nextcloud at this address" + (" (HTTP %d)" % status if status != 200 else ""))
    return page, token


def signed_in(base, token, trusted="", pin=""):
    """(login name, app password), or None while the user has not agreed yet. It is handed out only once."""
    # The answer names an address to ask. The one that the user typed is used, so nothing can lead elsewhere.
    status, _, data = _call("POST", base + "/index.php/login/v2/poll", {"Content-Type": "application/x-www-form-urlencoded"},
                            up.urlencode({"token": token}).encode(), trusted, pin)
    found = _json(data)
    if status == 200 and isinstance(found.get("loginName"), str) and isinstance(found.get("appPassword"), str):
        return found["loginName"], found["appPassword"]
    if status == 404:
        return None
    raise AwayError("the sign-in did not work (HTTP %d)" % status)


# ---------------------------------------------------------------- files ----
class Cloud:
    def __init__(self, base, login, password, uid="", trusted="", pin=""):
        self.base, self.trusted, self.pin, self.uid = base, trusted, pin, uid
        self.auth = "Basic " + base64.b64encode(("%s:%s" % (login, password)).encode()).decode()

    def _ask(self, method, path, headers=None, body=None, fine=(200, 201, 204, 207), **limits):
        status, heads, data = _call(method, self.base + path, {"Authorization": self.auth, **(headers or {})}, body,
                                    self.trusted, self.pin, **limits)
        if status in fine:
            return status, data
        why = {401: "Nextcloud does not accept this login. Connect it again",
               403: "Nextcloud does not allow this", 404: "Nextcloud did not find the folder",
               413: "a server in front of Nextcloud refuses files of this size",
               423: "the file is locked in Nextcloud", 429: "Nextcloud asks to wait after too many requests",
               503: "Nextcloud is in maintenance mode or overloaded",
               507: "there is not enough space in Nextcloud"}.get(status, "Nextcloud answered with HTTP %d" % status)
        problem = AwayError(why)
        problem.status = status
        raise problem

    def who(self):
        """The user's ID, which is part of all paths and can differ from the name for the login."""
        _, data = self._ask("GET", "/ocs/v2.php/cloud/user?format=json", {"OCS-APIRequest": "true"}, fine=(200,))
        found = _json(data).get("ocs")
        found = found.get("data") if isinstance(found, dict) else None
        if not isinstance(found, dict) or not isinstance(found.get("id"), str) or not found["id"]:
            raise AwayError("this is not a Nextcloud that NOIR understands")
        self.uid = found["id"]
        return self.uid

    def forget(self):
        """Deletes the app password in Nextcloud."""
        self._ask("DELETE", "/ocs/v2.php/core/apppassword", {"OCS-APIRequest": "true"})

    def _files(self, *parts):
        return "/remote.php/dav/files/" + "/".join(up.quote(x, safe="") for x in (self.uid,) + parts)

    def _look(self, path, depth):
        """[(name, size or None for a folder, free space)]"""
        ask = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:"><d:prop><d:getcontentlength/><d:resourcetype/>'
               b"<d:quota-available-bytes/></d:prop></d:propfind>")
        _, data = self._ask("PROPFIND", path, {"Depth": str(depth), "Content-Type": "application/xml"}, ask, fine=(207,), wait=120)
        try:
            tree = et.fromstring(data)
        except et.ParseError:
            raise AwayError("the answer of Nextcloud cannot be read")
        found = []
        for item in tree.iter("{DAV:}response"):
            name = up.unquote((item.findtext("{DAV:}href") or "").rstrip("/").rsplit("/", 1)[-1])
            size = free = None
            for props in item.iter("{DAV:}prop"):
                text = props.findtext("{DAV:}getcontentlength")
                size = int(text) if text and text.isdigit() else size
                text = props.findtext("{DAV:}quota-available-bytes")
                free = int(float(text)) if text and text.lstrip("-").replace(".", "", 1).isdigit() else free
            found.append((name, size, free))
        return found

    def make(self, where):
        """The folder with everything above it. Returns the free space, or None if Nextcloud does not say."""
        parts = where.split("/")
        for n in range(1, len(parts) + 1):
            self._ask("MKCOL", self._files(*parts[:n]), fine=(201, 405))   # 405: it is there
        free = self._look(self._files(*parts), 0)[0][2]
        return free if free is not None and free >= 0 else None

    def files(self, where):
        """{name: size}"""
        return {name: size for name, size, _ in self._look(self._files(*where.split("/")), 1) if size is not None}

    def delete(self, where, name):
        self._ask("DELETE", self._files(*where.split("/"), name), fine=(204, 404), wait=120)

    def send(self, source, where, name, told=lambda sent, size: None):
        """Sends the open file. When it broke off, the next call goes on with the parts that are missing."""
        size = os.fstat(source.fileno()).st_size
        free = self.make(where)
        there = self.files(where)
        if there.get(name) == size:
            return size
        target = self._files(*where.split("/"), name)
        if size <= PART:
            source.seek(0)
            self._ask("PUT", target, {"Content-Type": "application/octet-stream"}, source.read(), total=900, wait=300)
        else:
            self._parts(source, size, free, target, name, told)
        if self.files(where).get(name) != size:
            raise AwayError("the copy in Nextcloud does not have the right size")
        told(size, size)
        return size

    def _parts(self, source, size, free, target, name, told):
        part = max(PART, -(-size // PARTS))
        # The same file always gets the same place, so nothing has to be remembered here.
        place = "/remote.php/dav/uploads/%s/noir-%s" % (
            up.quote(self.uid, safe=""), hashlib.sha256(("%s %d" % (name, size)).encode()).hexdigest()[:32])
        heads = {"Destination": self.base + target, "OC-Total-Length": str(size)}
        there = {}
        if self._ask("MKCOL", place, heads, fine=(201, 405))[0] == 405:
            there = {n: s for n, s, _ in self._look(place, 1) if s is not None}
        sent = sum(there.values())
        if free is not None and free + sent < size:
            raise AwayError("Nextcloud has %d MB free, and the backup needs %d MB" % (free // 1048576, size // 1048576 + 1))
        sent = 0
        for n, start in enumerate(range(0, size, part), 1):
            length = min(part, size - start)
            if there.get("%05d" % n) != length:
                source.seek(start)
                piece = source.read(length)
                if len(piece) != length:
                    raise AwayError("the backup changed while it was sent")
                self._ask("PUT", place + "/%05d" % n, {**heads, "Content-Type": "application/octet-stream"}, piece, total=1800, wait=300)
            sent += length
            told(sent, size)
        try:
            self._ask("MOVE", place + "/.file", heads, wait=MOVE_WAIT, total=MOVE_WAIT)
        except AwayError as e:
            # A proxy may stop waiting while Nextcloud still puts the file together.
            if getattr(e, "status", 504) not in (502, 504, 524):
                raise
            where, until = target.rsplit("/", 1)[0], time.monotonic() + MOVE_WAIT
            while dict((n, s) for n, s, _ in self._look(where, 1)).get(name) != size:
                if time.monotonic() > until:
                    raise e
                time.sleep(10)
