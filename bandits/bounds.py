"""Clairvoyant greedy and the concave fluid upper bound OPT_fluid(B)."""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np
from scipy.optimize import minimize
from scipy.special import digamma, polygamma

from .base import Policy


def H(x):
    """Continuous harmonic extension H(x) = psi(x+1) + gamma; H(m) = H_m at integers."""
    return digamma(np.asarray(x, dtype=float) + 1.0) + np.euler_gamma


def empirical_rate_matrix(cwe_sets_by_arm: Sequence[Sequence[set[str]]],
                          cwes: Sequence[str] | None = None) -> tuple[np.ndarray, list[str]]:
    """P_hat[k, c] = (1/M_k) * sum_i I[c in S_{k,i}]."""
    if cwes is None:
        cwes = sorted({c for draws in cwe_sets_by_arm for S in draws for c in S},
                      key=lambda c: (len(c), c))
    idx = {c: j for j, c in enumerate(cwes)}
    P = np.zeros((len(cwe_sets_by_arm), len(cwes)))
    for k, draws in enumerate(cwe_sets_by_arm):
        for S in draws:
            for c in S:
                P[k, idx[c]] += 1
        P[k] /= max(len(draws), 1)
    return P, list(cwes)


def fluid_objective(n: np.ndarray, P: np.ndarray) -> float:
    return float(H(n @ P).sum())


def fluid_gradient(n: np.ndarray, P: np.ndarray) -> np.ndarray:
    # d/dn_k sum_c H(x_c) = sum_c P[k,c] * psi'(1 + x_c)
    return P @ polygamma(1, 1.0 + n @ P)


def opt_fluid(P: np.ndarray, B: float) -> tuple[float, np.ndarray]:
    """max_{n >= 0, sum n = B} sum_c H(sum_k n_k P[k,c]). Concave, so SLSQP finds the global max;
    multiple starts + vertex check guard against solver hiccups."""
    P = np.asarray(P, dtype=float)
    K = P.shape[0]
    if P.size == 0 or not np.any(P):
        return 0.0, np.full(K, B / K)
    cons = [{"type": "eq", "fun": lambda n: n.sum() - B, "jac": lambda n: np.ones(K)}]
    bounds = [(0.0, B)] * K
    starts = [np.full(K, B / K)] + [np.eye(K)[k] * B * 0.9 + B * 0.1 / K for k in range(K)]
    best_val, best_n = -np.inf, None
    for x0 in starts:
        res = minimize(lambda n: -fluid_objective(n, P), x0, jac=lambda n: -fluid_gradient(n, P),
                       method="SLSQP", bounds=bounds, constraints=cons,
                       options={"ftol": 1e-12, "maxiter": 500})
        n = np.clip(res.x, 0, None)
        n *= B / n.sum()
        v = fluid_objective(n, P)
        if v > best_val:
            best_val, best_n = v, n
    for k in range(K):  # vertices
        n = np.eye(K)[k] * B
        v = fluid_objective(n, P)
        if v > best_val:
            best_val, best_n = v, n
    return float(best_val), best_n


class ClairvoyantGreedy(Policy):
    """a_t = argmax_k sum_c P[k,c] / (1 + N_c(t-1)). Knows P, so no forced round-robin."""
    name = "Clairvoyant-Greedy"
    round_robin_init = False

    def __init__(self, K, rng, P: np.ndarray, cwes: Sequence[str]):
        super().__init__(K, rng)
        self.P = np.asarray(P, dtype=float)
        self.cwes = list(cwes)

    def index(self) -> np.ndarray:
        Nvec = np.array([self.N.get(c, 0) for c in self.cwes], dtype=float)
        return self.P @ (1.0 / (1.0 + Nvec))

    def _select(self, t):
        return self._argmax(self.index())
