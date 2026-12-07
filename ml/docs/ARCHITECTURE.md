# Prediction 서비스 아키텍처

Generation은 검수된 퀴즈를 불변 버전으로 발행한다. Retrieval의 카테고리 후보와 활성 퀴즈의 교집합을 Prediction이 점수화한다. FastAPI는 인증 주체를 UUID로 연결하고 Expo는 공개 DTO를 소비한다.

```mermaid
flowchart LR
    G[Generation 검수와 발행] --> DB[(PostgreSQL)]
    R[Retrieval 후보 조회] --> P[Prediction 추천]
    DB --> P
    E[Expo] <--> A[인증 및 학습 API]
    A <--> P
    P --> DB
```

```mermaid
sequenceDiagram
    participant U as Expo
    participant A as FastAPI
    participant R as Retrieval
    participant P as Prediction
    U->>A: 추천 요청
    A->>R: 관심사 후보 조회
    A->>P: 후보와 노출 수로 계획 산출
    A-->>U: 서명된 계획
    U->>A: 노출 확정
    A-->>U: 확정 문항 및 선택지
    U->>A: 선택과 제출 ID
    A->>P: 서버 채점과 기록
    A-->>U: 영수증과 다음 학습 상태
```

Exposure는 서버에서 확정된 버전과 순서를 고정한다. 새 발행본이 활성화되더라도 이전 세션의 채점 키는 보존된다. Auth·Retrieval·Prediction의 경계는 [HTTP 계약](API_CONTRACT.md)에 정리했다.
