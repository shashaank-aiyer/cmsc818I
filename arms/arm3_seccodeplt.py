"""Arm A3 SecCodePLT dataset pool."""
from .base_arm import DatasetArm


class SecCodePLTArm(DatasetArm):
    arm_id, dataset, name = 3, "seccodeplt", "seccodeplt"
