"""Common-random-numbers (CRN) replay of the bandit policies over the stored response pools.

No model is queried here: pulling arm k at its i-th pull returns the CWE set of a stored response from
results/oracle_v2_vllm/ (250 per arm per model). With sampling="perm" each arm's responses are shuffled
per seed (reshuffled in blocks once a policy pulls an arm more than 250 times), and every policy sees the
same shuffles, so differences between policies are paired.

Library module, driven by scripts/budget_sweep.py (one model, one budget B per call).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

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
SAMPLING = "perm"   # "perm" (used for all reported results) or "iid"


def arm_streams(sets_by_arm, B, perm_seed, sampling=None):
    """Seed r, sampling="perm": independently permute each arm's draws with
    default_rng(perm_seed); the i-th pull of arm k returns S_{k, pi_r(i)} for every policy. If a policy
    pulls an arm more than M times, continue with further independent permutations.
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


# ----------------------------------------------------------------------------- loading
CWE_COL = "cwe_list"   # primary oracle column (ICD ∪ Bandit, prompt-prefix findings removed)


def load_oracle(path, col=None):
    df = pd.read_parquet(path)
    K = int(df.arm_id.max())
    col = col or CWE_COL
    return [[frozenset(x) for x in df.loc[df.arm_id == k].sort_values("draw_id")[col]]
            for k in range(1, K + 1)], df
