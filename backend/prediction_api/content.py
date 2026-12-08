"""Retrieval eligibility and validated Generation publication."""

import hashlib
import json

from neuroknot_gen.schemas import GeneratedQuiz, Passage
from neuroknot_gen.validate import check_quiz
from ..rec_service.interests import interest_categories
from psycopg.rows import dict_row


class RetrievalCatalog:
    def __init__(self, connect):
        self.connect = connect

    def candidate_tiers(self, categories: list[str]) -> tuple[list[str], list[str]]:
        """Offer the entire eligible interest tier, then the remaining published catalog."""
        with self.connect() as connection:
            candidates = connection.execute("""
                SELECT p.id, p.category
                FROM passages p
                JOIN pred_publication q ON q.passage_id=p.id AND q.active_version IS NOT NULL
                ORDER BY p.id
            """).fetchall()
        wanted = set(interest_categories(categories))
        preferred, other = [], []
        for passage_id, category in candidates:
            (preferred if category in wanted else other).append(passage_id)
        return preferred, other

    def get_passage(self, passage_id: str) -> Passage:
        with self.connect() as connection, connection.cursor(row_factory=dict_row) as cursor:
            row = cursor.execute("""
                SELECT id, title, category, source, source_url, license, body
                FROM passages WHERE id=%s
            """, (passage_id,)).fetchone()
        if row is None:
            raise LookupError("Generation release requires a registered Retrieval passage")
        return Passage.model_validate(row)


def publish_validated(repository, catalog: RetrievalCatalog, generated: GeneratedQuiz, *,
                      item_difficulties: dict[int, int] | None = None, read_passage=None) -> dict:
    passage = (read_passage or catalog.get_passage)(generated.passage_id)
    issues = check_quiz(generated.quiz, passage)
    if issues:
        raise ValueError("Generation validation failed: " + "; ".join(issues))
    payload = generated.model_dump(mode="json")
    # Historical, reviewed artifacts predate Generation's per-run quiz_id.
    fallback = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    version = generated.quiz_id or f"archive-{fallback}"
    return repository.register_quiz(
        payload,
        quiz_version=version,
        passage_body=passage.body,
        item_difficulties=item_difficulties,
        metadata=passage.model_dump(exclude={"id", "body"}),
    )
