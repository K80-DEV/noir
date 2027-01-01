# The pages of the web app, see the folder web. A part of NOIR: noir.py says how the parts belong together.

# ─── Web UI ──────────────────────────────────────────────────────────────────
WEB_UI_CHAT = _web("chat.html", _FACE_JS=_FACE_JS)
WEB_UI_CHAT = (WEB_UI_CHAT.replace("__UPLOAD_MAX__", str(UPLOAD_MAX_BYTES))
               .replace("__FULL_VIDEO_MAX__", str(FULL_VIDEO_MAX)))
def _cx_titles():
    try:
        return json.dumps({k: v["title"] for k, v in _cx()[0].services.items()}, ensure_ascii=False).replace("<", "\\u003c")
    except (RuntimeError, OSError, ValueError) as e:
        log.error("Connectors do not work: %s", e)
        return "{}"
WEB_UI_CHAT = WEB_UI_CHAT.replace("__CONNECTORS__", _cx_titles())
WEB_UI_CHAT = WEB_UI_CHAT.replace("\n<body>\n", "\n<body>\n" + NOIR_SPLASH, 1)

# ─── HTTP Handler ────────────────────────────────────────────────────────────
WEB_UI_LOCKBOX = _web("lockbox.html")

WEB_UI_SETTINGS = _web("settings.html", SELF_NAME=SELF_NAME, _FACE_JS=_FACE_JS)
