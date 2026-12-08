"""Compare exact recommendation and historical Analytics on the same PostgreSQL data."""

import argparse
import json
import os
from contextlib import ExitStack
from time import perf_counter_ns

from finalization.profile_persistence import seeded_service
from neuroknot_ml.persistence import PostgresPredictionRepository
from neuroknot_ml.production_repository import RowPredictionRepository
from scripts.run_service_workflow import MONDAY, load_fixtures

from .benchmark import HERE, create_pool, latency


def measure(action, repeats):
    action()
    times = []
    for _ in range(repeats):
        start = perf_counter_ns()
        action()
        times.append((perf_counter_ns() - start) / 1_000_000)
    return latency(times)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", type=int, default=500)
    parser.add_argument("--repeats", type=int, default=8)
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn or args.candidates < 1 or args.repeats < 2:
        parser.error("use an isolated PostgreSQL 17 DSN, positive candidates and at least two repetitions")
    original, _ = seeded_service(100, 5, 0)
    fixture = load_fixtures()[0]
    candidates = [f"read-fixture-{i}" for i in range(args.candidates)]
    for passage_id in candidates:
        original.register_quiz({**fixture["generated"], "passage_id": passage_id},
                               quiz_version="1", passage_body=fixture["passage"]["body"])

    def recommend(service):
        return service.recommend("user-0", candidate_passage_ids=candidates)

    def analyze(service):
        return service.analyze("user-0", as_of=MONDAY)

    state = original.checkpoint()
    with ExitStack() as stack:
        snapshot_pool = create_pool(dsn, HERE.parent / "finalization/persistence_schema.sql", stack, 1)
        row_pool = create_pool(dsn, HERE / "schema.sql", stack, 1)
        legacy = PostgresPredictionRepository(snapshot_pool.connection)
        rows = RowPredictionRepository(row_pool.connection)
        legacy.initialize(original)
        rows.import_checkpoint(state)
        for action in (recommend, analyze):
            assert legacy.read(action) == action(rows)
        report = {
            action.__name__: {
                "snapshot": measure(lambda: legacy.read(action), args.repeats),
                "rows": measure(lambda: action(rows), args.repeats),
            } for action in (recommend, analyze)
        }
    print(json.dumps({"users": 100, "events": 1500, "candidates": args.candidates, "pool_size": 1,
                      "warmup": 1, "repeats": args.repeats, "exact_parity": True, "results": report}, indent=2))


if __name__ == "__main__":
    main()
