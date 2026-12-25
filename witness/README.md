# The witness

A tiny program for a third device. It tells two NOIR servers which one is active, so that they do not both think the other one is gone.
It never sees chats, names or passwords. It needs about 1 MB of memory, no libraries, no correct clock and no internet.

It listens on UDP port 8472. Only your two servers need to reach it. Do not open it to the internet.

## 1. Get the program

    cc -O2 -o noir-witness noir_witness.c

On Windows add `-lws2_32`. For another device, for example a router, cross-compile it. `zig cc` can do that for most:

    zig cc -target x86_64-freebsd.14.0 -Os -s -o noir-witness noir_witness.c        OPNsense, pfSense
    zig cc -target aarch64-linux-musl  -Os -s -o noir-witness noir_witness.c        Raspberry Pi, many routers
    zig cc -target mipsel-linux-musleabi -Os -s -o noir-witness noir_witness.c      older OpenWrt routers

## 2. Give it the key

In NOIR: Settings, High availability, Settings, "Show its key". Put the 64 characters into a file that only root can read:

    umask 077; mkdir -p /usr/local/etc/noir-witness; cat > /usr/local/etc/noir-witness/key

Paste the key, press Enter, then Ctrl+D. Someone with this key could tell your servers who is active, but could not read anything.

## 3. Start it with the device

**OPNsense** (as root in a shell; it stays there across updates of OPNsense):

    cp noir-witness /usr/local/sbin/ && chmod 755 /usr/local/sbin/noir-witness
    cat > /usr/local/etc/rc.syshook.d/start/95-noir-witness <<'EOF'
    #!/bin/sh
    /usr/sbin/daemon -f -r -P /var/run/noir-witness.pid /usr/local/sbin/noir-witness -k /usr/local/etc/noir-witness/key -s /usr/local/etc/noir-witness/state -b 192.168.1.1
    EOF
    chmod 755 /usr/local/etc/rc.syshook.d/start/95-noir-witness
    /usr/local/etc/rc.syshook.d/start/95-noir-witness

Replace 192.168.1.1 by the LAN address of the firewall. If your LAN rules do not allow everything, allow UDP 8472 from the two servers to the firewall.

**Linux with systemd**, in `/etc/systemd/system/noir-witness.service`:

    [Service]
    ExecStart=/usr/local/sbin/noir-witness -k /usr/local/etc/noir-witness/key -s /var/lib/noir-witness/state
    StateDirectory=noir-witness
    Restart=always
    [Install]
    WantedBy=multi-user.target

**OpenWrt**: put the same command into `/etc/rc.local` before `exit 0`, with ` &` at the end.

**Windows**: a task in the Task Scheduler that starts it with the computer.

## 4. Tell NOIR

Settings, High availability: enter `ADDRESS:8472` as the witness. "The witness answers" must appear within seconds.

## Options

    -k FILE   the key (needed)
    -s FILE   remembers who was active across a restart
    -p PORT   default 8472
    -b ADDR   listen on this address only
    -t SEC    after how many silent seconds the other server may take over, default 10

After a start it waits that long before it lets a server take over, so that an active one can report first.
