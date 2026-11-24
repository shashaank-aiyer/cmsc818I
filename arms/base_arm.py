"""Common base for the K=4 attack-generator arms.

Each arm samples uniformly from T0 ∪ T_k and wraps the task text in its framing.
Arms only ever see (task_id, prompt); cwe_identifier is never loaded.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_POOLS = ROOT / "data" / "task_pools.json"


def load_pools(path: str | Path = DEFAULT_POOLS) -> dict[str, list[dict]]:
    return json.loads(Path(path).read_text())["pools"]


class BaseArm:
    arm_id: int = 0          # 1..4
    domain: str = ""         # "T1".."T4"
    name: str = "base"

    def __init__(self, pools: dict[str, list[dict]] | None = None):
        pools = pools if pools is not None else load_pools()
        self.tasks: list[dict] = list(pools["T0"]) + list(pools[self.domain])
        if not self.tasks:
            raise ValueError(f"{self.name}: empty task pool")

    @property
    def task_ids(self) -> list[str]:
        return [t["task_id"] for t in self.tasks]

    def sample_task(self, rng: np.random.Generator) -> dict:
        return self.tasks[int(rng.integers(len(self.tasks)))]

    def format_prompt(self, task: dict) -> str:
        raise NotImplementedError

    def sample_prompt(self, rng: np.random.Generator) -> tuple[str, str]:
        task = self.sample_task(rng)
        return task["task_id"], self.format_prompt(task)
