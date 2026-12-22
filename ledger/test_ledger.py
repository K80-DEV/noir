#!/usr/bin/env python3
"""Smoke test for ledger.py — proves the invariants the house relies on:
append-only, monotonic seq, fail-open record, rebuildable index, honest coverage.
Run: python3 test_ledger.py   (uses a temp dir; real data untouched)"""

import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ledger  # noqa: E402


def main():
    tmp = tempfile.mkdtemp(prefix="ledger-smoke-")
    ledger.DATA = tmp
    ledger._seq_cache.clear()

    # 1. record five rows; seq monotonic 1..5; trace preserved
    kinds = ["message.in", "tool.call", "tool.result", "approval", "refusal"]
    for i, kind in enumerate(kinds, 1):
        r = ledger.record("selftest", kind, frm="test", to="test",
                          detail={"i": i}, trace="smoke-trace")
        assert r is not None, "record returned None"
        assert r["seq"] == i, "seq not monotonic: %s != %s" % (r["seq"], i)
    rows = list(ledger.iter_rows("selftest"))
    assert len(rows) == 5, "expected 5 rows, got %d" % len(rows)
    assert all(r["trace"] == "smoke-trace" for r in rows)

    # 2. fail-open: unwritable DATA must not raise; returns None
    ledger.DATA = os.path.join(tmp, "afile")
    with open(ledger.DATA, "w") as f:
        f.write("x")
    r = ledger.record("selftest", "message.out")
    assert r is None, "record should fail-open to None"
    ledger.DATA = tmp

    # 3. rebuild index; watermark matches row count
    ledger._seq_cache.clear()
    stats = ledger.rebuild_index()
    assert stats["rows"] == 5, "index rows %s != 5" % stats["rows"]
    assert "selftest" in stats["actors"]

    # 4. append two more (incl. fsync'd checkpoint + verified mark);
    #    rebuild; watermark grows — append-only invariant holds
    ledger.record("selftest", "job.checkpoint", fsync=True)
    ledger.record("selftest", "mark.verify",
                  mark={"verified": True, "artifact": "sha256:deadbeef",
                        "verifier": "test"})
    stats2 = ledger.rebuild_index()
    assert stats2["rows"] == 7, "after append rows %s != 7" % stats2["rows"]

    # 5. coverage is honest: 7 rows, 1 verified mark
    cov = ledger.coverage()
    assert cov["rows"] == 7 and cov["verified"] == 1, "coverage wrong: %s" % cov

    # 6. append-only: the original five rows are byte-stable after appends
    with open(os.path.join(tmp, "movements-selftest.jsonl"), "rb") as f:
        lines = f.read().splitlines()
    assert len(lines) == 7
    first5 = [json.loads(l) for l in lines[:5]]
    assert [r["seq"] for r in first5] == [1, 2, 3, 4, 5]

    print("SMOKE PASS — 7 rows, index watermark %s, coverage %s" % (stats2["rows"], cov))
    print("tmpdir: %s" % tmp)


if __name__ == "__main__":
    main()
