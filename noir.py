#!/usr/bin/env python3
"""
NOIR — Network of Ongoing Intelligence and Recall, the server.

Full web GUI + agent loop + tools + streaming chat.
Python 3.11 or later. Its only dependency is python3-cryptography. Boring on purpose.

Architecture:
  Browser or app → (optional: a proxy with TLS) → 127.0.0.1:8470 (this daemon) → the model provider you chose
  Tools run on this machine.

Endpoints:
  GET  /                    → Web UI (chat)
  GET  /settings            → Settings page
  GET  /health              → Health check
  GET  /api/conversations   → List conversations
  POST /api/chat            → Chat (SSE stream)
  GET  /api/conversations/{id}/messages → History
  GET  /api/settings        → Get settings
  POST /api/settings        → Update settings
  GET  /api/memory          → List memory files
  GET  /api/memory/{name}   → Read a memory file
  POST /api/memory          → Save or delete a memory file (of the signed-in account)
  GET  /api/conversations/{id}/export?fmt=md|json → Conversation export
  GET  /api/export/all         → The whole account as a .noir file
  POST /api/import             → Import .noir/.cairn/.agora / ChatGPT / Claude / Kai / Kate archive
  POST /api/upload              → Attachment upload (the file itself, or base64 JSON)
  POST /api/stop                → Kill switch: stop in-flight generation for a conversation
  GET  /api/attachments/{id}   → Attachment download / inline image
  POST /v1/chat/completions → OpenAI-compatible (for phone apps)
"""

import array
import ast
import base64
import collections
import concurrent.futures
import contextlib
import ipaddress
import random
import copy
import difflib
import io
import itertools
import json
import logging
import math
import operator
import os
import re
import select
import shutil
import signal
import sqlite3
import ssl
import stat
import subprocess
import sys
import tempfile
import threading
import time
import typing
import uuid
import urllib.request
import urllib.error
import urllib.parse
import wave
import hashlib
import hmac
import html as html_mod
import zipfile
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path
from threading import Event, Lock, Thread
from queue import Queue
from weakref import WeakSet
from html.parser import HTMLParser

def _web_text(text, **names):
    for name, value in names.items():
        text = text.replace("@@%s@@" % name, value)
    return text


# --- The parts ---
# NOIR consists of the files in the folder "server", in this order. All of them share one set of names, as if they were
# one file, so a part can use everything that stands in an earlier one, and inside a function also what comes later.
# The pages of the web app are in server/web. "@@NAME@@" in a page stands for that name.
# A release is still a single file: "--pack-release FILE" puts the parts, the pages and the connectors into it.
_PARTS = (
    "base",            # Paths, limits, defaults and the log
    "skill_parts",     # Long skills: their table of contents, and reading one section
    "identity",        # Who the agent is: prompts and skills
    "database",        # Settings, the database, and the page to sign in
    "shares",          # Shared agents: what a guest may do
    "shares_pages",    # Pages and API of the shares
    "users",           # People, passwords and sessions
    "compaction",      # Counting tokens, summing up, the notebook
    "persona",         # Instructions and memory of each person
    "vault",           # The vault for keys
    "key_seal",        # The keys of AI services, sealed in the settings
    "cloud_accounts",  # Signing in to Nextcloud, Google and Microsoft
    "cred_shell",      # Commands that use a secret
    "vaultwarden",     # Vaultwarden and Bitwarden
    "guards",          # Approvals, quotas, and what outside content may lead to
    "connections",     # The connections, see the folder connectors
    "media_files",     # Media tools and files the agent hands out
    "tasks",           # Scheduled tasks
    "tasks_tools",     # Tools for tasks and skills
    "loops",           # Loops and long tasks
    "backup",          # Backups: writing and reading
    "backup_auto",     # Automatic backups, Nextcloud, restore from the website
    "titles_logs",     # Titles of chats, and the log for the owner
    "help",            # The public help
    "setup",           # The first start
    "export",          # Export of chats
    "import_chats",    # Import: NOIR, Agora, ChatGPT, Claude
    "import_others",   # Import: Kai and Kate
    "tool_list",       # The tools as the model sees them
    "tools_memory",    # Memory and looking through old chats
    "tools_chats",     # Reading other chats
    "chat_kinds",      # The assistant's chats apart from the others
    "profiles",        # Who the user, the agent and the people around them are
    "sending",         # How messages are written and signed
    "mcp",             # MCP servers
    "tools_run",       # Running a tool
    "shell_jobs",      # Commands that go on in the background
    "providers",       # Model providers
    "net",             # Which addresses NOIR may talk to
    "usage",           # Models to choose from, cost and limits
    "anthropic",       # Anthropic
    "web_tools",       # Searching and reading the web
    "together",        # Lookups at the same time and in the background
    "agent",           # The agent loop
    "face_web",        # How the face of the agent looks on the pages, and its settings
    "pages",           # The pages of the web app, see the folder web
    "mobile",          # Sync with the app
    "mobile_keys",     # Keys and push messages for the app
    "phone_backups",   # Encrypted backups of the app
    "sandbox",         # A closed room for commands, shared with the app
    "handler_get",     # GET requests
    "handler_post",    # POST requests
    "handler_chat",    # Chat, uploads, files, import and export
    "handler",         # The web server
    "updates",         # Updates
    "updates_auto",    # Updates without a click
    "updates_all",     # All NOIR on this machine
    "go_on",           # Running work goes on after a restart
    "tls",             # Certificates
    "ha",              # Two servers: messages and the log of changes
    "ha_merge",        # Two servers: taking changes in and merging
    "ha_active",       # Two servers: who is active
    "ha_setup",        # Two servers: updates, connecting, settings
    "signin",          # Second step and passkeys
    "help_more",       # Help: firewall and more
    "groups",          # Group chats: encryption and the host
    "groups_seat",     # Group chats: the seat of a user
    "groups_web",      # Group chats: website and dynamic DNS
    "meetings",        # Meetings: storage, voices, names
    "meetings_run",    # Meetings: listening and writing
    "meetings_web",    # Meetings: worker, models and page
    "own_server",      # Test and reading ahead for a server of one's own
    "translator",      # Speech and the live translator
)


def _part_file(*path):
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "server", *path)
    if not os.path.isfile(path):
        sys.exit("NOIR: %s is missing. This noir.py needs the folder \"server\" next to it. To get one file that "
                 "works alone, run: python3 noir.py --pack-release cairn.py" % path)
    return path


def _web(name, **names):
    with open(_part_file("web", name), encoding="utf-8", newline="") as page:
        return _web_text(page.read(), **names)


def _load_parts():
    from importlib.machinery import SourceFileLoader
    for name in _PARTS:
        # get_code keeps the compiled part, so the next start is faster.
        exec(SourceFileLoader("noir_server_" + name, _part_file(name + ".py")).get_code("noir_server_" + name), globals())


_load_parts()
# --- End of the parts ---


if __name__ == "__main__":
    try:
        main()
    except (Exception, SystemExit) as failure:
        _f20_failed_start(failure)
        _f22_failed_start()
        raise