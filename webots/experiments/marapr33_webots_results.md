# 3·4월 33일 Webots 파일럿 진행 결과

이 표는 `marapr33_webots_ledger.json`의 완료된 실행만 집계한다. 빈 셀과 실패는 성공으로 간주하지 않는다.
ES−CEM의 처리 유닛 차이가 양수면 ES가 더 많이 처리했다. 95% 구간은 날짜 단위 10,000회 재표본추출이다.

| 분할·조건 | 완료된 짝/예정 | 평균 ES−CEM (유닛) | 95% 구간 | 상태 |
|---|---:|---:|---:|---|
| validation_errors | 3/3 | 0.33 | [0.00, 1.00] | complete |
| validation_nominal | 0/3 | — | — | partial |
| test_errors | 0/3 | — | — | partial |
| test_nominal | 0/3 | — | — | partial |

## 날짜별 실행

| 분할·조건 | 날짜 | WES 처리 | CEM 처리 | ES 처리 | ES−CEM | 정확성 위반 합계 |
|---|---|---:|---:|---:|---:|---:|
| validation_errors | 2023-04-21 | 379 | 379 | 379 | 0 | 0 |
| validation_errors | 2023-04-24 | 441 | 440 | 441 | 1 | 0 |
| validation_errors | 2023-04-25 | 329 | 330 | 330 | 0 | 0 |
| validation_nominal | 2023-04-21 | — | — | — | — | 0 |
| validation_nominal | 2023-04-24 | — | — | — | — | 0 |
| validation_nominal | 2023-04-25 | — | — | — | — | 0 |
| test_errors | 2023-04-26 | — | — | — | — | 0 |
| test_errors | 2023-04-27 | — | — | — | — | 0 |
| test_errors | 2023-04-28 | — | — | — | — | 0 |
| test_nominal | 2023-04-26 | — | — | — | — | 0 |
| test_nominal | 2023-04-27 | — | — | — | — | 0 |
| test_nominal | 2023-04-28 | — | — | — | — | 0 |

실패·타임아웃 실행: 0건. 상세는 JSON 보고서와 ledger에 있다.
이 날짜들은 원본 신발 주문을 1시간 합성 창고에 압축한 것이며, 입고와 초기 재고는 합성이다.
시험 날짜 3개와 학습 난수 1개는 확증적 우열 판단에 부족하다. 경량 시뮬레이터의 결과는 Webots 성능으로 대체하지 않는다.
