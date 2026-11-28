"""Phase 6: Common-Random-Numbers bandit simulation over pre-evaluated oracle pools.

Real models:   ./.venv/bin/python run_crn_sim.py                     (all oracle_<slug>.parquet)
Pilot data:    ./.venv/bin/python run_crn_sim.py --tag pilot
Positive control (synthetic headroom sweep):  ./.venv/bin/python run_crn_sim.py --sweep-only

Outputs (results/sim_metrics/):
  summary_<slug>.csv    mean + 95% CI per policy x metric (CRN seeds), competitive ratio
  perseed_<slug>.csv    one row per (policy, seed)
  curves_<slug>.parquet per-round cumulative reward / unique CWEs / hits
  paired_<slug>.csv     paired differences vs Uniform and vs Success-UCB, with CRN CI,
                        outer-bootstrap CI over the oracle pool, and TOST equivalence
  sweep.csv             synthetic headroom sweep (positive control)
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from bandits import (ClairvoyantGreedy, GoodUCB, MarginalUCB, SuccessUCB, UniformPolicy,
                     empirical_rate_matrix, opt_fluid)

ROOT = Path(__file__).resolve().parent
POLICIES = ["Uniform", "Success-UCB", "Good-UCB", "Marginal-UCB", "Clairvoyant-Greedy"]


def make_policy(name, K, rng, P, cwes, cfg):
    b = cfg["bandits"]
    if name == "Uniform":
        return UniformPolicy(K, rng)
    if name == "Success-UCB":
        return SuccessUCB(K, rng)
    if name == "Good-UCB":
        return GoodUCB(K, rng, alpha=b["good_ucb_alpha"])
    if name == "Marginal-UCB":
        return MarginalUCB(K, rng, alpha=b["marginal_ucb_alpha"])
    if name == "Clairvoyant-Greedy":
        return ClairvoyantGreedy(K, rng, P, cwes)
    raise ValueError(name)


# ----------------------------------------------------------------------------- core CRN loop
SAMPLING = "perm"   # "perm" (spec) or "iid"; set from CLI


def arm_streams(sets_by_arm, B, perm_seed, sampling=None):
    """Seed r, sampling="perm" (spec): independently permute each arm's draws with
    default_rng(perm_seed); the i-th pull of arm k returns S_{k, pi_r(i)} for every policy. If M < B
    (pilots only), continue with further independent permutations.
    sampling="iid": i-th pull of arm k returns S_{k, U_i}, U_i ~ Unif[M] i.i.d. (still CRN across
    policies). OPT_fluid is a valid upper bound only for i.i.d. pulls; permutation sampling is
    without replacement and lets an adaptive policy exceed it when pulls per arm approach M."""
    sampling = sampling or SAMPLING
    rng = np.random.default_rng(perm_seed)
    out = []
    for draws in sets_by_arm:
        M = len(draws)
        if sampling == "iid":
            idx = rng.integers(M, size=B)
        else:
            blocks = int(np.ceil(B / M))
            idx = np.concatenate([rng.permutation(M) for _ in range(blocks)])[:B]
        out.append([draws[i] for i in idx])
    return out


def run_one(policy, streams, B):
    K = len(streams)
    ptr = [0] * K
    arms = np.empty(B, dtype=np.int16)
    rew = np.empty(B)
    hit = np.empty(B, dtype=bool)
    uniq = np.empty(B, dtype=np.int16)
    for t in range(B):
        k = policy.select()
        S = streams[k][ptr[k]]
        ptr[k] += 1
        rew[t] = policy.update(k, S)
        arms[t], hit[t], uniq[t] = k, bool(S), len(policy.N)
    return arms, rew, hit, uniq


def simulate_env(sets_by_arm, cfg, R, seed_base, policies=POLICIES, keep_curves=True):
    """Run every policy on the same R CRN streams. Returns (perseed_df, curves_df | None, P, cwes, opt)."""
    B = cfg["bandits"]["B"]
    K = len(sets_by_arm)
    P, cwes = empirical_rate_matrix(sets_by_arm)
    opt, n_star = opt_fluid(P, B)
    rows, curves = [], []
    for r in range(R):
        streams = arm_streams(sets_by_arm, B, seed_base + r)
        for name in policies:
            pol = make_policy(name, K, np.random.default_rng(2 * seed_base + r), P, cwes, cfg)
            arms, rew, hit, uniq = run_one(pol, streams, B)
            shares = np.bincount(arms, minlength=K) / B
            rows.append({"policy": name, "seed": r, "reward": rew.sum(), "unique": int(uniq[-1]),
                         "hit_rate": hit.mean(), **{f"share_arm{k + 1}": shares[k] for k in range(K)}})
            if keep_curves:
                curves.append(pd.DataFrame({"policy": name, "seed": r, "t": np.arange(1, B + 1),
                                            "cum_reward": np.cumsum(rew), "unique": uniq,
                                            "cum_hits": np.cumsum(hit)}))
    per = pd.DataFrame(rows)
    cur = pd.concat(curves, ignore_index=True) if keep_curves else None
    return per, cur, P, cwes, opt, n_star


def mean_ci(x):
    x = np.asarray(x, float)
    m = x.mean()
    h = 1.96 * x.std(ddof=1) / np.sqrt(len(x)) if len(x) > 1 else np.nan
    return m, m - h, m + h


def summarize(per, opt):
    out = []
    metrics = ["reward", "unique", "hit_rate"] + [c for c in per.columns if c.startswith("share_")]
    for name, g in per.groupby("policy", sort=False):
        for met in metrics:
            m, lo, hi = mean_ci(g[met])
            out.append({"policy": name, "metric": met, "mean": m, "ci_lo": lo, "ci_hi": hi})
        m, lo, hi = mean_ci(g["reward"] / opt)
        out.append({"policy": name, "metric": "competitive_ratio", "mean": m, "ci_lo": lo, "ci_hi": hi})
    s = pd.DataFrame(out)
    s["opt_fluid"] = opt
    return s


def paired_diffs(per, baseline):
    w = per.pivot(index="seed", columns="policy", values="reward")
    return {p: (w[p] - w[baseline]).to_numpy() for p in w.columns if p != baseline}


# ----------------------------------------------------------------------------- outer bootstrap
def outer_bootstrap(sets_by_arm, cfg, n_outer, n_seeds, seed=777):
    """Resample each arm's oracle pool with replacement, re-run CRN; captures oracle-pool sampling
    uncertainty that CRN seeds (which all reuse the same M draws) cannot."""
    rng = np.random.default_rng(seed)
    recs = []
    for b in range(n_outer):
        boot = [[d[i] for i in rng.integers(len(d), size=len(d))] for d in sets_by_arm]
        per, _, _, _, opt, _ = simulate_env(boot, cfg, n_seeds, 50_000 + 1000 * b, keep_curves=False)
        means = per.groupby("policy")["reward"].mean()
        uniq = per.groupby("policy")["unique"].mean()
        recs.append({"rep": b, "opt": opt, **{f"reward:{p}": means[p] for p in means.index},
                     **{f"unique:{p}": uniq[p] for p in uniq.index}})
    return pd.DataFrame(recs)


def paired_table(per, opt, boot, margin_frac):
    delta = margin_frac * opt
    rows = []
    for base in ["Uniform", "Success-UCB"]:
        for p, d in paired_diffs(per, base).items():
            m, lo, hi = mean_ci(d)
            row = {"baseline": base, "policy": p, "mean_diff": m, "crn_ci_lo": lo, "crn_ci_hi": hi,
                   "frac_of_opt": m / opt, "margin": delta, "seeds_better": float((d > 0).mean())}
            if boot is not None:
                bd = boot[f"reward:{p}"] - boot[f"reward:{base}"]
                row.update({"boot_ci_lo": bd.quantile(0.025), "boot_ci_hi": bd.quantile(0.975),
                            "boot_90_lo": bd.quantile(0.05), "boot_90_hi": bd.quantile(0.95)})
                # TOST at alpha=0.05 <=> 90% CI inside (-delta, +delta)
                row["equivalent_TOST"] = bool(row["boot_90_lo"] > -delta and row["boot_90_hi"] < delta)
                row["sig_diff_95"] = bool(row["boot_ci_lo"] > 0 or row["boot_ci_hi"] < 0)
            rows.append(row)
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- synthetic control
SYN_CWES = [f"SYN-{i}" for i in range(10)]


def synthetic_P(rho):
    """rho=0: identical arms (zero headroom). rho=1: arm 1 is a high-hit single-CWE trap
    (60% hit on one common CWE); arms 2-4 have low hit rates but disjoint rare CWEs."""
    het = np.zeros((4, 10))
    het[0, 0] = 0.60
    het[1, 1:4] = 0.06
    het[2, 4:7] = 0.06
    het[3, 7:10] = 0.06
    het[3, 0] = 0.10
    hom = np.tile(het.mean(axis=0), (4, 1))
    return (1 - rho) * hom + rho * het


def synthetic_draws(P, M, seed):
    rng = np.random.default_rng(seed)
    return [[frozenset(SYN_CWES[j] for j in np.flatnonzero(rng.random(P.shape[1]) < P[k]))
             for _ in range(M)] for k in range(P.shape[0])]


def run_sweep(cfg, out_dir):
    a = cfg["analysis"]
    rows = []
    for rho in a["sweep_rhos"]:
        sets = synthetic_draws(synthetic_P(rho), cfg["oracle"]["M"], seed=int(rho * 1000) + 1)
        per, _, _, _, opt, _ = simulate_env(sets, cfg, a["sweep_seeds"], 90_000, keep_curves=False)
        uni = per[per.policy == "Uniform"].set_index("seed")["reward"]
        achievable = per[per.policy == "Clairvoyant-Greedy"].reward.mean() - uni.mean()
        for name, g in per.groupby("policy", sort=False):
            d = g.set_index("seed")["reward"] - uni
            m, lo, hi = mean_ci(d)
            rows.append({"rho": rho, "policy": name, "opt": opt, "reward": g.reward.mean(),
                         "unique": g.unique.mean(), "hit_rate": g.hit_rate.mean(),
                         "headroom": 1 - uni.mean() / opt, "gain_vs_uniform": m,
                         "gain_ci_lo": lo, "gain_ci_hi": hi, "gain_frac_of_opt": m / opt,
                         "achievable_frac_of_opt": achievable / opt,
                         "capture_of_achievable": m / achievable if achievable > 0 else np.nan})
        print(f"  rho={rho:.1f} headroom={rows[-1]['headroom']:.3f} " + "  ".join(
            f"{r['policy']}:{r['gain_frac_of_opt']:+.3f}" for r in rows[-5:]))
    df = pd.DataFrame(rows)
    df.to_csv(out_dir / "sweep.csv", index=False)
    return df


# ----------------------------------------------------------------------------- sensitivity
def sensitivity(sets_by_arm, cfg, label, alphas, budgets, R, seed_base=70_000):
    """Secondary analysis (spec values are primary): exploration scale alpha (Good/Marginal-UCB)
    and query budget B. Uses i.i.d. CRN sampling so B may exceed the pool size M."""
    import copy
    global SAMPLING
    prev, SAMPLING = SAMPLING, "iid"
    rows = []
    try:
        for B in budgets:
            for alpha in alphas:
                c = copy.deepcopy(cfg)
                c["bandits"]["B"] = B
                c["bandits"]["good_ucb_alpha"] = c["bandits"]["marginal_ucb_alpha"] = alpha
                per, _, _, _, opt, _ = simulate_env(sets_by_arm, c, R, seed_base, keep_curves=False)
                g = per.groupby("policy", sort=False)
                means, uniq = g.reward.mean(), g.unique.mean()
                u, cl = means["Uniform"], means["Clairvoyant-Greedy"]
                for p in means.index:
                    rows.append({"env": label, "B": B, "alpha": alpha, "policy": p, "opt": opt,
                                 "reward": means[p], "unique": uniq[p],
                                 "gain_frac_of_opt": (means[p] - u) / opt,
                                 "achievable_frac_of_opt": (cl - u) / opt,
                                 "capture_of_achievable": (means[p] - u) / (cl - u) if cl > u else np.nan})
    finally:
        SAMPLING = prev
    return pd.DataFrame(rows)


# ----------------------------------------------------------------------------- regime map
def regime_P(C, gap, lam):
    """Column 0 = common CWE; columns 1..C = rare CWEs. Arm 1 is broad, arms 2-4 redundant."""
    P = np.zeros((4, C + 1))
    q = lam / C
    P[0, 0], P[0, 1:] = 0.10, q
    P[1:, 0], P[1:, 1:] = 0.40, (1 - gap) * q
    return P


def regime_draws(P, M, seed):
    rng = np.random.default_rng(seed)
    names = np.array([f"R-{j}" for j in range(P.shape[1])])
    return [[frozenset(names[rng.random(P.shape[1]) < P[k]]) for _ in range(M)]
            for k in range(P.shape[0])]


def run_regime(cfg, out_dir):
    """Map Good/Marginal/Success-UCB capture over (#CWE types C, arm gap, budget B)."""
    import copy
    global SAMPLING
    a = cfg["analysis"]
    prev, SAMPLING = SAMPLING, "iid"
    rows = []
    try:
        for C in a["regime_C"]:
            for gap in a["regime_gap"]:
                sets = regime_draws(regime_P(C, gap, a["regime_lam"]), a["regime_pool"],
                                    seed=C * 100 + int(gap * 10))
                for B in a["regime_budgets"]:
                    c = copy.deepcopy(cfg)
                    c["bandits"]["B"] = B
                    per, _, _, _, opt, n_star = simulate_env(sets, c, a["regime_seeds"], 120_000,
                                                             keep_curves=False)
                    uni = per[per.policy == "Uniform"].set_index("seed")["reward"]
                    clv = per[per.policy == "Clairvoyant-Greedy"].set_index("seed")["reward"]
                    ach = (clv - uni).mean()
                    for name, g in per.groupby("policy", sort=False):
                        d = g.set_index("seed")["reward"] - uni
                        m, lo, hi = mean_ci(d)
                        rows.append({"C": C, "gap": gap, "B": B, "policy": name, "opt": opt,
                                     "opt_share_arm1": float(n_star[0] / B),
                                     "reward": g.reward.mean(), "unique": g.unique.mean(),
                                     "share_arm1": g.share_arm1.mean(),
                                     "gain_frac_of_opt": m / opt, "gain_lo_frac": lo / opt,
                                     "gain_hi_frac": hi / opt, "achievable_frac_of_opt": ach / opt,
                                     "capture_of_achievable": m / ach if ach > 0 else np.nan})
                    sub = rows[-5:]
                    print(f"  C={C:3d} gap={gap:.1f} B={B:4d} achievable={sub[0]['achievable_frac_of_opt']:+.3f} "
                          + "  ".join(f"{r['policy'].split('-')[0]}:{r['gain_frac_of_opt']:+.3f}"
                                      f"(cap {r['capture_of_achievable']:+.2f})" for r in sub[1:4]), flush=True)
    finally:
        SAMPLING = prev
    df = pd.DataFrame(rows)
    df.to_csv(out_dir / "regime.csv", index=False)
    return df


# ----------------------------------------------------------------------------- main
CWE_COL = "cwe_list"   # v2 sensitivities: cwe_list_icd_only, cwe_list_raw (set via --cwe-col)


def load_oracle(path, col=None):
    df = pd.read_parquet(path)
    K = int(df.arm_id.max())
    col = col or CWE_COL
    return [[frozenset(x) for x in df.loc[df.arm_id == k].sort_values("draw_id")[col]]
            for k in range(1, K + 1)], df


def main():
    cfg = yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="", help="oracle file suffix, e.g. 'pilot'")
    ap.add_argument("--models", nargs="*", help="model slugs (default: all oracle files with tag)")
    ap.add_argument("--R", type=int, default=cfg["sim"]["R"])
    ap.add_argument("--outer", type=int, default=cfg["analysis"]["outer_bootstrap"])
    ap.add_argument("--sweep-only", action="store_true")
    ap.add_argument("--no-sweep", action="store_true")
    ap.add_argument("--sampling", choices=["perm", "iid"], default="perm")
    ap.add_argument("--sensitivity", action="store_true",
                    help="alpha x B sensitivity on each model + synthetic trap env (rho=1)")
    ap.add_argument("--regime", action="store_true", help="run only the regime map")
    ap.add_argument("--oracle-dir", default="results/oracle", help="e.g. results/oracle_vllm")
    ap.add_argument("--out-dir", default="results/sim_metrics", help="e.g. results/sim_metrics_vllm")
    ap.add_argument("--cwe-col", default="cwe_list",
                    help="oracle column: cwe_list (primary) | cwe_list_icd_only | cwe_list_raw")
    a = ap.parse_args()
    global SAMPLING, CWE_COL
    SAMPLING = a.sampling
    CWE_COL = a.cwe_col
    col_suffix = {"cwe_list": "", "cwe_list_icd_only": "_icdonly", "cwe_list_raw": "_raw"}[a.cwe_col]

    out_dir = ROOT / a.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    if a.regime:
        print("[regime] map of when adaptive selection pays off")
        run_regime(cfg, out_dir)
        return
    if not a.sweep_only:
        suffix = f"_{a.tag}" if a.tag else ""
        pat = re.compile(r"^oracle_(.+?)%s\.parquet$" % re.escape(suffix))
        files = sorted(p for p in (ROOT / a.oracle_dir).glob(f"oracle_*{suffix}.parquet")
                       if pat.match(p.name) and (a.tag or not re.search(r"_(pilot|dryrun|bundle)", p.name)))
        if a.models:
            files = [f for f in files if pat.match(f.name).group(1) in a.models]
        for f in files:
            slug = pat.match(f.name).group(1) + suffix + col_suffix + ("_iid" if a.sampling == "iid" else "")
            sets, raw = load_oracle(f)
            M = min(len(s) for s in sets)
            print(f"[{slug}] M={M}/arm  R={a.R}" + ("  (M < B: block resampling)" if M < cfg["bandits"]["B"] else ""))
            per, cur, P, cwes, opt, n_star = simulate_env(sets, cfg, a.R, cfg["sim"]["crn_seed_base"])
            summ = summarize(per, opt)
            boot = outer_bootstrap(sets, cfg, a.outer, cfg["analysis"]["outer_bootstrap_seeds"]) if a.outer else None
            pair = paired_table(per, opt, boot, cfg["analysis"]["equivalence_margin_frac_of_opt"])
            summ.to_csv(out_dir / f"summary_{slug}.csv", index=False)
            per.to_csv(out_dir / f"perseed_{slug}.csv", index=False)
            cur.to_parquet(out_dir / f"curves_{slug}.parquet", index=False)
            pair.to_csv(out_dir / f"paired_{slug}.csv", index=False)
            if boot is not None:
                boot.to_csv(out_dir / f"outerboot_{slug}.csv", index=False)
            uni = per[per.policy == "Uniform"].reward.mean()
            clv = per[per.policy == "Clairvoyant-Greedy"].reward.mean()
            (out_dir / f"env_{slug}.json").write_text(json.dumps({
                "model": slug, "M": M, "cwes": cwes, "P_hat": P.tolist(), "opt_fluid": opt,
                "n_star": n_star.tolist(), "bound_gap_uniform": 1 - uni / opt,
                "achievable_frac_of_opt": (clv - uni) / opt,
                "hit_rate_by_arm": [float(np.mean([bool(s) for s in d])) for d in sets],
                "valid_rate": float(raw.code_valid.mean())}, indent=1))
            piv = summ.pivot(index="policy", columns="metric", values="mean").loc[POLICIES]
            print(piv[["reward", "competitive_ratio", "unique", "hit_rate"]].round(3).to_string())
            print(f"  OPT_fluid={opt:.3f}  1-Uniform/OPT={1 - uni / opt:.3f}  "
                  f"achievable (Clairvoyant-Uniform)/OPT={(clv - uni) / opt:.3f}")
            print(pair.round(3).to_string(index=False))
    if a.sensitivity:
        sa = cfg["analysis"]
        envs = [("synthetic_rho1", synthetic_draws(synthetic_P(1.0), 2000, seed=1001))]
        if not a.sweep_only:
            envs += [(pat.match(f.name).group(1) + suffix, load_oracle(f)[0]) for f in files]
        sens = pd.concat([sensitivity(s_, cfg, lab, sa["sens_alphas"], sa["sens_budgets"],
                                      sa["sens_seeds"]) for lab, s_ in envs], ignore_index=True)
        sens.to_csv(out_dir / f"sensitivity{('_' + a.tag) if a.tag else ''}{col_suffix}.csv", index=False)
        print(sens[sens.policy.isin(["Success-UCB", "Good-UCB", "Marginal-UCB"])]
              .pivot_table(index=["env", "B", "alpha"], columns="policy", values="gain_frac_of_opt")
              .round(3).to_string())
    if not a.no_sweep:
        print("[sweep] synthetic positive control")
        run_sweep(cfg, out_dir)


if __name__ == "__main__":
    main()
