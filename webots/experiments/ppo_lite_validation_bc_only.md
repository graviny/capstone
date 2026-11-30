# lite_sim validation exploratory comparison

**예비 실험(탐색적). lite_sim 결과이며 Webots 최종 성능이 아니다.**

시나리오 6개 × episode seed [0, 1, 2]. 값 = seed 평균 `units_processed`.

| 시나리오 | verify | linear | cem | es | bc |
|---|---:|---:|---:|---:|---:|
| errors/2023-04-21 | 360.7 | 370.7 | 371.3 | 369.7 | 372.0 |
| errors/2023-04-24 | 394.3 | 404.0 | 404.3 | 404.0 | 400.3 |
| errors/2023-04-25 | 327.0 | 329.7 | 328.7 | 330.0 | 327.7 |
| nominal/2023-04-21 | 364.0 | 374.0 | 371.0 | 375.0 | 372.0 |
| nominal/2023-04-24 | 400.0 | 412.0 | 410.0 | 409.0 | 412.0 |
| nominal/2023-04-25 | 327.0 | 329.0 | 330.0 | 329.0 | 329.0 |
| **합계 (모든 seed)** | **6519** | **6658** | **6646** | **6650** | **6639** |
| mis_processed 합계 | 0 | 0 | 0 | 0 | 0 |
| mis_shipped 합계 | 0 | 0 | 0 | 0 | 0 |

팀 WES 대비 시나리오당 평균 차이 (시나리오 단위 bootstrap 95% 구간, 10,000회):

| 정책 | 평균 차이 | 95% 구간 | 승/무/패 |
|---|---:|---|---|
| linear | +7.7 | [+4.7, +10.6] | 6/0/0 |
| cem | +7.1 | [+4.2, +9.7] | 6/0/0 |
| es | +7.3 | [+4.5, +9.9] | 6/0/0 |
| bc | +6.7 | [+3.2, +10.0] | 6/0/0 |

정책: `verify` = Team WES (sched_verify); `linear` = Linear HEURISTIC (ES/CEM/BC start); `cem` = CEM (27 days, 2 iters); `es` = ES (27 days, 2 iters); `bc` = BC (imitates linear)

