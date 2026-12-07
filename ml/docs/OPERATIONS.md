# Prediction 운영

PostgreSQL 17과 pgvector를 사용한다. Compose 서비스와 FastAPI 이미지의 설정은 [Compose 연결](../../compose.prediction.yml)과 [서비스 이미지](../../backend/Prediction.Dockerfile)에 있다. DB URL과 계획 서명 키는 환경으로 주입한다. 테스트 DSN은 운영 데이터와 격리한다.

```bash
python -m pip install -r backend/prediction-requirements.txt
python -m backend.prediction_migrate heads
python -m backend.prediction_migrate upgrade
python -m backend.prediction_migrate check
docker compose -f docker-compose.yml -f compose.prediction.yml config --quiet
```

실제 DB로 마이그레이션하기 전에 단일 head, 백업 복구, 권한 및 시크릿 주입을 검증한다. `/health/db`에서 DB와 pgvector 준비 상태를 확인한다.

```mermaid
flowchart LR
    F[장애 또는 롤백] --> S[쓰기 경로 제어]
    S --> B[격리 DB에 백업 복원]
    B --> V[활성 버전과 영수증 대조]
    V --> R[Readiness 확인]
    R --> T[트래픽 전환]
```

동일 요청의 응답이 유실되면 같은 ID로 재시도한다. 복구 시 계정 UUID, 발행 포인터, 마지막 이벤트와 영수증을 소스 DB와 비교한다. 운영 CI는 증거 파일을 요구하지 않는다. 전체 연구 재현은 별도 검증으로 실행한다. [증거와 재현 명령](MODEL_EVALUATION.md)

## 승인형 콘텐츠 공급

```mermaid
flowchart LR
    J[생성 작업 등록] --> S[스테이징]
    S --> V[아티팩트 SHA와 구조 검증]
    V --> Q[담당자 검수]
    Q -->|승인| P[불변 버전 발행]
    Q -->|반려| S
```

큐는 단일 호스트에서 승인 작업을 검증하는 파일럿이다. 같은 시도와 SHA에 대한 승인만 발행에 사용된다. 시도·오류·비용 기록과 외부 호출 권한은 운영자가 관리한다. 이 경로는 외부 생성 모델을 호출하지 않는다. [공급 큐](../../backend/prediction_api/content_queue.py)
