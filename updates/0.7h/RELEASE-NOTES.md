# NOIR 0.7h — movement ledger + self-evolution
Payload: `cairn.py` — 1635260 bytes — sha256 `2d3621f2844cd2845b05ff074aa9081b1ec87c2cab205fd1a3c560debcd75d40`
Manifest: `manifest-0.7h-signed.json` (nonce 25) — signed on DragonDen01 with the release key (fp `d7ea6e53…`), key never left that box. `manifest-0.7h-unsigned.json` is kept as the pre-signature artifact. `updates/manifest.json` points here.
Build basis: the 0.7g tree + the movement-ledger campaign (tasks T1–T12, 2026-12-22).

## What it carries
- **The NOIR movement ledger**: an append-only record of the system's own actions — conversation lifecycle, tool calls and results, job-lane checkpoints, approvals/grants, refusals, and memory/identity edits — with hash-chained receipts (before/after sha16) and a rebuildable index. The daemon records even with event logging off house-wide (level-independent): this is NOIR's first always-on record.
- **Honest status**: `GET /api/ledger-status` with staged disclosure — anonymous sees counts and methodology only; signed-in sees the full shape. Wordless by design: it reports counts and method, never conversation content, and it reports its own index staleness unprompted.
- **Self-evolution lane**: recorded curation → proposal queue → bounded self-application behind a verifier gate with auto-rollback. The first self-applied change is kept as an artifact (`ledger/DEMO-SELF-APPLY.txt`).
- **Five fail-open observer hooks plus two wrappers** in the daemon (log_event Site A, execute_tool Site B, job-lane checkpoints, memory-edit receipts, identity-edit hook). Observer hooks fail open; marks fail visible. The serving path is untouched — additive only.
- **The ledger ships alongside** in `ledger/`: the spec, the CLI, the movement record (append-only JSONL), and the proposal queue.

## What it does NOT mean
- No change to serving behavior, the model lane, or the wire protocol. The ledger observes; it does not alter.
- The ledger index (`ledger/data/ledger-index.sqlite`) is derived and gitignored; it rebuilds from the append-only JSONL via `ledger.py rebuild`.
- Mark semantics are observed-return, not semantic success. A refusal needs no mark — the row IS the observation.

## Upgrade
Standard ALPHA upgrade contract: auto-update stays owner-confirmed, databases are never auto-restored. The ledger is additive; an install takes 0.7h without config edits.
