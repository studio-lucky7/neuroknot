#!/usr/bin/env python
"""raw/ 와 passages/ 에 남은 꼬리말 문단을 걷어낸다. (일회성)

수집기의 꼬리말 패턴이 "문의 :" (콜론 앞 공백)를 놓쳐서, 지문 588편 중 123편에
전화번호 꼬리말이 본문으로 들어갔다. 수집기는 고쳤지만 이미 저장한 파일은
그대로다. 2,139편을 다시 받는 대신 해당 문단만 여기서 지운다.

  python scripts/strip_footer.py --dry-run   바뀔 내용만 본다
  python scripts/strip_footer.py             실제로 고친다

문단 하나를 통째로 빼는 것이고, 남는 문단은 글자 하나 건드리지 않는다.
지운 뒤에도 수집 기준(600자 등)을 지키는지 다시 검사하고, 어기면 그 파일은 건드리지 않는다.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from neuroknot_rec.criteria import check_text, paragraphs  # noqa: E402
from neuroknot_rec.sources.korea_kr import FOOTER  # noqa: E402


def strip_footer(body: str) -> str:
    """꼬리말 문단을 뺀 본문."""
    return "\n\n".join(p for p in paragraphs(body) if not FOOTER.match(p))


def main() -> int:
    parser = argparse.ArgumentParser(description="꼬리말 문단 제거 (일회성)")
    parser.add_argument("--dry-run", action="store_true", help="고치지 않고 보기만 한다")
    args = parser.parse_args()

    changed = 0
    skipped = 0

    for name in ("raw", "passages"):
        folder = ROOT / name
        if not folder.exists():
            continue
        for path in sorted(folder.glob("*.json")):
            data = json.loads(path.read_text(encoding="utf-8"))
            before = data["body"]
            after = strip_footer(before)
            if after == before:
                continue

            # 지운 뒤에도 기준을 지키는지 본다. 어기면 사람이 봐야 하므로 건드리지 않는다.
            problems = check_text(data["title"], after, data["license"])
            if problems:
                print(f"  ! {name}/{path.name} 그대로 둠 → {problems[0]}")
                skipped += 1
                continue

            removed = [p for p in paragraphs(before) if FOOTER.match(p)]
            print(f"  - {name}/{path.name} {len(before)}→{len(after)}자  {removed[0][:40]}")
            if not args.dry_run:
                data["body"] = after
                path.write_text(
                    json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
                )
            changed += 1

    verb = "바뀔 파일" if args.dry_run else "고친 파일"
    print(f"\n{verb} {changed}개 / 그대로 둔 파일 {skipped}개")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())