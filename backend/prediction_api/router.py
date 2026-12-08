"""Authenticated application commands and strictly public Prediction DTOs."""

from contextlib import contextmanager
from datetime import UTC, datetime
import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field
from psycopg import OperationalError
from psycopg.errors import DeadlockDetected, LockNotAvailable, QueryCanceled, SerializationFailure
from psycopg_pool import PoolTimeout

from neuroknot_ml.learning_history import EventConflictError

from ..http_errors import error_detail

from .content import RetrievalCatalog
from .plans import Plans


Id = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")]
PathId = Annotated[str, Path(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9._:-]+$")]
Count = Annotated[int, Field(strict=True, ge=1, le=3)]
Choice = Annotated[int, Field(strict=True, ge=0, le=3)]
Cursor = Annotated[str, Field(pattern=r"^[0-9]+$", max_length=19)]
RETRYABLE = (DeadlockDetected, LockNotAvailable, QueryCanceled, SerializationFailure, OperationalError, PoolTimeout)


class ClientInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SettingsUpdate(ClientInput):
    questions_per_passage: Count
    expected_revision: Cursor | None = None


class Settings(BaseModel):
    questions_per_passage: Count
    revision: Cursor


class ConfirmRequest(ClientInput):
    plan_token: Annotated[str, Field(min_length=1, max_length=4096)]


class SubmissionRequest(ClientInput):
    exposure_id: Id
    item_id: Id
    submission_id: Id
    choice_index: Choice


class PlanQuiz(BaseModel):
    passage_id: str
    quiz_version: str
    plan_token: str
    title: str | None = None
    category: str | None = None


class NextResponse(BaseModel):
    through_sequence: Cursor
    quiz: PlanQuiz | None
    unavailable_reason: Literal["catalog_empty", "already_seen"] | None = None


class Question(BaseModel):
    item_id: str
    stem: str
    options: list[str]


class Quiz(BaseModel):
    passage_id: str
    quiz_version: str
    passage_body: str
    title: str | None = None
    category: str | None = None
    source: str | None = None
    source_url: str | None = None
    license: str | None = None
    questions: list[Question]


class Answer(BaseModel):
    item_id: str
    choice_index: Choice
    is_correct: bool


class ExposureResponse(BaseModel):
    exposure_id: str
    sequence: Cursor
    quiz: Quiz
    completed: bool = False
    abandoned: bool = False
    answers: list[Answer] = Field(default_factory=list)


class Receipt(BaseModel):
    submission_id: str
    sequence: Cursor
    is_correct: bool
    is_retry: bool


class Completion(BaseModel):
    exposure_id: str
    status: Literal["completed"]
    sequence: Cursor


class Abandonment(BaseModel):
    exposure_id: str
    status: Literal["abandoned"]
    sequence: Cursor


class Distractor(BaseModel):
    option_index: Choice
    why_wrong: str
    error_type: str = Field(description="출제자가 선택지에 부여한 의도 범주")


class Explanation(BaseModel):
    item_id: str
    answer_index: Choice
    evidence: str
    explanation: str
    distractors: list[Distractor]
    skill: str | None = None


class Explanations(BaseModel):
    items: list[Explanation]


class Summary(BaseModel):
    first_attempts: int
    correct_first_attempts: int
    observed_accuracy: float | None
    retries: int
    exposures: int
    exposed_passages: int
    exposed_items: int
    completed_sessions: int
    abandoned_sessions: int


class Daily(BaseModel):
    date: str
    first_attempts: int
    completed_sessions: int


class Weekly(BaseModel):
    week_start: str
    first_attempts: int
    exposed_items: int
    completed_sessions: int
    streak_days: int
    days: list[Daily]


class SkillProgress(BaseModel):
    attempts: int
    correct: int
    observed_accuracy: float | None
    has_sufficient_history: bool
    status: str
    trend: Literal["up", "down", "steady"] | None


class Analytics(BaseModel):
    as_of: str
    timezone: str
    data_status: str
    daily_goal: int | None
    summary: Summary
    weekly: Weekly
    skills: dict[str, SkillProgress]
    through_sequence: Cursor


def error(status: int, code: str, message: str) -> HTTPException:
    headers = {"Retry-After": "1"} if status == 503 else None
    return HTTPException(status, error_detail(code, message), headers=headers)


@contextmanager
def observe_database(request: Request, stage: Literal["auth", "registration", "store"]):
    timing = "prediction_auth_ms" if stage == "auth" else "prediction_store_ms"
    start = time.perf_counter()
    try:
        yield
    except RETRYABLE:
        request.state.prediction_retryable = True
        request.state.prediction_retry_stage = stage
        raise error(503, "retry_request", "같은 요청으로 잠시 후 다시 시도해 주세요.") from None
    finally:
        previous = getattr(request.state, timing, 0.0)
        setattr(request.state, timing, previous + (time.perf_counter() - start) * 1_000)


def call(request: Request, method, *args, plan: bool = False, settings: bool = False, **kwargs):
    try:
        with observe_database(request, "store"):
            return method(*args, **kwargs)
    except PermissionError:
        raise error(409, "incomplete", "학습 완료 후에 해설을 볼 수 있어요.") from None
    except LookupError:
        raise error(404, "not_found", "해당 학습 기록이 없어요.") from None
    except EventConflictError as exc:
        if settings:
            raise error(409, "settings_changed", "문항 수 설정을 다시 불러와 주세요.") from None
        if plan:
            if "expired" in str(exc):
                raise error(409, "plan_expired", "추천이 만료되었어요. 다시 추천을 받아 주세요.") from None
            raise error(409, "plan_changed", "추천이 바뀌었어요. 다시 추천을 받아 주세요.") from None
        raise error(409, "conflict", "이미 처리되었거나 현재 학습 흐름에 맞지 않는 요청입니다.") from None
    except ValueError as exc:
        if plan:
            if "expired" in str(exc):
                raise error(409, "plan_expired", "추천이 만료되었어요. 다시 추천을 받아 주세요.") from None
            raise error(409, "plan_changed", "추천이 바뀌었어요. 다시 추천을 받아 주세요.") from None
        if "not exposed" in str(exc):
            raise error(404, "not_found", "해당 학습 기록이 없어요.") from None
        raise error(422, "invalid_request", "학습 요청을 확인해 주세요.") from None


def create_router(repository, catalog: RetrievalCatalog, plans: Plans) -> APIRouter:
    router = APIRouter(prefix="/prediction", tags=["Prediction"])
    scheme = HTTPBearer(auto_error=False)

    def authenticate(request: Request, bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(scheme)]):
        if bearer is None or len(bearer.credentials) > 256:
            raise error(401, "unauthenticated", "다시 로그인해 주세요.")
        with observe_database(request, "auth"):
            try:
                return request.app.state.resolve_prediction_identity(bearer.credentials)
            except HTTPException as exc:
                if exc.status_code == 401:
                    raise error(401, "unauthenticated", "다시 로그인해 주세요.") from None
                raise

    def with_profile(account: Annotated[tuple, Depends(authenticate)]):
        if account[1] is None:
            raise error(409, "onboarding_required", "읽기 취향 설정을 먼저 완료해 주세요.")
        return account

    def enrolled(request: Request, account: Annotated[tuple, Depends(with_profile)]):
        user_id, profile = account
        current = call(request, repository.get_settings, user_id)
        if not current.get("prior_locked", current["level"] is not None):
            # First registration pins the prior; concurrent first reads are safe
            # even if the account edits their profile between the two requests.
            try:
                with observe_database(request, "registration"):
                    repository.register_user(user_id, onboarding_level=profile["level"])
            except (ValueError, EventConflictError):
                latest = call(request, repository.get_settings, user_id)
                if not latest.get("prior_locked", latest["level"] is not None):
                    raise error(409, "onboarding_conflict", "읽기 취향 설정을 확인해 주세요.") from None
        return user_id, profile

    @router.get("/settings", response_model=Settings)
    def get_settings(request: Request, account: Annotated[tuple, Depends(with_profile)]):
        current = call(request, repository.get_settings, account[0])
        return {"questions_per_passage": current["question_count"], "revision": str(current["revision"])}

    @router.patch("/settings", response_model=Settings)
    def set_settings(body: SettingsUpdate, request: Request, account: Annotated[tuple, Depends(with_profile)]):
        revision = None
        user_id = account[0]
        if body.expected_revision is not None:
            revision = int(body.expected_revision) + 1
            current = call(request, repository.get_settings, user_id)["revision"]
            if revision > current + 1:
                raise error(409, "settings_changed", "문항 수 설정을 다시 불러와 주세요.")
        call(request, repository.set_question_count, user_id, body.questions_per_passage,
             revision=revision, settings=True)
        stored = call(request, repository.get_settings, user_id)
        if revision is not None and revision != stored["revision"]:
            raise error(409, "settings_changed", "문항 수 설정을 다시 불러와 주세요.")
        return {"questions_per_passage": stored["question_count"], "revision": str(stored["revision"])}

    @router.get("/next", response_model=NextResponse)
    def next_quiz(request: Request, account: Annotated[tuple, Depends(enrolled)]):
        user_id, profile = account
        tiers = call(request, catalog.candidate_tiers, profile["categories"])
        request.state.prediction_candidate_count = sum(map(len, tiers))
        result = None
        for candidates in tiers:
            if candidates:
                result = call(request, repository.recommend, user_id, candidate_passage_ids=candidates)
                if result["quiz"] is not None:
                    break
        if result is None:
            result = call(request, repository.recommend, user_id, candidate_passage_ids=[])
        quiz = result["quiz"]
        request.state.prediction_exhausted = quiz is None
        unavailable_reason = None
        if quiz is None:
            unavailable_reason = "already_seen" if any(tiers) else "catalog_empty"
        return {"through_sequence": result["through_sequence"], "unavailable_reason": unavailable_reason,
                "quiz": None if quiz is None else {**quiz, "plan_token": plans.issue(user_id, quiz)}}

    @router.post("/exposures", response_model=ExposureResponse)
    def confirm(body: ConfirmRequest, request: Request, account: Annotated[tuple, Depends(with_profile)]):
        try:
            plan = plans.read(body.plan_token, account[0])
        except ValueError:
            raise error(409, "invalid_plan", "추천을 확인할 수 없어요. 다시 추천을 받아 주세요.") from None
        return call(
            request, repository.confirm_exposure, account[0], plan=True,
            exposure_id=plan.exposure_id, passage_id=plan.passage_id,
            quiz_version=plan.quiz_version, expected_item_ids=tuple(plan.item_ids),
            allow_create=plan.expires_at > time.time(),
            plan_expires_at=datetime.fromtimestamp(plan.expires_at, UTC),
            require_no_active=True,
        )

    @router.get("/exposures/current", response_model=ExposureResponse | None)
    def current(request: Request, account: Annotated[tuple, Depends(with_profile)]):
        return call(request, repository.latest_exposure, account[0])

    @router.get("/exposures/{exposure_id}", response_model=ExposureResponse)
    def exposure(exposure_id: PathId, request: Request, account: Annotated[tuple, Depends(with_profile)]):
        return call(request, repository.get_exposure, account[0], exposure_id)

    @router.post("/submissions", response_model=Receipt)
    def submit(body: SubmissionRequest, request: Request, account: Annotated[tuple, Depends(with_profile)]):
        result = call(request, repository.submit_answer, account[0], **body.model_dump())
        request.state.prediction_retry_answer = result["is_retry"]
        return result

    @router.post("/exposures/{exposure_id}/complete", response_model=Completion)
    def complete(exposure_id: PathId, request: Request, account: Annotated[tuple, Depends(with_profile)]):
        return call(request, repository.complete_learning, account[0], exposure_id=exposure_id)

    @router.post("/exposures/{exposure_id}/abandon", response_model=Abandonment)
    def abandon(exposure_id: PathId, request: Request, account: Annotated[tuple, Depends(with_profile)]):
        return call(request, repository.abandon_learning, account[0], exposure_id=exposure_id)

    @router.get("/exposures/{exposure_id}/explanations", response_model=Explanations)
    def explanations(exposure_id: PathId, request: Request, account: Annotated[tuple, Depends(with_profile)]):
        result = call(request, repository.get_explanations, account[0], exposure_id)
        # Older snapshot exports preserved grading keys but omitted explanation text.
        if any(not {"evidence", "explanation", "distractors"} <= item.keys() for item in result["questions"]):
            raise error(404, "explanation_unavailable", "이 발행본에는 저장된 해설이 없어요.")
        return {"items": result["questions"]}

    @router.get("/analytics", response_model=Analytics)
    def analytics(
        request: Request,
        account: Annotated[tuple, Depends(with_profile)],
        as_of: Annotated[str | None, Query(max_length=48)] = None,
        timezone: Annotated[str, Query(min_length=1, max_length=64)] = "Asia/Seoul",
    ):
        report = call(
            request, repository.analyze, account[0],
            as_of=as_of, timezone_name=timezone, include_theta_history=False,
        )
        skills = {}
        for skill, entry in report["skills"].items():
            change = entry["theta_change"]
            trend = None
            if change is not None and entry["has_sufficient_history"]:
                trend = "up" if change > 0 else "down" if change < 0 else "steady"
            skills[skill] = {**entry, "trend": trend}
        return {**report, "skills": skills, "daily_goal": account[1]["daily_questions"]}

    return router
