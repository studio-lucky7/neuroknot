"""Measure local snapshot restoration and isolated PostgreSQL pilot operations."""

import argparse
import json
import os
import platform
from pathlib import Path
from statistics import median, quantiles
from time import perf_counter_ns
from uuid import uuid4

from neuroknot_ml.persistence import PostgresPredictionRepository
from neuroknot_ml.service_workflow import PredictionService
from scripts.run_service_workflow import SUNDAY, load_fixtures


def timed(action, count):
    values = []
    for i in range(count):
        before = perf_counter_ns()
        action(i)
        values.append((perf_counter_ns() - before) / 1_000_000)
    return {"median": median(values), "p95": quantiles(values, n=20, method="inclusive")[18]}


def seeded_service(users, sessions, pending):
    fixture = load_fixtures()[0]
    service = PredictionService()
    for slot in range(sessions):
        generated = {**fixture["generated"], "passage_id": f"benchmark-{slot}"}
        service.register_quiz(generated, quiz_version="1", passage_body=fixture["passage"]["body"])

    def open_session(user, slot):
        exposure = service.confirm_exposure(
            user, exposure_id=f"{user}/{slot}", passage_id=f"benchmark-{slot}", quiz_version="1",
            occurred_at=SUNDAY, applied_at=SUNDAY,
        )
        return exposure["quiz"]["questions"][0]["item_id"]

    def submit(engine, user, slot, item_id):
        return engine.submit_answer(
            user, exposure_id=f"{user}/{slot}", item_id=item_id, submission_id=f"{user}/{slot}",
            choice_index=0, occurred_at=SUNDAY, applied_at=SUNDAY,
        )

    for u in range(users):
        user = f"user-{u}"
        service.set_question_count(user, 1)
        for slot in range(sessions):
            submit(service, user, slot, open_session(user, slot))

    user = "user-0"
    prepared = []
    for index in range(pending):
        slot = sessions + index
        generated = {**fixture["generated"], "passage_id": f"benchmark-{slot}"}
        service.register_quiz(generated, quiz_version="1", passage_body=fixture["passage"]["body"])
        prepared.append((slot, open_session(user, slot)))

    return service, lambda engine, index: submit(engine, user, *prepared[index])


def profile(connect, users, sessions, repeats):
    stream = f"profile-{users}-{sessions}"
    repo = PostgresPredictionRepository(connect, stream)
    service, submit = seeded_service(users, sessions, repeats)
    state = service.checkpoint()
    serialized = json.dumps(state, separators=(",", ":"), allow_nan=False).encode("utf-8")
    repo.initialize(service)
    with connect() as connection:
        jsonb_bytes, = connection.execute(
            "SELECT pg_column_size(checkpoint) FROM prediction_heads WHERE stream_id = %s", (stream,),
        ).fetchone()
    return {
        "users": users, "sessions_per_user": sessions, "initial_event_count": int(state["history"]["through_sequence"]),
        "compact_json_bytes": len(serialized), "postgres_jsonb_bytes": jsonb_bytes,
        "restore_ms": timed(lambda _: PredictionService.from_checkpoint(json.loads(serialized)), repeats),
        "postgres_read_restore_ms": timed(lambda _: repo.read(lambda _: None), repeats),
        "postgres_submit_and_commit_ms": timed(lambda i: repo.execute(lambda engine: submit(engine, i)), repeats),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", default=12, type=int)
    options = parser.parse_args()
    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn or options.repeats < 2:
        parser.error("set PREDICTION_TEST_POSTGRES_DSN to an isolated PG17 database and use --repeats >= 2")

    import psycopg
    from psycopg import sql

    schema = sql.Identifier(f"prediction_profile_{uuid4().hex}")
    ddl = Path(__file__).with_name("persistence_schema.sql").read_text(encoding="utf-8")

    def connect():
        return psycopg.connect(dsn, options=f"-c search_path={schema.as_string(None)}", connect_timeout=5)

    with psycopg.connect(dsn, connect_timeout=5) as connection:
        server = connection.info.server_version
        if not 170000 <= server < 180000:
            raise ValueError("the profile requires PostgreSQL 17")
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
    try:
        with connect() as connection:
            connection.execute(ddl)
        rows = [profile(connect, users, sessions, options.repeats)
                for users, sessions in ((10, 1), (100, 1), (100, 5), (500, 5))]
        print(json.dumps({"platform": platform.platform(), "python": platform.python_version(),
                          "server_version": server, "repeats": options.repeats, "rows": rows}, indent=2))
    finally:
        with psycopg.connect(dsn, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


if __name__ == "__main__":
    main()
