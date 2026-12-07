from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
import os
from threading import Barrier
from uuid import uuid4

import pytest

from neuroknot_ml.learning_history import EventConflictError
from neuroknot_ml.service_workflow import PredictionService
from scripts.run_service_workflow import MONDAY, SUNDAY, load_fixtures


CLOCK = {"occurred_at": SUNDAY, "applied_at": SUNDAY}


@pytest.fixture
def schema_factory():
    dsn = os.environ.get("PREDICTION_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("set PREDICTION_TEST_POSTGRES_DSN to an isolated PostgreSQL 17 test database")
    import psycopg
    from psycopg import sql

    ddl = (Path(__file__).resolve().parents[1] / "production" / "schema.sql").read_text(encoding="utf-8")
    schemas = []

    def create():
        schema = "pred_test_" + uuid4().hex
        schemas.append(schema)
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            assert 170000 <= conn.info.server_version < 180000
            conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

        def connect():
            return psycopg.connect(dsn, options=f"-c search_path={schema}", connect_timeout=5)

        with connect() as conn:
            conn.execute(ddl)
        return connect

    try:
        yield create
    finally:
        with psycopg.connect(dsn, connect_timeout=5) as conn:
            for schema in schemas:
                conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


@pytest.fixture
def repository(schema_factory):
    from neuroknot_ml.production_repository import RowPredictionRepository

    connect = schema_factory()
    return RowPredictionRepository(connect), connect


def publish(service, version="release-1", passage_id=None):
    fixture = load_fixtures()[0]
    generated = fixture["generated"]
    if passage_id is not None:
        generated["passage_id"] = passage_id
    return service.register_quiz(generated, quiz_version=version, passage_body=fixture["passage"]["body"])


def expose(service, user, quiz, exposure_id=None):
    return service.confirm_exposure(user, exposure_id=exposure_id or f"{user}-x",
                                    passage_id=quiz["passage_id"], quiz_version=quiz["quiz_version"], **CLOCK)


def answer(service, user, item_id, submission=None, *, exposure_id=None):
    return service.submit_answer(user, exposure_id=exposure_id or f"{user}-x", item_id=item_id,
                                 submission_id=submission or f"{user}-s", choice_index=0, **CLOCK)


@pytest.mark.parametrize("count", [1, 2, 3])
def test_equal_history_and_model_on_same_commands(repository, count):
    repo, _ = repository
    legacy = PredictionService()
    for service in (legacy, repo):
        publish(service)
        service.register_user("u", onboarding_level="cruising")
        service.set_question_count("u", count)
    old, new = [service.recommend("u", diagnostics=True) for service in (legacy, repo)]
    assert old == new
    assert expose(legacy, "u", old["quiz"]) == expose(repo, "u", new["quiz"])
    for index, question in enumerate(old["quiz"]["questions"]):
        arguments = ("u", question["item_id"], f"s-{index}")
        assert answer(legacy, *arguments) == answer(repo, *arguments)
        assert answer(legacy, *arguments) == answer(repo, *arguments)
    assert legacy.complete_learning("u", exposure_id="u-x", **CLOCK) == repo.complete_learning(
        "u", exposure_id="u-x", **CLOCK,
    )
    assert legacy.checkpoint() == repo.export_checkpoint()
    assert legacy.analyze("u", as_of=SUNDAY) == repo.analyze("u", as_of=SUNDAY)
    assert repo.analyze("u", as_of=SUNDAY, through_sequence=1)["summary"]["first_attempts"] == 0
    assert repo.latest_exposure("u") is None


@pytest.mark.parametrize("version", [1, 2])
def test_import_preserves_receipts_hints_and_model(repository, version):
    repo, _ = repository
    legacy = PredictionService()
    quiz = publish(legacy)
    expose(legacy, "u", quiz)
    item = quiz["questions"][0]["item_id"]
    receipt = answer(legacy, "u", item)
    v2 = legacy.checkpoint()
    supplied = v2 if version == 2 else {k: v for k, v in v2.items() if k != "question_counts"} | {"version": 1}
    repo.import_checkpoint(supplied)
    assert repo.export_checkpoint() == v2
    assert answer(repo, "u", item) == receipt
    assert repo.latest_exposure("u")["quiz"] == quiz
    assert repo.get_settings("u")["prior_locked"] is True
    with pytest.raises(ValueError, match="empty"):
        repo.import_checkpoint(supplied)


def test_explanation_is_private_and_version_pinned_after_backup(repository, schema_factory):
    from neuroknot_ml.production_repository import RowPredictionRepository

    repo, _ = repository
    fixture = load_fixtures()[0]
    body = fixture["passage"]["body"]
    generated = fixture["generated"]
    quiz = repo.register_quiz(generated, quiz_version="one", passage_body=body, metadata={"title": "test title"})
    repo.set_question_count("u", 1, revision=2)
    repo.set_question_count("u", 2, revision=1)
    assert repo.get_settings("u") == {"question_count": 1, "level": None, "revision": 2, "prior_locked": False}
    shown = expose(repo, "u", quiz)
    item = shown["quiz"]["questions"][0]["item_id"]
    assert len(shown["quiz"]["questions"]) == 1
    with pytest.raises(PermissionError):
        repo.get_explanations("u", "u-x")
    with pytest.raises(LookupError):
        repo.get_exposure("someone", "u-x")
    question = next(q for q in quiz["questions"] if q["item_id"] == item)
    assert set(question) == {"item_id", "stem", "options"}
    generated["quiz"]["questions"][0]["stem"] += " newly generated"
    repo.register_quiz(generated, quiz_version="two", passage_body=body)
    receipt = answer(repo, "u", item)
    original = repo.get_explanations("u", "u-x")
    assert [question["item_id"] for question in original["questions"]] == [item]
    assert original["questions"][0]["explanation"]
    backup = repo.export_backup()
    restored = RowPredictionRepository(schema_factory())
    corrupt = {**backup, "settings_revisions": dict.fromkeys(backup["settings_revisions"], 7)}
    with pytest.raises(ValueError, match="checksum"):
        restored.import_backup(corrupt)
    restored.import_backup(backup)
    assert restored.export_backup() == backup
    assert restored.get_explanations("u", "u-x") == original
    assert answer(restored, "u", item) == receipt
    assert restored.get_exposure("u", "u-x")["quiz"]["title"] == "test title"


def test_parallel_shared_item_and_duplicate_submit_matches_serial_elo(repository):
    repo, _ = repository
    quiz = publish(repo)
    for user in ("u", "v"):
        expose(repo, user, quiz)
    base = PredictionService.from_checkpoint(repo.export_checkpoint())
    item = quiz["questions"][0]["item_id"]
    barrier = Barrier(3, timeout=5)

    def work(user):
        barrier.wait()
        return user, answer(repo, user, item)

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(work, ("u", "u", "v")))
    receipts = dict(results)
    assert results[0] == results[1]
    for user, receipt in sorted(receipts.items(), key=lambda pair: int(pair[1]["sequence"])):
        assert answer(base, user, item) == receipt
    assert base.checkpoint() == repo.export_checkpoint()
    assert repo.export_checkpoint()["history"]["model"]["items"][item]["attempts"] == 2


def test_unrelated_answer_finishes_while_other_item_is_locked(repository):
    repo, connect = repository
    quiz = publish(repo)
    expose(repo, "u", quiz)
    expose(repo, "v", quiz)
    first, second, _ = [q["item_id"] for q in quiz["questions"]]
    with ThreadPoolExecutor(max_workers=2) as pool:
        with connect() as conn:
            conn.execute("SELECT 1 FROM pred_item WHERE item_id = %s FOR UPDATE", (first,))
            waiting = pool.submit(answer, repo, "u", first)
            other = pool.submit(answer, repo, "v", second)
            assert other.result(timeout=5)["sequence"] == "3"
            assert not waiting.done()
        assert waiting.result(timeout=5)["sequence"] == "4"


def test_rolled_back_completion_has_no_receipt_or_cursor_gap(repository):
    from psycopg.errors import CheckViolation

    repo, connect = repository
    quiz = publish(repo)
    repo.set_question_count("u", 1)
    shown = expose(repo, "u", quiz)["quiz"]
    item = shown["questions"][0]["item_id"]
    before = repo.export_checkpoint()
    with connect() as conn:
        conn.execute("ALTER TABLE pred_completion ADD CONSTRAINT test_reject CHECK (status <> 'completed')")
    with pytest.raises(CheckViolation, match="test_reject"):
        answer(repo, "u", item)
    assert repo.export_checkpoint() == before
    with connect() as conn:
        conn.execute("ALTER TABLE pred_completion DROP CONSTRAINT test_reject")
    assert answer(repo, "u", item)["sequence"] == "2"
    assert repo.complete_learning("u", exposure_id="u-x", **CLOCK)["sequence"] == "3"


def test_stale_plan_and_expired_idempotent_receipt(repository):
    repo, _ = repository
    quiz = publish(repo)
    settings = dict(exposure_id="u-x", passage_id=quiz["passage_id"], quiz_version=quiz["quiz_version"], **CLOCK)
    ids = [q["item_id"] for q in quiz["questions"]]
    with pytest.raises(EventConflictError, match="expired"):
        repo.confirm_exposure("u", **settings, expected_item_ids=ids, allow_create=False)
    expired = datetime.now(UTC) - timedelta(minutes=1)
    with pytest.raises(EventConflictError, match="expired"):
        repo.confirm_exposure("u", **settings, expected_item_ids=ids, plan_expires_at=expired)
    repo.set_question_count("u", 1)
    with pytest.raises(EventConflictError, match="changed"):
        repo.confirm_exposure("u", **settings, expected_item_ids=ids)
    chosen = repo.recommend("u")["quiz"]["questions"][0]["item_id"]
    receipt = repo.confirm_exposure("u", **settings, expected_item_ids=[chosen])
    assert repo.confirm_exposure("u", **settings, expected_item_ids=[chosen], allow_create=False) == receipt
    assert repo.confirm_exposure("u", **settings, expected_item_ids=[chosen], plan_expires_at=expired) == receipt


def test_database_disconnect_before_commit_and_lost_response_after_commit(repository):
    from psycopg import OperationalError
    from neuroknot_ml.production_repository import RowPredictionRepository

    repo, connect = repository
    quiz = publish(repo)
    repo.set_question_count("u", 1)
    item = expose(repo, "u", quiz)["quiz"]["questions"][0]["item_id"]
    safe = repo.export_checkpoint()

    @contextmanager
    def disconnect_before_commit():
        with connect() as conn:
            yield conn
            with connect() as control:
                stopped, = control.execute("SELECT pg_terminate_backend(%s, 5000)", (conn.info.backend_pid,)).fetchone()
                assert stopped

    with pytest.raises(OperationalError):
        answer(RowPredictionRepository(disconnect_before_commit), "u", item)
    assert repo.export_checkpoint() == safe

    @contextmanager
    def lose_response():
        with connect() as conn:
            yield conn
        raise ConnectionError("connection lost after database commit")

    with pytest.raises(ConnectionError, match="after database commit"):
        answer(RowPredictionRepository(lose_response), "u", item)
    committed = repo.export_checkpoint()
    assert answer(repo, "u", item)["sequence"] == "2"
    assert repo.export_checkpoint() == committed


def test_item_lock_timeout_rolls_back_and_same_submission_can_retry(repository):
    from psycopg.errors import LockNotAvailable
    from neuroknot_ml.production_repository import RowPredictionRepository

    repo, connect = repository
    quiz = publish(repo)
    item = expose(repo, "u", quiz)["quiz"]["questions"][0]["item_id"]
    before = repo.export_checkpoint()

    @contextmanager
    def with_lock_timeout():
        with connect() as conn:
            conn.execute("SET LOCAL lock_timeout = '250ms'")
            yield conn

    with connect() as conn:
        conn.execute("SELECT 1 FROM pred_item WHERE item_id = %s FOR UPDATE", (item,))
        with pytest.raises(LockNotAvailable):
            answer(RowPredictionRepository(with_lock_timeout), "u", item)
    assert repo.export_checkpoint() == before
    assert answer(repo, "u", item)["sequence"] == "2"


def test_historical_analytics_preserves_late_arrival_and_timezone(repository):
    repo, _ = repository
    legacy = PredictionService()
    for service in (legacy, repo):
        quiz = publish(service)
        service.set_question_count("u", 1)
        shown = expose(service, "u", quiz)["quiz"]
        service.submit_answer("u", exposure_id="u-x", item_id=shown["questions"][0]["item_id"], submission_id="s",
                              choice_index=0, occurred_at=SUNDAY, applied_at=MONDAY)
    for cutoff in (SUNDAY, MONDAY):
        for zone in ("Asia/Seoul", "UTC", "America/Los_Angeles"):
            assert legacy.analyze("u", as_of=cutoff, timezone_name=zone) == repo.analyze(
                "u", as_of=cutoff, timezone_name=zone,
            )
    before = repo.analyze("u", as_of=SUNDAY)["summary"]
    after = repo.analyze("u", as_of=MONDAY)["weekly"]
    assert before["first_attempts"] == 0
    assert after["first_attempts"] == 0 and after["completed_sessions"] == 1


def test_row_backup_restores_inactive_and_operator_selected_publications(repository, schema_factory):
    from neuroknot_ml.production_repository import RowPredictionRepository, _revision

    repo, connect = repository
    fixtures = load_fixtures()[:2]
    for fixture in fixtures:
        for version in ("first", "second"):
            repo.register_quiz(fixture["generated"], quiz_version=version, passage_body=fixture["passage"]["body"])
    first, second = [fixture["passage"]["id"] for fixture in fixtures]
    with connect() as db:
        db.execute("UPDATE pred_publication SET active_version = 'first' WHERE passage_id = %s", (first,))
        db.execute("UPDATE pred_publication SET active_version = NULL WHERE passage_id = %s", (second,))
    snapshot = repo.export_backup()
    assert snapshot["active_versions"] == {first: "first", second: None}

    destination = RowPredictionRepository(schema_factory())
    invalid = {**snapshot, "active_versions": {first: "not-published", second: None}}
    invalid["checksum"] = _revision({key: value for key, value in invalid.items() if key != "checksum"})
    with pytest.raises(ValueError, match="invalid active publication"):
        destination.import_backup(invalid)
    destination.import_backup(snapshot)
    assert destination.export_backup() == snapshot
    assert destination.recommend("u", candidate_passage_ids=[second])["quiz"] is None
    assert destination.recommend("u", candidate_passage_ids=[first])["quiz"]["quiz_version"] == "first"

    legacy = {key: value for key, value in snapshot.items() if key not in {"active_versions", "checksum"}}
    legacy["version"] = 1
    legacy["checksum"] = _revision(legacy)
    restored_legacy = RowPredictionRepository(schema_factory())
    restored_legacy.import_backup(legacy)
    assert restored_legacy.export_backup()["active_versions"] == {first: "second", second: "second"}


def test_compact_analytics_matches_full_historical_report(repository):
    repo, _ = repository
    quiz = publish(repo)
    repo.set_question_count("u", 1)
    shown = expose(repo, "u", quiz)
    item = shown["quiz"]["questions"][0]["item_id"]
    receipt = answer(repo, "u", item)
    for cutoff in (receipt["sequence"], None):
        for zone in ("UTC", "America/New_York", "Asia/Seoul"):
            options = {"as_of": SUNDAY, "timezone_name": zone, "through_sequence": cutoff}
            full = repo.analyze("u", **options)
            assert sum(len(entry.pop("theta_history")) for entry in full["skills"].values()) == 1
            assert repo.analyze("u", **options, include_theta_history=False) == full
