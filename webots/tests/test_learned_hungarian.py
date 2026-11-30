"""Tests for lib/sched_learned_hungarian.py (Hungarian-CEM) and the sched_learned refactor (no Webots needed).

    python -m unittest tests.test_learned_hungarian -v        (from webots/)
tests/data/learned_pre_refactor.json holds the values of sched_learned / train_assign before the
score_pairs/match split (computed with the previous commit's files on the tracked scenario.json).
"""
import copy
import json
import os
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "lib"), str(ROOT / "tools")]

from lite_sim import LiteSim  # noqa: E402
from nav import GridMap  # noqa: E402
from wes_runner import WES  # noqa: E402
import sched_hungarian  # noqa: E402
import sched_learned  # noqa: E402
import sched_learned_hungarian  # noqa: E402

CFG = json.loads((ROOT / "scenario.json").read_text(encoding="utf-8"))
GRID, FIELDS = GridMap(CFG), {}
FIXTURE = json.loads((ROOT / "tests" / "data" / "learned_pre_refactor.json").read_text(encoding="utf-8"))
WEIGHTS = ["models/assign_weights_days30_cem_r0.json", "models/assign_weights_fault_days18_cem_r0.json"]


def bare(rows="all"):
    """A Hungarian-CEM scheduler with only what match() needs; endpoints always possible."""
    h = object.__new__(sched_learned_hungarian.Scheduler)
    h.rows, h.commit = rows, False
    h.match_stats = {"steps": 0, "multi_steps": 0, "differs_from_greedy": 0}
    h.endpoints = lambda s, task, taken: ("src-" + task["task_id"], "dst-" + task["task_id"])
    return h


def decide(h, cands, greedy):
    role_of = {c[1]["task_id"]: "transport" for c in cands}
    idle = [{"id": rid, "role": "transport"} for rid in dict.fromkeys(c[2] for c in cands if not c[3])]
    out = []
    match = sched_learned.Assign.match if greedy else sched_learned_hungarian.Scheduler.match
    match(h, None, cands, role_of, idle, set(), out, {})
    return {(d["robot_id"], d["task_id"]) for d in out}


def lite(module, seed=0, duration=900.0, robots=None, env=None, weights=None):
    cfg = {**CFG, "seed": seed, "robots": CFG["robots"][:robots]}
    tmp = tempfile.mkdtemp()
    events = []
    with mock.patch.dict(os.environ, {"VERIFY_POLICY": "event", "ASSIGN_WEIGHTS": str(Path(tmp) / "none.json"),
                                      **(env or {})}):
        sched = module.Scheduler(cfg) if weights is None else module.Scheduler(cfg, weights=weights)
        wes = WES(cfg, scheduler=sched, log_dir=tmp)
        s = LiteSim(cfg, wes, grid=GRID, fields=FIELDS, event_sink=events.append).run(duration)
    shutil.rmtree(tmp, ignore_errors=True)
    return s, events


class MatchTest(unittest.TestCase):
    def test_two_by_two_example(self):
        # A-P 10, A-Q 9, B-P 9, B-Q 2: greedy fixes A-P and leaves B-Q (12); optimal is A-Q + B-P (18).
        P, Q = {"task_id": "P"}, {"task_id": "Q"}
        cands = [(10, P, "A", False), (9, Q, "A", False), (9, P, "B", False), (2, Q, "B", False)]
        self.assertEqual(decide(bare(), cands, greedy=True), {("A", "P"), ("B", "Q")})
        h = bare()
        self.assertEqual(decide(h, cands, greedy=False), {("A", "Q"), ("B", "P")})
        self.assertEqual(h.match_stats, {"steps": 1, "multi_steps": 1, "differs_from_greedy": 1})

    def test_one_idle_robot_no_busy_same_as_greedy(self):
        rnd = random.Random(1)
        for _ in range(50):
            tasks = [{"task_id": f"T{k}"} for k in range(rnd.randint(1, 6))]
            cands = [(rnd.uniform(-5, 5), t, "A", False) for t in tasks]
            h = bare()
            self.assertEqual(decide(h, cands, greedy=False), decide(bare(), cands, greedy=True))
            self.assertEqual(h.match_stats["multi_steps"], 0)

    def test_busy_robot_match_sends_nothing(self):
        P, Q = {"task_id": "P"}, {"task_id": "Q"}
        cands = [(1, P, "A", False), (5, P, "B", True), (0, Q, "A", False), (-9, Q, "B", True)]
        self.assertEqual(decide(bare(), cands, greedy=False), {("A", "Q")})      # P waits for busy B
        self.assertEqual(decide(bare("idle"), cands, greedy=False), {("A", "P")})  # rows: idle robots only

    def test_commit_is_refused(self):
        with mock.patch.dict(os.environ, {"ASSIGN_COMMIT": "1", "VERIFY_POLICY": "event"}):
            with self.assertRaises(SystemExit):
                sched_learned_hungarian.Scheduler(CFG, weights=[0.0] * len(sched_learned.FEATURES))


class RefactorTest(unittest.TestCase):
    def test_sched_learned_matches_pre_refactor(self):
        for seed in (0, 1, 2):
            for wf in WEIGHTS:
                w, _ = sched_learned.load_weights(ROOT / wf)
                s, _ = lite(sched_learned, seed=seed, weights=w)
                got = {"units_shipped": s["units_shipped"], "mis_shipped": s["mis_shipped"],
                       "auc": s["research_metrics"]["unit_backlog_auc_s"], "dist": sum(s["robot_distance_m"].values())}
                self.assertEqual(got, FIXTURE["lite_900s"][f"{seed}|{Path(wf).name}"], (seed, wf))

    def test_train_episode_greedy_matches_pre_refactor(self):
        import train_assign
        w, _ = sched_learned.load_weights(ROOT / WEIGHTS[0])
        with mock.patch.dict(os.environ, {"VERIFY_POLICY": "event"}):
            got = train_assign.episode((str(ROOT / "scenario.json"), 7, 8, w, "greedy"))
        self.assertEqual(got, FIXTURE["episode"])


class LiteEpisodeTest(unittest.TestCase):
    def test_episode_keeps_the_wms_consistent(self):
        s, _ = lite(sched_learned_hungarian, robots=3)          # few robots: busy robots win tasks too
        self.assertGreater(s["units_shipped"], 0)
        counts = s["wes_stats"]["counts"]
        self.assertFalse({k: v for k, v in counts.items() if k.startswith("anomaly_") or "reject" in k.lower()})
        st = s["wes_stats"]["match_stats"]
        self.assertGreater(st["steps"], 0)
        self.assertLessEqual(st["differs_from_greedy"], st["multi_steps"])

    def test_idle_rows_distance_only_equals_sched_hungarian(self):
        # Each step of a sched_hungarian episode, Hungarian-CEM (idle rows, dist weight -1 only) plans on the
        # same state: same reroutes, as many EXECUTEs, same total robot-to-task distance. Equal-distance ties
        # (two picks of one slot) may go either way, so the pairs themselves are not compared.
        w = [0.0] * len(sched_learned.FEATURES)
        w[sched_learned.FEATURES.index("dist")] = -1.0
        with mock.patch.dict(os.environ, {"VERIFY_POLICY": "event", "ASSIGN_MATCH_ROWS": "idle"}):
            hc = sched_learned_hungarian.Scheduler(CFG, weights=w)
        steps = []
        orig = sched_hungarian.Hungarian.plan

        def both(h, s):
            hc.waiting = copy.copy(h.waiting)
            mine = sched_learned.Assign.plan(hc, s)
            theirs = orig(h, s)
            pos = {r["id"]: r["pos"] for r in s.robots.values()}

            def dist(ds):
                return sum(s.dist(pos[d["robot_id"]], s.pos(d["source"] or d["destination"]))
                           for d in ds if d["action"] == "EXECUTE")
            steps.append(([d for d in mine if d["action"] != "EXECUTE"], [d for d in theirs if d["action"] != "EXECUTE"],
                          len(mine), len(theirs), dist(mine), dist(theirs)))
            return theirs
        with mock.patch.object(sched_hungarian.Hungarian, "plan", both):
            lite(sched_hungarian)
        self.assertGreater(sum(1 for st in steps if st[3] >= 2), 0)       # steps with two or more decisions
        for rr_a, rr_b, na, nb, da, db in steps:
            self.assertEqual(rr_a, rr_b)
            self.assertEqual(na, nb)
            self.assertAlmostEqual(da, db, places=6)


if __name__ == "__main__":
    unittest.main()
