"""Alternate an unchanged row repository with an automatic-clock SQL candidate."""

import argparse
import json
import os
from pathlib import Path

from neuroknot_ml.learning_events import EventValidationError, parse_timestamp
from neuroknot_ml.learning_history import EventConflictError
from neuroknot_ml.production_repository import RowPredictionRepository

from .audit_storage import run_case
from .benchmark import seed_workload


class LockedClockCandidate(RowPredictionRepository):
    @staticmethod
    def _clock(db, count, occurred_at, applied_at, *, expires_at=None):
        # LockRows in the materialized CTE must yield the row before the outer
        # SELECT evaluates the volatile clock. Waiting for the lock is included.
        head = db.execute(
            "WITH head AS MATERIALIZED (SELECT sequence, last_at FROM pred_cursor FOR UPDATE) "
            "SELECT sequence, last_at, clock_timestamp() AS now FROM head"
        ).fetchone()
        sequence, previous, now = head["sequence"], head["last_at"], head["now"]
        if expires_at is not None and now >= expires_at:
            raise EventConflictError("recommendation plan expired")
        if applied_at is None:
            applied = max(now, previous) if previous is not None else now
        else:
            applied = parse_timestamp(applied_at, "applied_at")
            if previous is not None and applied < previous:
                raise EventValidationError("applied_at must be nondecreasing")
        occurred = parse_timestamp(occurred_at) if occurred_at is not None else applied
        if occurred > applied:
            raise EventValidationError("applied_at cannot precede occurred_at")
        db.execute("UPDATE pred_cursor SET sequence = %s, last_at = %s", (sequence + count, applied))
        return sequence + 1, occurred, applied


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pool", default=8, type=int)
    parser.add_argument("--concurrency", default=32, type=int)
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn or args.output.exists():
        parser.error("set an isolated PostgreSQL 17 DSN and choose an unused output")
    samples, warmup = 112, 12
    checkpoint = seed_workload(100, 5, samples + warmup, "independent").checkpoint()
    raw = []
    baseline = ("baseline", RowPredictionRepository)
    candidate = ("locked_clock", LockedClockCandidate)
    for pair, order in enumerate(((baseline, candidate), (candidate, baseline), (baseline, candidate)), start=1):
        for name, cls in order:
            result = run_case(dsn, checkpoint, "independent", args.pool, args.concurrency, samples,
                              warmup, server_clock=True, repository_type=cls)
            raw.append({"pair": pair, "candidate": name, **result})
    pairs = []
    for pair in range(1, 4):
        results = {row["candidate"]: row for row in raw if row["pair"] == pair}
        measures = []
        for phase in ("wall_ms", "cursor_acquired_to_commit"):
            old = results["baseline"]["operations"]["answer"][phase]["p95_ms"]
            new = results["locked_clock"]["operations"]["answer"][phase]["p95_ms"]
            measures.append({"phase": phase, "baseline_p95_ms": old, "candidate_p95_ms": new,
                             "relative_improvement": 1 - new / old})
        pairs.append(measures)
    thresholds = {"wall_ms": 0.10, "cursor_acquired_to_commit": 0.05}
    passed = not any(row["errors"] for row in raw) and all(
        sum(pair[index]["relative_improvement"] >= threshold for pair in pairs) >= 2
        for index, threshold in enumerate(thresholds.values())
    )
    args.output.write_text(json.dumps({"thresholds": thresholds, "adoption_gate_passed": passed,
                                       "paired_results": pairs, "cases": raw}, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
