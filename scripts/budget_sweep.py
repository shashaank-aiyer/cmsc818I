"""Budget sweep (finer grid of the spec §9.2 B-sensitivity, up to B=1000): v2 dataset arms, primary oracle,
perm replay, alpha = 0.5, R=200 CRN seeds, outer bootstrap 100x50 at every B.
Note: pools hold M=250 draws/arm, so for B > 250 per arm the replay reuses each arm's responses
(block permutations); coverage is capped by the classes present in the pool.
  ./.venv/bin/python scripts/budget_sweep.py --model phi-4 --B 1000
"""
from __future__ import annotations

import os

for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse
import copy
import json
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run_crn_sim as sim  # noqa: E402

OUT = ROOT / "results" / "budget_sweep"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True)
    ap.add_argument("--B", type=int, required=True)
    a = ap.parse_args()
    cfg = copy.deepcopy(yaml.safe_load((ROOT / "configs/experiment.yaml").read_text()))
    cfg["bandits"]["B"] = a.B
    sim.SAMPLING = "perm"
    sets, raw = sim.load_oracle(ROOT / f"results/oracle_v2_vllm/oracle_{a.model}.parquet")
    OUT.mkdir(parents=True, exist_ok=True)
    tag = f"{a.model}_B{a.B}"
    per, cur, P, cwes, opt, n_star = sim.simulate_env(sets, cfg, cfg["sim"]["R"], cfg["sim"]["crn_seed_base"])
    boot = sim.outer_bootstrap(sets, cfg, cfg["analysis"]["outer_bootstrap"], cfg["analysis"]["outer_bootstrap_seeds"])
    pair = sim.paired_table(per, opt, boot, cfg["analysis"]["equivalence_margin_frac_of_opt"])
    per.to_csv(OUT / f"perseed_{tag}.csv", index=False)
    pair.to_csv(OUT / f"paired_{tag}.csv", index=False)
    cur.groupby(["policy", "t"])[["cum_reward", "unique", "cum_hits"]].mean().reset_index() \
       .to_csv(OUT / f"curves_{tag}.csv", index=False)
    (OUT / f"env_{tag}.json").write_text(json.dumps({"model": a.model, "B": a.B, "opt_fluid": opt,
                                                     "pool_classes": len(cwes), "n_star": n_star.tolist()}, indent=1))
    print(f"[{tag}] done OPT={opt:.2f}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
