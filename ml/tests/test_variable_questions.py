import json
from pathlib import Path

import pytest
from neuroknot_gen.schemas import GeneratedQuiz, Passage
from neuroknot_gen.validate import check_quiz

from neuroknot_ml.learning_events import EventValidationError
from neuroknot_ml.learning_history import EventConflictError, LearningHistory
from neuroknot_ml.selection import PassageCandidate, PassageQuestion, select_passage
from neuroknot_ml.service_workflow import PredictionService
from scripts.run_service_workflow import SUNDAY, load_fixtures
from test_service_workflow import CLOCK, answer, confirm, register


def question_ids(quiz):
    return [question["item_id"] for question in quiz["questions"]]


@pytest.mark.parametrize("count", [1, 2, 3])
def test_session_contract_across_preference_change_and_restart(count):
    service = PredictionService()
    service.register_user("u1")
    service.register_user("u1", onboarding_level="high_speed")
    service.set_question_count("u1", count)
    catalog = {quiz["passage_id"]: quiz for quiz in (register(service, f) for f in load_fixtures())}
    result = service.recommend("u1", diagnostics=True)
    preview = result["quiz"]
    ids = question_ids(preview)
    assert len(set(ids)) == count
    assert result["selection"]["item_ids"] == ids
    assert len(result["selection"]["scores"]["probabilities"]) == count
    assert result["selection"]["candidates"][0]["passage_id"] == preview["passage_id"]
    excluded_by_retrieval = next(passage_id for passage_id in catalog if passage_id != preview["passage_id"])
    assert service.recommend("u1", candidate_passage_ids={excluded_by_retrieval})["quiz"]["passage_id"] == excluded_by_retrieval
    assert service.recommend("u1", candidate_passage_ids={"unpublished"})["quiz"] is None
    assert ids == [item_id for item_id in question_ids(catalog[preview["passage_id"]]) if item_id in ids]
    exposure = service.confirm_exposure(
        "u1", exposure_id="x1", passage_id=preview["passage_id"],
        quiz_version=preview["quiz_version"], expected_item_ids=ids, **CLOCK,
    )
    assert exposure["quiz"] == preview
    with pytest.raises(EventConflictError, match="already registered"):
        service.register_user("u1", onboarding_level="cruising")

    new_count = 1 if count != 1 else 2
    service.set_question_count("u1", new_count)
    checkpoint = json.loads(json.dumps(service.checkpoint()))
    service = PredictionService.from_checkpoint(checkpoint)
    assert service.checkpoint() == checkpoint
    assert confirm(service, preview) == exposure
    assert len(question_ids(service.recommend("u1")["quiz"])) == new_count
    assert len(question_ids(service.recommend("other-user")["quiz"])) == 3
    with pytest.raises(ValueError, match="unknown exposure"):
        service.submit_answer("other-user", **answer(preview, 0, "foreign", 0))
    before = service.checkpoint()
    for hidden in set(question_ids(catalog[preview["passage_id"]])) - set(ids):
        with pytest.raises(ValueError, match="not exposed"):
            service.submit_answer("u1", **{**answer(preview, 0, "hidden", 0), "item_id": hidden})
    with pytest.raises(EventValidationError, match="before exposure"):
        service.submit_answer("u1", **{
            **answer(preview, 0, "earlier", 0), "occurred_at": "2026-01-04T00:00:00Z",
        })
    assert service.checkpoint() == before
    for slot in range(count):
        with pytest.raises(EventValidationError, match="every exposed item"):
            service.complete_learning("u1", exposure_id="x1", **CLOCK)
        request = answer(preview, slot, f"submission-{slot}", 0)
        submitted = service.submit_answer("u1", **request)
        assert service.submit_answer("u1", **request) == submitted
    assert service.analyze("u1", as_of=SUNDAY)["summary"]["completed_sessions"] == 1
    completed = service.complete_learning("u1", exposure_id="x1", **CLOCK)
    assert service.complete_learning("u1", exposure_id="x1", **CLOCK) == completed

    stored = service.checkpoint()["history"]
    assert stored["journal"][0]["envelope"]["event"]["item_ids"] == ids
    assert sum(item["attempts"] for item in stored["model"]["items"].values()) == count
    report = service.analyze("u1", as_of=SUNDAY)
    assert report["summary"]["first_attempts"] == report["weekly"]["first_attempts"] == count
    assert report["summary"]["exposed_items"] == report["weekly"]["exposed_items"] == count
    assert report["summary"]["completed_sessions"] == 1
    assert service.analyze("other-user", as_of=SUNDAY)["summary"]["first_attempts"] == 0
    history = LearningHistory.from_checkpoint(stored)
    replay = LearningHistory.replay_envelopes(
        history.catalog, history.event_log(), onboarding_levels={"u1": "high_speed"},
        quiz_catalog=history.quiz_catalog,
    )
    assert replay.checkpoint() == stored


@pytest.mark.parametrize("value", [0, 4, -1, True, "2", 2.0, None])
def test_invalid_preference_is_atomic(value):
    service = PredictionService()
    before = service.checkpoint()
    with pytest.raises(ValueError, match="question_count"):
        service.set_question_count("u1", value)
    assert service.checkpoint() == before


def test_stale_and_duplicate_plans_and_v1_migration():
    service = PredictionService()
    quiz = register(service, load_fixtures()[0])
    full = question_ids(service.recommend("u1")["quiz"])
    assert full == question_ids(quiz)
    kwargs = dict(exposure_id="x1", passage_id=quiz["passage_id"], quiz_version=quiz["quiz_version"], **CLOCK)
    service.set_question_count("u1", 2)
    before = service.checkpoint()
    with pytest.raises(EventConflictError, match="changed"):
        service.confirm_exposure("u1", **kwargs, expected_item_ids=full)
    with pytest.raises(ValueError, match="distinct"):
        service.confirm_exposure("u1", **kwargs, expected_item_ids=[full[0], full[0]])
    assert service.checkpoint() == before
    service.set_question_count("u1", 3)
    original = service.confirm_exposure("u1", **kwargs, expected_item_ids=full)
    snapshot = service.checkpoint()
    snapshot.pop("question_counts")
    snapshot["version"] = 1
    restored = PredictionService.from_checkpoint(snapshot)
    assert restored.confirm_exposure("u1", **kwargs) == original
    assert restored.recommend("u1", diagnostics=True)["selection"]["reasons"] == ["no_eligible_passage"]
    assert question_ids(restored.recommend("u2")["quiz"]) == full


class FixedPredictions:
    def __init__(self, probabilities):
        self.probabilities = probabilities

    def predict(self, user_id, item_id):
        return self.probabilities[item_id]


def test_passage_ranking_scores_only_offered_subset():
    candidates = [
        PassageCandidate(prefix, tuple(PassageQuestion(f"{prefix}{i}", skill)
                                      for i, skill in enumerate(("fact", "inference", "vocab"))))
        for prefix in ("a", "b")
    ]
    model = FixedPredictions({"a0": .8, "a1": .1, "a2": .1, "b0": .7, "b1": .7, "b2": .7})
    single = select_passage(model, "u1", candidates, question_count=1)
    assert single.passage.passage_id == "a"
    assert [question.item_id for question in single.selected_questions] == ["a0"]
    assert select_passage(model, "u1", candidates).passage.passage_id == "b"
    assert select_passage(model, "u1", candidates, question_count=1, seen_item_ids={"a0"}).passage.passage_id == "b"
    assert select_passage(model, "u1", candidates[:1], question_count=2, seen_item_ids={"a0", "a1"}).passage is None


def test_publication_prior_scales_persist_and_do_not_reinitialize_on_retry():
    service = PredictionService()
    fixture = load_fixtures()[0]
    quiz = register(service, fixture, item_difficulties={0: 1})
    ids = question_ids(quiz)
    h = service.checkpoint()["history"]
    assert [h["model"]["items"][i]["difficulty"] for i in ids] == pytest.approx([-1.2, -.56, -.56])
    assert {item["item_id"]: item["difficulty_scale"] for item in h["catalog"]["items"]} == {
        ids[0]: .75, ids[1]: .35, ids[2]: .35,
    }
    restored = PredictionService.from_checkpoint(service.checkpoint())
    assert restored.checkpoint() == service.checkpoint()
    with pytest.raises(EventConflictError, match="different content or difficulty"):
        register(restored, fixture)  # same star but a different source
    assert restored.checkpoint() == service.checkpoint()


def test_cold_start_ends_after_six_first_answers_for_one_item_sessions():
    service = PredictionService()
    service.set_question_count("u1", 1)
    for slot in range(7):
        fixture = load_fixtures()[0]
        fixture["generated"]["passage_id"] = f"p{slot}"
        register(service, fixture)
    for slot in range(7):
        result = service.recommend("u1", diagnostics=True)
        assert result["selection"]["scores"]["target_p"] == (0.8 if slot < 6 else 0.7)
        if slot < 6:
            quiz, exposure = result["quiz"], f"x{slot}"
            confirm(service, quiz, exposure=exposure)
            service.submit_answer("u1", **answer(quiz, 0, f"s{slot}", 1, exposure=exposure))


GEN = Path(__file__).resolve().parents[2] / "gen"
ACTUAL_V3 = GEN / "eval" / "runs" / "v3" / "quiz"


def test_archived_generation_v3_outputs_complete_for_all_counts():
    outputs = sorted(ACTUAL_V3.glob("fx-*.json"))
    assert len(outputs) == 10
    for output in outputs:
        generated = GeneratedQuiz.model_validate_json(output.read_text(encoding="utf-8"))
        passage = Passage.model_validate_json((GEN / "fixtures" / output.name).read_text(encoding="utf-8"))
        assert generated.passage_id == passage.id and not check_quiz(generated.quiz, passage)
        service = PredictionService()
        full = service.register_quiz(generated.model_dump(mode="json"), quiz_version="archived-v3", passage_body=passage.body)
        expected = dict(zip(question_ids(full), (question.answer_index for question in generated.quiz.questions), strict=True))
        for count in (1, 2, 3):
            user = f"user-{count}"
            service.set_question_count(user, count)
            preview = service.recommend(user)["quiz"]
            exposure = confirm(service, preview, user=user, exposure=user)
            assert len(exposure["quiz"]["questions"]) == count
            for slot, question in enumerate(exposure["quiz"]["questions"]):
                assert set(question) == {"item_id", "stem", "options"}
                assert service.submit_answer(user, **answer(
                    preview, slot, f"{user}-{slot}", expected[question["item_id"]], exposure=user,
                ))["is_correct"]
            assert service.complete_learning(user, exposure_id=user, **CLOCK)["status"] == "completed"
