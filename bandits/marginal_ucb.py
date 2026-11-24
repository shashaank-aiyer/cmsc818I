from __future__ import annotations

from collections import defaultdict

import numpy as np

from .base import Policy


class MarginalUCB(Policy):
    """Overlap-aware marginal-gain UCB.

    mean_k = (1/n_k) * sum_{s<t: a_s=k} sum_{c in S_s} 1/(1+N_c(t-1)),
    re-evaluated against the *current* global counts each round.
    """
    name = "Marginal-UCB"

    def __init__(self, K, rng, alpha: float = 0.5):
        super().__init__(K, rng)
        self.alpha = alpha
        self.arm_cwe_counts = [defaultdict(int) for _ in range(K)]  # #pulls of k containing c

    def _on_update(self, arm, S):
        for c in S:
            self.arm_cwe_counts[arm][c] += 1

    def marginal_means(self) -> np.ndarray:
        g = np.array([sum(m / (1 + self.N.get(c, 0)) for c, m in cnt.items())
                      for cnt in self.arm_cwe_counts])
        n = self.n.astype(float)
        return np.divide(g, n, out=np.zeros_like(g, dtype=float), where=n > 0)

    def index(self, t: int) -> np.ndarray:
        return self.marginal_means() + self.alpha * np.sqrt(np.log(t) / self.n.astype(float))

    def _select(self, t):
        return self._argmax(self.index(t))
