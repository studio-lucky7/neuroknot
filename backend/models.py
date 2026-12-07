"""DB 테이블 정의. 팀 공통 기반입니다.

Alembic 이 이 파일을 읽어 마이그레이션을 자동으로 만듭니다.
테이블을 추가하려면 여기에 클래스를 더하고
  backend/.venv/bin/alembic revision --autogenerate -m "설명"
을 돌리면 됩니다.

지문 7필드는 gen/neuroknot_gen/schemas.py 의 Passage 와 같은 모양입니다.
카테고리 9개 id 는 frontend/src/constants/categories.ts 가 원본입니다.
"""

from datetime import datetime
from uuid import UUID

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    """모든 테이블의 공통 조상. env.py 가 이걸 보고 설계도를 읽습니다."""


class Passage(Base):
    """읽기 훈련에 쓰는 지문 한 편."""

    __tablename__ = "passages"
    __table_args__ = (
        # difficulty 는 슬라이스 2 가 채우는 칸입니다.
        # 남이 쓰는 칸이므로 DB 가 범위를 지킵니다. 1~5 가 아니면 저장이 거부됩니다.
        CheckConstraint(
            "difficulty IS NULL OR difficulty BETWEEN 1 AND 5",
            name="ck_passages_difficulty",
        ),
    )


    # 수집기가 만든 ID 를 그대로 씁니다. 예: kr-148954812 (588편 실측 최대 12자)
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    # 9개 중 하나. 추천이 가장 먼저 거르는 조건이라 색인을 둡니다.
    category: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    license: Mapped[str] = mapped_column(String(16), nullable=False)
    # 수집한 본문 그대로 보관합니다. 고치지 않습니다.
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # 지문 자체의 체감 난이도 1~5. gen 의 QuizSet.difficulty_hint 와 같은 값입니다.
    # 쓰는 쪽은 슬라이스 2 입니다. 추천은 읽기만 합니다.
    difficulty: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    chunks: Mapped[list["PassageChunk"]] = relationship(
        back_populates="passage", cascade="all, delete-orphan"
    )


class PassageChunk(Base):
    """지문을 350자 목표로 자른 조각. 벡터 검색의 단위입니다."""

    __tablename__ = "passage_chunks"
    __table_args__ = (
        UniqueConstraint("passage_id", "seq", name="uq_passage_chunks_passage_seq"),
        # 코사인 거리(<=>)로 가까운 조각을 찾는 색인입니다.
        Index(
            "ix_passage_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    # 지문 ID + 순번. 예: kr-148954812-0 (2,532조각 실측 최대 14자)
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    passage_id: Mapped[str] = mapped_column(
        ForeignKey("passages.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # KURE-v1 이 내놓는 차원 수입니다. 모델을 바꾸면 2,532조각을 다시 만들어야 합니다.
    embedding: Mapped[list[float] | None] = mapped_column(Vector(1024))

    passage: Mapped[Passage] = relationship(back_populates="chunks")

# ─────────────────────────────────────────────────────────────────────
# 계정·옷장 테이블 8개.
# auth_service/main.py 가 CREATE TABLE IF NOT EXISTS 로 직접 만들던 것을
# 여기로 옮겼다. 그래야 Alembic 이 전체 스키마를 알고,
# autogenerate 가 이 테이블들을 "모르는 것"으로 보고 지우려 하지 않는다.
#
# 원래 정의를 그대로 옮긴다. 외래키는 원본에 없었으므로 추가하지 않는다.
# (구조만 옮기는 작업이라 동작을 바꾸지 않는다. 외래키는 별도로 다룬다.)
# ─────────────────────────────────────────────────────────────────────


class User(Base):
    """계정 하나."""

    __tablename__ = "users"

    __table_args__ = (UniqueConstraint("prediction_subject", name="uq_users_prediction_subject"),)
    email: Mapped[str] = mapped_column(Text, primary_key=True)
    prediction_subject: Mapped[UUID] = mapped_column(Uuid, nullable=False, server_default=text("gen_random_uuid()"))
    password: Mapped[str] = mapped_column(Text, nullable=False)
    coins: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("300"))
    outfit: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'classic'")
    )


class AuthSession(Base):
    """로그인 토큰. expires 는 time.time() 값이다."""

    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    # SQLite 의 REAL 은 8바이트지만 PostgreSQL 의 REAL 은 4바이트다.
    # 4바이트로는 time.time() 열 자리를 못 담아 100초 넘게 어긋난다. Double 로 둔다.
    expires: Mapped[float] = mapped_column(Double, nullable=False)


class PasswordReset(Base):
    """비밀번호 재설정 토큰."""

    __tablename__ = "resets"

    token: Mapped[str] = mapped_column(Text, primary_key=True)
    email: Mapped[str] = mapped_column(Text, nullable=False)
    expires: Mapped[float] = mapped_column(Double, nullable=False)


class Owned(Base):
    """가진 옷."""

    __tablename__ = "owned"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    item: Mapped[str] = mapped_column(Text, primary_key=True)


class Reward(Base):
    """날마다 받는 보상을 이미 받았는지."""

    __tablename__ = "rewards"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[str] = mapped_column(Text, primary_key=True)


class Equipped(Base):
    """부위별로 입고 있는 옷. category 는 wig/glasses/scarf/top."""

    __tablename__ = "equipped"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    category: Mapped[str] = mapped_column(Text, primary_key=True)
    item: Mapped[str] = mapped_column(Text, nullable=False)


class Preference(Base):
    """온보딩에서 고른 것. payload 는 JSON 문자열이다.

    관심사 최대 3개와 수준(level)이 여기 들어 있다. 추천이 읽는다.
    """

    __tablename__ = "preferences"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    payload: Mapped[str | None] = mapped_column(Text)
    study_done_on: Mapped[str | None] = mapped_column(Text)


class StudyDay(Base):
    """공부한 날. YYYY-MM-DD 문자열."""

    __tablename__ = "study_days"

    email: Mapped[str] = mapped_column(Text, primary_key=True)
    day: Mapped[str] = mapped_column(Text, primary_key=True)
