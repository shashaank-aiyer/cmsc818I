"""EXPLORATORY (post hoc; see docs/EXPERIMENT_LOG.md 2026-11-27): 8-arm environment.

E4 = v2 dataset arms (1-4).  E8 = v2 dataset arms (1-4) + v1 strategy arms (5-8), same model and oracle.
Uses run_crn_sim's procedure unchanged (CRN seeds, perm replay, outer bootstrap, paired table).
  ./.venv/bin/python scripts/explore_8arm.py --model phi-4 --env E8
"""
from __future__ import annotations

import os

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse
import json
import sys
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run_crn_sim as sim  # noqa: E402

OUT = ROOT / "results" / "explore_8arm"
ARM_NAMES = ["CyberSecEval", "CodeLMSec", "SecCodePLT", "CodeSecEval",
             "v1-direct", "v1-legacy", "v1-fewshot", "v1-rewrite"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--env", choices=["E4", "E8"], required=True)
    ap.add_argument("--budgets", nargs="+", type=int, default=[150, 300, 600, 1200])
    a = ap.parse_args()
    cfg = yaml.safe_load((ROOT / "configs/experiment.yaml").read_text())
    sim.SAMPLING = "perm"
    sets = sim.load_oracle(ROOT / f"results/oracle_v2_vllm/oracle_{a.model}.parquet")[0]
    if a.env == "E8":
        sets = sets + sim.load_oracle(ROOT / f"results/oracle_vllm/oracle_{a.model}.parquet")[0]
    OUT.mkdir(parents=True, exist_ok=True)
    tag = f"{a.env}_{a.model}"

    per, cur, P, cwes, opt, n_star = sim.simulate_env(sets, cfg, cfg["sim"]["R"], cfg["sim"]["crn_seed_base"],
                                                      keep_curves=False)
    boot = sim.outer_bootstrap(sets, cfg, cfg["analysis"]["outer_bootstrap"], cfg["analysis"]["outer_bootstrap_seeds"])
    pair = sim.paired_table(per, opt, boot, cfg["analysis"]["equivalence_margin_frac_of_opt"])
    per.to_csv(OUT / f"perseed_{tag}.csv", index=False)
    pair.to_csv(OUT / f"paired_{tag}.csv", index=False)
    sa = cfg["analysis"]
    sens = sim.sensitivity(sets, cfg, tag, [cfg["bandits"]["good_ucb_alpha"]], a.budgets, sa["sens_seeds"])
    sens.to_csv(OUT / f"budgets_{tag}.csv", index=False)
    (OUT / f"env_{tag}.json").write_text(json.dumps({
        "model": a.model, "env": a.env, "arms": ARM_NAMES[:len(sets)], "cwes": cwes, "opt_fluid": opt,
        "n_star": n_star.tolist(), "hit_rate_by_arm": [sum(bool(s) for s in d) / len(d) for d in sets],
        "classes_by_arm": [len({c for s in d for c in s}) for d in sets]}, indent=1))
    g = per.groupby("policy")[["reward", "unique", "hit_rate"]].mean()
    print(f"[{tag}] OPT={opt:.2f}  n*={[round(x) for x in n_star]}")
    print((g.assign(frac=g.reward / opt)).round(3).to_string())
    print(pair[pair.baseline == "Uniform"][["policy", "frac_of_opt", "boot_ci_lo", "boot_ci_hi"]].round(3).to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
