"""Row-level PostgreSQL Prediction commands, receipts and consistent reads."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .elo import DEFAULT_LEVEL_PRIOR, DEFAULT_STAR_PRIOR, EloModel
from .learning_analytics import analyze_user
from .learning_events import (
    EVENT_VERSION, Completion, EventValidationError, Exposure, Submission,
    parse_envelope, parse_event, parse_sequence, parse_timestamp, require_id,
)
from .learning_history import AttemptTrace, EventConflictError, EventRecord, _revision
from .selection import PassageCandidate, PassageQuestion, select_passage, validate_question_count
from .service_workflow import (
    PredictionService, _build_quiz, _choice, _ITEM_HINT_SCALE, _PASSAGE_HINT_SCALE, _SERVICE_SELECTION,
)


_MODEL = EloModel().to_state()
_PUBLIC_METADATA = ("title", "category", "source", "source_url", "license")
_EXPLANATION_FIELDS = ("evidence", "explanation", "distractors")


def _iso(value):
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _settings(row):
    return {"question_count": row["question_count"] or 3, "level": row["level"],
            "revision": row["settings_revision"], "prior_locked": row["prior_locked"]}


def _model(user_id, level, skill_rows, items):
    """Use the exact existing model on the state rows necessary for this command."""
    return EloModel.from_state({
        **_MODEL,
        "user_prior": {user_id: DEFAULT_LEVEL_PRIOR.get(level, 0.0)},
        "user_skills": {
            user_id: {r["skill"]: {"theta": r["theta"], "attempts": r["attempts"]} for r in skill_rows}
        },
        "items": {
            r["item_id"]: {"skill": r["skill"], "difficulty": r["difficulty"], "attempts": r["attempts"]}
            for r in items
        },
    })


def _event(kind, identifier, user_id, exposure_id, occurred_at, **fields):
    return parse_event({
        "version": EVENT_VERSION, "type": kind, "event_id": f"workflow:{kind}:{identifier}",
        "user_id": user_id, "exposure_id": exposure_id, "occurred_at": _iso(occurred_at), **fields,
    })


@dataclass(frozen=True)
class _HistoryView:
    sequence: int
    records: tuple[EventRecord, ...]

    def read_records(self):
        return self.sequence, self.records


class RowPredictionRepository:
    """Accept a new psycopg connection or a pool's connection context manager."""

    def __init__(self, connection_factory):
        self._connect = connection_factory

    @staticmethod
    def _read_snapshot(db):
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")

    @staticmethod
    def _locked_user(db, user_id):
        require_id(user_id, "user_id")
        db.execute("INSERT INTO pred_user (user_id) VALUES (%s) ON CONFLICT DO NOTHING", (user_id,))
        return db.execute("SELECT * FROM pred_user WHERE user_id = %s FOR UPDATE", (user_id,)).fetchone()

    @staticmethod
    def _lock_receipt(db, kind, identifier):
        # IDs have historically been global. Serialize a reused ID before the stream tail.
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 41031))", (f"pred:{kind}:{identifier}",))

    @staticmethod
    def _clock(db, count, occurred_at, applied_at, *, expires_at=None):
        head = db.execute(
            "SELECT sequence, last_at FROM pred_cursor FOR UPDATE"
        ).fetchone()
        sequence, previous = head["sequence"], head["last_at"]
        if applied_at is None or expires_at is not None:
            now = db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
            if expires_at is not None and now >= expires_at:
                raise EventConflictError("recommendation plan expired")
        if applied_at is None:
            applied = max(now, previous) if previous is not None else now
        else:
            applied = parse_timestamp(applied_at, "applied_at")
            if previous is not None and applied < previous:
                raise EventValidationError("applied_at must be nondecreasing")
        occurred = parse_timestamp(occurred_at) if occurred_at is not None else applied
        if occurred > applied:
            raise EventValidationError("applied_at cannot precede occurred_at")
        db.execute("UPDATE pred_cursor SET sequence = %s, last_at = %s", (sequence + count, applied))
        return sequence + 1, occurred, applied

    @staticmethod
    def _journal(db, sequence, applied, event, attempt=None):
        db.execute(
            "INSERT INTO pred_event (sequence, event_id, user_id, applied_at, event, attempt) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (sequence, event.event_id, event.user_id, applied, Jsonb(event.to_dict()),
             Jsonb(asdict(attempt)) if attempt is not None else None),
        )

    def register_user(self, user_id: str, *, onboarding_level: str | None = None) -> None:
        if onboarding_level is not None:
            if require_id(onboarding_level, "onboarding_level") not in DEFAULT_LEVEL_PRIOR:
                raise EventValidationError("unknown onboarding level")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            stored = self._locked_user(db, user_id)
            if stored["registered"] and stored["level"] == onboarding_level:
                return
            if stored["level"] is not None or db.execute(
                "SELECT 1 FROM pred_exposure WHERE user_id = %s LIMIT 1", (user_id,)
            ).fetchone():
                raise EventConflictError("onboarding is already pinned")
            db.execute("UPDATE pred_user SET registered = true, level = %s WHERE user_id = %s",
                       (onboarding_level, user_id))

    def set_question_count(self, user_id: str, question_count: int, *, revision: int | None = None) -> None:
        validate_question_count(question_count)
        if revision is not None and (type(revision) is not int or not 1 <= revision < 2**63):
            raise ValueError("revision must be a positive signed 64-bit integer")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            stored = self._locked_user(db, user_id)
            current = stored["settings_revision"]
            if revision is not None and revision <= current:
                if revision == current and question_count != stored["question_count"]:
                    raise EventConflictError("settings revision is already bound to a different value")
                return
            db.execute(
                "UPDATE pred_user SET question_count = %s, settings_revision = %s WHERE user_id = %s",
                (question_count, revision if revision is not None else current + 1, user_id),
            )

    def get_settings(self, user_id: str) -> dict:
        require_id(user_id, "user_id")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            row = db.execute(
                "SELECT u.*, (u.level IS NOT NULL OR EXISTS "
                "(SELECT 1 FROM pred_exposure e WHERE e.user_id = u.user_id)) AS prior_locked "
                "FROM pred_user u WHERE u.user_id = %s",
                (user_id,),
            ).fetchone()
            return _settings(row) if row else {"question_count": 3, "level": None, "revision": 0,
                                               "prior_locked": False}

    @staticmethod
    def _write_item(db, passage_id, version, slot, item, stars, scale, difficulty, attempts, explanation):
        db.execute(
            "INSERT INTO pred_item (item_id, passage_id, quiz_version, slot, skill, stem, options, answer_index, "
            "explanation, stars, difficulty_scale, difficulty, attempts) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (item.item_id, passage_id, version, slot, item.skill, item.stem, list(item.options),
             item.answer_index, Jsonb(explanation), stars, scale, difficulty, attempts),
        )

    def register_quiz(self, generated: Mapping, *, quiz_version: str, passage_body: str,
                      item_difficulties: Mapping[int, int | None] | None = None,
                      metadata: Mapping | None = None) -> dict:
        quiz = _build_quiz(generated, quiz_version, passage_body)
        passage_id = quiz.candidate.passage_id
        hint = quiz.candidate.difficulty_hint
        if item_difficulties is not None and not isinstance(item_difficulties, Mapping):
            raise ValueError("item_difficulties must be a mapping")
        overrides = item_difficulties or {}
        for slot, stars in overrides.items():
            if type(slot) is not int or slot not in range(3):
                raise ValueError("difficulty override must address a valid question slot")
            if stars is not None and (type(stars) is not int or not 1 <= stars <= 5):
                raise ValueError("difficulty must be an integer from 1 to 5 or null")
        if metadata is not None and (not isinstance(metadata, Mapping) or any(
            key not in _PUBLIC_METADATA or not isinstance(value, str) for key, value in metadata.items()
        )):
            raise ValueError("invalid publication metadata")
        metadata = dict(metadata or {})
        items = []
        for slot, item in enumerate(quiz.questions):
            source = generated["quiz"]["questions"][slot]
            stars = overrides.get(slot)
            scale = _ITEM_HINT_SCALE if stars is not None else _PASSAGE_HINT_SCALE if hint is not None else 1.0
            explanation = {key: source[key] for key in _EXPLANATION_FIELDS if key in source}
            items.append((item, stars if stars is not None else hint, scale, explanation))

        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            db.execute("INSERT INTO pred_publication (passage_id) VALUES (%s) ON CONFLICT DO NOTHING", (passage_id,))
            db.execute("SELECT passage_id FROM pred_publication WHERE passage_id = %s FOR UPDATE", (passage_id,))
            release = db.execute(
                "SELECT * FROM pred_release WHERE passage_id = %s AND quiz_version = %s", (passage_id, quiz_version)
            ).fetchone()
            if release:
                stored = db.execute(
                    "SELECT * FROM pred_item WHERE passage_id = %s AND quiz_version = %s ORDER BY slot",
                    (passage_id, quiz_version),
                ).fetchall()
                if (release["passage_body"], release["difficulty_hint"], release["metadata"]) != (
                    passage_body, hint, metadata
                ) or any(
                    (row["item_id"], row["skill"], row["stem"], row["options"], row["answer_index"],
                     row["stars"]) != (item.item_id, item.skill, item.stem, list(item.options), item.answer_index, stars)
                    or row["difficulty_scale"] not in (scale, 1.0)
                    or (row["explanation"] != explanation and row["explanation"])
                    for row, (item, stars, scale, explanation) in zip(stored, items, strict=True)
                ):
                    raise EventConflictError("quiz_version is already bound to different content or difficulty")
                return {**quiz.public(), **metadata}

            db.execute(
                "INSERT INTO pred_release (passage_id, quiz_version, passage_body, difficulty_hint, metadata)"
                " VALUES (%s, %s, %s, %s, %s)", (passage_id, quiz_version, passage_body, hint, Jsonb(metadata)),
            )
            for slot, (item, stars, scale, explanation) in enumerate(items):
                self._write_item(db, passage_id, quiz_version, slot, item, stars, scale,
                                 DEFAULT_STAR_PRIOR.get(stars, 0.0) * scale, 0, explanation)
            db.execute("UPDATE pred_publication SET active_version = %s WHERE passage_id = %s",
                       (quiz_version, passage_id))
            return {**quiz.public(), **metadata}

    @staticmethod
    def _public_quiz(release, items):
        return {
            "passage_id": release["passage_id"], "quiz_version": release["quiz_version"],
            "passage_body": release["passage_body"],
            **{name: release["metadata"][name] for name in _PUBLIC_METADATA if name in release["metadata"]},
            "questions": [
                {"item_id": item["item_id"], "stem": item["stem"], "options": item["options"]} for item in items
            ],
        }

    @staticmethod
    def _skill_rows(db, user_id):
        return db.execute("SELECT * FROM pred_user_skill WHERE user_id = %s", (user_id,)).fetchall()

    def _select(self, db, user_id, user, allowed, diagnostics=False, *, lock_items=False):
        # The lock uses immutable item IDs in one order. Multiple confirms can share these locks.
        if lock_items:
            db.execute(
                "SELECT i.item_id FROM pred_publication p JOIN pred_item i ON "
                "i.passage_id = p.passage_id AND i.quiz_version = p.active_version "
                "WHERE p.passage_id = ANY(%s) ORDER BY i.item_id FOR SHARE OF i", (allowed,),
            ).fetchall()
        predicates = []
        params = [user_id]
        if allowed is not None:
            predicates.append("p.passage_id = ANY(%s)")
            params.append(allowed)
        if not diagnostics:
            predicates.append("e.exposure_id IS NULL")
        where = "WHERE " + " AND ".join(predicates) if predicates else ""
        items = db.execute(
            "SELECT i.item_id, i.passage_id, i.quiz_version, i.skill, i.difficulty, i.attempts, "
            "e.exposure_id IS NOT NULL AS seen "
            "FROM pred_publication p JOIN pred_item i ON i.passage_id = p.passage_id "
            "AND i.quiz_version = p.active_version "
            "LEFT JOIN pred_exposure e ON e.user_id = %s AND e.passage_id = p.passage_id "
            f"{where} ORDER BY i.passage_id, i.slot",
            params,
        ).fetchall()
        groups = {}
        seen = set()
        for row in items:
            if row["seen"]:
                seen.add(row["passage_id"])
            groups.setdefault(row["passage_id"], []).append(row)
        candidates = [
            PassageCandidate(passage, tuple(PassageQuestion(row["item_id"], row["skill"]) for row in questions))
            for passage, questions in groups.items()
        ]
        skills = self._skill_rows(db, user_id)
        model = _model(user_id, user["level"], skills, items)
        selected = select_passage(
            model, user_id, candidates, seen_passage_ids=seen, skill_attempts={r["skill"]: r["attempts"] for r in skills},
            config=_SERVICE_SELECTION, question_count=user["question_count"] or 3, diagnostics=diagnostics,
        )
        return selected, groups

    def recommend(self, user_id: str, *, candidate_passage_ids=None, diagnostics: bool = False) -> dict:
        require_id(user_id, "user_id")
        if isinstance(candidate_passage_ids, (str, bytes)):
            raise ValueError("candidate_passage_ids must be a collection of passage IDs")
        allowed = None if candidate_passage_ids is None else sorted({
            require_id(passage_id, "candidate passage_id") for passage_id in candidate_passage_ids
        })
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._read_snapshot(db)
            user = db.execute("SELECT * FROM pred_user WHERE user_id = %s", (user_id,)).fetchone()
            cursor = db.execute("SELECT sequence FROM pred_cursor").fetchone()["sequence"]
            selected, groups = self._select(db, user_id, user or {"level": None, "question_count": 3},
                                            allowed, diagnostics)
            quiz = None
            ids = [q.item_id for q in selected.selected_questions]
            if selected.passage is not None:
                pid = selected.passage.passage_id
                version = groups[pid][0]["quiz_version"]
                release = db.execute(
                    "SELECT * FROM pred_release WHERE passage_id = %s AND quiz_version = %s", (pid, version)
                ).fetchone()
                items = db.execute(
                    "SELECT item_id, stem, options FROM pred_item WHERE item_id = ANY(%s) ORDER BY slot", (ids,)
                ).fetchall()
                quiz = self._public_quiz(release, items)
            response = {"through_sequence": str(cursor), "quiz": quiz}
            if diagnostics:
                response["selection"] = {
                    "item_ids": ids, "reasons": list(selected.reasons),
                    "scores": None if selected.scores is None else asdict(selected.scores),
                    "eligible_count": selected.eligible_count, "excluded_seen": selected.excluded_seen,
                    "excluded_unregistered": selected.excluded_unregistered,
                    "candidates": [asdict(score) for score in selected.candidate_scores],
                }
            return response

    @staticmethod
    def _exposure(db, user_id, exposure_id):
        row = db.execute(
            "SELECT * FROM pred_exposure WHERE exposure_id = %s AND user_id = %s", (exposure_id, user_id),
        ).fetchone()
        if row is None:
            raise LookupError("unknown exposure for this user")
        return row

    @staticmethod
    def _item_rows(db, exposure_id):
        return db.execute(
            "SELECT i.item_id, i.stem, i.options FROM pred_exposure_item e JOIN pred_item i USING (item_id) "
            "WHERE e.exposure_id = %s ORDER BY e.ordinal", (exposure_id,),
        ).fetchall()

    def _exposure_receipt(self, db, row):
        release = db.execute(
            "SELECT * FROM pred_release WHERE passage_id = %s AND quiz_version = %s",
            (row["passage_id"], row["quiz_version"]),
        ).fetchone()
        return {
            "exposure_id": row["exposure_id"], "sequence": str(row["sequence"]),
            "quiz": self._public_quiz(release, self._item_rows(db, row["exposure_id"])),
        }

    @staticmethod
    def _ordered_ids(expected_item_ids):
        if expected_item_ids is None:
            return None
        if not isinstance(expected_item_ids, Sequence) or isinstance(expected_item_ids, (str, bytes)):
            raise ValueError("expected_item_ids must be an ordered sequence")
        validate_question_count(len(expected_item_ids))
        ids = tuple(require_id(item_id, "expected_item_id") for item_id in expected_item_ids)
        if len(set(ids)) != len(ids):
            raise ValueError("expected_item_ids must be distinct")
        return ids

    def confirm_exposure(
        self, user_id: str, *, exposure_id: str, passage_id: str, quiz_version: str,
        expected_item_ids: Sequence[str] | None = None, occurred_at: str | None = None,
        applied_at: str | None = None, allow_create: bool = True, plan_expires_at: datetime | None = None,
        require_no_active: bool = False,
    ) -> dict:
        require_id(exposure_id, "exposure_id")
        require_id(passage_id, "passage_id")
        require_id(quiz_version, "quiz_version")
        expected = self._ordered_ids(expected_item_ids)
        if plan_expires_at is not None and (
            not isinstance(plan_expires_at, datetime) or plan_expires_at.utcoffset() is None
        ):
            raise ValueError("plan_expires_at must be a timezone-aware datetime")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            user = self._locked_user(db, user_id)
            self._lock_receipt(db, "exposure", exposure_id)
            existing = db.execute("SELECT * FROM pred_exposure WHERE exposure_id = %s", (exposure_id,)).fetchone()
            if existing:
                if (existing["user_id"], existing["passage_id"], existing["quiz_version"]) != (
                    user_id, passage_id, quiz_version
                ):
                    raise EventConflictError("exposure_id is already bound to a different exposure")
                receipt = self._exposure_receipt(db, existing)
                ids = tuple(item["item_id"] for item in receipt["quiz"]["questions"])
                if expected is not None and expected != ids:
                    raise EventConflictError("exposure_id is already bound to different items")
                return receipt
            if not allow_create:
                raise EventConflictError("recommendation plan expired")
            if require_no_active and db.execute(
                "SELECT 1 FROM pred_exposure e WHERE e.user_id = %s AND NOT EXISTS "
                "(SELECT 1 FROM pred_completion c WHERE c.exposure_id = e.exposure_id) LIMIT 1", (user_id,),
            ).fetchone():
                raise EventConflictError("an exposure is already in progress")
            release = db.execute(
                "SELECT active_version FROM pred_publication WHERE passage_id = %s FOR SHARE", (passage_id,),
            ).fetchone()
            if release is None or release["active_version"] != quiz_version:
                raise EventConflictError("quiz version is not active")
            if db.execute(
                "SELECT 1 FROM pred_exposure WHERE user_id = %s AND passage_id = %s", (user_id, passage_id),
            ).fetchone():
                raise EventConflictError("passage has already been exposed to this user")
            selected, _ = self._select(db, user_id, user, [passage_id], lock_items=True)
            ids = tuple(q.item_id for q in selected.selected_questions)
            if not ids or (expected is not None and ids != expected):
                raise EventConflictError("exposure items are no longer available or the recommendation changed")
            edition = db.execute(
                "SELECT * FROM pred_release WHERE passage_id = %s AND quiz_version = %s", (passage_id, quiz_version),
            ).fetchone()
            items = db.execute(
                "SELECT item_id, stem, options FROM pred_item WHERE item_id = ANY(%s) ORDER BY slot", (list(ids),),
            ).fetchall()
            quiz = self._public_quiz(edition, items)
            seq, occurred, applied = self._clock(db, 1, occurred_at, applied_at, expires_at=plan_expires_at)
            event = _event(
                "exposure", exposure_id, user_id, exposure_id, occurred, passage_id=passage_id,
                quiz_version=quiz_version, item_ids=list(ids),
                policy_version="coverage-first-v1" if len(ids) < 3 else "combined-v1",
            )
            self._journal(db, seq, applied, event)
            db.execute(
                "INSERT INTO pred_exposure (exposure_id, user_id, passage_id, quiz_version, sequence, occurred_at) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (exposure_id, user_id, passage_id, quiz_version, seq, occurred),
            )
            db.executemany(
                "INSERT INTO pred_exposure_item (exposure_id, passage_id, quiz_version, item_id, ordinal) "
                "VALUES (%s, %s, %s, %s, %s)",
                [(exposure_id, passage_id, quiz_version, item_id, slot) for slot, item_id in enumerate(ids)],
            )
            return {"exposure_id": exposure_id, "sequence": str(seq), "quiz": quiz}

    @staticmethod
    def _submission_receipt(row):
        return {"submission_id": row["submission_id"], "is_correct": row["is_correct"],
                "is_retry": row["is_retry"], "sequence": str(row["sequence"])}

    @staticmethod
    def _remaining(db, exposure_id):
        counts = db.execute(
            "SELECT (SELECT count(*) FROM pred_exposure_item WHERE exposure_id = %s) AS exposed, "
            "(SELECT count(*) FROM pred_submission WHERE exposure_id = %s AND NOT is_retry) AS answered",
            (exposure_id, exposure_id),
        ).fetchone()
        return counts["exposed"] - counts["answered"]

    @staticmethod
    def _end_exposure(db, sequence, applied, event):
        RowPredictionRepository._journal(db, sequence, applied, event)
        db.execute("INSERT INTO pred_completion (exposure_id, sequence, status) VALUES (%s, %s, %s)",
                   (event.exposure_id, sequence, event.status))

    def submit_answer(self, user_id: str, *, exposure_id: str, item_id: str, submission_id: str,
                      choice_index: int, occurred_at: str | None = None, applied_at: str | None = None) -> dict:
        require_id(exposure_id, "exposure_id")
        require_id(item_id, "item_id")
        require_id(submission_id, "submission_id")
        choice_index = _choice(choice_index)
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            user = self._locked_user(db, user_id)
            exposure = self._exposure(db, user_id, exposure_id)
            self._lock_receipt(db, "submission", submission_id)
            previous = db.execute(
                "SELECT * FROM pred_submission WHERE submission_id = %s", (submission_id,),
            ).fetchone()
            if previous:
                if (previous["user_id"], previous["exposure_id"], previous["item_id"], previous["choice_index"]) != (
                    user_id, exposure_id, item_id, choice_index
                ):
                    raise EventConflictError("submission_id is already bound to a different answer")
                return self._submission_receipt(previous)
            if db.execute("SELECT 1 FROM pred_completion WHERE exposure_id = %s", (exposure_id,)).fetchone():
                raise EventConflictError("exposure has already ended")
            item = db.execute(
                "SELECT i.item_id, i.skill, i.answer_index, i.difficulty, i.attempts "
                "FROM pred_exposure_item e JOIN pred_item i USING (item_id) "
                "WHERE e.exposure_id = %s AND e.item_id = %s FOR UPDATE OF i", (exposure_id, item_id),
            ).fetchone()
            if item is None:
                raise LookupError("item was not exposed in this quiz")
            retry = db.execute(
                "SELECT 1 FROM pred_submission WHERE user_id = %s AND item_id = %s AND NOT is_retry",
                (user_id, item_id),
            ).fetchone() is not None
            skill = item["skill"]
            skill_row = db.execute("SELECT * FROM pred_user_skill WHERE user_id = %s AND skill = %s",
                                   (user_id, skill)).fetchone()
            model = _model(user_id, user["level"], [skill_row] if skill_row else [], [item])
            theta = model.user_rating(user_id, skill)
            difficulty = model.item_difficulty(item_id)
            correct = choice_index == item["answer_index"]
            probability = model.predict(user_id, item_id) if retry else model.update(user_id, item_id, correct)
            trace = AttemptTrace(probability, theta, model.user_rating(user_id, skill), difficulty,
                                 model.item_difficulty(item_id), not retry)
            if not retry:
                db.execute(
                    "INSERT INTO pred_user_skill (user_id, skill, theta, attempts) VALUES (%s, %s, %s, 1) "
                    "ON CONFLICT (user_id, skill) DO UPDATE SET theta = EXCLUDED.theta, "
                    "attempts = pred_user_skill.attempts + 1", (user_id, skill, trace.theta_after),
                )
                db.execute("UPDATE pred_item SET difficulty = %s, attempts = attempts + 1 WHERE item_id = %s",
                           (trace.difficulty_after, item_id))
            remaining = self._remaining(db, exposure_id)
            completing = remaining == (0 if retry else 1)
            seq, occurred, applied = self._clock(db, 2 if completing else 1, occurred_at, applied_at)
            if occurred < exposure["occurred_at"]:
                raise EventValidationError("event occurred before exposure")
            event = _event(
                "submission", submission_id, user_id, exposure_id, occurred, submission_id=submission_id,
                passage_id=exposure["passage_id"], item_id=item_id, item_version=exposure["quiz_version"],
                skill=skill, is_correct=correct, is_retry=retry,
            )
            self._journal(db, seq, applied, event, trace)
            db.execute(
                "INSERT INTO pred_submission (submission_id, exposure_id, user_id, item_id, choice_index, "
                "is_correct, is_retry, sequence) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                (submission_id, exposure_id, user_id, item_id, choice_index, correct, retry, seq),
            )
            if completing:
                done = _event("completion", exposure_id, user_id, exposure_id, applied, status="completed")
                self._end_exposure(db, seq + 1, applied, done)
            return {"submission_id": submission_id, "is_correct": correct, "is_retry": retry, "sequence": str(seq)}

    def complete_learning(self, user_id: str, *, exposure_id: str, occurred_at: str | None = None,
                          applied_at: str | None = None) -> dict:
        return self._finish_learning(user_id, exposure_id, "completed", occurred_at, applied_at)

    def abandon_learning(self, user_id: str, *, exposure_id: str, occurred_at: str | None = None,
                         applied_at: str | None = None) -> dict:
        return self._finish_learning(user_id, exposure_id, "abandoned", occurred_at, applied_at)

    def _finish_learning(self, user_id, exposure_id, status, occurred_at, applied_at):
        require_id(exposure_id, "exposure_id")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._locked_user(db, user_id)
            exposure = self._exposure(db, user_id, exposure_id)
            row = db.execute("SELECT * FROM pred_completion WHERE exposure_id = %s", (exposure_id,)).fetchone()
            if row:
                if row["status"] != status:
                    raise EventConflictError("exposure already ended with a different status")
                return {"exposure_id": exposure_id, "status": status, "sequence": str(row["sequence"])}
            if status == "completed" and self._remaining(db, exposure_id):
                raise EventValidationError("completion requires an answer for every exposed item")
            seq, occurred, applied = self._clock(db, 1, occurred_at, applied_at)
            if occurred < exposure["occurred_at"]:
                raise EventValidationError("event occurred before exposure")
            event = _event("completion", exposure_id, user_id, exposure_id, occurred, status=status)
            self._end_exposure(db, seq, applied, event)
            return {"exposure_id": exposure_id, "status": status, "sequence": str(seq)}

    def _session(self, db, exposure):
        exposure_id = exposure["exposure_id"]
        receipt = self._exposure_receipt(db, exposure)
        closure = db.execute(
            "SELECT status FROM pred_completion WHERE exposure_id = %s", (exposure_id,),
        ).fetchone()
        receipt["completed"] = bool(closure and closure["status"] == "completed")
        receipt["abandoned"] = bool(closure and closure["status"] == "abandoned")
        answers = db.execute(
            "SELECT * FROM pred_submission WHERE exposure_id = %s AND NOT is_retry ORDER BY sequence",
            (exposure_id,),
        ).fetchall()
        receipt["answers"] = [
            {**self._submission_receipt(row), "item_id": row["item_id"], "choice_index": row["choice_index"]}
            for row in answers
        ]
        return receipt

    def get_exposure(self, user_id: str, exposure_id: str) -> dict:
        require_id(user_id, "user_id")
        require_id(exposure_id, "exposure_id")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._read_snapshot(db)
            return self._session(db, self._exposure(db, user_id, exposure_id))

    def latest_exposure(self, user_id: str) -> dict | None:
        require_id(user_id, "user_id")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._read_snapshot(db)
            row = db.execute(
                "SELECT e.* FROM pred_exposure e WHERE user_id = %s AND NOT EXISTS "
                "(SELECT 1 FROM pred_completion c WHERE c.exposure_id = e.exposure_id) "
                "ORDER BY sequence DESC LIMIT 1", (user_id,),
            ).fetchone()
            return self._session(db, row) if row else None

    def get_explanations(self, user_id: str, exposure_id: str) -> dict:
        require_id(user_id, "user_id")
        require_id(exposure_id, "exposure_id")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._read_snapshot(db)
            self._exposure(db, user_id, exposure_id)
            if not db.execute(
                "SELECT 1 FROM pred_completion WHERE exposure_id = %s AND status = 'completed'", (exposure_id,),
            ).fetchone():
                raise PermissionError("explanations require a completed exposure")
            items = db.execute(
                "SELECT i.item_id, i.skill, i.answer_index, i.explanation FROM pred_exposure_item e "
                "JOIN pred_item i USING (item_id) WHERE e.exposure_id = %s ORDER BY e.ordinal", (exposure_id,),
            ).fetchall()
            return {"exposure_id": exposure_id, "questions": [
                {"item_id": item["item_id"], "skill": item["skill"], "answer_index": item["answer_index"],
                 **{name: item["explanation"][name] for name in _EXPLANATION_FIELDS if name in item["explanation"]}}
                for item in items
            ]}

    def analyze(self, user_id: str, *, as_of: str | None = None, timezone_name: str = "Asia/Seoul",
                through_sequence: str | int | None = None, include_theta_history: bool = True) -> dict:
        require_id(user_id, "user_id")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._read_snapshot(db)
            point = db.execute("SELECT sequence, clock_timestamp() AS now FROM pred_cursor").fetchone()
            cutoff = parse_timestamp(as_of, "as_of") if as_of is not None else point["now"]
            upper = point["sequence"]
            if through_sequence is not None:
                upper = parse_sequence(through_sequence, allow_zero=True)
                if upper > point["sequence"]:
                    raise ValueError("through_sequence is outside the available sequenced history")
            rows = db.execute(
                "SELECT sequence, applied_at, event, attempt FROM pred_event "
                "WHERE user_id = %s AND applied_at <= %s AND sequence <= %s ORDER BY sequence",
                (user_id, cutoff, upper),
            ).fetchall()
            records = tuple(
                EventRecord(parse_event(row["event"]), AttemptTrace(**row["attempt"]) if row["attempt"] else None,
                            row["sequence"], row["applied_at"].astimezone(UTC)) for row in rows
            )
            return analyze_user(_HistoryView(point["sequence"], records), user_id, as_of=_iso(cutoff),
                                timezone_name=timezone_name, through_sequence=through_sequence,
                                include_theta_history=include_theta_history)

    def _checkpoint(self, db):
        cursor = db.execute("SELECT sequence FROM pred_cursor").fetchone()["sequence"]
        users = db.execute("SELECT * FROM pred_user ORDER BY user_id").fetchall()
        releases = db.execute("SELECT * FROM pred_release ORDER BY publication_order").fetchall()
        items = db.execute("SELECT * FROM pred_item ORDER BY slot").fetchall()
        journal = db.execute("SELECT * FROM pred_event ORDER BY sequence").fetchall()
        choices = db.execute("SELECT submission_id, choice_index FROM pred_submission").fetchall()
        skill_rows = db.execute("SELECT * FROM pred_user_skill").fetchall()

        user_skills = {}
        for row in skill_rows:
            user_skills.setdefault(row["user_id"], {})[row["skill"]] = {
                "theta": row["theta"], "attempts": row["attempts"],
            }
        onboarding = {r["user_id"]: r["level"] for r in users if r["registered"]}
        model = {
            **_MODEL, "user_prior": {user: DEFAULT_LEVEL_PRIOR.get(level, 0.0) for user, level in onboarding.items()},
            "user_skills": user_skills,
            "items": {
                r["item_id"]: {"skill": r["skill"], "difficulty": r["difficulty"], "attempts": r["attempts"]}
                for r in items
            },
        }
        groups = {}
        catalog_items = []
        for item in sorted(items, key=lambda row: row["item_id"]):
            entry = {"item_id": item["item_id"], "item_version": item["quiz_version"],
                     "skill": item["skill"], "difficulty": item["stars"]}
            if item["difficulty_scale"] != 1:
                entry["difficulty_scale"] = item["difficulty_scale"]
            catalog_items.append(entry)
            groups.setdefault((item["passage_id"], item["quiz_version"]), []).append(item)
        quizzes = []
        manifests = []
        for release in releases:
            key = release["passage_id"], release["quiz_version"]
            questions = sorted(groups[key], key=lambda row: row["slot"])
            manifests.append({
                "passage_id": key[0], "quiz_version": key[1], "item_ids": [row["item_id"] for row in questions],
            })
            quizzes.append({
                "passage_id": key[0], "quiz_version": key[1], "passage_body": release["passage_body"],
                "difficulty_hint": release["difficulty_hint"], "questions": [
                    {field: q[field] for field in ("item_id", "skill", "stem", "options", "answer_index")}
                    for q in questions
                ],
            })
        catalog = {"items": catalog_items, "quizzes": sorted(manifests, key=lambda x: (x["passage_id"],
                                                                                       x["quiz_version"]))}
        return {
            "version": 2, "quizzes": quizzes,
            "choices": {r["submission_id"]: r["choice_index"] for r in choices},
            "question_counts": {r["user_id"]: r["question_count"] for r in users if r["question_count"] is not None},
            "history": {
                "checkpoint_version": 1, "model_revision": "elo-v1", "stream_id": "learning",
                "through_sequence": str(cursor), "model": model, "catalog": catalog,
                "catalog_revision": _revision(catalog), "onboarding_levels": onboarding,
                "onboarding_revision": _revision(onboarding), "journal": [
                    {"envelope": {"sequence": str(r["sequence"]), "applied_at": _iso(r["applied_at"]),
                                  "event": r["event"]}, "attempt": r["attempt"]} for r in journal
                ],
            },
        }

    def export_checkpoint(self) -> dict:
        """Export a legacy-compatible comparison snapshot from a single DB snapshot."""
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._read_snapshot(db)
            return self._checkpoint(db)

    def export_backup(self) -> dict:
        """Include operational metadata outside of the legacy checkpoint format."""
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._read_snapshot(db)
            bundle = {
                "version": 2, "checkpoint": self._checkpoint(db),
                "active_versions": {r["passage_id"]: r["active_version"] for r in db.execute(
                    "SELECT passage_id, active_version FROM pred_publication ORDER BY passage_id",
                ).fetchall()},
                "releases": db.execute(
                    "SELECT passage_id, quiz_version, metadata FROM pred_release ORDER BY publication_order",
                ).fetchall(),
                "explanations": {r["item_id"]: r["explanation"] for r in db.execute(
                    "SELECT item_id, explanation FROM pred_item ORDER BY item_id",
                ).fetchall()},
                "settings_revisions": {r["user_id"]: r["settings_revision"] for r in db.execute(
                    "SELECT user_id, settings_revision FROM pred_user ORDER BY user_id",
                ).fetchall()},
            }
            return {**bundle, "checksum": _revision(bundle)}

    def import_checkpoint(self, state: Mapping) -> None:
        """Import a verified v1/v2 file into an empty, maintenance-mode schema."""
        verified = PredictionService.from_checkpoint(state).checkpoint()
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._import(db, verified)

    def import_backup(self, backup: Mapping) -> None:
        """Restore a private row-store backup atomically into an empty schema."""
        version = backup.get("version") if isinstance(backup, Mapping) else None
        keys = {"version", "checkpoint", "releases", "explanations", "settings_revisions", "checksum"}
        if version == 2:
            keys.add("active_versions")
        if type(version) is not int or version not in (1, 2) or backup.keys() != keys:
            raise ValueError("unsupported Prediction backup")
        if backup["checksum"] != _revision({name: value for name, value in backup.items() if name != "checksum"}):
            raise ValueError("Prediction backup checksum mismatch")
        verified = PredictionService.from_checkpoint(backup["checkpoint"]).checkpoint()
        active = backup.get("active_versions")
        if version == 2:
            versions = {(quiz["passage_id"], quiz["quiz_version"]) for quiz in verified["quizzes"]}
            known = {passage_id for passage_id, _ in versions}
            if (not isinstance(active, Mapping) or not known <= active.keys() or any(
                not isinstance(passage_id, str) or not passage_id or
                (quiz_version is not None and
                 (not isinstance(quiz_version, str) or (passage_id, quiz_version) not in versions))
                for passage_id, quiz_version in active.items()
            )):
                raise ValueError("invalid active publication versions in backup")
        with self._connect() as conn, conn.cursor(row_factory=dict_row) as db:
            self._import(db, verified)
            if active:
                db.executemany(
                    "INSERT INTO pred_publication (passage_id, active_version) VALUES (%s, %s) "
                    "ON CONFLICT (passage_id) DO UPDATE SET active_version = EXCLUDED.active_version",
                    active.items(),
                )
            for row in backup["releases"]:
                result = db.execute(
                    "UPDATE pred_release SET metadata = %s WHERE passage_id = %s AND quiz_version = %s",
                    (Jsonb(row["metadata"]), row["passage_id"], row["quiz_version"]),
                )
                if result.rowcount != 1:
                    raise ValueError("backup refers to an unknown quiz release")
            for item_id, explanation in backup["explanations"].items():
                if db.execute("UPDATE pred_item SET explanation = %s WHERE item_id = %s",
                              (Jsonb(explanation), item_id)).rowcount != 1:
                    raise ValueError("backup refers to an unknown item")
            for user_id, revision in backup["settings_revisions"].items():
                db.execute(
                    "INSERT INTO pred_user (user_id, settings_revision) VALUES (%s, %s) "
                    "ON CONFLICT (user_id) DO UPDATE SET settings_revision = EXCLUDED.settings_revision",
                    (user_id, revision),
                )

    def _import(self, db, state):
        db.execute("LOCK TABLE pred_user, pred_publication IN ACCESS EXCLUSIVE MODE")
        if db.execute(
            "SELECT sequence <> 0 OR EXISTS (SELECT 1 FROM pred_user) "
            "OR EXISTS (SELECT 1 FROM pred_publication) AS occupied FROM pred_cursor"
        ).fetchone()["occupied"]:
            raise ValueError("Prediction import requires an empty schema")
        history = state["history"]
        if history["stream_id"] != "learning" or history["model"]["config"] != _MODEL["config"]:
            raise ValueError("checkpoint stream or Elo configuration is unsupported")
        journal = [(parse_envelope(row["envelope"]), row["attempt"]) for row in history["journal"]]
        levels = history["onboarding_levels"]
        counts = state["question_counts"]
        model = history["model"]
        user_ids = set(levels) | set(counts) | {envelope.event.user_id for envelope, _ in journal}
        db.executemany(
            "INSERT INTO pred_user (user_id, registered, level, question_count) VALUES (%s, %s, %s, %s)",
            [(user, user in levels, levels.get(user), counts.get(user)) for user in sorted(user_ids)],
        )
        db.executemany(
            "INSERT INTO pred_user_skill (user_id, skill, theta, attempts) VALUES (%s, %s, %s, %s)",
            [(user, skill, r["theta"], r["attempts"]) for user, skills in model["user_skills"].items()
             for skill, r in skills.items()],
        )
        catalog = {row["item_id"]: row for row in history["catalog"]["items"]}
        active = {}
        for release in state["quizzes"]:
            passage = release["passage_id"]
            version = release["quiz_version"]
            if passage not in active:
                db.execute("INSERT INTO pred_publication (passage_id) VALUES (%s)", (passage,))
            active[passage] = version
            db.execute(
                "INSERT INTO pred_release (passage_id, quiz_version, passage_body, difficulty_hint) "
                "VALUES (%s, %s, %s, %s)", (passage, version, release["passage_body"], release["difficulty_hint"]),
            )
            quiz = _build_quiz({"passage_id": passage, "quiz": release}, version, release["passage_body"])
            for slot, item in enumerate(quiz.questions):
                metadata = catalog[item.item_id]
                stats = model["items"][item.item_id]
                self._write_item(db, passage, version, slot, item, metadata["difficulty"],
                                 metadata.get("difficulty_scale", 1.0), stats["difficulty"], stats["attempts"], {})
        db.executemany("UPDATE pred_publication SET active_version = %s WHERE passage_id = %s",
                       [(version, passage) for passage, version in active.items()])

        db.executemany(
            "INSERT INTO pred_event (sequence, event_id, user_id, applied_at, event, attempt) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [(envelope.sequence, envelope.event.event_id, envelope.event.user_id, envelope.applied_at,
              Jsonb(envelope.event.to_dict()), Jsonb(attempt) if attempt is not None else None)
             for envelope, attempt in journal],
        )
        exposures = [(env.sequence, env.event) for env, _ in journal if isinstance(env.event, Exposure)]
        db.executemany(
            "INSERT INTO pred_exposure (exposure_id, user_id, passage_id, quiz_version, sequence, occurred_at) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            [(e.exposure_id, e.user_id, e.passage_id, e.quiz_version, seq, e.occurred_at) for seq, e in exposures],
        )
        db.executemany(
            "INSERT INTO pred_exposure_item (exposure_id, passage_id, quiz_version, item_id, ordinal) "
            "VALUES (%s, %s, %s, %s, %s)",
            [(e.exposure_id, e.passage_id, e.quiz_version, item_id, ordinal)
             for _, e in exposures for ordinal, item_id in enumerate(e.item_ids)],
        )
        submissions = [(env.sequence, env.event) for env, _ in journal if isinstance(env.event, Submission)]
        db.executemany(
            "INSERT INTO pred_submission (sequence, submission_id, exposure_id, user_id, item_id, choice_index, "
            "is_correct, is_retry) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [(seq, e.submission_id, e.exposure_id, e.user_id, e.item_id, state["choices"][e.submission_id],
              e.is_correct, e.is_retry) for seq, e in submissions],
        )
        db.executemany(
            "INSERT INTO pred_completion (sequence, exposure_id, status) VALUES (%s, %s, %s)",
            [(env.sequence, env.event.exposure_id, env.event.status) for env, _ in journal
             if isinstance(env.event, Completion)],
        )
        if journal:
            last = journal[-1][0]
            db.execute("UPDATE pred_cursor SET sequence = %s, last_at = %s", (last.sequence, last.applied_at))
