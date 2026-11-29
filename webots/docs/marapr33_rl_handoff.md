# 3·4월 33일 강화학습 파일럿: 진행 기록과 인계

마지막 갱신: 2026-11-29 13:19 KST. 이 문서는 세션이 중단돼도 같은 실험을 이어가기 위한 작업 기록이다. **아직 논문에 넣을 최종 성능 결과는 없다.**

## 요청과 작업 위치

- 원본 브랜치: `origin/share/robot-a-code-20261128`, 커밋 `2d6a692f66edf7c95f04232739f24d3b8aa7316c`.
- 독립 브랜치: `experiment/marapr33-rl-20261129`; worktree `/home/misys/capstone/capstone-cem-rl`. 원래 `/home/misys/capstone/capstone`의 `feature/pi_car1`은 건드리지 않았다.
- 모든 아래 명령은 별도 worktree의 `webots/`에서 실행한다. Python: `/home/misys/capstone/.runtime/rl-venv/bin/python` (numpy, pillow 설치). Webots: `/home/misys/capstone/.runtime/webots/webots`, 버전 R2025a.
- 월요일 점심 전 제출을 위한 제한된 파일럿이다. 학습 난수 3회, 전체 날짜 Webots 평가 등 확증 실험이 완료되지 않으면 결과를 탐색적이라고 표기한다.

## 규약 선택과 날짜 동결

요청은 `docs/cem_v3_experiment_rulebook.md`를 참조하지만 같은 브랜치의 `docs/cem_v4_experiment_rulebook.md`는 2026-11-29에 v3의 100유닛 실험을 대체한다고 명시한다. 3·4월 원본 33일 중 2023-03-17과 2023-03-27은 v3에서 100유닛 표본 생성 불가로 제외되었다. 따라서 33일을 모두 쓰려면 v4의 **전체 주문**, 3600초, 로봇 8대, 주 지표 `research_metrics.units_processed`, 정확성 `mis_processed`와 `mis_shipped`가 일관적이다. v3의 날짜 격리, 같은 시나리오끼리 짝짓기, 검증에서 선택 후 시험 한 번, Webots 최종 판정 원칙은 따른다. v3 과거 결과와 합치지 않는다.

`experiments/split_marapr33_rl.json`에 원본 날짜 33개를 날짜순으로 고정했다. 학습 27일: 2023-03-01~2023-04-20 (파일에 적힌 실제 날짜, 비연속), 검증 3일: 04-21/04-24/04-25, 시험 3일: 04-26/04-27/04-28. 분할 SHA-256: `32135c877ee01880c0c2857cc7b9ccd3d992a91ab16467f2cd5c28d90295efcc`. v4 생성기 설정을 복사했고 날짜 간 재고는 초기화한다. 시험 날짜는 아직 평가하거나 학습에 전달하지 않았다.

이 새 실험 안에서 3개 시험 날짜는 학습·검증과 겹치지 않는다. 다만 과거 v4 분할에서는 이 3일이 학습에 들어 있었으므로 프로젝트 전체 역사에서 한 번도 본 적 없는 날짜라는 주장은 하지 않는다. 이 점을 논문 초안에 명시해야 한다.

## 현재까지 수행

1. `tools/make_day_split.py`로 학습·검증·시험 각 27/3/3개의 무오류 시나리오를 `logs/marapr33_nominal/`에, 같은 개수의 오류 시나리오를 `logs/marapr33_errors/`에 생성했다. 오류 설정은 초기 기록 오류 0.065, `mix=mixed`, `record_slip_p=0.01`; 무오류는 0과 0이다. 생성 로그는 각 디렉터리 이름 뒤 `_generate.txt` 및 `_valtest_generate.txt`. 생성기는 추적 중인 `scenario.json`, `worlds/warehouse.wbt`를 자체 복구한다.
2. `tools/train_assign_es.py`를 추가했다. 기존 `sched_learned`의 11개 배정 가중치만 학습한다. 에피소드 보상에 대한 대칭 가우시안 섭동 유한차분(antithetic evolution strategies)과 Adam 갱신을 사용한다. `--train` 입력에 `validation`/`test`가 있으면 거부한다. `--cost throughput`은 기존 학습기와 같은 `-units_processed + 10000 × mis_processed`다. 이 코드는 강화학습의 정책 탐색이며 물리 로봇 제어·WMS 확인 정책은 바꾸지 않는다.
3. 실행 시간 점검, 무오류 팀 WES, 경량 시뮬레이터: 03-28 (102유닛) 9.34초, 처리 102, busy 0.259; 03-09 (1078유닛) 16.15초, 처리 291, busy 0.891; 03-22 (5906유닛) 144.9초, 처리 219, busy 0.726. 고부하에서 입고 병목과 미처리가 크므로 처리량만으로 배정 정책 효과를 단정하지 않는다.
4. 매우 작은 학습 점검: 03-01·03-28의 무오류/오류 4시나리오로 ES 3반복, 모집단 6, 배치 2, 난수 0을 실행. 모델 `models/marapr33_es_pilot_r0.json`, 로그 `logs/marapr33_es_pilot_r0.txt`. 세 반복 모두 후보 비용이 각각 동일(`-102`, `-164.5`, `-164.5`)하여 이 작은 입력에서는 학습 신호가 없었다. **성능 개선 증거로 사용하지 않는다.** 다음에는 더 중간 부하의 학습 날짜를 포함해야 한다.
5. `tools/audit_marapr33.py`를 추가해 66개 시나리오의 날짜·분할·주문 수량·오류 건수·환경 동일성을 통과했다. SHA-256과 수급 하한은 `experiments/marapr33_input_manifest.json`에 기록했다. 이 검사는 정책 성능 평가가 아니다.
6. 중간 부하 03-09/03-10/04-06 학습 3일 × 오류 2조건에서 ES와 기존 CEM을 같은 `iters=3, pop=6, batch=3, robots=8, rng=0`으로 **완료**했다. 각각 `models/marapr33_es_small_r0.json`, `models/marapr33_cem_small_r0.json`; 로그는 `logs/marapr33_{es,cem}_small_r0.txt`. 마지막 반복의 같은 배치 후보 비용 최선은 ES -331.3, CEM -331 (처리 유닛이 많을수록 음수). 각 모델의 최종 가중치를 이 숫자로 직접 평가한 것은 아니며, 배치 3과 학습 날짜 3개의 과적합 가능성이 크다. Webots 결과가 아니다.
7. Webots 무오류 검증 04-21 팀 WES 점검은 물리 실행이 시작되고 시뮬레이션 약 230초까지 진행함을 확인했다 (`logs/marapr33_webots_smoke.txt`). 처음 지정한 600초 벽시계 타임아웃으로는 3600초 시뮬레이션을 끝내지 못할 것으로 판단해 **의도적으로 중단했다**. `summary.json`이 없으므로 이 부분 실행은 성능 결과가 아니다. 완주용 `tools/run_marapr33_webots.py`를 추가했다. 13:13 KST부터 오류 조건 팀 WES의 **검증 3일만** 독립 프로세스 그룹으로 실행 중이다. 진단 명령: `pgrep -af run_marapr33_webots.py`, `tail -20 logs/marapr33_webots_driver_verify_errors.txt`, `cat logs/marapr33_webots_ledger.json`. 처음 `validation test`로 시작했다가 시험을 모델 동결 전에 열지 않도록 수십 초 만에 중단·`--parts validation`으로 재시작했다. 이때 생성된 미완료 로그는 `.partial-*`로 보존했다. 시험은 아직 실행하지 않았다.
8. 13:16 KST부터 전체 **학습 날짜 27개 × 오류 조건 2개 = 54개 시나리오를 후보마다 모두 평가하는** 본 학습을 ES와 기존 CEM에 각각 `iters=2, pop=4, batch=0, robots=8, workers=8, rng=0`으로 시작했다. 두 방법 모두 동일한 54개 시나리오와 각 반복의 4개 후보 정책, 총 432 후보 에피소드를 사용한다. 기존 CEM은 코드상 별도의 팀 WES 참조 평가 108회가 추가된다. `batch=0`은 기존 `train_assign.py`의 구현대로 각 저장 시나리오의 초기 배치·오류는 유지하되 에피소드 난수를 `seed=0`으로 덮어쓴다. ES도 똑같이 구현해 짝을 맞췄다. 로그: `logs/marapr33_es_full_r0.txt`, `logs/marapr33_cem_full_r0.txt`. 모델: `models/marapr33_es_full_r0.json`, `models/marapr33_cem_full_r0.json`. 학습은 세션과 독립된 프로세스 그룹으로 시작했으므로 세션이 중단되어도 프로세스가 살아 있는지 `pgrep -af 'train_assign'`로 확인한다. 모든 반복 완료와 모델 `history` 길이 2를 확인하기 전에는 Webots에서 이 모델을 사용하지 않는다.
9. 세션 중단에 대비해 `tools/continue_marapr33.py`를 독립 프로세스 그룹에서 실행 중이다. `logs/marapr33_orchestrator.txt`가 진행 로그다. 이 프로세스는 두 본 학습 모델의 `history`가 모두 2이고 오류 조건 검증의 팀 WES 3일이 모두 완주할 때까지 기다린다. 이후 순서대로 (a) 오류 조건 ES/CEM 검증 3일, (b) 오류 조건 WES/CEM/ES 시험 3일, 시간이 남으면 (c) 무오류 조건 ES/CEM 검증·시험 3일씩 실행한다. 누락/실패가 있으면 다음 단계로 진행하지 않는다. 월요일 10:45 KST 이후 새 실행을 시작하지 않는다. **시험 입력은 검증 완료 전에는 열지 않는다.** 완료 중간 결과는 `logs/marapr33_webots_ledger.json`, `experiments/marapr33_webots_report.json`, 사람이 읽는 `experiments/marapr33_webots_results.md`에 기록한다. 완료 모델·보고서는 단계별 자동 로컬 커밋하고 마지막에 생성된 월드·시나리오·텍스처 변경을 복구한다. Webots 본 실행과 orchestrator를 동시에 중복 시작하면 동일한 추적 월드/시나리오를 덮어쓰므로 수동 실행 전 `pgrep -af 'continue_marapr33|run_marapr33_webots'`를 확인한다.

## 아직 필요한 일 (우선순위)

1. **작업 트리 청소:** `gen_world.py`가 `webots/textures/gen/`의 추적 PNG 168개를 다시 생성한다. 한 차례 `git restore webots/textures/gen`으로 복구했으나 04-21 Webots 점검용 월드를 다시 생성하여 현재 다시 수정 상태일 수 있다. Webots 실행 중에는 월드·시나리오를 교체하지 말고 종료 후 `git restore webots/textures/gen webots/scenario.json webots/worlds/warehouse.wbt`로 복구한다. 그 전에 `git status --short`를 검토한다.
2. **입력 사전 점검:** `tools/audit_marapr33.py`는 완료했고 `experiments/marapr33_input_manifest.json`에 기록했다. 이후 실험 명령, 시작/종료 시각, 정책 가중치 해시, `VERIFY_*` 환경값, 실패/재실행 여부를 실행 manifest에 추가해야 한다.
3. **본 학습 확인:** 위 54개 시나리오 전체 평가가 끝날 때까지 두 로그를 확인한다. 완료되면 모델 `history` 길이 2, 모든 시나리오 경로가 `train/`뿐인지, 비용 `throughput`, 로봇 8, 무오류/오류 모두 27개인지 확인한다. 계산 예산상 독립 난수 0 하나만 사용했고 규약 기본안인 0/1/2는 충족하지 못했으므로 최종 근거의 제한이다.
4. **검증:** 3일 × 2오류 조건을 같은 시나리오로 팀 WES, 기존 CEM, ES에서 짝지어 Webots 평가한다. 실행기는 `tools/run_marapr33_webots.py`: 생성된 월드에 오류 포함 원본 시나리오를 덮어쓰고 실행하며 체크포인트를 보존한다. `run_env.json`의 정책·가중치·VERIFY 설정과 `summary.json`, `events.jsonl`, `duration_s`, 주문 수량을 검증해야 한다. 로봇 정체나 타임아웃은 제외하지 않는다. 헝가리안은 시간 부족으로 우선순위에서 제외했고 향후 추가할 수 있다.
5. **시험:** 가중치/비교 규칙을 검증 전에 모두 동결하고, 04-26/27/28에서 같은 WES·CEM·ES를 각 조건에 한 번 평가한다. 결과를 보고 가중치나 오류율을 바꾸면 이 시험은 더 이상 미관측이 아니다.
6. `tools/analyze_marapr33.py`로 날짜별 짝지은 `units_processed` 차이와 `mis_processed`, `mis_shipped`, 결측을 보고한다. 10,000회 날짜 단위 재표본추출 구간을 쓰며 3일 시험 구간은 매우 불확실함을 명시한다. 논문 `docs/paper/template/main.tex`은 결과가 확정되기 전에는 기존 표를 새 실험 결과라고 바꾸지 않는다.

## 재시작 확인 명령

```bash
cd /home/misys/capstone/capstone-cem-rl
git status --short
git branch --show-current
cd webots
tail -30 logs/marapr33_es_pilot_r0.txt
find logs/marapr33_nominal logs/marapr33_errors -name '*.json' | wc -l
tail -30 logs/marapr33_es_full_r0.txt logs/marapr33_cem_full_r0.txt
tail -30 logs/marapr33_webots_driver_verify_errors.txt logs/marapr33_orchestrator.txt
pgrep -af 'train_assign|run_marapr33_webots|continue_marapr33'
```

모델/시나리오/실행 로그는 `webots/logs/` gitignore에 의해 추적되지 않는다. 제출·공유 시에는 위 문서 및 소형 모델 파일을 커밋하고, 재현에 필요한 manifest와 결과 요약을 추적 가능한 위치에 복사하거나 로그 묶음을 별도 보관해야 한다. 아직 커밋·푸시하지 않았다.
