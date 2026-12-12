# 직접 출고 실험 설계 (2026-12-13)

설정: [`experiments/crossdock_study.json`](../experiments/crossdock_study.json). 기준: `origin/experiment/bound-study-20261130`의 `2d745cd`. 이 문서와 설계 파일은 비교 실행 전에 고정한다.

## 기능과 질문

`cross_dock=false`가 기본값이다. 켜면 기록상 선반에 해당 SKU가 없고, 식별된 상자가 buffer에 있고, 해당 SKU의 대기 PICK이 있으며, 그 주문 지역의 레인에 빈칸이 있을 때 buffer에서 레인으로 바로 PICK한다. 버퍼 상자의 아직 배정되지 않은 PUTAWAY는 취소하고 목적지 선반 예약을 해제한다. PICK이 여러 개면 마감, 생성 시각, 대기열 순서로 고른다. 배정된 PUTAWAY는 그대로 둔다. 잘못된 라벨을 본 버퍼 상자는 입고 후속 작업으로 되돌린다. 이 규칙은 WMS 기록만 사용한다. PICK 완료 한 번만 `units_processed` 한 개로 센다.

질문은 같은 주문·입고 시나리오에서 직접 출고가 운반 작업 한 번을 줄여 처리량을 올리는지, 그리고 이득이 합성 초기 재고·입고 시각에 민감한지다.

## 입력과 비교

- 날짜: `split_probe_v3.json`의 32일. 3·4월 33일 분할을 섞지 않는다.
- 정책: team, H, probe v4 `learned_info_mu20`. 모두 지나가며 읽기 보고(`passive=report`), 확인 기한 600초.
- 칸 6개: 기본 8대, large 8대, large 14대 × mixed 6.5% 오류, hidden 20% 오류. 작업 중 기록 오류 1%를 포함한다. large는 probe v4의 제약 완화 설정(입고 24상자·최소 간격 60초, 빠른 벨트, 즉시 출고 트럭 복귀)을 따른다.
- 환경 시드 0, 시나리오 생성 시드 42. 직접 출고 끔/켬은 동일한 시나리오 파일을 읽고 `cross_dock` 키만 바꾼다. 시나리오 파일은 `tools/bound_inputs.py --design experiments/crossdock_study.json`으로 생성한다.
- 민감도: `initial_cover` 0.25/0.50/0.75와 `inbound_lead` 120/240/480초를 각각 한 변수씩 바꾼다. 기본을 포함해 조건당 다섯 설정이다. 민감도 결과는 본 판정을 바꾸는 데 사용하지 않는다.
- 관찰: 처리 유닛 수(주), 주문 전체 완료 시간, 마감 놓침, 오처리·오출고, 직접 출고 완료 건수, 로봇 이동 거리, 평균 버퍼 점유. 원본 결과 행의 날짜·시드·시나리오 경로·모델 해시를 함께 보관한다.

## 판정 규칙

동일 날짜·정책의 켬−끔 차이를 짝짓는다. 각 칸에서 세 정책의 처리 유닛을 합쳐 `100 × Σ(켬−끔)/Σ끔`을 이득률로 한다. 날짜를 군집으로 묶어 10,000회 복원 추출한 이득률의 95% 백분위 구간을 계산한다(난수 시드 20261213). 승률은 처리량이 동률이 아닌 날짜·정책 쌍에서 켬이 이긴 비율이다.

한 칸은 **이득률 5% 이상, 구간 하한 > 0, 승률 2/3 이상, 세 정책 각각에서 오처리·오출고 총합 증가 없음**을 모두 만족해야 통과한다. 32일 × 세 정책의 끔/켬 쌍이 하나라도 빠지면 해당 칸은 미완료로 둔다. 여섯 칸이 모두 완료되고 네 칸 이상 통과하면 단계 2가 통과한다. 통과하지 못하면 단계 3 이후는 진행하지 않는다. 판정 코드는 `tools/crossdock_report.py`다.

## 실행 규모와 순서

기본 판정은 6칸 × 32일 × 3정책 × 끔/켬 = **1,152 에피소드**다. 민감도는 네 추가 설정 × 같은 조합 = **4,608 에피소드**다. 먼저 `smoke`(한 날짜, 36회)로 동작과 입력을 확인한 뒤 `gate`를 실행한다. `gate`가 실패하면 민감도 원인 확인까지만 하고 발전·학습·시험으로 가지 않는다. 전체 실행 시간은 smoke의 회당 실측을 바탕으로 실행 전에 산정한다.

```bash
python tools/bound_inputs.py --design experiments/crossdock_study.json
python tools/bound_study.py --design experiments/crossdock_study.json --profile smoke --workers 4
python tools/bound_study.py --design experiments/crossdock_study.json --profile gate --workers 12
python tools/bound_study.py --design experiments/crossdock_study.json --profile sensitivity --workers 12
```

`bound_study.py`는 중간 결과를 `results/partial/`에 남기고 같은 명령을 다시 실행하면 완료한 회차를 건너뛴다. 결과 묶음은 `results/crossdock_study_<profile>_*.json.gz`이다. 이 연구의 시험 분할 `split_holdout.json`은 단계 2에서 열지 않는다.

## 한계

입고와 초기 재고는 원본 주문을 바탕으로 만든 합성 설정이다. 경량 시뮬레이터는 Webots 혼잡을 그대로 재현하지 않는다. buffer 상자의 실제 라벨이 기록과 다르면 직접 출고가 실패하고 입고 확인·적치로 돌아간다. Webots 소규모 짝짓기 확인은 후속 단계에서 한다.
