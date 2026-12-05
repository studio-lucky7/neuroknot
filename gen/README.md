# neuroknot_gen — 슬라이스 2 (문항·해설 생성)

지문 한 편을 받아 **문항 3개와 선택지별 해설**을 만들고, 사람이 보기 전에
기계가 먼저 품질을 검사한다.

## 왜 미리 만들어 두는가

사용자가 답을 고를 때마다 모델을 부르면 ① 몇 초씩 기다려야 하고 ② 사용자가 늘수록
비용이 비례해 커지며 ③ 이상한 해설이 나와도 이미 사용자가 본 뒤다.

4지선다는 한 문항에 나올 수 있는 해설이 최대 4개뿐이므로, **문항을 만들 때
선택지별 해설까지 한꺼번에 만들어 둔다.** 그러면 앱에서는 조회만 하면 되고,
품질 검사를 사용자 노출 이전에 끝낼 수 있다.

```
[지문] → 프롬프트 조립 → Gemini 호출 → 자동 검사 → (실패 시 1회 재생성) → out/ 저장
                                                                    ↓
                                       앱: 문항 조회 / 채점 후 해당 선택지의 해설 표시
```

## 설치와 실행

사용하는 모델은 **Google Gemini**다. (`generate.py` 한 파일만 바꾸면 다른 회사
모델로 교체할 수 있다.)

```bash
cd gen
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt

cp .env.example .env      # 그리고 .env 에 GEMINI_API_KEY 값을 채운다
```

키는 [Google AI Studio](https://aistudio.google.com/apikey)에서 발급한다.

```bash
./.venv/bin/python scripts/check_setup.py                    # 키·모델·지문 점검
./.venv/bin/python scripts/run_generate.py fx-001            # 한 편
./.venv/bin/python scripts/run_generate.py --all             # 전체
./.venv/bin/python scripts/run_generate.py fx-001 --dry-run  # 호출 없이 프롬프트만 확인
./.venv/bin/python scripts/run_generate.py fx-001 --prompt quiz_v3 --dry-run  # v3 입력 확인
./.venv/bin/python -m pytest                                 # 검사기 테스트
./.venv/bin/python scripts/run_eval.py compare v2-base v3     # 저장된 결과 비교 (API 호출 없음)
```

`--dry-run`과 `pytest`는 API 키가 없어도 동작한다. 프롬프트를 고친 뒤 **모델에
실제로 무엇이 전달되는지 먼저 눈으로 확인**하는 용도다.

모델 이름은 수시로 바뀌므로 코드에 고정하지 않았다. `check_setup.py`가 계정에서
쓸 수 있는 이름을 출력하니, 거기서 골라 `.env`의 `GEMINI_MODEL`에 넣으면 된다.

## 구조

```
gen/
├── fixtures/                샘플 지문 (출처·이용 조건은 fixtures/README.md)
├── neuroknot_gen/
│   ├── skills.py            스킬 4종 + 오답 유형 5종
│   ├── schemas.py           문항·해설 데이터 형식 (Pydantic)
│   ├── prompts/             출제 지침 v1·v2·v3 (기본은 아직 v2)
│   ├── evalkit.py           자동 지표·사람 채점 집계·저장된 실행 비교
│   ├── loader.py            지문 읽기 (나중에 DB 조회로 교체)
│   ├── generate.py          Gemini 호출 — 모델을 바꾸려면 이 파일만 고친다
│   └── validate.py          자동 검사
├── scripts/
│   ├── check_setup.py       키·모델·지문 점검
│   ├── run_generate.py      실행 진입점
│   └── run_eval.py          평가 세트 생성·채점·비교
├── eval/                    고정 지문 10편 목록, v2·v3 결과와 채점표 (커밋함)
├── out/                     생성 결과 (커밋하지 않음)
└── tests/
```

## 스킬과 오답 유형은 다른 개념이다

| | 스킬 (skill) | 오답 유형 (error_type) |
| --- | --- | --- |
| 붙는 곳 | 문항마다 하나 | 틀린 선택지마다 하나 |
| 뜻 | 이 문항이 무엇을 측정하는가 | 이 선택지가 어떤 오류를 유도하도록 설계됐는가 |
| 쓰는 곳 | 슬라이스 3이 스킬별로 실력 추정 | 취약점 분석, 다음 지문 추천 |

틀린 선택지를 만들 때 "이런 식으로 잘못 읽은 사람이 고를 법한" 선택지를 의도적으로
설계하고, **그 선택지가 유도하려는 오류 유형**을 미리 붙여 둔다. 그러면 학습자가 어떤
선택지를 골랐는지만 보고 **추가 호출 없이 오답 신호를 얻을 수 있다.**

단, 한 번의 선택으로 학습자의 실수를 확정할 수는 없다. 찍었을 수도 있고 다른 이유로
골랐을 수도 있다. 기록이 쌓였을 때 경향으로 읽어야 한다.

> 스킬 목록은 `ml/neuroknot_ml/skills.py`(슬라이스 3)와 같아야 한다.
> 바꿀 때는 협업 가이드 6절에 따라 팀 합의가 필요하다.

## 자동 검사가 보는 것

선택지 개수나 번호 범위처럼 형식으로 정해지는 것은 Pydantic이 막는다.
`validate.py`는 **지문과 대조해야만 알 수 있는 것**을 본다.

- **근거 문장이 지문에 실제로 있는가** (공백 차이는 무시) — 환각을 잡는 핵심 검사
- 문제 문장에 정답 표현이 그대로 노출되지 않았는가
- 오답 설명이 정답을 제외한 세 선택지를 정확히 한 번씩 가리키는가
- 선택지가 중복되지 않는가, 해설이 지나치게 짧지 않은가
- 문항 3개가 서로 다른 스킬을 측정하는가

검사에 걸리면 문제 목록을 프롬프트에 덧붙여 **한 번만** 다시 만들고,
그래도 걸리면 저장하지 않는다.

## 평가 재개와 남은 작업

- `feat/gen-eval`에서 작성한 고정 지문 10편과 v2·v3 결과, 자동 지표, 사람 채점표가 있다.
  [평가 안내](eval/README.md)의 `compare`로 재개한다.
- 사람 채점은 아직 비어 있다. 내용 품질 비교와 같은 버전의 난이도 안정성 검증이 다음 작업이다.
- 평가 지문 20편으로의 확대는 별도 세트로 진행한다. 기존 10편 기준선에 섞지 않는다.
- DB 저장과 통합 API는 아래 브랜치·PR 상태를 확인한 뒤 연결한다.
- 개인화 해설 (학습자의 과거 오답 이력 반영). v1은 지문만 근거로 한다.

## 백엔드 연동 재개 메모 (2026-11-23 확인)

원격 `develop`은 `744f441`이며 NestJS·Prisma 기본 골격 상태다. FastAPI 전환은
[PR #12](https://github.com/studio-lucky7/neuroknot/pull/12)의
`chore/common-fastapi-foundation`에 있고 아직 Draft·미병합이다.
`develop`을 pull하는 것만으로는 이 코드가 들어오지 않는다.

PR 논의에서 합의한 위치는 HTTP 라우터 `backend/app/routers/`, 생성 핵심 로직
`gen/neuroknot_gen/`, 성장 핵심 로직 `ml/neuroknot_ml/`다.
수민님의 [리뷰](https://github.com/studio-lucky7/neuroknot/pull/12#pullrequestreview-5844314759)와
[류진님의 답변](https://github.com/studio-lucky7/neuroknot/pull/12#issuecomment-6809886924)에 근거한다.

기존 `feat/gen-api`에는 `/gen/passages/{passage_id}/quiz`, `/gen/attempts`,
`/gen/attempts/{attempt_id}/explanation`의 조회·채점·해설 구현이 있다.
문항은 JSON, 답안은 메모리를 쓰는 초기 구현이며, 이 브랜치에는 아직 포함하지 않았다.
통합 때는 HTTP 처리를 백엔드로 옮기고 생성·검증은 원본 모듈을 재사용한다.
또한 새 `quiz_id`로 생성 버전을 고정해 예전 답안이 재생성된 다른 문제로 채점되지 않도록
하고, 현재 앱의 첫 답안 기록 흐름과 기존 API의 `try_number` 계약을 맞춰야 한다.

DB는 PR #12 코드상 MySQL이지만, 한솔님은
[2026-11-15 리뷰](https://github.com/studio-lucky7/neuroknot/pull/12#pullrequestreview-5908994344)에서
PostgreSQL·pgvector 전환 PR을 예고했다. 최종 전환 전까지 DB 세션을 쓰는 라우터 작업을
미뤄 달라는 요청도 있다. 공통 Alembic 설정은 한솔님, 슬라이스별 마이그레이션은 각 담당자가
작성하는 방향이다. 업무 테이블·공통 계약은 이 후속 상태를 확인하고 구현한다.
