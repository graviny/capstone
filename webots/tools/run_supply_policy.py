"""Run the frozen supply policy in LiteSim, retaining scenario physics by default."""
import argparse
import json
from pathlib import Path

from bound_study import ROOT, run


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--scenario', type=Path, required=True)
    ap.add_argument('--policy-file', type=Path, default=ROOT/'experiments/supply_selected_policy.json')
    ap.add_argument('--robots', type=int, default=8)
    ap.add_argument('--env-seed', type=int, default=0)
    ap.add_argument('--duration', type=float)
    ap.add_argument('--baseline', action='store_true', help='disable supply features for a paired H reference')
    ap.add_argument('--benchmark-conditions', action='store_true',
                    help='explicitly apply the relaxed belt/outbound tuning conditions')
    ap.add_argument('--out', type=Path, required=True)
    args = ap.parse_args()
    if args.robots < 1:
        ap.error('--robots must be positive')
    if 'test' in args.scenario.resolve().parts:
        ap.error('reserved test inputs require a separately authorized test evaluation')
    policy = json.loads(args.policy_file.read_text())
    flags = dict(policy['wms'])
    if args.baseline:
        for key in ('cross_dock', 'cooperative_replan', 'recovery_cross_dock', 'demand_putaway',
                    'dynamic_cross_dock', 'dynamic_cross_dock_transit', 'demand_slotting',
                    'demand_inbound', 'demand_inbound_ready', 'demand_yard'):
            flags[key] = False
    controls = policy['benchmark_controls']
    variant = dict(robots=args.robots, wms=flags, sim=controls['sim'],
                   verify_deadline_s=controls['verify_deadline_s'])
    if args.benchmark_conditions:
        variant.update(belt=controls['belt'], outbound=controls['outbound'])
    label = 'baseline' if args.baseline else policy['selected_mode']
    result = run((label, variant, policy['policy'], str(args.scenario.resolve()),
                  args.env_seed, 10, args.duration, None, None))
    result['supply_policy_file'] = str(args.policy_file)
    result['relaxed_benchmark_conditions'] = args.benchmark_conditions
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2)+'\n')
    if 'error' in result:
        raise SystemExit(result['error'])
    print(json.dumps({k: result[k] for k in ('processed', 'mis_processed', 'mis_shipped',
                                            'wms_rejected', 'cross_dock', 'supply_controls', 'wall_s')}, indent=2))
    print(args.out)


if __name__ == '__main__':
    main()
