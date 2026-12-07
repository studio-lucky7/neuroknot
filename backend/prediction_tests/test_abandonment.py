from uuid import uuid4

from backend.prediction_tests.test_http_integration import service, user
from neuroknot_ml.service_workflow import PredictionService


def test_abandon_preserves_first_answer_and_replay_and_unlocks_next_recommendation(service):
    client, _, _, repo, _, connect = service
    owner = user(client)
    outsider = user(client, "outsider@example.invalid")
    plan = client.get("/prediction/next", headers=owner).json()["quiz"]
    exposure = client.post("/prediction/exposures", headers=owner, json={"plan_token": plan["plan_token"]}).json()
    exposure_id = exposure["exposure_id"]
    path = f"/prediction/exposures/{exposure_id}"
    questions = exposure["quiz"]["questions"]
    payload = {"exposure_id": exposure_id, "item_id": questions[0]["item_id"],
               "submission_id": str(uuid4()), "choice_index": 0}
    accepted = client.post("/prediction/submissions", headers=owner, json=payload)
    assert accepted.status_code == 200
    assert client.post(f"{path}/abandon", headers=outsider).status_code == 404
    assert client.get("/prediction/exposures/current", headers=owner).json()["exposure_id"] == exposure_id

    abandoned = client.post(f"{path}/abandon", headers=owner)
    assert abandoned.status_code == 200 and abandoned.json()["status"] == "abandoned"
    assert client.post(f"{path}/abandon", headers=owner).json() == abandoned.json()
    assert client.post(f"{path}/complete", headers=owner).status_code == 409
    assert client.get(f"{path}/explanations", headers=owner).status_code == 409
    assert client.get("/prediction/exposures/current", headers=owner).json() is None
    historical = client.get(path, headers=owner).json()
    assert historical["abandoned"] and not historical["completed"]
    assert len(historical["answers"]) == 1
    assert client.post("/prediction/submissions", headers=owner, json=payload).json() == accepted.json()
    another = {**payload, "item_id": questions[1]["item_id"], "submission_id": str(uuid4())}
    assert client.post("/prediction/submissions", headers=owner, json=another).status_code == 409
    next_quiz = client.get("/prediction/next", headers=owner).json()["quiz"]
    assert next_quiz["passage_id"] != plan["passage_id"]
    summary = client.get("/prediction/analytics", headers=owner).json()["summary"]
    assert (summary["first_attempts"], summary["completed_sessions"], summary["abandoned_sessions"]) == (1, 0, 1)

    with connect() as conn:
        row = conn.execute("SELECT user_id FROM pred_exposure WHERE exposure_id=%s", (exposure_id,)).fetchone()
        assert conn.execute("SELECT sum(attempts) FROM pred_user_skill WHERE user_id=%s", row).fetchone()[0] == 1
    checkpoint = repo.export_checkpoint()
    assert PredictionService.from_checkpoint(checkpoint).checkpoint() == checkpoint
    before = repo.analyze(row[0], through_sequence=accepted.json()["sequence"])
    assert before["summary"]["abandoned_sessions"] == 0


def test_exhaustion_distinguishes_no_publications_from_seen_content(service):
    client, _, _, _, _, connect = service
    owner = user(client)
    shown = set()
    for _ in range(3):
        plan = client.get("/prediction/next", headers=owner).json()["quiz"]
        assert plan["passage_id"] not in shown
        shown.add(plan["passage_id"])
        result = client.post("/prediction/exposures", headers=owner, json={"plan_token": plan["plan_token"]})
        assert result.status_code == 200
        identifier = result.json()["exposure_id"]
        assert client.post(f"/prediction/exposures/{identifier}/abandon", headers=owner).status_code == 200
    response = client.get("/prediction/next", headers=owner).json()
    assert response["quiz"] is None and response["unavailable_reason"] == "already_seen"
    with connect() as conn:
        conn.execute("UPDATE pred_publication SET active_version = NULL")
    response = client.get("/prediction/next", headers=owner).json()
    assert response["quiz"] is None and response["unavailable_reason"] == "catalog_empty"
