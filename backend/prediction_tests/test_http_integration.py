from datetime import UTC, datetime
import os
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
import pytest

from backend.auth_service.main import create_app as create_auth_app
from backend.prediction_api.content import RetrievalCatalog, publish_validated
from backend.prediction_api.main import Config, create_app
from backend.prediction_api import plans
from backend.prediction_api.publish import seed_development_passage
from neuroknot_gen.schemas import GeneratedQuiz, Passage
from neuroknot_ml.production_repository import RowPredictionRepository


ROOT = Path(__file__).resolve().parents[2]
SECRET = b"test-only-prediction-plan-secret-32-bytes"


def user(client, email="one@example.invalid", categories=("comp_tech",)):
    signed = client.post("/auth/signup", json={"email": email, "password": "test-account-password"})
    assert signed.status_code == 201, signed.text
    headers = {"Authorization": f"Bearer {signed.json()['token']}"}
    profile = {"categories": list(categories), "level": "high_speed", "goal": "habit",
               "daily_questions": 2, "feedback": "brief"}
    assert client.post("/profile", json=profile, headers=headers).status_code == 200
    return headers


@pytest.fixture
def service():
    dsn = os.getenv("PREDICTION_API_TEST_DSN")
    if not dsn:
        pytest.skip("set PREDICTION_API_TEST_DSN to a dedicated PostgreSQL+pgvector test database")
    schema = f"prediction_http_{uuid4().hex}"
    scope = make_conninfo(dsn, options=f"-c search_path={schema},public")
    with psycopg.connect(dsn) as conn:
        assert 170000 <= conn.info.server_version < 180000
        if not conn.execute("SELECT 1 FROM pg_extension WHERE extname='vector'").fetchone():
            pytest.fail("PREDICTION_API_TEST_DSN database requires the vector extension")
        conn.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))

    def connect():
        return psycopg.connect(scope)

    try:
        with connect() as conn:
            # The production app queries the migrated common passages table. The
            # per-test copy isolates catalogue data while exercising its real columns.
            conn.execute("CREATE TABLE passages (LIKE public.passages INCLUDING ALL)")
            for table in ("users", "sessions", "resets", "owned", "rewards", "equipped", "preferences", "study_days"):
                identifier = sql.Identifier(table)
                conn.execute(sql.SQL("CREATE TABLE {} (LIKE public.{} INCLUDING ALL)").format(identifier, identifier))
            conn.execute((ROOT / "ml/production/schema.sql").read_text(encoding="utf-8"))
            assert conn.execute("SELECT '[1,0]'::vector <=> '[1,0]'::vector").fetchone()[0] == 0.0
        repo, catalog = RowPredictionRepository(connect), RetrievalCatalog(connect)
        for name in ("fx-001", "fx-002", "fx-003"):
            passage = Passage.model_validate_json((ROOT / f"gen/fixtures/{name}.json").read_text(encoding="utf-8"))
            seed_development_passage(connect, passage)
            quiz = GeneratedQuiz.model_validate_json(
                (ROOT / f"gen/eval/runs/v3/quiz/{name}.json").read_text(encoding="utf-8"),
            )
            publish_validated(repo, catalog, quiz)
        config = Config(scope, SECRET, plan_ttl_seconds=10, pool_max_size=4)
        with TestClient(create_app(config)) as client:
            yield client, config, scope, repo, catalog, connect
    finally:
        with psycopg.connect(dsn) as conn:
            conn.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_account_has_stable_postgres_subject_without_changing_profile(service):
    _, _, scope, _, _, connect = service
    with TestClient(create_auth_app(scope)) as client:
        headers = user(client)
        before = client.get("/auth/me", headers=headers).json()
    restarted = create_auth_app(scope)
    raw = headers["Authorization"].removeprefix("Bearer ")
    opaque, profile = restarted.state.resolve_prediction_identity(raw)
    assert profile == before["profile"]
    assert opaque != before["email"]
    with connect() as conn:
        assert conn.execute("SELECT prediction_subject::text FROM users WHERE email=%s",
                            (before["email"],)).fetchone()[0] == opaque
    assert create_auth_app(scope).state.resolve_prediction_identity(raw)[0] == opaque
    with TestClient(restarted) as client:
        assert client.get("/auth/me", headers=headers).json() == before


@pytest.mark.parametrize("count", [1, 2, 3])
def test_learning_flow_uses_real_catalog_and_frozen_exposure(service, count):
    client, config, path, _, _, connect = service
    assert client.get("/health/db").json() == {"status": "ok"}
    assert client.get("/prediction/next").status_code == 401
    headers = user(client)
    assert client.get("/prediction/settings", headers=headers).json()["questions_per_passage"] == 3
    saved = client.patch("/prediction/settings", headers=headers, json={"questions_per_passage": count})
    assert saved.status_code == 200 and saved.json()["questions_per_passage"] == count

    planned = client.get("/prediction/next", headers=headers)
    assert planned.status_code == 200 and planned.headers["Cache-Control"] == "no-store"
    plan = planned.json()["quiz"]
    assert plan["category"] == "comp_tech"
    assert set(plan) == {"passage_id", "quiz_version", "plan_token", "title", "category"}
    exposed = client.post("/prediction/exposures", headers=headers, json={"plan_token": plan["plan_token"]})
    assert exposed.status_code == 200, exposed.text
    resume = exposed.json()
    exposure_id = resume["exposure_id"]
    assert resume["quiz"]["source"] and resume["quiz"]["license"]
    questions = resume["quiz"]["questions"]
    assert len(questions) == count
    assert all(set(item) == {"item_id", "stem", "options"} for item in questions)

    path_prefix = f"/prediction/exposures/{exposure_id}"
    other = user(client, "other@example.invalid")
    assert client.get(path_prefix, headers=other).status_code == 404
    assert client.get(f"{path_prefix}/explanations", headers=other).status_code == 404
    assert client.get(f"{path_prefix}/explanations", headers=headers).status_code == 409

    keys = {}
    with connect() as conn:
        for item, answer in conn.execute(
            "SELECT item_id, answer_index FROM pred_item WHERE passage_id=%s AND quiz_version=%s",
            (plan["passage_id"], plan["quiz_version"]),
        ):
            keys[item] = answer
    hidden = next(iter(set(keys) - {q["item_id"] for q in questions}), "q-unexposed")
    payload = {"exposure_id": exposure_id, "item_id": hidden, "submission_id": str(uuid4()), "choice_index": 0}
    assert client.post("/prediction/submissions", headers=headers, json=payload).status_code == 404
    assert client.post("/prediction/submissions", headers=other, json=payload).status_code == 404
    assert client.patch("/prediction/settings", headers=headers, json={"questions_per_passage": 4}).status_code == 422

    # Changing preference affects subsequent plans, never this exposure.
    changed = 1 if count == 3 else 3
    assert client.patch("/prediction/settings", headers=headers, json={"questions_per_passage": changed}).status_code == 200
    assert client.get("/prediction/exposures/current", headers=headers).json() == resume
    receipts = []
    for q in questions:
        payload = {"exposure_id": exposure_id, "item_id": q["item_id"], "submission_id": str(uuid4()),
                   "choice_index": keys[q["item_id"]]}
        result = client.post("/prediction/submissions", headers=headers, json=payload)
        assert result.status_code == 200 and result.json()["is_correct"], result.text
        receipts.append((payload, result.json()))
    done = client.get(path_prefix, headers=headers).json()
    assert done["completed"] and len(done["answers"]) == count
    assert client.get("/prediction/exposures/current", headers=headers).json() is None
    explanation = client.get(f"{path_prefix}/explanations", headers=headers).json()["items"]
    assert [row["item_id"] for row in explanation] == [row["item_id"] for row in questions]
    assert all(row["answer_index"] == keys[row["item_id"]] for row in explanation)
    complete = client.post(f"{path_prefix}/complete", headers=headers)
    assert complete.status_code == 200 and complete.json()["status"] == "completed"
    report = client.get("/prediction/analytics", headers=headers).json()
    assert report["summary"]["first_attempts"] == count and report["daily_goal"] == 2
    assert "user_id" not in report and "theta" not in str(report["skills"])
    next_plan = client.get("/prediction/next", headers=headers).json()["quiz"]
    assert next_plan["passage_id"] != plan["passage_id"]
    with TestClient(create_app(config)) as restarted:
        assert restarted.get(path_prefix, headers=headers).json() == done
        assert restarted.post(f"{path_prefix}/complete", headers=headers).json() == complete.json()
        for request, receipt in receipts:
            assert restarted.post("/prediction/submissions", headers=headers, json=request).json() == receipt


def test_signed_plan_rejects_tampering_cross_account_and_stale_publication(service, monkeypatch):
    client, _, _, repo, catalog, _ = service
    headers, other = user(client), user(client, "other@example.invalid")
    next_response = client.get("/prediction/next", headers=headers).json()["quiz"]
    token = next_response["plan_token"]
    altered = ("A" if token[0] != "A" else "B") + token[1:]
    assert client.post("/prediction/exposures", headers=headers, json={"plan_token": altered}).json()["detail"]["code"] == "invalid_plan"
    assert client.post("/prediction/exposures", headers=other, json={"plan_token": token}).json()["detail"]["code"] == "invalid_plan"
    passage_id = next_response["passage_id"]
    generated = GeneratedQuiz.model_validate_json(
        (ROOT / f"gen/eval/runs/v3/quiz/{passage_id}.json").read_text(encoding="utf-8"),
    )
    publish_validated(repo, catalog, generated.model_copy(update={"quiz_id": "new-publication"}))
    stale = client.post("/prediction/exposures", headers=headers, json={"plan_token": token})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "plan_changed"

    actual = datetime.now(UTC).timestamp()
    token = client.get("/prediction/next", headers=headers).json()["quiz"]["plan_token"]
    never_created = client.get("/prediction/next", headers=other).json()["quiz"]["plan_token"]
    receipt = client.post("/prediction/exposures", headers=headers, json={"plan_token": token}).json()
    monkeypatch.setattr(plans, "time", type("Clock", (), {"time": lambda: actual + 20}))
    # Router uses its wall clock; patch only its module reference, avoiding auth tokens.
    from backend.prediction_api import router
    monkeypatch.setattr(router, "time", type("Clock", (), {"time": lambda: actual + 20,
                                                           "perf_counter": router.time.perf_counter}))
    assert client.post("/prediction/exposures", headers=headers, json={"plan_token": token}).json() == receipt
    expired = client.post("/prediction/exposures", headers=other, json={"plan_token": never_created})
    assert expired.status_code == 409 and expired.json()["detail"]["code"] == "plan_expired"


def test_second_plan_cannot_open_alongside_current_session(service):
    client, *_ = service
    headers = user(client)
    issued = client.get("/prediction/next", headers=headers).json()["quiz"]
    first = client.post("/prediction/exposures", headers=headers, json={"plan_token": issued["plan_token"]})
    assert first.status_code == 200
    other = client.get("/prediction/next", headers=headers).json()["quiz"]
    assert other["passage_id"] != issued["passage_id"]
    conflict = client.post("/prediction/exposures", headers=headers, json={"plan_token": other["plan_token"]})
    assert conflict.status_code == 409
    current = client.get("/prediction/exposures/current", headers=headers).json()
    assert current["exposure_id"] == first.json()["exposure_id"]
    assert client.post("/prediction/exposures", headers=headers, json={"plan_token": issued["plan_token"]}).json() == first.json()


def test_settings_revisions_ignore_delayed_updates_and_bound_request_size(service):
    client, _, _, _, _, _ = service
    headers = user(client)
    initial = client.get("/prediction/settings", headers=headers).json()
    assert initial == {"questions_per_passage": 3, "revision": "0"}
    endpoint = "/prediction/settings"
    older = {"questions_per_passage": 1, "expected_revision": "0"}
    newer = {"questions_per_passage": 2, "expected_revision": "1"}
    assert client.patch(endpoint, headers=headers, json=older).json()["revision"] == "1"
    assert client.patch(endpoint, headers=headers, json=newer).json()["revision"] == "2"
    stale = client.patch(endpoint, headers=headers, json=older)
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "settings_changed"
    assert client.patch(endpoint, headers=headers, json=newer).json() == {"questions_per_passage": 2, "revision": "2"}
    assert client.patch(endpoint, headers=headers,
                        json={"questions_per_passage": 1, "expected_revision": "500"}).status_code == 409
    forged = {"choice_index": 1, "user_id": "fake", "is_correct": True, "token": "unexpected"}
    invalid = client.post("/prediction/submissions", headers=headers, json=forged)
    assert invalid.status_code == 422 and "unexpected" not in invalid.text
    large = client.patch(endpoint, headers=headers, content=b"x" * (16 * 1024 + 1))
    assert large.status_code == 413 and large.headers["X-Request-ID"]


def test_republication_preserves_old_exposure_keys_and_attribution(service):
    client, _, _, repo, catalog, connect = service
    headers = user(client)
    client.patch("/prediction/settings", headers=headers, json={"questions_per_passage": 1})
    plan = client.get("/prediction/next", headers=headers).json()["quiz"]
    old = client.post("/prediction/exposures", headers=headers, json={"plan_token": plan["plan_token"]}).json()
    question_id = old["quiz"]["questions"][0]["item_id"]
    with connect() as conn:
        slot, answer = conn.execute("SELECT slot, answer_index FROM pred_item WHERE item_id=%s", (question_id,)).fetchone()
        conn.execute("UPDATE passages SET title=%s WHERE id=%s", ("Revised publication title", plan["passage_id"]))
    generated = GeneratedQuiz.model_validate_json(
        (ROOT / f"gen/eval/runs/v3/quiz/{plan['passage_id']}.json").read_text(encoding="utf-8"),
    )
    different = (answer + 1) % 4
    selected = generated.quiz.questions[slot]
    selected.options[answer], selected.options[different] = selected.options[different], selected.options[answer]
    selected.answer_index = different
    next(d for d in selected.distractors if d.option_index == different).option_index = answer
    publish_validated(repo, catalog, generated.model_copy(update={"quiz_id": "replacement-release"}))
    assert client.get(f"/prediction/exposures/{old['exposure_id']}", headers=headers).json() == old
    request = {"exposure_id": old["exposure_id"], "item_id": question_id, "submission_id": str(uuid4()),
               "choice_index": answer}
    assert client.post("/prediction/submissions", headers=headers, json=request).json()["is_correct"]
    explanations = client.get(f"/prediction/exposures/{old['exposure_id']}/explanations", headers=headers)
    assert explanations.json()["items"][0]["answer_index"] == answer
    with connect() as conn:
        conn.execute("UPDATE pred_item SET explanation='{}' WHERE item_id=%s", (question_id,))
    unavailable = client.get(f"/prediction/exposures/{old['exposure_id']}/explanations", headers=headers)
    assert unavailable.status_code == 404 and unavailable.json()["detail"]["code"] == "explanation_unavailable"


def test_retry_recovers_receipt_when_response_is_lost_after_commit(service, monkeypatch):
    client, _, _, _, _, _ = service
    headers = user(client)
    client.patch("/prediction/settings", headers=headers, json={"questions_per_passage": 1})
    plan = client.get("/prediction/next", headers=headers).json()["quiz"]
    exposure = client.post("/prediction/exposures", headers=headers, json={"plan_token": plan["plan_token"]}).json()
    request = {"exposure_id": exposure["exposure_id"], "item_id": exposure["quiz"]["questions"][0]["item_id"],
               "submission_id": str(uuid4()), "choice_index": 0}
    persisted = RowPredictionRepository.submit_answer
    lost_receipt = []

    def drop_ack(repo, *args, **kwargs):
        lost_receipt.append(persisted(repo, *args, **kwargs))
        raise psycopg.OperationalError("simulated missing acknowledgement after committed transaction")

    with monkeypatch.context() as fault:
        fault.setattr(RowPredictionRepository, "submit_answer", drop_ack)
        retryable = client.post("/prediction/submissions", headers=headers, json=request)
        assert retryable.status_code == 503 and retryable.json()["detail"]["code"] == "retry_request"
    retried = client.post("/prediction/submissions", headers=headers, json=request)
    assert retried.status_code == 200 and retried.json() == lost_receipt[0]
    report = client.get("/prediction/analytics", headers=headers).json()["summary"]
    assert (report["first_attempts"], report["completed_sessions"]) == (1, 1)


def test_postgres_lock_timeout_returns_retryable_and_leaves_no_partial_answer(service):
    client, _, _, _, _, connect = service
    headers = user(client)
    client.patch("/prediction/settings", headers=headers, json={"questions_per_passage": 1})
    plan = client.get("/prediction/next", headers=headers).json()["quiz"]
    exposure = client.post("/prediction/exposures", headers=headers, json={"plan_token": plan["plan_token"]}).json()
    request = {"exposure_id": exposure["exposure_id"], "item_id": exposure["quiz"]["questions"][0]["item_id"],
               "submission_id": str(uuid4()), "choice_index": 0}
    with connect() as conn:
        locked = conn.execute("""
            SELECT u.user_id FROM pred_user u JOIN pred_exposure e USING(user_id)
            WHERE e.exposure_id=%s FOR UPDATE OF u
        """, (exposure["exposure_id"],)).fetchone()
        assert locked
        busy = client.post("/prediction/submissions", headers=headers, json=request)
        assert busy.status_code == 503 and busy.headers["Retry-After"] == "1"
        assert busy.json()["detail"]["code"] == "retry_request"
        assert conn.execute("SELECT 1 FROM pred_submission WHERE submission_id=%s",
                            (request["submission_id"],)).fetchone() is None
    recovered = client.post("/prediction/submissions", headers=headers, json=request)
    assert recovered.status_code == 200 and recovered.json()["submission_id"] == request["submission_id"]


def test_error_shapes_and_tracing_on_the_integrated_app(service):
    client, *_ = service
    assert {"/health", "/health/db", "/auth/me", "/prediction/next"} <= set(
        client.get("/openapi.json").json()["paths"]
    )
    auth = client.get("/auth/me")
    assert auth.status_code == 401 and isinstance(auth.json()["detail"], str)
    duplicate = {"email": "contract@example.invalid", "password": "private-user-password"}
    assert client.post("/auth/signup", json=duplicate).status_code == 201
    conflict = client.post("/auth/signup", json=duplicate)
    assert conflict.status_code == 409 and conflict.json()["detail"]["code"] == "email_exists"

    bad = client.post("/auth/signup", json={"password": {"hidden": "private-user-input"}})
    assert bad.status_code == 422 and isinstance(bad.json()["detail"], list)
    assert "private-user-input" not in bad.text

    too_large = client.patch("/prediction/settings", content=b"x" * (16 * 1024 + 1))
    assert too_large.status_code == 413
    assert too_large.json()["detail"]["code"] == "request_too_large"
    assert too_large.headers["X-Request-ID"]
    assert "store;dur=" in too_large.headers["Server-Timing"]
