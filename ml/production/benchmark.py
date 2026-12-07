"""Compare the snapshot and normalized repositories with the same pooled workload."""

import argparse
import json
import os
import platform
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter_ns
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg_pool import ConnectionPool

from finalization.profile_persistence import seeded_service
from neuroknot_ml.persistence import PostgresPredictionRepository
from scripts.run_service_workflow import SUNDAY, load_fixtures

HERE = Path(__file__).resolve().parent


def create_pool(dsn, ddl_path, stack, workers):
    namespace = sql.Identifier(f"pred_bench_{uuid4().hex}")

    def drop_schema():
        with psycopg.connect(dsn, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(namespace))

    with psycopg.connect(dsn, connect_timeout=5) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(namespace))
    stack.callback(drop_schema)
    pool = stack.enter_context(ConnectionPool(
        dsn, min_size=workers, max_size=workers, kwargs={
            "options": f"-c search_path={namespace.as_string(None)}", "connect_timeout": 5,
        },
    ))
    pool.wait(10)
    with pool.connection() as connection:
        connection.execute(ddl_path.read_text(encoding="utf-8"))
    return pool


def latency(samples):
    p95, p99 = (quantiles(samples, n=100, method="inclusive")[percentile - 1] for percentile in (95, 99))
    return {"p50_ms": median(samples), "p95_ms": p95, "p99_ms": p99, "samples_ms": samples}


def measure(action, repeats, warmup, workers):
    def request(index):
        before = perf_counter_ns()
        receipt = action(index)
        assert receipt["is_retry"] is False
        return (perf_counter_ns() - before) / 1_000_000

    for index in range(warmup):
        request(index)
    indices = range(warmup, repeats + warmup)
    if workers == 1:
        start = perf_counter_ns()
        samples = list(map(request, indices))
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            start = perf_counter_ns()
            samples = list(executor.map(request, indices))
    elapsed = (perf_counter_ns() - start) / 1e9
    result = latency(samples)
    result["timed_requests_per_second"] = len(samples) / elapsed
    return result


def relation_bytes(pool):
    with pool.connection() as connection:
        return connection.execute(
            """SELECT COALESCE(sum(pg_total_relation_size(oid)), 0)
               FROM pg_class WHERE relnamespace = current_schema()::regnamespace AND relkind = 'r'""",
        ).fetchone()[0]


def seed_workload(users, sessions, pending, scenario):
    if scenario == "same-user":
        return seeded_service(users, sessions, pending)[0]
    base, _ = seeded_service(users, sessions, 0)
    fixture = load_fixtures()[0]
    for index in range(pending):
        passage_id = f"load-{index}" if scenario == "independent" else "load-shared"
        base.register_quiz({**fixture["generated"], "passage_id": passage_id}, quiz_version="1",
                           passage_body=fixture["passage"]["body"], item_difficulties={0: 1, 1: 5, 2: 5})
        user_id = f"load-user-{index}"
        base.set_question_count(user_id, 1)
        base.confirm_exposure(user_id, exposure_id=f"load-x-{index}", passage_id=passage_id,
                              quiz_version="1", occurred_at=SUNDAY, applied_at=SUNDAY)
    return base


def compare(dsn, mode, users, sessions, repeats, warmup, workers, scenario):
    base = seed_workload(users, sessions, repeats + warmup, scenario)
    state = base.checkpoint()
    journal = state["history"]["journal"]
    pending = [record["envelope"]["event"] for record in journal[-(repeats + warmup):]]
    assert all(row["type"] == "exposure" and len(row["item_ids"]) == 1 for row in pending)
    if scenario == "shared-item":
        assert len({row["item_ids"][0] for row in pending}) == 1
    if scenario == "independent":
        assert len({row["item_ids"][0] for row in pending}) == len(pending)

    def submit(engine, index):
        exposure = pending[index]
        return engine.submit_answer(
            exposure["user_id"], exposure_id=exposure["exposure_id"], item_id=exposure["item_ids"][0],
            submission_id=exposure["exposure_id"], choice_index=0, occurred_at=SUNDAY, applied_at=SUNDAY,
        )

    output = {"users": users, "sessions": sessions, "initial_events": len(journal)}
    with ExitStack() as stack:
        if mode in ("snapshot", "both"):
            pool = create_pool(dsn, HERE.parent / "finalization/persistence_schema.sql", stack, workers)
            legacy = PostgresPredictionRepository(pool.connection)
            legacy.initialize(base)
            output["snapshot"] = measure(
                lambda i: legacy.execute(lambda service: submit(service, i)), repeats, warmup, workers,
            )
            output["snapshot"]["relation_bytes"] = relation_bytes(pool)
        if mode in ("rows", "both"):
            from neuroknot_ml.production_repository import RowPredictionRepository

            pool = create_pool(dsn, HERE / "schema.sql", stack, workers)
            rows = RowPredictionRepository(pool.connection)
            rows.import_checkpoint(state)

            output["rows"] = measure(lambda index: submit(rows, index), repeats, warmup, workers)
            output["rows"]["relation_bytes"] = relation_bytes(pool)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("snapshot", "rows", "both"), default="both")
    parser.add_argument("--users", type=int, default=500)
    parser.add_argument("--sessions", type=int, default=5)
    parser.add_argument("--repeats", type=int, default=10)
    parser.add_argument("--warmup", type=int, default=2)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--scenario", choices=("same-user", "independent", "shared-item"), default="same-user")
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn or min(args.users, args.sessions, args.workers) < 1 or args.repeats < 2 or args.warmup < 1:
        parser.error("set an isolated PostgreSQL 17 DSN and use positive sizes with at least two measured requests")
    with psycopg.connect(dsn, connect_timeout=5) as connection:
        server = connection.info.server_version
        if not 170000 <= server < 180000:
            parser.error("benchmark requires PostgreSQL 17")
    print(json.dumps({
        "environment": {"platform": platform.platform(), "python": platform.python_version(),
                        "cpu": os.getenv("PROCESSOR_IDENTIFIER", platform.processor()), "logical_cpus": os.cpu_count(),
                        "postgres": server, "psycopg": psycopg.__version__},
        "mode": args.mode, "pool_size": args.workers, "concurrent_requests": args.workers, "warmup": args.warmup,
        "scenario": args.scenario, "repeats": args.repeats,
        "result": compare(dsn, args.mode, args.users, args.sessions, args.repeats, args.warmup, args.workers, args.scenario),
    }, indent=2, default=int))


if __name__ == "__main__":
    main()
