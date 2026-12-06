"""지문을 검색 단위(조각)로 나눈다.

지문 하나를 벡터 하나로 만들면 1,200자가 점 하나가 되어 여러 주제가 뭉개진다.
조각으로 나누면 "이 사람이 약한 그 대목과 비슷한 곳"을 찾을 수 있다.

조각 크기는 588편을 실측해 정했다.
  - 문단 중앙값이 83자다. 정책브리핑은 보도자료 문체라 한 문단이 한두 문장이다.
    그래서 문단 하나 = 조각 하나로 하면 "무엇에 관한 대목인지"가 담기지 않는다.
  - 목표 350자로 묶으면 조각 2,532개(지문당 4.3개), 150자 미만이 1.0%다.
    250자는 14.7%가 150자 미만이 되고, 450자는 지문당 3.2개로 구분력이 떨어진다.

문단 경계는 절대 쪼개지 않는다. 문장 중간에서 끊기면 의미가 깨지고,
읽기 화면에서 사람에게 보여 줄 수도 없다.
"""

from pydantic import BaseModel, Field

from .criteria import paragraphs

TARGET_CHARS = 350
MIN_LAST_CHARS = 140


class Chunk(BaseModel):
    """지문 조각 하나. 나중에 passage_chunks 테이블의 행이 된다."""

    id: str = Field(description="지문 ID + 순번. 예: kr-148954840-2")
    passage_id: str = Field(description="어느 지문의 조각인가")
    seq: int = Field(ge=0, description="지문 안에서 몇 번째 조각인가 (0부터)")
    body: str = Field(description="조각 본문. 문단 구분은 빈 줄(\\n\\n)")


def split_body(
    body: str, target: int = TARGET_CHARS, min_last: int = MIN_LAST_CHARS
) -> list[str]:
    """본문을 조각 본문 목록으로 나눈다. 문단을 순서대로 담다가 목표를 넘으면 끊는다."""
    groups: list[list[str]] = []
    cur: list[str] = []

    for para in paragraphs(body):
        if cur and len("\n\n".join(cur + [para])) > target:
            groups.append(cur)
            cur = [para]
        else:
            cur.append(para)
    if cur:
        groups.append(cur)

    # 마지막 조각이 너무 짧으면 앞 조각에 붙인다. 혼자서는 의미가 담기지 않는다.
    if len(groups) > 1 and len("\n\n".join(groups[-1])) < min_last:
        groups[-2] += groups[-1]
        groups.pop()

    return ["\n\n".join(g) for g in groups]


def chunk_passage(passage_id: str, body: str) -> list[Chunk]:
    """지문 하나를 조각 목록으로."""
    return [
        Chunk(id=f"{passage_id}-{i}", passage_id=passage_id, seq=i, body=text)
        for i, text in enumerate(split_body(body))
    ]