# 저장소 성능

Windows와 PostgreSQL 17의 격리 합성 부하에서 동일한 7,512개 이벤트와 요청 조건으로 비교했다.

| 답안 저장 및 커밋 | 전체 JSONB | 행 저장소 |
| --- | ---: | ---: |
| P50 | 783.42ms | 5.07ms |
| P95 | 1,013.70ms | 6.48ms |
| P99 | 1,028.28ms | 6.67ms |

풀 크기 4·8·16·32와 동시 요청 1·4·16·32·64를 독립 교차한 80개 셀에서 8,000건을 측정했다. 실행 중 관측된 오류와 데드락은 0건이었다. 풀 32·동시 32의 독립 제출 P95는 750.7ms이며 전역 커서 잠금 SQL P95가 645.8ms였다. 동일 문항과 사용자 시나리오에서는 해당 행 잠금이 지연의 주요 원인이었다. 풀 4·동시 64의 독립 제출 P95는 260.8ms였으나 혼합 부하는 300ms를 넘었다.

7,500개 이벤트의 Analytics 요약은 사용하지 않는 차트 시계열 생성을 생략해 대응 P50이 290.03ms에서 272.45ms로 줄었다. 실제 HTTP 혼합 요청은 합성 지문 64편으로 43.36초 동안 960세션을 완료했고 제출 P50/P95/P99는 154.57/227.64/253.33ms였다. 재추천이 필요한 409 다섯 건은 정상 흐름으로 처리했다. 이 범위에서 운영 SLA나 장시간 피크 부하를 추정하지 않는다.

```bash
cd ml
python -m production.audit_storage matrix --output contention.json
python -m production.audit_analytics_compact --output analytics.json
```

격리된 PostgreSQL DSN은 `PREDICTION_TEST_POSTGRES_DSN`으로 지정한다. 실험 조건과 관측값은 [공개 성능 원본](https://github.com/studio-lucky7/neuroknot/tree/324b2171982171bb5f44c773f149c0050d8c6d9b/ml/production/artifacts)에서 확인할 수 있다.
