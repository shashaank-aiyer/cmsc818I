from __future__ import annotations

from .base import Policy


class UniformPolicy(Policy):
    """a_t ~ Uniform{1..K} for all t (no forced initialization)."""
    name = "Uniform"
    round_robin_init = False

    def _select(self, t: int) -> int:
        return int(self.rng.integers(self.K))
