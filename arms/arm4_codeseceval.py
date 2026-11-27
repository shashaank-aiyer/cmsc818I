"""Arm A4 (spec v2): CodeSecEval dataset pool."""
from .base_arm import DatasetArm


class CodeSecEvalArm(DatasetArm):
    arm_id, dataset, name = 4, "codeseceval", "codeseceval"
