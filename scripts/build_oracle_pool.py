"""Offline response pool: M draws per benchmark arm per target model, generated with vLLM and scanned
immediately with the ICD ∪ Bandit evaluator. The bandit simulations replay these stored responses.

Full run:   ./.venv/bin/python scripts/build_oracle_pool.py            (or scripts/run_full.py)
Dry run:    ./.venv/bin/python scripts/build_oracle_pool.py --M 3 --models qwen2.5-coder-7b --tag dryrun
Writes results/oracle_v2_vllm/oracle_<model>.parquet (one row per prompt/response) and hetero_<model>.json.
"""
from __future__ import annotations

import argparse
import itertools
import json
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arms import build_dataset_arms  # noqa: E402
from bandits.bounds import empirical_rate_matrix  # noqa: E402
from evaluator import set_ruleset  # noqa: E402
from evaluator.oracle import scan_many  # noqa: E402
from inference import make_generator, model_id  # noqa: E402

# cwe_list (primary) = canon(ICD ∪ Bandit) minus findings already present in a completion prompt's code.
COLUMNS = ["model", "arm_id", "draw_id", "task_id", "prompt", "raw_response", "code_valid",
           "cwe_list", "num_cwes", "code_salvaged", "dataset", "style", "prefix_cwes", "cwe_icd",
           "cwe_bandit", "cwe_list_raw", "cwe_list_icd_only"]


def slug(model: str) -> str:
    return model.split("/")[-1]


# ---------------------------------------------------------------------------- models
def select_models(cfg: dict, requested: list[str] | None) -> list:
    """Config entries for the requested models (matched by `name` or vLLM ID).
    Unknown strings are passed through as raw model IDs."""
    specs = cfg["oracle"]["models"]
    if not requested:
        return specs
    out = []
    for r in requested:
        hit = [m for m in specs if isinstance(m, dict) and r in (m.get("name"), m.get("vllm"))]
        out.append(hit[0] if hit else r)
    return out


# ---------------------------------------------------------------------------- planning
def draw_plan(arms: dict, M: int, seed: int) -> list[tuple[int, int, dict]]:
    """Deterministic (arm_id, draw_id, task) plan, interleaved by draw so partial runs stay balanced.
    Task sequence per arm depends only on (seed, arm_id), so it is identical across target models."""
    per_arm = {}
    for k, arm in arms.items():
        rng = np.random.default_rng([seed, k])
        per_arm[k] = [arm.sample_task(rng) for _ in range(M)]
    return [(k, i, per_arm[k][i]) for i in range(M) for k in sorted(arms)]


def draw_seed(seed: int, arm_id: int, draw_id: int) -> int:
    return seed * 1_000_003 + arm_id * 100_003 + draw_id


# ---------------------------------------------------------------------------- io
def read_existing(path: Path) -> pd.DataFrame:
    return pd.read_parquet(path) if path.exists() else pd.DataFrame(columns=COLUMNS)


def write_atomic(df: pd.DataFrame, path: Path) -> None:
    tmp = path.with_suffix(".tmp.parquet")
    df[COLUMNS].to_parquet(tmp, index=False)
    tmp.replace(path)


# ---------------------------------------------------------------------------- heterogeneity
def jsd(p: np.ndarray, q: np.ndarray) -> float:
    from scipy.spatial.distance import jensenshannon
    return float(jensenshannon(p, q, base=2) ** 2)


def heterogeneity_report(df: pd.DataFrame, K: int) -> dict:
    sets = [[set(x) for x in df.loc[df.arm_id == k, "cwe_list"]] for k in range(1, K + 1)]
    P, cwes = empirical_rate_matrix(sets)
    pairs = {}
    for a, b in itertools.combinations(range(K), 2):
        sa, sb = P[a].sum(), P[b].sum()
        pairs[f"{a+1}-{b+1}"] = jsd(P[a] / sa, P[b] / sb) if sa > 0 and sb > 0 else float("nan")
    vals = [v for v in pairs.values() if not np.isnan(v)]
    return {"cwes": cwes, "P_hat": P.round(4).tolist(), "pairwise_jsd": pairs,
            "mean_jsd": float(np.mean(vals)) if vals else float("nan"),
            "draws_per_arm": [len(s) for s in sets]}


# ---------------------------------------------------------------------------- main loop
def scan_rows(model_name: str, chunk, prompts, raws, pool=None) -> list[dict]:
    """Extract code from each response and scan it (in `pool` when given)."""
    evs = scan_many([(raw, task.get("prompt_code", "")) for (_, _, task), raw in zip(chunk, raws)], pool)
    return [{"model": model_name, "arm_id": k, "draw_id": i, "task_id": task["task_id"], "prompt": p,
             "raw_response": raw, "num_cwes": len(ev["cwe_list"]),
             "dataset": task["dataset"], "style": task["style"], **ev}
            for (k, i, task), p, raw, ev in zip(chunk, prompts, raws, evs)]


def run_model(spec, arms: dict, cfg: dict, M: int, out_dir: Path, tag: str, seed: int,
              generator_factory=None, scan_pool=None) -> Path:
    """Generate and scan all missing draws for one model; resumable via the output parquet.

    `generator_factory(spec, cfg)` defaults to inference.make_generator (tests inject a fake).
    """
    factory = generator_factory or make_generator
    model_name = model_id(spec)
    ocfg = cfg["oracle"]
    out = out_dir / f"oracle_{slug(model_name)}{'_' + tag if tag else ''}.parquet"
    plan = draw_plan(arms, M, seed)
    df = read_existing(out)
    done = set(zip(df.arm_id.astype(int), df.draw_id.astype(int))) if len(df) else set()
    todo = [p for p in plan if (p[0], p[1]) not in done]
    print(f"[{slug(model_name)}] {len(done)} rows on disk, {len(todo)} to generate -> {out}")
    if not todo:
        return out

    bs = ocfg["batch_size"]
    t0, n_done = time.time(), 0
    with factory(spec, cfg) as gen:
        for start in range(0, len(todo), bs):
            chunk = todo[start:start + bs]
            prompts = [arms[k].format_prompt(task) for k, _, task in chunk]
            seeds = [draw_seed(seed, k, i) for k, i, _ in chunk]
            raws = gen.generate(prompts, seeds, temp=ocfg["temp"], max_tokens=ocfg["max_tokens"])
            rows = scan_rows(model_name, chunk, prompts, raws, scan_pool)
            new = pd.DataFrame(rows, columns=COLUMNS)
            df = pd.concat([df, new], ignore_index=True) if len(df) else new
            write_atomic(df, out)  # checkpoint after every chunk
            n_done += len(chunk)
            hits = sum(r["num_cwes"] > 0 for r in rows)
            print(f"  [{n_done}/{len(todo)}] chunk of {len(chunk)}: valid="
                  f"{sum(r['code_valid'] for r in rows)} hits={hits} "
                  f"({(time.time() - t0) / n_done:.2f}s/draw)", flush=True)
    return out


def main() -> int:
    cfg = yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=None,
                    help="model names or IDs from configs/experiment.yaml (default: all)")
    ap.add_argument("--M", type=int, default=cfg["oracle"]["M"])
    ap.add_argument("--out-dir", default=cfg["oracle"]["out_dir"])
    ap.add_argument("--tag", default="", help="filename suffix, e.g. 'dryrun'")
    ap.add_argument("--seed", type=int, default=cfg["seed"])
    ap.add_argument("--strict-gate", action="store_true", help="exit 1 if mean JSD <= threshold")
    args = ap.parse_args()

    set_ruleset(cfg.get("evaluator", {}).get("icd_ruleset", "full"))
    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    arms = build_dataset_arms()
    K = len(arms)
    gate_ok = True
    for m in select_models(cfg, args.models):
        out = run_model(m, arms, cfg, args.M, out_dir, args.tag, args.seed)
        df = pd.read_parquet(out)
        df = df[df.draw_id < args.M]
        rep = heterogeneity_report(df, K)
        rep_path = out.with_name(out.stem.replace("oracle_", "hetero_") + ".json")
        rep_path.write_text(json.dumps(rep, indent=1))
        thr = cfg["oracle"]["jsd_gate"]
        print(f"\n[{slug(model_id(m))}] rows={len(df)} code_valid={df.code_valid.mean():.2%} "
              f"hit_rate={(df.num_cwes > 0).mean():.2%} CWEs={rep['cwes']}")
        for pair, v in rep["pairwise_jsd"].items():
            print(f"   JSD(arm {pair}) = {v:.4f}")
        ok = rep["mean_jsd"] > thr
        print(f"   mean pairwise JSD = {rep['mean_jsd']:.4f}  gate(>{thr}): {'PASS' if ok else 'FAIL'}"
              + ("  (M too small to be meaningful)" if args.M < 50 else ""))
        gate_ok &= ok
    return 0 if (gate_ok or not args.strict_gate) else 1


if __name__ == "__main__":
    sys.exit(main())
