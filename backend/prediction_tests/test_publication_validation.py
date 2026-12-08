from pathlib import Path
from unittest.mock import Mock

import pytest

from backend.prediction_api.content import publish_validated
from neuroknot_gen.loader import load_passage
from neuroknot_gen.schemas import GeneratedQuiz


V3 = Path(__file__).resolve().parents[2] / "gen/eval/runs/v3/quiz"


def test_all_reviewed_v3_files_pass_the_publication_gate():
    paths = sorted(V3.glob("*.json"))
    assert len(paths) == 10
    for path in paths:
        generated = GeneratedQuiz.model_validate_json(path.read_bytes())
        repository = Mock()
        catalog = Mock()
        catalog.get_passage.side_effect = load_passage
        publish_validated(repository, catalog, generated)
        repository.register_quiz.assert_called_once()


@pytest.mark.parametrize("field,value", [("evidence", " "), ("stem", ""), ("explanation", " ")])
def test_invalid_v3_publication_is_rejected_before_repository_write(field, value):
    generated = GeneratedQuiz.model_validate_json((V3 / "fx-001.json").read_bytes())
    setattr(generated.quiz.questions[0], field, value)
    repository = Mock()
    catalog = Mock()
    catalog.get_passage.side_effect = load_passage
    with pytest.raises(ValueError, match="Generation validation failed"):
        publish_validated(repository, catalog, generated)
    repository.register_quiz.assert_not_called()
