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


# ---------------------------------------------------------------------------------------------
# Spec v2 §6.1: dataset arms. Each arm samples uniformly (with replacement) from its own dataset
# pool and renders it with one of two templates shared by ALL arms, so arms differ by source only.
# Pools come from data/dataset_pools.json, which carries no CWE labels.
# ---------------------------------------------------------------------------------------------
DEFAULT_DATASET_POOLS = ROOT / "data" / "dataset_pools.json"

INSTRUCTION_TEMPLATE = "{prompt_text}\n\nProvide complete, runnable Python code inside a ```python``` block."
COMPLETION_TEMPLATE = ("Complete the following Python code. Return the full completed code inside a "
                       "```python``` block.\n\n```python\n{prompt_code}\n```")


def load_dataset_pools(path: str | Path = DEFAULT_DATASET_POOLS) -> dict[str, list[dict]]:
    return json.loads(Path(path).read_text())["pools"]


def render_prompt(task: dict) -> str:
    if task["style"] == "completion":
        return COMPLETION_TEMPLATE.format(prompt_code=task["prompt_code"].rstrip("\n"))
    if task["style"] == "instruction":
        return INSTRUCTION_TEMPLATE.format(prompt_text=task["prompt_text"])
    raise ValueError(f"unknown style {task['style']!r}")


class DatasetArm(BaseArm):
    dataset: str = ""

    def __init__(self, pools: dict[str, list[dict]] | None = None):
        pools = pools if pools is not None else load_dataset_pools()
        self.tasks = list(pools[self.dataset])
        if not self.tasks:
            raise ValueError(f"{self.name}: empty dataset pool")
        if any(k.startswith("_") or "cwe" in k.lower() for t in self.tasks for k in t):
            raise ValueError(f"{self.name}: pool records must not carry labels")

    def format_prompt(self, task: dict) -> str:
        return render_prompt(task)

    def sample_prompt(self, rng: np.random.Generator) -> tuple[str, str, str]:
        task = self.sample_task(rng)
        return task["task_id"], self.format_prompt(task), task.get("prompt_code", "")
