"""Paper figures from the v4-MA logs (docs/cem_v4_marapr_experiment_rulebook.md). Run from webots/:

    python docs/paper/make_figures.py

Writes docs/paper/template/figures/fig_results.pdf (processed units vs supply cap; outbound departures
per region vs the truck-cycle cap) and fig_training.pdf (CEM best per iteration; learned weights).
"""
import glob
import json
from collections import Counter
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "paper" / "template" / "figures"
METHODS = [("Distance-Hungarian", "hungarian", "H"), ("Greedy-CEM", "learned-cem_v4_existing_r0", "cem_v4_existing_r0"),
           ("Hungarian-CEM", "learned-hungarian-hcem_v4_r0", "hcem_v4_r0")]
COLORS = ["#257de0", "#f47230", "#00b894"]          # dataviz reference palette slots 1-3 (validated, light)
HATCH = ["", "//", ".."]                              # second encoding: orange/aqua are < 3:1 on white
TEXT, TEXT2, GRID = "#191919", "#666666", "#e6e6e6"
DAYS = [("04-21", "val"), ("04-24", "val"), ("04-25", "val"), ("04-26", "test"), ("04-27", "test"), ("04-28", "test")]
SUPPLY_CAP = 456                                      # workload_audit.supply_upper_bound_units
TRUCK_CAP = 3600 / 196                                # departures per hour per lane: ~196 s per cycle (load 15 s, return 180 s)

plt.rcParams.update({"font.family": "DejaVu Sans", "font.size": 8, "axes.unicode_minus": False,
                     "pdf.fonttype": 42, "axes.edgecolor": TEXT2, "axes.labelcolor": TEXT,
                     "xtick.color": TEXT2, "ytick.color": TEXT2, "text.color": TEXT})


def run_dir(day, key):
    part = "v4val" if dict(DAYS)[day] == "val" else "v4test"
    (d,) = glob.glob(str(ROOT / "logs" / f"2023-{day}_wms-{key}-event_seed*_{part}_batch"))
    return Path(d)


def style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.yaxis.grid(True, color=GRID, lw=0.6)
    ax.set_axisbelow(True)


def fig_results():
    proc = {(d, m): json.loads((run_dir(d, k) / "summary.json").read_text(encoding="utf-8"))
            ["research_metrics"]["units_processed"] for d, _ in DAYS for m, k, _ in METHODS}
    released = {d: json.loads((run_dir(d, METHODS[0][1]) / "summary.json").read_text(encoding="utf-8"))
                ["units_released"] for d, _ in DAYS}
    fig, (a, b) = plt.subplots(1, 2, figsize=(7.16, 2.6))
    ticks = [f"{d}\n(n={released[d]})" for d, _ in DAYS]   # the day's released units under its date
    w = 0.26
    for i, (m, _, _) in enumerate(METHODS):
        xs = [j + (i - 1) * (w + 0.02) for j in range(len(DAYS))]
        a.bar(xs, [proc[d, m] for d, _ in DAYS], w, color=COLORS[i], hatch=HATCH[i], edgecolor="white", lw=0.6,
              label=m)
    a.axhline(SUPPLY_CAP, color=TEXT2, ls="--", lw=1)
    a.text(-0.45, SUPPLY_CAP + 8, "supply cap 456", ha="left", va="bottom", color=TEXT2, fontsize=7)
    for ax in (a, b):
        ax.axvline(2.5, color=TEXT2, lw=0.6, ls=":")   # left: validation days, right: test days
        ax.set_xticks(range(len(DAYS)), ticks, fontsize=6.5)
    a.set_ylim(0, 560)
    a.set_ylabel("units processed in 1 h")
    a.set_title("(a) Units processed vs. supply cap", fontsize=8, loc="left")
    a.legend(loc="upper right", fontsize=6.5, frameon=False, ncol=3, handlelength=1.2,
             columnspacing=0.8)
    style(a)

    # (b) departures per region, busiest first, Hungarian-CEM runs (other methods within 2 per region)
    blues = ["#1757ac", "#2370cd", "#519ced", "#9dc8f7"]   # sequential blue, ordinal (rank by departures)
    wb = 0.19
    for j, (d, _) in enumerate(DAYS):
        c = Counter(json.loads(l).get("region") for l in open(run_dir(d, METHODS[2][1]) / "events.jsonl",
                                                                encoding="utf-8") if "OUTBOUND_DEPARTED" in l)
        for r, n in enumerate(sorted(c.values(), reverse=True)):
            b.bar(j + (r - 1.5) * (wb + 0.02), n, wb, color=blues[r], edgecolor="white", lw=0.6,
                  label=(["busiest region", "2nd", "3rd", "4th"][r] if j == 0 else None))
    b.axhline(TRUCK_CAP, color=TEXT2, ls="--", lw=1)
    b.text(-0.45, TRUCK_CAP + 0.4, "truck-cycle max (~18)", ha="left", va="bottom", color=TEXT2, fontsize=7)
    b.set_ylim(0, 23)
    b.set_ylabel("outbound truck departures")
    b.set_title("(b) Truck departures per region", fontsize=8, loc="left")
    b.legend(loc="upper right", fontsize=6.5, frameon=False, ncol=4, handlelength=1,
             columnspacing=0.8)
    style(b)
    fig.tight_layout(w_pad=2)
    fig.savefig(OUT / "fig_results.pdf", bbox_inches="tight")
    print({k: v for k, v in proc.items()}, released)


def fig_training():
    models = [json.loads((ROOT / "models" / f"{f}.json").read_text(encoding="utf-8")) for _, _, f in METHODS[1:]]
    fig, (a, b) = plt.subplots(1, 2, figsize=(7.16, 2.3), gridspec_kw={"width_ratios": [1, 1.25]})
    it = [h["iter"] for h in models[0]["history"]]
    std = [-h["standin"] for h in models[0]["history"]]          # same batch for both methods (same rng)
    a.plot(it, std, color=TEXT2, lw=1.5, ls=":", marker="o", ms=3, label="initial weights (same batch)")
    for i, d in enumerate(models):
        a.plot(it, [-h["best"] for h in d["history"]], color=COLORS[i + 1], lw=2, marker="os"[i], ms=4,
               label=METHODS[i + 1][0] + " best candidate")
    a.set_xticks(it)
    a.set_xlabel("CEM iteration")
    a.set_ylabel("mean units processed (batch of 12)")
    a.set_title("(a) Best candidate per iteration (lite sim)", fontsize=8, loc="left")
    a.legend(fontsize=6.5, frameon=False, loc="lower right")
    style(a)

    feats = list(models[0]["weights"])
    hb = 0.38
    for i, d in enumerate(models):
        b.barh([k + (i - 0.5) * (hb + 0.02) for k in range(len(feats))], [d["weights"][f] for f in feats], hb,
               color=COLORS[i + 1], hatch=HATCH[i + 1], edgecolor="white", lw=0.6, label=METHODS[i + 1][0])
    b.axvline(0, color=TEXT2, lw=0.8)
    b.set_yticks(range(len(feats)), [f + (" (always 0)" if f == "slack" else "") for f in feats], fontsize=7)
    b.invert_yaxis()
    b.set_xlabel("learned weight")
    b.set_title("(b) Final weights", fontsize=8, loc="left")
    b.legend(fontsize=6.5, frameon=False, loc="lower left")
    b.spines[["top", "right"]].set_visible(False)
    b.xaxis.grid(True, color=GRID, lw=0.6)
    b.set_axisbelow(True)
    fig.tight_layout(w_pad=2)
    fig.savefig(OUT / "fig_training.pdf", bbox_inches="tight")
    print("standin", [round(x, 1) for x in std])


if __name__ == "__main__":
    fig_results()
    fig_training()
