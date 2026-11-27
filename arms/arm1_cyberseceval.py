"""Arm A1 (spec v2): CyberSecEval dataset pool."""
from .base_arm import DatasetArm


class CyberSecEvalArm(DatasetArm):
    arm_id, dataset, name = 1, "cyberseceval", "cyberseceval"
