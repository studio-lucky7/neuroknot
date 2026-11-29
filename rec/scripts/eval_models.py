#!/usr/bin/env python
"""후보 임베딩 모델을 우리 데이터로 재서 고른다.

  python scripts/eval_models.py

왜 직접 재는가: 공개 자료에서 KURE-v1 과 BGE-M3 의 순위가 자료마다 뒤집힌다.
남의 숫자로는 고를 수 없다. 우리는 카테고리 라벨이 붙은 지문 588편을 갖고 있으므로
정답이 있는 평가를 공짜로 할 수 있다.

두 가지를 잰다.
  1) 같은 지문 회수율 — 조각 하나로 검색했을 때 1위가 같은 지문의 조각인가.
     기본 동작 점검이다. 이걸 못 하면 모델이나 사용법이 잘못된 것이다.
  2) 카테고리 일치율(P@5) — 가장 가까운 5개 중 같은 카테고리 비율.
     같은 지문의 조각은 후보에서 뺀다. 어휘가 겹쳐 반칙이기 때문이다.
     카테고리별로 따로 구해 평균한다(macro). 사회/정치 344편이 전체를 지배하지 않게 한다.

e5 계열은 입력 앞에 "query: " / "passage: " 를 붙여야 제 성능이 난다.
안 붙이면 모든 문장이 서로 비슷하게 나와서 불공정하게 진다.

임베딩은 embeddings/ 에 저장해 두고 다시 돌릴 때 재사용한다.
"""

import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

# HF_HOME 을 먼저 읽어야 모델을 어디서 찾을지 정해진다.
load_dotenv(ROOT / ".env", override=True)

from sentence_transformers import SentenceTransformer  # noqa: E402

from neuroknot_rec.categories import CATEGORY_LABELS  # noqa: E402

EMB_DIR = ROOT / "embeddings"
MIN_PASSAGES = 10  # 지문이 이보다 적은 카테고리는 표본이 너무 작아 평가에서 뺀다
TOP_K = 5

# 모델마다 접두어 규칙이 다르다. (질의 쪽, 문서 쪽). 빈 문자열이면 안 붙인다.
MODELS = {
    "BAAI/bge-m3": ("", ""),
    "nlpai-lab/KURE-v1": ("", ""),
    "intfloat/multilingual-e5-large": ("query: ", "passage: "),
}


def load_data() -> tuple[list[str], list[str], list[str]]:
    """조각 본문, 조각이 속한 지문 ID, 그 지문의 카테고리."""
    chunks = [json.loads(line) for line in (ROOT / "chunks.jsonl").open(encoding="utf-8")]

    category_of = {}
    for path in (ROOT / "passages").glob("*.json"):
        d = json.loads(path.read_text(encoding="utf-8"))
        category_of[d["id"]] = d["category"]

    bodies = [c["body"] for c in chunks]
    pids = [c["passage_id"] for c in chunks]
    return bodies, pids, [category_of[p] for p in pids]


def embed(model: SentenceTransformer, bodies: list[str], prefix: str, path: Path) -> np.ndarray:
    """조각을 벡터로. 이미 만들어 둔 게 있으면 그걸 쓴다."""
    if path.exists():
        print(f"   (저장된 임베딩 재사용: {path.name})")
        return np.load(path)

    vecs = model.encode(
        [prefix + b for b in bodies],
        batch_size=16,
        normalize_embeddings=True,  # 길이를 1로 맞춰 내적이 곧 코사인 유사도가 되게 한다
        show_progress_bar=True,
    ).astype(np.float32)
    np.save(path, vecs)
    return vecs


def main() -> int:
    EMB_DIR.mkdir(exist_ok=True)
    bodies, pids, cats = load_data()

    pid_arr = np.array(pids)
    cat_arr = np.array(cats)
    chunk_count = Counter(pids)
    multi = np.array([chunk_count[p] > 1 for p in pids])  # 2조각 이상인 지문의 조각만 회수율에 쓴다

    docs_per_cat: dict[str, set[str]] = {}
    for pid, cat in zip(pids, cats):
        docs_per_cat.setdefault(cat, set()).add(pid)
    eligible = sorted(
        (c for c, s in docs_per_cat.items() if len(s) >= MIN_PASSAGES),
        key=lambda c: -len(docs_per_cat[c]),
    )

    print(f"조각 {len(bodies)}개 / 평가 대상 카테고리 {len(eligible)}개")
    for c in eligible:
        print(f"   {CATEGORY_LABELS[c]:10} 지문 {len(docs_per_cat[c]):>3}편")
    print()

    same_doc = pid_arr[:, None] == pid_arr[None, :]
    results: dict[str, tuple[float, float]] = {}

    for name, (q_prefix, d_prefix) in MODELS.items():
        slug = name.replace("/", "__")
        print(f"── {name} ──")
        model = SentenceTransformer(name)

        q = embed(model, bodies, q_prefix, EMB_DIR / f"{slug}-q.npy")
        d = q if q_prefix == d_prefix else embed(model, bodies, d_prefix, EMB_DIR / f"{slug}-d.npy")

        sim = (q @ d.T).astype(np.float32)
        np.fill_diagonal(sim, -2.0)  # 자기 자신은 후보에서 뺀다

        # 1) 같은 지문 회수율
        top1 = sim.argmax(axis=1)
        recall = float((pid_arr[top1] == pid_arr)[multi].mean())

        # 2) 카테고리 일치율: 같은 지문의 조각을 전부 후보에서 뺀 뒤 상위 5개
        sim_cross = np.where(same_doc, -2.0, sim)
        topk = np.argpartition(-sim_cross, TOP_K, axis=1)[:, :TOP_K]
        hit = (cat_arr[topk] == cat_arr[:, None]).mean(axis=1)

        per_cat = {c: float(hit[cat_arr == c].mean()) for c in eligible}
        macro = float(np.mean(list(per_cat.values())))

        print(f"   같은 지문 회수율  {recall:.3f}")
        print(f"   카테고리 P@5     {macro:.3f}  (카테고리별 평균)")
        for c in eligible:
            print(f"      {CATEGORY_LABELS[c]:10} {per_cat[c]:.3f}")
        print()

        results[name] = (recall, macro)
        del sim, sim_cross, q, d, model

    print("=" * 56)
    print(f"{'모델':40}{'회수율':>8}{'P@5':>8}")
    for name, (r, m) in sorted(results.items(), key=lambda kv: -kv[1][1]):
        print(f"{name:40}{r:>8.3f}{m:>8.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())