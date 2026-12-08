# 모델 평가와 재현

합성 시나리오를 탐색·검증·최종 시드로 분리했다. 공통 문항의 확률 예측과 정책별 폐루프 결과는 별도로 비교했다. 최종 7개 시드에서 Brier Δ는 −0.00335 [−0.00439, −0.00231], 정책 손실 Δ는 −0.02772 [−0.03112, −0.02431]였다. 정책 단독 스킬 θ RMSE는 0.01063 상승했다. 아래 변화량의 평가 단위와 결과 해석은 불변 프로토콜을 따른다. [평가 프로토콜](../finalization/EVALUATION_PROTOCOL.md)

| 유효 답안 18개 기준 | 1문항 | 2문항 | 3문항 |
| --- | ---: | ---: | ---: |
| 공통 Brier | 0.21909 | 0.22008 | 0.22047 |
| Elo V1 대비 Brier Δ | −0.00415 | −0.00279 | −0.00292 |
| 스킬 θ RMSE | 0.71036 | 0.71900 | 0.74456 |

![최종 테스트의 보정 그래프](https://raw.githubusercontent.com/studio-lucky7/neuroknot/324b2171982171bb5f44c773f149c0050d8c6d9b/ml/finalization/artifacts/benchmark/test_reliability.png)

이 값은 초기 확률 예측과 관측 균형의 합성 결과다. 실제 사용자 학습 효과를 검증하려면 시간·사용자를 분리한 평가와 사용자 단위 실험이 필요하다.

## 증거 복원

공개 증거 커밋은 `324b2171982171bb5f44c773f149c0050d8c6d9b`이다. 실험 CSV·JSON, 그래프와 무결성 검증용 legacy 소스를 포함한다. 로컬 실행 로그는 개인 아카이브에 보존한다. 복원은 별도 검증 checkout에서 실행한다. [공개 SHA-256 목록](https://github.com/studio-lucky7/neuroknot/blob/324b2171982171bb5f44c773f149c0050d8c6d9b/ml/evidence-manifest.json)

```bash
git fetch origin refs/heads/research/pred-release-evidence-public
git archive --format=zip --output=evidence.zip 324b2171982171bb5f44c773f149c0050d8c6d9b ml/finalization/artifacts ml/research_v2/artifacts ml/production/artifacts
python -m zipfile -e evidence.zip .
cd ml
python -m pip install -r requirements.txt
python -m research_v2.check_artifacts
python -m finalization.check_benchmark
python -m finalization.check_benchmark --out finalization/artifacts/review-benchmark --frozen-followup
```
