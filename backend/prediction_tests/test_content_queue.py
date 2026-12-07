from pathlib import Path

import pytest

from backend.prediction_api.content_queue import ContentQueue
from backend.prediction_api.publish import seed_development_passage
from backend.prediction_tests.test_http_integration import service
from neuroknot_gen.loader import load_passage
from neuroknot_gen.schemas import GeneratedQuiz


V3 = Path(__file__).resolve().parents[2] / "gen/eval/runs/v3/quiz"


def stage_available_passage(service, queue_path):
    _, _, _, repository, catalog, connect = service
    source = load_passage("fx-004")
    seed_development_passage(connect, source)
    generated = GeneratedQuiz.model_validate_json((V3 / "fx-004.json").read_bytes())
    queue = ContentQueue(queue_path, catalog, repository)
    job = queue.enqueue(source.id, generated.prompt_version, generated.model)
    return queue, job, generated


def test_operator_queue_validates_reviews_and_activates_only_once(service, tmp_path):
    _, _, _, repository, catalog, connect = service
    path = tmp_path / "queue.sqlite"
    queue, job, generated = stage_available_passage(service, path)
    assert queue.enqueue(generated.passage_id, generated.prompt_version, generated.model) == job
    first = queue.claim(job)["attempt"]
    with pytest.raises(ValueError, match="cannot be claimed"):
        queue.claim(job)
    queue.submit(job, first, error_code="external_timeout", cost=None)
    second = queue.claim(job)["attempt"]
    with pytest.raises(ValueError, match="no longer active"):
        queue.submit(job, first, generated=generated)
    bad = generated.model_copy(deep=True)
    bad.quiz.questions[0].evidence = " "
    assert queue.submit(job, second, generated=bad, cost=21)["error_code"] == "structure_validation"
    third = queue.claim(job)["attempt"]
    assert queue.submit(job, third, generated=generated)["status"] == "review_pending"
    with pytest.raises(ValueError, match="approved"):
        queue.publish(job)
    assert generated.passage_id not in sum(catalog.candidate_tiers([]), [])
    rejected = queue.inspect(job)["attempts"][-1]
    queue.review(job, "reviewer-1", attempt=third, artifact_sha256=rejected["artifact_sha256"], approved=False)
    fourth = queue.claim(job)["attempt"]
    queue.submit(job, fourth, generated=generated)
    with pytest.raises(ValueError, match="not awaiting"):
        queue.review(job, "stale-reviewer", attempt=third, artifact_sha256=rejected["artifact_sha256"], approved=True)
    reviewed = queue.inspect(job)["attempts"][-1]
    with pytest.raises(ValueError, match="does not match"):
        queue.review(job, "wrong-artifact", attempt=fourth, artifact_sha256="0" * 64, approved=True)
    queue.review(job, "reviewer-2", attempt=fourth, artifact_sha256=reviewed["artifact_sha256"], approved=True)

    reopened = ContentQueue(path, catalog, repository)
    version = reopened.publish(job)
    assert reopened.publish(job) == version
    assert generated.passage_id in sum(catalog.candidate_tiers([]), [])
    record = reopened.inspect(job)
    assert (record["status"], record["reviewer"], len(record["attempts"])) == ("published", "reviewer-2", 4)
    assert record["attempts"][1]["cost_usd_micros"] == 21
    assert record["attempts"][2]["review_decision"] == "rejected"
    assert record["attempts"][2]["reviewer"] == "reviewer-1"
    with connect() as conn:
        assert conn.execute("SELECT count(*) FROM pred_release WHERE passage_id=%s",
                            (generated.passage_id,)).fetchone()[0] == 1


def test_source_edit_requires_new_review_before_publication(service, tmp_path):
    _, _, _, _, _, connect = service
    queue, job, generated = stage_available_passage(service, tmp_path / "queue.sqlite")
    attempt = queue.claim(job)["attempt"]
    queue.submit(job, attempt, generated=generated)
    reviewed = queue.inspect(job)["attempts"][-1]
    queue.review(job, "reviewer", attempt=attempt, artifact_sha256=reviewed["artifact_sha256"], approved=True)
    with connect() as conn:
        conn.execute("UPDATE passages SET title = 'changed' WHERE id=%s", (generated.passage_id,))
    with pytest.raises(ValueError, match="changed after review"):
        queue.publish(job)
    assert queue.inspect(job)["status"] == "approved"
    assert queue.enqueue(generated.passage_id, generated.prompt_version, generated.model) != job
