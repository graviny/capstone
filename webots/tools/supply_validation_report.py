"""Report frozen supply-policy validation; resample paired dates, not error rows."""
import argparse
import gzip
import itertools
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def percentile(values, p):
    ordered = sorted(values)
    at = (len(ordered) - 1) * p
    lo = int(at)
    hi = min(lo + 1, len(ordered) - 1)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (at - lo)


def summarize(bundle):
    if (bundle['episodes_ok'] != bundle['episodes_planned'] or bundle['failures']
            or bundle['missing_inputs']):
        raise ValueError('Validation is incomplete or contains failed episodes')
    variants = {v['name']: v for v in bundle['design']['variants']}
    groups = defaultdict(dict)
    for row in bundle['rows']:
        variant = variants[row['variant']]
        key = (row['robots'], variant['error'], row['date'], row['env_seed'])
        if variant['mode'] in groups[key]:
            raise ValueError(f'duplicate result: {key}')
        groups[key][variant['mode']] = row
    modes = list(dict.fromkeys(v['mode'] for v in variants.values() if v['mode'] != 'baseline'))
    result = []
    for n in (4, 8, 14, 32):
        for mode in modes:
            pairs = [(g['baseline'], g[mode]) for key, g in groups.items() if key[0] == n]
            by_date = defaultdict(lambda: [0, 0])
            for baseline, candidate in pairs:
                by_date[baseline['date']][0] += baseline['processed']
                by_date[baseline['date']][1] += candidate['processed']
            date_values = list(by_date.values())
            bootstrap = []
            for sample in itertools.product(date_values, repeat=len(date_values)):
                base = sum(x[0] for x in sample)
                bootstrap.append(100 * (sum(x[1] for x in sample) - base) / base)
            b = [x[0] for x in pairs]
            c = [x[1] for x in pairs]
            base_total = sum(x['processed'] for x in b)
            candidate_total = sum(x['processed'] for x in c)
            row = dict(robots=n, mode=mode, pairs=len(pairs), dates=len(by_date),
                       baseline=base_total, processed=candidate_total,
                       gain_pct=100 * (candidate_total-base_total) / base_total,
                       date_bootstrap_ci95_pct=[percentile(bootstrap, .025), percentile(bootstrap, .975)],
                       date_wins=sum(y > x for x, y in date_values),
                       date_ties=sum(y == x for x, y in date_values),
                       date_results=dict(by_date))
            for field in ('order_lead_all_s', 'busy_share', 'buffer_occ_mean',
                          'lane_occ_mean', 'no_work_share', 'idle_with_work_share'):
                row[field] = sum(x[field] for x in c) / len(c)
                row['baseline_'+field] = sum(x[field] for x in b) / len(b)
            for field in ('mis_processed', 'mis_shipped', 'wms_rejected', 'missed_cutoffs',
                          'inbound_staged', 'inbound_unloaded'):
                row[field] = sum(x[field] for x in c)
                row['baseline_'+field] = sum(x[field] for x in b)
            for label, values in (('', c), ('baseline_', b)):
                row[label+'distance_m'] = sum(sum(t['m'] for t in x['robot_travel'].values()) for x in values)
                row[label+'putaways'] = sum(x['tasks_done'].get('PUTAWAY', 0) for x in values)
                row[label+'direct_completed'] = sum(x['cross_dock']['completed'] for x in values)
            row['converted'] = sum(x['supply_controls']['dynamic_cross_dock_converted'] for x in c)
            result.append(row)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('bundles', type=Path, nargs='+')
    ap.add_argument('--out', type=Path, default=ROOT/'experiments/supply_validation_results.json')
    ap.add_argument('--markdown', type=Path, default=ROOT/'docs/supply_validation_results.md')
    args = ap.parse_args()
    results = []
    lines = ['# 고정 공급 정책 검증 결과', '',
             '정책 선택에는 03-06·04-21만 사용했다. 검증은 사전 지정한 01-11·02-13·05-05·07-07이며, '
             '프로젝트 전체에서 처음 보는 날짜라는 뜻은 아니다. 예약 시험 25일은 사용하지 않았다.', '',
             '처리량은 3,600초 내 정확한 PICK 완료 수다. 표의 개수는 4일×두 오류 조건의 합계이며, '
             '주문 시간은 미완료 주문을 종료 시점까지 포함한 평균이다. '
             '95% 구간은 두 오류 조건을 날짜별로 묶은 짝 bootstrap(4일, 256개 재표본)이다. '
             '날짜 수가 적으므로 넓은 일반화 근거로 쓰지 않는다.', '']
    for path in args.bundles:
        with gzip.open(path, 'rt') as f:
            bundle = json.load(f)
        cells = summarize(bundle)
        results.append(dict(bundle=str(path), cells=cells, episodes=bundle['episodes_ok']))
        physical = '원래 입·출고 조건' if 'default' in bundle['design']['name'] else '입·출고 제약 완화 조건'
        lines += [f'## {physical}', '', f'원자료: `{path}`. {bundle["episodes_ok"]}회 완료.', '',
                  '| 로봇 | 정책 | 기준 처리량 | 후보 처리량 | 변화 | 날짜 95% 구간 | 이긴 날 | 주문 시간(기준→후보, 초) |',
                  '|---:|---|---:|---:|---:|---:|---:|---:|']
        for r in cells:
            lo, hi = r['date_bootstrap_ci95_pct']
            lines.append(f'| {r["robots"]} | {r["mode"]} | {r["baseline"]} | {r["processed"]} | '
                         f'{r["gain_pct"]:+.2f}% | [{lo:+.2f}, {hi:+.2f}]% | '
                         f'{r["date_wins"]}/{r["dates"]} | '
                         f'{r["baseline_order_lead_all_s"]:.1f}→{r["order_lead_all_s"]:.1f} |')
        lines += ['', '| 로봇 | 정책 | 적치 완료(기준→후보) | 직접 출고 완료 | 운반 중 전환 | 가동률(기준→후보) | 오처리/오출고/거부 |',
                  '|---:|---|---:|---:|---:|---:|---:|']
        for r in cells:
            lines.append(f'| {r["robots"]} | {r["mode"]} | {r["baseline_putaways"]}→{r["putaways"]} | '
                         f'{r["direct_completed"]} | {r["converted"]} | '
                         f'{r["baseline_busy_share"]:.1%}→{r["busy_share"]:.1%} | '
                         f'{r["mis_processed"]}/{r["mis_shipped"]}/{r["wms_rejected"]} |')
        lines.append('')
    lines += ['## 해석 범위', '', '고정 후보는 튜닝한 후보들 중 선택한 정책이며 전역 최적성을 보장하지 않는다. '
              '학습을 새로 수행한 결과가 아니다. 운반 중 전환은 LiteSim 전용이며 Webots에서는 명시적으로 거부한다. '
              '원래 물리 조건과 제약 완화 조건의 차이를 정책 효과와 혼동하지 않는다.', '',
              '기존 Probe의 feasible/no_work 및 stock 대기는 가용 선반 기록 기준이다. '
              '버퍼 직접 출고·운반 중 전환의 실행 가능성을 모두 반영하지 않으므로 후보 간 정확한 대기 원인 분해로 쓰지 않는다.', '',
              '## 재실행', '', '기본 명령은 입력 시나리오의 원래 물리 조건을 유지한다. '
              '제약 완화 조건 재현에는 `--benchmark-conditions`를 붙인다. '
              '짝 비교는 같은 입력·로봇 수·시드에 `--baseline`을 추가한다.', '',
              '```bash', 'python tools/run_supply_policy.py \\',
              '  --scenario logs/crossdock_lrg_mixed_base/train/2023-01-11_s42_l0.065.json \\',
              '  --robots 8 --env-seed 0 --out results/supply_selected_example.json', '```', '']
    args.out.write_text(json.dumps(results, indent=2)+'\n')
    args.markdown.write_text('\n'.join(lines))
    print(args.markdown)
    print(args.out)


if __name__ == '__main__':
    main()
