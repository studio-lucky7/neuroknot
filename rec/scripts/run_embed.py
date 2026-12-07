#!/usr/bin/env python
"""chunks.jsonl 의 조각을 KURE-v1 으로 벡터화한다. (4단계: 임베딩)

  python scripts/run_embed.py

모델 선택은 끝났다(eval_models.py 로 BAAI/bge-m3, KURE-v1, e5-large 를 비교).
이 스크립트는 고른 모델 하나로 벡터만 만든다.

**순서를 절대 바꾸지 않는다.** load_db.py 는 chunks.jsonl 의 n번째 줄과
벡터의 n번째 행이 짝이라고 전제한다. 정렬하거나 거르면 벡터가
엉뚱한 조각에 붙는다.
"""

import json
from pathlib import Path
import numpy as np
from dotenv import load_dotenv

# HF_HOME 은 huggingface 라이브러리를 import 하는 순간 읽히므로,
# sentence_transformers 보다 반드시 먼저 .env 를 읽어야 한다.
load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from sentence_transformers import SentenceTransformer  # noqa: E402


ROOT = Path(__file__).resolve().parent.parent
MODEL = "nlpai-lab/KURE-v1"
OUT = ROOT / "embeddings" / f"{MODEL.replace('/', '__')}-q.npy"
EXPECTED_DIM = 1024


def main() -> int:
    chunks = [json.loads(line) for line in (ROOT / "chunks.jsonl").open(encoding="utf-8")]
    bodies = [c["body"] for c in chunks]
    print(f"조각 {len(bodies)}개를 {MODEL} 으로 벡터화합니다.")

    if OUT.exists():
        old = np.load(OUT, mmap_mode="r")
        print(f"기존 파일을 덮어씁니다: {OUT.name} ({old.shape[0]}개 -> {len(bodies)}개)")

    model = SentenceTransformer(MODEL)
    vecs = model.encode(
        bodies,
        batch_size=16,
        # 길이를 1로 맞춘다. 그래야 내적이 곧 코사인 유사도가 되고,
        # load_db.py 의 정규화 검사도 통과한다.
        normalize_embeddings=True,
        show_progress_bar=True,
    ).astype(np.float32)

    if vecs.shape != (len(bodies), EXPECTED_DIM):
        print(f"모양이 이상합니다: {vecs.shape}. 저장하지 않습니다.")
        return 1
    norms = np.linalg.norm(vecs, axis=1)
    if not np.allclose(norms, 1.0, atol=1e-3):
        print(f"길이가 1이 아닙니다 (최소 {norms.min():.4f}, 최대 {norms.max():.4f}). 저장하지 않습니다.")
        return 1

    OUT.parent.mkdir(exist_ok=True)
    np.save(OUT, vecs)
    print(f"\n저장했습니다: {OUT}  {vecs.shape} {vecs.dtype}")
    print("다음: python scripts/load_db.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())