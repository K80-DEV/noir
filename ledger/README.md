# NOIR movement ledger — operator quick reference

The append-only record + self-evolution ladder for NOIR. Full record and
rationale: `SPEC.md` (this directory). House doctrine: the record is the
truth; indexes are views; refusals are rows; gaps stay visible.

## What this is
- `data/movements-<actor>.jsonl` — append-only movement ledger (source of truth)
- `data/ledger-index.sqlite` — rebuildable projection (delete + rebuild freely)
- `proposals/` — the proposal queue (E2); `apply` runs E3 bounded
  self-application (verifier gate + auto-rollback)
- Hooks live in `../cairn.py` (Site A log_event, Site B execute_tool, job
  lane, curation wrappers) — small, fail-open, backed up preledgerA–E.
- `DEMO-SELF-APPLY.txt` — the first self-applied change, kept as artifact.

## Commands (run from this directory; `python3 ledger.py <cmd>`)
- `status` — honest status: rows, actors, coverage, tool lane, proposals, caveats
- `coverage` / `tool-coverage` — verification counts (gaps visible)
- `rebuild` — rebuild the SQLite index from JSONL (clears index_stale)
- `tail <actor> <n>` — last n rows for an actor
- `propose <kind> <target> <summary> [rationale] [--actor A] [--content C] [--verifier V] [--blast-radius B]`
- `proposals` — queue state (counts + pending)
- `review <id> <approved|rejected|applied> <by> [note]` — dispose of a proposal
- `apply <id>` — bounded self-application of an APPROVED proposal
  (verifier decides; auto-rollback on failure; ledger-side files only)

## HTTP
- `GET /api/ledger-status` — same status, staged disclosure (anonymous =
  only that it works; signed-in = full shape). Wordless by design: counts +
  methodology, never conversation content.

## Iron rules (from SPEC.md)
- Observer = fail-open; marks = fail-visible; append-only; verify every write.
- Self-application never touches cairn.py core (blast-radius gate, by geometry).
- Content publication needs K80 sign-off; mechanics are pre-approved.

## If this looks broken
- `index_stale: true` → run `rebuild`.
- `jobs_open > 0` → reconcile against `../state/shell-jobs/*/meta.json`.
- A memory.edit receipt chain link broken → an unrecorded edit happened;
  investigate before trusting the file's history.
- Never hand-edit the JSONL; append or rebuild.
