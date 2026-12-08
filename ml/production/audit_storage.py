"""Measure normalized PostgreSQL contention and user-history growth."""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
import json
import os
from pathlib import Path
import platform
from statistics import median, quantiles
from threading import Event, Thread
from time import perf_counter_ns, process_time_ns

import psycopg

from neuroknot_ml import production_repository
from neuroknot_ml.elo import EloModel
from neuroknot_ml.persistence import PostgresPredictionRepository
from neuroknot_ml.learning_analytics import analyze_user
from neuroknot_ml.production_repository import RowPredictionRepository
from neuroknot_ml.service_workflow import PredictionService
from scripts.run_service_workflow import SUNDAY, load_fixtures

from .benchmark import HERE, create_pool, seed_workload

try:
    import psutil
except ImportError:  # Optional benchmark-only OS counters.
    psutil = None


_MEASUREMENT = ContextVar("storage_audit_measurement", default=None)
_PHASES = ("pool_checkout", "transaction", "sql_execution", "elo_python", "commit", "user_lock_sql",
           "receipt_lock_sql", "item_lock_sql", "cursor_lock_sql", "cursor_acquired_to_commit")
_DB_COUNTERS = (
    "blks_read", "blks_hit", "tup_returned", "tup_fetched", "tup_inserted", "tup_updated",
    "tup_deleted", "blk_read_time", "blk_write_time", "deadlocks",
)


def milliseconds(start, end=None):
    return ((perf_counter_ns() if end is None else end) - start) / 1e6


def distribution(samples):
    if not samples:
        return None
    values = quantiles(samples, n=100, method="inclusive") if len(samples) > 1 else samples * 99
    return {"p50_ms": median(samples), "p95_ms": values[94], "p99_ms": values[98]}


def lock_query(query):
    normalized = query.lower() if isinstance(query, str) else ""
    if "pg_advisory_xact_lock" in normalized:
        return "receipt_lock_sql"
    if "for update" not in normalized and "for share" not in normalized:
        return None
    for name, stage in (("pred_cursor", "cursor_lock_sql"), ("pred_user", "user_lock_sql"),
                        ("pred_item", "item_lock_sql")):
        if name in normalized:
            return stage
    return "other_lock_sql"


class TimedCursor(psycopg.Cursor):
    def execute(self, query, params=None, **kwargs):
        measurement = _MEASUREMENT.get()
        if measurement is None:
            return super().execute(query, params, **kwargs)
        phase = lock_query(query)
        start = perf_counter_ns()
        try:
            result = super().execute(query, params, **kwargs)
            if phase == "cursor_lock_sql":
                measurement["cursor_acquired_ns"] = perf_counter_ns()
            return result
        finally:
            measurement["sql_statements"] += 1
            elapsed = milliseconds(start)
            measurement["sql_execution"] += elapsed
            if phase:
                measurement[phase] = elapsed


class TimedElo(EloModel):
    @classmethod
    def from_state(cls, state):
        start = perf_counter_ns()
        model = super().from_state(state)
        measurement = _MEASUREMENT.get()
        if measurement is not None:
            measurement["elo_python"] += milliseconds(start)
        return model

    def predict(self, user_id, item_id):
        measurement = _MEASUREMENT.get()
        if measurement is None or measurement.get("inside_elo_update"):
            return super().predict(user_id, item_id)
        start = perf_counter_ns()
        try:
            return super().predict(user_id, item_id)
        finally:
            measurement["elo_python"] += milliseconds(start)

    def update(self, user_id, item_id, is_correct):
        measurement = _MEASUREMENT.get()
        if measurement is None:
            return super().update(user_id, item_id, is_correct)
        measurement["inside_elo_update"] = True
        start = perf_counter_ns()
        try:
            return super().update(user_id, item_id, is_correct)
        finally:
            measurement.pop("inside_elo_update")
            measurement["elo_python"] += milliseconds(start)


@contextmanager
def timed_elo():
    before = production_repository.EloModel
    production_repository.EloModel = TimedElo
    try:
        yield
    finally:
        production_repository.EloModel = before


@contextmanager
def timed_checkout(pool):
    measurement = _MEASUREMENT.get()
    start = perf_counter_ns()
    conn = pool.getconn()
    acquired = perf_counter_ns()
    previous = conn.cursor_factory
    conn.cursor_factory = TimedCursor
    if measurement is not None:
        measurement["pool_checkout"] = milliseconds(start, acquired)
    try:
        yield conn
    except BaseException:
        conn.rollback()
        raise
    else:
        commit_start = perf_counter_ns()
        conn.commit()
        if measurement is not None:
            measurement["commit"] = milliseconds(commit_start)
    finally:
        if measurement is not None:
            end = perf_counter_ns()
            measurement["transaction"] = milliseconds(acquired, end)
            cursor = measurement.pop("cursor_acquired_ns", None)
            if cursor is not None:
                measurement["cursor_acquired_to_commit"] = milliseconds(cursor, end)
        conn.cursor_factory = previous
        pool.putconn(conn)


def pool_pids(pool, size):
    with ExitStack() as stack:
        return [stack.enter_context(pool.connection()).info.backend_pid for _ in range(size)]


def database_counters(connection):
    return dict(zip(_DB_COUNTERS, connection.execute(
        "SELECT " + ", ".join(_DB_COUNTERS) + " FROM pg_stat_database WHERE datname = current_database()",
    ).fetchone(), strict=True))


def process_metrics(pids, local_postgres_processes):
    if psutil is None:
        return None
    result = {"backend_cpu_ms": None, "backend_rss_sum_bytes": None,
              "client_rss_bytes": psutil.Process().memory_info().rss}
    if local_postgres_processes:
        cpu_ms = 0.0
        rss_bytes = 0
        try:
            for pid in pids:
                process = psutil.Process(pid)
                if process.name().lower() not in {"postgres", "postgres.exe"}:
                    raise ValueError("backend PID does not match a PostgreSQL process on this host")
                cpu = process.cpu_times()
                cpu_ms += (cpu.user + cpu.system) * 1e3
                rss_bytes += process.memory_info().rss
            result.update(backend_cpu_ms=cpu_ms, backend_rss_sum_bytes=rss_bytes)
        except (psutil.Error, ValueError) as error:
            result["backend_metrics_unavailable"] = type(error).__name__
    return result


def flush_pool_counters(pool, size):
    with ExitStack() as stack:
        for _ in range(size):
            conn = stack.enter_context(pool.connection())
            conn.execute("SELECT pg_stat_force_next_flush()")


def observe_locks(dsn, pids, stop, started, output):
    try:
        with psycopg.connect(dsn, connect_timeout=5, autocommit=True) as conn:
            started.set()
            while not stop.is_set():
                rows = conn.execute(
                    "SELECT wait_event, query FROM pg_stat_activity "
                    "WHERE pid = ANY(%s) AND wait_event_type = 'Lock'", (pids,),
                ).fetchall()
                output["polls"] += 1
                output["lock_observations"].update(f"{lock_query(query) or 'other'}:{event}" for event, query in rows)
                stop.wait(0.008)
    except psycopg.Error as error:
        output["error"] = type(error).__name__
        started.set()


def record_call(operation, action):
    sample = {"operation": operation, "sql_statements": 0, "sql_execution": 0.0, "elo_python": 0.0}
    token = _MEASUREMENT.set(sample)
    start = perf_counter_ns()
    try:
        payload = action()
        if operation == "answer" and payload["is_retry"]:
            sample["outcome"] = "unexpected_retry"
        else:
            sample["outcome"] = "ok"
    except (psycopg.Error, ValueError, LookupError) as error:
        sample["outcome"] = type(error).__name__
        if isinstance(error, psycopg.Error):
            sample["sqlstate"] = error.sqlstate
    finally:
        sample["wall_ms"] = milliseconds(start)
        _MEASUREMENT.reset(token)
    return sample


def summarize_requests(samples):
    by_operation = {}
    for operation in sorted({sample["operation"] for sample in samples}):
        group = [sample for sample in samples if sample["operation"] == operation]
        by_operation[operation] = {
            "outcomes": dict(Counter(sample["outcome"] for sample in group)),
            **{phase: distribution([sample[phase] for sample in group if phase in sample])
               for phase in ("wall_ms", *_PHASES)},
        }
    return by_operation


def run_case(dsn, checkpoint, scenario, pool_size, concurrency, repeats, warmup, *,
             server_clock=False, repository_type=RowPredictionRepository, local_postgres_processes=False):
    pending = [row["envelope"]["event"] for row in checkpoint["history"]["journal"][-(warmup + repeats):]]
    with ExitStack() as stack, psycopg.connect(dsn, connect_timeout=5, autocommit=True) as admin, timed_elo():
        pool = create_pool(dsn, HERE / "schema.sql", stack, pool_size)
        repo = repository_type(lambda: timed_checkout(pool))
        repo.import_checkpoint(checkpoint)
        candidates = [event["passage_id"] for event in pending]
        clock = {"occurred_at": SUNDAY}
        if not server_clock:
            clock["applied_at"] = SUNDAY

        def request(index):
            event = pending[index]
            operation = ("answer", "recommend", "analytics")[index % 3] if scenario == "mixed" else "answer"
            if operation == "recommend":
                return record_call(operation, lambda: repo.recommend("user-0", candidate_passage_ids=candidates))
            if operation == "analytics":
                return record_call(operation, lambda: repo.analyze("user-0", as_of=SUNDAY))
            return record_call(operation, lambda: repo.submit_answer(
                event["user_id"], exposure_id=event["exposure_id"], item_id=event["item_ids"][0],
                submission_id=f"{event['exposure_id']}:audit", choice_index=0, **clock,
            ))

        for index in range(warmup):
            sample = request(index)
            if sample["outcome"] != "ok":
                raise RuntimeError(f"warmup failed: {sample['outcome']}")
        pids = pool_pids(pool, pool_size)
        with pool.connection() as conn:
            sequence_before = conn.execute("SELECT sequence FROM pred_cursor").fetchone()[0]
        flush_pool_counters(pool, pool_size)
        before = database_counters(admin)
        before_lsn = admin.execute("SELECT pg_current_wal_insert_lsn()::text").fetchone()[0]
        os_before = process_metrics(pids, local_postgres_processes)
        stop, started = Event(), Event()
        monitor = {"polls": 0, "lock_observations": Counter()}
        observer = Thread(target=observe_locks, args=(dsn, pids, stop, started, monitor), daemon=True)
        observer.start()
        if not started.wait(5):
            raise RuntimeError("lock observer failed to start")
        try:
            client_start = process_time_ns()
            start = perf_counter_ns()
            with ThreadPoolExecutor(max_workers=concurrency) as workers:
                samples = list(workers.map(request, range(warmup, warmup + repeats)))
            elapsed = milliseconds(start)
            client_cpu_ms = (process_time_ns() - client_start) / 1e6
        finally:
            stop.set()
            observer.join(timeout=5)
        if "error" in monitor or observer.is_alive() or monitor["polls"] == 0:
            raise RuntimeError(f"lock sampling failed: {monitor.get('error', 'no completed poll')}")
        os_after = process_metrics(pids, local_postgres_processes)
        bytes_written = int(admin.execute(
            "SELECT pg_wal_lsn_diff(pg_current_wal_insert_lsn(), %s::pg_lsn)", (before_lsn,),
        ).fetchone()[0])
        flush_pool_counters(pool, pool_size)
        after = database_counters(admin)
        with pool.connection() as conn:
            sequence_after = conn.execute("SELECT sequence FROM pred_cursor").fetchone()[0]
        produced = sequence_after - sequence_before
        committed = sum(sample["operation"] == "answer" and sample["outcome"] == "ok" for sample in samples)
        if produced != committed * 2:
            raise RuntimeError(f"expected {committed * 2} answer/completion events, got {produced}")
        return {
            "scenario": scenario, "pool_size": pool_size, "concurrency": concurrency,
            "server_clock": server_clock,
            "initial_events": sequence_before, "measured_requests": len(samples), "warmup_requests": warmup,
            "elapsed_ms": elapsed, "requests_per_second": len(samples) * 1e3 / elapsed,
            "errors": sum(sample["outcome"] != "ok" for sample in samples),
            "committed_answers": committed, "allocated_events": produced,
            "client_cpu_ms": client_cpu_ms, "os_start": os_before, "os_end": os_after,
            "wal_bytes_cluster_lsn": bytes_written,
            "pg_database_counter_deltas": {name: after[name] - before[name] for name in _DB_COUNTERS},
            "lock_sampling": monitor, "operations": summarize_requests(samples), "samples": samples,
        }


def dated_history(sessions):
    """Make a single-user history across weeks with delayed submissions and four skills."""
    service = PredictionService()
    fixtures = load_fixtures()
    service.set_question_count("history-audit", 1)
    base = datetime(2025, 1, 5, 14, 58, tzinfo=UTC)
    for index in range(sessions):
        fixture = fixtures[index % len(fixtures)]
        passage = f"history-audit-{index}"
        generated = {**fixture["generated"], "passage_id": passage}
        quiz = service.register_quiz(generated, quiz_version="1", passage_body=fixture["passage"]["body"])
        start = base + timedelta(hours=6 * index)
        arrived = start + timedelta(minutes=index % 5 + 1)
        shown = service.confirm_exposure(
            "history-audit", exposure_id=passage, passage_id=passage, quiz_version=quiz["quiz_version"],
            occurred_at=start.isoformat(), applied_at=start.isoformat(),
        )
        service.submit_answer(
            "history-audit", exposure_id=passage, item_id=shown["quiz"]["questions"][0]["item_id"],
            submission_id=passage, choice_index=index % 4, occurred_at=start.isoformat(), applied_at=arrived.isoformat(),
        )
    return service, base


def time_reads(query, expected, repeats):
    assert query() == expected
    durations = []
    for _ in range(repeats):
        start = perf_counter_ns()
        result = query()
        durations.append(milliseconds(start))
        if result != expected:
            raise RuntimeError("Analytics parity differs from the reference")
    return {**distribution(durations), "samples_ms": durations}


def run_history(dsn, lengths, repeats):
    for sessions in lengths:
        service, base = dated_history(sessions)
        state = service.checkpoint()
        head = int(state["history"]["through_sequence"])
        options = (
            ("current_seoul", "Asia/Seoul", base + timedelta(hours=6 * sessions), None),
            ("historical_utc", "UTC", base + timedelta(hours=6 * (sessions // 2)), None),
            ("historical_new_york", "America/New_York", base + timedelta(hours=6 * sessions), head // 2),
        )
        with ExitStack() as stack:
            pool = create_pool(dsn, HERE / "schema.sql", stack, 1)
            original_pool = create_pool(dsn, HERE.parent / "finalization/persistence_schema.sql", stack, 1)
            rows = RowPredictionRepository(pool.connection)
            original = PostgresPredictionRepository(original_pool.connection)
            rows.import_checkpoint(state)
            original.initialize(service)
            for name, zone, cutoff, sequence in options:
                parameters = {"as_of": cutoff.isoformat(), "timezone_name": zone, "through_sequence": sequence}
                def baseline(engine):
                    return analyze_user(engine._history, "history-audit", **parameters)

                expected = baseline(service)
                row_result = time_reads(lambda: rows.analyze("history-audit", **parameters), expected, repeats)
                old_result = time_reads(lambda: original.read(baseline), expected, repeats)
                summary = {
                    **expected, "skills": {
                        name: {key: value for key, value in entry.items() if key != "theta_history"}
                        for name, entry in expected["skills"].items()
                    },
                }
                with pool.connection() as connection:
                    plan = connection.execute(
                        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "
                        "SELECT sequence, applied_at, event, attempt FROM pred_event "
                        "WHERE user_id = %s AND applied_at <= %s AND sequence <= %s ORDER BY sequence",
                        ("history-audit", cutoff, head if sequence is None else sequence),
                    ).fetchone()[0][0]
                yield {
                    "sessions": sessions, "event_count": head, "condition": name, "timezone": zone,
                    "through_sequence": sequence, "as_of": cutoff.isoformat(), "warmup": 1,
                    "complete_report_json_bytes": len(json.dumps(expected, ensure_ascii=False,
                                                                separators=(",", ":")).encode("utf-8")),
                    "report_without_theta_series_bytes": len(json.dumps(summary, ensure_ascii=False,
                                                                       separators=(",", ":")).encode("utf-8")),
                    "history_points": sum(len(skill["theta_history"]) for skill in expected["skills"].values()),
                    "snapshot": old_result, "rows": row_result, "exact_parity": True, "event_query_plan": plan,
                }


def comma_numbers(text):
    values = tuple(int(part) for part in text.split(","))
    if any(value < 1 for value in values) or len(set(values)) != len(values):
        raise argparse.ArgumentTypeError("use distinct positive comma-separated sizes")
    return values


def write_progress(path, value):
    partial = path.with_suffix(path.suffix + ".partial")
    partial.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    partial.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("matrix", "history"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--pools", type=comma_numbers, default=(4, 8, 16, 32))
    parser.add_argument("--concurrency", type=comma_numbers, default=(1, 4, 16, 32, 64))
    parser.add_argument("--scenarios", nargs="+", choices=("independent", "shared-item", "same-user", "mixed"),
                        default=("independent", "shared-item", "same-user", "mixed"))
    parser.add_argument("--repeats", type=int, default=100)
    parser.add_argument("--warmup", type=int, default=8)
    parser.add_argument("--starting-users", type=int, default=100)
    parser.add_argument("--starting-sessions", type=int, default=5)
    parser.add_argument("--server-clock", action="store_true")
    parser.add_argument("--local-postgres-processes", action="store_true",
                        help="read backend CPU/RSS only for a native PostgreSQL server on this host")
    parser.add_argument("--history-sessions", type=comma_numbers, default=(100, 1000, 2500))
    args = parser.parse_args()
    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn or args.repeats < 2 or args.warmup < 1 or min(args.starting_users, args.starting_sessions) < 1:
        parser.error("set an isolated PostgreSQL 17 DSN and use positive sizes with two or more measured requests")
    if args.output.exists():
        parser.error("choose an unused --output path to preserve prior raw measurements")
    with psycopg.connect(dsn, connect_timeout=5) as conn:
        if not 170000 <= conn.info.server_version < 180000:
            parser.error("this profile requires PostgreSQL 17")
        server = conn.info.server_version
    report = {
        "mode": args.mode, "complete": False,
        "environment": {
            "platform": platform.platform(), "python": platform.python_version(),
            "cpu": os.getenv("PROCESSOR_IDENTIFIER", platform.processor()), "logical_cpus": os.cpu_count(),
            "postgres": server, "psycopg": psycopg.__version__, "psycopg_pool": version("psycopg-pool"),
            "psutil": psutil.__version__ if psutil else None,
        },
        "arguments": {key: value for key, value in vars(args).items() if key != "output"},
        "results": [],
    }
    write_progress(args.output, report)
    if args.mode == "matrix":
        for scenario in args.scenarios:
            checkpoint = seed_workload(args.starting_users, args.starting_sessions, args.repeats + args.warmup,
                                       "independent" if scenario == "mixed" else scenario).checkpoint()
            for pool_size in args.pools:
                for concurrency in args.concurrency:
                    report["results"].append(run_case(dsn, checkpoint, scenario, pool_size, concurrency,
                                                      args.repeats, args.warmup, server_clock=args.server_clock,
                                                      local_postgres_processes=args.local_postgres_processes))
                    write_progress(args.output, report)
    else:
        report["arguments"]["warmup"] = 1
        for case in run_history(dsn, args.history_sessions, args.repeats):
            report["results"].append(case)
            write_progress(args.output, report)
    report["complete"] = True
    write_progress(args.output, report)


if __name__ == "__main__":
    main()
