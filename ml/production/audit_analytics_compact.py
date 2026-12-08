"""Compare full and compact Analytics using the same single-user PostgreSQL history."""

import argparse
from contextlib import ExitStack
from datetime import timedelta
import json
import os
from pathlib import Path
from time import perf_counter_ns

from neuroknot_ml.production_repository import RowPredictionRepository

from .audit_storage import dated_history
from .benchmark import HERE, create_pool, latency


def measure(dsn, sessions, samples):
    service, start = dated_history(sessions)
    state = service.checkpoint()
    anchor = state["history"]["through_sequence"]
    options = {"as_of": (start + timedelta(hours=6 * sessions)).isoformat(),
               "timezone_name": "Asia/Seoul", "through_sequence": anchor}
    durations = {"full": [], "compact": []}
    with ExitStack() as resources:
        pool = create_pool(dsn, HERE / "schema.sql", resources, 1)
        repository = RowPredictionRepository(pool.connection)
        repository.import_checkpoint(state)

        def report(compact):
            return repository.analyze("history-audit", include_theta_history=not compact, **options)

        full = report(False)
        for skill in full["skills"].values():
            del skill["theta_history"]
        assert report(True) == full
        for iteration in range(samples):
            order = (True, False) if iteration % 2 else (False, True)
            for compact in order:
                tick = perf_counter_ns()
                report(compact)
                durations["compact" if compact else "full"].append((perf_counter_ns() - tick) / 1e6)
    return {"events": anchor, "sessions": sessions, "paired_samples": samples, "warmup_reads": 2,
            "exact_compact_parity": True, "latency": {name: latency(times) for name, times in durations.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--sessions", type=int, default=2500)
    parser.add_argument("--samples", type=int, default=24)
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn or args.output.exists() or args.sessions < 1 or args.samples < 2:
        parser.error("set an isolated PostgreSQL DSN and choose a new output with valid sample sizes")
    args.output.write_text(json.dumps(measure(dsn, args.sessions, args.samples), indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
