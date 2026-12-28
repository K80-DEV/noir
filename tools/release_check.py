#!/usr/bin/env python3
"""Checks a release of the server and prints a receipt as JSON. It changes nothing.

    python3 tools/release_check.py updates/manifest.json updates/<version>/cairn.py [--before OLD-MANIFEST]

Run it after signing and before publishing. It ends with 1 if one check fails.
"""
import argparse
import base64
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def constant(name):
    for part in ("base.py", "updates.py"):
        found = re.search(r'(?m)^%s = "([^"]+)"' % name, (ROOT / "server" / part).read_text(encoding="utf-8"))
        if found:
            return found[1]
    raise SystemExit("%s is not in the source" % name)


def signed(manifest, key):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    body = json.dumps({k: v for k, v in manifest.items() if k != "sig"}, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    try:
        Ed25519PublicKey.from_public_bytes(key).verify(base64.b64decode(manifest.get("sig") or ""), body.encode())
        return True
    except (InvalidSignature, ValueError):
        return False


def from_source():
    """The bytes that this source gives. The same source always gives the same file."""
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder, "packed.py")
        subprocess.run([sys.executable, str(ROOT / "noir.py"), "--pack-release", str(out)], check=True, capture_output=True, timeout=120,
                       env=dict(os.environ, NOIR_HOME=str(Path(folder, "home")), NOIR_REGISTRY=str(Path(folder, "users.db"))))
        return out.read_bytes()


def receipt(manifest, code, before=None, source=None):
    key = base64.b64decode(constant("_F20_PIN_B64"))
    entry = next((f for f in manifest.get("files", []) if f.get("path") == "cairn.py"), {})
    sha = hashlib.sha256(code).hexdigest()
    inside = re.search(rb'(?m)^VERSION = "([^"]+)"', code)
    checks = {
        "signature": signed(manifest, key),
        "sha256": entry.get("sha256") == sha,
        "bytes": entry.get("bytes") == len(code),
        "version": bool(inside) and inside[1].decode() == manifest.get("version") == constant("VERSION"),
        "same_as_source": (from_source() if source is None else source) == code,
        "connectors_inside": re.search(rb'(?m)^_CX_BUNDLE = "[^"]{1000,}"', code) is not None,
    }
    if before is not None:
        checks["nonce_is_higher"] = manifest.get("nonce", 0) > before.get("nonce", 0)
    return {"ok": all(checks.values()), "product": "noir-server", "version": manifest.get("version"), "nonce": manifest.get("nonce"),
            "security": bool(manifest.get("security")), "sha256": sha, "bytes": len(code), "key_fp": hashlib.sha256(key).hexdigest(),
            "manifest_sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest(), "checks": checks,
            "checked_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("manifest")
    args.add_argument("code")
    args.add_argument("--before", help="the manifest that is published now; the new nonce has to be higher")
    got = args.parse_args()
    read = lambda name: json.loads(Path(name).read_text(encoding="utf-8"))
    out = receipt(read(got.manifest), Path(got.code).read_bytes(), read(got.before) if got.before else None)
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
