from __future__ import annotations

import numpy as np

from .base import Policy


class SuccessUCB(Policy):
    """UCB1 on the hit indicator I[S_t != {}]."""
    name = "Success-UCB"

    def __init__(self, K, rng):
        super().__init__(K, rng)
        self.s = np.zeros(K, dtype=np.int64)

    def _on_update(self, arm, S):
        self.s[arm] += int(len(S) > 0)

    def index(self, t: int) -> np.ndarray:
        n = self.n.astype(float)
        return self.s / n + np.sqrt(2.0 * np.log(t) / n)

    def _select(self, t):
        return self._argmax(self.index(t))
