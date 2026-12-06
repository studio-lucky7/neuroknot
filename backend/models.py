"""DB 테이블 정의. 팀 공통 기반입니다.

Alembic 이 이 파일을 읽어 마이그레이션을 자동으로 만듭니다.
테이블을 추가하려면 여기에 클래스를 더하고
  backend/.venv/bin/alembic revision --autogenerate -m "설명"
을 돌리면 됩니다.

지문 7필드는 gen/neuroknot_gen/schemas.py 의 Passage 와 같은 모양입니다.
카테고리 9개 id 는 frontend/src/constants/categories.ts 가 원본입니다.
"""

from datetime import datetime

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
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