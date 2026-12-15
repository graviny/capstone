# 공급 정책 최적화 작업 로그 · 재개용 체크포인트

이 파일은 진행 중인 작업의 원본 기록이다. 유의미한 단계가 끝날 때마다 갱신한다.

## 현재 사용자 지시

- 현재 브랜치에서 세 방법을 독립 구현·성능 비교: ① 수요 기반 입고·적치 순서, ② 동적 직접 출고, ③ 수요 기반 적치 위치.
- 로봇 수가 적은 경우부터 많은 경우까지 측정한다.
- 결과 원인을 분석하고, 근거 있는 수정과 재측정으로 측정 범위에서 가장 좋은 방향을 찾는다. 기존 코드도 필요하면 조금 변경할 수 있다.
- **이번 작업을 커밋하거나 push하지 않는다.** 작업 시작 전 존재한 커밋은 그대로 둔다.
- 묶음 피킹, 레인 예약, 작업 연결, 유휴 위치 제어, 일반 동적 재배정은 다른 팀원 연구로 언급됐다. 이번 공급 정책 연구에서는 고정한다. 단, 이미 들고 선반으로 가던 입고 상자를 기존 PICK으로 바꾸는 전환은 요청한 동적 직접 출고의 일부다.
- 미래 주문 원본과 시뮬레이터 실제 재고를 정책에 사용하지 않는다. 진단의 정적 경로 비교는 별도이며 정책 이득으로 주장하지 않는다.

## 저장소와 변경 상태

- worktree: `/home/misys/capstone/capstone-crossdock`
- 명령 cwd: 위 경로의 `webots/`
- 브랜치: `experiment/cross-dock-20261213`
- 이번 작업 시작 전 HEAD: `df71eb9` (그 전 `f2b6baf`, `df1dd3c`). 이들 커밋은 이번 "커밋하지 마" 지시보다 이전 작업이다.
- 실행 Python: `/tmp/crossdock-venv/bin/python` (pytest, scipy, pillow 설치됨).
- 기본 sandbox shell이 `bwrap: loopback ... Operation not permitted`로 실패해 `exec_command`는 `sandbox_permissions=require_escalated`로 실행했다. 읽기·테스트·로컬 실험·수정은 사용자 승인 범위다.
- 기존 모델·분할·실험 결과 파일을 수정하지 않는다. 새 문서·설정·결과를 추가하고 구현 코드만 고친다.

## 데이터·평가 조건

- `experiments/split_probe_v3.json`의 기존 32일 입력을 사용한다. 3·4월 33일 분할은 섞지 않는다.
- large 시나리오: `logs/crossdock_lrg_mixed_base/train/DATE_s42_l0.065.json`, `logs/crossdock_lrg_hidden_base/train/DATE_s42_l0.2.json`. 기존 `bound_inputs.py`로 생성된 전체 32일 입력이 있다.
- 실험은 동일 large 창고에서 로봇 4·8·14·32대, mixed 6.5%/hidden 20%, 환경 시드 0, 수동 관측 report, 확인 기한 600초, 회당 **3,600 시뮬레이션 초**.
- 모든 비교에서 벨트 speed=1.0/unload=0.5, 출고 load=0/turnaround=0이라는 large 제약 완화 조건을 같이 쓴다. 정책 이득을 얻으려고 후보만 이 값을 바꾸지 않는다.
- 로봇 수는 `bound_study.build_cfg`로 정의를 순환 복제한다. 원래 `robots[:n]`처럼 8대에 막히지 않는다.
- 튜닝에 사용한 날짜: **2023-03-06, 2023-04-21**. 두 날짜 예비 결과만으로 일반화하지 않는다.
- 별도 검증 날짜를 결과 보기 전에 고정: **2023-01-11, 2023-02-13, 2023-05-05, 2023-07-07**. 이 날짜는 과거 프로젝트 연구에는 사용됐으나 이번 공급 정책 튜닝에는 아직 사용하지 않았다. 원래 평가 분할에 있던 04-21은 이미 튜닝에 사용했으므로 새 검증에서 제외한다.
- 예약 시험 25일은 이번 최적화에서 아직 열지 않았다.
- 처리량은 정확한 SKU의 PICK 완료 `units_processed`이며 직접 출고·운반 중 전환도 1개당 1번만 센다. 전체 주문을 다 끝낼 때까지의 makespan을 측정한 실험이 아니다. 주문 시간은 미완료 주문을 종료 시점까지 포함한 지표를 쓴다.

## 구현 파일과 옵션

- `lib/supply_policies.py`: 현재 PENDING PICK - 사용 가능한 선반 재고 - 이미 배정/운반 중인 적치로 SKU별 부족량 계산.
- `lib/sched_supply.py`: 기본 H와 같은 배정. `demand_putaway=true`일 때만 적치 우선순위. `demand_putaway_mode=global`은 적치를 PICK보다도 우선. 기본 `within_putaway`는 기본 H의 PICK/VERIFY 결정·적치 배정 수·로봇 집합을 유지하고 적치 상자만 바꾼다.
- `lib/supply_costs.py`: `dynamic_cross_dock=true`의 선반/버퍼 비용 비교와 운반 중 전환 판단. 선반 출발지 자체는 기본 규칙을 유지해 다른 배정 연구와 분리한다.
- `dynamic_cross_dock_transit=true`: 이미 들고 선반으로 가던 단일 PUTAWAY를 같은 SKU의 기존 PENDING PICK으로 전환. 로봇 보고상 holding 일치·go_dst·기존 작업 ID·빈 지역 레인을 검증한다.
- `lib/crossdock_transfer.py`: `CROSSDOCK` 결정의 검사와 원자적 이전. 기존 PUTAWAY 취소·예약 해제 후 기존 PICK을 IN_PROGRESS로 바꾸며 LPN/출발지 version/주문을 유지한다. 상자나 주문을 새로 생성하지 않는다.
- `lib/lite_sim.py`: CROSSDOCK 실물 이동 및 새 PICK 경로·레인 주문 태그. `controllers/supervisor/supervisor.py`는 운반 중 전환 옵션이면 명시적으로 중단한다. **이 전환은 LiteSim 전용이고 Webots에서 실행 확인하지 않았다.**
- 비용 휴리스틱: 미관측/관측 후 변경 선반 신뢰도 .65, 관측 후 age에 따라 max(.5,1-age/1200). 보정된 실제 확률로 주장하지 않는다. 예상 실패 비용 60초+선반→레인 이동. 버퍼에는 생략되는 적치 이동·취급 비용, 대기 600초에서 최대 15초를 차감한다.
- 원인 분해 스위치: `dynamic_cross_dock_buffer`(기본 true), `dynamic_risk_cost`(true), `dynamic_putaway_credit`(true). transit-only는 buffer=false/transit=true다. 기본값은 원래 동적 정책과 같다.
- `lib/demand_slotting.py`, `demand_slotting=true`: 현재/최근 릴리스된 수요와 관측된 빈칸으로 위치 비용 최소화. buffer→선반 + 수요 가중치×선반→주문 지역 레인 평균거리 + 미확인 빈칸 가산. 새 주문에서 PENDING 적치만 재선택하고 이미 배정된 적치는 바꾸지 않는다.
- 위치 가중치: 현재 수요이면 1+min(부족량,4)/4, 최근 600초 이력만 있으면 .5, 둘 다 없으면 0. `slot_outbound_weight` 기본 1(추가 비교 2), `slot_stale_penalty_m` 기본 3(추가 비교 0). 최근 120초 확인된 빈칸은 위험 가산 0.
- `lib/demand_inbound.py`, `demand_inbound=true`: 현재 도착한 트럭의 WMS ASN과 현재 대기 수요만 사용해 하역할 LPN 선택. BELT에 있는 상자·식별된 미배정 buffer 상자를 중복 공급에서 뺀다. 입고 물량·예정 도착 시각은 고정하고 현재 트럭 내 순서만 바꾼다. **트럭 안 임의 상자 접근이 가능하다는 합성 가정**이다.
- `demand_inbound_ready=true`: 추가로 현재 레인에 빈칸이 있는 지역의 SKU를 우선. 레인 예약 규칙 자체는 바꾸지 않는다.
- `INBOUND_UNLOADED`는 선택한 상자를 BELT로 기록하는 새 관측 이벤트. 이 제어를 켠 경우에만 발생한다. 미래 트럭 ASN은 보지 않는다. 실제 하역·buffer 도착 수는 결과 지표로 기록한다.
- `lib/wms_queries.py`: 같은 상태에서 재고/대기 작업 반복 조회만 재사용하는 내부 인덱스. public WMS version은 바꾸지 않고 예약 epoch로 무효화한다. 정책 이득으로 계산하지 않는다. 기존 순회와 무작위 상태 비교 및 6개 기능 끔 기준선이 일치한다.

## 완료된 비교 1: 세 독립 방법

설계 `experiments/supply_choices_study.json`, 공용 partial `results/partial/supply_choices_v1.jsonl`. 96개 고유 에피소드가 완료됐다. 기준선은 단계 간 재사용한다. 모든 완료 회차에서 실행 오류·오처리·오출고·결정 거부 0.

| 방법 | 4대 | 8대 | 14대 | 32대 |
|---|---:|---:|---:|---:|
| 적치 global 우선(초기 실패 규칙) | -77.163% | -38.509% | -13.945% | -0.925% |
| 적치 내부 순서만 | -0.089% | +0.123% | +0.096% | -0.322% |
| 기존 단순 직접 출고 | -0.089% | +2.341% | +0.430% | -0.121% |
| 동적 직접 출고 | -0.268% | +7.270% | +3.152% | +1.528% |
| 수요 기반 적치 위치 | 0% | +2.588% | +1.337% | +1.367% |

- 첫 global 규칙은 부족 SKU 적치를 PICK보다 먼저 수행해 크게 실패했다. 이 결과를 삭제하지 않았다. 사용자 의도인 적치 순서 효과를 분리하려고 within_putaway를 별도로 추가했다.
- 4대 기준선은 4회 합계 1,121개 PICK/3개 PUTAWAY, 평균 가동률 약 98%. 입고·적치에 바꿀 실제 작업이 거의 없다. global 규칙은 PA를 801개까지 늘려 PICK을 256개로 줄였다.
- 8대 기준선은 PICK 1,623/PA 480, 동적은 PICK 1,741/PA 42. 불필요한 적치 감소가 실제 처리량 증가와 함께 나타났다.
- 32대 기준선은 가동률 약 56%, 동적은 PA 1,907→1,023으로 줄었으나 처리량 증가는 +1.53%. 이미 로봇이 쉬는 시간이 많아 작업 절감이 그대로 처리량으로 바뀌지 않는다.
- 결과 파일:
  - `results/supply_choices_stage1_20261213-131712.json.gz`
  - `results/supply_choices_stage1_within_20261213-132729.json.gz`
  - `results/supply_choices_stage2_20261213-134913.json.gz`
  - `results/supply_choices_stage3_20261213-135330.json.gz`
- stage2의 기존 단순 직접 출고 참조가 느려 동일 정책의 조회 인덱스를 검증하고 남은 6개만 재개했다. 출력·결정 의미는 바꾸지 않았다. 코드 해시 파일은 `results/supply_choices_stage*_sources.json` 및 `results/supply_choices_stage2_query_index_sources.json`.

## 완료된 비교 2: 원인 분해와 결합

`experiments/supply_optimization_study.json`, `results/partial/supply_optimization_v1.jsonl`. 112회 완료: 기존 baseline/full 32회 재사용+80회 추가. 원자료 `results/supply_optimization_ablate_20261213-140110.json.gz`. 오류·오처리·오출고·결정 거부 0.

| 방법 | 4대 | 8대 | 14대 | 32대 |
|---|---:|---:|---:|---:|
| 동적 전체 | -0.268% | +7.270% | +3.152% | +1.528% |
| 운반 중 전환 끔 | -0.268% | +3.142% | +0.334% | +0.201% |
| 신뢰도 오류 비용 가산 끔 | 0% | +7.086% | +2.961% | +1.528% |
| 생략되는 적치 비용 가산 끔 | 0% | +7.024% | +2.961% | +1.528% |
| 운반 중 전환만 | 0% | +7.209% | +3.152% | +1.448% |
| 동적 전체+수요 기반 위치 | -0.268% | +8.256% | +3.629% | +2.332% |

주요 이득 원인은 운반 중 전환이다. 임의 신뢰도 가산을 유지해야만 이득이 나는 것은 아니다. ①은 결합 후보에서 제외하고, ②+③의 단순화와 비용 조정, 새 하역 순서를 후속 비교한다.

4대 별도 진단 `tools/probe_pick_sources.py`, `experiments/pick_source_opportunity.json`: 같은 03-06·H·4대에서 처리량 282, PICK 배정 286개 중 대체 가능한 선반이 있는 경우 1개, 더 짧은 선반 출발 경로 0개. 선택한 경로 합과 최소 대체 경로 합이 같았다. 이는 그 순간의 같은 작업에 대한 기록상·정적 지도 진단으로, 처리량 상한이나 미래 전체 일반화가 아니다. 이 결과를 근거로 선반 출발지 변경을 무작정 추가하지 않았다.

## 현재 실행: 추가 수정 비교

- 설계: `experiments/supply_refinement_study.json`
- 명령: `/tmp/crossdock-venv/bin/python tools/bound_study.py --design experiments/supply_refinement_study.json --profile refine --workers 12`
- 로그: `results/supply_refinement_run.log`
- partial: `results/partial/supply_refinement_v1.jsonl`
- 예상 규모: 144회 중 기존 combined 16회 재사용, 새 실행 128회. 기준선은 실제 하역량 지표를 얻기 위해 새로 실행한다.
- 모드: baseline, combined(이전 동적 전체+위치), riskless_slot, transit_slot, slot_strong, slot_no_fresh, inbound_only, inbound_combined, inbound_ready_combined.
- 같은 4/8/14/32대×mixed/hidden×튜닝 2일이다.
- `slot_strong`은 outbound weight 2, `slot_no_fresh`는 빈칸 위험 가산 0. 나머지는 원래 1과 3을 유지한다.
- `riskless_slot`은 동적 오류 비용 가산만 제거. `transit_slot`은 버퍼에서 새로 PICK을 시작하는 선택을 제거하고 운반 중 전환+수요 위치만 남긴다.
- 하역 후보는 ①의 범위를 PICK 우선권 경쟁이 아니라 현재 트럭 내 순서로 바꿔 본 것이다. 추가 SKU 접근 시간이 현재 모델에 없으므로 이것이 최선이면 접근 추가 비용 민감도(예: 재정렬 시 2초/5초)를 확인하는 것이 논리적인 다음 단계다. **이 민감도는 아직 구현·실행하지 않았다.**
- 이 회차는 정책 코드를 바꾸지 않고 완료까지 기다린다. 추가 수정은 실행 단계를 나눠 기록한다.
- 실행 중 소스 해시: `results/supply_refinement_execution_sources.json`.

## 다음 순서

1. 현재 refinement가 모두 끝났는지 프로세스·로그·partial·결과 묶음을 확인한다. 미완료/오류를 버리고 완료로 보고하지 않는다.
2. 모드별 처리량·최악 차량 수·이동거리·적치/전환·실제 하역량·오류를 분석한다.
3. 하역 순서가 최선이면 임의 접근 무료 가정에만 매달린 결과인지 추가 접근 비용 민감도를 검토한다. 필요할 때 새 설계와 별도 프로필로 고정 후 실행한다.
4. 튜닝 날짜에서 안전한 후보를 선택한다. 준비된 `tools/select_supply_policy.py BUNDLE`은 결과가 완전할 때만 선택한다. 기본 선정은 오처리/오출고 증가 없음, 결정 거부 0, 네 차량 수 모두 손실 1% 이내, 그중 차량 수별 상대 이득 평균 최대다.
5. 위 도구가 `experiments/supply_selected_policy.json`에 정책/코드 해시를 고정하고 `experiments/supply_validation_study.json`을 만든다. **아직 실행하지 않았으며 selected 파일과 validation 실험은 아직 없다.**
6. 고정한 검증 네 날짜에서 H 기준선/기존 단순 직접 출고/최종 후보를 새로 짝 비교한다. 4대×2오류×4날짜×3정책=96회다. 실행 전 실측 기반 시간 안내 후 진행한다.
7. 검증 결과로 같은 날짜에 재튜닝하지 않는다. 새로운 최적화 제안과 검증 완료를 구분한다. 최종 결과는 측정한 후보/조건 사이의 최선이며 전역 최적성으로 주장하지 않는다.
8. 최종 정책을 실행할 간단한 CLI 및 결과 문서를 추가할 수 있다. 기존 시나리오 물리 설정을 몰래 바꾸지 말고 벤치마크 조건은 명시 옵션으로 둔다.
9. 전체 회귀·기능 끔 동일성·소스 해시 확인 및 `git diff --check`, 기존 모델/결과 미변경·커밋 미수행 확인 후 결과를 보고한다.

## 테스트 상태

- 최근 전체 테스트(하역 순서 구현 전): **112 passed, 2 failed, 3 subtests passed**. 두 실패는 기존 RefactorTest의 이동거리 합계 부동소수점 마지막 자리 차이이며 기대값을 수정하지 않았다.
- 이후 ASN 기반 하역 순서 5개, 위치/WMS 예약, 운반 중 전환 등 대상 테스트는 통과했다. 이 후 추가된 코드를 포함한 최종 전체 테스트는 아직 다시 실행하지 않았다.
- 기능 끔 고정 6회 기준선은 조회 인덱스 및 하역 제어 옵션 추가 후에도 6/6 동일했다.
- `python -m pytest -q tests` 및 `python tools/crossdock_baseline.py`는 위 임시 venv Python으로 실행한다.

## 재개 시 주의

- 먼저 `ps -eo pid,etime,%cpu,cmd`와 로그/partial로 실제 프로세스를 확인한다. 이전 턴의 session ID만 믿지 않는다. 종료된 프로세스인데 실행 중이라고 보고한 과거 문제가 있었으므로 반드시 실제 상태 확인.
- 동일 partial에 같은 프로필을 두 번 실행하지 않는다. 중단돼 있으면 같은 명령으로 재개하면 완료 행은 재사용한다. `bound_study`의 헤더 'already done'은 partial의 다른 프로필 행도 포함할 수 있으므로 'to run'과 최종 episodes_ok를 본다.
- 새 정책 내용이 달라지면 기존 variant 이름/partial을 그대로 재사용하지 않는다. 새 이름 또는 별도 partial을 만든다.
- 재사용한 참조 행에는 `reused_from`을 기록한다. 정책 기본값·입력·시드가 동일한 참조만 재사용한다.
- 어떤 날짜·정책 결과가 예비/튜닝/검증인지 명확히 구분한다. 위 네 검증 날짜의 성능을 후보 선택 전에 열지 않는다.
- 장시간 실행은 회수와 예상 시간을 먼저 알리고, 진행 중 60초 이상 사용자에게 아무 설명 없이 두지 않는다.
- **git add/commit/push를 하지 않는다.** 원래 HEAD에 남은 과거 두 커밋과 이번 미커밋 변경을 구분한다.

## 최신 실시간 체크포인트

갱신 UTC: 2026-12-13T14:31:02.006879+00:00

HEAD: `df71eb98dfd4d6cb4b6cc770d0404f07a86d3bcb`

```json
{
  "new_completed": 128,
  "new_planned": 128,
  "total_with_reused": 144,
  "total_planned": 144,
  "errors": 0,
  "mis_processed": 0,
  "mis_shipped": 0,
  "wms_rejected": 0
}
```

## 후보 고정 및 별도 검증 시작

추가 비교는 144/144 완료(새 실행 128, 재사용 16), 실패/입력 누락/오처리/오출고/결정 거부 모두 0이다. 결과: `results/supply_refinement_refine_20261213-142005.json.gz`.

사전 선택 규칙으로 `slot_strong`을 선택했다. 동적 buffer/운반 중 전환과 수요 위치 선택을 켜고, 위치의 출고 거리 가중치를 2로 둔다. 4/8/14/32대 처리량 이득은 -0.268/+8.256/+3.773/+3.739%, 차량 수별 상대 이득 평균 3.875%다. 4대는 미세한 손실이므로 모든 환경 개선이라고 쓰지 않는다. 하역 순서 수정은 최선이 아니어서 제외했다. 따라서 무료 임의 접근 가정은 최종 후보의 성능 근거에 포함되지 않는다.

실행: `python tools/select_supply_policy.py results/supply_refinement_refine_20261213-142005.json.gz`. 고정 파일: `experiments/supply_selected_policy.json`(정책, 튜닝 날짜, 코드 해시, 선택 규칙). 검증 설계: `experiments/supply_validation_study.json`.

다음 실행: `python tools/bound_study.py --design experiments/supply_validation_study.json --profile validation --workers 12`. 네 사전 지정 날짜, 4/8/14/32대, 두 오류 조건, 기준선/기존 직접 출고/고정 후보로 96회다. 예상 8~12분. 검증 결과를 보고 같은 날짜에 재튜닝하지 않는다. 예약 시험 25일은 열지 않는다. 커밋하지 않는다.

### 물리 설정 전이 확인도 추가

지금까지 튜닝은 입·출고 제약을 완화한 large 조건이다. 이 조건에서의 정책 이득만으로 기본 창고에서도 같은 이득이라고 해석할 수 없다. 후보는 그대로 고정하고, 입력 시나리오의 원래 belt/outbound 설정을 유지하는 별도 비교 설계 `experiments/supply_default_validation_study.json`를 작성했다. 같은 사전 검증 4일·4/8/14/32대·두 오류에서 기준선/고정 후보만 64회 비교한다. 이것은 재튜닝이 아니라 정책을 고정한 뒤 물리 병목 유무에 따른 전이 검증이다. 아직 실행하지 않았다. 기존 96회 검증이 끝난 뒤 실행할 예정이며 예상 약 6~10분이다.

### 최종 전체 회귀 테스트

`python -m pytest -q tests` 재실행: **117 passed, 2 failed, 3 subtests passed**, 96.48초. 로그 `/tmp/supply_final_tests.log`. 두 실패는 기존 `tests/test_learned_hungarian.py::RefactorTest`의 float 합계 마지막 자리 불일치다(3057.7/3057.7000000000003, 11737.8/11737.800000000001). 기대값을 바꾸지 않았다. 새 기능 테스트에서 추가 실패는 없다. `git diff --check` 통과.

`tools/supply_validation_report.py`를 추가했다. 완료된 묶음만 받아 날짜 단위 짝 bootstrap 95% 구간을 내고, 처리량/미완료 포함 주문 시간/적치 수/직접 출고/가동률/안전 지표를 JSON과 MD로 정리한다. 네 날짜를 오류 조건별 행으로 나눠 표본 수를 부풀리지 않는다. `tools/run_supply_policy.py`는 고정 후보를 실행하며, 기본값은 원래 물리 조건이고 제약 완화는 `--benchmark-conditions`로만 켠다. 예약 test 경로는 거부한다. 이 도구는 아직 실행 성능 검증 중이며 CLI 및 구문 확인은 통과했다.

### 검증 실행 일정 조정

서버 논리 CPU 20개 중 첫 검증은 12 worker를 사용한다. 정책 소스와 후보가 이미 고정되어 두 물리 조건 사이에 결과 의존성이 없으므로, 원래 설정 64회 검증은 남는 CPU에 6 worker로 병행한다(총 실험 worker 18). 순차 실행 예정에서 병행으로 바꾼 이유는 대기 시간 감소이며, 설계/정책/날짜/판정 규칙은 그대로다. 명령: `python tools/bound_study.py --design experiments/supply_default_validation_study.json --profile validation --workers 6`. 로그 `results/supply_default_validation_run.log`. 첫 검증 25/96 완료 시 오류 0, 경과 177초였다.

### 진단 지표 해석 주의

튜닝 최선 후보는 기준선보다 8대의 실제 buffer 도착을 515→642, 14대 1204→1422, 32대 1932→2029로 늘렸다(모두 4회 합계). 입고 예정 물량/도착 스케줄을 늘린 것이 아니라, buffer에서 상자를 빼는 속도가 빨라져 막힌 벨트가 더 진행한 결과다. 4대는 28→27로 거의 변함없다. 32대 가동률은 56.4%→50.2%인데 처리량은 +3.74%여서, 작업량 감소와 가동률 상승이 동일한 개념이 아니다.

기존 `bound_study.Probe`의 PICK 가능성/대기 원인 분류는 선반 출발을 기준으로 한다. 동적 buffer PICK·운반 중 전환 가능성을 전부 세지 않으므로 `no_work_share`, `feasible_mean`, `pick_wait_s.stock`의 후보 간 차이를 직접 출고의 정확한 대기 원인 분해로 해석하지 않는다. 특히 stock은 '가용 선반 기록 없음'이지 물리적 SKU 전체 부재가 아니다. 가동률·완료 작업·실제 입고량·이동거리·처리량은 별도 관측이며 이 제한과 구분한다. 실행 중인 고정 소스는 변경하지 않았다.

기능 끔 최종 회귀: `python tools/crossdock_baseline.py`는 **6/6 동일**, `/tmp/supply_final_disabled.log`. 고정 파일에 기록한 모든 소스 해시도 현재와 일치했다.

### 검증 중간 체크포인트 2026-12-13T14:38:49.819648+00:00

```json
{
  "supply_validation_v1": {
    "done": 66,
    "planned": 96,
    "errors": 0,
    "wrong": 0,
    "rejected": 0
  },
  "supply_default_validation_v1": {
    "done": 2,
    "planned": 64,
    "errors": 0,
    "wrong": 0,
    "rejected": 0
  }
}
```

`run_supply_policy.py`의 30초 CLI smoke 실행은 종료 코드 0, 오류/오처리/오출고/거부 0이다. 이 짧은 실행은 도구 배선 확인이며 성능 근거에 추가하지 않는다.

## 검증 완료 (Claude 인계 후 확인, 2026-12-13T14:45Z)

Codex 토큰 소진으로 Claude가 이어받았다. 프로세스·로그·partial을 직접 확인했다: 두 검증 모두 완료, 실행 중인 실험 프로세스 없음.

- 제약 완화 검증 96/96, 실패 0: `results/supply_validation_validation_20261213-143323.json.gz`. selected 4/8/14/32대 **+0.94/+6.22/+5.89/+2.14%**, 날짜 95% 구간 8·14·32대는 0 초과. 기존 단순 직접 출고는 +0.26/+2.04/+1.12/+0.60%.
- 원래 물리 조건 검증 64/64, 실패 0: `results/supply_default_validation_validation_20261213-143659.json.gz`. selected **+0.05/+3.58/+2.25/+0.00%**. 32대는 원래 벨트(0.25 m/s, 하역 3 s) 물리 한계로 이득 없음.
- 오처리/오출고/결정 거부 모두 0. 보고서: `docs/supply_validation_results.md`, `experiments/supply_validation_results.json`.
- 검증 날짜로 재튜닝하지 않는다. 이후 개선은 튜닝 날짜(03-06, 04-21)에서 새 단계로 진행하고, 채택 시 새 검증은 별도로 표시한다.

## 2차 개선 단계 (Claude) · 병목 진단

진단 스크립트(scratchpad, 정책 미변경)로 selected·03-06·mixed·제약 완화 조건을 측정했다.

- 버퍼 6칸은 거의 항상 차 있고, 칸 점유 시간 평균 32대 36 s / 14대 65 s. 배정 대기는 ~0 s(32대) / 8.6 s(14대), 나머지는 로봇이 버퍼로 오는 시간이다. LiteSim의 양보 모형(우선권 높은 이동 로봇 1대당 +1 s, 짐 실은 로봇이 우선)으로 빈 로봇의 접근 구간이 길어진다.
- 입고 트럭은 약 60초마다 24상자(시간당 ~1,440)인데 한 시간 하역은 32대 ~550, 14대 ~340, 8대 ~170, 4대 ~18. 즉 **도착했지만 접안하지 못한 트럭이 마당에 대량으로 대기**한다. 현재 시뮬레이터는 도착 순서(FIFO)로만 접안한다.
- 이전 `demand_inbound`는 현재 접안한 트럭 내부 24상자 순서만 바꿨다(임의 접근 가정). 마당 대기 규모에 비하면 선택 폭이 작다.
- 따라서 ①(수요 기반 입고 우선순위)의 확장으로 **마당 대기 트럭 선택**을 시험한다: 도크가 비면, 이미 도착한 트럭의 ASN과 현재 공개 수요만으로 부족 SKU를 가장 많이 채우는 트럭을 접안. 입고 총량·도착 시각은 그대로, 상자 단위 임의 접근 가정 없음. 미래 트럭은 보지 않는다.
- 유휴 로봇 사전 배치(버퍼 근처 대기)는 효과가 예상되나 팀원 연구 범위(유휴 위치)라 제외한다.

### 구현: `demand_yard` (2026-12-13, Claude)

- `lib/lite_sim.py`: `demand_yard=true`이면 도크가 빌 때 `arrive_t <= now`인 미접안 트럭 중 `demand_inbound.yard_index`가 고른 트럭을 접안. 옵션 끔이면 기존 FIFO 경로 그대로. 지표 `yard_wait_mean_s/max_s` 추가(`tools/bound_study.py`에도 기록).
- `lib/demand_inbound.py::yard_index`: 대기 트럭 ASN(마당 도착 시 신고된 목록)과 WMS의 현재 부족량(`supply_policies.shortage`)에서, 이미 신고·하역 중(EXPECTED/BELT)이거나 버퍼에 미예약으로 있는 상자를 뺀 부족을 트럭별로 덮는 양으로 점수. `demand_yard_ready=w`이면 현재 출고 레인 빈칸이 있는 지역의 PICK이 기다리는 SKU에 단위당 +w. 동점은 FIFO.
- 첫 smoke에서 순수 부족 충족 점수는 항상 FIFO와 같았다: 이 합성 입고는 하루 수요를 덮도록 생성되어 대기 트럭 24상자가 모두 미충족 부족에 해당(전 트럭 점수 24). 그래서 레인 준비 가중치가 실제 판별 요소다.
- Webots supervisor는 `demand_yard`를 명시적으로 거부(LiteSim 전용). `run_supply_policy.py --baseline`도 이 플래그를 끈다.
- 테스트 `tests/test_demand_yard.py` 3개 통과. 옵션 끔 상태에서 refinement의 slot_strong 8/14/32대(03-06 mixed) 440/601/784 정확히 재현.

### 결과: 마당 선택 비교 (튜닝 날짜만)

설계 `experiments/supply_yard_study.json`, partial `results/partial/supply_yard_v1.jsonl`(baseline·slot_strong 32행은 refinement에서 `reused_from` 표시 후 재사용), 새 48회, 실패 0. 원자료 `results/supply_yard_refine_20261213-145659.json.gz`.

| 방법 | 4대 | 8대 | 14대 | 32대 | 차량 평균 |
|---|---:|---:|---:|---:|---:|
| selected(slot_strong) | -0.268% | +8.256% | +3.773% | +3.739% | 3.875% |
| + yard w=1 | -0.268% | +8.318% | +5.062% | +6.433% | **4.886%** |
| + yard w=3 | -0.268% | +8.318% | +5.062% | +6.232% | 4.836% |
| + yard w=10 | -0.268% | +8.318% | +5.062% | +5.629% | 4.685% |

- 주문 시간(미완료 포함) 14대 1314→1248 s, 32대 1114→994 s. 오처리/오출고/거부 0.
- 4대는 하역이 4회 합계 ~70개뿐이라 선택 여지가 없어 결과 동일.
- 가중치 크기에는 둔감하므로 가장 단순한 w=1을 우선 후보로 둔다.

### 위치 가중치 추가 비교 + 2단계 후보 고정

같은 partial에 yard w=1 위에서 `slot_outbound_weight` 3/4를 추가(새 32회, 실패 0). 원자료 `results/supply_yard_refine_20261213-150259.json.gz`(112/112).

| 방법 | 4대 | 8대 | 14대 | 32대 | 차량 평균 |
|---|---:|---:|---:|---:|---:|
| yard w=1, slot 2 | -0.268% | +8.318% | +5.062% | +6.433% | 4.886% |
| yard w=1, slot 3 | -0.357% | +8.256% | +5.062% | +6.634% | 4.899% |
| yard w=1, slot 4 | -0.357% | +8.256% | +4.967% | +6.836% | 4.925% |

- 차이는 4회 합계 1~10개 수준으로 잡음 범위다. 사후 선택을 피하려고 기존 사전 규칙(`select_supply_policy.py`, 차량 평균 최대)을 그대로 적용했다 → `yard_slot4`.
- `select_supply_policy.py`에 `--version N`을 추가(기본 1은 기존 파일명·동작 그대로). v2는 `_v2` 파일을 쓰고 검증은 baseline/previous(v1 고정 정책)/selected(v2)로 구성한다. v1 고정 파일은 변경하지 않았다.
- 고정: `experiments/supply_selected_policy_v2.json`(slot_outbound_weight 4, demand_yard, demand_yard_ready 1, 그 외 v1과 동일). 검증 설계 `experiments/supply_validation_study_v2.json`, 원래 물리 조건 `experiments/supply_default_validation_study_v2.json`.
- 8대 작업 구성: baseline PUTAWAY 480 → v2 계열 20. 남은 일은 선반 PICK뿐이라 8대는 공급 정책 범위의 추가 여지가 작다.
- v2 검증 partial은 v1 검증의 baseline/selected 행을 flag·입력 동일성 assert 후 `reused_from`으로 재사용(각 64행). 새 실행은 각 32회.

### v2 검증 결과 및 WMS 거부 1건 수정 (2026-12-13T15:20Z, Claude)

첫 v2 실행(`results/supply_*validation_v2_validation_20261213-150822.json.gz`, 각 96/96)에서 원래 물리 조건 `r14_hidden_selected`·01-11 한 회차에 결정 거부 1건(`CROSS_DOCK_NOT_ELIGIBLE`)이 나왔다.

- 원인: WES는 계획 시점의 idle 로봇 집합·`exclude=taken`으로 선반/버퍼 비용을 비교해 버퍼를 골랐는데, WMS `_check_execute`는 같은 계획의 앞선 결정이 반영된 뒤 같은 비용 함수를 다시 돌려 선호가 뒤집혔다. 비용은 정책 선호이지 안전 조건이 아니다.
- 수정(`lib/wms.py::_check_execute`, dynamic_cross_dock일 때만): 버퍼 출발지는 `pick_recovery.buffer_source` 규칙(식별·미예약 버퍼 상자, 해당 SKU 대기 PICK 중 첫 순번, 출고 레인 빈칸)과 일치하면 허용. 정적/복구 직접 출고 분기는 그대로. 회귀 테스트 `test_wms_accepts_eligible_buffer_even_if_its_own_cost_now_prefers_shelf` 추가.
- 수정 전 selected 행은 `results/partial/*_v2_prefix_selected.jsonl`에 보존, selected 64회를 전부 재실행. 63회는 결과 완전 동일, 바뀐 것은 거부가 있던 회차 하나(516→502, 거부 1→0). 튜닝 묶음에는 거부가 없었으므로 후보 선택은 영향 없음. 단 `supply_selected_policy_v2.json`의 소스 해시는 이 수정 전 `wms.py` 기준이다.
- 최종 v2 원자료: `results/supply_validation_v2_validation_20261213-151511.json.gz`, `results/supply_default_validation_v2_validation_20261213-151511.json.gz`(각 96/96, 실패 0, 오처리/오출고/거부 0). 보고서 `docs/supply_validation_results_v2.md`, `experiments/supply_validation_results_v2.json`(v1 보고서는 그대로 둠).

| 조건 | 정책 | 4대 | 8대 | 14대 | 32대 |
|---|---|---:|---:|---:|---:|
| 제약 완화 | v1 | +0.94% | +6.22% | +5.89% | +2.14% |
| 제약 완화 | **v2** | +0.73% | +6.14% | +5.81% | **+8.74%** [+4.9,+12.2] |
| 원래 물리 | v1 | +0.05% | +3.58% | +2.25% | +0.00% |
| 원래 물리 | **v2** | +0.21% | +4.24% | +3.52% | **+2.19%** [+0.6,+3.4] |

- v2의 핵심 이득은 32대 마당 선택: 제약 완화 조건 적치 3349→1053(v1 1498), 직접 출고 2548(v1 2203). 4·8·14대 제약 완화 조건에서는 v1과 차이가 표본 잡음 수준(−0.1~−0.2%p). 원래 물리 조건에서는 네 차량 수 모두 v1 이상.
- 같은 검증 날짜로 재튜닝하지 않았다. 예약 시험 25일은 열지 않았다.

### 최종 회귀 (v2 + WMS 수정 후)

- `python -m pytest -q tests`: **121 passed, 2 failed, 3 subtests passed**. 실패 2개는 기존 RefactorTest float 마지막 자리 불일치(기대값 미수정).
- `python tools/crossdock_baseline.py`: 기능 끔 **6/6 동일**.
- `git diff --check` 통과. git add/commit/push 하지 않음. HEAD 그대로 `df71eb9`.

### 남은 한계·다음 후보

- `demand_yard`는 LiteSim 전용(Webots supervisor는 거부). 실제 운영에서 마당 트럭 ASN을 접안 전에 받는다는 가정이 필요하다.
- 이 합성 입고는 모든 상자가 미충족 수요에 해당해서, 마당 선택 이득은 사실상 "출고 레인 빈칸이 있는 지역 SKU 우선"에서 나온다. 수요를 넘는 입고가 섞인 데이터에서는 부족 충족 점수 자체가 작동할 것이다(미검증).
- 32대는 버퍼 6칸 회전(빈 로봇 접근 시 양보 지연)이 여전히 병목. 유휴 로봇 사전 배치가 직접적인 해법이지만 팀원 연구 범위라 하지 않았다.
- 8대는 적치가 거의 사라져(480→20) 남은 일이 선반 PICK뿐이라 공급 정책만으로 추가 여지가 작다.

## 3단계 (사용자 방향 전환, 2026-12-14, Claude)

사용자 지시:
- 트럭 선택은 시뮬레이터/데이터(환경) 쪽 문제이지 우리 시스템 개선이 아니다. 같은 환경 안에서 비교해야 한다.
- 지나가면서 읽기(passive reads)는 유지하고, 그 위에서 **다른 브랜치에 없는 방법**으로 개선한다.
- 큰 기준선 두 개: **A = main.tex 논문 방법**(CEM 학습 배정, `models/assign_weights_fault_large_cem_r0.json`, 탐욕 짝, 읽기 끔), **B = 지나가면서 읽기**(헝가리안 + passive=report, 지금까지 쓴 기준선).
- 물리 조건: 원래 제약이 실제에 근거한 값이면 원래대로, 아니면 둘 다. 확인 결과 벨트 0.25 m/s·하역 3 s·출고 적재 15 s·복귀 180 s는 `tools/gen_world.py`에 적힌 설계값이고 측정값이 아니다(주문만 실제 데이터, 입고·지역은 합성). → **원래 제약(주 조건)과 제약 완화 둘 다** 보고.

### 트럭 선택을 환경으로 둔 비교 (모든 정책에 동일 적용)

`experiments/supply_yardenv_study.json`, 96/96, 실패 0, `results/supply_yardenv_refine_20261213-162203.json.gz`. 4/8/14/32대 기준선 대비:

| 방법 | FIFO 환경 | 트럭 선택 환경 |
|---|---|---|
| ① within | −0.09/+0.12/+0.10/−0.32 | −0.09/+0.06/+0.05/+0.28 |
| 단순 직접 출고 | −0.09/+2.34/+0.43/−0.12 | −0.09/+2.83/+1.28/+1.02 |
| ② 동적 | −0.27/+7.27/+3.15/+1.53 | −0.27/+7.64/+3.73/+2.43 |
| ③ 위치 | 0/+2.59/+1.34/+1.37 | 0/+2.53/+1.56/+1.30 |
| v1 | −0.27/+8.26/+3.77/+3.74 | −0.27/+8.32/+3.97/+3.93 |

방법 순위·폭이 비슷하므로 사용자 기준에 따라 트럭 선택은 버리고 FIFO 환경으로 돌아간다. v2(+8.7% @32)의 차이는 대부분 트럭 선택 자체의 환경 효과였다(기준선 32대 2487→2547).

### 진단 실행

`experiments/supply_diag2_study.json`: A/B × 오류 있음/없음(`initial_record_errors=[]`, `record_slip_p=0`) × 원래/완화 물리 × 4/8/14/32대 × mixed/hidden × 튜닝 2일 = 256회. 공급 기능 모두 끔. 목적: 기록 오류가 만드는 처리량 손실과 그 외 창고 내부 병목을 기준선별로 분리.

### 진단 결과 (`results/supply_diag2_refine_20261213-163628.json.gz`, 128/128, 실패 0)

원래 물리, 튜닝 2일·두 오류 합계 처리량(오류 있음 → 오류 없음):

| 로봇 | A 논문 CEM | B H+읽기 |
|---:|---:|---:|
| 4 | 1049→1104 (−5.0%) | 1116→1120 (−0.4%) |
| 8 | 1506→1582 (−4.8%) | 1572→1580 (−0.5%) |
| 14 | 1663→1690 (−1.6%) | 1698→1702 (−0.2%) |
| 32 | 1718→1726 (−0.5%) | 1721→1720 (0%) |

- 지나가면서 읽기가 기록 오류 손실을 거의 없앤다(B: SHORT_PICK 0~4, VERIFY 0~2; A: SHORT_PICK 14~19, VERIFY 42~101).
- 원래 물리의 14·32대는 출고 트럭 주기(레인 8칸이 차야 출발, 적재 15 s + 복귀 180 s)가 상한: B 1698 vs 1721로 평탄, no_work 0.45/0.87, 레인 가득 참 0.67/0.76. 환경값이라 창고 내부 정책 여지가 작다.
- 4·8대는 가동률 0.98로 로봇 시간 병목. 8대는 레인 가득 참 0.5.
- 완화 물리에서도 B의 오류 손실은 0~0.5%.

### 3단계 개선안 (다른 브랜치에 없는 것만)

다른 브랜치 확인: main/marapr33/none-error/verify-robot_a/share는 배정·학습·오류 모델, bound-study는 묶음 피킹·늦은 레인 결정·이중 명령·유휴 위치·정보 가치 짝짓기·순찰·오래된 칸 경로·미리보기. 이 브랜치: 직접 출고·출발지 재계획.

1. `dyn`: 동적 직접 출고 + 운반 중 전환(이 브랜치 기존 기능, 적치 작업 제거).
2. `cycle` **신규** `lib/flow_costs.py`: 짝 비용에 짐 싣고 가는 구간(출발지→목적지)을 더한다(가중치 1). 거리 기반 짝은 빈 이동만 본다.
3. `lane` **신규**: 도크에 트럭이 있는 지역 레인으로 가는 PICK에 채움 정도만큼 최대 10 m 비용 할인(트럭이 꽉 찬 레인으로만 출발하므로 빨리 채워 순환을 당김).
- B는 `sched_supply.Scheduler.plan_flow`(헝가리안 비용 + 항), A는 `sched_supply.LearnedFlow`(논문 점수 + 학습된 dist 가중치×항/10). `bound_study` 정책 `supply_cem` 추가. 항 끄면 cem/H와 결과 동일(380/382) 확인.
- 실행: `experiments/supply_flow_study.json` 320회(A/B × 원래/완화 × 4/8/14/32 × 2오류 × 2일 × base/dyn/cycle/lane/all3).

### 3단계 결과 (`results/supply_flow_refine_20261213-164803.json.gz`, 320/320, 실패·오처리·오출고·거부 0)

각 기준선의 base 대비 처리량 변화, 4/8/14/32대(튜닝 2일·두 오류 합계):

| 물리 | 기준선 | dyn | cycle | lane | all3 |
|---|---|---|---|---|---|
| 원래 | A 논문 CEM | +1.33/+5.31/+0.30/+1.57 | −1.53/−1.46/−0.12/−0.12 | 0/+0.20/+0.24/+0.23 | 0/+4.58/+0.24/+1.05 |
| 원래 | B H+읽기 | +0.54/+4.39/−0.18/+0.99 | −1.88/+0.13/+0.06/−0.41 | +0.81/+0.70/−0.18/−0.29 | −1.16/+4.01/−0.12/+0.81 |
| 완화 | A | +1.14/+8.11/+3.90/+2.43 | −1.43/−1.69/−0.59/+0.16 | 0/+0.19/+0.15/0 | −0.19/+7.46/+3.31/+2.68 |
| 완화 | B | −0.27/+7.27/+3.15/+1.53 | −1.61/−0.68/−0.05/−0.44 | 0/+0.12/+0.10/−0.28 | −0.89/+5.91/+2.44/+3.02 |

- `dyn`은 두 기준선·두 물리 모두 이득. 새 두 항은 실패로 기록한다(삭제하지 않음).
- `cycle` 실패 원인: 짐 구간은 줄었지만(B 8대 32.8→31.9 km) 빈 이동이 늘어(30.4→31.7 km) 단위당 거리 불변(40.2→40.5 m). 짐 구간이 짧은 PICK을 고르면 로봇에서 더 먼 작업을 고르게 된다. 적치(버퍼→선반) 벌점도 겹친다.
- `lane` 효과는 ±0.8% 이내로 잡음 수준. 원래 물리 14·32대 상한은 출고 트럭 복귀 180 s 주기이고, 레인 채우는 순서로는 그 주기를 줄일 수 없다.
- 4대 원래 물리: 이동 87%(양보 대기 13% 포함), 정지 작업 13%, 적치 거의 0. 공급 정책으로 바꿀 작업이 거의 없다.

## 4단계 (사용자: a, b 둘 다 + 로봇이 많을 때 노는 이유)

### 로봇이 많을 때 노는 이유 (기존 진단 수치)
원래 물리 32대 B: no_work 0.87, 대기 PICK 평균 ~430개 중 시작 가능 ~7.5개. 대기 원인(PICK 대기 초 합): 레인 가득 참 5.1M s vs 재고 기록 없음 2.6M s. 즉 출고 트럭 주기(레인 8칸 다 차야 출발, 180 s 뒤 복귀)와 입고 버퍼 6칸 회전 때문에 시작할 수 있는 일이 정말 없다. 돌아다니며 오류 찾기 = 기존 `lib/patrol.py`(유휴 순찰, bound-study 계열 기존 기능, 신규 아님)로 측정한다.

### (a) 확인 생략 `look_skip` (LiteSim 옵션, passive 필요)
- `confirmed`: WMS가 look_skip_s(120 s) 안에 읽기로 확인했고 기록이 작업 기대(출발지 품목/목적지 빈칸)와 같으면 도착 후 정지 확인(look_s 1 s)을 생략. 라벨 대조는 같은 시점에 그대로 하므로 틀린 기록은 똑같이 잡힌다.
- `approach`: 항상 생략(접근 중 읽기 가정의 낙관적 상한, 참고용).
- 지표 `look_stats`.

### (b) A 기준선 오류 손실
- 분해: A + `VERIFY_POLICY=none`(확인 작업 끔)으로 확인 작업 비용 vs 이득을 잰다.
- 신규 `onsite_scan=N`(LiteSim): 출발지 라벨이 다르면 그 로봇이 그 자리에서 한 번 더 보고(look_s) 같은 면 좌우 N칸을 관측 보고한 뒤 예외를 보낸다(다른 작업 예약 칸 제외). 작업자 이동(S1)은 보통 가까운 칸이라 다른 로봇의 별도 확인 이동(~40 s)을 대체하고, 찾은 칸으로 바로 재지정된다. 단일 회차 smoke(03-06 8대 원래 물리): hidden 364→385(스캔 10회), mixed 380→362(스캔 1회, 경로 분기 잡음). 정식 비교 필요.
- 실행 중: `experiments/supply_errfix_study.json`(256회: B base/look_conf/look_appr/dyn_look/patrol, A base/verify_none/patrol).

### 4단계 결과 1 (`results/supply_errfix_refine_20261213-171950.json.gz`, 256/256, 실패·오처리·오출고·거부 0)

base 대비 4/8/14/32대:

| 물리 | 기준선 | 모드 | 변화 | 평균 |
|---|---|---|---|---:|
| 원래 | A | patrol | 0/−0.27/+0.24/−0.64 | −0.17 |
| 원래 | A | verify_none | +0.29/+0.40/−0.12/+0.47 | +0.26 |
| 원래 | B | look_conf | +0.54/+0.45/+0.06/+0.17 | +0.30 |
| 원래 | B | look_appr(상한) | +2.78/+2.54/+0.18/+0.46 | +1.49 |
| 원래 | B | dyn_look | +0.90/+4.71/−0.18/+1.16 | +1.65 |
| 원래 | B | patrol | 0/+0.38/+0.12/−0.29 | +0.05 |
| 완화 | A | patrol | 0/−0.13/+0.35/−2.60 | −0.59 |
| 완화 | A | verify_none | +0.76/+0.91/+0.64/+0.16 | +0.62 |
| 완화 | B | look_conf | +0.36/+0.92/+0.38/+0.88 | +0.64 |
| 완화 | B | look_appr(상한) | +2.14/+2.53/+1.15/+1.17 | +1.74 |
| 완화 | B | dyn_look | +0.18/+7.39/+3.34/+3.42 | +3.58 |
| 완화 | B | patrol | 0/+0.06/−0.19/−0.12 | −0.06 |

- look_conf 생략 비율 28%뿐(대부분 레인 목적지·오래된 확인). 상한 대비 1/3~1/5만 얻음.
- 유휴 순찰은 두 기준선 모두 처리량 이득 없음 → 로봇이 많을 때 노는 것을 오류 발견에 써도 처리량은 늘지 않는다(B 오류 손실 자체가 0.5% 이하, A 순찰은 오히려 32대 −2.6%).
- A의 확인 작업은 비용≈이득(끄면 +0.3~0.6%). A 오류 손실 5%의 주 원인은 확인 작업이 아니라 기록에 없는 실물 재고("stock_hidden" 대기: 원래 4대 A 1622k s vs 오류 없음 58k s).

### 4단계 2차 실행
- `look_skip=confirmed_lane`: 출고 레인 목적지는 기록상 비어 있으면 생략(레인은 작업자 오류 대상이 아님). 창 120 s / 600 s.
- A: `onsite_scan` 1·3, dyn+onsite3. B: look_cl, look_cl600, dyn+look_cl. `experiments/supply_errfix2_study.json` 256회.

### 4단계 결과 2 (`results/supply_errfix2_refine_20261213-173506.json.gz`, 256/256, 실패·오처리·오출고·거부 0)

| 물리 | 기준선 | 모드 | 4/8/14/32대 | 평균 |
|---|---|---|---|---:|
| 원래 | A | onsite1 | +0.29/+0.20/−0.12/+0.64 | +0.25 |
| 원래 | A | onsite3 | +0.48/+0.80/−0.06/+0.47 | +0.42 |
| 원래 | A | dyn+onsite3 | +2.00/+5.71/+0.36/+1.80 | +2.47 |
| 원래 | B | look_cl | +1.43/+1.21/+0.24/+0.17 | +0.76 |
| 원래 | B | look_cl600 | +2.33/+1.53/+0.18/+0.12 | +1.04 |
| 원래 | B | dyn+look_cl | +1.61/+5.53/+0.06/+1.39 | +2.15 |
| 완화 | A | onsite3 | +0.95/+1.10/+0.74/+0.81 | +0.90 |
| 완화 | A | dyn+onsite3 | +1.62/+9.34/+4.54/+2.92 | +4.60 |
| 완화 | B | look_cl600 | +2.14/+1.91/+0.72/+1.49 | +1.56 |
| 완화 | B | dyn+look_cl | +1.78/+8.50/+3.53/+3.74 | +4.39 |

- look 생략 비율 28%→59~70%, 상한(approach)의 대부분 회수.
- onsite3: A의 VERIFY 306→0(이웃이 방금 관측되어 event 확인이 생략됨), SHORT_PICK 비슷. onsite1은 VERIFY 216 남음.
- 후보 고정(튜닝 날짜만, 각 기준선 평균 최대): A = dyn+onsite3, B = dyn+look_cl(120 s; look 600 s는 단독으로만 시험했으므로 결합은 검증하지 않음). 단독 효과 확인용으로 A onsite3, B look_cl600, 두 기준선 dyn도 같이 검증.

### 4단계 검증 (검증 4일 01-11/02-13/05-05/07-07, 재튜닝 없음)

`experiments/supply_val3_study.json`, `results/supply_val3_validation_20261213-174801.json.gz`, 512/512, 실패·오처리·오출고·결정 거부 0. 4일×두 오류 합계, base 대비 4/8/14/32대(괄호: 4일 중 이긴 날):

| 물리 | 기준선 | 방법 | 변화 | 평균 |
|---|---|---|---|---:|
| 원래 | A 논문 CEM | dyn | +0.71/+4.72/+3.52/+0.62 | +2.39 |
| 원래 | A | onsite3 | +0.38/+0.73/+0.60/+0.19 | +0.48 |
| 원래 | A | **dyn+onsite3** | +1.43/+5.33/+3.62/+0.68 (3/3/3/3) | **+2.76** |
| 원래 | B H+읽기 | dyn | −0.37/+3.35/+2.09/+0.28 | +1.34 |
| 원래 | B | look_cl600 | +1.57/+0.89/+0.78/−0.03 | +0.80 |
| 원래 | B | **dyn+look_cl** | +1.47/+4.08/+2.71/+0.19 (3/3/3/1) | **+2.11** |
| 완화 | A | dyn | +2.36/+6.99/+6.55/+1.96 | +4.47 |
| 완화 | A | **dyn+onsite3** | +2.80/+7.75/+7.03/+1.90 (4/3/3/3) | **+4.87** |
| 완화 | B | dyn | +0.57/+6.07/+5.42/+1.77 | +3.46 |
| 완화 | B | look_cl600 | +1.57/+1.38/+1.01/+0.71 | +1.17 |
| 완화 | B | **dyn+look_cl** | +2.66/+7.34/+6.32/+2.03 (3/3/3/3) | **+4.59** |

- 튜닝에서 본 방향이 검증에서도 유지. 두 신규 방법은 동적 직접 출고에 더해져 효과가 쌓인다(A 원래 +2.39→+2.76, B 원래 +1.34→+2.11).
- onsite3: A의 VERIFY 495→0. look_cl600 생략 비율 64~67%.
- 원래 물리 32대는 출고 트럭 주기 상한 때문에 모든 방법 +0.2~0.7%.
- 표본: 4일, 날짜 간 편차 있음. LiteSim 전용(look_skip/onsite_scan은 Webots agent에 구현 안 됨).

### 최종 회귀
- `pytest -q tests`: 125 passed, 2 failed(기존 RefactorTest float 마지막 자리, 미수정), 3 subtests. 신규 `tests/test_error_flow.py` 4개 포함.
- `tools/crossdock_baseline.py` 기능 끔 6/6 동일. `git diff --check` 통과. 커밋·push 안 함, HEAD `df71eb9`.

## 5단계: Webots 이식, 물리 비교, 예약 시험 (2026-12-14)

사용자 지시: (a)·(b)를 Webots에 옮겨 확인, 제약을 풀면 차이가 더 잘 보이는지 확인, 가장 좋아 보이는 방법으로 평가(예약 날짜)까지 진행.

### 구현
- `lib/look_rule.py`: look_skip 규칙 공용화(LiteSim `skip_look`이 사용, 동작 동일, pytest 125 통과/기존 2 실패).
- `lib/wes_runner.py` `look_skip_ok`: Webots 감독이 WMS 기록으로 판정.
- `controllers/supervisor/supervisor.py`: `LOOK_ASK`→`LOOK_REPLY`, `SCAN` 통계, `CROSSDOCK` 결정 전달(운반 중 전환 거부 해제), 요약에 `look_stats/onsite_stats/crossdock_stats`.
- `controllers/agent/agent.py`:
  - look_skip: 도착 시 질의, 허가되면 슬롯을 마주본 즉시 읽음(look_s 생략). 첫 버전은 마주보기 전에 읽어 UNREADABLE 불일치 93건 → 수정 후 0건.
  - onsite_scan: 카메라 화각 ±31°(1.08 rad), 접근점이 칸에서 0.48 m라 고정 자세로는 이웃(0.5 m 옆, 46°)이 안 보임(첫 시험 24칸 모두 not_visible). 로봇이 제자리에서 read_m(1.2 m) 안 이웃(대형 창고 좌우 2칸)으로 하나씩 돌아 1프레임 읽고 원래 칸을 다시 읽도록 변경. 1회 약 3.1 s.
  - CROSSDOCK: 들고 있는 상자·같은 작업·go_dst/look_dst/place(ACT 전)일 때 새 PICK으로 교체. 아니면 TASK_FAILED CROSSDOCK_STALE(시험에서 0건). 전환 옵션이면 look 단계 진입 시 STATE 보고(LiteSim처럼 WMS가 실제 단계를 봄).
- `lib/wms.py`: `onsite` 관측이 예약된 칸이면 무시(LiteSim은 아예 보고 안 함, 동일 효과).
- `lib/sched_supply_webots.py`: SUPPLY_POLICY=A(LearnedFlow+CEM 가중치)/B(H), 600 s 확인 기한 강제.
- `tools/webots_supply.py`(실행, 재개 가능), `tools/webots_supply_report.py`(표).
- Webots 실행 Python은 PATH의 venv(scipy 필요).

### LiteSim 물리 일치 (b)
- LiteSim onsite3(1 s에 좌우 3칸)은 Webots 카메라로 불가능한 낙관 가정이었다. `onsite_scan_s` 추가, `onsite_scan=2, onsite_scan_s=3.1`(Webots 측정)로 검증 4일 재측정(`experiments/supply_val4_study.json`, `results/supply_val4_validation_20261214-035404.json.gz`, 64/64, base는 val3 재사용 reused_from).
- A dyn / dyn+onsite3 / dyn+onsite2p: 원래 +2.39 / +2.76 / +2.45, 완화 +4.47 / +4.87 / +4.64. 물리적으로 가능한 (b)의 추가 이득은 +0.06~0.17%p로 작다.

### Webots 실행
- `experiments/webots_supply_study.json`(val3 변형 중 14대 이하), 실행은 base와 최종 방법(A dyn_onsite3 → agent에서는 자동으로 좌우 2칸, B dyn_look_cl)만: 4일×2오류×4/8/14대×원래/완화×2기준선×2 = 192회, 10개 동시. 시험(smoke) 결과는 `results/webots_supply_smoke_manifest.json`.
- 예약 시험 설계 고정(실행 전): `experiments/supply_test_study.json`, 9~10월 25일 대형 시나리오(`logs/supply_holdout_lrg_{mixed,hidden}`, `experiments/supply_holdout_inputs.json`로 생성), A base/dyn/dyn_onsite2p, B base/dyn/dyn_look_cl, 원래·완화, 4/8/14/32대, 2400회.
- 실행 축소: 14대 1회가 10개 동시에 약 85~93분이라 192회는 약 18시간. 처음 10회 뒤 중단하고 검증 2일(01-11, 05-05)로 줄여 96회(완료 10 + 86). 4일 중 2일만 쓴 것은 시간 때문이며 날짜 선택은 결과를 보기 전.

### Webots 결과 (`results/webots_supply_manifest.json`, 묶음 `results/webots_supply_webots_supply_study_20261214-145948.json.gz`, 96/96, 문제·오출고·오처리·거부·stale 0)
base 대비 처리량(2일×2오류 합), LiteSim 열은 같은 칸의 val3 검증 4일.

| 물리 | 기준선 | 방법 | 4대 | 8대 | 14대 | LiteSim 4/8/14 |
|---|---|---|---:|---:|---:|---|
| 원래 | A | dyn+onsite | +2.30 | +0.91 | +2.03 | +1.43 / +5.33 / +3.62 |
| 원래 | B | dyn+look_cl | +2.78 | +2.79 | −0.06 | +1.47 / +4.08 / +2.71 |
| 완화 | A | dyn+onsite | +1.84 | +4.65 | +2.21 | +2.80 / +7.75 / +7.03 |
| 완화 | B | dyn+look_cl | +2.41 | +5.32 | +4.52 | +2.66 / +7.34 / +6.32 |

- 12칸 중 11칸 양수(원래 B 14대만 −0.06, 1/2일). 평균 원래 +1.79, 완화 +3.49: 제약을 풀면 차이가 약 2배로 더 잘 보인다(LiteSim과 같은 경향).
- Webots 이득은 LiteSim보다 작다(특히 8·14대). 표본 2일이라 칸별 크기는 불확실, 방향만 확인.
- 동작 수치(1회 평균): 운반 중 전환 CROSSDOCK 원래 70~74 / 완화 107~108회, stale 0. look_cl은 확인 1,017~1,069회 중 552~601회(52~59%) 생략. onsite는 1회당 2.9번 스캔, 이웃 11칸 관측, 약 8.7 s(효과가 작은 이유).

### 예약 시험 결과 (1회만 실행, 재조정 없음)
`results/supply_test_test_20261214-150017.json.gz`(partial `results/partial/supply_test_v1.jsonl`), 2400/2400, 실패·오처리·오출고 0. WMS 거부 10건(완화 dyn 계열, 모두 `CROSS_DOCK_PICK_AVAILABLE`: WMS가 안전하게 막음, 오출고 없음).
같은 기준선 base 대비 처리량, 괄호는 이긴 날(25일, 두 오류 합).

| 물리 | 기준선 | 방법 | 4대 | 8대 | 14대 | 32대 | 전체 |
|---|---|---|---:|---:|---:|---:|---:|
| 원래 | A | dyn | +1.02 (19) | +3.82 (19) | +2.96 (17) | +0.33 (13) | +2.02 |
| 원래 | A | dyn+onsite2p | +1.21 (19) | +4.17 (19) | +3.10 (16) | +0.32 (13) | +2.17 |
| 원래 | B | dyn | +0.37 (14) | +3.81 (17) | +2.28 (15) | +0.31 (8) | +1.72 |
| 원래 | B | dyn+look_cl | +2.24 (22) | +4.77 (18) | +2.76 (16) | +0.30 (8) | +2.41 |
| 완화 | A | dyn | +2.06 (22) | +7.36 (22) | +5.95 (20) | +5.35 (20) | +5.46 |
| 완화 | A | dyn+onsite2p | +2.35 (22) | +7.89 (22) | +6.09 (20) | +5.47 (20) | +5.70 |
| 완화 | B | dyn | +1.41 (12) | +6.56 (18) | +5.55 (20) | +4.78 (20) | +4.88 |
| 완화 | B | dyn+look_cl | +3.44 (22) | +8.01 (20) | +6.61 (20) | +5.42 (20) | +6.01 |

- 검증과 같은 순서·비슷한 크기(검증 A 원래 +2.45/완화 +4.64 → 시험 +2.17/+5.70). 과적합 징후 없음. mixed/hidden 차이 작음.
- (a) look_cl은 B dyn 위에 +0.5~1.1%p(4대에서 가장 큼), (b) onsite2p는 A dyn 위에 +0.1~0.5%p.
- 원래 물리 32대는 모든 방법이 +0.3%대: 원래 물리는 대수가 많으면 컨베이어·적재 시간이 막아 정책 차이가 안 보인다. 완화하면 32대도 +5%대.
- A base 대비 절대 순위: B dyn+look_cl이 모든 칸 1위(원래 4/8/14/32대 +7.1/+8.6/+5.3/+0.8, 완화 +8.1/+12.6/+9.6/+8.0).
