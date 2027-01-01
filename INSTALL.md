# Installing NOIR

NOIR is made for your home network and a VPN. Section 6 says what to do before you open it to the internet.

## 1. Requirements
- Linux (x86_64 or Pi/aarch64), Python **3.11+**
- Packages: `sudo apt install python3 python3-cryptography tesseract-ocr ffmpeg`
- For the sandbox (off until you turn it on in Settings, Tools): `sudo apt install bubblewrap`
- Any OpenAI-compatible model endpoint + key (BYOK) — or Ollama on the same box

## 2. Download and verify
Take a release from its tag, because a tag does not change. The file is
`updates/<version>/cairn.py`, and it needs nothing else next to it: the pages and the
connectors are inside.
```bash
V=0.9.4.8.4
curl -fLO https://raw.githubusercontent.com/K80-DEV/noir/refs/tags/v$V/updates/$V/cairn.py
curl -fL https://raw.githubusercontent.com/K80-DEV/noir/refs/tags/v$V/updates/manifest.json
sha256sum cairn.py        # has to be the sha256 in the manifest
```
You can also build this file yourself from the source. The same source always gives the
same bytes: `python3 noir.py --pack-release cairn.py`.

Updates are signed with an Ed25519 key, and NOIR contains the public part. Its fingerprint
(SHA-256 of the 32 bytes of the key) is
`d7ea6e53800fe2475edee2e7604689b116a3f0908bbca9ddf80d76069ef91d8a`. The owner can see at
`/api/update/status` (`key_fp`) which key the server really uses.

## 3. First boot
```bash
mkdir -p ~/noir
export NOIR_HOME="$HOME/noir/mh"          # state tree (defaults below need root)
export NOIR_REGISTRY="$HOME/noir/reg.db"  # account registry
python3 cairn.py             # listens on 127.0.0.1:8470, only this machine
```
> The default locations (everything under `/var/lib/cairn`) assume a
> system-service install. Running as a regular user without those two exports
> fails on first boot while creating them — point both at writable paths, or
> run as root (or use the systemd unit in §5, which sets them).

See whether it runs:
```bash
curl -sf http://127.0.0.1:8470/health
```

Open **http://localhost:8470 on the machine itself** (or behind any TLS you
control — see README about the Secure-cookie rule) and follow the wizard:
you will be asked to read and accept what an AI with local tools can do,
create the owner account, connect a model, and decide where your vault key
lives (§4 — you can defer, but read it first).

> **Setup token.** Only who has the one-time token can create the owner account, so nobody
> else on your network can take the new server. NOIR prints a link with it at its first start
> (`/setup?t=<token>`, in the console or the journal), and keeps it in `state/setup-token`.

State lives under `$NOIR_HOME/state/` (default `/var/lib/cairn/state/`); the
account registry is `$NOIR_REGISTRY` (default `/var/lib/cairn/users.db`). Back it
all up any time from Settings → Backup (password-encrypted, everything included).
If you copy the database files yourself, stop NOIR first, or use
`sqlite3 conversations.db ".backup copy.db"`: while NOIR runs, the newest changes are in a
second file that ends with `-wal`.

**Automatic backups** are on the same page (owner only): every day or week, to a
folder you choose, keeping as many as you want. Use a folder on another drive or a
mounted network share; the service user must be able to write there (with
`ProtectSystem=` in the unit, add the folder to `ReadWritePaths=`). When that drive
is not mounted, NOIR reports it instead of filling the local disk. NOIR keeps a key
made from the backup password in `state/backup-auto.json`, not the password itself.

**Copies in Nextcloud** are on that page too. NOIR sends each automatic backup to a
folder in your Nextcloud, in parts of 16 MB, and goes on after an interruption. Best
is a Nextcloud user only for NOIR. Its app password is in the vault, so copies wait
while the vault is locked. To restore elsewhere, download the file in Nextcloud and
use Restore, or `--import-backup`. You need the backup password.

**Restore** is on that page too. NOIR checks the backup, replaces itself with a
process that only restores, and starts again under the same process ID, so systemd
does not notice. If the restore breaks off (also by a power cut) or NOIR does not
start with the restored data, the data from before comes back. That data stays in
`state/pre-import-<time>/` (the newest three are kept). When NOIR does not run at
all: `python3 cairn.py --import-backup <file>` with the service stopped.

Very old backups (version 1) have no signature, so NOIR does not restore them. Restore such a
backup on the version that made it and export it again. If you accept the risk,
`--allow-legacy-v1` beside `--import-backup` skips this check.

## 4. The vault key
The passwords that your agent may use, and the sign-ins of connections, are
encrypted with one key of 4096 bytes. The setup asks where it should live; the page `vault-key`, only for the
owner, asks the same later. You can also leave it for later: everything else
works, only passwords cannot be saved.

NOIR uses the first good key it finds, and reads it again every time:

| Order | Place | Good to know |
|---|---|---|
| 1 | The path in the variable `VAULT_KEY_PATH` | If it is set, NOIR looks nowhere else. |
| 2 | The path that you chose on the page `vault-key` | It is remembered in `vault-key-path.conf` next to your data. |
| 3 | `/run/cairn-vault.key` | `/run` is emptied at every restart, so you have to bring the key back each time. |
| 4 | `vault.key` next to your data | Helps if a backup or the database is stolen, but not against somebody who controls the machine. |

**USB stick:** while it is plugged in, the vault is open. Without it, saved
passwords cannot be used. If you lose the stick, they are gone, so keep a copy
on a second stick somewhere else.

**A key file of your own:**
```bash
head -c 4096 /dev/urandom > /run/cairn-vault.key
chmod 600 /run/cairn-vault.key
```
Then enter the path on the page `vault-key`.

**Keys of AI and search services** can be encrypted with the same key. If the key is `vault.key` next to your data,
NOIR does that by itself. With a key in another place it asks nothing and leaves them open, because after a
restart without the key no model would answer: turn it on yourself on the page `vault-key`. Before you go back
to a NOIR older than 0.8.8, run `python3 cairn.py --open-keys`, because older versions cannot read these keys.

NOIR never shows or logs the key,
and never replaces one that works. More is in the help under **The vault key**.

## 5. Running as a service (systemd)
Proven shape (Debian 13; runs as an unprivileged user, loopback bind):
```ini
[Unit]
Description=NOIR daemon
After=network.target

[Service]
User=cairn
WorkingDirectory=/var/lib/cairn
Environment=NOIR_HOME=/var/lib/cairn
Environment=NOIR_REGISTRY=/var/lib/cairn/users.db
ExecStart=/usr/bin/python3 /opt/cairn/cairn.py
Restart=on-failure

[Install]
WantedBy=multi-user.target
```
Adjust `User=`, paths, and the `ExecStart` filename to your box. If the vault
key lives at `/run/cairn-vault.key`, either stage it where this user can read
it or add a `RuntimeDirectory`/`ExecStartPre` of your own — the daemon never
creates key material for you.

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now cairn.service
curl -sf http://127.0.0.1:8470/health
journalctl -u cairn -e      # boot line prints version + build sha
```

## 6. HTTPS with Caddy
The daemon binds loopback only and stays there. Everything public goes through
a reverse proxy that terminates TLS. Two kinds of routes:

- **The start** — pages without a sign-in (`/login`, the setup, the files for
  installing NOIR as an app). At the root of the site, `/` redirects to `/login`, and the manifest/service-worker/icon/setup
  paths are proxied to the daemon directly.
- **The agents** — `/<name>/` reaches one agent. Add this only for agents that
  exist.

```caddyfile
noir.example.org {
    # start
    redir / /login 301
    handle /login*      { reverse_proxy 127.0.0.1:8470 }
    handle /signup*     { reverse_proxy 127.0.0.1:8470 }
    handle /api/login*  { reverse_proxy 127.0.0.1:8470 }
    handle /api/signup* { reverse_proxy 127.0.0.1:8470 }
    handle /manifest.webmanifest { reverse_proxy 127.0.0.1:8470 }
    handle /sw.js       { reverse_proxy 127.0.0.1:8470 }
    handle /static/color.png    { reverse_proxy 127.0.0.1:8470 }
    handle /setup       { reverse_proxy 127.0.0.1:8470 }
    handle /api/setup/* { reverse_proxy 127.0.0.1:8470 }

    # one agent (repeat for each)
    handle /youragent/* {
        uri strip_prefix /youragent
        reverse_proxy 127.0.0.1:8470 {
            header_up X-Cairn-Slug youragent
        }
    }
}
```
After the first boot, take the two `/setup` lines out again. If nobody is to ask for an account, take out
`/signup*` and `/api/signup*` as well.

### If it can be reached from the internet

A VPN is the better way: nobody else can then even see the server. If you open it anyway:

1. Forward only 443 to Caddy. Never 8470, and never the port between two servers (section 7b).
2. Keep Caddy on the same machine. NOIR believes `X-Forwarded-For` only from there. With a proxy elsewhere, all
   visitors look like one to the limits for passwords, and an attacker can slow everybody down.
3. Give every account a passkey or a second step (section 8b) first.
4. Settings, People, Invites: "Who may ask for an account" on "Only with an invite code" or "Nobody".
5. Add HSTS to the site, once the certificate works: `header Strict-Transport-Security "max-age=31536000"`.
6. Leave security updates on.

This works with Caddy 2.11.4 and with the older 2.6.2 of Debian.

> **Debian apt trap:** `apt install caddy` immediately starts a default-site
> Caddy on :80 (admin API on). Editing `/etc/caddy/Caddyfile` and running
> `systemctl enable --now caddy` does **not** pick your config up — it silently
> keeps serving the old one. The edit cycle is:
> `caddy validate --config /etc/caddy/Caddyfile` → `sudo systemctl restart caddy`
> (restart, not reload) → open the page.

## 7. The updater (if you're here to do that)
The updater only pulls. **Security updates are on from the start**: NOIR looks
every six hours and installs the latest one by itself. Normal updates are off
until you allow them, by hand as below or automatically after a waiting time.
1. Finish the wizard, sign in as the owner.
2. Settings → Updates → allow normal updates.
3. **Check** → the channel's current release should appear, with its notes.
   **Download** → it stages and verifies sha256 + signature. **Install** → the
   daemon takes a pre-update snapshot, gold-boot-smoke-tests the staged file
   in a scratch environment, swaps, and restarts itself.
4. The page shows the new version when it is back.

If the new version does not start or does not answer, the old one comes back by
itself. If the old one cannot start with the changed databases either, the copies
from just before the update come back, too. All of it is kept in
`backups/pre-update-<stamp>/`. It refuses to apply
downgrades unless overridden from the CLI (`--update-install --force`).

### Several NOIR on one machine
The one that is updated first asks the others, one after the other. Each checks
the signature, makes its own snapshot and comes back by itself on a failure. If
they share one code file and the new version fails for one, all of them go back.
They find each other in `~/.local/state/noir` of the user they run as. With
different users, or a home folder they cannot write (`ProtectHome=` and similar),
set `Environment=NOIR_SIBLINGS=/some/folder` in every unit, a folder that all of
them can write. Settings → Updates lists who was found. A NOIR whose data is below
the folder for temporary files (as in the tests) stays out of it, unless
`NOIR_SIBLINGS` is set.

### Publishing a release

The source is in parts (see `server/README.md`), but an update brings one file. So
the parts, the pages and the connectors are put into it:

```
NOIR_HOME=$(mktemp -d) python3 noir.py --pack-release updates/<version>/cairn.py
```

**Never publish or install `noir.py` from the source by itself.** It is only the
beginning, needs the folder `server` next to it, and says so when it is missing.

The command prints the size and the sha256 for the manifest. The same source always
gives the same file, so anyone can check a release against the source. Sign the manifest as before
and publish it as `updates/manifest.json`. For a **security update**, put
`"security": true` into the manifest before signing, and publish the same signed
file as `updates/security.json`, too. That file always holds the latest security
update and stays there when normal versions follow. To withdraw a version that
servers may still be waiting for, delete its file, or publish a newer version
whose `min_allowed_version` is higher.

## 7b. Two servers (high availability)
Settings → High availability connects a second server. In NOIR, the page
Help → Two servers explains all choices. In short:

1. Same version on both. Stage the same vault key on both, by hand.
2. TCP 8471 between the two servers, never from the internet
   (`NOIR_HA_PORT` and `NOIR_HA_HOST` change the port and the address it
   listens on; the default is every address of the machine).
3. First server: make a code. Second server: enter it, or with NOIR stopped
   `python3 cairn.py --ha-join CODE 192.168.1.2 192.168.1.3`.
4. The witness on a third device: `witness/README.md`.
5. One address for both: a proxy that asks `/health/active`, a shared address
   (`AmbientCapabilities=CAP_NET_ADMIN` in the service), or your own program.

The state of the pair is in `state/ha.json`. It holds the key of the pair, so
treat it like a password. `--ha-status` and `--ha-forget` work with NOIR stopped.

**For whoever changes the code:** new columns and tables are copied without any
work. If you rename or remove one, or change what a value means, raise `HA_DATA`
and add the translation to `_HA_UP`. `tests/test_ha_rules.py` fails until you do.

## 8. Very old versions
Versions before 0.7b cannot update to this one by themselves, because names of files and
settings changed. The way is described in part 8 of
[INSTALL.md of version 0.8.7.7](https://github.com/K80-DEV/noir/blob/v0.8.7.7/INSTALL.md).

## 8b. Signing in with a second step
Settings → Passwords & approvals → **Signing in**: codes from an authenticator
app, ten recovery codes, and passkeys. Passkeys need https with a certificate the
browser trusts, and a host name (one passkey per name); behind a proxy, the
proxy has to pass on the name (`Host` or `X-Forwarded-Host`; Caddy does).
Locked out? The owner removes another person's second step under People. For the
owner: `python3 cairn.py --reset-second-step NAME`, as the user that runs NOIR and
with the same environment. The secret for the codes is in `users.db`, readable for
whoever can read that file.

## 8c. Group chats
Group chats need the Python package `cryptography` 48 or newer, because older ones
have no ML-KEM (post-quantum encryption). Debian 13 and Ubuntu 24.04 bring an older
one. Leave that in place and put a newer one next to it, only for NOIR:

```
sudo apt install python3-pip
sudo python3 -m pip install --target /opt/noir-python "cryptography>=48"
```

and in the service (`sudo systemctl edit cairn`):

```
[Service]
Environment=PYTHONPATH=/opt/noir-python
```

Then restart NOIR. Nothing else of NOIR needs this. apt does not update that folder;
run the pip line again with `--upgrade` from time to time. Without the newer package
everything works except hosting and joining group chats.

A group gets a port of its own, chosen by chance (Group chats → Port and addresses).
It listens on every address, only while a group is open. A firewall on the server has
to let it in, for example `sudo ufw allow PORT/tcp`. The port does not go through
Caddy: it has its own certificate, which is checked against the invite. The messages
and the keys of the members are in the database of the server that hosts the group.

## 8d. Logins from Vaultwarden or Bitwarden
Only needed if your agent should use logins from there (Settings → Passwords & approvals →
**Vaultwarden**; the help page "Vaultwarden and Bitwarden" explains the rest). NOIR uses the
official Bitwarden command-line tool, which needs Node.js 22 or newer:

```
node --version
sudo npm install -g --ignore-scripts @bitwarden/cli
bw --version
```

Older Linux versions bring an older Node.js; nodejs.org has current ones. If `bw` is not in
the `PATH` of the service, name it there: `Environment=NOIR_BW=/full/path/to/bw`.

Update the tool from time to time, and always when Vaultwarden gets a new version:
`sudo npm install -g --ignore-scripts @bitwarden/cli@latest`.

## 9. Uninstalling
Stop the process or disable the unit. Your entire installation is the
`cairn.py` file plus the state directory (`$NOIR_HOME`). Delete both, or
keep the state directory and a future install can import it (Settings →
Backup → Import, or `python3 cairn.py --import-backup <file>`).