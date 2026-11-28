"""Post-hoc noise floor for the clairvoyant headroom (not pre-registered).

For each model, pool all 4 x 250 responses, randomly reassign them to 4 pseudo-arms of 250
(destroying any true arm effect), and measure (Clairvoyant - Uniform)/OPT. The distribution over
reassignments is the headroom that sampling noise alone produces at this pool size. Compare with
the real arm assignment. Both perm (spec) and iid replay.
Usage: ./.venv/bin/python scripts/null_headroom.py [--reps 20] [--R 50]
"""
from __future__ import annotations
import argparse, sys
from pathlib import Path
import numpy as np, pandas as pd, yaml
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import run_crn_sim as sim  # noqa: E402

MODELS = ["Qwen2.5-Coder-7B-Instruct-4bit", "phi-4-4bit", "gemma-4-E4B-it-4bit"]  # v1 MLX pools

def headroom(sets, cfg, R, seed):
    per, _, _, _, opt, _ = sim.simulate_env(sets, cfg, R, seed, policies=["Uniform", "Clairvoyant-Greedy"],
                                            keep_curves=False)
    m = per.groupby("policy").reward.mean()
    return (m["Clairvoyant-Greedy"] - m["Uniform"]) / opt

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--reps", type=int, default=20); ap.add_argument("--R", type=int, default=50)
    ap.add_argument("--oracle-dir", default="results/oracle"); ap.add_argument("--out", default=None)
    ap.add_argument("--models", nargs="*", default=None, help="slugs (default: v1 MODELS for results/oracle, else all files)")
    a = ap.parse_args()
    cfg = yaml.safe_load((ROOT / "configs/experiment.yaml").read_text())
    rows = []
    odir = ROOT / a.oracle_dir
    if a.models:
        models = a.models
    elif a.oracle_dir.rstrip("/") == "results/oracle":
        models = MODELS
    else:
        models = sorted(p.stem[len("oracle_"):] for p in odir.glob("oracle_*.parquet")
                        if not any(t in p.stem for t in ("_pilot", "_dryrun")))
    for samp in ["iid", "perm"]:
        sim.SAMPLING = samp
        for slug in models:
            sets, _ = sim.load_oracle(ROOT / a.oracle_dir / f"oracle_{slug}.parquet")
            real = headroom(sets, cfg, a.R, 123_000)
            pooled = [s for arm in sets for s in arm]
            rng = np.random.default_rng(7)
            null = []
            K, n = len(sets), len(pooled) // len(sets)   # pseudo-arms match the real pool size (250 in v1)
            for i in range(a.reps):
                idx = rng.permutation(len(pooled))
                fake = [[pooled[j] for j in idx[k * n:(k + 1) * n]] for k in range(K)]
                null.append(headroom(fake, cfg, a.R, 123_000))
            null = np.array(null)
            rows.append({"sampling": samp, "model": slug, "real": real, "null_mean": null.mean(),
                         "null_p95": np.quantile(null, 0.95), "null_max": null.max(),
                         "p_value": (1 + (null >= real).sum()) / (1 + len(null))})
            print(rows[-1], flush=True)
    out = ROOT / (a.out or "results/sim_metrics/null_headroom.csv"); out.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_csv(out, index=False)

if __name__ == "__main__":
    main()
