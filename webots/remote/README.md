# 원격 PC에서 실험 실행 (Linux, sudo 없이)

## 탐색 v11: 입고 흐름 — 거르기, 학습, 확인 (지금 돌릴 것)

적치가 배정 후보에서 밀리지 않게 하기, 적치 가산점, 크로스도킹(대기칸 → 출고 레인 직행), 그리고 가산점 가중치 학습. 거르기(학습 16일) → 학습 → 확인(평가 16일)을 한 번에 돈다. 설계와 규칙: `webots/docs/probe11_design.md`.

```bash
cd ~/capstone
nohup bash webots/remote/run_probe11.sh 12 > probe11.log 2>&1 &
tail -f probe11.log
```

- v9·v8 시나리오 파일을 쓰므로 새로 만드는 시나리오가 없다. 12개 기준 약 14–19시간.
- 끊기면 같은 명령으로 이어서 돈다. `RESULT FILE` 두 개(`probe11_study_screen_*`, `probe11c_study_confirm_*`)를 보내면 된다.

## 탐색 v10: 구역 운영과 주문 단위 묶기, 1단계 거르기

선반을 2·4개 구역으로 나눈 구역 운영과, 같은 주문을 한 묶음에 담는 주문 단위 묶기를 배치 피킹(먼저 온 순서, 3개)과 비교한다. v9와 같은 날짜·조건·시나리오 파일을 써서 새로 만드는 시나리오가 없다. 설계와 기준: `webots/docs/probe10_design.md`.

```bash
cd ~/capstone
nohup bash webots/remote/run_probe10.sh 12 > probe10.log 2>&1 &
tail -f probe10.log
```

- `screen` 480회, 12개 기준 약 8–9시간. 끊기면 같은 명령으로 이어서 돈다.
- 마지막 `RESULT FILE`(`probe10_study_screen_*.json.gz`)을 보내면 된다.

## 탐색 v9: 배치 피킹 위에 얹는 세 가지 변화, 1단계 거르기

레인 늦게 정하기(3·5개), 적치 다음 출고, 쉬는 로봇 위치(제자리·바쁜 통로)를 배치 피킹(먼저 온 순서, 3개)과 비교한다. v4 학습용 16일만 쓴다. 설계와 기준: `webots/docs/probe9_design.md`.

```bash
cd ~/capstone
nohup bash webots/remote/run_probe9.sh 12 > probe9.log 2>&1 &
tail -f probe9.log
```

- 순서: XL 시나리오 생성(학습 16일 × 2종, 약 1시간) → `screen`(576회). 12개 기준 약 10–11시간.
- 끊기면 같은 명령으로 이어서 돈다. 마지막 `RESULT FILE`(`probe9_study_screen_*.json.gz`)을 보내면 된다.

## 탐색 v8: 한 번에 여러 개 담기, 넓은 창고, 큰 로봇 무리

로봇이 상자를 최대 3개 싣고 여러 선반을 도는 배치 피킹, XL 창고(800칸), 로봇 최대 32대, 3일치 수요에서 묶기 규칙과 지나가며 읽기를 본다. 설계와 판정 규칙: `webots/docs/probe8_design.md`.

```bash
cd ~/capstone
nohup bash webots/remote/run_probe8.sh 12 > probe8.log 2>&1 &
tail -f probe8.log
```

- 순서: XL 시나리오 생성(32개, 약 1시간) → `main`(768회, 가장 김) → `reads`(256회) → `cap5`(128회) → `all`. 12개 기준 약 17–18시간.
- 끊기면 같은 명령으로 이어서 돈다. 마지막 `RESULT FILE`(`probe8_study_all_*.json.gz`)을 보내면 된다.

## 탐색 v7: 미리 돌려보는 배정과, 그걸 배운 빠른 점수

H 위에서 후보 작업을 2분 앞까지 미리 돌려보고 고르는 배정, 실제 상태를 다 아는 상한, 그 선택을 배운 선형 점수(CEM 아님)를 4조건에서 본다. 설계와 판정 규칙: `webots/docs/probe7_design.md`.

```bash
cd ~/capstone
nohup bash webots/remote/run_probe7.sh 12 > probe7.log 2>&1 &
tail -f probe7.log
```

- 순서: `base`(512회) → `look`(미리 돌려보기, 128회, 가장 김) → `distil`(점수 맞춤, 몇 분) → `dist`(128회) → `bound`(상한, 64회) → `long`(32회) → `all`. 12개 기준 약 16–18시간.
- 미리 돌려보기 한 회가 일반 실행보다 수십 배 무겁다. 끊기면 같은 명령으로 이어서 돈다.
- 마지막 `RESULT FILE`(`probe7_study_all_*.json.gz`)을 보내면 된다. 중간에 멈추면 그때까지 나온 마지막 파일.

## 탐색 v6: 웨이브를 묶어서 내보내는 창고

주문을 5분·15분마다 묶어 내보내 쉬는 로봇이 여럿인 상황을 만들고, 짝짓기 방법(best-first vs Hungarian)과 학습한 배정을 본다. 설계와 판정 규칙: `webots/docs/probe6_design.md`.

```bash
cd ~/capstone
nohup bash webots/remote/run_probe6.sh 12 > probe6.log 2>&1 &
tail -f probe6.log
```

- 순서: `core`(2,304회, 약 4시간) → `reads`(384회) → `train`(재학습 1번, 약 1.5–2시간) → `learned`(384회) → `all`(합치기만). 12개 기준 약 8시간.
- 끊기면 같은 명령으로 이어서 돈다. 마지막 `RESULT FILE`(`probe6_study_all_*.json.gz`)을 보내면 된다.

## 탐색 v5: 속도가 다른 로봇이 섞인 창고

느리고 큰 로봇이 섞인 창고에서 지나가며 읽기, 속도를 아는 배정, 학습 점수(v4 그대로 / 로봇 속도 특징을 넣어 두 번 다시 학습)를 본다. 설계와 판정 규칙: `webots/docs/probe5_design.md`.

```bash
cd ~/capstone
git pull
nproc; free -g
nohup bash webots/remote/run_probe5.sh 12 > probe5.log 2>&1 &
tail -f probe5.log
```

- `12`는 동시에 돌리는 수다. 다른 작업(GPU 학습 등)과 같이 돌리면 `nproc`에서 그 작업 몫(4–6)을 뺀 수로 한다.
- 순서: `core`(2,304회, 약 5시간) → `train`(재학습 2번, 약 3시간) → `learned`(192회, 약 30분) → `comp`(768회, 약 1.5시간) → `all`(합치기만). 12개 기준 약 10–11시간, 8개면 약 1.5배.
- 일부만 돌리려면 두 번째 인자로 단계를 준다. 예: `bash webots/remote/run_probe5.sh 8 core,train,learned,all`
- 끊기면 같은 명령으로 이어서 돈다. 마지막 `RESULT FILE`(`probe5_study_all_*.json.gz`)을 보내면 된다. 중간에 멈추면 그때까지 나온 마지막 파일.

## 탐색 v4 + 예약 날짜

명시적 확인과의 비교, 정확도를 넣은 학습, 9–10월 예약 날짜(한 번 연다). 설계와 판정 규칙: `webots/docs/probe4_design.md`.

```bash
cd ~/capstone
git pull
nohup bash webots/remote/run_probe4.sh 12 > probe4.log 2>&1 &
tail -f probe4.log
```

순서: 시나리오(예약 날짜 25일 × 6묶음, 약 15분) → 예약 날짜(900 에피소드, 약 1.5시간) → 명시적 확인 비교(2,304, 약 3시간) → 학습 μ=0·20(약 4시간) → 학습 평가 → 합치기. 전체 약 9–10시간. 결과 파일은 `holdout_study_main_*.json.gz`와 마지막 `probe4_study_all_*.json.gz` 두 개를 보내면 된다(중간에 멈추면 그때까지 나온 파일).

## 탐색 v3: 지나가며 읽기 주 효과

주 효과(레이아웃·밀도·오류 종류, 32일), 강건성, 짝짓기 곡선. 설계와 판정 규칙: `webots/docs/probe3_design.md`.

```bash
cd ~/capstone
git pull
nohup bash webots/remote/run_probe3.sh 12 > probe3.log 2>&1 &
tail -f probe3.log
```

시나리오(10묶음 × 32일, 약 30분) → `core`(3,328 에피소드, 약 5시간) → `frontier`(768, 약 2시간) → `all`(합치기만). 단계마다 `RESULT FILE`이 나온다. 마지막 파일을 보내면 되고, 중간에 멈춰야 하면 `core` 파일만 보내도 주 효과·밀도·강건성은 판정할 수 있다.

## Webots 확인: 지나가며 읽기 (v3와 같이 돌릴 것)

v3를 시작한 뒤 아무 때나 실행하면 된다. v3가 시나리오를 다 만들 때까지 기다렸다가 시작한다.

```bash
cd ~/capstone
git pull
nohup bash webots/remote/run_webots_passive.sh 2 > webots_passive.log 2>&1 &
tail -f webots_passive.log
```

`2`는 동시에 띄우는 Webots 수다. 24회(3일 × ghost·hidden 20% × team·H × 읽기 끔/켬), 로봇 4대, 기본 레이아웃. v3와 함께 돌면 4–6시간 예상. 마지막 줄의 `RESULT FILE: .../webots_passive_<시각>.json.gz`를 보내면 된다. 끊기면 같은 명령으로 이어서 돈다.

## 방향 탐색 v2

잇기 상한, 지나가며 읽기를 살리는 짝짓기, 읽기 강건성, 오류 지도, 적치 칸 규칙. 설계와 판정 규칙: `webots/docs/probe2_design.md`.

```bash
cd ~/capstone
git pull
nohup bash webots/remote/run_probe2.sh 12 > probe2.log 2>&1 &
tail -f probe2.log
```

새 시나리오(7묶음 × 16일, 10–20분)를 만든 뒤 약 1,500 에피소드를 돈다(3–4시간 예상). v1에서 끝난 같은 변형은 다시 돌리지 않는다(`results/partial/probe_v1.jsonl`을 지우지 말 것). 마지막 줄의 `RESULT FILE: .../probe2_study_main_<시각>.json.gz` 하나를 보내면 된다.

## 방향 탐색 v1

규모와 짝짓기 구조, 빈 이동과 작업 잇기, 지나가며 읽기(확인 얹기)를 한 번에 잰다. 설계와 판정 규칙: `webots/docs/probe_design.md`.

```bash
cd ~/capstone
git pull
nohup bash webots/remote/run_probe.sh 12 > probe.log 2>&1 &
tail -f probe.log
```

시나리오를 먼저 만들고(5묶음 × 16일, 10–20분) 1,024 에피소드를 돈다(2–3시간 예상). 마지막 줄의 `RESULT FILE: .../probe_study_main_<시각>.json.gz` 하나를 보내면 된다. 끊기면 같은 명령으로 이어서 돈다. 다른 실험이 돌고 있으면 시작하지 않는다.

## 배정 연구 v2: 확인 작업 기한

v1 실행(`run_assign.sh`)이 돌고 있으면 먼저 멈춘다. 같은 중간 결과 파일을 쓰기 때문이다.

```bash
pkill -f run_assign.sh; pkill -f assign_train.py; pkill -f train_assign.py; pkill -f bound_study.py
cd ~/capstone
git pull
nohup bash webots/remote/run_deadline.sh 12 > deadline.log 2>&1 &
tail -f deadline.log
```

약 1000 에피소드, 1.5시간 안팎. v1 stage1에서 끝난 결과는 다시 돌리지 않는다. 마지막 줄의 `RESULT FILE: .../assign_deadline_main_<시각>.json.gz` 하나를 보내면 된다. 설계와 판정 규칙: `webots/docs/assign_study_design.md`의 v2 절.

## 배정 연구 v1 (로봇 4·6·8대)

이미 clone한 원격에서:

```bash
cd capstone
git pull
nohup bash webots/remote/all_assign.sh 12 > assign.log 2>&1 &
tail -f assign.log
```

`12`는 작업자 수다. 셋업은 이미 된 부분은 건너뛰고, 고르게 나눈 지역 시나리오 생성과 Webots 라이브러리 보완(`libsndio.so.7` 등, sudo 없이)만 새로 한다. 그다음 차례로:

1. `stage1`: 팀 WES, 휴리스틱, H, 8대로 학습한 가중치를 로봇 4·6·8대 × 지역 2가지에서 평가 (1260 에피소드, 약 1.5–2시간)
2. 로봇 6대용 가중치 학습(greedy, Hungarian) 후 평가
3. 로봇 4대용 가중치 학습 후 평가

학습 한 번에 약 3–4시간이 걸려 전체는 하루 가까이 걸린다. 단계가 끝날 때마다 `RESULT FILE: .../webots/results/assign_study_<단계>_<시각>.json.gz`가 나오고, 각 파일에는 그때까지의 결과가 모두 들어 있다. **가장 최근 파일 하나만** 보내면 된다(`stage1` 파일을 먼저 보내도 된다). 중간에 끊기면 같은 명령으로 이어서 돈다(끝난 에피소드와 학습은 유지). 설계와 판정 규칙: `webots/docs/assign_study_design.md`.

```bash
scp <원격>:capstone/webots/results/assign_study_*.json.gz .
```

## 상한 측정 (한 번에 실행)

```bash
git clone -b experiment/bound-study-20261130 https://github.com/graviny/capstone.git
cd capstone
nohup bash webots/remote/all.sh quick > all.log 2>&1 &
tail -f all.log
```

`all.sh`는 다음을 차례로 한다. 설치는 모두 저장소 안의 `.runtime/`에만 한다.

1. micromamba와 Python 3.11 환경(numpy, scipy, pillow, pytest)
2. Webots R2025a (tar 압축본, sudo 불필요)
3. 상한 측정용 시나리오 생성 (학습·검증 날짜만, 시험 날짜는 만들지 않음). 3·4월 실험 때의 시나리오 해시와 같은지 확인
4. 테스트, 화면 없는 Webots 짧은 실행(120초) 점검
5. 상한 측정 실행. 결과는 파일 하나로 저장

## 결과 파일

마지막 줄에 `RESULT FILE: .../webots/results/bound_study_<profile>_<시각>.json.gz` 가 나온다. 이 파일 하나만 받아 오면 된다.

```bash
scp <원격>:capstone/webots/results/bound_study_quick_*.json.gz .
```

파일에는 설계, 실행 환경(코드 커밋, CPU·GPU, 패키지 버전), 입력 해시 점검, 셋업 결과, 모든 에피소드 결과가 들어 있다. 표로 보려면 `python webots/tools/bound_report.py <파일>`.

## 프로필

| 프로필 | 내용 | 에피소드 |
|---|---|---:|
| `smoke` | 2일, 변형 2개, 정책 2개, 600초 | 8 |
| `quick` | 학습 7일 + 검증 3일, 변형 13개, 정책 5개, 환경 시드 1개 | 650 |
| `full` | 학습 27일 + 검증 3일, 변형 13개, 정책 5개, 환경 시드 3개 | 5850 |

에피소드 하나는 가벼운 날 10–20초, 주문이 많은 날(예: 03-22, 5906개)은 수 분이 걸린다(랩 서버 기준 팀 WES 약 145초, Hungarian-CEM은 더 느림). 작업자 22개 정도면 `quick`은 대략 30분–1시간, `full`은 반나절 정도로 예상한다. 진행 중에 남은 시간이 표시된다. 중간에 끊겨도 같은 명령을 다시 실행하면 이어서 돈다(`results/partial/`).

```bash
bash webots/remote/run_bounds.sh full        # 셋업이 끝난 뒤 다른 프로필만 돌릴 때
bash webots/remote/run_bounds.sh full 16     # 작업자 수 지정 (기본: CPU 수 - 2)
```

## 문제가 생기면

- 셋업 기록: `webots/results/setup.log`, 요약: `webots/results/setup_report.json`
- Webots 점검 실패(`status_smoke: fail`)는 상한 측정에는 영향이 없다(경량 시뮬레이터만 쓴다). `webots/results/webots_smoke_stdout.txt`를 같이 받아 오면 된다.
- Webots 없이 셋업만: `bash webots/remote/setup.sh --skip-webots`
