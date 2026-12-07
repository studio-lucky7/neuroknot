# Prediction 릴리스 검증

공개 스택은 develop `b45a58d`에서 시작한다. 각 PR은 직전 제출 브랜치와의 변경만 포함한다. 운영 코드와 별도로 연구 증거 브랜치를 유지한다.

| PR | 검토 범위 | Base | Head |
| --- | --- | --- | --- |
| [#21](https://github.com/studio-lucky7/neuroknot/pull/21) | 빈 문항과 지문 근거의 발행 거부 | `develop` | `6a4894789b5fac55ca85e5954a507c15b6f08b2c` |
| [#22](https://github.com/studio-lucky7/neuroknot/pull/22) | Prediction 엔진 최종화 | `release/pred-01-generation` | `0189e0f8b3aa2862e84fb8ec2d2a46a9ba3d8c07` |
| [#23](https://github.com/studio-lucky7/neuroknot/pull/23) | Prediction PostgreSQL 행 저장소 | `release/pred-02-engine` | `cd61e2e20bd1d93c46c650df9da749d7487bf3b2` |
| [#24](https://github.com/studio-lucky7/neuroknot/pull/24) | [공통] Prediction Identity 및 Alembic 연동 | `release/pred-03-storage` | `8276c25a888a23eded6a3fa9d38ef8659f965ae3` |
| [#25](https://github.com/studio-lucky7/neuroknot/pull/25) | [공통] 인증 기반 Prediction 학습 HTTP | `release/pred-04-identity` | `f24f0c4cfc14570299e28898e281ab51921d9fc8` |
| [#26](https://github.com/studio-lucky7/neuroknot/pull/26) | Expo Prediction 온라인 학습 연결 | `release/pred-05-http` | `87e3a0bb0994e239d406384e6347d59d8ed57b4d` |
| [#27](https://github.com/studio-lucky7/neuroknot/pull/27) | [공통] Prediction CI 및 서비스 이미지 | `release/pred-06-expo` | `0a94ab07750ab69be8fbfa73674a1d20517fc2e6` |
| [#28](https://github.com/studio-lucky7/neuroknot/pull/28) | 검수형 Generation 콘텐츠 공급 파일럿 | `release/pred-07-ci` | `6c9b066825811ce76748846bc9b623fb1d6d4ba3` |

## 검증 결과

- 독립 Generation 62개, 엔진 263개, 실제 PostgreSQL 저장소 25개, 인증 10개, 통합 HTTP 42개, 콘텐츠 공급 2개를 각 스냅샷에서 통과했다.
- Expo 15개, TypeScript 검사, Expo Web 정적 경로 20개 및 실제 Chrome 학습 검증을 통과했다. 학습 E2E는 1–3문항 노출과 재로그인 후 학습을 확인했으며 별도 실행에서 포기 및 후보 소진까지 검증했다.
- 최종 스택은 ML·Generation 340개와 실제 PostgreSQL API 44개를 통과했다. Compose 구성·Docker 이미지·두 CI YAML 및 Mermaid 그림 6개를 검사했다.
- 실제 모바일 기기, 운영 배포 설정, 외부 생성 모델 호출은 검증 범위에 포함되지 않는다. GitHub Actions의 현재 결과는 PR Checks에서 확인한다.

## 연구 증거 복원

공개 연구 증거 커밋은 `324b2171982171bb5f44c773f149c0050d8c6d9b`이다. 기존 증거 `1152650aaf962e92c2dfb1ae9b44031aa2b35fae`에서 선택한 86개는 원본 바이트를 유지한다. 실행 로그 66개는 공개하지 않는다. 새 Git checkout에서 원격 SHA를 받아 공개 파일의 SHA-256과 기존 연구 무결성 검사 3종을 확인했다. 줄바꿈 자동 변환을 비활성화해 Windows에서도 원래 Git blob 바이트를 복원한다. [공개 파일 인벤토리](https://github.com/studio-lucky7/neuroknot/blob/324b2171982171bb5f44c773f149c0050d8c6d9b/ml/evidence-manifest.json)

```bash
git fetch origin refs/heads/research/pred-release-evidence-public
git -c core.autocrlf=false archive --format=zip --output=evidence.zip 324b2171982171bb5f44c773f149c0050d8c6d9b ml/finalization/artifacts ml/research_v2/artifacts ml/production/artifacts ml/evidence-manifest.json
python -m zipfile -e evidence.zip .
cd ml
python -m research_v2.check_artifacts
python -m finalization.check_benchmark
python -m finalization.check_benchmark --out finalization/artifacts/review-benchmark --frozen-followup
```

## 검토와 순차 반영

21부터 순서대로 검토한다. [#11](https://github.com/studio-lucky7/neuroknot/pull/11)의 후속·대체 범위는 #22에서 별도 승인한다. #11을 먼저 squash하면 최신 develop에서 중복과 해결된 항목을 확인하고 PR #22의 변화만 다시 작성한다. [#12](https://github.com/studio-lucky7/neuroknot/pull/12)의 MySQL 초안은 통합 스택의 PostgreSQL 계보와 별도이며 공통 라우터, 오류 표준화, NestJS 정리는 팀 결정에 남긴다. 공통 변경은 다른 두 담당자의 승인을 받는다.

선행 PR을 squash한 뒤 각 PR의 기록된 base·head SHA 사이 패치만 최신 develop의 새 제출 브랜치에 적용한다. GitHub PR의 base를 전환하기 전에 merged delta가 다시 나타나지 않는지 확인한다. 기존 PR의 head를 안전하게 유지할 수 없으면 신규 검토 브랜치와 PR을 통해 기존 토론을 링크한다. 기존 승인과 리뷰 기록의 처리, 강제 갱신은 별도 승인 후 진행한다. 변경 단위의 테스트와 단일 Alembic head를 다시 확인한 뒤 Draft 해제를 검토한다.

## 저장소 지연

풀 크기 1, 7,512개 누적 이벤트와 측정 10건에서의 답안 저장 및 커밋 지연이다. 가로축은 로그 척도다.

![답안 저장 및 커밋 P50·P95·P99](images/prediction-db-latency.svg)
