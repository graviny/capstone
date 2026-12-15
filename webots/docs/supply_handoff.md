# 공급 정책 WES: 실제 차량 통합용 정리

브랜치 `experiment/cross-dock-20261213`. 넣을 것은 아래 하나의 조합이다.

**배정(헝가리안 또는 CEM) + 지나가며 읽기 + 동적 직접 출고 + 확인 생략**

모든 기능은 scenario.json 스위치이고 기본값은 꺼짐이다. 다 끄면 기존 WES와 결과가 같다.

## 1. 배정: 둘 중 하나

| 배정 | 환경 변수 | 예약 날짜 25일, 팀 기본 WES 대비 처리량 4/8/14/32대 |
|---|---|---|
| 헝가리안 | `SUPPLY_POLICY=B` | 원래 물리 +11.0/+10.8/+7.0/+1.0%, 완화 물리 +12.3/+15.0/+11.7/+8.4% |
| 논문 CEM | `SUPPLY_POLICY=A ASSIGN_WEIGHTS=models/assign_weights_fault_large_cem_r0.json` | 원래 물리 +10.5/+10.7/+7.0/+0.8%, 완화 물리 +12.0/+14.9/+11.7/+8.0% |

- 위 숫자는 아래 세 기능을 모두 켠 결과다. 두 배정의 차이는 0.5%p 이내다.
- 헝가리안은 학습 파일이 필요 없고 Webots에서도 확인했다. CEM 조합은 LiteSim에서만 실행했다.
- 공통 환경 변수: `WES_MODULE=wes_runner WES_SCHEDULER=sched_supply_webots VERIFY_POLICY=event`. scipy 필요.

## 2. 켤 스위치 (scenario.json 최상위)

```json
"passive_reads": true,
"dynamic_cross_dock": true,
"dynamic_cross_dock_transit": true,
"look_skip": "confirmed_lane"
```

## 3. 기능별: 하는 일과 로봇에 필요한 것

| 기능 | 하는 일 | 실제 로봇에 필요한 것 |
|---|---|---|
| 지나가며 읽기 `passive_reads` | 주행 중 옆 선반 라벨을 읽어 WMS 기록을 바로잡음. 기록 오류 82~95% 감소 | 카메라로 라벨을 읽어 `OBSERVATION_RESULT`(source `passive`)로 보고 |
| 동적 직접 출고 `dynamic_cross_dock` | 입고 버퍼 상자를 기다리는 주문이 있으면, 선반에 넣지 않고 출고 레인으로 바로 보냄(선반에서 꺼내는 것보다 쌀 때) | 없음. 버퍼 → 출고 레인으로 가는 보통 PICK이다 |
| 운반 중 전환 `dynamic_cross_dock_transit` | 상자를 들고 선반으로 가던 로봇의 목적지를 출고 레인으로 바꿈. 직접 출고 이득의 대부분 | `CROSSDOCK` 결정을 받으면 목적지 변경. 들고 있는 상자·작업 ID·단계가 안 맞으면 `TASK_FAILED`(reason `CROSSDOCK_STALE`). 칸 앞 도착 시 `STATE` 보고 |
| 확인 생략 `look_skip: "confirmed_lane"` | 칸 도착 후 1초 정지 확인을, 기록이 최근 확인됐거나 빈 출고 레인이면 건너뜀. 라벨 대조는 그대로 함 | 도착 시 `LOOK_ASK` 전송, `LOOK_REPLY ok`면 칸을 마주본 즉시 대조. 지나가며 읽기 필수 |

## 4. 관련 파일

| 파일 | 역할 |
|---|---|
| `lib/wes_runner.py` | WES 본체: `on_event(ev)`, `decide(t, robots)`. WMS 검사를 통과한 결정만 로봇에 간다 |
| `lib/wms.py`, `lib/wms_queries.py` | Mock WMS: 재고 기록·작업·결정 검사 |
| `lib/sched_supply.py`, `lib/sched_supply_webots.py` | 배정(헝가리안 `Scheduler`, CEM `LearnedFlow`) |
| `lib/supply_costs.py`, `lib/supply_policies.py`, `lib/crossdock_transfer.py`, `lib/pick_recovery.py` | 동적 직접 출고 판단, 운반 중 전환 |
| `lib/look_rule.py` | 확인 생략 규칙 |
| `controllers/supervisor/supervisor.py` | 참고 구현: 로봇 메시지 ↔ WES 연결 (실제 차량 쪽 코드가 이 역할을 해야 함) |
| `controllers/agent/agent.py` | 참고 구현: 로봇 쪽 `CROSSDOCK`, `LOOK_REPLY`, 지나가며 읽기 처리 |

## 5. 통합 순서와 주의

1. 스위치를 모두 끈 채로 붙여 기존처럼 도는지 확인.
2. `dynamic_cross_dock`(로봇 수정 없음) → `passive_reads` → `dynamic_cross_dock_transit` → `look_skip` 순서로 하나씩 켬.
- 동적 직접 출고는 이동 속도(`nav.speed_mps`), 확인 시간(`perception.look_s`), 벨트·트럭 값으로 비용을 계산하므로 실제 차량 값으로 맞춘다.
- 상태 보고가 틀리거나 늦으면 결정이 거부될 뿐 잘못 출고되지 않는다(전 실험 오출고 0).
- 평가 조건은 지나가며 읽기 연구(bound-study)의 조건(초기 기록 오류 mixed 6.5% / hidden 20%, 트럭 24상자)이다.
