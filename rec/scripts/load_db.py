"""588편과 2,532조각, KURE 벡터를 PostgreSQL 에 넣는다.

여러 번 돌려도 된다. 같은 id 면 덮어쓴다(UPSERT).

넣기 전에 세 가지를 대조한다. 하나라도 어긋나면 아무것도 넣지 않는다.
  ① 조각을 이어 붙인 것 == 지문 본문
  ② 벡터 행 수 == 조각 수, 차원 == 1024
  ③ 벡터 길이 == 1 (정규화 확인)

②가 어긋나면 벡터가 엉뚱한 조각에 붙는다. 에러가 나지 않고 추천만 조용히 틀린다.
그래서 사람이 눈치채기 가장 어려운 사고다. 반드시 먼저 센다.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import numpy as np
import psycopg
from dotenv import load_dotenv
from pgvector.psycopg import register_vector

ROOT = Path(__file__).resolve().parents[1]   # rec/
REPO = ROOT.parent                            # 레포 루트
MODEL_SLUG = "nlpai-lab__KURE-v1"
EXPECTED_DIM = 1024


def load_passages() -> dict[str, dict]:
    """지문 588편. id 로 찾을 수 있게 담는다."""
    out: dict[str, dict] = {}
    for path in sorted((ROOT / "passages").glob("*.json")):
        p = json.loads(path.read_text(encoding="utf-8"))
        out[p["id"]] = p
    return out


def load_chunks() -> list[dict]:
    """조각 2,532개.

    scripts/eval_models.py 가 이 파일을 **이 순서로** 읽어 벡터를 만들었다.
    순서를 바꾸면 벡터가 다른 조각에 붙는다. 정렬하지 않는다.
    """
    with (ROOT / "chunks.jsonl").open(encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def check(passages: dict[str, dict], chunks: list[dict], vecs: np.ndarray) -> list[str]:
    """어긋난 것들. 빈 목록이면 넣어도 된다."""
    problems: list[str] = []

    # ② 개수와 차원
    if len(chunks) != vecs.shape[0]:
        problems.append(f"조각은 {len(chunks)}개인데 벡터는 {vecs.shape[0]}개입니다.")
    if vecs.shape[1] != EXPECTED_DIM:
        problems.append(f"벡터 차원이 {vecs.shape[1]}입니다. 테이블은 {EXPECTED_DIM}입니다.")

    # ③ 정규화. 1 이 아니면 코사인 유사도를 내적으로 계산할 수 없다.
    norms = np.linalg.norm(vecs, axis=1)
    if not np.allclose(norms, 1.0, atol=1e-3):
        problems.append(f"정규화되지 않았습니다. 길이 {norms.min():.4f}~{norms.max():.4f}")

    # ① 조각을 이어 붙인 것이 본문과 같은가
    by_pid: dict[str, list[tuple[int, str]]] = {}
    for c in chunks:
        by_pid.setdefault(c["passage_id"], []).append((c["seq"], c["body"]))

    orphans = sorted(set(by_pid) - set(passages))
    if orphans:
        problems.append(f"지문이 없는 조각이 {len(orphans)}편분 있습니다. 예: {orphans[:3]}")

    mismatch = [
        pid
        for pid, parts in by_pid.items()
        if pid in passages
        and "\n\n".join(b for _, b in sorted(parts)) != passages[pid]["body"]
    ]
    if mismatch:
        problems.append(
            f"조각을 이어 붙인 것과 본문이 다른 지문이 {len(mismatch)}편입니다. 예: {mismatch[:3]}"
        )

    no_chunk = sorted(set(passages) - set(by_pid))
    if no_chunk:
        problems.append(f"조각이 없는 지문이 {len(no_chunk)}편입니다. 예: {no_chunk[:3]}")

    return problems


def main() -> int:
    load_dotenv(REPO / "backend" / ".env")
    url = os.environ["DATABASE_URL"]

    passages = load_passages()
    chunks = load_chunks()
    vecs = np.load(ROOT / "embeddings" / f"{MODEL_SLUG}-q.npy")
    print(f"지문 {len(passages)}편 · 조각 {len(chunks)}개 · 벡터 {vecs.shape} {vecs.dtype}")

    problems = check(passages, chunks, vecs)
    if problems:
        print("\n대조에서 어긋난 것이 있어 아무것도 넣지 않았습니다.")
        for p in problems:
            print("  -", p)
        return 1
    print("대조 통과 (본문 일치 · 개수 일치 · 정규화 확인)\n")

    with psycopg.connect(url) as conn:
        register_vector(conn)
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO passages
                    (id, title, category, source, source_url, license, body)
                VALUES
                    (%(id)s, %(title)s, %(category)s, %(source)s, %(source_url)s,
                     %(license)s, %(body)s)
                ON CONFLICT (id) DO UPDATE SET
                    title      = EXCLUDED.title,
                    category   = EXCLUDED.category,
                    source     = EXCLUDED.source,
                    source_url = EXCLUDED.source_url,
                    license    = EXCLUDED.license,
                    body       = EXCLUDED.body
                """,
                list(passages.values()),
            )
            print(f"passages        {len(passages):>5}편")

            rows = [
                {
                    "id": c["id"],
                    "passage_id": c["passage_id"],
                    "seq": c["seq"],
                    "body": c["body"],
                    "embedding": vecs[i],
                }
                for i, c in enumerate(chunks)
            ]
            cur.executemany(
                """
                INSERT INTO passage_chunks (id, passage_id, seq, body, embedding)
                VALUES (%(id)s, %(passage_id)s, %(seq)s, %(body)s, %(embedding)s)
                ON CONFLICT (id) DO UPDATE SET
                    passage_id = EXCLUDED.passage_id,
                    seq        = EXCLUDED.seq,
                    body       = EXCLUDED.body,
                    embedding  = EXCLUDED.embedding
                """,
                rows,
            )
            print(f"passage_chunks  {len(rows):>5}개")

    print("\n넣었습니다.")
    return 0


if __name__ == "__main__":
    sys.exit(main())