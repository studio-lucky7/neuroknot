"""지문 추천 API. backend 에서 실행: uvicorn rec_service.main:app

슬라이스 1(추천)이 관리합니다.

이 서비스는 임베딩 모델을 올리지 않습니다.
/rec/similar 는 이미 DB 에 들어 있는 벡터끼리 비교하므로 KURE-v1(1.2GB)이
필요 없습니다. 사용자가 입력한 문장으로 검색하는 기능이 생기면 그때 모델이
필요해지고, 그 전까지는 메모리 1.2GB 와 첫 요청 지연이 없습니다.
"""
from contextlib import contextmanager
import json
import os
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from psycopg.rows import dict_row
from pydantic import BaseModel
from .interests import CATEGORIES as CATEGORIES, interest_categories

# The standalone Uvicorn entry point also works from the backend directory.
if __package__ == "rec_service":
    from http_errors import install_error_handlers
else:
    from ..http_errors import install_error_handlers

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

# 온보딩에서 고를 수 있는 9개. preferences.payload 에 들어온 값을 이 집합으로
# 한 번 걸러서, 사용자가 보낸 문자열이 SQL 로 그대로 흘러가지 않게 합니다.

# 조각 몇 개를 훑어서 지문 단위로 줄일지. 지문당 조각이 평균 4.3개(최대 8개)라
# 비슷한 지문의 조각이 여러 개 몰려도 요청한 편수를 채울 수 있게 넉넉히 둡니다.
# 실측: 60조각 -> 38편.
POOL_FACTOR = 12

# 지문 컬럼 중 목록에 내보낼 것. body 는 길어서 /rec/next 에서만 보냅니다.
BRIEF = "p.id, p.title, p.category, p.difficulty, p.source, p.source_url, p.license"


class Brief(BaseModel):
    """추천 목록 한 줄. 본문은 없습니다."""
    id: str
    title: str
    category: str
    difficulty: int | None = None
    source: str
    source_url: str
    license: str
    similarity: float | None = None


class Passage(Brief):
    """읽을 지문 한 편. 본문이 들어 있습니다."""
    body: str


def create_app(db_url=None):
    url = db_url or os.environ["DATABASE_URL"]

    @contextmanager
    def db():
        # auth_service 와 같은 방식입니다. 커서를 내주고, with 블록이 끝나면
        # 커밋하고, 예외가 나면 되돌린 뒤 연결을 닫습니다.
        with psycopg.connect(url, row_factory=dict_row) as conn:
            with conn.cursor() as cur:
                yield cur

    api = FastAPI(title="NeuroKnot 추천 API")
    install_error_handlers(api)
    api.add_middleware(
        CORSMiddleware,
        allow_origins=os.getenv(
            "REC_ORIGINS", "http://localhost:8081,http://localhost:19006"
        ).split(","),
        allow_methods=["GET"],
        allow_headers=["Authorization", "Content-Type"],
    )

    def interests(c, email):
        """온보딩에서 고른 관심 카테고리. 없으면 None(= 전체에서 추천)."""
        if not email:
            return None
        row = c.execute(
            "SELECT payload FROM preferences WHERE email=%s", (email,)
        ).fetchone()
        if not row or not row["payload"]:
            return None
        picked = json.loads(row["payload"]).get("categories") or []
        valid = interest_categories(picked)
        return valid or None

    @api.get("/rec/next", response_model=list[Passage])
    def next_passages(
        email: str | None = None,
        limit: int = Query(1, ge=1, le=20),
        exclude: str = Query("", description="이미 읽은 지문 ID. 쉼표로 구분"),
    ):
        """다음에 읽을 지문. 관심 카테고리에서 고르고, 모자라면 전체에서 채웁니다."""
        skip = [x.strip() for x in exclude.split(",") if x.strip()]

        def pick(cats, avoid, want):
            if want <= 0:
                return []
            return c.execute(
                f"""SELECT {BRIEF}, p.body FROM passages p
                    WHERE (%(cats)s::text[] IS NULL OR p.category = ANY(%(cats)s))
                      AND (cardinality(%(avoid)s::text[]) = 0
                           OR p.id <> ALL(%(avoid)s))
                    ORDER BY random() LIMIT %(want)s""",
                {"cats": cats, "avoid": avoid, "want": want},
            ).fetchall()

        with db() as c:
            cats = interests(c, email)
            rows = pick(cats, skip, limit)
            # 관심사에 지문이 바닥났으면(패션 1편, 문학 2편) 전체에서 채웁니다.
            if len(rows) < limit and cats:
                rows += pick(None, skip + [r["id"] for r in rows], limit - len(rows))
        if not rows:
            raise HTTPException(404, "추천할 지문이 없습니다")
        return rows

    @api.get("/rec/similar", response_model=list[Brief])
    def similar(
        passage_id: str,
        email: str | None = None,
        limit: int = Query(5, ge=1, le=20),
        same_interest: bool = Query(False, description="관심 카테고리 안에서만 찾기"),
    ):
        """방금 읽은 지문과 의미가 비슷한 지문들."""
        with db() as c:
            # 기준 벡터를 먼저 꺼냅니다. 텍스트로 받아 ::vector 로 돌려보내므로
            # pgvector 파이썬 패키지도, numpy 도 필요 없습니다.
            seed = c.execute(
                """SELECT embedding::text AS v FROM passage_chunks
                   WHERE passage_id=%s AND embedding IS NOT NULL
                   ORDER BY seq LIMIT 1""",
                (passage_id,),
            ).fetchone()
            if not seed:
                raise HTTPException(404, "벡터가 없는 지문입니다")

            cats = interests(c, email) if same_interest else None
            # 조각 단위로 가까운 것을 POOL 개 모은 뒤 지문 단위로 줄입니다.
            # DISTINCT ON 이 없으면 같은 지문이 조각 수만큼 중복으로 나옵니다.
            #
            # 지금은 계획 수립기가 조각이 2,532개뿐이라 판단해 HNSW 색인을
            # 건너뛰고 전부 훑습니다(약 14ms). 지문이 수천 편으로 늘면 알아서
            # 색인을 타므로 쿼리를 고칠 필요는 없습니다.
            rows = c.execute(
                f"""WITH near AS (
                        SELECT c.passage_id, c.embedding <=> %(v)s::vector AS dist
                        FROM passage_chunks c WHERE c.embedding IS NOT NULL
                        ORDER BY c.embedding <=> %(v)s::vector
                        LIMIT %(pool)s
                    ), best AS (
                        SELECT DISTINCT ON (passage_id) passage_id, dist
                        FROM near ORDER BY passage_id, dist
                    )
                    SELECT {BRIEF}, 1 - b.dist AS similarity
                    FROM best b JOIN passages p ON p.id = b.passage_id
                    WHERE p.id <> %(self)s
                      AND (%(cats)s::text[] IS NULL OR p.category = ANY(%(cats)s))
                    ORDER BY b.dist LIMIT %(limit)s""",
                {
                    "v": seed["v"],
                    "pool": limit * POOL_FACTOR,
                    "self": passage_id,
                    "cats": cats,
                    "limit": limit,
                },
            ).fetchall()
        return rows

    @api.get("/rec/health")
    def health():
        """지문과 벡터가 제대로 적재되어 있는지."""
        with db() as c:
            return c.execute(
                """SELECT (SELECT count(*) FROM passages) AS passages,
                          (SELECT count(*) FROM passage_chunks) AS chunks,
                          (SELECT count(*) FROM passage_chunks
                           WHERE embedding IS NULL) AS missing_vectors"""
            ).fetchone()

    return api


app = create_app()
