# 부하가 있는 1시간 처리량 실험 규약 v4

작성일: 2026-11-29. 이 문서는 기존 100유닛 v3 실험을 대체하는 팀 공통 규칙이다. 목표는 **1시간 동안 로봇이 올바른 물건을 출고 칸에 몇 개 놓는가**이다. v3의 100유닛 CEM 가중치와 결과를 v4의 학습·검증·시험 결과로 합치지 않는다.

## 1. 입력과 물리 규칙

| 항목 | 고정 규칙 |
|---|---|
| 날짜 분할 | [`split_v4.json`](../experiments/split_v4.json)의 학습 130일, 검증 24일, 시험 24일. 기존 v3의 검증·시험 날짜를 보존하고, 100유닛 상한 때문에 제외됐던 7일은 학습에 추가했다. 세 집합은 날짜 단위로 겹치지 않는다. |
| 주문 부하 | 원본 날짜의 **전체 SKU·전체 주문·전체 수량**을 사용한다. `target_units=0`, `order_sample=1`, `max_line_qty=0`. 100유닛이나 다른 고정 수량으로 잘라내지 않는다. 원본 웨이브 간격을 시작 30초부터 에피소드 앞 60%인 36분 안으로 압축하고 추가 최소 간격은 0초다. 날짜별 주문량과 압축률을 기록한다. |
| 기간과 로봇 | 날짜마다 재고를 새로 만들고 3600초 관찰한다. 운반 로봇 8대, 동일 속도·작업 시간·창고 크기를 정책 간 고정한다. |
| 위치 다양성 | 날짜·시드로 초기 선반 슬롯을 섞는다(`stock_layout=day_random`). 합성 출고 구역을 날짜·시드로 순열 배치한다(`rotate_regions_by_day=true`). 입고 물건의 선반 목적지는 WES가 그 날짜의 점유 상태와 SKU에 따라 선택한다. 같은 날짜·시드에서는 모든 정책이 같은 초기 위치와 출고 구역을 본다. |
| 입고 | 주문 수요를 바탕으로 만든 **합성 입고**다. 트럭 수·도착 시각·컨베이어·버퍼·선반의 제약은 그대로 적용한다. 실제 신발 데이터에 입고 시각이나 실재고가 있었다고 주장하지 않는다. |
| 출고 트럭 | 각 구역의 **출고 레인 8칸이 전부 찼을 때만** 적재 15초 후 출발한다. 정시 출발·주문 마감은 없다(`cutoff_period_s=0`). 출발 뒤 180초 후 복귀한다. 종료 시 일부만 찬 레인의 물건은 처리 완료로 세되, 실제 트럭 출고 수량에는 넣지 않는다. |
| 오류 | 무오류: 초기 기록 오류 0, `record_slip_p=0`. 오류: 초기 오류 0.065, `mix=mixed`, `record_slip_p=0.01`. 오류율은 실측값이 아닌 팀의 실험 조건이다. 로봇이 지시받은 칸과 다른 칸에 실제로 놓는 동작은 없다. |

## 2. 지표와 비교

- **주 지표:** `research_metrics.units_processed`. PICK 작업이 완료되어 실제 물건이 출고 칸에 놓이고, 물건 SKU가 작업의 기대 SKU와 일치한 개수다. 클수록 좋다. 종료 시 트럭이 아직 떠나지 않아도 포함한다. 주문 물량이 날짜마다 다르므로 같은 날짜·시드·오류 조건의 정책끼리 **처리 개수 차이**를 먼저 계산한다.
- **정확성:** `research_metrics.mis_processed`와 `mis_shipped`를 함께 보고한다. 잘못된 물건을 출고 칸에 놓은 정책을 처리 개수만으로 승자로 선언하지 않는다. 두 지표가 0인지 확인한다.
- **보조 지표:** 처리 대기 적분 `unit_processing_backlog_auc_s`, 종료 시 미처리 유닛 `unit_processing_backlog_at_end`, 출고 트럭이 실제 떠난 `units_shipped`, 종료 시 레인에 남은 수량, 로봇 가동률, 입고·버퍼·선반 점유, 거리, 주문 완료 시간. `units_processed`와 `units_shipped`를 혼용하지 않는다. 출고량은 8칸 단위 출발 규칙의 영향을 받는다.
- **대조군:** 팀 WES `sched_verify`, 헝가리안 `sched_hungarian`, 동일 v4 데이터로 다시 학습한 **기존 CEM** `sched_learned`와 팀의 **신규 CEM**. 기존 v3 CEM 가중치를 v4 대조군으로 쓰지 않는다. 신규 CEM의 모델 정의가 정해지면 버전·커밋·탐색 공간을 manifest에 고정한다.
- **학습 예산:** 기존 CEM과 신규 CEM은 학습 날짜, 시나리오, 평가 횟수, 로봇 수, 정책 선택 절차를 같게 한다. 기본안은 CEM 반복 15, 모집단 24, 우수 후보 6, 후보당 배치 24, 독립 난수 0·1·2다. 기존 CEM의 목표는 `--cost throughput`이며 비용은 `-units_processed + 10000 × mis_processed`다. 계산 시간이 달라 예산을 조정하면 두 방법에 동일하게 적용하고 시험 전에 기록한다.
- **선택·추론:** 검증 24일로 후보를 고르고, 시험 24일은 모든 규칙을 고정한 후 한 번만 연다. 주 비교는 신규 CEM 대 기존 CEM이다. WES·헝가리안 비교도 보고하되, 시험 결과를 보고 오류율이나 부하를 바꾸지 않는다. 날짜를 군집으로 묶은 짝지은 차이와 95% 부트스트랩 구간을 보고한다.

## 3. 실행 순서와 중단 기준

1. 모든 정책의 코드 커밋을 고정한다. `split_v4.json` 및 실행 시나리오의 SHA-256, 생성기 인수, Webots 버전, 가중치 경로·해시, 난수를 `manifest.json`에 기록한다.
2. 학습 입력만 생성한다. 예: `python tools/make_day_split.py experiments/split_v4.json --parts train --levels 0 --slip-p 0 --out logs/v4_nominal`. 오류 입력은 `--levels 0.065 --mix mixed --slip-p 0.01 --out logs/v4_errors`로 별도 생성한다. 검증·시험 폴더를 학습 명령에 전달하지 않는다. `train_assign.py --test`도 학습 중에는 쓰지 않는다.
3. 전 날짜 대량 실행 전에 학습 날짜의 낮은·중간·높은 원본 주문량 사례로 생성과 단일 실행을 점검한다. **고정 수량 상한으로 해결하지 않는다.** `released_units`, `initial_stock_units`, `inbound_cartons_within_horizon`, `unservable_units_lower_bound`, 처리 수, 로봇 가동률, 버퍼 정체를 기록한다. 입고 병목 때문에 로봇이 쉬는 사례는 로봇 배정 정책의 처리 능력으로 해석하지 않는다.
4. 학습 예: `python tools/train_assign.py --train 'logs/v4_nominal/train/*.json' 'logs/v4_errors/train/*.json' --cost throughput --iters 15 --pop 24 --elite 6 --batch 24 --robots 8 --rng 0 --out models/cem_v4_existing_r0.json`. `--rng`와 출력 경로를 1·2로 바꿔 반복한다. 신규 CEM도 같은 입력과 평가 예산으로 학습한다.
5. 검증 시나리오를 생성해 동일 날짜·시드·오류 조건을 Webots에서 정책별로 짝지어 평가한다. 후보를 고정한 다음 시험 시나리오를 생성·평가한다. 경량 시뮬레이터와 Webots의 정책 순위가 과거에 뒤집힌 적이 있으므로 최종 우열은 Webots로 판단한다.
6. 각 실행 후 `duration_s=3600`, 모든 원본 주문 투입, 정책별 동일 시나리오 해시, 레인 만차 출발, 정시 출발 0건, `units_processed ≤ units_released`, 오류 건수와 종료 시 잔여 작업을 확인한다. 실패나 미완료 날짜를 임의로 제외하지 않는다.

## 4. 해석의 범위

이 실험은 실제 날짜의 주문을 **1시간 안으로 압축한 합성 창고 부하**다. 1시간 실제 창고 처리량이나 실측 입고 패턴으로 부르지 않는다. 원본 하루 주문량이 로봇·선반·입고 용량을 크게 넘을 수 있으므로 처리량뿐 아니라 가동률·공급 병목을 함께 보고한다. v3의 100유닛 실험은 저부하 파일럿으로만 남긴다.

## 5. 참고한 실험 원칙

- [de Boer et al., *A Tutorial on the Cross-Entropy Method* (2005)](https://ris.utwente.nl/ws/portalfiles/portal/6700787/fulltext.pdf): CEM의 후보 추출·우수 후보 갱신 절차. 우리의 15/24/6 예산 자체의 근거는 아니다.
- [Patterson et al., *Empirical Design in Reinforcement Learning* (JMLR 2024)](https://www.jmlr.org/papers/v25/23-0183.html): 대조군·난수·선택 절차와 실험 변경 이력.
- [Agarwal et al., *Deep Reinforcement Learning at the Edge of the Statistical Precipice* (NeurIPS 2021)](https://proceedings.neurips.cc/paper_files/paper/2021/hash/f514cec81cb148559cf475e7426eed5e-Abstract.html): 반복 결과의 불확실성 구간 보고.
- [Choudhury et al., *Dynamic Multi-Robot Task Allocation under Uncertainty and Temporal Constraints* (RSS 2020)](https://www.roboticsproceedings.org/rss16/p068.html): 유한 시간에 끝나지 않은 작업을 결과에 포함.
