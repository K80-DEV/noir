# Chat, uploads, files, import and export. A part of NOIR: noir.py says how the parts belong together.

class _ChatRoutes:
    def _handle_conv_title(self, cid):
        """Rename one of the caller's own chats."""
        u = self._need_user()
        if not u:
            return
        body = self._json_object_body(4096)
        if body is None:
            return
        title = " ".join("".join(ch if ch.isprintable() else " " for ch in str(body.get("title") or "")).split())[:120]
        if not title:
            self._json(400, {"error": "a chat needs a name"})
            return
        with sqlite3.connect(DB_PATH) as db:
            done = _valid_conv_id(cid) and db.execute("UPDATE conversations SET title=? WHERE id=? AND user_id=?",
                                                      (title, cid, u["username"])).rowcount
        self._json(200 if done else 404, {"title": title} if done else {"error": "not found"})

    def _handle_conv_delete(self, cid):
        # S4f6: delete one conversation - the caller's own only (foreign
        # or missing id -> 404, same shape as every other scoped route).
        # Cascades messages/compactions/attachments rows + the
        # uploads/{cid}/ dir. The FTS index loses its rows via the
        # messages delete trigger (schema-level, not app-level).
        u = self._need_user()
        if not u:
            return
        if not _valid_conv_id(cid):
            # P1-C/F0: the old guard let ".." through all three of its tests.
            # Shape gate first; the containment belt below is the second lock.
            self._json(404, {"error": "not found"})
            return
        with sqlite3.connect(DB_PATH) as db:
            db.row_factory = sqlite3.Row
            row = db.execute(
                "SELECT id, title, user_id, guest_id FROM conversations WHERE id=?",
                (cid,)).fetchone()
            # C03 (0.6v): guests delete only their own visit's threads.
            # R9/B6 (K80 ruling): owners may manage threads belonging to their
            # OWN shares; guests destroy only threads stamped with their own
            # visit - visibility and join stay open in the group room.
            if not row:
                self._json(404, {"error": "not found"})
                return
            if row["user_id"] != u["username"]:
                if not _owns_share_principal(u["username"], row["user_id"]):
                    self._json(404, {"error": "not found"})
                    return
            elif not self._guest_can_conv(u["username"], row["guest_id"]):
                self._json(404, {"error": "not found"})
                return
            elif not self._guest_can_destroy(u["username"], row["guest_id"]):
                self._json(403, {"error": "only the guest who started this thread (or the sharer) can delete it"})
                return
            if cid in _STREAMS:
                self._json(409, {"error": "conversation is still generating - stop it first"})
                return
            _d = (UPLOADS_DIR / cid).resolve()
            if _d.parent != UPLOADS_DIR.resolve():
                # P1-D/N3 (round-3 audit): the P1-C belt sat AFTER the DB
                # deletes - if it ever fired, the rows were already gone and
                # the caller got a friendly 404 as if nothing happened. Belt
                # before burn: containment is proven before anything dies.
                log.error("conv delete refused: %r escapes uploads root", cid)
                self._json(404, {"error": "not found"})
                return
            n = db.execute(
                "SELECT COUNT(*) FROM messages WHERE conv_id=?", (cid,)).fetchone()[0]
            # V15: refund the quota this conversation was holding, attributed
            # per uploader row (legacy rows fall back to the conversation's
            # owner via the claim; global sentinel always moves).
            _rel = db.execute(
                "SELECT user_id, COALESCE(SUM(size),0) FROM attachments"
                " WHERE conv_id=? AND COALESCE(source,'')!='sync' GROUP BY user_id", (cid,)).fetchall()
            db.execute("DELETE FROM attachments WHERE conv_id=?", (cid,))
            for _up, _sz in _rel:
                _quota_release(db, _up, _sz)
            db.execute("DELETE FROM compactions WHERE conv_id=?", (cid,))
            try:
                # AUDIT/F18: embedding rows for a deleted chat were never
                # removed (unreachable through recall's JOIN, but they kept
                # growing the cache table forever).
                db.execute("DELETE FROM msg_vec WHERE conv_id=?", (cid,))
            except sqlite3.Error:
                pass
            db.execute("DELETE FROM messages WHERE conv_id=?", (cid,))
            synced = db.execute("DELETE FROM mobile_sync_archives WHERE conv_id=?", (cid,)).rowcount
            db.execute("DELETE FROM conversations WHERE id=?", (cid,))
            db.commit()
        if synced:
            _mobile_gc(u["username"], grace=0)   # A deleted chat leaves no synced copy behind.
        d = _d  # containment already proven before the deletes (P1-D/N3)
        if d.exists():
            shutil.rmtree(d, ignore_errors=True)
        # P1-A/L7: title dropped from the line - chat content is content,
        # and the honesty page says we don't log it. id + count still make
        # the audit trail useful.
        log.info("Conversation deleted by %s: %s (%d messages)",
                 u["username"], cid, n)
        self._json(200, {"deleted": cid, "messages": n})

    def _handle_chat(self):
        u = self._need_user()
        if not u:
            return
        uname = u["username"]
        # S06 (0.6q): share principals - revocation and the guest nozzle
        # re-checked at request time; True means a response was sent.
        if _is_share_principal(uname) and _share_gate(self, u):
            return
        # P3.3 S3p-v2: tier (instance config) x role (registry) -> tools.
        # owner/admin tier: full tools, role must be admin|owner.
        # user tier (or unknown tier - fails closed): web-only set.
        # SEC4 (K80 13:43): the owner instance holds the owner's data
        # (identity, keys); tools there require the owner role itself.
        # P1-A/C1: the decision now lives in allow_tools_for() so the
        # scheduler obeys the same fence. Semantics unchanged, on purpose.
        allow_tools = allow_tools_for(u)
        # S4f8: the effective set = tier base minus the principal's disabled
        # tools (remove-only, never grants). Computed once per request; the
        # offered payload, the dispatch guard, and the prompt tool reference
        # all use it.
        eff_tools = effective_tool_names(uname)
        body = self._json_object_body()
        if body is None:
            return
        # T-V23 (C9): non-object bodies are answered 400 by the helper.
        # P1-I/S03 (round-8 #1): claim-or-mint is ONE atomic decision. A
        # non-string id used to raise inside fullmatch (500 on the wire); it
        # now coerces to "" so the server MINTS a fresh conversation. The
        # legacy sentinel "new" mints too - no two clients can ever share it.
        cid_in = body.get("conversation_id", "")
        if not isinstance(cid_in, str):
            cid_in = "" if cid_in is None else str(cid_in)
        message = body.get("message", "")
        att_ids = body.get("attachments") or []
        # R9-B3: type-gate the body BEFORE the recorder is born. A numeric
        # message used to sail past the truthiness checks, die at
        # message[:50], and strand the recorder -> 409 forever.
        if not isinstance(message, str):
            self._json(400, {"error": "message must be a string"})
            return
        if not isinstance(att_ids, list):
            self._json(400, {"error": "attachments must be a list"})
            return
        # iter6 (K80 2026-10-04): composer quick-settings hints from the
        # client. RESTRICT-ONLY by construction: they can only SUBTRACT
        # from the server-computed eff_tools ceiling (never a union, so a
        # hostile client cannot grant itself anything). True/absent only -
        # any other type is just not True and changes nothing.
        qs_off_shell = body.get("off_shell") is True
        qs_off_web = body.get("off_web") is True
        qs_off_think = body.get("off_think") is True
        if qs_off_shell:
            eff_tools = eff_tools - frozenset(("execute_shell", "ssh_run", "run_with_secret"))
        if qs_off_web:
            eff_tools = eff_tools - frozenset(("web_search", "web_fetch"))
        if not message and not att_ids:
            self._json(400, {"error": "message or attachments required"})
            return
        # C03 (0.6v): stamp every conversation with the guest that minted it;
        # enforce the stamp while the share's history box is off. Group-room
        # shares (history on) stamp for the record but never enforce - guests
        # join each other's threads BY CONSENT (K80 ruling 2026-09-25).
        _g03 = None
        _g03_enf = False
        if _is_share_principal(uname):
            _g03 = self._sess_guest_id()
            _g03_enf = not _share_history_allowed(uname)
        verdict, conv_id = _p1i_claim_conv(cid_in, uname, guest_id=_g03, enforce_guest=_g03_enf)
        if verdict == "mint":
            conv_id = str(uuid.uuid4())
            verdict, conv_id = _p1i_claim_conv(conv_id, uname, guest_id=_g03, enforce_guest=_g03_enf)
        if verdict == "bad":
            self._json(400, {"error": "invalid conversation_id"})
            return
        if verdict == "denied":
            # P3.3 S2 posture kept: foreign conversations are invisible.
            # C03 (0.6v): a guest whose session rotated (disable->enable,
            # expiry, logout-all) carries a stale localStorage conversation
            # that now belongs to a sealed earlier visit. The kind answer is
            # a brand-new thread, not a dead page - the old thread stays
            # exactly as sealed as it is. Ordinary users keep the 404.
            if _g03_enf and _g03 is not None:
                verdict, conv_id = _p1i_claim_conv(str(uuid.uuid4()), uname,
                                                   guest_id=_g03, enforce_guest=True)
                if verdict != "ok":
                    self._json(404, {"error": "not found"})
                    return
            else:
                self._json(404, {"error": "not found"})
                return
        # P1-I/S05: admission + registration are one lock-step decision; the
        # recorder is born in _STREAMS here or the caller gets its 409 now.
        rec = _p1i_reserve_stream(conv_id, uname)
        if rec is None:
            # P3.6d single-flight: one generation per conversation at a time
            self._json(409, {"error": "generation in flight for this conversation"})
            return
        # P26: per-connection write lock + heartbeat stop flag. Born BEFORE
        # the big try so the R9-B3 finally can silence the pinger on every
        # possible exit path (including the pre-SSE 400/503 returns).
        _p26_wlock = Lock()
        _p26_stop = Event()
        try:
            # P3.2: resolve attachment ids for this conversation (unknown/foreign
            # ids are ignored; the all-unknown case is rejected below)
            atts = []
            if att_ids:
                if not isinstance(att_ids, list) or len(att_ids) > MAX_ATTACH_PER_MSG_CHAT:
                    # F21/P1-J: release the reserved recorder on EVERY early exit
                    # (house pattern = context-build failure below). Pre-fix, an
                    # early 400/503 after _p1i_reserve_stream left the recorder in
                    # _STREAMS and the conversation 409'd forever (prod bug found
                    # by the F21 503 harness - reachable since 0.6e with any
                    # no-key 503).
                    _close_stream_rec(conv_id)
                    self._json(400, {"error": "attachments must be a list of at most " + str(MAX_ATTACH_PER_MSG_CHAT) + " ids"})
                    return
                with sqlite3.connect(DB_PATH) as db:
                    for aid in att_ids:
                        if not isinstance(aid, str):
                            continue
                        row = db.execute(
                            "SELECT id, name, stored_name, mime, size, kind, source FROM attachments WHERE id=? AND conv_id=?",
                            (aid, conv_id)).fetchone()
                        if row:
                            atts.append({"id": row[0], "name": row[1], "stored_name": row[2],
                                         "mime": row[3], "size": row[4], "kind": row[5],
                                         **({"full_video": True} if row[6] == "video" else {})})
            if not atts and not message:
                _close_stream_rec(conv_id)  # F21/P1-J
                self._json(400, {"error": "attachments not found for this conversation"})
                return
            # S4e: BYOK — per-user provider + write-only key from settings.
            # No key = clean 503 with a pointer to Settings (the chat page turns
            # this into an error card; /v1 below keeps OAI-style JSON).
            # F21: per-chat override beats user defaults (provider and/or model
            # id). Keys still resolve from THIS user's write-only settings rows.
            model_cfg, model_err = model_config(uname, override=_f21_conv_override(conv_id))
            if model_cfg is None:
                _close_stream_rec(conv_id)  # F21/P1-J: 503 must not strand the conversation
                self._json(503, {"error": model_err, "settings": True})
                return

            # Ensure conversation exists
            now = time.time()
            with sqlite3.connect(DB_PATH) as db:
                db.execute("INSERT OR IGNORE INTO conversations (id, title, created_at, updated_at, user_id) VALUES (?,?,?,?,?)",
                           (conv_id, message[:50], now, now, uname))
                # AUDIT/B16: the INSERT above has been a no-op since P1-I/S03 -
                # _p1i_claim_conv already created the row, titled "(upload)",
                # before we get here. So the "snippet title the conversation
                # was BORN with" (F16's documented floor and fallback) never
                # existed: with auto-title off, on a provider that cannot
                # title, or when the first reply is stopped or fails, the chat
                # stayed "(upload)" forever (same for "(model override)").
                # Give the first message its snippet back - only while the
                # row still carries a placeholder and holds no messages yet.
                _b16_snip = " ".join(message.split())[:50]
                if _b16_snip:
                    db.execute("UPDATE conversations SET title=? WHERE id=? AND title IN ('(upload)', '(model override)')"
                               " AND NOT EXISTS (SELECT 1 FROM messages WHERE conv_id=?)",
                               (_b16_snip, conv_id, conv_id))
                # Store user message (P3.2: raw typed text; attachment metadata in
                # the attachments column — the files on disk are the source of truth)
                content_stored = message if message else "(attachment)"
                att_meta = json.dumps(atts) if atts else None
                db.execute("INSERT INTO messages (id, conv_id, role, content, attachments, ts) VALUES (?,?,?,?,?,?)",
                           (str(uuid.uuid4()), conv_id, "user", content_stored, att_meta, now))
                # Load history
                db.row_factory = sqlite3.Row
                history = db.execute(
                    "SELECT id, role, content, attachments, stopped FROM messages WHERE conv_id=? AND role IN ('user','assistant') AND compacted_at IS NULL AND length(trim(content)) > 0 ORDER BY ts, rowid",  # F28/C1 + U37a2
                    (conv_id,)
                ).fetchall()
                db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, conv_id))
                db.commit()

            # SSE streaming (headers first, so compaction/status can be shown live)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()

            # P1-I/S05: `rec` was BORN registered at claim time above; a dead
            # primary client no longer matters - /api/stream/{conv_id} re-attaches.
            def send_event(event_type, data):
                # H12: the recorder appends moved INSIDE _p1i_dispatch's critical
                # section - record and fan-out are now one atomic act. Socket
                # writes stay OUTSIDE the lock (P1-I/S05 invariant: a stalled
                # client must never hold the global stream lock hostage).
                _p1i_dispatch(rec, (event_type, data))
                try:
                    with _p26_wlock:
                        self.wfile.write(f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode())
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, OSError):
                    pass  # client gone — work continues (P3.6d)

            # P26: heartbeat starts AFTER send_event exists and BEFORE the
            # first model byte is even requested - the silence it defends is
            # the pre-first-token window. Shares _p26_wlock with send_event.
            Thread(target=_p26_pinger, args=(self.wfile, _p26_wlock, _p26_stop),
                   daemon=True).start()
            send_event("status", {"phase": "waking up"})
            # V13 (0.6w): announce the claimed conversation id on the wire BEFORE
            # any model work - the guest page adopts it (localStorage) on this
            # event and on done, so a rotated/stale session recovers its new
            # thread even when generation later errors. Fires only when the
            # claimed id differs from what the client asked for (fresh mint or a
            # rotation-replacement thread); ordinary turns keep their exact event
            # stream. Console JS ignores unknown events by design (no else branch)
            # and stream re-attach replay tolerates it.
            if conv_id != cid_in:
                send_event("conversation", {"conversation_id": conv_id})

            # Build messages for API (P2: real compaction at 80% of budget,
            # verbatim Agora prompt; falls back to safe trim if the model call fails)
            _f4_t0 = time.time()
            _f4_failed = False
            # AUDIT/B7: the kill switch is registered BEFORE the context
            # build. A compaction fold can run for minutes inside
            # build_api_messages; /api/stop found no event during it and
            # answered {"stopped": false} - the press was simply lost. Now it
            # latches, and agent_loop honors it at its first check.
            cancel = Event()
            _CANCEL_EVENTS[conv_id] = cancel
            rec["cancel"] = cancel
            try:
                messages = build_api_messages(conv_id, history, model_cfg,
                                              status=lambda m: send_event("status", {"phase": m}),
                                              username=uname, tool_names=eff_tools,
                                              tools_allowed=allow_tools, gid=_g03)
            except Exception as e:
                _CANCEL_EVENTS.pop(conv_id, None)
                log.exception("Chat context build failed")
                log_event(uname, "chat.build.error", error_class=type(e).__name__)
                send_event("error", {"message": ("Something went wrong preparing this reply - try again."
                                                  if _is_share_principal(uname) else f"Context build failed: {e}")})
                _close_stream_rec(conv_id)
                return

            # Run agent loop (P3.6c kill switch: /api/stop sets this event)
            turn_files = []  # F15: files the agent delivers into chat this turn
            try:
                # iter6: Thinking OFF = no reasoning reaches the stream,
                # the recorder, or the DB for THIS turn. The model may
                # still think internally (providers decide); we just
                # never show or keep it. Tool offers already narrowed via
                # eff_tools above.
                _qs_send = send_event
                if qs_off_think:
                    def _qs_send(event_type, data, _se=send_event):
                        if event_type == "reasoning":
                            return
                        return _se(event_type, data)
                usage, _asked = {}, len(messages)
                assistant_text, assistant_reasoning, tool_log = agent_loop(messages, model_cfg, _qs_send, cancel,
                                                                           username=uname, allow_tools=allow_tools,
                                                                           tool_names=eff_tools,
                                                                           conv_id=conv_id, files_sink=turn_files, usage=usage)
            except Exception as e:
                log.exception("Chat agent loop failed")
                _f4_failed = True
                log_event(uname, "chat.turn.error", error_class=type(e).__name__,
                          duration_ms=int((time.time() - _f4_t0) * 1000))
                send_event("error", {"message": ("Something went wrong with this reply - try again."
                                                  if _is_share_principal(uname) else str(e) if isinstance(e, SpendingLimit) else f"Chat failed: {e}{_model_error_reason(e, model_cfg)}")})
                assistant_text, assistant_reasoning, tool_log = "", "", []
                turn_files = []
            finally:
                _CANCEL_EVENTS.pop(conv_id, None)

            # P3.6e: the cancel event doubles as the "this answer was cut off" flag
            stopped_flag = 1 if (cancel is not None and cancel.is_set()) else 0
            # Store assistant reply (skip empty so history stays clean)
            with sqlite3.connect(DB_PATH) as db:
                if assistant_text:
                    _answer = str(uuid.uuid4())
                    # U42: persist chronological blocks. Storing text/think in
                    # the blocks themselves (not offsets) dodges Python/JS
                    # index-encoding drift on emoji. Only tool-bearing turns
                    # need it - a pure-text turn has exactly one layout.
                    _u42_blocks = None
                    try:
                        _u42_bl = []
                        for _u42_b in (rec.get("blocks") or []):
                            if _u42_b.get("k") in ("t", "r"):
                                if _u42_b.get("x"):
                                    _u42_bl.append(dict(_u42_b))
                            elif _u42_b.get("k") == "x" and 0 <= _u42_b.get("i", -1) < len(tool_log):
                                _u42_bl.append({"k": "x", "i": _u42_b["i"]})
                        if any(_u42_b.get("k") == "x" for _u42_b in _u42_bl):
                            _u42_blocks = json.dumps(_u42_bl)
                    except Exception:
                        _u42_blocks = None
                    db.execute(
                        "INSERT INTO messages (id, conv_id, role, content, reasoning, tool_calls, blocks, stopped, ts, attachments, usage) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (_answer, conv_id, "assistant", assistant_text,
                         (None if qs_off_think else (assistant_reasoning or None)),
                         json.dumps(tool_log) if tool_log else None,
                         _u42_blocks,
                         stopped_flag,
                         time.time(),
                         json.dumps(turn_files) if turn_files else None,
                         json.dumps(usage) if usage else None))
                    if tool_log:
                        _steps_save(db, _answer, conv_id, uname, model_cfg, messages[_asked:])
                db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (time.time(), conv_id))
                db.commit()

            _lg_early(conv_id, uname)
            est = messages_token_count(messages)
            # F16: first-exchange auto-title. The snippet title the conversation
            # was BORN with is the floor and the fallback; one capped completion
            # on the user's own model (model_cfg, resolved at the top of this
            # handler) may upgrade it. Runs in a thread with a short join so a
            # slow provider never stalls the done event; a late finisher still
            # lands in the DB (next list load shows it). Never fatal.
            _f16_new = ""
            if (assistant_text and not stopped_flag and model_cfg
                    and get_setting("title_gen", "on", uname) != "off"):
                try:
                    with sqlite3.connect(DB_PATH) as _f16_db:
                        _f16_n = _f16_db.execute(
                            "SELECT COUNT(*) FROM messages WHERE conv_id=? AND role='assistant'",
                            (conv_id,)).fetchone()[0]
                        _f16_utext = ""
                        if _f16_n == 1:
                            _f16_row = _f16_db.execute(
                                "SELECT content FROM messages WHERE conv_id=? AND role='user'"
                                " ORDER BY ts, rowid LIMIT 1", (conv_id,)).fetchone()  # U37a2
                            _f16_utext = (_f16_row[0] or "") if _f16_row else ""
                    if _f16_n == 1 and _f16_utext:
                        _f16_box = {}
                        _f16_thread = _f16_Thread(
                            target=_f16_gen,
                            args=(model_cfg, conv_id, _f16_utext, assistant_text, _f16_box),
                            daemon=True)
                        _f16_thread.start()
                        _f16_thread.join(F16_JOIN)
                        _f16_new = _f16_box.get("title", "")
                except Exception as _f16_e:
                    log.info("F16 skipped for conv %s: %s", conv_id, type(_f16_e).__name__)
            # F4 turn events: done / stopped / empty-completion (14:51 ghost now
            # a published WARNING). Metadata only: durations, counts, sizes.
            _f4_ms = int((time.time() - _f4_t0) * 1000)
            if stopped_flag:
                log_event(uname, "chat.turn.stopped", duration_ms=_f4_ms,
                          chars_out=len(assistant_text))
            elif assistant_text:
                log_event(uname, "chat.turn.done", duration_ms=_f4_ms,
                          tool_calls=len(tool_log), est_tokens=est,
                          chars_out=len(assistant_text))
            elif not _f4_failed:
                log_event(uname, "chat.turn.empty", duration_ms=_f4_ms)
            _done = {"conversation_id": conv_id, "est_tokens": est, "context_budget": ctx_budget(uname, model_cfg)}
            if turn_files:
                _done["attachments"] = turn_files
            if assistant_text and usage:
                _done["usage"] = usage
            if model_cfg.get("username") == uname:
                _said = _spend_state(uname)
                if _said and _said[0]:
                    _done["spending"] = {"level": _said[0], "text": _said[1]}
            if _f16_new:
                _done["title"] = _f16_new
            _ha_confirm()
            send_event("done", _done)
            _close_stream_rec(conv_id)
        finally:
            _p26_stop.set()  # P26: silence the heartbeat on EVERY exit
            # R9-B3: generation runs INLINE here (no thread takes
            # ownership), so the recorder must be dead at every exit
            # from this handler. _close_stream_rec is an idempotent
            # pop: a no-op after the guarded 400/503 closes and the
            # done path, THE release for every escaping exception
            # (TypeError from a malformed body, sqlite 'locked' in the
            # persistence block, provider-config surprises).
            _close_stream_rec(conv_id)

    def _handle_stream_reattach(self, conv_id, username=None):
        """P3.6d: re-attach a live viewport to an in-flight generation.
        Replays the accumulated partial state + tool chips, then tails
        live events until the generation finishes (None sentinel)."""
        if not _valid_conv_id(conv_id):
            self._json(404, {"error": "invalid conversation_id"})
            return
        if username is not None and not self._conv_owner(conv_id, username):
            # P1-H/N3: the route already checked _conv_owner; re-check as
            # defence in depth, same posture as _f17_deliver's internal
            # ownership guard. One call site today is exactly when a second
            # one gets added without the gate.
            self._json(404, {"error": "not found"})
            return
        # H12 (round-8 audit, 2026-09-25): lookup, capacity check, listener
        # registration and the replay snapshot are ONE critical section - the
        # same lock _p1i_dispatch holds while it records and fans out. The
        # old shape replayed, registered, then replayed AGAIN (whole prefix
        # twice on the wire), answered "too many viewers" with a _json AFTER
        # SSE headers (a malformed frame, not a refusal), and drained with
        # get_nowait() (queue.Empty threw on the first quiet millisecond of
        # an alive generation). Register-then-snapshot under the dispatcher's
        # own lock means every event is in the snapshot OR in the queue:
        # never both, never neither. No seq bookkeeping is needed anymore.
        with _SSE_LOCK:
            rec = _STREAMS.get(conv_id)
            if rec is None:
                self._json(200, {"active": False})
                return
            if len(rec["listeners"]) >= 4:
                # refusal BEFORE any SSE byte (S05's cap, honest delivery)
                self._json(503, {"error": "too many viewers on this conversation"})
                return
            q = Queue(maxsize=256)
            entry = {"q": q, "dead": False}
            rec["listeners"].append(entry)
            snap = {"content": "".join(rec["content"]),
                    "reasoning": "".join(rec["reasoning"]),
                    "tools": [dict(t) for t in rec["tools"]],
                    "blocks": [dict(b) for b in rec.get("blocks", [])],  # U42
                    "full": rec["full"]}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

        def emit(event_type, data):
            self.wfile.write(f"event: {event_type}\ndata: {json.dumps(data)}\n\n".encode())
            self.wfile.flush()
        try:
            _u42bl = snap.get("blocks") or []
            if _u42bl:
                # U42: replay in the ORDER it happened, not content-then-tools.
                for _u42b in _u42bl:
                    if _u42b.get("k") == "t" and _u42b.get("x"):
                        emit("message", {"content": _u42b["x"]})
                    elif _u42b.get("k") == "r" and _u42b.get("x"):
                        emit("reasoning", {"content": _u42b["x"]})
                    elif _u42b.get("k") == "x" and 0 <= _u42b.get("i", -1) < len(snap["tools"]):
                        _u42t = snap["tools"][_u42b["i"]]
                        emit("tool_call", {"name": _u42t["name"], "arguments": _u42t["arguments"]})
                        if _u42t["result"]:
                            emit("tool_result", {"name": _u42t["name"], "result": _u42t["result"]})
            else:
                if snap["content"]:
                    emit("message", {"content": snap["content"]})
                if snap["reasoning"]:
                    emit("reasoning", {"content": snap["reasoning"]})
                for t in snap["tools"]:
                    emit("tool_call", {"name": t["name"], "arguments": t["arguments"]})
                    if t["result"]:
                        emit("tool_result", {"name": t["name"], "result": t["result"]})
            if snap["full"]:
                # The generation ended around our arrival; _close_stream_rec
                # has marked the recorder and is putting (or has put) the
                # sentinel. Give it two heartbeats, then leave cleanly.
                try:
                    q.get(timeout=2)
                except Exception:
                    pass
                return
            while True:
                try:
                    evt = q.get(timeout=20)
                except Exception:
                    if entry["dead"]:
                        break   # dispatcher detached this viewport; the
                                # frontend re-attaches - do NOT tail a queue
                                # that can no longer receive the sentinel
                    emit("status", {"phase": "working"})
                    continue
                if evt is None:
                    break       # generation finished; sentinel from close
                emit(evt[0], evt[1])
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass  # viewport vanished; generation continues - that IS the point
        finally:
            _p1i_listener_drop(rec, q)
    def _handle_stop(self):
        """P3.6c kill switch: set the cancel event for an in-flight chat."""
        u = self._need_user()
        if not u:
            return
        try:
            body = self._read_body()
            if body is None:
                return
            try:
                body = json.loads(body)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
        except Exception:
            body = {}
        if not isinstance(body, dict):
            # T-V23 (C9 family sweep): the {} fallback covers parse
            # failures; a VALID JSON list still has no .get - answer 400.
            self._json(400, {"error": "JSON body must be an object"})
            return
        cid = body.get("conversation_id", "")
        if not _valid_conv_id(cid):
            # P1-C/N1: an empty cid used to skip the ownership check entirely
            # and answer as if it meant something. It means nothing. 400.
            self._json(400, {"error": "conversation_id required"})
            return
        # R9/B6 (K80 ruling): stop is a destructive op. Same fence as delete -
        # guests stop only their own visit's runs; the sharer/owner reaches
        # their own shares' threads through their own sessions. The old
        # _conv_owner 404 shape is preserved for everything it refused.
        with sqlite3.connect(DB_PATH) as db:
            _b6c = db.execute("SELECT user_id, guest_id FROM conversations WHERE id=?", (cid,)).fetchone()
        if not _b6c or (
                _b6c[0] != u["username"]
                and not _owns_share_principal(u["username"], _b6c[0])):
            self._json(404, {"error": "not found"})
            return
        if _b6c[0] == u["username"]:
            if not self._guest_can_conv(u["username"], _b6c[1]):
                self._json(404, {"error": "not found"})
                return
            if not self._guest_can_destroy(u["username"], _b6c[1]):
                self._json(403, {"error": "only the guest who started this run (or the sharer) can stop it"})
                return
        ev = _CANCEL_EVENTS.get(cid)
        if ev is not None:
            ev.set()
            self._json(200, {"stopped": True})
        else:
            self._json(200, {"stopped": False})

    def _handle_stop_video(self, username, att_id):
        with sqlite3.connect(DB_PATH) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT a.conv_id FROM attachments a JOIN conversations c ON c.id=a.conv_id"
                             " WHERE a.id=? AND a.source='video' AND c.user_id=?", (att_id, username)).fetchone()
            if not row or _is_share_principal(username):
                self._json(404, {"error": "not found"})
                return
            for mid, raw in db.execute("SELECT id, attachments FROM messages WHERE conv_id=? AND attachments LIKE ?",
                                       (row[0], "%" + att_id + "%")).fetchall():
                atts = json.loads(raw)
                for a in atts:
                    if a.get("id") == att_id:
                        a.pop("full_video", None)
                db.execute("UPDATE messages SET attachments=? WHERE id=?", (json.dumps(atts), mid))
            db.execute("UPDATE attachments SET source='file' WHERE id=?", (att_id,))
        self._json(200, {"ok": True})

    def _handle_upload(self):
        """The file is the body and X-Noir-Upload describes it (JSON, percent-encoded), or
        everything is one JSON object with the file as base64 (P3.2)."""
        u = self._need_user()
        if not u:
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        most = SHARE_UPLOAD_MAX if _is_share_principal(u["username"]) else UPLOAD_MAX_BYTES
        source = None
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() == "application/octet-stream":
            if not 0 < length <= most:
                self._upload_refuse(None, 413 if length > most else 411,
                                    "file too large (%d MB cap)" % (most // 1048576) if length > most else "empty file")
                return
            try:
                body = json.loads(urllib.parse.unquote(self.headers.get("X-Noir-Upload") or "", errors="strict"))
                if not isinstance(body, dict):
                    raise ValueError
            except ValueError:
                self._upload_refuse(None, 400, "invalid X-Noir-Upload header")
                return
            _deadline_arm(self.connection, 60.0 + length / 65536.0)
            source, size = _F22Body(self, length), length
        else:
            if length > UPLOAD_BODY_MAX:
                self._json(413, {"error": "file too large (15 MB cap)"})
                return
            body = self._json_object_body(UPLOAD_BODY_MAX)
            if body is None:
                # P1-C/F1: _read_body already ANSWERED (400/413) and returned
                # None. json.loads(None) used to raise, the except fired, and a
                # SECOND full response hit the same keep-alive connection. The
                # helper keeps that guard: None always means "already answered".
                return
            try:
                raw = base64.b64decode(body.get("data") or "", validate=True)
            except (ValueError, TypeError):
                self._json(400, {"error": "invalid base64 data"})
                return
            if not raw:
                self._json(400, {"error": "data (base64) required"})
                return
            if len(raw) > min(most, 15 * 1024 * 1024):
                self._json(413, {"error": "file too large (15 MB cap)"})
                return
            source, size = io.BytesIO(raw), len(raw)
        try:
            self._store_upload(u, body, source, size)
        finally:
            if isinstance(source, _F22Body):
                _deadline_disarm(self.connection)

    def _upload_refuse(self, source, status, reason):
        if not isinstance(source, io.BytesIO):   # what was not read cannot be followed by another request
            self.close_connection = True
            with contextlib.suppress(OSError, ValueError):
                for _ in range(64 if source is not None else 0):   # else a browser may not show the reason
                    if not source.read(131072):
                        break
        self._json(status, {"error": reason})

    def _store_upload(self, u, body, source, size):
        conv_id = body.get("conversation_id", "")
        if not _valid_conv_id(conv_id):
            self._upload_refuse(source, 400, "invalid conversation_id")
            return
        # P3.3 S2 + V03 (0.6w): ownership AND guest gating now live in the
        # claim below. Upload used to read user_id alone, which let one share
        # guest plant an upload inside another guest's conversation while the
        # share's history box was off (the read/stream/chat paths all checked
        # the guest stamp; this path did not).
        uname = u["username"]
        # T-V23 (C9 tail): a numeric name used to crash .replace() inside
        # _safe_upload_name. str() first; the sanitizer still has the last word.
        name = _safe_upload_name(str(body.get("name") or ""))
        folder34 = _safe_att_folder(body.get("folder"))  # patch34 (W2)
        # P1-C/F4 (round-2 audit): the client-declared type is a rumor. SVG
        # is a script carrier and html/xhtml can be snorted; none of them get
        # to be stored as an inlineable image/* type. The serve path decides
        # inline-ness from magic bytes regardless - this just stops storing
        # a lie.
        mime = str(body.get("mime") or "application/octet-stream")[:128]
        if mime == "image/svg+xml" or name.lower().endswith((".svg", ".xhtml", ".htm", ".html")):
            mime = "application/octet-stream"
        cdir = UPLOADS_DIR / conv_id
        if cdir.resolve().parent != UPLOADS_DIR.resolve():
            # P1-C/F0 belt: containment BEFORE mkdir/chmod. With the old id
            # shape, ".." made this "create in the install base, chmod 755
            # the install base, plant attacker bytes there". The hand-stamped
            # chmod is gone entirely - uploads never needed world-readable.
            self._upload_refuse(source, 400, "invalid conversation_id")
            return
        # V03 (0.6w): claim the target BEFORE any file write, through the
        # same claim-or-mint choke point chat uses (P1-I/S03). Foreign-owner
        # and cross-guest (history box off) land here and die exactly like
        # they already died in chat/read/stream. Mirrors the chat handler's
        # C03 posture: stamp every share thread with its visit, enforce the
        # stamp only while the history box is off.
        _g03 = None
        _g03_enf = False
        if _is_share_principal(uname):
            _g03 = self._sess_guest_id()
            _g03_enf = not _share_history_allowed(uname)
        verdict, _claimed = _p1i_claim_conv(conv_id, uname, guest_id=_g03,
                                            enforce_guest=_g03_enf)
        if verdict == "mint":
            # "new"/empty sentinels own nothing; an upload needs a real id.
            # Chat may mint a thread in peace - an upload minting the shared
            # "new" conversation was just a collision waiting to happen.
            self._upload_refuse(source, 400, "invalid conversation_id")
            return
        if verdict == "bad":
            self._upload_refuse(source, 400, "invalid conversation_id")
            return
        if verdict == "denied":
            # P3.3 S2 posture kept: foreign conversations are invisible.
            self._upload_refuse(source, 404, "not found")
            return
        kind = _classify_attachment(name, mime)
        origin = body.get("source") if body.get("source") in ("file", "camera") else "file"
        if body.get("source") == "video" and re.fullmatch(r"video/[a-z0-9.+-]{1,40}", mime.lower()):
            origin = kind = "video"   # The user chose "Full video": the model gets the clip itself.
            if size > FULL_VIDEO_MAX:
                self._upload_refuse(source, 413, "a full video can have up to %d MB" % (FULL_VIDEO_MAX // 1048576))
                return
        if shutil.disk_usage(STATE).free < size + UPLOAD_KEEP_FREE:
            self._upload_refuse(source, 507, "the server does not have enough free disk space for this file")
            return
        att_id = str(uuid.uuid4())
        stored_name = uuid.uuid4().hex[:8] + "_" + name
        _now = time.time()
        # V15: quota reservation + pending attachment row are ONE txn, and
        # it commits BEFORE any bytes touch disk. An attacker can no longer
        # drop the file first and leave accounting (or the orphan reaper) to
        # sort it out afterwards. If accounting fails, nothing exists.
        try:
            with sqlite3.connect(DB_PATH) as db:
                db.execute("BEGIN IMMEDIATE")
                _quota_reserve(db, uname, size)
                db.execute(
                    "INSERT INTO attachments (id, conv_id, name, stored_name,"
                    " mime, size, source, kind, ts, user_id, guest_id,"
                    " pending_until, folder) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (att_id, conv_id, name, stored_name, mime, size,
                     origin, kind, _now, uname, _g03, _now + UPLOAD_PENDING_SECS + size / 65536.0,
                     folder34))
                db.commit()
        except QuotaExceeded as e:
            self._upload_refuse(source, 507, str(e))
            return
        except sqlite3.Error:
            log.exception("Upload reservation failed for conv %s", conv_id)
            self._upload_refuse(source, 500, "could not record upload")
            return
        def _v03_undo():
            # A reserved row whose bytes never landed is a quota leak and a
            # zombie attachment. Undo both, but only while the row is still
            # pending - if finalize already won the race, the row is real.
            try:
                with sqlite3.connect(DB_PATH) as db:
                    db.execute("BEGIN IMMEDIATE")
                    cur = db.execute(
                        "DELETE FROM attachments WHERE id=? AND pending_until IS NOT NULL",
                        (att_id,))
                    if cur.rowcount:
                        _quota_release(db, uname, size)
                    db.commit()
            except sqlite3.Error:
                log.exception("V03 undo failed for attachment %s", att_id)
        try:
            # V15: the staging file is mode 0600 from creation (no plaintext
            # window), then renamed into place atomically. The P1-I/S09 stamp
            # stays as belt-and-braces for the umask.
            cdir.mkdir(parents=True, exist_ok=True)
            fpath = cdir / stored_name
            tmp = cdir / ("." + stored_name + ".part")
            try:
                fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as fh:
                    shutil.copyfileobj(source, fh, 1024 * 1024)
                    if fh.tell() != size:
                        raise OSError("the connection ended early")
                os.replace(str(tmp), str(fpath))
            except OSError:
                try:
                    tmp.unlink(missing_ok=True)
                except OSError:
                    pass
                raise
            _p1i_owner_only_file(fpath)
        except OSError:
            _v03_undo()
            log.exception("Upload staging write failed for conv %s", conv_id)
            self._upload_refuse(source, 500, "could not store upload")
            return
        try:
            with sqlite3.connect(DB_PATH) as db:
                db.execute("UPDATE attachments SET pending_until=NULL WHERE id=?",
                           (att_id,))
                db.commit()
        except sqlite3.Error:
            try:
                fpath.unlink(missing_ok=True)
            except OSError:
                pass
            _v03_undo()
            log.exception("Upload finalize failed for conv %s", conv_id)
            self._upload_refuse(source, 500, "could not record upload")
            return
        log.info("Upload: conv=%s name=%s size=%d kind=%s", conv_id, name, size, kind)
        self._json(200, {"id": att_id, "conv_id": conv_id, "name": name,
                         "mime": mime, "size": size, "kind": kind})

    def _handle_avatar_get(self):
        # S4f10: the face of this agent for this user. Session-gated (the
        # landing page keeps the house emblem - K80 09:51). Serves the user's
        # custom face if set, else the house default (static/agent.png), else
        # the brand logo. No user param - self only, structurally.
        u = self._need_user()
        if not u:
            return
        fpath = None
        for e in AVATAR_EXTS:
            cand = AVATAR_DIR / (u["username"] + "." + e)
            if cand.is_file():
                fpath = cand
                break
        if fpath is None:
            fpath = DEFAULT_AVATAR if DEFAULT_AVATAR.is_file() else STATIC_DIR / "color.png"
        ext = fpath.suffix.lstrip(".").lower()
        ct = AVATAR_TYPES.get(ext, "application/octet-stream")
        body = fpath.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "private, max-age=60")
        self.end_headers()
        self.wfile.write(body)

    def _handle_avatar_post(self):
        # S4f10: base64-JSON upload, 1 MB decoded cap, magic-byte check.
        # No transcoding - the bytes are stored as-is (K80 10:51).
        u = self._need_user()
        if not u:
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length > AVATAR_BODY_MAX:
            self._json(413, {"error": "avatar too large (10 MB image cap)"})
            return
        try:
            body = self._read_body()
            if body is None:
                return
            try:
                body = json.loads(body)
            except Exception:
                self._json(400, {"error": "invalid JSON body"})
                return
            b64 = body.get("image")
            if not isinstance(b64, str):
                raise ValueError
            raw = base64.b64decode(b64, validate=True)
        except Exception:
            self._json(400, {"error": "image must be base64-encoded bytes"})
            return
        if not (1 <= len(raw) <= AVATAR_MAX):
            self._json(400, {"error": "avatar must be 1 byte - 10 MB after decode"})
            return
        ext = _avatar_ext(raw)
        if ext is None:
            self._json(400, {"error": "unrecognized image type (PNG, JPEG, GIF, or WebP only)"})
            return
        AVATAR_DIR.mkdir(parents=True, exist_ok=True)
        final = AVATAR_DIR / (u["username"] + "." + ext)
        for old in AVATAR_DIR.glob(u["username"] + ".*"):
            if old.name != final.name and old.suffix.lstrip(".").lower() in AVATAR_EXTS:
                try:
                    old.unlink()
                except OSError:
                    pass
        tmp = AVATAR_DIR / (u["username"] + "." + ext + ".tmp")
        tmp.write_bytes(raw)
        os.replace(tmp, final)
        try:
            os.chmod(final, 0o644)
        except OSError:
            pass
        log.info("avatar set: %s -> %s (%d bytes)", u["username"], ext, len(raw))
        self._json(200, {"ok": True, "ext": ext, "bytes": len(raw)})

    def _handle_avatar_reset(self):
        # S4f10: back to the house default face. Idempotent.
        u = self._need_user()
        if not u:
            return
        removed = 0
        if AVATAR_DIR.is_dir():
            for old in AVATAR_DIR.glob(u["username"] + ".*"):
                if old.suffix.lstrip(".").lower() in AVATAR_EXTS:
                    try:
                        old.unlink()
                        removed += 1
                    except OSError:
                        pass
        self._json(200, {"ok": True, "removed": removed})

    def _handle_cairnfiles(self):
        # patch34 (K80 W2 2026-10-06): NOIR Files — the per-chat file space
        # behind the "Chat files" attach drawer. Ops: list / mkdir / rmdir /
        # delete. folder is a LOGICAL column on attachments; disk layout stays
        # flat (uploads/<conv>/<stored_name>) so serve, quota, orphan prune,
        # and F22 export keep working exactly as built. Ownership is
        # _conv_owner — the same posture as attachment-get, guest isolation
        # included. NOTE (by design): delete removes the bytes for real — an
        # older message that referenced this attachment loses its preview.
        u = self._need_user()
        if not u:
            return
        raw = self._read_body()
        if raw is None:
            return
        try:
            body = json.loads(raw)
        except Exception:
            self._json(400, {"error": "invalid JSON body"})
            return
        if not isinstance(body, dict):
            self._json(400, {"error": "invalid JSON body"})
            return
        cid_in = body.get("conversation_id", "")
        if not isinstance(cid_in, str) or not _valid_conv_id(cid_in):
            self._json(400, {"error": "invalid conversation_id"})
            return
        if not self._conv_owner(cid_in, u["username"]):
            self._json(404, {"error": "not found"})
            return
        op = str(body.get("op") or "list")
        if op == "list":
            with sqlite3.connect(DB_PATH) as db:
                rows = db.execute(
                    "SELECT id, name, folder, mime, size, kind, ts FROM attachments"
                    " WHERE conv_id=? ORDER BY ts DESC LIMIT 500", (cid_in,)).fetchall()
                expl = db.execute("SELECT folder FROM conv_folders WHERE conv_id=?",
                                  (cid_in,)).fetchall()
            files = [{"id": r[0], "name": r[1], "folder": r[2] or "",
                      "mime": r[3] or "", "size": r[4], "kind": r[5] or "binary",
                      "ts": r[6]} for r in rows]
            seen = set()
            for f in files:
                if f["folder"]:
                    segs = f["folder"].split("/")
                    for i in range(1, len(segs) + 1):
                        seen.add("/".join(segs[:i]))
            for r in expl:
                if r[0]:
                    fsegs = r[0].split("/")
                    for i in range(1, len(fsegs) + 1):
                        seen.add("/".join(fsegs[:i]))
            self._json(200, {"files": files, "folders": sorted(seen)})
            return
        fold = _safe_att_folder(body.get("folder"))
        if op == "mkdir":
            if not fold:
                self._json(400, {"error": "folder name required"})
                return
            with sqlite3.connect(DB_PATH) as db:
                db.execute("INSERT OR IGNORE INTO conv_folders (conv_id, folder, user_id, ts)"
                           " VALUES (?,?,?,?)", (cid_in, fold, u["username"], time.time()))
                db.commit()
            self._json(200, {"ok": True, "folder": fold})
            return
        if op == "rmdir":
            if not fold:
                self._json(400, {"error": "folder name required"})
                return
            with sqlite3.connect(DB_PATH) as db:
                for r in db.execute("SELECT DISTINCT folder FROM attachments WHERE conv_id=?",
                                    (cid_in,)).fetchall():
                    v = r[0] or ""
                    if v == fold or v.startswith(fold + "/"):
                        self._json(400, {"error": "folder not empty"})
                        return
                db.execute("DELETE FROM conv_folders WHERE conv_id=? AND folder=?",
                           (cid_in, fold))
                db.commit()
            self._json(200, {"ok": True, "folder": fold})
            return
        if op == "delete":
            aid_in = body.get("id")
            if not isinstance(aid_in, str) or not aid_in:
                self._json(400, {"error": "id required"})
                return
            with sqlite3.connect(DB_PATH) as db:
                row = db.execute(
                    "SELECT conv_id, stored_name, CASE WHEN source='sync' THEN 0 ELSE size END, user_id"
                    " FROM attachments WHERE id=? AND conv_id=?", (aid_in, cid_in)).fetchone()
                if not row:
                    self._json(404, {"error": "not found"})
                    return
                db.execute("BEGIN IMMEDIATE")
                try:
                    db.execute("DELETE FROM attachments WHERE id=?", (aid_in,))
                    _quota_release(db, row[3] or u["username"], int(row[2] or 0))
                    db.commit()
                except sqlite3.Error:
                    db.execute("ROLLBACK")
                    self._json(500, {"error": "could not delete"})
                    return
            try:
                _fp = _att_path(row[0], row[1])
                if _fp.is_file():
                    _fp.unlink()
            except OSError:
                log.warning("patch34: attachment %s row deleted, bytes still on disk", aid_in)
            log.info("patch34: %s deleted attachment %s from %s", u["username"], aid_in, cid_in)
            self._json(200, {"ok": True})
            return
        self._json(400, {"error": "unknown op"})

    def _handle_attachment_get(self, att_id, username):
        """P3.2: serve an attachment (GUI thumbnails, downloads). DB-lookup only — no raw paths."""
        with sqlite3.connect(DB_PATH) as db:
            row = db.execute(
                "SELECT conv_id, name, stored_name, mime FROM attachments WHERE id=?",
                (att_id,)).fetchone()
        if not row:
            self._json(404, {"error": "not found"})
            return
        if not self._conv_owner(row[0], username):
            self._json(404, {"error": "not found"})
            return
        fpath = _att_path(row[0], row[2])
        if not fpath.is_file():
            self._json(404, {"error": "file missing on disk"})
            return
        # V20/T-B21 (0.6x): streamed. This used to read_bytes() the whole
        # file into RAM. Now opened once with O_RDONLY|O_NOFOLLOW (a
        # symlinked stored_name is a 404, same posture as upload
        # hardening), Content-Length from fstat (never the DB row - sizes
        # drift), magic sniffed from the first 32 bytes, then rewound and
        # served in 64KB chunks. P1-C/F4 still rules: inline is earned by
        # MAGIC BYTES, raster only - everything else downloads as a dumb
        # octet-stream file. nosniff can only enforce the declared type;
        # here WE pick the type from the bytes.
        try:
            _fd = os.open(str(fpath), os.O_RDONLY | os.O_NOFOLLOW)
        except OSError:
            self._json(404, {"error": "file missing on disk"})
            return
        try:
            with os.fdopen(_fd, "rb") as _f:
                _fd = -1
                _size = os.fstat(_f.fileno()).st_size
                _snip = _avatar_ext(_f.read(32))
                _sniff_mime = {"png": "image/png", "jpg": "image/jpeg",
                               "gif": "image/gif", "webp": "image/webp"}.get(_snip)
                self.send_response(200)
                self.send_header("Content-Type", _sniff_mime or "application/octet-stream")
                self.send_header("Content-Length", str(_size))
                disp = "inline" if _sniff_mime else "attachment"
                self.send_header("Content-Disposition", '%s; filename="%s"' % (disp, _cd_filename(row[1])))  # P1-E/J: THE live sink (name is data-derived)
                self.end_headers()
                _f.seek(0)
                while True:
                    _b = _f.read(65536)
                    if not _b:
                        break
                    self.wfile.write(_b)
        except (BrokenPipeError, ConnectionResetError):
            pass  # client walked off mid-download; not a server fault
        finally:
            if _fd != -1:
                try:
                    os.close(_fd)
                except OSError:
                    pass

    # ─── S4f7: full account export + archive import ───────────────────────────
    def _handle_export_all(self):
        """S4f7: GET /api/export/all - every conversation of the calling user as
        one .cairn archive (Agora-v4 compatible). API keys are never included."""
        u = self._need_user()
        if not u:
            return
        try:
            tmp, stats, fname = _build_cairn_export(u["username"])
        except Exception:
            log.exception("Export all failed for %s", u["username"])
            self._json(500, {"error": "export failed"})
            return
        try:
            size = os.path.getsize(tmp)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", 'attachment; filename="%s"' % _cd_filename(fname))  # P1-E/J
            self.end_headers()
            with open(tmp, "rb") as f:
                shutil.copyfileobj(f, self.wfile)
            log.info("Export all: user=%s convs=%d msgs=%d atts=%d size=%d missing=%d",
                     u["username"], stats["conversations"], stats["messages"],
                     stats["attachments"], size, stats["missing_files"])
        except Exception:
            log.exception("Export all stream failed for %s", u["username"])
        finally:
            Path(tmp).unlink(missing_ok=True)

    def _read_raw_import(self, cap):
        """PATCH28/U19: stream a raw POST body to a 0600 temp file in the state
        dir. Returns the path on success; returns None AFTER answering
        (413/400/500). Nothing is buffered whole in RAM - that is the whole
        point of this door. Chunked reads ride the handler socket timeout per
        gap, so a stalled upload dies cleanly instead of pinning a thread."""
        import tempfile as _p28_tf
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            length = 0
        if length < 4 or length > cap:
            self._json(413, {"error": "raw archive must be between 4 B and %d MB" % (cap // 1048576)})
            return None
        _fd, _p = _p28_tf.mkstemp(prefix="import-raw-", dir=str(Path(DB_PATH).parent))
        # AUDIT/F3: same wall-clock budget _read_body gives every other body
        # (R10-02: 30 s + a 64 KiB/s floor). The per-recv idle timeout alone
        # let one byte every few minutes hold this worker and its temp file.
        _deadline_arm(self.connection, 30.0 + length / 65536.0)
        try:
            _left = length
            with os.fdopen(_fd, "wb") as _f:
                while _left > 0:
                    _buf = self.rfile.read(min(1048576, _left))
                    if not _buf:
                        break
                    _f.write(_buf)
                    _left -= len(_buf)
            _deadline_disarm(self.connection)
            if _left != 0:
                os.unlink(_p)
                # AUDIT/F3: a short body almost always means the client hung
                # up, and answering a dead socket raised BrokenPipe INTO the
                # except below - which logged a traceback, tried to answer
                # again, and raised a second one out of do_POST. A closed tab
                # is not an incident: answer if anyone is listening, then go.
                self.close_connection = True
                try:
                    self._json(400, {"error": "upload truncated mid-body"})
                except OSError:
                    pass
                return None
            return _p
        except Exception:
            _deadline_disarm(self.connection)
            log.exception("Raw import upload failed")
            try:
                os.unlink(_p)
            except OSError:
                pass
            self.close_connection = True
            try:
                self._json(500, {"error": "upload failed"})
            except OSError:
                pass
            return None
    def _handle_import(self):
        """S4f7: POST /api/import {name, data(b64), restore} - detect and import a
        Noir/Agora (.cairn/.agora), ChatGPT, Claude, Kai, or Kate archive into the caller's
        own account. restore (memory + system prompt + settings) writes instance
        identity state: this instance's principal (DAEMON_OWNER) only."""
        u = self._need_user()
        if not u:
            return
        # PATCH28/U19: two transport doors, one importer. The JSON door (the
        # long-standing default: base64 inside a JSON POST) is behaviorally
        # UNTOUCHED. The raw door (client streams the file bytes as the body
        # with header X-Noir-Raw: 1) lands in a 0600 temp file and the ZIP
        # opens from disk - a 634 MB .agora cannot be base64'd in a phone
        # browser and must not be buffered whole here either. Restore flags
        # ride headers on this door (X-Noir-Restore / X-Noir-Restore-Identity).
        body = None
        raw = None
        raw_path = None
        # AUDIT/F3: the raw door's ceilings (4 GB on the wire, 1 GB per member,
        # 3 GB declared) were sized for the OWNER's own 634 MB archive, but the
        # door stood open at those sizes to every signed-in account - and the
        # importer reads conversations.json whole. One resident could park
        # gigabytes of temp file in the state dir or walk the daemon into the
        # OOM killer. Staff keep the big door; everyone else streams through it
        # at the same 64 MB / 400 MB limits the JSON door always had.
        _raw_big = (u["username"] == DAEMON_OWNER or (u["role"] or "") in ("owner", "admin"))
        if _hdr_any(self.headers, "X-Noir-Raw", "X-Cairn-Raw") == "1":
            raw_path = self._read_raw_import(IMPORT_RAW_MAX if _raw_big else IMPORT_MAX_BYTES)
            if raw_path is None:
                return   # helper already answered (413/400/500)
        else:
            try:
                length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                length = 0
            if length > IMPORT_BODY_MAX:
                self._json(413, {"error": "archive too large (64 MB decoded cap)"})
                return
            body = self._json_object_body(IMPORT_BODY_MAX)
            if body is None:
                # P1-C/F1: the helper already answered (400/413) - early return.
                return
            data = body.get("data")
            if not isinstance(data, str) or not data:
                self._json(400, {"error": "data (base64) required"})
                return
            try:
                raw = base64.b64decode(data, validate=True)
            except Exception:
                self._json(400, {"error": "invalid base64 data"})
                return
            if len(raw) > IMPORT_MAX_BYTES:
                self._json(413, {"error": "archive too large (64 MB decoded cap)"})
                return
        restore = bool((body or {}).get("restore")) or _hdr_any(self.headers, "X-Noir-Restore", "X-Cairn-Restore") == "1"
        if restore and u["username"] != DAEMON_OWNER:
            self._json(403, {"error": "restore (memory + system prompt + settings) is for this instance's principal only"})
            return
        # P1-D/B2 (round-3 audit): identity (memory + system prompt) split
        # from settings restore - its own flag, its own principal gate.
        # U21 (patch36): secrets import is its OWN door — opt-in, principal-only.
        import_secrets = bool((body or {}).get("import_secrets")) or _hdr_any(self.headers, "X-Noir-Import-Secrets", "X-Cairn-Import-Secrets") == "1"
        if import_secrets and u["username"] != DAEMON_OWNER:
            self._json(403, {"error": "secrets import is for this instance's principal only"})
            return
        restore_identity = bool((body or {}).get("restore_identity")) or _hdr_any(self.headers, "X-Noir-Restore-Identity", "X-Cairn-Restore-Identity") == "1"
        if restore_identity and u["username"] != DAEMON_OWNER:
            self._json(403, {"error": "identity restore (memory + system prompt) is for this instance's principal only"})
            return
        fmt = None
        zf = None
        chatgpt_convs = None
        claude_convs = None
        kai = None
        native_records = None
        try:
            if raw_path is None:
                magic = raw[:16]
            else:
                with open(raw_path, "rb") as uploaded:
                    magic = uploaded.read(16)
            if magic == b"SQLite format 3\x00":
                if raw_path is not None:
                    with open(raw_path, "rb") as uploaded:
                        raw = uploaded.read(IMPORT_MAX_BYTES + 1)
                    if len(raw) > IMPORT_MAX_BYTES:
                        self._json(413, {"error": "SQLite snapshot exceeds 64 MB; export an .agora backup"})
                        return
                fmt, v = "agora-sqlite", 6
                native_records = _agora_room_records(raw)
            elif magic[:4] == b"PK\x03\x04" or (raw_path is not None and magic.lstrip(b"\xef\xbb\xbf \t\r\n")[:1] not in (b"{", b"[")):
                zf = zipfile.ZipFile(raw_path) if raw_path is not None else zipfile.ZipFile(io.BytesIO(raw))
                names = zf.namelist()
                if len(names) != len(set(names)):
                    self._json(400, {"error": "archive contains duplicate member names"})
                    return
                # P1-B (audit): expansion caps. They trust the ZIP's declared
                # sizes - which is the point: a bomb must DECLARE its intent
                # before a single byte inflates. Real streaming deflate bombs
                # that lie about size get cut off by the 64 MB decoded cap.
                _zi = zf.infolist()
                if len(_zi) > 5000:
                    self._json(400, {"error": "archive has too many members"})
                    return
                _zc_m, _zc_t = ((IMPORT_RAW_MEMBER_MAX, IMPORT_RAW_TOTAL_MAX)
                                if (raw_path is not None and _raw_big)  # AUDIT/F3
                                else (64 * 1024 * 1024, 400 * 1024 * 1024))
                if (sum(i.file_size for i in _zi) > _zc_t
                        or any(i.file_size > _zc_m for i in _zi)):
                    self._json(400, {"error": "archive expands too large"})
                    return
                if "manifest.json" in names:
                    try:
                        man = json.loads(zf.read("manifest.json"))
                        v = int(man.get("agora_export_version", 0))
                    except Exception:
                        v = 0
                    if 1 <= v <= 6:
                        fmt = "cairn"
                    else:
                        self._json(400, {"error": "unsupported archive version %s (need 1-6)" % v})
                        return
                if fmt is None:
                    cg = [n4 for n4 in names if re.fullmatch(r"conversations(-\d+)?\.json", n4)]
                    if cg:
                        fmt = "chatgpt"
                        convs = []
                        for n4 in cg:
                            d = json.loads(zf.read(n4).decode("utf-8", "replace"))
                            convs.extend(d if isinstance(d, list) else [d])
                        chatgpt_convs = convs
                    else:
                        for n4 in names:
                            if not n4.endswith(".json"):
                                continue
                            try:
                                d = json.loads(zf.read(n4).decode("utf-8", "replace"))
                            except Exception:
                                continue
                            items = d if isinstance(d, list) else [d]
                            if any(isinstance(x, dict) and "chat_messages" in x for x in items):
                                fmt = "claude"
                                claude_convs = items
                                break
            else:
                if raw_path is not None:
                    if os.path.getsize(raw_path) > KAI_JSON_MAX:
                        self._json(413, {"error": "a JSON export can have at most 256 MB"})
                        return
                    raw = Path(raw_path).read_bytes()
                raw_text = raw.decode("utf-8-sig", "replace")
                d = None
                try:
                    d = json.loads(raw_text)
                except Exception:
                    d = None
                if isinstance(d, list) and d and all(isinstance(x, dict) for x in d):
                    if any("mapping" in x for x in d):
                        fmt = "chatgpt"
                        chatgpt_convs = d
                    elif any("chat_messages" in x for x in d):
                        fmt = "claude"
                        claude_convs = d
                elif isinstance(d, dict):
                    if "mapping" in d:
                        fmt = "chatgpt"
                        chatgpt_convs = [d]
                    elif "chat_messages" in d:
                        fmt = "claude"
                        claude_convs = [d]
                    elif _is_kate_export(d):
                        try:
                            fmt, kai = "kate", _kate_to_kai(d)
                        except ValueError as ve:
                            self._json(400, {"error": str(ve)})
                            return
                    elif _is_kai_export(d):
                        fmt, kai = "kai", d
            if fmt is None:
                self._json(400, {"error": "unrecognized archive (expected .cairn/.agora, Agora SQLite snapshot, ChatGPT, Claude, Kai or Kate export)"})
                return
            if fmt in ("cairn", "agora-sqlite"):
                try:
                    stats, restored = _import_cairn_archive(
                        zf, u["username"], restore, restore_identity, import_secrets,
                        version=v, native_records=native_records,
                    )
                except QuotaExceeded as qe:
                    # A5/V10 (round-9): import output now rides the V15 quota
                    # ledger; a refusal is the same 507 the upload path gives.
                    self._json(507, {"error": str(qe)})
                    return
                except ValueError as ve:
                    # P1-F/P: a parsed-but-malformed archive (duplicate top-level
                    # keys, unreadable members) is a client error, not a 500.
                    log.info("Import rejected for %s: %s", u["username"], str(ve)[:200])
                    self._json(400, {"error": "malformed archive: %s" % str(ve)[:200]})
                    return
            elif fmt == "chatgpt":
                stats = _import_chatgpt(chatgpt_convs or [], u["username"])
                restored = False
            elif fmt in ("kai", "kate"):
                try:
                    stats = _import_kai(kai, u["username"], restore_identity, fmt.capitalize())
                except QuotaExceeded as qe:
                    self._json(507, {"error": str(qe)})
                    return
                restored = stats["identity_restored"]
            else:
                stats = _import_claude(claude_convs or [], u["username"])
                restored = False
            log.info("Import: user=%s format=%s convs=%d msgs=%d atts=%d restore=%s restored=%s",
                     u["username"], fmt, stats["conversations"], stats["messages"],
                     stats["attachments"], restore, restored)
            self._json(200, {"ok": True, "format": fmt, "conversations": stats["conversations"],
                             "messages": stats["messages"], "attachments": stats["attachments"],
                             "restored": restored,
                             "branches_messages_omitted": stats.get("branches_messages_omitted", 0),
                             "settings_keys_changed": stats.get("settings_keys_changed", []),
                             "identity_restored": stats.get("identity_restored", False),
                             "memories": stats.get("memories", 0), "left_out": stats.get("left_out", [])})
        except zipfile.BadZipFile:
            self._json(400, {"error": "not a valid ZIP archive"})
        except Exception:
            log.exception("Import failed for %s", u["username"])
            self._json(500, {"error": "import failed"})
        finally:
            if native_records is not None:
                native_records.close()
            if zf is not None:
                try:
                    zf.close()
                except Exception:
                    pass
            if raw_path is not None:
                try:
                    os.unlink(raw_path)
                except OSError:
                    pass

    def _handle_export(self, path, username):
        base, _, query = path.partition("?")
        fmt = urllib.parse.parse_qs(query).get("fmt", ["md"])[0]
        if fmt not in ("md", "json"):
            self._json(400, {"error": "fmt must be md or json"}); return
        if not (base.startswith("/api/conversations/") and base.endswith("/export")):
            self._json(400, {"error": "bad path"}); return
        conv_id = base[len("/api/conversations/"):-len("/export")]
        with sqlite3.connect(DB_PATH) as db:
            db.row_factory = sqlite3.Row
            c = db.execute("SELECT id, title, created_at, updated_at, user_id, guest_id FROM conversations WHERE id=?", (conv_id,)).fetchone()
            # C03 (0.6v): defense-in-depth - role=guest cannot reach export
            # today (_share_path_allowed), but this fence will not rely on that.
            if not c or c["user_id"] != username or not self._guest_can_conv(username, c["guest_id"]):
                self._json(404, {"error": "conversation not found"}); return
            rows = db.execute("SELECT role, content, ts, attachments FROM messages WHERE conv_id=? AND role IN ('user','assistant') AND content IS NOT NULL AND content != '' ORDER BY ts, rowid", (conv_id,)).fetchall()  # U37a2
        if fmt == "json":
            # P1-I/B05 (round-9 audit): sqlite3.Row refuses item assignment,
            # and the old except-pass SWALLOWED that TypeError - exported
            # "attachments" rode out as a raw string where every JSON reader
            # expects an array. Convert to dict FIRST, then parse honestly.
            msgs_exp = []
            for r in rows:
                d = dict(r)
                if d.get("attachments"):
                    try:
                        d["attachments"] = json.loads(d["attachments"])
                    except Exception:
                        pass
                msgs_exp.append(d)
            # V25 (0.6w): guest_id is internal visit linkage - the JSON export
            # is a response too, so the conversation row is stripped to public
            # columns before it leaves. The auth check above still reads
            # c["guest_id"] from the untouched row.
            _c_pub = dict(c)
            _c_pub.pop("guest_id", None)
            out = json.dumps({"conversation": _c_pub, "messages": msgs_exp}, indent=2)
            ct = "application/json"; ext = "json"
        else:
            _who_a = _registry_agent_name(username) or "Assistant"  # dynbrand: exports carry the agent's real name
            lines = ["# " + (c["title"] or _who_a + " conversation"), "", "Exported " + time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()), ""]
            for r in rows:
                who = _who_a if r["role"] == "assistant" else "You"  # P3.3: per-user display names
                lines.append("## " + who); lines.append(""); lines.append(r["content"])
                atts_exp = []
                if r["attachments"]:
                    try:
                        for a in json.loads(r["attachments"]):
                            atts_exp.append('%s (%s, %s B)' % (a.get("name", "file"), a.get("mime"), a.get("size", 0)))
                    except Exception:
                        pass
                if atts_exp:
                    lines.append(""); lines.append("[attached: " + ", ".join(atts_exp) + "]")
                lines.append("")
            out = chr(10).join(lines)
            ct = "text/markdown; charset=utf-8"; ext = "md"
        body = out.encode()
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Disposition", 'attachment; filename="' + _cd_filename("cairn-" + conv_id[:8] + "." + ext) + '"')  # P1-E/J
        self.end_headers()
        self.wfile.write(body)

    def _v1_authorized(self):
        """Use the same owner credentials and rate limit for the OpenAI-compatible routes."""
        # P1-A/H1 (pass-1 F-1 + both external audits; K80 ruling 2026-09-22):
        # this door had no lock. Now either the daemon owner's own session
        # passes, or Authorization: Bearer <v1_token> matching the owner's
        # write-only v1_token setting. The token IS owner-level access BY
        # DESIGN - this endpoint answers with the owner's model config and
        # identity - so hand it only to apps you trust to be you. No token
        # set = owner sessions only. hmac.compare_digest, never ==.
        _vu = self._auth_user()
        _vsess = bool(_vu and _vu["role"] == "owner" and _vu["status"] == "active")
        _vwant = (get_setting("v1_token", "", DAEMON_OWNER) or "").strip()
        _vhdr = self.headers.get("Authorization", "") or ""
        _vbear = _vhdr[7:].strip() if _vhdr.lower().startswith("bearer ") else ""
        # The token is owner-level access, so its bucket is a first-class
        # limiter: 10 guesses per IP per minute, refilling at 10/min. Checked
        # before the compare (an exhausted bucket is not told whether its
        # bearer was right) and charged on failures only, so a correct token
        # and a logged-in owner never trip it.
        _vbucket = "v1auth|" + _client_ip(self)
        if not _vsess and _vwant and not _rate_allow(_vbucket, 10, 10, peek=True):
            self._json(429, {"error": {"message": "Too many failed /v1 attempts from this "
                "network. Try again in a minute.", "type": "rate_limit_error",
                "code": "rate_limit_exceeded"}})
            return False
        if not (_vsess or (_vwant and _vbear and
                           hmac.compare_digest(str(_vwant).encode("utf-8", "ignore"),
                                               str(_vbear).encode("utf-8", "ignore")))):
            if not _vsess:
                _rate_allow(_vbucket, 10, 10)
            # P1-C/F9 (round-2 audit): compare_digest raises TypeError on
            # non-ASCII str and headers decode as latin-1 - an ANON bearer
            # header with one smart quote used to kill the handler thread
            # with no response at all. Compare bytes; bytes have no opinions.
            self._json(401, {"error": {"message": "Unauthorized: send "
                "'Authorization: Bearer <v1 token>' (owner sets it in "
                "Settings > Session) or sign in.", "type": "authentication_error",
                "code": "invalid_api_key"}})
            return False
        return True

    def _handle_openai_compat(self):
        """OpenAI-compatible endpoint for phone apps."""
        if not self._v1_authorized():
            return
        body = self._json_object_body()
        if body is None:
            return
        messages = body.get("messages", [])
        if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
            self._json(400, {"error": {"message": "messages must be a list of objects",
                                       "type": "invalid_request_error"}})
            return
        # S4e: /v1 has no user context - resolve the daemon owner's config.
        # No key = OAI-style 503 so phone apps can show their own error card.
        model_cfg, model_err = model_config(DAEMON_OWNER)
        if model_cfg is None:
            self._json(503, {"error": {"message": model_err, "type": "server_error",
                                       "code": "api_key_not_configured"}})
            return

        # Prepend a system prompt if the caller sent none.
        # AUDIT/G9 (Mara behaviour change, K80 ruling 2026-11-11): MINIMAL by
        # default - V1_MINIMAL_PROMPT. The owner's full prompt (persona, memory
        # files, selected skills) reaches this door only when the operator opted
        # in at root scope with NOIR_V1_IDENTITY=full, because that choice means
        # "a bearer token may read my identity files". An app supplying its own
        # system message replaces this either way, unchanged.
        if not any(m.get("role") == "system" for m in messages):
            messages.insert(0, {"role": "system", "content": _v1_system_prompt()})

        # P3.3 S2: /v1 has no user context - fall back to the daemon owner's row.
        model = get_setting("model", DEFAULT_MODEL, DAEMON_OWNER)
        try:
            # P1-C/F9 (round-2 audit): mirror the max_tokens clamp below; a
            # string temperature is a 400 now, not a dead handler thread.
            temperature = max(0.0, min(2.0, float(body.get(
                "temperature", get_setting("temperature", DEFAULT_TEMPERATURE, DAEMON_OWNER)))))
        except (TypeError, ValueError):
            self._json(400, {"error": {"message": "invalid temperature",
                                       "type": "invalid_request_error"}})
            return
        try:
            max_tokens = int(body.get("max_tokens", get_setting("max_tokens", DEFAULT_MAX_TOKENS, DAEMON_OWNER)))
        except (TypeError, ValueError):
            max_tokens = int(DEFAULT_MAX_TOKENS)
        max_tokens = max(1, min(max_tokens, 2000000))  # P1-A: clamp caller absurdity
        stream = body.get("stream", False)

        payload = {
            "model": model,
            "messages": messages,
            "stream": stream,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        # S4e: the provider layer builds the request (native Anthropic gets
        # its own body + headers).
        try:
            req = build_model_request(model_cfg, payload)
        except SpendingLimit as e:
            self._json(429, {"error": {"message": str(e), "type": "insufficient_quota", "code": "insufficient_quota"}})
            return

        if stream:
            told = None
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            try:
                with _provider_urlopen(model_cfg, req, timeout=120) as resp:  # P1-C/F2
                    if model_cfg["native"]:
                        for chunk in iter_anthropic_chunks(resp):
                            told = _usage_read(chunk.get("usage"), told)
                            out = anthropic_chunk_to_sse(chunk)
                            if out:
                                self.wfile.write(out)
                                self.wfile.flush()
                    else:
                        for line in resp:
                            if b'"usage"' in line and line.startswith(b"data:"):
                                try:
                                    told = _usage_read(json.loads(line[5:]).get("usage"), told)
                                except (ValueError, AttributeError):
                                    pass
                            self.wfile.write(line)
                            self.wfile.flush()
                    self.wfile.write(b"data: [DONE]\n\n")
                _usage_add(None, told, None, model_cfg["username"], model_cfg, model)
            except urllib.error.HTTPError as e:
                _reason = _model_error_reason(e, model_cfg)
                log.error("OpenAI-compat upstream HTTP %s%s", e.code, _reason[:200])
                try:
                    self.wfile.write(("data: " + json.dumps({"error": f"upstream HTTP {e.code}{_reason}"}) + "\n\n").encode())
                except Exception:
                    pass
            except Exception as e:
                log.exception("OpenAI-compat upstream stream failed")
                try:
                    self.wfile.write(("data: " + json.dumps({"error": f"upstream failure: {e}"}) + "\n\n").encode())
                except Exception:
                    pass
        else:
            try:
                with _provider_urlopen(model_cfg, req, timeout=120) as resp:  # P1-C/F2
                    result = json.loads(_p1h_read(resp, _P1H_PROVIDER_BODY_CAP, "openai-compat"))  # P1-H/W
                    _usage_note(model_cfg, model, result.get("usage") if isinstance(result, dict) else None)
                    if model_cfg["native"]:
                        result = _anthropic_to_oai(result)
            except urllib.error.HTTPError as e:
                _reason = _model_error_reason(e, model_cfg)
                log.error("OpenAI-compat upstream HTTP %s%s", e.code, _reason[:200])
                self._json(502, {"error": {"message": f"Upstream error: HTTP {e.code}{_reason}", "type": "upstream_error", "status": e.code}})
                return
            except Exception as e:
                log.exception("OpenAI-compat upstream request failed")
                self._json(502, {"error": {"message": f"Upstream request failed: {e}", "type": "upstream_error"}})
                return
            self._json(200, result)
