"""Summarize complete paired Webots cells; resample dates, never episodes."""
import argparse
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def interval(values, seed=20261129, n=10000):
    if not values:
        return None
    rng = random.Random(seed)
    sims = sorted(statistics.mean(rng.choices(values, k=len(values))) for _ in range(n))
    return [sims[int(0.025 * n)], sims[int(0.975 * n)]]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ledger", type=Path, default=ROOT / "logs/marapr33_webots_ledger.json")
    ap.add_argument("--out", type=Path, default=ROOT / "experiments/marapr33_webots_report.json")
    ap.add_argument("--markdown", type=Path, default=ROOT / "experiments/marapr33_webots_results.md")
    args = ap.parse_args()
    ledger = json.loads(args.ledger.read_text())
    split = json.loads((ROOT / "experiments/split_marapr33_rl.json").read_text())
    cells = defaultdict(dict)
    failures = []
    for run in ledger["runs"]:
        key = (run["part"], run["date"], run["condition"])
        if run["status"] == "complete":
            cells[key][run["policy"]] = run["metrics"]
        else:
            failures.append({k: run[k] for k in ("part", "date", "condition", "policy", "status", "started_utc")})
    comparisons = {}
    for part in ("validation", "test"):
        for condition in ("errors", "nominal"):
            rows = []
            for date in split[part]:
                policy = cells.get((part, date, condition), {})
                rows.append({"date": date, "policies": policy,
                             "es_minus_cem": (policy["es"]["units_processed"] - policy["cem"]["units_processed"])
                             if "es" in policy and "cem" in policy else None})
            diffs = [r["es_minus_cem"] for r in rows if r["es_minus_cem"] is not None]
            comparisons[f"{part}_{condition}"] = {
                "status": "complete" if len(diffs) == len(rows) else "partial",
                "paired_dates": len(diffs), "expected_dates": len(rows), "rows": rows,
                "mean_es_minus_cem_units_processed": statistics.mean(diffs) if diffs else None,
                "bootstrap_95_date_cluster": interval(diffs),
                "accuracy_violations": {p: sum(v.get("mis_processed", 0) + v.get("mis_shipped", 0)
                                                 for row in rows for q, v in row["policies"].items() if q == p)
                                        for p in ("verify", "cem", "es")}}
    result = {"metric": "units_processed", "direction": "higher_is_better", "comparison": "ES minus CEM",
              "reference_engine": "Webots", "bootstrap_resamples": 10000, "bootstrap_seed": 20261129,
              "failure_or_timeout_runs": failures, "comparisons": comparisons}
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    lines = ["# 3·4월 33일 Webots 파일럿 진행 결과", "",
             "이 표는 `marapr33_webots_ledger.json`의 완료된 실행만 집계한다. 빈 셀과 실패는 성공으로 간주하지 않는다.",
             "ES−CEM의 처리 유닛 차이가 양수면 ES가 더 많이 처리했다. 95% 구간은 날짜 단위 10,000회 재표본추출이다.",
             "", "| 분할·조건 | 완료된 짝/예정 | 평균 ES−CEM (유닛) | 95% 구간 | 상태 |",
             "|---|---:|---:|---:|---|"]
    for key, value in comparisons.items():
        mean = value["mean_es_minus_cem_units_processed"]
        ci = value["bootstrap_95_date_cluster"]
        mean_text = f"{mean:.2f}" if mean is not None else "—"
        ci_text = f"[{ci[0]:.2f}, {ci[1]:.2f}]" if ci else "—"
        lines.append(f"| {key} | {value['paired_dates']}/{value['expected_dates']} | "
                     f"{mean_text} | {ci_text} | {value['status']} |")
    lines += ["", "## 날짜별 실행", "",
              "| 분할·조건 | 날짜 | WES 처리 | CEM 처리 | ES 처리 | ES−CEM | 정확성 위반 합계 |",
              "|---|---|---:|---:|---:|---:|---:|"]
    for key, value in comparisons.items():
        for row in value["rows"]:
            pol = row["policies"]
            get = lambda p: str(pol[p]["units_processed"]) if p in pol else "—"  # noqa: E731
            bad = sum(v.get("mis_processed", 0) + v.get("mis_shipped", 0) for v in pol.values())
            diff = row["es_minus_cem"]
            lines.append(f"| {key} | {row['date']} | {get('verify')} | {get('cem')} | {get('es')} | "
                         f"{diff if diff is not None else '—'} | {bad} |")
    lines += ["", f"실패·타임아웃 실행: {len(failures)}건. 상세는 JSON 보고서와 ledger에 있다.",
              "이 날짜들은 원본 신발 주문을 1시간 합성 창고에 압축한 것이며, 입고와 초기 재고는 합성이다.",
              "시험 날짜 3개와 학습 난수 1개는 확증적 우열 판단에 부족하다. 경량 시뮬레이터의 결과는 Webots 성능으로 대체하지 않는다.", ""]
    args.markdown.write_text("\n".join(lines), encoding="utf-8")
    print(json.dumps({k: {"status": v["status"], "paired_dates": v["paired_dates"],
                          "mean_difference": v["mean_es_minus_cem_units_processed"],
                          "interval": v["bootstrap_95_date_cluster"]}
                      for k, v in comparisons.items()}, indent=2))


if __name__ == "__main__":
    main()
