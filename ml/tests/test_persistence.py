import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from uuid import uuid4

import pytest

from neuroknot_ml import service_workflow
from neuroknot_ml.learning_history import EventConflictError
from neuroknot_ml.learning_events import EventValidationError, parse_timestamp
from neuroknot_ml.persistence import MemoryPredictionRepository, PostgresPredictionRepository
from neuroknot_ml.service_workflow import PredictionService
from scripts.run_service_workflow import SUNDAY, load_fixtures


CLOCK = {"occurred_at": SUNDAY, "applied_at": SUNDAY}


@pytest.fixture(params=["memory", "postgres17"])
def repositories(request):
    if request.param == "memory":
        repository = MemoryPredictionRepository()
        yield repository, repository, None
        return

    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("set PREDICTION_TEST_POSTGRES_DSN to an isolated PostgreSQL 17 test database")

    import psycopg
    from psycopg import sql

    schema = sql.Identifier(f"prediction_test_{uuid4().hex}")

    def connect():
        return psycopg.connect(dsn, options=f"-c search_path={schema.as_string(None)}", connect_timeout=5)

    ddl = Path(__file__).resolve().parents[1] / "finalization" / "persistence_schema.sql"
    with psycopg.connect(dsn, connect_timeout=5) as connection:
        assert 170000 <= connection.info.server_version < 180000
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))

    try:
        with connect() as connection:
            connection.execute(ddl.read_text(encoding="utf-8"))
        first = PostgresPredictionRepository(connect)
        second = PostgresPredictionRepository(connect)
        first.initialize()
        second.initialize()
        yield first, second, connect
    finally:
        with psycopg.connect(dsn, connect_timeout=5) as connection:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


def publish(service):
    fixture = load_fixtures()[0]
    return service.register_quiz(
        fixture["generated"], quiz_version="release-1", passage_body=fixture["passage"]["body"],
    )


def expose(service, quiz, user_id, exposure_id):
    return service.confirm_exposure(
        user_id, exposure_id=exposure_id, passage_id=quiz["passage_id"],
        quiz_version=quiz["quiz_version"], **CLOCK,
    )


def submit(service, quiz, user_id, exposure_id, submission_id, choice_index=0):
    return service.submit_answer(
        user_id, exposure_id=exposure_id, item_id=quiz["questions"][0]["item_id"],
        submission_id=submission_id, choice_index=choice_index, **CLOCK,
    )


def test_workers_commit_shared_item_updates_once_and_retry_after_checkout(repositories):
    left, right, connect = repositories
    quiz = left.execute(publish)
    for user in ("u1", "u2"):
        left.execute(lambda service: expose(service, quiz, user, user + "-x"))

    barrier = Barrier(2, timeout=5)

    def write(repo, user, submission):
        barrier.wait()
        return repo.execute(lambda service: submit(service, quiz, user, user + "-x", submission))

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(write, left, "u1", "s1")
        f2 = pool.submit(write, right, "u2", "s2")
        receipts = [f1.result(timeout=15), f2.result(timeout=15)]

    assert {receipt["sequence"] for receipt in receipts} == {"3", "4"}
    assert not any(receipt["is_retry"] for receipt in receipts)
    state = right.read(PredictionService.checkpoint)
    history = state["history"]
    item = quiz["questions"][0]["item_id"]
    assert history["model"]["items"][item]["attempts"] == 2
    assert right.execute(lambda service: submit(service, quiz, "u1", "u1-x", "s1")) == receipts[0]
    with pytest.raises(EventConflictError):
        right.execute(lambda service: submit(service, quiz, "u1", "u1-x", "s1", choice_index=2))
    assert left.read(PredictionService.checkpoint) == state

    if connect is not None:
        with connect() as connection:
            rows = connection.execute("SELECT sequence, record FROM prediction_events ORDER BY sequence").fetchall()
        assert rows == [(int(record["envelope"]["sequence"]), record) for record in history["journal"]]


def test_rollback_discards_model_event_and_receipt(repositories):
    left, right, connect = repositories
    quiz = left.execute(publish)
    left.execute(lambda service: service.set_question_count("u1", 1))
    exposure = left.execute(lambda service: expose(service, quiz, "u1", "x1"))
    quiz = exposure["quiz"]
    before = right.read(PredictionService.checkpoint)

    def broken(service):
        submit(service, quiz, "u1", "x1", "s1")
        raise RuntimeError("before commit")

    with pytest.raises(RuntimeError, match="before commit"):
        left.execute(broken)
    assert right.read(PredictionService.checkpoint) == before

    if connect is not None:
        from psycopg.errors import CheckViolation

        with connect() as connection:
            connection.execute(
                """
                ALTER TABLE prediction_heads ADD CONSTRAINT test_sequence_limit
                CHECK (checkpoint #>> '{history,through_sequence}' = '1')
                """
            )
        with pytest.raises(CheckViolation, match="test_sequence_limit"):
            left.execute(lambda service: submit(service, quiz, "u1", "x1", "s1"))
        with connect() as connection:
            rows = connection.execute("SELECT sequence FROM prediction_events").fetchall()
            assert rows == [(1,)]
            connection.execute("ALTER TABLE prediction_heads DROP CONSTRAINT test_sequence_limit")
        assert right.read(PredictionService.checkpoint) == before

    committed = right.execute(lambda service: submit(service, quiz, "u1", "x1", "s1"))
    assert committed["sequence"] == "2"
    state = left.read(PredictionService.checkpoint)
    assert state["history"]["through_sequence"] == "3"
    assert state == right.read(PredictionService.checkpoint)


def test_preferences_and_exposure_stay_consistent_across_worker_instances(repositories):
    left, right, _ = repositories
    quiz = left.execute(publish)
    left.execute(lambda service: service.set_question_count("u1", 1))
    exposure = right.execute(lambda service: expose(service, quiz, "u1", "x1"))
    right.execute(lambda service: service.set_question_count("u1", 2))

    assert len(exposure["quiz"]["questions"]) == 1
    assert left.execute(lambda service: expose(service, quiz, "u1", "x1")) == exposure
    receipt = right.execute(lambda service: submit(service, exposure["quiz"], "u1", "x1", "s1"))
    completed_state = left.read(PredictionService.checkpoint)
    done = left.execute(lambda service: service.complete_learning("u1", exposure_id="x1", **CLOCK))
    assert done["sequence"] == str(int(receipt["sequence"]) + 1)
    assert left.read(PredictionService.checkpoint) == completed_state
    assert left.execute(lambda service: submit(service, exposure["quiz"], "u1", "x1", "s1")) == receipt
    other_user = right.execute(lambda service: expose(service, quiz, "u2", "x2"))
    assert len(other_user["quiz"]["questions"]) == 3
    state = left.read(PredictionService.checkpoint)
    restored = PredictionService.from_checkpoint(json.loads(json.dumps(state, allow_nan=False)))
    assert expose(restored, quiz, "u1", "x1") == exposure
    assert restored.complete_learning("u1", exposure_id="x1", **CLOCK) == done


def test_legacy_checkpoint_and_scaled_release_preserve_difficulty_and_stats(repositories, monkeypatch):
    _, _, connect = repositories
    fixture = load_fixtures()[0]
    generated = fixture["generated"]
    generated["quiz"]["difficulty_hint"] = 5

    def publish_version(service, version):
        return service.register_quiz(
            generated, quiz_version=version, passage_body=fixture["passage"]["body"],
            item_difficulties={0: 5},
        )

    legacy = PredictionService()
    with monkeypatch.context() as old_settings:
        old_settings.setattr(service_workflow, "_ITEM_HINT_SCALE", 1.0)
        old_settings.setattr(service_workflow, "_PASSAGE_HINT_SCALE", 1.0)
        old_quiz = publish_version(legacy, "legacy")
    expose(legacy, old_quiz, "old-user", "old-x")
    submit(legacy, old_quiz, "old-user", "old-x", "old-answer")
    old_state = legacy.checkpoint()
    old_state["version"] = 1
    del old_state["question_counts"]
    old_state["history"]["journal"][0]["envelope"]["event"]["policy_version"] = None
    old_id = old_quiz["questions"][0]["item_id"]
    legacy_item = old_state["history"]["model"]["items"][old_id]
    assert legacy_item["attempts"] == 1

    migrated = PredictionService.from_checkpoint(old_state)
    if connect is None:
        writer = reader = MemoryPredictionRepository(migrated)
    else:
        writer = PostgresPredictionRepository(connect, "migration-test")
        reader = PostgresPredictionRepository(connect, "migration-test")
        writer.initialize(migrated)
        with connect() as connection:
            connection.execute(
                "UPDATE prediction_heads SET checkpoint = %s::jsonb WHERE stream_id = %s",
                (json.dumps(old_state, allow_nan=False), "migration-test"),
            )

    new_quiz = writer.execute(lambda service: publish_version(service, "scaled"))
    assert writer.execute(lambda service: publish_version(service, "legacy")) == old_quiz
    state = reader.read(PredictionService.checkpoint)
    history = state["history"]
    items = history["model"]["items"]
    catalog = {item["item_id"]: item for item in history["catalog"]["items"]}
    new_ids = [question["item_id"] for question in new_quiz["questions"]]
    assert items[old_id] == legacy_item
    assert "difficulty_scale" not in catalog[old_id]
    assert [catalog[item_id]["difficulty_scale"] for item_id in new_ids] == [0.75, 0.35, 0.35]
    assert [items[item_id]["difficulty"] for item_id in new_ids] == pytest.approx([1.2, 0.56, 0.56])
    assert [items[item_id]["attempts"] for item_id in new_ids] == [0, 0, 0]

    writer.execute(lambda service: expose(service, new_quiz, "new-user", "new-x"))
    writer.execute(lambda service: submit(service, new_quiz, "new-user", "new-x", "new-answer"))
    for user_id in ("old-user", "new-user"):
        summary = reader.read(lambda service: service.analyze(user_id, as_of=SUNDAY))["summary"]
        assert (summary["exposed_items"], summary["first_attempts"]) == (3, 1)
    persisted = reader.read(PredictionService.checkpoint)["history"]
    assert persisted["model"]["items"][old_id] == legacy_item
    assert persisted["model"]["items"][new_ids[0]]["attempts"] == 1
    assert persisted["journal"][-1]["attempt"]["difficulty_before"] == pytest.approx(1.2)


def test_lock_order_sets_application_time_and_allows_same_request_retry(repositories):
    left, right, _ = repositories
    quiz = left.execute(publish)
    for user in ("u1", "u2"):
        left.execute(lambda service: expose(service, quiz, user, f"{user}-x"))
    locked, waiting = Event(), Event()
    earlier = "2026-01-04T15:00:00Z"
    later = "2026-01-04T15:01:00Z"

    def answer(service, user, occurred_at, applied_at):
        return service.submit_answer(
            user, exposure_id=f"{user}-x", item_id=quiz["questions"][0]["item_id"],
            submission_id=f"{user}-answer", choice_index=0, occurred_at=occurred_at, applied_at=applied_at,
        )

    def commits_later_timestamp_first(service):
        locked.set()
        assert waiting.wait(5)
        return answer(service, "u1", later, later)

    def commits_older_timestamp_second():
        assert locked.wait(5)
        waiting.set()
        return right.execute(lambda service: answer(service, "u2", earlier, earlier))

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(left.execute, commits_later_timestamp_first)
        stale = pool.submit(commits_older_timestamp_second)
        assert first.result(timeout=15)["sequence"] == "3"
        with pytest.raises(EventValidationError, match="nondecreasing"):
            stale.result(timeout=15)
    assert right.read(PredictionService.checkpoint)["history"]["through_sequence"] == "3"

    barrier = Barrier(2, timeout=5)

    def retry(repo):
        barrier.wait()
        return repo.execute_timed(lambda service, applied_at: answer(service, "u2", earlier, applied_at))

    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(retry, (left, right)))
    assert receipts[0] == receipts[1]
    assert receipts[0]["sequence"] == "4"
    history = left.read(PredictionService.checkpoint)["history"]
    last = history["journal"][-1]["envelope"]
    assert last["event"]["occurred_at"] == earlier
    assert parse_timestamp(last["applied_at"]) >= parse_timestamp(later)
    assert history["through_sequence"] == "4"
    assert history["model"]["items"][quiz["questions"][0]["item_id"]]["attempts"] == 2
