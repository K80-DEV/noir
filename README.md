# NOIR — Network of Ongoing Intelligence and Recall

Your own AI at home: private, for one person or the whole family, with your own model keys or
your own models. NOIR is written in Python without a framework, runs on one machine, and has a
matching [app for Android](https://github.com/K80-DEV/NOIR-Mobile).

> **Status: beta.** NOIR is made for your home network and a VPN. The code is tested and
> reviewed before each release (see [SECURITY.md](SECURITY.md)), but nobody outside the project
> has audited it yet. If you open it to the internet, first do what [INSTALL.md](INSTALL.md), part 6, says.
> The AI can use real tools on your machine. NOIR asks before risky ones, and the setup explains the risks.
>
> **No telemetry.** NOIR goes online to look for updates (security updates are on from the
> start; nothing about you is sent) and for what you set up or ask for: your model, web
> search, connections and pictures.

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
- **Setup in the browser**, with a plain explanation of what an AI with tools can do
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
- **Imports** from Agora, Kai, Kate (Alexandria), ChatGPT and Claude
- **Signing in** with a passkey or a second step
- **Group chats** with other people and their AIs, encrypted between the servers and phones
- **Profiles**: tell your agent who you are, how you write and who matters to you, and choose how it signs what it sends for you, for everything or for one address, app or person
- **Phone assistant chats** in a list of their own, so that they do not fill yours
- **Many connections**: mail, calendars, files, Home Assistant, OPNsense, GitHub, Vaultwarden and more
- **Web MCP**: connect Model Context Protocol servers over Streamable HTTP or
  SSE, per-user and per-tool access control
- **Usage and cache accounting** per model and per day, including prompt-cache
  marking where the provider reports it
- **Vault**: secrets sealed with scrypt+AES-256-GCM; optional external key
  server for the master key
- **Encrypted backup and restore** with your password: on a schedule to a
  folder you choose, or by hand; restoring works from the website and undoes itself when it fails
- **Signed updates**: NOIR tries the new version first, makes a backup, and goes back by itself
  when it does not start. Security updates are on by default,
  all other automatic updates are your choice
- No telemetry, no account with us, no cloud needed

## The app

[**NOIR for Android**](https://github.com/K80-DEV/NOIR-Mobile) (GPL-3.0, based on
[Agora](https://github.com/newo-ether/Agora) by Newo Ether) works alone or with this server: two-way sync,
tasks on either side, command approvals and push messages. It updates itself from the
releases of its own repository.

Thank you, Newo Ether, for Agora, which the app is built on, and thank you to the beta testers who
install every build and say exactly what breaks.

## Quick start (Linux)

```bash
sudo apt install python3 python3-cryptography tesseract-ocr ffmpeg
python3 noir.py           # listens on http://127.0.0.1:8470 (loopback)
# open http://localhost:8470 on that machine and follow the first-boot wizard
```

Open it for the first time on the machine itself, or over HTTPS. Over plain HTTP in your network
(such as `http://192.168.1.20:8470`) your password and the session can be read by others in that
network. [INSTALL.md](INSTALL.md) shows HTTPS with Caddy, the service for systemd, backups and updates.

`noir.py` in this repository needs the folders `server` and `connectors` next to it.
For a machine that should get a single file, make one with
`python3 noir.py --pack-release cairn.py`. Releases are such files.

NOIR needs Linux and Python 3.11 or newer.

## Updates

NOIR fetches updates from this repository and checks their signature against a key inside the code.
Security updates install by themselves; everything else waits for you, or for the time that you set.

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
licenses: [Parakeet](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3) by NVIDIA (CC BY 4.0),
[SenseVoiceSmall](https://huggingface.co/FunAudioLLM/SenseVoiceSmall) by FunAudioLLM / FunASR, Alibaba Group
([FunASR Model License 1.1](https://github.com/QwenAudio/SenseVoice/blob/main/MODEL_LICENSE.md)),
[Qwen3-ASR](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) by Alibaba (Apache-2.0), Whisper by OpenAI (MIT),
pyannote segmentation 3.0 (MIT, © CNRS), CAM++ from 3D-Speaker (Apache-2.0) and GTCRN by
Rong Xiaobin (MIT).

Some icons are from [Feather](https://github.com/feathericons/feather) (MIT, © Cole Bemis). The library
[cryptography](https://github.com/pyca/cryptography) (Apache-2.0 or BSD-3-Clause) is installed separately.

You choose the AI models. Their licenses apply to you.

## Built with AI

NOIR was designed by **K80.DEV** and written with much help from AI, including Mara, the AI that
lives in NOIR.

## Disclaimer

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. You decide
to run an AI with tools on your machine; the setup explains what that means.
