# 공급 정책 WES: 실제 차량 통합용 정리

브랜치 `experiment/cross-dock-20261213`. 자세한 실험 과정은 `docs/supply_optimization_worklog.md`.
모든 기능은 시나리오 설정의 스위치이고 **기본값은 모두 꺼짐**이다. 다 끄면 기존 WES와 결과가 같다(`tools/crossdock_baseline.py` 6/6 동일).

## 1. 구조: 무엇을 가져가면 되나

WES는 감독(supervisor)이 부르는 인터페이스 하나다. 실제 차량 쪽 브리지가 Webots 감독과 같은 역할만 하면 된다.

| 파일 | 역할 |
|---|---|
| `lib/wes_runner.py` | WES 본체. `on_event(ev)`, `decide(t, robots)`. 결정은 WMS 검사를 통과한 것만 로봇에 간다 |
| `lib/wms.py` (+ `wms_queries.py`) | Mock WMS: 재고 기록·작업·예약·결정 검사 |
| `lib/sched_supply.py` | 배정: `Scheduler`(헝가리안), `LearnedFlow`(논문 CEM 점수) |
| `lib/sched_supply_webots.py` | `SUPPLY_POLICY=A`(CEM, `ASSIGN_WEIGHTS` 필요) / `B`(헝가리안), 확인 작업 기한 600 s |
| `lib/supply_costs.py`, `supply_policies.py`, `crossdock_transfer.py`, `pick_recovery.py` | 동적 직접 출고 판단·전환 |
| `lib/look_rule.py` | 확인 생략 규칙 |
| `controllers/supervisor/supervisor.py` | Webots 쪽 브리지(참고 구현): 로봇 메시지 ↔ WES |
| `controllers/agent/agent.py` | Webots 로봇 쪽(참고 구현): 새 메시지 처리 |

실행 환경 변수(Webots 기준): `WES_MODULE=wes_runner WES_SCHEDULER=sched_supply_webots SUPPLY_POLICY=B VERIFY_POLICY=event`. scipy 필요.

## 2. 넣을 것: 배정 + 지나가며 읽기 + 동적 직접 출고 + 확인 생략

배정은 둘 중 하나를 고르고, 그 위 설정(아래 JSON)은 같다.

| 배정 | 환경 변수 | 예약 날짜, 팀 기본 WES 대비 처리량 4/8/14/32대 |
|---|---|---|
| 헝가리안 (공식 최종) | `SUPPLY_POLICY=B` | 원래 +11.0/+10.8/+7.0/+1.0%, 완화 +12.3/+15.0/+11.7/+8.4% |
| 논문 CEM (참고) | `SUPPLY_POLICY=A ASSIGN_WEIGHTS=models/assign_weights_fault_large_cem_r0.json` | 원래 +10.5/+10.7/+7.0/+0.8%, 완화 +12.0/+14.9/+11.7/+8.0% |

두 배정의 차이는 0.5%p 이내다. 헝가리안은 학습 파일이 필요 없고, 이 조합은 Webots에서도 확인했다(CEM + 읽기 조합은 LiteSim에서만 실행).

scenario.json 최상위 키(Webots 기준, `tools/webots_supply.py`가 이렇게 만든다):

```json
"passive_reads": true, "look_skip": "confirmed_lane",
"passive_skip_reserved": true,
"dynamic_cross_dock": true, "dynamic_cross_dock_transit": true,
"dynamic_cross_dock_buffer": true, "dynamic_risk_cost": true, "dynamic_putaway_credit": true
```

(LiteSim 실험 설정에서는 `sim: {"passive": "report", "look_skip": "confirmed_lane"}` + `wms: {...}`로 나뉘어 있다.)

주의: 평가 조건은 지나가며 읽기 연구(bound-study)의 조건(초기 기록 오류 mixed 6.5% / hidden 20%, 트럭 24상자)이다. 논문 CEM의 학습 조건과 다르다.

## 3. 기능별 정리: 로봇에 필요한 것

| 기능 (스위치) | 효과 (예약 날짜/검증) | Webots | 실제 로봇에 필요한 것 |
|---|---|---|---|
| 지나가며 읽기 `passive=report` | 가장 꾸준함: 처리량 +0.4~4.2%p, 기록 오류 −82~95% | 기존 지원 | 주행 중 카메라로 선반 라벨을 읽어 `OBSERVATION_RESULT`(source `passive`)로 보고. 이 브랜치 이전부터 있던 기능 |
| 동적 직접 출고: 버퍼 출발 `dynamic_cross_dock` | 운반 중 전환과 합쳐 +1.5~7%p (완화 8대 이상에서 큼) | 지원 | **없음**. 버퍼에서 출고 레인으로 가는 보통 PICK이다 |
| 동적 직접 출고: 운반 중 전환 `dynamic_cross_dock_transit` | 직접 출고 이득의 대부분 | 지원 (이번에 이식) | 상자를 들고 가는 중 `CROSSDOCK` 결정을 받으면 목적지를 출고 레인으로 바꿈. 들고 있는 상자·작업 ID·단계가 맞지 않으면 `TASK_FAILED`(reason `CROSSDOCK_STALE`). 단계 확인을 위해 도착 시 `STATE` 보고. 어렵다면 이 스위치만 끄면 됨(버퍼 출발은 그대로 동작) |
| 확인 생략 `look_skip=confirmed_lane` | 0~2.2%p (4대에서 큼) | 지원 (이번에 이식) | 칸 도착 시 `LOOK_ASK` 보내고 `LOOK_REPLY ok`면 1 s 정지 확인 없이 **칸을 마주본 즉시** 라벨 대조. passive 필수 |
| 이웃 칸 확인 `onsite_scan` (A용) | 실제 카메라 기준(좌우 2칸, 3.1 s) +0.1~0.5%p | 지원 (이번에 이식) | 출발지 불일치 시 제자리에서 돌아 이웃 칸을 하나씩 읽고 `SCAN` 보고. 효과가 작아 우선순위 낮음 |

## 4. 해봤지만 채택하지 않은 것 (스위치는 남아 있음, 기본 꺼짐)

| 기능 | 결과 | 비고 |
|---|---|---|
| 단순 직접 출고 `cross_dock` | +0~2.3%, 동적보다 작음 | |
| 공유 관측 재계획 `cooperative_replan` | ±0.2% 잡음 | `docs/pick_recovery_results.md` |
| 오류 대응 직접 출고 `recovery_cross_dock` | 실제 발생 0건 | 같은 문서 |
| 적치 순서 `demand_putaway` | global은 −77%(실패), within은 ±0.3% | |
| 수요 기반 적치 위치 `demand_slotting` | +0~2.6% (v1 정책에는 포함) | 3단계 이후 기준선에서 빠짐 |
| 트럭 안 하역 순서 `demand_inbound` | 최선 아님 | 트럭 안 임의 상자 접근 가정 |
| 마당 트럭 선택 `demand_yard` | 32대 +8.7%였지만 환경(데이터) 효과로 판단해 제외 | LiteSim 전용, Webots 거부 |
| 짐 구간 비용 `cycle`, 레인 채움 할인 `lane` (`lib/flow_costs.py`) | −1.9~+0.8%, 실패 | |
| 유휴 순찰 `patrol` | 이득 없음 (A 32대 −2.6%) | 기존 기능 |

## 5. 통합 시 주의

- 결정은 WMS가 검사해서 통과한 것만 로봇에 간다. 로봇 쪽 상태 보고(holding, 단계, 위치)가 늦거나 틀리면 거부가 늘 뿐 잘못 출고되지는 않도록 되어 있다(전 실험 오출고 0).
- 실제 차량의 이동·하역 시간은 시뮬레이터 설정(`nav.speed_mps`, `perception.look_s`, 벨트·트럭 값)과 다르다. 동적 직접 출고의 비용 비교가 이 값들을 쓰므로 실제 값으로 맞춰야 한다.
- 원래 물리(벨트 0.25 m/s, 하역 3 s, 트럭 적재 15 s, 복귀 180 s)는 설계값이지 측정값이 아니다. 실제 설비 값으로 바꾸면 이득 크기가 달라진다.
- 팀원 연구 범위(묶음 피킹, 레인 예약, 작업 연결, 유휴 위치, 동적 재배정)는 건드리지 않았다.
