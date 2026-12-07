import math
import os
import sys
from contextlib import contextmanager
from pathlib import Path

import psycopg
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from rec_service.main import create_app

# 본 DB(neuroknot)를 쓰면 지문 588편이 TRUNCATE 로 날아간다. 반드시 테스트 전용 DB 를 쓴다.
TEST_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql://neuroknot:neuroknot_dev@localhost:5433/neuroknot_test",
)

TABLES = "passages, passage_chunks, preferences"
DIM = 1024  # KURE-v1 차원. models.py 의 Vector(1024) 와 같아야 한다.


def vec(sim):
    """첫 축과의 코사인 유사도가 정확히 sim 인 단위벡터.

    [sim, sqrt(1-sim^2), 0, 0, ...] 이다. 길이가 1 이므로
    1 - (a <=> b) 가 그대로 코사인 유사도가 된다.
    실제 임베딩을 쓰면 '이 숫자가 맞는지' 를 사람이 판단할 수 없어서
    정답을 미리 정해 둔 벡터로 검사한다.
    """
    v = [0.0] * DIM
    v[0] = sim
    v[1] = math.sqrt(max(0.0, 1 - sim * sim))
    return "[" + ",".join(f"{x:.9f}" for x in v) + "]"


# (지문ID, 제목, 카테고리, 조각들의 기준 유사도)
# p3 은 조각이 3개다. 중복 제거가 안 되면 결과에 p3 이 세 번 나온다.
# p5 는 fash_style 유일본이다. 관심사가 바닥났을 때 채워지는지 본다.
SEED = [
    ("p1", "기준 지문", "soc_politic", [1.0]),
    ("p2", "매우 비슷", "soc_politic", [0.9]),
    ("p3", "조각 여럿", "econ_mgmt", [0.8, 0.5, 0.2]),
    ("p4", "조금 비슷", "comp_tech", [0.3]),
    ("p5", "패션 유일", "fash_style", [0.1]),
]


@contextmanager
def raw():
    with psycopg.connect(TEST_URL) as conn:
        with conn.cursor() as cur:
            yield cur


@pytest.fixture
def client():
    with psycopg.connect(TEST_URL, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {TABLES}")
    with raw() as c:
        for pid, title, cat, sims in SEED:
            c.execute(
                """INSERT INTO passages(id,title,category,source,source_url,license,body)
                   VALUES(%s,%s,%s,'테스트','https://example.test','KOGL-1',%s)""",
                (pid, title, cat, f"{title} 본문입니다. " * 20),
            )
            for i, s in enumerate(sims):
                c.execute(
                    """INSERT INTO passage_chunks(id,passage_id,seq,body,embedding)
                       VALUES(%s,%s,%s,%s,%s::vector)""",
                    (f"{pid}-{i}", pid, i, f"{title} 조각 {i}", vec(s)),
                )
    return TestClient(create_app(TEST_URL))


def like(client, cats, email="reader@example.test"):
    """온보딩에서 관심사를 고른 상태로 만든다."""
    import json
    with raw() as c:
        c.execute(
            "INSERT INTO preferences(email,payload) VALUES(%s,%s)",
            (email, json.dumps({"categories": cats, "level": "cruising"})),
        )
    return email


def test_health_counts_what_was_seeded(client):
    body = client.get("/rec/health").json()
    assert body == {"passages": 5, "chunks": 7, "missing_vectors": 0}


def test_next_includes_body(client):
    item = client.get("/rec/next").json()[0]
    assert len(item["body"]) > 0
    assert item["difficulty"] is None  # 수민이 채우기 전이다


def test_next_respects_limit(client):
    assert len(client.get("/rec/next?limit=3").json()) == 3


def test_next_excludes_what_was_read(client):
    read = "p1,p2,p3"
    got = {x["id"] for x in client.get(f"/rec/next?limit=5&exclude={read}").json()}
    assert got == {"p4", "p5"}


def test_next_stays_inside_interests_when_there_is_enough(client):
    email = like(client, ["soc_politic"])
    got = client.get(f"/rec/next?limit=2&email={email}").json()
    assert {x["id"] for x in got} == {"p1", "p2"}


def test_next_falls_back_when_interest_runs_dry(client):
    """패션은 1편뿐이다. 3편을 달라고 하면 나머지는 전체에서 채워야 한다.

    폴백이 없으면 패션을 고른 사용자는 둘째 날 추천이 비어 버린다.
    """
    email = like(client, ["fash_style"])
    got = client.get(f"/rec/next?limit=3&email={email}").json()
    assert len(got) == 3
    assert len({x["id"] for x in got}) == 3  # 같은 지문을 두 번 주지 않는다
    assert "p5" in {x["id"] for x in got}  # 관심사 것이 먼저 들어간다


def test_similar_returns_each_passage_once(client):
    """p3 은 조각이 3개다. DISTINCT ON 이 빠지면 여기서 세 번 나온다."""
    got = client.get("/rec/similar?passage_id=p1&limit=5").json()
    ids = [x["id"] for x in got]
    assert len(ids) == len(set(ids))
    assert ids == ["p2", "p3", "p4", "p5"]  # 유사도 내림차순


def test_similar_uses_the_closest_chunk(client):
    """p3 의 조각은 0.8 / 0.5 / 0.2 다. 가장 가까운 0.8 이 그 지문의 점수다."""
    got = client.get("/rec/similar?passage_id=p1&limit=5").json()
    score = {x["id"]: x["similarity"] for x in got}
    assert score["p2"] == pytest.approx(0.9, abs=2e-3)
    assert score["p3"] == pytest.approx(0.8, abs=2e-3)
    assert score["p4"] == pytest.approx(0.3, abs=2e-3)


def test_similar_never_returns_itself(client):
    got = client.get("/rec/similar?passage_id=p1&limit=5").json()
    assert "p1" not in {x["id"] for x in got}


def test_similar_can_stay_inside_interests(client):
    email = like(client, ["econ_mgmt"])
    got = client.get(
        f"/rec/similar?passage_id=p1&limit=5&email={email}&same_interest=true"
    ).json()
    assert {x["id"] for x in got} == {"p3"}


def test_similar_404_for_unknown_passage(client):
    assert client.get("/rec/similar?passage_id=없는지문").status_code == 404

def test_category_ids_match_auth_service():
    """카테고리 id 는 계정 API·프론트와 글자까지 같아야 한다.

    하나라도 다르면 그 카테고리를 고른 사용자의 관심사가 조용히 버려진다.
    예외도 경고도 안 나므로 사람이 알아챌 방법이 없다.
    실제로 hum_phil / human_phil 로 어긋난 적이 있다.
    """
    import re
    from rec_service.main import CATEGORIES
    src = (Path(__file__).resolve().parents[1] / "auth_service" / "main.py").read_text()
    allowed = re.search(r"allowed=\{([^}]+)\}", src).group(1)
    assert CATEGORIES == set(re.findall(r"'([a-z_]+)'", allowed))