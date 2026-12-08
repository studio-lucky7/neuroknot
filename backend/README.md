# NeuroKnot 백엔드

Python FastAPI와 PostgreSQL 17·pgvector를 사용합니다. Expo 학습 화면은 통합 앱 하나에 연결합니다.

| 구성 | 실행 진입점 | 책임 |
| --- | --- | --- |
| 학습 API | `backend.prediction_api.main:create_app` (Uvicorn factory) | Auth·옷장 라우터, 학습 설정·추천·노출·채점·해설·Analytics. Auth와 Prediction은 앱 수명 동안 하나의 psycopg 풀을 공유합니다. |
| 계정 API | `backend.auth_service.main:app` | 계정·옷장 독립 개발과 테스트. 통합 학습 앱에서도 같은 라우터를 사용합니다. |
| Retrieval API | `backend.rec_service.main:app` | 지문 추천·벡터 유사도 조회를 독립 실행합니다. Prediction은 내부에서 PostgreSQL 카탈로그를 조회합니다. |
| Generation | [생성·검수 모듈](../gen/README.md) | 문항과 해설을 생성·검증합니다. 발행된 불변 버전이 학습 API의 채점·해설에 사용됩니다. |

Retrieval의 독립 API에는 기존 이메일 기반 관심사 조회가 있습니다. 외부 공개 라우팅이나 학습 API에 마운트하기 전에 접근 정책을 별도로 확정해야 합니다. Auth의 세션·사용자 UUID, Prediction의 트랜잭션과 요청 추적, 각 서비스의 CORS 설정은 기존 계약을 따릅니다.

## Docker Compose

아래 명령은 저장소 루트에서 실행합니다. 로컬 환경에 `PREDICTION_PLAN_KEY`를 32바이트 이상인 비밀값으로 설정하세요. 같은 환경의 재시작이나 여러 워커에는 같은 키를 사용합니다.

```bash
docker compose -f docker-compose.yml -f compose.prediction.yml up --build -d
docker compose -f docker-compose.yml -f compose.prediction.yml ps
curl -fsS http://localhost:8000/health/db
```

DB 초기화는 새 볼륨에서 pgvector를 준비합니다. 학습 컨테이너는 시작 전에 Alembic을 실행합니다. API는 로컬 8000 포트, DB는 호스트 5433 포트를 사용합니다. 백업과 복구는 [Prediction 운영](../ml/docs/OPERATIONS.md)을 따릅니다.

## Python 로컬 실행

Python 3.12를 기준으로 루트에서 의존성을 설치합니다. 새 개발 DB는 `docker compose up -d db`로 시작할 수 있습니다. 셸 환경의 `DATABASE_URL`에는 실제 개발 DB 접속 주소를 주입합니다.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/prediction-requirements.txt
export PYTHONPATH=".:ml:gen"
python -m backend.prediction_migrate heads
python -m backend.prediction_migrate upgrade
python -m backend.prediction_migrate check
python -m uvicorn backend.prediction_api.main:create_app --factory --port 8000
```

PowerShell에서는 활성화 명령으로 `.\.venv\Scripts\Activate.ps1`을, 모듈 경로로 `$env:PYTHONPATH = ".;ml;gen"`을 사용합니다. 아래 독립 앱도 루트에서 실행하며, 기존 `backend/` 기준 `auth_service.main:app`·`rec_service.main:app` 경로도 지원합니다.

```bash
python -m uvicorn backend.auth_service.main:app --port 8001
python -m uvicorn backend.rec_service.main:app --port 8002
```

| 환경변수 | 용도 |
| --- | --- |
| `DATABASE_URL` | 필수 PostgreSQL 주소. Compose의 DB 주소를 바꿀 때는 `PREDICTION_COMPOSE_DATABASE_URL`을 설정합니다. |
| `PREDICTION_DATABASE_URL` | 선택. 학습 API·마이그레이션·발행에 `DATABASE_URL`보다 우선합니다. 독립 Auth·Retrieval은 `DATABASE_URL`을 사용합니다. |
| `PREDICTION_PLAN_KEY` | 필수 추천 계획 서명 키. |
| `AUTH_ORIGINS`, `REC_ORIGINS` | 각 앱에서 허용하는 쉼표 구분 브라우저 origin. |
| `SMTP_HOST`, `SMTP_FROM` 등 | 비밀번호 재설정 메일용. 로컬 전용 `AUTH_DEV_OUTBOX=1`로 파일 기반 발송을 검증할 수 있습니다. |

## 콘텐츠 준비

1. Retrieval 운영 자료는 지문·조각과 서로 대응하는 임베딩을 준비한 뒤 루트에서 `python rec/scripts/load_db.py`로 적재합니다. 로더는 `rec/embeddings/nlpai-lab__KURE-v1-q.npy`가 필요하며 지문·조각의 대응과 벡터 정규화를 검사합니다. 대상 DB와 파일을 먼저 확인하세요.
2. 담당자가 Generation JSON을 검수합니다. 등록된 지문 ID의 결과는 `python -m backend.prediction_api.publish --quiz path/to/reviewed.json`으로 발행합니다. 승인형 공급 절차는 [운영 안내](../ml/docs/OPERATIONS.md#승인형-콘텐츠-공급)를 참고하세요.
3. 로컬 학습 흐름은 다음 명령으로 보관된 v3 샘플을 발행해 확인할 수 있습니다.

```bash
docker compose -f docker-compose.yml -f compose.prediction.yml exec prediction python -m backend.prediction_api.publish --fixtures-v3
```

## API 및 테스트

OpenAPI는 각 앱의 `/docs`와 `/openapi.json`에 있습니다. 학습 요청 필드는 [Prediction API 계약](../ml/docs/API_CONTRACT.md)을 참고하세요. 학습 API의 준비 상태는 `/health/db`, 독립 Retrieval의 적재 상태는 `/rec/health`입니다.

공통 신규 오류는 `{"detail":{"code":"…","message":"…"}}`을 사용합니다. Auth·Retrieval의 기존 문자열과 검증 오류 목록은 호환을 위해 유지합니다. 목록은 필드 위치·오류 유형·일반 문구를 제공합니다. 입력값과 예외 상세는 포함하지 않습니다. 기존 도메인 코드와 HTTP 상태·인증 헤더·`Retry-After`를 보존합니다. Prediction의 본문 제한, `X-Request-ID`, `Server-Timing`은 학습 경로에 적용됩니다.

API 테스트는 전용 PostgreSQL DB에서 일부 테이블을 초기화합니다. 충분히 격리된 DB로 `DATABASE_URL`, `TEST_DATABASE_URL`, `PREDICTION_API_TEST_DSN`, `PREDICTION_TEST_POSTGRES_DSN`을 설정합니다.

```bash
python -m pytest -q ml/tests gen/tests
python -m pytest -q backend/auth_tests backend/rec_tests backend/prediction_tests
```

Expo는 `EXPO_PUBLIC_API_URL=http://localhost:8000`을 사용해 [앱 실행 안내](../frontend/README.md)에 따라 실행합니다. 기기에서는 접근 가능한 API 주소가 필요하며 Compose 기본 바인딩은 로컬 전용입니다. 운영 배포, 메일 전달, 기기별 연결과 외부 생성 호출은 운영 환경에서 별도 검증합니다. [연구 증거 복원](../ml/docs/MODEL_EVALUATION.md)의 절차는 운영 서비스와 독립적입니다.
