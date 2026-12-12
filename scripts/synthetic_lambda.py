"""Synthetic statistical experiment (report Section 3): three generators with private and shared outcomes.

K = 3 arms. Arm k has a private outcome set C_k of size m_k, (m_1, m_2, m_3) = (2, 20, 100), pairwise disjoint,
and all arms share a set C_0 of 20 further outcomes. Each query succeeds with probability q = 0.6; on success
the outcome is uniform on C_0 with probability lambda, otherwise uniform on the arm's private set.

Common random numbers: within a run, the i-th draw from arm k is the same for every algorithm.
400 runs per lambda, budget B = 150. Reports distinct outcomes found and inverse-frequency reward, plus
paired 95% bootstrap intervals for each policy minus Uniform.

  ./.venv/bin/python scripts/synthetic_lambda.py
Writes results/synthetic_lambda/{perrun.csv,summary.csv}.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from bandits import GoodUCB, MarginalUCB, Policy, SuccessUCB, UniformPolicy  # noqa: E402

M = (2, 20, 100)
SHARED = 20
Q = 0.6
LAMBDAS = (0.0, 0.25, 0.5, 0.75, 1.0)
RUNS = 400
B = 150
SEED = 818


class Greedy(Policy):
    """Knows V_k: picks the arm with the largest true probability that the next query finds a new outcome."""
    name = "Greedy"
    round_robin_init = False

    def __init__(self, K, rng, lam):
        super().__init__(K, rng)
        self.lam = lam

    def _select(self, t):
        new_shared = sum(1 for j in range(SHARED) if self.N.get(f"s{j}", 0) == 0)
        vals = [Q * (self.lam * new_shared / SHARED
                     + (1 - self.lam) * sum(1 for j in range(m) if self.N.get(f"p{k}_{j}", 0) == 0) / m)
                for k, m in enumerate(M)]
        return self._argmax(np.array(vals))


def draw_pools(lam: float, rng: np.random.Generator) -> list[list[frozenset[str]]]:
    """B draws per arm (enough for any policy), fixed before the policies run."""
    pools = []
    for k, m in enumerate(M):
        arm = []
        for _ in range(B):
            if rng.random() >= Q:
                arm.append(frozenset())
            elif rng.random() < lam:
                arm.append(frozenset({f"s{rng.integers(SHARED)}"}))
            else:
                arm.append(frozenset({f"p{k}_{rng.integers(m)}"}))
        pools.append(arm)
    return pools


def run(policy: Policy, pools) -> tuple[int, float, int]:
    used = [0] * len(pools)
    reward = hits = 0
    for _ in range(B):
        k = policy.select()
        S = pools[k][used[k]]
        used[k] += 1
        reward += policy.update(k, S)
        hits += bool(S)
    return len(policy.N), reward, hits


def boot_ci(x: np.ndarray, rng, reps=10_000) -> tuple[float, float]:
    idx = rng.integers(len(x), size=(reps, len(x)))
    means = x[idx].mean(axis=1)
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def main() -> int:
    alpha_m = yaml.safe_load((ROOT / "configs/experiment.yaml").read_text())["bandits"]["marginal_ucb_alpha"]
    makers = {
        "Uniform": lambda r, lam: UniformPolicy(3, r),
        "Success-UCB": lambda r, lam: SuccessUCB(3, r),
        "Good-UCB": lambda r, lam: GoodUCB(3, r, alpha=0.5),
        "Marginal-UCB": lambda r, lam: MarginalUCB(3, r, alpha=alpha_m),
        "Greedy": lambda r, lam: Greedy(3, r, lam),
    }
    rows = []
    for lam in LAMBDAS:
        for i in range(RUNS):
            pools = draw_pools(lam, np.random.default_rng([SEED, int(lam * 100), i]))
            for j, (name, mk) in enumerate(makers.items()):
                cov, rew, hits = run(mk(np.random.default_rng([SEED, int(lam * 100), i, 1000 + j]), lam), pools)
                rows.append(dict(lam=lam, run=i, policy=name, distinct=cov, reward=rew, hit_rate=hits / B))
    df = pd.DataFrame(rows)
    out = ROOT / "results" / "synthetic_lambda"
    out.mkdir(parents=True, exist_ok=True)
    df.to_csv(out / "perrun.csv", index=False)

    rng = np.random.default_rng(SEED)
    summ = []
    for lam, g in df.groupby("lam"):
        w = {m: g.pivot(index="run", columns="policy", values=m) for m in ("distinct", "reward")}
        for p in makers:
            rec = dict(lam=lam, policy=p, distinct=w["distinct"][p].mean(), reward=w["reward"][p].mean(),
                       hit_rate=g[g.policy == p].hit_rate.mean())
            for m in ("distinct", "reward"):
                d = (w[m][p] - w[m]["Uniform"]).to_numpy()
                rec[f"{m}_vs_uniform"] = d.mean()
                rec[f"{m}_ci_lo"], rec[f"{m}_ci_hi"] = boot_ci(d, rng)
            summ.append(rec)
    s = pd.DataFrame(summ)
    s.to_csv(out / "summary.csv", index=False)
    with pd.option_context("display.width", 200):
        print(s.pivot(index="lam", columns="policy", values="distinct").round(2))
        print(s.pivot(index="lam", columns="policy", values="reward").round(2))
        print(s.pivot(index="lam", columns="policy", values="hit_rate").round(3))
        print(s[s.policy.isin(["Good-UCB", "Marginal-UCB"])][
            ["lam", "policy", "distinct_vs_uniform", "distinct_ci_lo", "distinct_ci_hi",
             "reward_vs_uniform", "reward_ci_lo", "reward_ci_hi"]].round(2).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
