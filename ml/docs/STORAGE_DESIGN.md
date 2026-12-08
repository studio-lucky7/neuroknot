# PostgreSQL 저장 및 동시성

전체 JSONB 체크포인트 방식은 짧은 초기 검증에 적합했으나 학습 이력과 재저장 비용이 함께 증가했다. 운영 저장소는 사용자·스킬과 공유 문항 상태, 불변 발행본, 확정 노출, 영수증과 저널을 정규화한다. 스냅샷은 이전·백업 호환에 사용한다.

```mermaid
erDiagram
    PRED_USER ||--o{ PRED_USER_SKILL : tracks
    PRED_USER ||--o{ PRED_EXPOSURE : receives
    PRED_PUBLICATION ||--o{ PRED_RELEASE : versions
    PRED_RELEASE ||--o{ PRED_ITEM : contains
    PRED_EXPOSURE ||--o{ PRED_EXPOSURE_ITEM : freezes
    PRED_ITEM ||--o{ PRED_EXPOSURE_ITEM : appears
    PRED_EXPOSURE_ITEM ||--o{ PRED_SUBMISSION : answers
    PRED_EXPOSURE ||--o| PRED_COMPLETION : closes
    PRED_USER ||--o{ PRED_EVENT : records
```

```mermaid
sequenceDiagram
    participant S as 학습 서비스
    participant DB as PostgreSQL
    S->>DB: 사용자 행 잠금 및 제출 ID 확인
    alt 이미 처리한 제출
        DB-->>S: 기존 영수증
    else 최초 제출
        S->>DB: 공유 문항 행 잠금
        S->>S: 채점 및 최신 Elo 상태에서 갱신
        S->>DB: 이벤트 순번, 상태, 영수증, 완료 원자 기록
        DB-->>S: 커밋
    end
```

독립 사용자·문항은 필요한 행만 잠근다. 같은 사용자의 세션과 같은 공유 문항은 최신 θ와 b에서 계산하기 위해 직렬화한다. 전역 커서는 연속 이벤트 순번과 커밋 순서의 기존 계약을 보존한다. 순번 SQL 왕복을 줄이는 후보는 대응 실험에서 일관된 이득을 보이지 않아 보류했다. 세션을 포기해도 최초 답안의 학습 갱신과 제출 영수증은 남는다.

백업 v2는 비활성 버전을 포함한 활성 발행 포인터를 복원한다. v1 복원은 최신 버전을 활성화하는 종전 동작을 따른다. 스키마와 커맨드의 정확한 옵션은 [행 스키마](../production/schema.sql)와 [저장·복원 CLI](../../backend/prediction_storage.py)에서 확인한다.
