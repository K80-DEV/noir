#!/usr/bin/env python3
"""
ledger.py — NOIR movement ledger v0.

Append-only JSONL movement ledger + rebuildable SQLite index.
Observer-only by design: record() must never raise into the caller's hot
path (fail-open); record_strict() exists for tooling that wants loud failure.

House doctrine: the record is the truth; indexes are views; refusals are rows.
Stdlib only. Python 3.13. One writer process per actor file; the rebuild step
merges actors.

Schema v1 (one JSON object per line):
  seq      int    monotonic per actor file, starting at 1 (seq=-1 => ledger.error)
  ts       str    ISO-8601 UTC second precision + 'Z'
  trace    str    trace id for the run/task (uuid4 hex or daemon run id)
  actor    str    who: mara | juniper | system | katy
  kind     str    message.in | message.out | tool.call | tool.result |
                  approval | refusal | file.transfer | job.start | job.stop |
                  job.checkpoint | memory.edit | identity.edit |
                  mark.claim | mark.verify | proposal.create | proposal.review |
                  ledger.init | ledger.error
  frm      str    source interface/endpoint id ("" if none)
  to       str    destination interface/endpoint id ("" if none)
  detail   dict   kind-specific payload (keep small; blobs later if needed)
  mark     dict   {"verified": bool, "artifact": str, "verifier": str} or None

Design decisions (recorded in SPEC.md; do not relitigate without a ledger row):
  - Per-actor files avoid cross-process locking on a single box; the index merges.
  - Monotonic seq + trace ids, not a Lamport protocol: single box, one writer/file.
  - flush() on every row; fsync reserved for job.checkpoint rows.
"""

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("LEDGER_DATA") or os.path.join(HERE, "data")

_seq_cache = {}


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _path(actor):
    os.makedirs(DATA, exist_ok=True)
    return os.path.join(DATA, "movements-%s.jsonl" % actor)


def _last_seq(actor):
    if actor in _seq_cache:
        return _seq_cache[actor]
    p = _path(actor)
    s = 0
    if os.path.exists(p):
        try:
            with open(p, "rb") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 65536))
                lines = f.read().splitlines()
                for ln in reversed(lines):
                    ln = ln.strip()
                    if ln:
                        try:
                            s = int(json.loads(ln).get("seq", 0))
                        except (ValueError, json.JSONDecodeError):
                            pass
                        break
        except OSError:
            s = 0
    _seq_cache[actor] = s
    return s


def record_strict(actor, kind, frm="", to="", detail=None, mark=None,
                  trace=None, fsync=False):
    """Append one movement row; raise on failure. For tooling that wants noise."""
    row = {
        "seq": _last_seq(actor) + 1,
        "ts": _now(),
        "trace": trace or uuid.uuid4().hex,
        "actor": actor,
        "kind": kind,
        "frm": frm,
        "to": to,
        "detail": detail or {},
        "mark": mark,
    }
    p = _path(actor)
    with open(p, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")
        f.flush()
        if fsync or kind == "job.checkpoint":
            os.fsync(f.fileno())
    _seq_cache[actor] = row["seq"]
    return row


def record(actor, kind, **kw):
    """Fail-open wrapper: never raises into the caller's hot path.
    On failure, best-effort ledger.error row; returns None."""
    try:
        return record_strict(actor, kind, **kw)
    except Exception as e:  # noqa: BLE001 - observer must not break the host
        try:
            err = {
                "seq": -1,
                "ts": _now(),
                "trace": kw.get("trace") or "ledger-failure",
                "actor": actor,
                "kind": "ledger.error",
                "frm": "",
                "to": "",
                "detail": {"error": repr(e)},
                "mark": None,
            }
            with open(_path(actor), "a", encoding="utf-8") as f:
                f.write(json.dumps(err, ensure_ascii=False, sort_keys=True) + "\n")
        except Exception:  # noqa: BLE001
            pass
        return None


def iter_rows(actor):
    """Yield parsed rows for an actor; malformed lines are skipped."""
    p = _path(actor)
    if not os.path.exists(p):
        return
    with open(p, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def rebuild_index(db_path=None):
    """Delete+rebuild the SQLite projection from all actor JSONL files."""
    db_path = db_path or os.path.join(DATA, "ledger-index.sqlite")
    rows = []
    actors = []
    if os.path.isdir(DATA):
        for name in sorted(os.listdir(DATA)):
            if name.startswith("movements-") and name.endswith(".jsonl"):
                actor = name[len("movements-"):-len(".jsonl")]
                actors.append(actor)
                rows.extend(iter_rows(actor))
    con = sqlite3.connect(db_path)
    cur = con.cursor()
    cur.execute("DROP TABLE IF EXISTS movements")
    cur.execute("DROP TABLE IF EXISTS index_meta")
    cur.execute(
        "CREATE TABLE movements (seq INTEGER, ts TEXT, trace TEXT, actor TEXT,"
        " kind TEXT, frm TEXT, dst TEXT, detail TEXT, mark TEXT)")
        # scar 2026-12-22: 'to' is a SQLite reserved word (RENAME TO); SQL column is dst, JSONL key stays 'to'
    cur.execute("CREATE TABLE index_meta (key TEXT PRIMARY KEY, value TEXT)")
    for r in rows:
        cur.execute(
            "INSERT INTO movements VALUES (?,?,?,?,?,?,?,?,?)",
            (
                r.get("seq"),
                r.get("ts"),
                r.get("trace"),
                r.get("actor"),
                r.get("kind"),
                r.get("frm"),
                r.get("to"),
                json.dumps(r.get("detail") or {}, sort_keys=True),
                json.dumps(r.get("mark"), sort_keys=True) if r.get("mark") else None,
            ),
        )
    cur.execute("INSERT INTO index_meta VALUES ('schema_version','1')")
    cur.execute("INSERT INTO index_meta VALUES ('watermark',?)", (str(len(rows)),))
    cur.execute("INSERT INTO index_meta VALUES ('actors',?)", (",".join(actors),))
    con.commit()
    stats = {"rows": len(rows), "actors": actors, "db": db_path}
    con.close()
    return stats


def coverage():
    """Honest-coverage primitive: total rows, rows carrying a mark,
    rows whose mark is verified. Job lane: started vs terminated
    (job.checkpoint OR job.stop = terminated; started-without-either =
    an open gap). The status surface (T8) reports this instead of vibes —
    gaps stay visible; nothing is silently promoted."""
    total = marked = verified = 0
    jobs_started = jobs_terminated = 0
    if os.path.isdir(DATA):
        for name in os.listdir(DATA):
            if name.startswith("movements-") and name.endswith(".jsonl"):
                for r in iter_rows(name[len("movements-"):-len(".jsonl")]):
                    total += 1
                    m = r.get("mark")
                    if m:
                        marked += 1
                        if m.get("verified"):
                            verified += 1
                    k = r.get("kind")
                    if k == "job.start":
                        jobs_started += 1
                    elif k in ("job.checkpoint", "job.stop"):
                        jobs_terminated += 1
    return {"rows": total, "marked": marked, "verified": verified,
            "jobs_started": jobs_started, "jobs_terminated": jobs_terminated,
            "jobs_open": max(0, jobs_started - jobs_terminated)}


def tool_coverage():
    """Tool-lane coverage: calls vs marked results. Gaps stay visible (T4).
    Kind vocabulary: 'tool.call' / 'tool.result' are the Site B dispatch-level
    kinds; Site A keeps 'tool.call.denied' as the refusal lane (separate)."""
    calls = results = marked = verified = unverified = 0
    if os.path.isdir(DATA):
        for name in os.listdir(DATA):
            if name.startswith("movements-") and name.endswith(".jsonl"):
                for r in iter_rows(name[len("movements-"):-len(".jsonl")]):
                    k = r.get("kind")
                    if k == "tool.call":
                        calls += 1
                    elif k == "tool.result":
                        results += 1
                        m = r.get("mark")
                        if m:
                            marked += 1
                            if m.get("verified"):
                                verified += 1
                            else:
                                unverified += 1
    return {"tool_calls": calls, "tool_results": results, "marked": marked,
            "verified": verified, "unverified": unverified,
            "calls_without_result": max(0, calls - results)}


PROPOSALS_DIR = os.path.join(HERE, "proposals")


def _proposal_path(pid):
    os.makedirs(PROPOSALS_DIR, exist_ok=True)
    return os.path.join(PROPOSALS_DIR, pid + ".json")


def propose(kind, target, summary, rationale="", actor="mara",
            content="", blast_radius="", verifier="", pid=None):
    """Create a proposal (E2, T10): a change someone wants but has NOT applied.
    Proposals land in proposals/ as JSON (status=pending) and record a
    proposal.create movement row with a content-hash receipt of the body.
    A proposal is a request, never an effect — review() disposes of it.
    Teaching errors: review() names the fix on a bad id/decision."""
    import hashlib as _hl
    pid = pid or ("prop-" + uuid.uuid4().hex[:12])
    body = {"kind": kind, "target": target, "summary": summary,
            "rationale": rationale, "content": content,
            "blast_radius": blast_radius, "verifier": verifier}
    body_sha = _hl.sha256(json.dumps(body, sort_keys=True).encode("utf-8")).hexdigest()[:16]
    doc = {"schema_version": 1, "id": pid, "created": _now(),
           "actor": actor, "status": "pending",
           "decided_by": None, "decided_at": None, "decision_note": None,
           "body_sha16": body_sha}
    doc.update(body)
    with open(_proposal_path(pid), "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, sort_keys=True)
        f.write("\n")
    record(actor, "proposal.create", frm="proposal-queue", to=target,
           detail={"id": pid, "kind": kind, "target": target,
                   "summary": summary, "body_sha16": body_sha},
           trace=pid)
    return doc


def review(pid, decision, by, note=""):
    """Dispose of a proposal: approved | rejected | applied. Updates the
    proposal file atomically and records a proposal.review row. Fail-visible:
    an unknown id or bad decision raises with a message that names the fix."""
    if decision not in ("approved", "rejected", "applied"):
        raise ValueError("decision must be approved|rejected|applied, got %r" % (decision,))
    p = _proposal_path(pid)
    if not os.path.exists(p):
        raise FileNotFoundError(
            "no proposal %r in %s — list ids with `ledger.py proposals`" % (pid, PROPOSALS_DIR))
    with open(p, encoding="utf-8") as f:
        doc = json.load(f)
    doc["status"] = decision
    doc["decided_by"] = by
    doc["decided_at"] = _now()
    doc["decision_note"] = note
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, p)
    record(by, "proposal.review", frm="proposal-queue", to=doc.get("target", ""),
           detail={"id": pid, "decision": decision, "by": by, "note": note,
                   "body_sha16": doc.get("body_sha16")},
           mark={"verified": True, "artifact": "proposal-decision:%s" % decision,
                 "verifier": "review"},
           trace=pid)
    return doc


def list_proposals():
    """Queue state: counts by status + the pending list (id/target/kind/summary)."""
    out = {"counts": {}, "pending": []}
    if not os.path.isdir(PROPOSALS_DIR):
        return out
    for fname in sorted(os.listdir(PROPOSALS_DIR)):
        if not fname.endswith(".json"):
            continue
        try:
            with open(os.path.join(PROPOSALS_DIR, fname), encoding="utf-8") as f:
                doc = json.load(f)
        except Exception:
            continue
        st = doc.get("status", "?")
        out["counts"][st] = out["counts"].get(st, 0) + 1
        if st == "pending":
            out["pending"].append({"id": doc.get("id"), "target": doc.get("target"),
                                   "kind": doc.get("kind"), "summary": doc.get("summary"),
                                   "actor": doc.get("actor"), "created": doc.get("created")})
    return out


def _resolve_target(target):
    """Blast-radius gate (E3): a self-applied target must resolve under the
    ledger/ root. cairn.py core is unreachable by construction. Teaching error
    names the fix."""
    if not target:
        raise ValueError("proposal has no target — self-application needs a path")
    p = target if os.path.isabs(target) else os.path.join(HERE, target)
    rp = os.path.realpath(p)
    root = os.path.realpath(HERE)
    if rp != root and not rp.startswith(root + os.sep):
        raise ValueError(
            "target %r escapes the allowed root %s — self-application is "
            "ledger-side only (cairn.py core is never auto-applied)" % (target, root))
    return rp


def _save_proposal(doc, p):
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, p)


def apply(pid, timeout=30):
    """Bounded self-application (E3, T11): an APPROVED proposal's file change
    is applied, then its declared verifier decides. Pass -> status=applied +
    proposal.applied row. Fail -> auto-rollback (previous state restored) +
    proposal.rollback row + status=failed. Target must resolve under the
    ledger/ root. Teaching errors name the fix."""
    import hashlib as _hl
    import subprocess as _sp
    p = _proposal_path(pid)
    if not os.path.exists(p):
        raise FileNotFoundError(
            "no proposal %r — list ids with `ledger.py proposals`" % pid)
    with open(p, encoding="utf-8") as f:
        doc = json.load(f)
    if doc.get("status") != "approved":
        raise ValueError(
            "proposal %r status is %r — only 'approved' proposals apply; "
            "review it first: `ledger.py review <id> approved <by>`"
            % (pid, doc.get("status")))
    target = doc.get("target", "")
    content = doc.get("content", "")
    verifier = doc.get("verifier", "")
    tp = _resolve_target(target)
    existed = os.path.exists(tp)
    prev = None
    if existed:
        with open(tp, "rb") as f:
            prev = f.read()
    d = os.path.dirname(tp)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(tp, "w", encoding="utf-8") as f:
        f.write(content)
    content_sha = _hl.sha256(content.encode("utf-8")).hexdigest()[:16]
    if verifier:
        try:
            proc = _sp.run(["/bin/sh", "-c", verifier], cwd=HERE,
                           capture_output=True, timeout=timeout)
            rc = proc.returncode
            out = (proc.stdout + proc.stderr).decode("utf-8", "replace")[:200]
        except Exception as e:
            rc = -1
            out = repr(e)[:200]
    else:
        rc = 0
        out = "no-verifier-declared"
    actor = doc.get("actor", "system")
    if rc == 0:
        doc["status"] = "applied"
        _save_proposal(doc, p)
        record(actor, "proposal.applied", frm="self-apply", to=target,
               detail={"id": pid, "target": target, "verifier": verifier,
                       "verifier_rc": rc, "verifier_output": out,
                       "content_sha16": content_sha},
               mark={"verified": True,
                     "artifact": "self-applied:%s:%s" % (target, content_sha),
                     "verifier": "apply"},
               trace=pid)
    else:
        if existed and prev is not None:
            with open(tp, "wb") as f:
                f.write(prev)
        elif not existed and os.path.exists(tp):
            os.remove(tp)
        note = doc.get("decision_note") or ""
        doc["status"] = "failed"
        doc["decision_note"] = (note + " | " if note else "") + \
            "auto-rolled-back: verifier rc=%s %s" % (rc, out)
        _save_proposal(doc, p)
        record(actor, "proposal.rollback", frm="self-apply", to=target,
               detail={"id": pid, "target": target, "reason": "verifier-failed",
                       "verifier_rc": rc, "verifier_output": out,
                       "rolled_back": True},
               mark={"verified": True, "artifact": "rolled-back:%s" % target,
                     "verifier": "apply"},
               trace=pid)
    return doc


CAVEATS = [
    "counts computed live from append-only JSONL; the SQLite index is a rebuildable projection",
    "mark.verified=True means observed-return (v0), NOT semantic success",
    "refusals are first-class rows; a refusal IS the observation (no mark needed)",
    "jobs_open>0 or unverified>0 = reconcile against meta.json / call sites; do not assume",
]


def full_status(full=True):
    """Honest status surface (T8, 2026-12-22): wordless counts + methodology.
    JSONL is the source of truth; the index is a projection. full=False drops
    actor names and the data path (staged disclosure, /health philosophy)."""
    actors = {}
    rows_total = 0
    last_ts = ""
    if os.path.isdir(DATA):
        for fname in sorted(os.listdir(DATA)):
            if fname.startswith("movements-") and fname.endswith(".jsonl"):
                actor = fname[len("movements-"):-len(".jsonl")]
                n = 0
                for r in iter_rows(actor):
                    n += 1
                    ts = r.get("ts") or ""
                    if ts > last_ts:
                        last_ts = ts
                actors[actor] = n
                rows_total += n
    idx_wm = None
    idx_path = os.path.join(DATA, "ledger-index.sqlite")
    if os.path.exists(idx_path):
        try:
            con = sqlite3.connect(idx_path)
            row = con.execute("SELECT value FROM index_meta WHERE key='watermark'").fetchone()
            idx_wm = int(row[0]) if row else None
            con.close()
        except Exception:
            idx_wm = None
    st = {
        "ledger": {"path": DATA, "rows_total": rows_total, "actors": actors,
                   "last_row_ts": last_ts, "index_watermark": idx_wm,
                   "index_stale": bool(idx_wm is not None and idx_wm < rows_total)},
        "coverage": coverage(),
        "tool_lane": tool_coverage(),
        "proposals": list_proposals(),
        "caveats": CAVEATS,
    }
    if not full:
        st["ledger"] = {k: v for k, v in st["ledger"].items()
                        if k not in ("actors", "path")}
        st["proposals"] = {"counts": st["proposals"]["counts"], "pending": []}
    return st


def _main():
    import sys
    cmd = sys.argv[1] if len(sys.argv) > 1 else "coverage"
    if cmd == "rebuild":
        print(json.dumps(rebuild_index(), indent=2))
    elif cmd == "coverage":
        print(json.dumps(coverage(), indent=2))
    elif cmd == "tool-coverage":
        print(json.dumps(tool_coverage(), indent=2))
    elif cmd == "status":
        print(json.dumps(full_status(), indent=2))
    elif cmd == "propose":
        # ledger.py propose <kind> <target> <summary> [rationale] [--actor A] [--content C]
        _args = sys.argv[2:]
        _actor = "mara"
        _content = ""
        _verifier = ""
        _blast = ""
        _pos = []
        _i = 0
        while _i < len(_args):
            _a = _args[_i]
            if _a == "--actor" and _i + 1 < len(_args):
                _actor = _args[_i + 1]; _i += 2; continue
            if _a == "--content" and _i + 1 < len(_args):
                _content = _args[_i + 1]; _i += 2; continue
            if _a == "--verifier" and _i + 1 < len(_args):
                _verifier = _args[_i + 1]; _i += 2; continue
            if _a == "--blast-radius" and _i + 1 < len(_args):
                _blast = _args[_i + 1]; _i += 2; continue
            _pos.append(_a); _i += 1
        if len(_pos) < 3:
            print("usage: ledger.py propose <kind> <target> <summary> [rationale] [--actor A] [--content C] [--verifier V] [--blast-radius B]", file=sys.stderr)
            sys.exit(2)
        _doc = propose(_pos[0], _pos[1], _pos[2],
                       _pos[3] if len(_pos) > 3 else "",
                       actor=_actor, content=_content,
                       blast_radius=_blast, verifier=_verifier)
        print(json.dumps({"id": _doc["id"], "status": _doc["status"],
                          "body_sha16": _doc["body_sha16"]}, indent=2))
    elif cmd == "review":
        # ledger.py review <id> <approved|rejected|applied> <by> [note]
        if len(sys.argv) < 5:
            print("usage: ledger.py review <id> <approved|rejected|applied> <by> [note]", file=sys.stderr)
            sys.exit(2)
        _doc = review(sys.argv[2], sys.argv[3], sys.argv[4],
                      sys.argv[5] if len(sys.argv) > 5 else "")
        print(json.dumps({"id": _doc["id"], "status": _doc["status"]}, indent=2))
    elif cmd == "proposals":
        print(json.dumps(list_proposals(), indent=2))
    elif cmd == "apply":
        if len(sys.argv) < 3:
            print("usage: ledger.py apply <id>   (proposal must be status=approved)", file=sys.stderr)
            sys.exit(2)
        _doc = apply(sys.argv[2])
        print(json.dumps({"id": _doc["id"], "status": _doc["status"]}, indent=2))
    elif cmd == "tail":
        actor = sys.argv[2] if len(sys.argv) > 2 else "mara"
        n = int(sys.argv[3]) if len(sys.argv) > 3 else 10
        for r in list(iter_rows(actor))[-n:]:
            print(json.dumps(r, ensure_ascii=False, sort_keys=True))
    else:
        print("usage: ledger.py [rebuild|coverage|tool-coverage|status|propose|review|apply|proposals|tail <actor> <n>]", file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    _main()
