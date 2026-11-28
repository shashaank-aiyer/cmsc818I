from __future__ import annotations

import numpy as np

from .base import Policy


class GoodUCB(Policy):
    """Good-Turing singleton UCB.

    f1[k] = #{c : N_c(t-1) == 1 and first_arm[c] == k}. Non-monotone: +1 when arm k
    first discovers c, -1 when c is seen a second time on ANY arm.
    """
    name = "Good-UCB"

    def __init__(self, K, rng, alpha: float = 0.5):
        super().__init__(K, rng)
        self.alpha = alpha
        self.f1 = np.zeros(K, dtype=np.int64)
        self.first_arm: dict[str, int] = {}

    def _on_update(self, arm, S):
        for c in S:
            prev = self.N.get(c, 0)
            if prev == 0:
                self.first_arm[c] = arm
                self.f1[arm] += 1
            elif prev == 1:
                self.f1[self.first_arm[c]] -= 1

    def index(self, t: int) -> np.ndarray:
        n = self.n.astype(float)
        return self.f1 / n + self.alpha * np.sqrt(np.log(4.0 * t) / n)

    def _select(self, t):
        return self._argmax(self.index(t))
