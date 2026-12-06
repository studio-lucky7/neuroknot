#!/usr/bin/env python
"""후보 임베딩 모델을 받아서 라이선스·차원·기본 동작을 확인한다.

  python scripts/check_models.py

pgvector 컬럼 차원은 한 번 정하면 되돌리기 어렵다(바꾸면 전체 재색인).
그래서 기억이나 남의 글이 아니라 **실제 출력 벡터의 길이**를 찍어 보고 정한다.
라이선스도 모델 카드에서 직접 읽는다. 지문 라이선스를 기계로 검사한 것과 같은 이유다.

처음 돌리면 모델을 받으므로 모델당 몇 분 걸린다(2~3GB).
받는 위치는 .env 의 HF_HOME 이 정한다. 내장 디스크 여유가 작아 T7 으로 돌려 둔다.
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

# HF_HOME 을 먼저 읽어야 모델을 받는 위치가 정해진다. 그래서 import 순서가 중요하다.
load_dotenv(ROOT / ".env", override=True)

from huggingface_hub import model_info  # noqa: E402
from sentence_transformers import SentenceTransformer  # noqa: E402

CANDIDATES = [
    "BAAI/bge-m3",
    "nlpai-lab/KURE-v1",
    "intfloat/multilingual-e5-large",
]


def pick_probe() -> tuple[list[str], list[str]]:
    """검사용 조각 3개. 같은 지문에서 2개, 카테고리가 다른 지문에서 1개."""
    chunks = [json.loads(line) for line in (ROOT / "chunks.jsonl").open(encoding="utf-8")]

    meta = {}
    for path in (ROOT / "passages").glob("*.json"):
        d = json.loads(path.read_text(encoding="utf-8"))
        meta[d["id"]] = (d["category"], d["title"])

    first = chunks[0]
    same = next(c for c in chunks[1:] if c["passage_id"] == first["passage_id"])
    other = next(
        c for c in chunks if meta[c["passage_id"]][0] != meta[first["passage_id"]][0]
    )

    picked = [first, same, other]
    labels = [f"{meta[c['passage_id']][0]:12} {meta[c['passage_id']][1][:30]}" for c in picked]
    return [c["body"] for c in picked], labels


def main() -> int:
    bodies, labels = pick_probe()
    print("[검사용 조각]")
    for i, label in enumerate(labels):
        print(f"  {i}: {label}")
    print("  0번과 1번은 같은 지문, 2번은 카테고리가 다른 지문입니다.")
    print("  제대로 동작하면 sim(0,1) 이 sim(0,2) 보다 큽니다.\n")

    for name in CANDIDATES:
        print(f"── {name} ──")

        try:
            card = model_info(name).cardData or {}
            license_id = card.get("license", "(표기 없음)")
        except Exception as exc:
            license_id = f"(조회 실패: {type(exc).__name__})"
        print(f"   라이선스    {license_id}")

        model = SentenceTransformer(name)
        vecs = model.encode(bodies, normalize_embeddings=True)

        same = float(vecs[0] @ vecs[1])
        diff = float(vecs[0] @ vecs[2])
        print(f"   차원        {vecs.shape[1]}")
        print(f"   최대 토큰   {model.max_seq_length}")
        print(f"   sim(0,1) {same:.3f} / sim(0,2) {diff:.3f}   → {'OK' if same > diff else '이상함'}\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())