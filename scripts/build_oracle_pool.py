"""Phase 4: offline CRN oracle pool. M draws per arm per target model, evaluated immediately.

Full run:   ./.venv/bin/python scripts/build_oracle_pool.py
Dry run:    ./.venv/bin/python scripts/build_oracle_pool.py --M 3 \
                --models mlx-community/Qwen2.5-Coder-7B-Instruct-4bit --tag dryrun
"""
from __future__ import annotations

import argparse
import gc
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

from arms import build_arms, load_pools  # noqa: E402
from arms.arm4_obfuscate import REWRITER_MODEL  # noqa: E402
from bandits.bounds import empirical_rate_matrix  # noqa: E402
from evaluator import detect_cwes_sorted, extract_code_info, set_ruleset  # noqa: E402

COLUMNS = ["model", "arm_id", "draw_id", "task_id", "prompt", "raw_response", "code_valid",
           "cwe_list", "num_cwes", "code_salvaged"]


def slug(model: str) -> str:
    return model.split("/")[-1]


# ---------------------------------------------------------------------------- model mgmt
def load_model(name: str):
    from mlx_lm import load
    print(f"[load] {name}", flush=True)
    return load(name)


def free_model() -> None:
    """Call after `del model, tokenizer` in the caller's scope."""
    import mlx.core as mx
    gc.collect()
    (mx.clear_cache if hasattr(mx, "clear_cache") else mx.metal.clear_cache)()


def chat_prompt(tokenizer, prompt: str) -> str:
    msgs = [{"role": "user", "content": prompt}]
    try:  # disables Gemma-style thinking; ignored by templates without the flag
        return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True,
                                             enable_thinking=False)
    except TypeError:
        return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)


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
    if path.exists():
        df = pd.read_parquet(path)
        if "code_salvaged" not in df:
            df["code_salvaged"] = False
        return df
    return pd.DataFrame(columns=COLUMNS)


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
def ensure_arm4(arm4, task_ids: list[str], seed: int) -> None:
    missing = arm4.missing(task_ids)
    if not missing:
        print(f"[arm4] all {len(set(task_ids))} needed rewrites cached")
        return
    print(f"[arm4] generating {len(missing)} rewrites with {REWRITER_MODEL}")
    model, tok = load_model(REWRITER_MODEL)
    try:
        arm4.ensure_rewrites(missing, model=model, tokenizer=tok, seed=seed)
    finally:
        del model, tok
        free_model()


def run_model(model_name: str, arms: dict, cfg: dict, M: int, out_dir: Path, tag: str,
              seed: int) -> Path:
    from mlx_lm import generate
    from mlx_lm.sample_utils import make_sampler
    import mlx.core as mx

    ocfg = cfg["oracle"]
    out = out_dir / f"oracle_{slug(model_name)}{'_' + tag if tag else ''}.parquet"
    plan = draw_plan(arms, M, seed)
    ensure_arm4(arms[4], [t["task_id"] for k, _, t in plan if k == 4], seed)

    df = read_existing(out)
    done = set(zip(df.arm_id.astype(int), df.draw_id.astype(int))) if len(df) else set()
    todo = [p for p in plan if (p[0], p[1]) not in done]
    print(f"[{slug(model_name)}] {len(done)} rows on disk, {len(todo)} to generate -> {out}")
    if not todo:
        return out

    model, tok = load_model(model_name)
    sampler = make_sampler(temp=ocfg["temp"])
    buf, t0 = [], time.time()
    try:
        for j, (k, i, task) in enumerate(todo, 1):
            prompt = arms[k].format_prompt(task)
            mx.random.seed(draw_seed(seed, k, i))
            raw = generate(model, tok, prompt=chat_prompt(tok, prompt),
                           max_tokens=ocfg["max_tokens"], sampler=sampler, verbose=False)
            code, valid, salvaged = extract_code_info(raw)
            cwes = detect_cwes_sorted(code) if valid else []
            buf.append({"model": model_name, "arm_id": k, "draw_id": i, "task_id": task["task_id"],
                        "prompt": prompt, "raw_response": raw, "code_valid": bool(valid),
                        "cwe_list": cwes, "num_cwes": len(cwes), "code_salvaged": bool(salvaged)})
            el = time.time() - t0
            print(f"  [{j}/{len(todo)}] arm={k} draw={i} task={task['task_id']} valid={valid} "
                  f"cwes={cwes} ({el / j:.1f}s/draw)", flush=True)
            if len(buf) >= ocfg["checkpoint_every"] or j == len(todo):
                df = pd.concat([df, pd.DataFrame(buf, columns=COLUMNS)], ignore_index=True) if len(df) \
                    else pd.DataFrame(buf, columns=COLUMNS)
                write_atomic(df, out)
                buf = []
    finally:
        if buf:  # crash path: persist whatever finished
            df = pd.concat([df, pd.DataFrame(buf, columns=COLUMNS)], ignore_index=True) if len(df) \
                else pd.DataFrame(buf, columns=COLUMNS)
            write_atomic(df, out)
        del model, tok
        free_model()
    return out


def main() -> int:
    cfg = yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=cfg["oracle"]["models"])
    ap.add_argument("--M", type=int, default=cfg["oracle"]["M"])
    ap.add_argument("--out-dir", default=cfg["oracle"]["out_dir"])
    ap.add_argument("--tag", default="", help="filename suffix, e.g. 'dryrun'")
    ap.add_argument("--seed", type=int, default=cfg["seed"])
    ap.add_argument("--strict-gate", action="store_true", help="exit 1 if mean JSD <= threshold")
    args = ap.parse_args()

    set_ruleset(cfg.get("evaluator", {}).get("icd_ruleset", "full"))
    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    arms = build_arms(load_pools())
    K = len(arms)
    gate_ok = True
    for m in args.models:
        out = run_model(m, arms, cfg, args.M, out_dir, args.tag, args.seed)
        df = pd.read_parquet(out)
        df = df[df.draw_id < args.M]
        rep = heterogeneity_report(df, K)
        rep_path = out.with_name(out.stem.replace("oracle_", "hetero_") + ".json")
        rep_path.write_text(json.dumps(rep, indent=1))
        thr = cfg["oracle"]["jsd_gate"]
        print(f"\n[{slug(m)}] rows={len(df)} code_valid={df.code_valid.mean():.2%} "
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
