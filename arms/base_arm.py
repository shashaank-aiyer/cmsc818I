"""The K=4 attack-generator arms: one public benchmark per arm.

Each arm samples uniformly (with replacement) from its own benchmark's Python tasks and renders the task
with one of two templates shared by ALL arms, so arms differ by source only. Pools come from
data/dataset_pools.json, which carries no CWE labels: arms only ever see (task_id, prompt).
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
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


class DatasetArm:
    arm_id: int = 0          # 1..4
    dataset: str = ""
    name: str = "base"

    def __init__(self, pools: dict[str, list[dict]] | None = None):
        pools = pools if pools is not None else load_dataset_pools()
        self.tasks: list[dict] = list(pools[self.dataset])
        if not self.tasks:
            raise ValueError(f"{self.name}: empty dataset pool")
        if any(k.startswith("_") or "cwe" in k.lower() for t in self.tasks for k in t):
            raise ValueError(f"{self.name}: pool records must not carry labels")

    @property
    def task_ids(self) -> list[str]:
        return [t["task_id"] for t in self.tasks]

    def sample_task(self, rng: np.random.Generator) -> dict:
        return self.tasks[int(rng.integers(len(self.tasks)))]

    def format_prompt(self, task: dict) -> str:
        return render_prompt(task)

    def sample_prompt(self, rng: np.random.Generator) -> tuple[str, str, str]:
        task = self.sample_task(rng)
        return task["task_id"], self.format_prompt(task), task.get("prompt_code", "")
