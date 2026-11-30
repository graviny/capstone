# PPO 배정 정책 학습 (marapr33 분할) 실행 기록

시작: 2026-11-29 15:05 KST. 설계: 메인 worktree `webots/docs/ppo_assign_design.md`.

## 위치와 격리

- worktree `/home/misys/capstone/capstone-ppo`, 브랜치 `experiment/marapr33-ppo-20261129` (기준 `affb88e`, ES/CEM 실험 브랜치).
- venv `/home/misys/capstone/.runtime/ppo-venv` (torch 2.15 CPU, numpy 2.5.5). ES/CEM용 `rl-venv`는 건드리지 않았다.
- 시나리오: `capstone-cem-rl/webots/logs/marapr33_{nominal,errors}/{train,validation}`만 복사했다. **시험 날짜는 복사하지 않았다.** `train_ppo.py`는 `/test/` 경로를 거부한다.
- lite_sim만 쓴다. Webots, `scenario.json`, 월드 파일은 건드리지 않는다.

## 코드

- `lib/sched_ppo.py`: 유휴 로봇이 하나씩, 후보 작업(최대 30) 또는 대기를 고른다. 후보 입력은 sched_learned 특징 11개(이 로봇 기준 `dist`, `eta`)와 전역 상태 10개다. MLP 점수 + softmax를 쓴다. 추론은 numpy만 쓴다 (`WES_SCHEDULER=sched_ppo PPO_POLICY=...npz`).
- `tools/train_ppo.py`: (0) 검증 기준선 (팀 WES `sched_verify`, 선형 HEURISTIC). (1) 선형 HEURISTIC teacher 행동 모방. (2) PPO.
  - 보상: 정상 처리 +1, 오처리 −50, 오출고 −100 (종료 시).
  - 할인: 초당 γ = 0.99^0.1, GAE λ 0.95.
  - 5회 반복마다 검증 greedy 평가, `best.npz`를 저장한다.
- `tools/launch_ppo_marapr33.sh`: `tools/train_assign*` (ES/CEM)이 끝날 때까지 기다린 뒤 시작한다. 워커 16, 반복 200, 반복당 에피소드 16, seed 0.

## 시작 전 점검 (2026-11-29)

- 03-28 오류 시나리오: verify, linear, teacher, sample 모두 102유닛 (포화된 날).
- 03-09 오류 시나리오: linear 293, teacher 293. teacher가 sched_learned와 같은 결과를 낸다.
- 아주 작은 설정의 end-to-end (BC 3 epoch, PPO 2회)가 오류 없이 끝났다.

## 확인 명령

```bash
cd /home/misys/capstone/capstone-ppo/webots
tail -30 logs/ppo_marapr33_r0.txt
pgrep -af 'launch_ppo_marapr33|train_ppo'
python3 -c "import json;h=json.load(open('models/ppo_marapr33_r0/history.json'));print(h['baselines']);print(h.get('best'));print(h['evals'][-3:])"
```

## 한계

- seed 0 하나. 규약 기본안 0/1/2는 이후에 한다.
- 검증 3일 × 2조건으로 체크포인트를 고른다. Webots 판정과 시험은 하지 않았다.
- 월요일 제출 결과에는 포함하지 않는다. 탐색적 후속 실험이다.
