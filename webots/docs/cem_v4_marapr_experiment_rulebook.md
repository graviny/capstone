# 부하 1시간 처리량 실험 규약 v4-MA (3·4월 축소판)

작성일: 2026-11-29. [`cem_v4_experiment_rulebook.md`](cem_v4_experiment_rulebook.md)(v4)를 계산 시간 때문에 줄인 팀 실행 규칙이다. 물리 규칙, 입력 생성기, 지표 정의는 v4와 같다. 이 문서에 적은 항목만 v4와 다르다. v4-MA 결과를 v4 전체(178일) 결과나 v3 100유닛 결과와 합치지 않는다.

**질문:** 로봇 배정을 Hungarian 매칭으로 하는 CEM(신규)이 점수순으로 하나씩 배정하는 CEM(기존)보다 부하가 걸린 1시간 동안 올바른 물건을 출고 칸에 더 많이 놓는가.

## 1. v4와 달라진 점

| 항목 | v4 | v4-MA |
|---|---|---|
| 날짜 | 학습 130일, 검증 24일, 시험 24일 | 2023년 3·4월의 원본 날짜 33일을 날짜순으로 앞 27일 학습, 다음 3일 검증, 마지막 3일 시험 ([`split_v4_marapr.json`](../experiments/split_v4_marapr.json)) |
| 오류 조건 | 무오류, 오류 | **오류만**: 초기 기록 오류 0.065, `mix=mixed`, `record_slip_p=0.01` |
| 비교 정책 | 팀 WES `sched_verify`, 헝가리안, 기존 CEM, 신규 CEM | 헝가리안 `sched_hungarian`(H), 기존 CEM `sched_learned`(CEM), 신규 CEM `sched_learned_hungarian`(HCEM). `sched_verify`는 제외한다. |
| CEM 예산 | 반복 15, 후보 24, 우수 6, 배치 24, 난수 0·1·2 | **반복 10, 후보 24, 우수 6, 배치 12, 난수 0만**. 두 CEM에 같게 적용한다. |
| 검증의 역할 | 후보 선택 | 방법마다 정책이 하나뿐이라 고를 것이 없다. 검증은 시험을 열기 전 Webots 점검(실행 점검 통과, 오출고 0, 비정상 정지 없음)이다. |
| 추론 | 날짜 군집 부트스트랩 95% 구간 | 시험이 3일이라 구간을 믿을 수 없다. **날짜별 차이와 평균만** 보고하고 유의성은 주장하지 않는다. |

날짜는 학습·검증·시험이 날짜 단위로 겹치지 않는다. 날짜순 분할이라 시험이 가장 늦은 날짜다.

## 2. 고정 규칙

| 항목 | 규칙 |
|---|---|
| 입력 | v4 생성기 그대로(`split_v4_marapr.json`의 `generator`는 `split_v4.json`과 같다). 전체 주문·전체 수량, 앞 36분 안으로 압축, `stock_layout=day_random`, `rotate_regions_by_day=true`, 레인 8칸 만차 출발, 정시 출발 없음, 트럭 복귀 180초. |
| 시드 | 학습 42, 검증 43, 시험 54(`make_day_split.py` 기본값). 같은 날짜·시드는 모든 정책이 같은 시나리오를 본다. |
| 로봇·시간 | 운반 로봇 8대, 3600초. |
| 공통 설정 | `WES_MODULE=wes_runner`, `VERIFY_POLICY=event`, 다른 `VERIFY_*`는 설정하지 않는다. HCEM은 `ASSIGN_MATCH_ROWS`를 설정하지 않는다(기본 `all`). |
| 학습 비용 | `--cost throughput`: `-units_processed + 10000 × mis_processed`. |
| 주 지표 | `research_metrics.units_processed`(클수록 좋음). 같은 날짜의 정책끼리 처리 개수 차이를 먼저 계산한다. |
| 정확성 | `mis_processed`와 `mis_shipped`가 0이어야 한다. 0이 아닌 정책은 처리 개수로 승자로 쓰지 않는다. |
| 최종 판단 | Webots 결과만 쓴다. 경량 시뮬레이터는 학습과 점검에만 쓴다. |

## 3. 실행 순서

1. 학습 입력: `python tools/make_day_split.py experiments/split_v4_marapr.json --parts train --levels 0.065 --mix mixed --slip-p 0.01 --out logs/v4_errors`, 점검 `python tools/v4_check_inputs.py --split experiments/split_v4_marapr.json --parts train --cond errors`.
2. 부하 점검(v4 §3.3): 학습 날짜마다 경량 시뮬레이터 1회로 `released_units`, 공급량, 처리 수, 로봇 가동률을 기록한다.
3. 학습(차례로):
   - 기존 CEM: `python tools/train_assign.py --train logs/v4_errors/train/*.json --cost throughput --iters 10 --pop 24 --elite 6 --batch 12 --robots 8 --rng 0 --out models/cem_v4_existing_r0.json`
   - 신규 CEM: 같은 명령에 `--assign hungarian --out models/hcem_v4_r0.json`
   - `--test`, `--report`는 쓰지 않는다. 명령, 반복별 비용·가중치, 모델 SHA-256을 `logs/v4/manifest_train.json`에 남긴다.
4. 검증 입력을 만들고 점검한 뒤(`--parts validation`), Webots 검증: `python tools/webots_v4.py validation --split experiments/split_v4_marapr.json --cond errors --methods H cem_v4_existing_r0 hcem_v4_r0`. 실행마다 v4 §3.6 점검을 통과해야 한다.
5. 검증에서 문제가 없으면 규칙·코드·가중치를 고정하고 시험 입력을 만든 뒤 한 번만 연다: `V4_OPEN_TEST=1 python tools/webots_v4.py test --split experiments/split_v4_marapr.json --cond errors --methods H cem_v4_existing_r0 hcem_v4_r0`.
6. 비교: `python tools/v4_compare.py test --methods H cem_v4_existing_r0 hcem_v4_r0 --ref H --pair hcem_v4_r0=cem_v4_existing_r0 --out logs/v4/test_compare.json`.

시험 결과를 본 뒤 예산·날짜·오류 조건·정책을 바꾸면 새 버전으로 기록하고, 이 시험 결과는 더 이상 미관측 시험 결과가 아니다. 실패하거나 미완료된 날짜를 임의로 빼지 않는다.

## 4. 보고

- 날짜별: 세 정책의 `units_processed`, `mis_processed`, `mis_shipped`, 종료 시 미처리 유닛, 실제 출고 `units_shipped`, 주입된 기록 오류 수.
- 주 비교: HCEM − CEM의 날짜별 처리 개수 차이와 평균. 보조 비교: HCEM − H, CEM − H.
- 날짜별 부하 맥락: 원본 주문 유닛, 공급 상한(초기 재고 + 입고), 가장 큰 출고 구역의 비중, 로봇 가동률.
- 정책마다 학습은 한 번(난수 0)이다. 결론은 "이번에 학습한 두 정책 사이의 차이"로 쓰고, 학습 방법 일반의 우열로 쓰지 않는다.

## 5. 알려진 한계

- **트럭 한도:** 레인 만차 출발과 180초 복귀 때문에 출고 구역 하나는 1시간에 약 150개까지만 처리된다(196초마다 8개). 주문이 한 구역에 몰린 날(학습 3/9, 3/16, 3/17, 3/22, 3/27. 3/17과 3/27은 하루 주문이 1건)은 로봇이 아니라 트럭이 처리량을 정한다. 원본 기준 구역 최대 비중은 검증 4/21 0.39, 4/24 0.44, 4/25 0.71, 시험 4/26 0.44, 4/27 0.59, 4/28 0.32다.
- **공급 한도:** 초기 재고 최대 96개와 입고 최대 360상자로 하루 공급 상한이 456개다. 학습 27일 중 22일은 주문이 공급을 넘는다. SKU가 많은 날은 주문 SKU 대부분이 선반에 없어 로봇이 쉰다.
- 이 두 경우는 배정 정책의 처리 능력으로 해석하지 않는다(v4 §3.3). 위 날짜도 빼지 않고 포함하며, 정책 간 차이가 작게 나오는 날로 보고한다.
- 시험 3일 × 1조건 = 시나리오 3개다. 통계적 일반화가 아니라 사례 비교다.
- 합성 부하(원본 하루 주문을 1시간으로 압축)이며, 실측 창고 처리량이 아니다.
