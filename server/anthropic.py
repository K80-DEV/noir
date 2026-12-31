# Anthropic. A part of NOIR: noir.py says how the parts belong together.

# ── Anthropic native adapter (the only non-conformist) ──────────────────────

def _anthropic_parts(parts):
    """OpenAI multimodal content parts -> Anthropic content blocks.
    expand_attachment_parts builds OpenAI-shaped parts ({"type": "image_url",
    "image_url": {"url": "data:<mime>;base64,..."}}) and the adapter used to
    forward that list untouched. The Messages API has no "image_url" block
    type, so ONE image attachment anywhere in the uncompacted history made
    every later turn of that chat answer HTTP 400 on the Anthropic provider.
    text stays text; data: URLs become base64 image sources; http(s) URLs
    become url sources; blocks that are already Anthropic-shaped pass through."""
    out = []
    for p in parts:
        if isinstance(p, str):
            if p:
                out.append({"type": "text", "text": p})
            continue
        if not isinstance(p, dict):
            continue
        t = p.get("type")
        if t == "text":
            if p.get("text"):
                out.append({"type": "text", "text": str(p["text"])})
        elif t == "image_url":
            iu = p.get("image_url")
            url = str((iu.get("url") if isinstance(iu, dict) else iu) or "")
            if url.startswith("data:") and ";base64," in url:
                head, b64 = url[5:].split(";base64,", 1)
                out.append({"type": "image", "source": {
                    "type": "base64", "media_type": (head.split(";")[0] or "image/png"), "data": b64}})
            elif url.startswith(("https://", "http://")):
                out.append({"type": "image", "source": {"type": "url", "url": url}})
        else:
            out.append(p)
    return out or [{"type": "text", "text": "(no text)"}]


def _anthropic_body(payload):
    """OAI payload -> Anthropic /v1/messages body. system is split out, tool
    results become user tool_result blocks, assistant tool_calls become
    tool_use blocks. Anthropic requires max_tokens and a user-first message."""
    system, msgs = [], []
    for m in payload.get("messages", []):
        role, content = m.get("role"), m.get("content")
        if role == "system":
            system.append(content if isinstance(content, str) else str(content))
            continue
        if role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.get("tool_call_id", ""),
                     "content": content if isinstance(content, str) else str(content or "")}
            if msgs and msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], list):
                msgs[-1]["content"].append(block)
            else:
                msgs.append({"role": "user", "content": [block]})
            continue
        if role == "assistant" and m.get("tool_calls"):
            blocks = []
            if content:
                blocks.append({"type": "text", "text": content})
            for tc in m["tool_calls"]:
                try:
                    args = json.loads(tc.get("function", {}).get("arguments") or "{}")
                except Exception:
                    args = {}
                blocks.append({"type": "tool_use", "id": tc.get("id", ""),
                               "name": tc.get("function", {}).get("name", ""),
                               "input": args})
            msgs.append({"role": "assistant", "content": blocks})
            continue
        msgs.append({"role": "user" if role == "user" else "assistant",
                     "content": (content if isinstance(content, str)
                                 else _anthropic_parts(content) if isinstance(content, list)
                                 else str(content or ""))})
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    body = {"model": payload.get("model", ""), "messages": msgs,
            "stream": bool(payload.get("stream"))}
    # max_tokens omitted when unconfigured (provider default applies)
    # ONE exception: Anthropic's API contract REQUIRES max_tokens (there
    # is no provider default to defer to), so the house default stands in.
    # Forced by the wire, documented here; everything else stays optional.
    if payload.get("max_tokens") is not None:
        body["max_tokens"] = int(payload["max_tokens"])
    else:
        body["max_tokens"] = 16384
    if system:
        body["system"] = "\n\n".join(s for s in system if s)
    # Anthropic caches only what is marked: here everything up to the system prompt, and up to the newest
    # message. Only for chats. A single question would pay for storing and never read it back.
    if body["stream"]:
        mark = {"type": "ephemeral"}
        if body.get("system"):
            body["system"] = [{"type": "text", "text": body["system"], "cache_control": mark}]
        if msgs and msgs[-1]["content"]:
            blocks = msgs[-1]["content"]
            blocks = [{"type": "text", "text": blocks}] if isinstance(blocks, str) else list(blocks)
            if blocks[-1].get("type") != "text" or str(blocks[-1].get("text") or "").strip():
                blocks[-1] = dict(blocks[-1], cache_control=mark)
                msgs[-1] = dict(msgs[-1], content=blocks)
    if payload.get("temperature") is not None:
        body["temperature"] = payload["temperature"]
    if payload.get("top_p") is not None:
        body["top_p"] = float(payload["top_p"])
    # Custom params pass through best-effort (the owner call #4: the API
    # 400s what it does not know; the reset button is the recovery path).
    for k, v in (payload.get("extra_params") or {}).items():
        if k not in RESERVED_MODEL_KEYS:
            body[k] = v
    tools = []
    for t in payload.get("tools") or []:
        fn = t.get("function", {})
        tools.append({"name": fn.get("name"), "description": fn.get("description") or "",
                      "input_schema": fn.get("parameters") or {"type": "object", "properties": {}}})
    if tools:
        body["tools"] = tools
        if payload.get("tool_choice") == "auto":
            body["tool_choice"] = {"type": "auto"}
    return body


def _anthropic_end(reason, tools):
    """An answer that was cut off must not look finished, or nobody lets it go on."""
    return "length" if reason in ("max_tokens", "model_context_window_exceeded") else "tool_calls" if tools else "stop"


def _anthropic_to_oai(result):
    """Non-stream Anthropic response -> OAI response shape (the daemon's
    existing choices[0].message parsing works unchanged)."""
    content = result.get("content") or []
    text = "".join(b.get("text", "") for b in content if b.get("type") == "text")
    tcs = [{"id": b.get("id", ""), "type": "function",
            "function": {"name": b.get("name", ""), "arguments": json.dumps(b.get("input") or {})}}
           for b in content if b.get("type") == "tool_use"]
    return {"choices": [{"message": {"role": "assistant", "content": text or None,
                                     "tool_calls": tcs or None},
                         "finish_reason": _anthropic_end(result.get("stop_reason"), tcs)}]}


def _line_iter(resp, next_line_fn):
    """Raw lines from a streaming response, via the caller's cancel-aware
    next_line_fn (None ends the stream)."""
    while True:
        raw = next_line_fn()
        if raw is None:
            return
        yield raw


def _iter_oai_chunks(resp, next_line_fn):
    """OAI-compat SSE -> chunk dicts. Behaviorally identical to the daemon's
    original inline parse (data: lines, [DONE], bad-JSON skip)."""
    for raw in _line_iter(resp, next_line_fn):
        line = raw.decode("utf-8", errors="replace").rstrip("\n")
        if not line.startswith("data: "):
            continue
        data_str = line[6:]
        if data_str.strip() == "[DONE]":
            yield {"done": True}
            return
        try:
            yield json.loads(data_str)
        except json.JSONDecodeError:
            continue


def iter_anthropic_chunks(lines):
    """Anthropic SSE (raw lines) -> OAI-shaped chunk dicts, so the daemon's
    proven OAI processing loop consumes both wire formats without branching.
    tool_use blocks are mapped to stable OAI tool-call indexes."""
    event = None
    block_tools = {}  # anthropic content-block index -> oai tool-call index
    _p1g_bt = [0]  # Provider-chosen block indexes are not a trust boundary
    _b11_text = False  # Has any answer text been yielded yet?
    for raw in lines:
        line = raw.decode("utf-8", errors="replace").rstrip("\n")
        if line.startswith("event:"):
            event = line[7:].strip()
            continue
        if not line.startswith("data: "):
            continue
        try:
            d = json.loads(line[6:])
        except json.JSONDecodeError:
            continue
        if event in ("message_start", "message_delta"):
            told = (d.get("message") or {}).get("usage") if event == "message_start" else d.get("usage")
            if isinstance(told, dict):
                yield {"choices": [], "usage": told}
        if event == "content_block_start":
            cb = d.get("content_block", {})
            if cb.get("type") == "tool_use":
                _p1g_bt[0] += 1
                if _p1g_bt[0] > 64:
                    raise RuntimeError("provider stream exceeded 64 tool_use blocks")
                idx = len(block_tools)
                block_tools[d.get("index")] = idx
                yield {"choices": [{"delta": {"tool_calls": [{
                    "index": idx, "id": cb.get("id", ""),
                    "function": {"name": cb.get("name", ""), "arguments": ""}}]}}]}
        elif event == "content_block_delta":
            delta = d.get("delta", {})
            if delta.get("type") == "text_delta" and delta.get("text"):
                _b11_text = True
                yield {"choices": [{"delta": {"content": delta["text"]}}]}
            elif delta.get("type") == "thinking_delta" and delta.get("thinking"):
                yield {"choices": [{"delta": {"reasoning_content": delta["thinking"]}}]}
            elif delta.get("type") == "input_json_delta":
                oi = block_tools.get(d.get("index"))
                if oi is not None:
                    yield {"choices": [{"delta": {"tool_calls": [{
                        "index": oi, "function": {"arguments": delta.get("partial_json", "")}}]}}]}
        elif event == "message_delta":
            sr = (d.get("delta") or {}).get("stop_reason")
            yield {"choices": [{"delta": {},
                                "finish_reason": _anthropic_end(sr, sr == "tool_use")}]}
        elif event == "message_stop":
            break
        elif event == "error":
            # Anthropic reports mid-stream failures (overloaded_error,
            # api_error...) as an SSE "error" event. It used to be ignored: the
            # stream simply ended and a cut-off answer was saved as if it were
            # complete (or an empty turn was logged as "empty completion").
            # Nothing useful yet, or a tool call in flight -> fail the turn out
            # loud. Partial text already on screen -> keep it and SAY it was cut.
            _b11_e = d.get("error") if isinstance(d, dict) else None
            _b11_m = ""
            if isinstance(_b11_e, dict):
                _b11_m = str(_b11_e.get("message") or _b11_e.get("type") or "")
            _b11_m = (_b11_m or "unknown error")[:300]
            if block_tools or not _b11_text:
                raise RuntimeError("provider stream error: " + _b11_m)
            yield {"choices": [{"delta": {"content": "\n\n[the provider ended this answer early: " + _b11_m + "]"}}]}
            yield {"choices": [{"delta": {}, "finish_reason": "stop"}]}
            break
        event = None


def anthropic_chunk_to_sse(chunk):
    """One OAI-shaped chunk -> OAI SSE bytes (for the /v1 stream pipe, which
    forwards OAI lines to the client verbatim)."""
    choices = chunk.get("choices") or []
    if not choices:
        return None
    d = {"choices": [{"delta": choices[0].get("delta") or {}}]}
    fr = choices[0].get("finish_reason")
    if fr:
        d["choices"][0]["finish_reason"] = fr
    return ("data: " + json.dumps(d) + "\n\n").encode()
