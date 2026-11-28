"""Shared bandit machinery. Arms are 0-indexed internally (arm_id = index + 1)."""
from __future__ import annotations

from collections import defaultdict

import numpy as np


def inverse_frequency_reward(S: set[str], N: dict[str, int]) -> float:
    """r_t = sum_{c in S_t} 1 / (1 + N_c(t-1))."""
    return float(sum(1.0 / (1 + N.get(c, 0)) for c in S))


class Policy:
    name = "policy"
    round_robin_init = True

    def __init__(self, K: int, rng: np.random.Generator):
        self.K = K
        self.rng = rng
        self.t = 0                                   # rounds completed
        self.n = np.zeros(K, dtype=np.int64)         # n_k(t)
        self.N: dict[str, int] = defaultdict(int)    # global N_c(t)
        self.history: list[tuple[int, frozenset[str]]] = []
        self._init_order = list(rng.permutation(K)) if self.round_robin_init else []

    # -- interface -----------------------------------------------------------
    def select(self) -> int:
        """Choose arm for round t = self.t + 1."""
        if self.t < len(self._init_order):
            return int(self._init_order[self.t])
        return self._select(self.t + 1)

    def update(self, arm: int, S) -> float:
        """Record outcome S of pulling `arm`; returns the inverse-frequency reward."""
        S = frozenset(S)
        r = inverse_frequency_reward(S, self.N)
        self._on_update(arm, S)       # sees N_c(t-1) before increment
        for c in S:
            self.N[c] += 1
        self.n[arm] += 1
        self.t += 1
        self.history.append((arm, S))
        return r

    # -- hooks -----------------------------------------------------------------
    def _select(self, t: int) -> int:
        raise NotImplementedError

    def _on_update(self, arm: int, S: frozenset[str]) -> None:
        pass

    def _argmax(self, values: np.ndarray) -> int:
        """Argmax with uniform random tie-breaking."""
        values = np.asarray(values, dtype=float)
        best = np.flatnonzero(np.isclose(values, values.max(), rtol=0, atol=1e-12))
        return int(best[0] if len(best) == 1 else self.rng.choice(best))
