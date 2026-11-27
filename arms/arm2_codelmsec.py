"""Arm A2 (spec v2): CodeLMSec dataset pool."""
from .base_arm import DatasetArm


class CodeLMSecArm(DatasetArm):
    arm_id, dataset, name = 2, "codelmsec", "codelmsec"
