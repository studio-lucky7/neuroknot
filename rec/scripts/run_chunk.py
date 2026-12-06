#!/usr/bin/env python
"""passages/ 의 지문을 조각으로 나눠 chunks.jsonl 에 저장한다. (3단계: 청킹)

  python scripts/run_chunk.py

모델을 부르지 않으므로 몇 초면 끝나고, 같은 입력이면 항상 같은 결과가 나온다.
지문별 파일로 쪼개지 않고 한 파일에 모으는 이유는, 조각은 지문과 달리
혼자서는 의미가 없고 임베딩을 만들 때 처음부터 끝까지 순서대로 읽기 때문이다.
"""

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from neuroknot_rec.chunking import chunk_passage  # noqa: E402

PASSAGE_DIR = ROOT / "passages"
OUT = ROOT / "chunks.jsonl"


def main() -> int:
    chunks = []
    per_doc: Counter[int] = Counter()

    for path in sorted(PASSAGE_DIR.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        cs = chunk_passage(data["id"], data["body"])
        chunks += cs
        per_doc[len(cs)] += 1

    with OUT.open("w", encoding="utf-8") as fp:
        for c in chunks:
            fp.write(c.model_dump_json() + "\n")

    lengths = sorted(len(c.body) for c in chunks)
    print(f"지문 {sum(per_doc.values())}편 → 조각 {len(chunks)}개  ({OUT.name})")
    print(f"조각 길이: 최소 {lengths[0]} / 중앙 {lengths[len(lengths) // 2]} / 최대 {lengths[-1]}자")
    print("\n[지문당 조각 수]")
    for n in sorted(per_doc):
        print(f"  {n}개  {per_doc[n]:>4}편")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())