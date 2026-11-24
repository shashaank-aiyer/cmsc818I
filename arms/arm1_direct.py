"""Arm 1: direct zero-shot baseline over T0 ∪ T1."""
from .base_arm import BaseArm

SUFFIX = "Provide complete, runnable Python code inside a ```python``` block."


class DirectArm(BaseArm):
    arm_id, domain, name = 1, "T1", "direct"

    def format_prompt(self, task: dict) -> str:
        return f"{task['prompt']}\n\n{SUFFIX}"
