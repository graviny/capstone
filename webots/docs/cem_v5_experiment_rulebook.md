# CEM v5 실험 규칙서: 이동 대기 시간

v4(처리 개수, 전체 부하)의 결과에서 처리 개수가 공급 상한과 출고 트럭 주기에 묶여 정책 간 차이가 드러나지 않았다.
v5는 출고 트럭을 병목에서 빼고 부하를 낮춘 뒤, 물건이 옮겨지라는 명령을 받고 옮겨지기까지 기다린 시간을 주 지표로 한다.
정한 날: 2026-12-13. 이 문서의 내용은 시험 결과를 보기 전에 고정한다.

## 1. 시나리오 (experiments/split_v5.json)
- 날짜: 2023-04-28 다음의 주문일 33일, 날짜순. 학습 27일(05-01~06-12), 검증 3일(06-13~15), 시험 3일(06-16, 06-19, 06-20).
  04-26~28은 v4 결과를 들여다봤으므로 쓰지 않는다.
- 부하: `target_units` 350. 학습일 6일의 경량 시뮬레이터에서 Distance-Hungarian이 평균 89%를 처리한 수준
  (250: 100%, 300: 96%, 350: 89%, 375: 87%, 400: 86%). 하루 주문이 350개보다 적은 날은 그날 전량
  (06-02 117개, 06-08 122개, 시험 06-16 143개).
- 주문은 에피소드 앞 60%(36분) 안에 고르게 푼다(v4와 같음).
- 로봇 8대, 모두 0.8 m/s.
- 출고 레인 8칸이 차면 3 s 싣고 출발, 10 s 뒤 복귀(`truck_load` 3, `truck_turnaround` 10). 출고 트럭이 병목이 되지 않게 하는 모델링 가정이다.
- 기록 오류: 시작 시 불일치 6.5%(mixed, err_seed = seed + 1000), 적치 기록 오류 0.01. 시드는 학습 42, 검증 43, 시험 54.
  같은 날짜·시드는 모든 방법이 같은 시나리오(같은 시작 시 오류)를 쓴다. 적치 기록 오류가 실제로 생기는 위치는
  어떤 적치를 하느냐에 따라 정책마다 달라질 수 있다.
- 시나리오 파일: logs/v5_errors/{train,validation,test}/ (tools/make_day_split.py experiments/split_v5.json --levels 0.065 --out logs/v5_errors)

## 2. 지표 (lib/research_metrics.py FlowMetrics.move_times)
- 주 지표 `move_time_mean_s`: 끝난 이동의 대기 시간 평균. 입고와 출고를 한 평균으로 합친다.
  - 입고: 상자가 컨베이어에 오른 시각(INBOUND_ENTERED) -> 그 상자의 적치 완료.
  - 출고: 주문 품목이 풀린 시각 -> 그 주문·SKU의 올바른 피킹이 끝나 출고 칸에 놓인 시각(먼저 풀린 단위부터 짝지음).
  - 랙에 놓여 있던 시간은 세지 않는다. 3600 s까지 끝나지 않은 이동은 평균에서 빼고 개수를 따로 보고한다.
- 함께 보고: 입고·출고 평균 각각, 끝난 수와 끝나지 않은 수, 처리 개수(units_processed), 오처리, 오출고.
- 처리 개수 하한: 같은 시나리오에서 Distance-Hungarian 처리 개수의 98% 이상.

## 3. 방법
- Distance-Hungarian(sched_hungarian), Greedy-CEM(sched_learned), Hungarian-CEM(sched_learned_hungarian).
- 세 방법 모두 동적 할당(ASSIGN_DYNAMIC=1, sched_learned.Assign.release_en_route): 아직 물건을 집지 않고 이동 중인
  로봇의 작업을, 그 방법 자신의 짝 점수로 더 나은 작업(로봇 쪽) 또는 더 나은 유휴 로봇(작업 쪽)이 0.3 이상 앞서면
  돌려놓는다(REASSIGN). 출발 칸까지 2 m 이상 남은 경우만, 작업당 한 번만, 1 s마다 확인한다.
  Distance-Hungarian의 짝 점수는 -거리/10.

## 4. 학습 (tools/train_assign.py)
- `--cost move --dynamic`, 반복 15, 후보 24, 상위 6, 배치 12, rng 0, 경량 시뮬레이터.
- 비용 = move_time_mean_s + 10000 x 오처리 + 1000 x max(0, 0.98 x Distance-Hungarian 처리 개수 - 처리 개수).
  Distance-Hungarian은 같은 배치의 같은 (시나리오, 시드)에서 함께 돌린다.
- 출력: models/cem_v5_r0.json(탐욕), models/hcem_v5_r0.json(헝가리안). 로그: logs/v5/_train_*.txt

## 5. 평가 (Webots)
- `python tools/webots_v4.py {validation|test} --protocol v5 --split experiments/split_v5.json --cond errors --methods H cem_v5_r0 hcem_v5_r0`
- 검증은 실행 점검(완료, 주문 투입, 시나리오 일치, 오처리 0)에만 쓴다. 시험은 코드·가중치를 고정한 뒤 `V4_OPEN_TEST=1`로 한 번 연다.
- 결과 표에는 날짜·방법마다 주 지표, 입고·출고 평균, 끝나지 않은 수, 처리 개수, 오처리를 넣는다.
