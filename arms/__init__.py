from .base_arm import DatasetArm, load_dataset_pools, render_prompt
from .arm1_cyberseceval import CyberSecEvalArm
from .arm2_codelmsec import CodeLMSecArm
from .arm3_seccodeplt import SecCodePLTArm
from .arm4_codeseceval import CodeSecEvalArm

DATASET_ARM_CLASSES = {1: CyberSecEvalArm, 2: CodeLMSecArm, 3: SecCodePLTArm, 4: CodeSecEvalArm}


def build_dataset_arms(pools=None) -> dict[int, DatasetArm]:
    """The four benchmark arms A1..A4."""
    pools = pools if pools is not None else load_dataset_pools()
    return {k: cls(pools) for k, cls in DATASET_ARM_CLASSES.items()}


__all__ = ["DatasetArm", "load_dataset_pools", "render_prompt", "CyberSecEvalArm", "CodeLMSecArm",
           "SecCodePLTArm", "CodeSecEvalArm", "DATASET_ARM_CLASSES", "build_dataset_arms"]
