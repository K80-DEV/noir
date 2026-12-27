# NOIR — Network of Ongoing Intelligence and Recall

Your own self-hosted AI home. A single-file Python daemon that gives you a
personal, private, multi-user chat assistant with your own model keys (BYOK),
memory, scheduled tasks, media generation, file sharing, and a warm goblin
keeping the lights on.

> ## ⚠️ STATUS: BETA
> This build is **beta**. It has been through nine documented security-audit
> rounds with regression tests, and many findings from those rounds are fixed —
> but review continues in places, so **do not expose an instance to the public
> internet yet**. Run it on your LAN (or behind a tunnel you control), pick
> strong passwords, and understand that the assistant's tools execute with real
> local privileges. Multi-factor authentication is integrated and lands in a
> future release.
>
> What this is not: it is not telemetry-free-by-hope — it ships with **zero
> telemetry**. Network egress happens only through the update check (security
> updates are **on by default**, every six hours, nothing about you is sent) and
> features *you* configure or invoke: the model API you set up, web search / fetch / connector /
> media actions you trigger yourself.

## What you get

- **Web chat UI** with streaming, attachments, per-chat model switching
- **BYOK**: any OpenAI-compatible endpoint (OpenAI, OpenRouter, Featherless,
  Ollama on your own box, …). The website never shows a saved key, and keys are never logged.
  The NOIR app can sync them with your account if you turn that on there and enter your password.
- **Limits that fit**: a context limit for each provider or model, and spending
  limits by day and month (off until you turn them on)
- **Two servers as one** (optional): a second server with a complete copy that
  can take over, a tiny witness for a third device, and updates one after the other
- **Multi-user with tiers** (owner/admin/user) and per-user memory isolation
- **First-boot setup wizard** with an honest, un-skippable explanation of
  what an AI with local tools can do — you accept it with eyes open or you
  don't run it
- **Scheduled tasks** (5-field cron, per-user timezones), with task runs that
  can execute on the server or be claimed and run by your phone
- **Meetings**: record one or add a recording, and NOIR writes down who said what, on
  this server (sherpa-onnx, whisper.cpp), with an online service or your own speech server
- **Translator**: two people talk in different languages, with the speech model, chat model
  and voice of your choice
- **Notebook for long chats**: what must last stays word for word when a chat is summed up,
  and the agent can look back at everything
- **Android sync**: two-way conversation sync with the NOIR for Android app —
  branches, attachments and full history, conflict resolution by asking, not
  guessing
- **Command approvals**: the server asks before running something on your
  machine; you approve or deny from the app or the web UI
- **Push messages** (UnifiedPush) so tasks and approvals reach your phone
- **File send/receive in chat**, OCR + audio transcription (tesseract /
  whisper.cpp), image generation (Cloudflare Workers AI / OpenAI-compatible),
  and whole-video-to-model or snapshot sending from the app
- **Imports**: Kai, ChatGPT and Claude export histories; encrypted backups
  (`.noirbackup`) that reuse unchanged data
- **Web MCP**: connect Model Context Protocol servers over Streamable HTTP or
  SSE, per-user and per-tool access control
- **Usage and cache accounting** per model and per day, including prompt-cache
  marking where the provider reports it
- **Vault**: secrets sealed with scrypt+AES-256-GCM; optional external key
  server for the master key
- **Full encrypted backup and restore** (your password, max reasonable KDF): on a schedule to a
  folder you choose, or by hand; restoring works from the website and undoes itself when it fails
- **Pull-updater**: signed manifest (Ed25519), stage-before-swap,
  gold-boot smoke test, automatic pre-update backup. Security updates are on by default,
  all other automatic updates are your choice
- No telemetry. No accounts. No cloud required. The only door is yours.

## Android client

[**NOIR for Android**](https://github.com/K80-DEV/NOIR-Mobile) (GPL-3.0,
K80-DEV, based on [Agora](https://github.com/newo-ether/Agora) by Newo Ether)
is the companion client for this server: sync, tasks on either side, command
approvals, push messages and usage transparency, detailed in its own README.
In-app updates come from that repository's published releases.

Thank you, Newo Ether, for the Agora foundation this client is built on — and
thank you to the beta testers who install every build and report exactly what
breaks. The names grow when their owners say so.

## Quick start (Linux)

```bash
sudo apt install python3 python3-cryptography tesseract-ocr ffmpeg
python3 noir.py           # listens on http://127.0.0.1:8470 (loopback)
# open http://localhost:8470 on that machine and follow the first-boot wizard
```

> **First boot: open it on the machine itself (`http://localhost:8470`) or
> over HTTPS.** The daemon marks session cookies `Secure` when it sees TLS —
> its own socket, or `X-Forwarded-Proto: https` from a front you control.
> Loaded over a plain-HTTP LAN address (e.g. `http://192.0.2.x:8470`) logins
> *do* stick, but the session cookie then crosses your network **in
> plaintext**; treat that as an explicit trusted-network choice, not a
> default. Either browse on the box itself, or put the daemon behind any
> TLS terminator you control (a Cloudflare Tunnel, or a two-line Caddy
> `tls internal`, both do it).

`noir.py` in this repository needs the folders `server` and `connectors` next to it.
For a machine that should get a single file, make one with
`python3 noir.py --pack-release cairn.py`. Releases are such files.

A `.deb` (with systemd unit + unprivileged service user) is the target
install path for 1.0; manual run above already works on any box with
Python 3.11+.

## Update channel

Updates are pulled (never pushed), verified against a pinned Ed25519 key,
and only applied when you click Install. Manifests and files live in this
repository's tree (raw.githubusercontent.com serves them with no redirects —
which our updater requires by design). The Android client updates itself from
its own published releases; the two update channels are independent.

## License

Copyright (c) 2026 K80.DEV

NOIR is licensed under the **GNU AGPL-3.0-or-later** (see `LICENSE`).

- Free to use, fork, and modify — including running it as a network service
  for others, as long as you keep the source open under the same license.
- Want to build a **closed-source** product on it? That requires a
  commercial license — see [`COMMERCIAL-LICENSE.md`](COMMERCIAL-LICENSE.md)
  or use the contact listed on [github.com/K80-DEV](https://github.com/K80-DEV).

The Android client carries its own license (GPL-3.0) in its own repository.

NOIR contains no speech models. If an admin chooses to, it downloads
[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) (Apache-2.0) and models with their own
licenses: Parakeet by NVIDIA, SenseVoice and Qwen3-ASR by Alibaba, Whisper by OpenAI (MIT),
pyannote segmentation 3.0 (MIT, © CNRS), CAM++ from 3D-Speaker (Apache-2.0) and GTCRN by
Rong Xiaobin (MIT).

## Built with AI assistance

NOIR was designed and built by **K80.DEV with substantial AI assistance**
(the daemon's own resident goblin, Mara, wrote much of this codebase and all
of its regression harnesses). The audit trails in the comments are real.

## Disclaimer

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. Running an autonomous
assistant with local tool access is YOUR operational decision — see the
risk acceptance screen in the first-boot wizard, and mean it.