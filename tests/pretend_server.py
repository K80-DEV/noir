"""A stand-in for a model server such as Strata or llama.cpp. It has no model. It keeps count of what a real one would have to
read again, and takes as long as that would take. Kinds, after what people reported about real engines:

  split     one model across two cards: one request at a time, reuses the common beginning
  slots     one slot on each card, taken in turn, so a chat often lands on the card that does not know it
  best      two slots, and the one that knows the chat answers
  whole     cannot go back within what it has read, so any change before the end means reading everything
  tools     reuses nothing as soon as a request has tools
  small     forgets the chat as soon as anything else is asked
  none      has no cache

Started by hand:  python3 pretend_server.py split 8099
"""
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

KINDS = ("split", "slots", "best", "whole", "tools", "small", "none")


class Slot:
    def __init__(self):
        self.lock, self.chats = threading.Lock(), []


class Pretend(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, kind, port=0, reads=20000, writes=400, tells=True, engine=None):
        super().__init__(("127.0.0.1", port), Handler)
        self.kind, self.reads, self.writes, self.tells = kind, reads, writes, tells
        self.wrong, self.engine = False, engine
        self.slots = [Slot() for _ in range(2 if kind in ("slots", "best") else 1)]
        self.turn, self.lock, self.asked = 0, threading.Lock(), []

    def __enter__(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *a):
        self.shutdown()
        self.server_close()

    @property
    def url(self):
        return "http://127.0.0.1:%d/v1" % self.server_address[1]

    def slot(self, words):
        with self.lock:
            self.turn += 1
            if self.kind == "best":
                known = [max([same(c, words) for c in s.chats] or [0]) + (0 if s.lock.locked() else 0.5) for s in self.slots]
                if max(known) >= 40:
                    return self.slots[known.index(max(known))]
                return next((s for s in self.slots if not s.lock.locked()), self.slots[0])
            return self.slots[self.turn % len(self.slots)]


def same(a, b):
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def words_of(body):
    out = ["<tools>"] + re.findall(r"\w+|\W", json.dumps(body["tools"])) if body.get("tools") else []
    for m in body["messages"]:
        content = m.get("content") or ""
        if not isinstance(content, str):
            content = " ".join(p.get("text") or json.dumps(p) for p in content)
        out += ["<" + m["role"] + ">"]
        if m.get("reasoning_content"):
            out += ["<think>"] + m["reasoning_content"].split() + ["</think>"]
        out += content.split()
        if m.get("tool_calls"):
            out += json.dumps(m["tool_calls"]).split()
    return out


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/props" and self.server.engine:
            told = {"default_generation_settings": {"n_ctx": 1}, "build_info": {"strata": "Strata 0.2", "llama": "b1-abc"}[self.server.engine]}
            return self.say(json.dumps(told).encode(), "application/json")
        self.say(json.dumps({"object": "list", "data": [{"id": "pretend"}]}).encode(), "application/json")

    def say(self, data, kind):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        server, body = self.server, json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        server.asked.append(body)
        words, most = words_of(body) + ["<assistant>"], body.get("max_tokens") or body.get("max_completion_tokens") or 100
        slot = server.slot(words)
        with slot.lock:
            known = 0
            if server.kind == "whole":
                known = max([len(c) for c in slot.chats if c == words[:len(c)]] or [0])
            elif server.kind != "none" and not (server.kind == "tools" and body.get("tools")):
                known = max([same(c, words) for c in slot.chats] or [0])
            time.sleep((len(words) - known) / server.reads)
            off = body.get("reasoning_effort") == "none" or (body.get("chat_template_kwargs") or {}).get("enable_thinking") is False
            thought = [] if off else ["Let", "me", "think", "about", "it."]
            answer = (["%d," % n for n in range(1, 201)] if "Count from" in str(body["messages"][-1]["content"]) else "It is a list of things and what they cost.".split())
            asked, secret = str(body["messages"][-1]["content"]), re.search(r"The secret word is (\w+)", str(body["messages"]))
            if secret and "What is the secret word" in asked:
                answer = [secret[1] if not server.wrong else "sorry"]
            elif "long story" in asked:
                answer = ["word"] * 400
            said = [("reasoning_content", w) for w in thought] + [("content", w) for w in answer]
            said = said[:most]
            stream = body.get("stream")
            if stream:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
            try:
                for i, (field, word) in enumerate(said):
                    if i:
                        time.sleep(1 / server.writes)
                    if stream:
                        self.wfile.write(("data: " + json.dumps({"choices": [{"index": 0, "delta": {field: word + " "}}]}) + "\n\n").encode())
                        self.wfile.flush()
            except OSError:
                pass
            told = ["<think>"] + thought + ["</think>"] if thought else []
            full = words + told + [w for f, w in said if f == "content"]
            slot.chats = ([] if server.kind == "small" else [c for c in slot.chats if c != words][-3:]) + [full]
            usage = {"prompt_tokens": len(words), "completion_tokens": len(said), "total_tokens": len(words) + len(said)}
            if server.tells:
                usage["prompt_tokens_details"] = {"cached_tokens": known}
        end = "length" if len(said) == most else "stop"
        if stream:
            for chunk in ({"choices": [{"index": 0, "delta": {}, "finish_reason": end}]}, {"choices": [], "usage": usage}):
                self.wfile.write(("data: " + json.dumps(chunk) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
        else:
            self.say(json.dumps({"choices": [{"index": 0, "message": {"role": "assistant", "content": " ".join(w for f, w in said if f == "content"),
                     "reasoning_content": " ".join(thought)}, "finish_reason": end}], "usage": usage}).encode(), "application/json")


if __name__ == "__main__":
    server = Pretend(sys.argv[1], int(sys.argv[2]), reads=float(sys.argv[3]) if len(sys.argv) > 3 else 20000)
    print(server.url, flush=True)
    server.serve_forever()
