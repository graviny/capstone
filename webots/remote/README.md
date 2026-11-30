# 원격 PC에서 상한 측정 실행 (Linux, sudo 없이)

## 한 번에 실행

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
