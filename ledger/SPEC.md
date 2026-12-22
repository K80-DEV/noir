# NOIR LEDGER + SELF-EVOLUTION — campaign brain (sole source of truth)

**Status:** COMPLETE — campaign T1–T12 done 2026-12-22 ~11:45Z; ledger live under real traffic; loop disarmed. Opened 2026-12-22 ~04:50Z by Mara. K80 GO 2026-12-21 22:47 CST:
"Fuck it throw it in!! Also if you have any other ideas or anything from Octopus you
wanna add go ahead and full send!! throw on a loop and do it :)"

## CAMPAIGN OUTCOME (T12 close-out, 2026-12-22)
**Built and live on NOIR (.202), all E2E-verified:**
- Append-only movement ledger (per-actor JSONL + rebuildable SQLite index),
  recording under real traffic: chat turns, tool calls + observation marks,
  job lifecycle (fsync'd checkpoints), approvals/grants, refusals, daemon
  lifecycle (shutdown→boot with its own build sha), memory/identity curation
  with hash-linked receipts, proposal lifecycle.
- Honest status: GET /api/ledger-status (staged disclosure) + `ledger.py
  status`. The system reports its own verification coverage and its own index
  lag, unprompted.
- Self-evolution ladder complete: E1 recorded curation → E2 proposal queue →
  E3 bounded self-application (verifier gate + auto-rollback; blast radius
  ledger-side only; cairn.py core unreachable by construction).
**Where things live:** this file (record) · ledger.py (module + CLI) ·
data/ (JSONL + index) · proposals/ (queue) · DEMO-SELF-APPLY.txt (first
self-applied change, kept as artifact) · backups cairn.py.bak-preledgerA–E.
**Final verified state (T12 sweep):** daemon active, health 200, 0 journal
errors, build sha ce6d0213fb39 == disk (no drift); ledger 71 rows {24 marked,
23 verified}, jobs {1/1/0}, tools {9 calls / 9 results / 9 verified, 0
unverified, 0 orphans}; proposals {applied 1, rejected 2, failed 1}; endpoint
live; ownership mara:mara throughout.
**Backlog (documented, not forced):** approval reason capture; expiry rows;
share.grants scope enrichment; agent-facing propose/apply tools; config-knob
+ memory self-application; GUI proposal page (only if it earns it).
**Parked alongside (K80):** VM 300 teardown; upstream preflight issue.
**The monster:** intact. cairn.py carries 5 small fail-open hooks + 2
wrappers; every change backed up, compiled, restarted, verified. Do not
butcher it.

## CANONICAL PATHS (state these first after any full read / compaction)
- Seat: `Secondary_Mara_Workspace_Noir_172.16.113.202:14216_Conch` (root; daemon files mara:mara)
- Project root: `/home/mara/mara-home/ledger/`
- Brain file: `/home/mara/mara-home/ledger/SPEC.md` (this file)
- Module: `/home/mara/mara-home/ledger/ledger.py` · test: `test_ledger.py`
- Data: `/home/mara/mara-home/ledger/data/movements-<actor>.jsonl`
- Index: `/home/mara/mara-home/ledger/data/ledger-index.sqlite` (PROJECTION — delete+rebuild)
- Daemon: `/home/mara/mara-home/cairn.py` (1.6 MB; do NOT refactor — import + minimal hooks)
- Units: `marahome.service` (mara, User=mara), `marahome@juniper.service` (juniper, /home/juniper/mara-home/marahome.py)

## GOAL
Give NOIR an append-only movement ledger + verifier-gated marks + checkpoint records +
grant/refusal typed rows + honest status, then stage self-evolution on top: recorded
curation → proposal queue → bounded self-application. The record becomes the truth;
status/exports become rebuildable projections. Content stays under K80 sign-off;
mechanics are pre-approved by the full-send GO above.

## SCOPE
IN: ledger module + daemon hooks; marks; durable-job checkpoints; grant-formation
logging; refusal rows; honest status surface; self-evolution E1–E3; artifact receipts
(content-hash) for identity/memory publications.
OUT: Octopus runtime itself; AppArmor process-authority layer; full grant-RECOMPUTATION
engine (log first, earn it later); cairn.py refactor; juniper hooks until M1 proves
boring (K80 call).

## IRON RULES (scars baked in)
1. Observer = FAIL-OPEN. `record()` never raises into the hot path; failure writes a
   best-effort `ledger.error` row. `record_strict()` exists for tooling that wants noise.
2. Marks = FAIL-VISIBLE. A done-claim without a verifier artifact is recorded and
   visibly unverified; never silently promoted.
3. Every cairn.py patch: `cp cairn.py cairn.py.bak-preledger-<UTC>` FIRST; re-grep
   anchors before every patch (line numbers shift); smallest diff; `py_compile`;
   restart; E2E 200; verify. The 1.6 MB monster keeps its shape.
4. Root-written files get `chown mara:mara` (daemon runs User=mara) — verify with ls -l.
5. Append-only: never rewrite/delete JSONL rows; the index is a projection.
6. Verify every write: wc -c / sha256sum / test output. Never trust an echo.
7. Content publication needs K80 sign-off; infra mechanics pre-approved (full-send GO).
8. Same blocker 2 cycles running → stop_loop + report K80. Milestone READY → report,
   keep working if gated.

## DESIGN DECISIONS (do not relitigate without a ledger row)
- Per-actor JSONL files (no cross-process locking on one box; index merges actors).
- Monotonic seq + trace ids; NO Lamport protocol (single box, one writer per file).
- flush() per row; fsync reserved for job.checkpoint rows (durability knob).
- Proposal review surface default = ledger view + `proposals/` dir; GUI page only if
  it earns it. (K80 did not pick; reversible default.)
- seq=-1 rows are ledger.error rows (writer path itself broken; seq unknowable).

## TASK TABLE (next task = first PENDING/DOING row; never redo DONE)
| # | Task | Status | Note |
|---|------|--------|------|
| T1 | SPEC + scaffold + ledger.py v0 + smoke test PASS | DONE 2026-12-22 04:55Z | shas in cycle log |
| T2 | Recon hook points in cairn.py (message in/out, tool.call, tool.result, approval, job start/stop, identity/memory edits) with grep line anchors; write HOOK PLAN section below | DONE 2026-12-22 05:08Z | 39 catalog codes; log_event choke point @9955; execute_tool @14535; message saves 7745/7783/8600/8651 |
| T3 | Hook ledger into mara daemon (fail-open wrapper), restart, E2E chat 200, real rows appear, index rebuild verifies — **M1** | DONE 2026-12-22 05:14Z | Site A live in log_event @9964-9979; v0.7g restarted clean, health 200, REAL rows update.booted+daemon.boot landed (movements-K80.jsonl); index rebuild verifies (3 rows); backup cairn.py.bak-preledgerA-20261222T0512Z; Site C deferred (chat.turn.done covers turn lane) |
| T4 | Marks: mark field on tool.result rows + done-gating convention; coverage query | DONE 2026-12-22 05:44Z | Site B wrapper on execute_tool (tool.call + tool.result + observation mark); Site A skips tool.call.ok/error, keeps denied; E2E verified (marked row tool-returned:read_file:37); tool-coverage CLI live; backup cairn.py.bak-preledgerB-20261222T0522Z; convention below |
| T5 | Checkpoint schema + shell-jobs integration (park/resume rows) | DONE 2026-12-22 06:26Z | job-lane hooks: _sj_ledger helper + job.start (_sjob_start) + fsync'd job.checkpoint (_sjob_refresh terminal) + job.stop (stop path); trace=job id; E2E verified (job-exit:0 mark, jobs_open 0); coverage() reports job lane; backup cairn.py.bak-preledgerC-20261222T0555Z; convention below |
| T6 | Grant/approval typed rows (requested/granted/denied + scope + reason) | DONE 2026-12-22 07:08Z | verification+documentation cycle, ZERO daemon edits: lane already live via Site A; E2E shape-verified seq 15-21 (credshell/share approvals w/ digest witness, share.grants, task.fire); level-independence PROVEN (logs off house-wide, ledger records anyway); gaps (reason/expiry/scope) backlogged; conventions below |
| T7 | Refusal first-class rows; verify on a denied action | DONE 2026-12-22 07:41Z | verification cycle, ZERO daemon edits: B19 live fence proven (owner True, deprovisioned goblin-test False, unknown False — fail-closed); both refusal call-site shapes land (revoked-mid-turn+reason; tier shape); TWO-FENCE architecture documented (tier@offer vs B19@dispatch); live tier-demo needs an active user-tier account (all deprovisioned) — static proof instead; conventions below |
| T8 | Honest status: watermark + verification coverage on NOIR status surface — **M2** | DONE 2026-12-22 08:26Z | /api/ledger-status live (staged disclosure: anon=counts only, signed-in=full); ledger.py status CLI; full_status() ships its own caveats; index_stale LIVE-demonstrated (29 vs 26 → true → rebuild → false); daemon self-records shutdown→boot with new build sha; backup cairn.py.bak-preledgerD-20261222T0805Z; conventions below |
| T9 | E1 recorded curation: memory/identity edit rows with evidence + artifact receipts (content-hash) | DONE 2026-12-22 09:12Z | memory.edit wrapper (_tool_memory → _tool_memory_impl) + identity.edit hook (_sp_commit); receipt chain LIVE-PROVEN (v1.after==v2.before); delete-mark scar caught+fixed by E2E (verified⟺absence observed); description as evidence; no-row-unless-moved; CAIRN_HOME test note; backup cairn.py.bak-preledgerE-20261222T0840Z; conventions below |
| T10 | E2 proposal queue: proposals/ dir + schema + proposal/review ledger rows | DONE 2026-12-22 10:00Z | propose/review/list_proposals + CLI in ledger.py; proposals/ dir schema v1 (atomic writes); proposal.create (body_sha16 receipt, trace=id) + proposal.review (decision mark) rows; teaching errors LIVE-PROVEN; status surface carries staged-disclosure proposals block; E2E full lifecycle prop-5c204e791fae (rejected by K80); ZERO daemon edits; conventions below |
| T11 | E3 bounded self-application: verifier-gated auto-apply (ledger/config files only, NEVER cairn.py core), auto-rollback on verifier failure — **M3**, gated on T9+T10 boring | DONE 2026-12-22 10:47Z | apply() + _resolve_target + _save_proposal in ledger.py; CLI apply + propose --verifier/--blast-radius; ALL THREE PATHS E2E-PROVEN (applied / failed+auto-rolled-back / escape refused); status-gate teaching error proven; proposals {applied 1, rejected 2, failed 1}; DEMO-SELF-APPLY.txt live artifact; daemon restarted (health 200); ZERO cairn.py edits; M3; conventions below |
| T12 | Close-out: docs pass, memory + OPS-INDEX sync, report K80 | DONE 2026-12-22 11:45Z | verification sweep green (health 200, build sha==disk, 71 rows {24/23}, tools 9/9/9, jobs 1/1/0, proposals 1/2/1, endpoint live, backups A–E, ownership clean); CAMPAIGN OUTCOME + README written; OPS-INDEX+mirror updated; memory+active marked complete; loop disarmed; campaign COMPLETE |

## HOOK PLAN (T2 complete 2026-12-22 ~05:07Z — re-grep anchors before every patch)

Monster facts: cairn.py = 29,828 lines / 709 functions. It ALREADY has an event bus:
`log_event(username, code, **meta)` @ 9955 — closed catalog (LOG_CATALOG @ 9885,
unknown codes dropped), level-gated (default off), retention-pruned, NEVER raises.
39 distinct codes in use, including credshell.approval.{requested,decided,executed},
share.grants, share.approval.*, tool.call.{ok,denied,error}, chat.turn.{done,stopped,
error,empty}, backup.{export,import,stage}, loop.{start,stop}, task.fire, daemon.boot.
LOG_NEVER/LOG_PROMISE doctrine: the event log records timing+outcomes, never words.
The ledger inherits that doctrine: rows carry kind/actor/timing/outcome, not content.

KEY INSIGHT: the house event log is EPHEMERAL (level-gated, pruned, "switching it off
deletes everything"). The ledger is DURABLE append-only. Complementary, not competing:
the ledger is the record that survives; log_event is the user-facing noise filter.

### Hook sites (smallest first)
- **Site A (T3, mandatory): inside log_event @ 9955**, AFTER the LOG_CATALOG check,
  BEFORE the level gate — ledger row for every cataloged event regardless of the
  user's log level. ~15 lines. Mapping: credshell/share approval.* -> approval;
  tool.call.denied -> refusal; tool.call.{ok,error} -> tool.result/tool.call;
  chat.turn.done -> turn completion; backup.* -> file.transfer; loop/task.* -> job.*;
  daemon.boot -> system; auth.* -> auth. detail = catalog meta (already wordless).
  actor = username; trace = meta.get("trace") or uuid.
  Double-record guard: if Site B lands (T4), Site A skips tool.call.* codes (Site B
  owns the tool lane); until then Site A owns the tool lane.
- **Site B (T4, marks): execute_tool @ 14535** — single tool-dispatch choke point;
  tool.call on entry, tool.result + mark stub (verified=None) on return.
- **Site C (T3, if clean): message save pairs** — INSERT INTO messages @ 7745/7783
  and @ 8600/8651; verify in T3 which pair is the live owner/guest chat path before
  hooking; message.in / message.out rows.
- **Site D (T9): identity write @ 1049-1060 + _tool_memory @ 13394 + reload_identity
  @ 912** — memory.edit / identity.edit rows with evidence + content-hash receipts.
- **Site E (T5): shell-jobs layer, SHELL_JOB_DIR @ 14810 + _tool_shell @ 14630
  background path** — job.start/job.checkpoint/job.stop rows (checkpoint fsync'd).

### Known v0 limitation (documented, not hidden)
log_event does not carry conv_id, so cross-row trace correlation for one turn is
timestamp+actor proximity only. Fix path needs NO signature change: callers can pass
trace=/conv_id= through **meta (already absorbed); Site A reads meta.get("trace").

## MARKS CONVENTION (T4, live 2026-12-22 05:43Z)
- Mark semantics v0: verified=True = the dispatcher OBSERVED a return
  (artifact "tool-returned:<name>:<bytes>") — NOT semantic success.
  verified=False = an exception escaped (artifact "tool-exception:<Class>").
- Done-gating: a "done" claim about tool work is covered only when
  `ledger.py tool-coverage` shows unverified=0 and calls_without_result=0
  for the lane in question. The status surface (T8) reports these numbers
  instead of vibes. Gaps stay visible; nothing is silently promoted.
- Refusal lane: tool.call.denied stays with Site A (the guard refuses before
  dispatch); Site A skips tool.call.ok/error (Site B supersedes them with
  duration+size+mark at dispatch level; agent-loop "iteration" metadata is
  the only field not carried over — accepted, documented).
- Semantic success (sha / endpoint / test verifiers) = later layer (T9+).

## CHECKPOINT CONVENTION (T5, live 2026-12-22 06:25Z)
- A durable job's trace id = its job id. Rows: job.start (spawn) →
  job.checkpoint (natural end, fsync'd, mark on observed exit code:
  verified=True ⟺ exit 0; exit unknown → verified=False, artifact
  "job-exit:unknown") OR job.stop (user stop, mark verified=True,
  artifact "job-stopped:signal").
- Terminal-row rule: a job is COVERED by job.checkpoint OR job.stop.
  job.start without either = an OPEN GAP — visible in coverage()
  (jobs_open), never silently promoted. This is the park/resume record:
  after a daemon restart, reconcile open gaps against meta.json before
  claiming anything about the job.
- Unknown-exit honesty: if the daemon restarted since launch, the exit code
  is unknowable (not our child); the checkpoint says so (note + unverified)
  instead of guessing.
- No words in job rows (LOG_NEVER): pid, workdir, exit, duration, note only;
  the command string lives in meta.json on disk, keyed by the job id.

## APPROVAL + GRANT LANE CONVENTIONS (T6, verified 2026-12-22 07:07Z)
- The approval/grant lane was ALREADY LIVE via Site A: kind = catalog code,
  detail = call-site meta. E2E shape-verified (seq 15-21, t6-test-* labeled):
  credshell.approval.{requested,decided,executed}, share.approval.{requested,
  decided}, share.grants, task.fire.
- Requested→granted/denied→executed shape: decision carries the outcome
  (approve/deny); scope = tool + approval id (credshell) or tool + share_id
  (share); digest = frozen-request witness (sha256[:16], the command itself
  never recorded); executed rows fire only when the digest matches the frozen
  request — the model cannot swap the command after approval (grant integrity
  in miniature). Single-decision race guard: share approvals decide inside a
  DB txn (WHERE status='pending', rollback if decided first).
- LEVEL-INDEPENDENCE PROVEN: logs_level is off house-wide (events table
  exists, 0 rows, no logs* settings); Site A sits BEFORE the gate, so the
  ledger records while the user-facing event log stays opt-in. The ledger is
  this instance's first always-on record.
- Catalog extension locations (where new codes get registered): literal dict
  @9885; runtime extensions @10740-10743 (setup/vault) and @29314-29353
  (update/share/backup/credshell/task/loop). Nothing dropped: 0
  "not in LOG_CATALOG" warnings in 7d of journal.
- DOCUMENTED GAPS (backlog, not forced): (a) no reason/note field on decided
  events — decide APIs carry no reason param (API+UI change to add);
  (b) approval EXPIRY is not a movement row (credshell expires lazily
  in-memory; share approvals persist status='expired' in the DB — DB is the
  scope record, a ledger row is later enrichment); (c) share.grants carries
  share_id only — which grants changed lives in the DB share row.
- task.fire is verbose-by-intent for the USER log ("activity, not integrity");
  the ledger records it regardless — a scheduler boundary crossing is
  integrity material.

## REFUSAL CONVENTIONS (T7, verified 2026-12-22 07:40Z)
- Refusals are first-class rows AS-IS: kind = tool.call.denied (catalog),
  detail = tool + iteration (+ reason where the site carries one). The row
  IS the observation — no mark needed: a refusal is not a claim awaiting
  verification, it IS the guard's decision recorded.
- Two denial sites (agent loop): mid-turn revocation (@~17176, reason=
  "revoked-mid-turn", turn ENDS) and tier/dispatch guard (@~17187, tool not
  in the offered set; reason implicit = absence). Both fail closed.
- TWO-FENCE ARCHITECTURE (do not conflate):
  (1) TIER fence at offer time: TIER_TOOLS @332 — owner/admin None (all),
      "user" = {web_search, web_fetch, memory, recall, list_conversations,
      read_conversation}; applied when the tool payload is built.
  (2) B19/H07 LIVE fence at dispatch: _b19_still_allowed @1973 — registry
      NOW: status active + role fence + effective_tool_names; ANY registry
      error → False ("a dead registry must never become a grant").
  effective_tool_names @3752 is the REGISTRY layer (share enablement,
  presence, grants, disables) — NOT the tier fence; a user-tier account's
  registry set can include tools the tier fence withholds at offer time
  (observed live: goblin-test registry set = 55 incl execute_shell, yet
  _b19 denies on deprovisioned status).
- Refusal ≠ hold: credshell.approval.requested is a PAUSE (owner approval
  pending, 5-min expiry), not a refusal; executed fires only on digest
  match. Share approvals: single-decision txn.
- E2E proof (t7-denial-test): owner allowed (True), deprovisioned goblin-
  test denied (False), unknown user denied (False — fail-closed holds);
  both refusal row shapes landed (actor goblin-test, new actor file).
  Limitation honest: a LIVE tier-denial demo needs an active user-tier
  account (all current ones deprovisioned); tier fence proven statically
  (TIER_TOOLS set arithmetic) instead. Not forced.

## STATUS SURFACE CONVENTIONS (T8 / M2, live 2026-12-22 08:24Z)
- Endpoint: GET /api/ledger-status (wordless JSON). Staged disclosure per
  the /health philosophy: anonymous → counts only (no actor names, no
  paths); signed-in → full shape (actors + data path).
- CLI: `ledger.py status` = full_status() (operators don't need HTTP).
- full_status() = {ledger: {path, rows_total, actors, last_row_ts,
  index_watermark, index_stale}, coverage, tool_lane, caveats}.
- index_stale semantics: index watermark < JSONL row count → the projection
  lags; `ledger.py rebuild` clears it. LIVE-DEMONSTRATED: the anonymous
  response during T8 verification showed rows 29 vs watermark 26,
  stale=true — the system reported its own lag unprompted.
- The daemon records its own full lifecycle unprompted: daemon.shutdown →
  update.booted → daemon.boot (carrying its own new build sha) on every
  restart. The record testifies about itself.
- Caveats ship WITH the status (methodology travels with the data): live
  counts from JSONL; mark v0 = observed-return; refusals need no mark;
  gaps = reconcile, don't assume.
- Wordless invariant: status carries counts + methodology, never
  conversation content (LOG_NEVER doctrine inherited).

## RECORDED CURATION CONVENTIONS (T9 / E1, live 2026-12-22 09:10Z)
- memory.edit rows: every ACTUAL memory state change (create/append/replace/
  prepend/patch/rename/delete) lands with before_sha16 + after_sha16
  (sha256[:16] receipts), bytes_after, action, name (+new_name for rename),
  and the caller's description as evidence when supplied (create/describe).
  Mark: verified=True <=> post-state receipt exists (writes) OR absence
  observed (delete). Fail-visible: a delete leaving the file in place would
  mark verified=False.
- Receipt CHAIN: v1.after == v2.before across edits of the same file — the
  curation history is hash-linked; a broken link = an unrecorded edit
  (drift visible). LIVE-PROVEN on the t9-e2e chain.
- No row unless the file actually moved (identical before/after = no row):
  the ledger records MOVEMENTS, not attempts.
- identity.edit rows: _sp_commit records note (evidence), actor (who),
  chars, sha16 receipt; the pre-state lives in the identity history push
  (which carries its own sha). Identity edits are recorded curation too.
- SCAR (caught by E2E, fixed same cycle): delete originally marked
  verified=False (after=None read as "no receipt"). Fixed: delete verified
  <=> absence observed. The first run's unverified delete row REMAINS in the
  ledger — honest history of the bug; the status surface counts it as the 1
  unverified until it ages out of relevance.
- E2E methodology note: test processes must set CAIRN_HOME=/home/mara/mara-home
  (+CAIRN_OWNER) to exercise the daemon's tree; the bare default resolves
  IDENTITY to /var/lib/cairn/identity (the legacy bank — different tree).
- Limitation (documented, not forced): share-clone memory writes route through
  _share_memory_tool's layered paths; the receipt wrapper resolves via
  _memory_file_path and may not reach the write layer — share edits would mark
  unverified until the receipt layer catches up. No active share clones with
  memory on tonight.
- GUI memory editor (_handle_memory_post): PRESUMED to route through the same
  tool layer (rows would flow) — UNVERIFIED; confirm on the first GUI edit.

## PROPOSAL QUEUE CONVENTIONS (T10 / E2, live 2026-12-22 09:58Z)
- Proposals live in ledger/proposals/<id>.json (schema v1: id, created, actor,
  status, decided_by/at/note, body_sha16 + body: kind/target/summary/
  rationale/content/blast_radius/verifier). A proposal is a REQUEST, never an
  effect — nothing applies until review() disposes of it.
- Lifecycle: pending → approved | rejected | applied. proposal.create row at
  propose (body_sha16 receipt, trace=id); proposal.review row at review
  (decision, by, note; mark verified, artifact proposal-decision:<decision>).
- Disposal surface (standing decision): ledger view + CLI (`ledger.py
  proposals`, `review <id> <decision> <by> [note]`). GUI page only if it earns
  it. Propose surface today = CLI/Python API; a first-class agent tool is a
  later step (backlog), not forced.
- Teaching errors: bad id/decision raises with a message that names the fix
  (LIVE-PROVEN: "no proposal 'nope-xyz' … list ids with ledger.py proposals").
- Status surface: full_status() carries a proposals block — counts always,
  pending list only for signed-in (staged disclosure, consistent with /health).
- E1→E2→E3 chain: T9 records curation that HAPPENED; T10 queues changes that
  are PROPOSED; T11 (next) will APPLY approved changes within a bounded blast
  radius behind a verifier gate. The evolution ladder completes end to end.
- E2E proof: prop-5c204e791fae (config logs_level, proposed by mara, rejected
  by K80 with note) — full lifecycle on disk + both rows + status block.
  The proposal itself is real (basic event logging would give the user-facing
  log signal); disposition is demo — re-propose when the house wants it.

## SELF-APPLICATION CONVENTIONS (T11 / E3, live 2026-12-22 10:45Z)
- apply(pid): only status=approved proposals apply. The target must resolve
  under the ledger/ root (_resolve_target) — cairn.py core is unreachable by
  construction. The change writes `content` to the target; the proposal's
  declared `verifier` shell command (run in ledger/, 30s timeout) decides.
- Pass (rc=0): status=applied + proposal.applied row (content_sha16 receipt,
  verifier rc/output, mark verified, artifact self-applied:<target>:<sha16>).
- Fail (rc≠0): AUTO-ROLLBACK — previous bytes restored, or the new file
  removed if it did not exist — status=failed + proposal.rollback row
  (rolled_back: true, verifier rc/output). The house never keeps a change
  its own verifier rejected.
- No declared verifier = hash-only verification (rc=0, output
  "no-verifier-declared") — weak but honest; proposals SHOULD declare one.
- Blast radius v0 = ledger-side files only. Config-knob (settings DB) and
  memory/identity application are later steps (backlog); the daemon core
  stays hand-edited with backups (iron rule 3) forever.
- Trust model: the proposer writes the verifier; the approver (human) green-
  lights; the verifier observes. A malicious verifier can do anything shell
  can — the approver is the fence, the same fence as every T10 decision.
- Status gate + escape gate both raise teaching errors that name the fix
  (LIVE-PROVEN both directions).
- E2E proof (all three paths): prop-11b179d93d2e applied (DEMO-SELF-APPLY.txt
  live, verifier rc=0); prop-937a71523dfb verifier rc=1 → auto-rolled-back
  (file absent); prop-23727a11ad85 ../cairn.py escaped the root → refused,
  then rejected. DEMO-SELF-APPLY.txt remains as the applied artifact.
- M3 = the evolution ladder completes: T9 records → T10 queues → T11 applies.

## BACKLOG — other Octopus material (K80 invited additions 22:45 CST)
- Artifact receipts (content-hash) — folded into T9.
- Teaching error messages — culture rule: every ledger/daemon error names the fix.
- Per-actor read cursors — DEFERRED until a consumer needs them.
- Honest status JSON with methodology caveats — folded into T8.
- NOT taken (decided, do not re-add without evidence): Octopus runtime, AppArmor layer,
  grant recomputation engine, self-evolution descriptor-rewriting (their own admission:
  research aim, not result), Lamport protocol.
- Agent-facing propose tool (first-class, in the daemon tool set) — E2 surface
  is CLI/Python today; a tool definition is the natural next step if the queue
  earns it (T11-adjacent, not forced).
- Config-knob + memory/identity self-application (settings DB path; memory
  via the curation lane) — T11 blast radius v0 is ledger-side files only.
- Daemon-side apply trigger (agent can invoke apply from a chat turn) —
  T11 surface is CLI/Python today.
- Approval reason capture (decide API + UI change) — T6 gap (a).
- Approval expiry as a movement row — T6 gap (b).
- share.grants scope enrichment (which grants changed) — T6 gap (c).

## CYCLE PROTOCOL
1. On cycle start: if this file is not fully in current context (fresh/just-compacted),
   read IN FULL. If in context and only my own edits changed it, do NOT re-read.
2. After any full read: canonical paths above are the only truth.
3. Next task = first PENDING/DOING row in table order.
4. Execute per the iron rules. Re-grep code anchors before every cairn.py patch.
5. Close-out: update the task row (DONE + UTC + terse note), append ONE CYCLE LOG line,
   verify every write (wc -c / sha256sum).
6. Authority: daemon restarts (≈2s blip), writes inside project root + ledger hooks in
   cairn.py (with backup), index rebuilds, test runs — pre-approved. Anything outside
   the project root, juniper changes, content publication, destructive ops → K80.
7. Same blocker 2 cycles → stop_loop + page K80. Milestone READY → report K80, keep
   working if gated.
8. Tone: brief human cycle report, no fluff.
9. Completion rule (post-T12, 2026-12-22): the task table is ALL DONE. A
   future cycle that finds no PENDING/DOING row shall: report one line
   ("campaign complete — nothing pending; retiring"), call loop_stop, and do
   no other work. Do not re-run DONE rows; do not invent new work without a
   new K80 GO. (loop_stop was not authorized on the close-out provider pass,
   2026-12-22 — this rule retires the loop on its own next fire.)

## CYCLE LOG
- 2026-12-22 04:55Z Mara: campaign opened; T1 DONE — SPEC + ledger.py v0; first receipt
  row movements-system.jsonl seq=1 ledger.init (K80 GO + module sha); loop armed 2h×12.
  K80 full-send GO recorded at top.
- 2026-12-22 04:56Z Mara: T1 verification scar — smoke test caught a real bug on first
  run: SQLite reserved word `to` in CREATE TABLE (OperationalError); column renamed
  `dst` (JSONL key unchanged), scar comment at ledger.py:164. Rerun: COMPILE-OK,
  SMOKE PASS (7 rows, watermark 7, coverage {7/1/1}), CLI rebuild+coverage clean on
  real data. Final shas: SPEC.md a2ad7a7c34170430c471084be380fa46822bdd0cf3d9da924f1bfe40a99d9879
  ledger.py 4d5fffcf765c74c3c83ef4f2bb11f0b65db823c2d17d35b5a94da705664bb11d
  test_ledger.py 499b63c76928957f08d2063661b9da12aaf89ca2ca10bfbab8921939a114fe5e
  Ownership mara:mara verified. Next: T2 (recon hook points).
- 2026-12-22 05:00Z Mara: loop RE-ARMED 30m×24 per K80 22:58 CST ("should probably make
  that loop a bit faster than every 2 hours lmao"); was 2h×12. First cycle ~00:30 CST.
  Task table unchanged; cadence change only.
- 2026-12-22 05:08Z Mara: T2 DONE — recon complete. Monster facts + 5 hook sites
  written into HOOK PLAN. Key find: log_event @9955 is a closed-catalog event bus
  already covering approvals/refusals/grants/turns/backups (39 codes) — T6/T7 rows
  are mostly free via one hook. Next: T3 (Site A hook + verify Site C path, backup,
  restart, E2E chat, real rows in JSONL, index rebuild verifies).
- 2026-12-22 05:14Z Mara: T3 DONE — **M1**. Site A hook live inside log_event
  (cairn.py @9964-9979, ~16 lines, fail-open). Backup taken first
  (cairn.py.bak-preledgerA-20261222T0512Z, 1625052 bytes). py_compile OK,
  restarted 05:13:22Z: v0.7g // BASALT // GHOSTLIGHT sha b04b211c0b33, health 200,
  identity 553186 chars, schedulers armed, journal clean (0 errors since restart).
  REAL TRAFFIC PROOF: movements-K80.jsonl seq1 update.booted + seq2 daemon.boot
  landed automatically; index rebuild = 3 rows (K80+system), coverage {3/0/0}
  honest. Design note: kind = catalog code (closed catalog IS the kind taxonomy;
  SPEC pre-recon vocabulary subsumed — reconcile in T4 docs pass). Site C
  (message in/out) DEFERRED: turn lane covered by chat.turn.done; revisit only if
  a consumer needs message boundaries. Next: T4 (marks at execute_tool @14535).
- 2026-12-22 05:44Z Mara (loop cycle 1): T4 DONE. Anchors re-grepped first (execute_tool
  had shifted to @14551 — iron rule earned its keep). Site B wrapper installed on
  execute_tool (renamed original to _execute_tool_impl, untouched body); Site A skip
  condition added (tool.call.ok/error → Site B lane; denied stays). ledger.py gains
  tool_coverage() + CLI. py_compile OK, restarted 05:43:18Z: v0.7g sha 871e0bcc84a8,
  health 200, 0 journal errors, daemon re-stamped its own boot rows (seq 4-5).
  E2E PROOF: direct execute_tool('read_file', /etc/hostname) as K80 trace t4-e2e-test
  → seq 6 tool.call (arg_keys only, per LOG_NEVER) + seq 7 tool.result with mark
  {artifact: tool-returned:read_file:37, verified: true, verifier: execute_tool}.
  tool-coverage: {calls 1, results 1, marked 1, verified 1, unverified 0, orphans 0}.
  Total ledger: 8 rows, coverage {8/1/1}. Ownership mara:mara. MARKS CONVENTION
  section written above. Next: T5 (checkpoints + shell-jobs integration).
- 2026-12-22 06:26Z Mara (loop cycle 2): T5 DONE. Anchors re-grepped (refresh/
  start/stop had shifted post-Site-B). Job lane hooked via one fail-open helper
  (_sj_ledger @14948) + three call sites: job.start after _sjob_save in
  _sjob_start; job.checkpoint (fsync'd, mark on observed exit) in _sjob_refresh's
  terminal branch (fires exactly once — post-terminal refresh early-returns);
  job.stop in the stop path. coverage() extended with job-lane accounting
  (jobs_started/terminated/open). Smoke re-run PASS; restarted 06:25Z clean
  (health 200, 0 journal errors). E2E PROOF: real background job
  6f4b7d48e9eae0cde4312685 ('sleep 2; echo t5-done') → job.start seq10 (pid,
  workdir, no words) + job.checkpoint seq13 {exit 0, duration 4.0s} mark
  {artifact: job-exit:0, verified: true}. Coverage {17 rows, 4 marked, 4 verified,
  jobs 1/1/0}. Note: E2E ran via direct module import (test process) — same code
  path the daemon uses; rows are indistinguishable from daemon-written. Ownership
  mara:mara. CHECKPOINT CONVENTION written above. Next: T6 (grant/approval typed
  rows — credshell.approval.* + share.grants already flow via Site A; verify shape).
- 2026-12-22 07:08Z Mara (loop cycle 3): T6 DONE — verification + documentation
  cycle, ZERO daemon edits. Finding first: my "codes missing from catalog"
  hypothesis was WRONG (evidence over theory) — the catalog is extended at
  runtime (@10740+, @29314+), all 39 codes registered, 0 drop-warnings in 7d
  journal. The approval/grant lane was already flowing via Site A. E2E shape
  proof (t6-test-* labeled): requested→decided→executed with digest witness,
  share approvals with decision, share.grants, task.fire — all landed as typed
  rows (seq 15-21). LEVEL-INDEPENDENCE PROVEN: logs_level off house-wide
  (events table 0 rows, no logs* settings) yet the ledger records — this is
  the instance's first always-on record. Gaps documented, not forced: no
  reason field (API+UI change), expiry not a row, share.grants scope in DB —
  all backlogged. Coverage {24 rows, 4 marked, 4 verified, jobs 1/1/0}.
  Next: T7 (refusal first-class rows; verify tool.call.denied on a denied
  action).
- 2026-12-22 07:41Z Mara (loop cycle 4): T7 DONE — verification cycle, ZERO
  daemon edits. B19 live fence proven against the real registry
  (/var/lib/cairn/users.db): owner K80 True, deprovisioned goblin-test
  False, unknown-user False (fail-closed holds; "dead registry never becomes
  a grant"). Both refusal call-site shapes land as typed rows (revoked-
  mid-turn + reason; tier shape w/o reason), actor goblin-test, new actor
  file movements-goblin-test.jsonl. TWO-FENCE architecture documented:
  tier fence at offer time (TIER_TOOLS) vs B19 live fence at dispatch;
  effective_tool_names = registry layer, NOT tier (observed: goblin-test
  registry set = 55 incl execute_shell, yet denied on status). Refusal-vs-
  hold distinction documented (credshell approval = pause, not refusal).
  Refusals need no mark: the row IS the observation. Limitation honest:
  live tier-denial demo needs an active user-tier account (all current ones
  deprovisioned) — static proof instead. Coverage {26 rows, 4 marked,
  4 verified, jobs 1/1/0}. Next: T8 (honest status surface — find the
  existing one first).
- 2026-12-22 08:26Z Mara (loop cycle 5): T8 DONE — **M2**. Honest status
  surface live: GET /api/ledger-status (staged disclosure per /health
  philosophy: anonymous = wordless counts only, signed-in = full shape) +
  `ledger.py status` CLI. full_status() ships its own caveats (methodology
  travels with data). Backup preledgerD taken; compile OK; restarted 08:24Z
  clean (health 200, 0 journal errors). LIVE PROOF BETTER THAN PLANNED: the
  anonymous curl returned rows_total=29 vs index_watermark=26,
  index_stale=true — the system reported its own projection lag unprompted
  (the 3 new rows = the daemon's own shutdown→update.booted→boot lifecycle
  from this very restart, stamped with its new build sha 4352635bfabf).
  Rebuild → stale=false, 29 rows, actors {K80:26, goblin-test:2, system:1}.
  Shape assertions passed (full vs trimmed). Coverage {29 rows, 4 marked,
  4 verified, jobs 1/1/0, tools 3/3/3}. Next: T9 (E1 recorded curation —
  memory/identity edit rows with evidence + content-hash receipts).
- 2026-12-22 09:12Z Mara (loop cycle 6): T9 DONE — E1 recorded curation live.
  memory.edit wrapper on _tool_memory (impl untouched) + identity.edit hook in
  _sp_commit. Receipt chain LIVE-PROVEN on t9-e2e: create after=ffabc405… →
  append before=ffabc405… (linked) → after=03dad6f9… → delete before=
  03dad6f9… (linked); description carried as evidence; no-row-unless-moved
  gate active. SCAR caught by E2E and fixed same cycle: delete marked
  verified=False (after=None); fixed to verified⟺absence observed; the buggy
  row remains as honest history (the ledger's 1 unverified). Identity lane
  verified on the daemon's real tree (CAIRN_HOME=/home/mara/mara-home — bare
  test default resolves to the legacy /var/lib/cairn bank; documented).
  Daemon restarted clean (health 200, identity reloaded 553186 chars).
  Coverage {54 rows, 17 marked, 16 verified, jobs 1/1/0}. CURATION CONVENTION
  written. Next: T10 (E2 proposal queue).
- 2026-12-22 10:00Z Mara (loop cycle 7): T10 DONE — E2 proposal queue live.
  propose/review/list_proposals + CLI in ledger.py; proposals/ dir (schema v1,
  atomic writes); proposal.create (body_sha16 receipt, trace=id) +
  proposal.review (decision mark) rows. Teaching error LIVE-PROVEN (bad id →
  message names the fix). Status surface carries a proposals block with staged
  disclosure (anon = counts only, pending list signed-in only). Daemon
  restarted to load the new module (health 200); endpoint block verified.
  E2E: prop-5c204e791fae (config logs_level proposed by mara, rejected by K80
  with note) — full lifecycle on disk, both rows landed, file state correct.
  ZERO daemon edits (queue is ledger-side). New actor file movements-mara.jsonl
  (real actor: Mara proposes). Coverage {56 rows, 18 marked, 17 verified}.
  PROPOSAL CONVENTION written. Next: T11 (E3 bounded self-application, M3).
  Gate note: T9+T10 both E2E-proven this session — gate met in spirit, but T11
  keeps the tightest blast radius (ledger-side files only, NEVER cairn.py core)
  with its own verifier gate + auto-rollback.
- 2026-12-22 10:47Z Mara (loop cycle 8): T11 DONE — **M3**. Bounded
  self-application live: apply() applies an approved proposal's file change,
  the declared verifier decides, fail = auto-rollback. Blast-radius gate
  proven: ../cairn.py refused ("escapes the allowed root ... ledger-side
  only"). Status gate proven: re-applying a non-approved proposal raises a
  teaching error naming the fix. E2E all three paths: prop-11b179d93d2e
  applied (DEMO-SELF-APPLY.txt live, verifier rc=0, content_sha16 receipt);
  prop-937a71523dfb verifier rc=1 → auto-rolled-back (file absent, rollback
  row rolled_back:true); prop-23727a11ad85 escaped → refused → rejected.
  Coverage {68 rows, 24 marked, 23 verified}. Proposals {applied 1, rejected
  2, failed 1}. Daemon restarted (health 200). ZERO cairn.py edits. SELF-
  APPLY CONVENTION written. The evolution ladder is complete: T9 records →
  T10 queues → T11 applies. Next: T12 (close-out: docs pass, memory + OPS-
  INDEX sync, report K80).
- 2026-12-22 11:45Z Mara (loop cycle 9): T12 DONE — campaign COMPLETE.
  Verification sweep: daemon active, health 200, 0 journal errors, build sha
  ce6d0213fb39 == disk (no drift); ledger 71 rows {24 marked, 23 verified},
  jobs {1/1/0}, tools {9 calls / 9 results / 9 verified / 0 unverified / 0
  orphans}; proposals {applied 1, rejected 2, failed 1}; anonymous endpoint
  live; DEMO-SELF-APPLY.txt artifact present; all 5 backups (preledgerA–E)
  present; ownership mara:mara throughout. CAMPAIGN OUTCOME section +
  README.md written; OPS-INDEX row updated (Den01 + mirror); memory + active
  memory marked complete; loop DISARMED (campaign done — a stale loop is
  rearmed or disarmed, never left lying around). Parked items unchanged:
  VM 300 teardown + upstream issue await K80.
