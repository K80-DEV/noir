# Installing NOIR (pre-release)

> Read the PRE-RELEASE banner in [README.md](README.md) first. LAN-only for now.

## 1. Requirements
- Linux (x86_64 or Pi/aarch64), Python **3.11+**
- Packages: `sudo apt install python3 python3-cryptography tesseract-ocr ffmpeg`
- Any OpenAI-compatible model endpoint + key (BYOK) — or Ollama on the same box

## 2. Download and verify
Grab a release from its **immutable tag** (recommended over the mutable
`main` branch: a tag never changes after it is pushed). Each release's file
lives at `updates/<version>/cairn.py` inside its tag, and its bytes are
attested by the signed manifest that shipped with it
(`updates/manifest.json` at that tag):
```bash
curl -fLO https://raw.githubusercontent.com/K80-DEV/noir/refs/tags/v0.8.7.8/updates/0.8.7.8/cairn.py
sha256sum cairn.py
# expected: 9f840a146f36d9b8932ae961dc5d58856ec436144769af710cd59c1ef49638e7  cairn.py (3181762 bytes)
```

Since 0.7q the published `cairn.py` is a PACKED file: the connectors folder rides inside it
(base64 in `_CX_BUNDLE`), so an updater swap brings the connectors too. A separate
`connectors/` folder next to the daemon still works as a fallback; neither is needed
alongside the other. Manual installers: place the packed file as the daemon file and
restart.


Since 0.7q the daemon also reads a `connectors/` folder from its own directory. Copy it
from the same tag next to the daemon file (for example
`git archive --remote` is not needed: download the folder's files, or clone the tag and
copy `connectors/`), then restart. Without the folder NOIR runs, but no connection works.

> 0.6x-era tags still ship `marahome.py` — that is the era spelling, not an
> error. Coming from one of those? You arrive through the ferry in §8.

> **Beta builds:** automatic updates do **not** cross the 0.6x → 0.7a rename
> by themselves — that crossing is one command; see §8. From 0.7a on
> the updater works as usual, also to 0.8.7.1 and later.

The manifest itself is Ed25519-signed; the daemon verifies signatures against
a key pinned inside the code, which catches a tampered manifest. The pin ships
inside the file you just downloaded, so to close the loop fully, confirm the
signing key fingerprint over a channel separate from this download.
The master signing key fingerprint is the lowercase hex sha256 of the raw
32-byte Ed25519 public key - the same formula the daemon itself computes:
`d7ea6e53800fe2475edee2e7604689b116a3f0908bbca9ddf80d76069ef91d8a` (the release key minted at the 0.7a key ceremony; builds v0.6y
and older verified the dev-era key `a8d666d4…` — if a 0.7a-or-newer build
quotes you that older fingerprint, the bytes are stale).

Every freshly-installed box initially verifies against the compiled bootstrap pin - the master fingerprint `a8d666d4…` - because a new box has not yet taken the one-time key bootstrap described in section 7. After that bootstrap (and on every box installed since the 0.7a ceremony) the fingerprint is the release key above.
Once installed, your own daemon republishes the fingerprint of the key it
actually uses at `/api/update/status` (`key_fp`, owner-only) - a second look
at the same fact from inside the box, independent of this repo.

## 3. First boot
```bash
mkdir -p ~/noir
export NOIR_HOME="$HOME/noir/mh"          # state tree (defaults below need root)
export NOIR_REGISTRY="$HOME/noir/reg.db"  # account registry
python3 noir.py             # listens on 127.0.0.1:8470 (loopback only)
```
> The default locations (everything under `/var/lib/cairn`) assume a
> system-service install. Running as a regular user without those two exports
> fails on first boot while creating them — point both at writable paths, or
> run as root (or use the systemd unit in §5, which sets them).

> **Legacy spelling:** the `MARA_*` environment names are gone. 0.7b kept
> only `MARA_HOME` / `MARA_REGISTRY` / `MARA_HOST` / `MARA_PORT` as
> one-release fallbacks; **0.7c removed those too.** `NOIR_*` is the only
> prefix (pre-0.8 releases shipped it as `CAIRN_*`; 0.8+ mirrors the old names
> automatically — if you are installing pinned v0.7e bytes, use the `CAIRN_*` names).
> spelling from here on — if you are still exporting `MARA_*`, switch now.

Prove it is alive before touching a browser:
```bash
curl -sf http://127.0.0.1:8470/health
```

Open **http://localhost:8470 on the machine itself** (or behind any TLS you
control — see README about the Secure-cookie rule) and follow the wizard:
you will be asked to read and accept what an AI with local tools can do,
create the owner account, connect a model, and decide where your vault key
lives (§4 — you can defer, but read it first).

> **Setup token (one time, one use):** claiming the owner account ALWAYS
> carries the token. A proxy cannot be told apart from an on-box browser at
> the HTTP layer (a plain `proxy_pass` even rewrites `Host` to the loopback
> upstream), so "looks local" never mints an owner. Before an owner exists
> the daemon prints a one-use setup token at first boot (`SETUP TOKEN (first
> boot, one use)` in the console/journal, also kept 0600 at
> `state/setup-token` — printed once, never repeated); open the `/setup?t=<token>`
> link it shows (the wizard carries the token into the claim for you). The
> wizard page itself may still open without a token when you are direct on
> the machine — that renders the form only; claiming still needs the token —
> so whoever is on your LAN cannot claim the box before you do.

State lives under `$NOIR_HOME/state/` (default `/var/lib/cairn/state/`); the
account registry is `$NOIR_REGISTRY` (default `/var/lib/cairn/users.db`). Back it
all up any time from Settings → Backup (password-encrypted, everything included).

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

Current builds export authenticated (v2) backup containers. Older v1 files
carry no integrity signature: current builds verify their structure but
refuse to restore them, because their provenance cannot be trusted. If you
hold a v1 backup, restore it on the version that created it and re-export a
v2 immediately; `--allow-legacy-v1` beside `--import-backup` is the deliberate
one-off escape hatch for emergencies that accept that risk.

## 4. The lockbox: where the vault key lives
Every secret the agent stores is sealed with one 4096-byte master key. The
**lockbox** is the owner-only page (`vault-key`) where you choose where that
key lives — offered as a wizard step on first boot, and reachable **forever**
afterwards. Skipping is legal: everything else keeps working, and only
vault-backed secrets return 503 with a pointer to that page.

The daemon walks this ladder on every use, first readable file wins, and
re-reads the key file **every time** (no cached copy — that is what makes a
pulled drive fail closed):

| Order | Location | What it means |
|---|---|---|
| 1 | `VAULT_KEY_PATH` env | When set, it IS the ladder: explicit means exact. No fallback — if that file is missing, the vault stays sealed rather than silently using another key. |
| 2 | Pointer file `vault-key-path.conf` beside your data | One line, one path, written when the lockbox page adopts a key. A path is not a secret; key bytes never live here and are never logged. |
| 3 | `/run/cairn-vault.key` | tmpfs: the key dies at reboot. The vault returns **sealed until restaged** — fine on a box you sit in front of, annoying on a headless one. |
| 4 | `vault.key` beside the data (generated on-box) | Stops an escaped backup or a stolen database file; does NOT stop anyone who owns the box. A lock on the drawer, not a safe in the bank. |

**USB stick tier (wizard offers it):** a key on a stick is a house key left
in the door while the box runs. **Lose the stick, lose the secrets** — there
is no recovery path, by design. The wizard forces a **second-stick copy**
before it will finish; store the clone somewhere the death of the machine
cannot reach. Unplug mid-use and vault features **fail closed** until it
returns; reboot seals the same way until the stick (or pointer) is restaged.

**Bring your own key** (any path the daemon can read):
```bash
head -c 4096 /dev/urandom > /run/cairn-vault.key
chmod 600 /run/cairn-vault.key
```
Open the lockbox page and check that path — green means 4096 readable bytes.
The page records the path, never the bytes. **Key bytes are never logged,
returned, or echoed anywhere**, on any of these tiers; a generation step that
finds a live key refuses (409) rather than overwrite — rotation is a manual,
documented act, never an accident.

The built-in Help Center mirrors all of this under the topic **The Lockbox**.

## 5. Running as a service (systemd)
Proven shape (Debian 13; runs as an unprivileged user, loopback bind):
```ini
[Unit]
Description=NOIR daemon
After=network.target

[Service]
User=cairn
WorkingDirectory=/var/lib/cairn
Environment=NOIR_HOME=/var/lib/cairn          # pre-0.8: CAIRN_HOME (state paths unchanged)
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

## 6. Putting it behind a door you control (Caddy)
The daemon binds loopback only and stays there. Everything public goes through
a reverse proxy that terminates TLS. Two kinds of routes:

- **The front desk** — unauthenticated pages (`/login`, the first-boot wizard,
  PWA install plumbing). The front desk must be self-sufficient at the site
  root: `/` redirects to `/login`, and the manifest/service-worker/icon/setup
  paths are proxied to the daemon directly.
- **Agent doors** — `/<slug>/` reaches one agent. A door should only be
  opened for a slug that is an actual agent account: the daemon verifies the
  slug header against the registry and 404s ghosts, but do not write handles
  for residents that do not exist.

```caddyfile
noir.example.org {
    # front desk (apex)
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

    # one door, one real agent (repeat per agent)
    handle /testbed/* {
        uri strip_prefix /testbed
        reverse_proxy 127.0.0.1:8470 {
            header_up X-Cairn-Slug testbed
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

This shape is proven on Caddy 2.11.4 (upstream package) **and** on the ancient
2.6.2 that ships in the Debian apt repo — both work.

> **Debian apt trap:** `apt install caddy` immediately starts a default-site
> Caddy on :80 (admin API on). Editing `/etc/caddy/Caddyfile` and running
> `systemctl enable --now caddy` does **not** pick your config up — it silently
> keeps serving the old one. The edit cycle is:
> `caddy validate --config /etc/caddy/Caddyfile` → `sudo systemctl restart caddy`
> (restart, not reload) → probe your front desk.

## 7. The updater (if you're here to do that)
The updater only pulls. **Security updates are on from the start**: NOIR looks
every six hours and installs the latest one by itself. Normal updates are off
until you allow them, by hand as below or automatically after a waiting time.
1. Finish the wizard, sign in as the owner.
2. Settings → Updates → allow normal updates.
3. Set the manifest URL to
   `https://raw.githubusercontent.com/K80-DEV/noir/main/updates/manifest.json`
   (recent builds know this URL already; only older builds need it pasted once).
4. **Check** → the channel's current release should appear, with its notes.
   **Download** → it stages and verifies sha256 + signature. **Install** → the
   daemon takes a pre-update snapshot, gold-boot-smoke-tests the staged file
   in a scratch environment, swaps, and restarts itself.
5. Watch the console/journal: the boot line should read
   `noir daemon v<new-version> // BASALT // GHOSTLIGHT (sha <new-sha>)`.
   "Ghostlight" is the held build name for the whole Basalt (0.X) series through 1.0;
   each build differs only by its version letter and sha.
6. The next Check should say you are up to date.
If the new version does not start or does not answer, the old one comes back by
itself. If the old one cannot start with the changed databases either, the copies
from just before the update come back, too. All of it is kept in
`backups/pre-update-<stamp>/`. It refuses to apply
downgrades unless overridden from the CLI (`--update-install --force`).

> The updater never renames your running file. Updating *across* the 0.6x →
> 0.7a rename leaves you with new bytes under the old name until you run the
> ferry below — that is by design; the daemon does not rename the floor it is
> standing on.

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
   `python3 cairn.py --ha-join CODE 192.0.2.2 192.0.2.112`.
4. The witness on a third device: `witness/README.md`.
5. One address for both: a proxy that asks `/health/active`, a shared address
   (`AmbientCapabilities=CAP_NET_ADMIN` in the service), or your own program.

The state of the pair is in `state/ha.json`. It holds the key of the pair, so
treat it like a password. `--ha-status` and `--ha-forget` work with NOIR stopped.

**For whoever changes the code:** new columns and tables are copied without any
work. If you rename or remove one, or change what a value means, raise `HA_DATA`
and add the translation to `_HA_UP`. `tests/test_ha_rules.py` fails until you do.

## 7a. Brand-new box: the one-time key bootstrap
A box installed from the current release carries the **bootstrap master pin**
in its code (that compiled pin is the root of trust for the whole fleet). The
update *channel*, however, signs with the **release key** minted at the 0.7a
key ceremony. So a virgin box's first Check reports
`signature invalid for the pinned key` — expected, not a fault, and it does
not mean your download is tampered.
Close the loop once, per box, by applying the master-signed rotation manifest
through the shipped updater code itself. As the daemon user, from a terminal:
```
python3 - <<'EOF'
import importlib.util, json, sys, urllib.request
spec = importlib.util.spec_from_file_location("noir", "/path/to/noir.py")  # your live file
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
url = ("https://raw.githubusercontent.com/K80-DEV/noir/main"
       "/updates/bootstrap/manifest-rotation-nonce17.json")
err, summ = m._f20_check(force=True, murl=url)   # force skips ONLY the version gate
print("check:", err or summ)
if err: sys.exit(1)
assert summ["kind"] == "rotation" and summ["key_source"] == "pinned"
man = json.loads(urllib.request.urlopen(url).read().decode())
err2, res = m._f20_apply_rotation(man, summ)
print("apply:", err2 or res)
sys.exit(1 if err2 else 0)
EOF
```
Restart the service afterwards. `--update-check` (or Settings → System) now
verifies against the release key `d7ea6e53…`, and normal updates work from
the **next** release onward. Until a newer release exists, Check correctly
says the channel is not newer than you — that is the version gate doing its
job, not a key problem.
Guards, all proven before this document was published: the rotation manifest
carries no code (`files: []`); the signature and anti-replay gates survive
`--force`; replaying the rotation after it has been applied is refused; and
your previous pin is kept in `state/update-pin.json` history. Never hand-edit
that file — the rotation above is the only supported way the pin moves.

## 8. Crossing the river (0.6x → 0.7a)
The renamed era moved: the file (《marahome.py》 → 《cairn.py》 → 《noir.py》 at 0.8), the environment
spellings (`MARA_*` → `CAIRN_*`), the state roots (`/var/lib/mara` →
`/var/lib/cairn`, `/etc/mara` → `/etc/cairn`), and the door header
(`X-Mara-Slug` → `X-Cairn-Slug`). The door header and path ladders went in
0.7b; the last four `MARA_*` environment fallbacks went in **0.7c — the
rename era is closed.**

> **Upgrade contract, said plainly:** a 0.7a-or-older build cannot
> auto-update to 0.7c or newer — its update harness boots the staged file
> under `MARA_*` names that 0.7c+ no longer reads, so the smoke-boot fails
> closed and your live files stay untouched. Upgrade those installs manually
> with the download in §1, then run the migration below. Builds at 0.7b or
> newer auto-update normally.

`cairn-migrate.py` ships with the release (download from the release channel or use the copy in `updates/0.7a/`). Run it once, as root:
```bash
curl -fLO https://raw.githubusercontent.com/K80-DEV/noir/refs/tags/v0.7a/updates/0.7a/cairn-migrate.py
sudo python3 cairn-migrate.py --dry-run   # reads reality, writes nothing
sudo python3 cairn-migrate.py             # the real crossing
```
What the real run does, in order: takes its **own fresh backup first**
(`/root/cairn-migrate-backup-<ts>/`, mode 600, with SHA256SUMS) → stops the
service → moves the data directories whole (only if the targets are absent) →
installs `cairn.py` beside the old file (kept as `marahome.py.bak-old-name`) →
rewrites the systemd unit with the new spellings (**your `User=` line is never
touched**) → rewrites Caddy doors, but only lines matching the exact known
`X-Mara-Slug` shape, validated *before* the swap (a mismatch is left alone
with a loud manual TODO) → starts the service and proves boot line + `/health`.

- **Second run refuses** via the marker `/etc/cairn/migrate.done` — this is a
  one-time ferry, not a state.
- Registry rows, credentials, agent names and slugs, and vault keys are never
  modified: rehearsed crossings logged in with pre-migration credentials and
  decrypted a pre-migration secret on the far bank, byte-identical. A sealed
  key crosses sealed.
- Accepted one-time scars of the crossing: the theme choice resets once
  (`cairn-theme`), and everyone signs in one more time (session cookie
  renamed).
- Rollback: stop the service, restore the script's own backup set, restart.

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
`cairn.py` file plus the state directory (`$CAIRN_HOME`). Delete both, or
keep the state directory and a future install can import it (Settings →
Backup → Import, or `python3 cairn.py --import-backup <file>`).