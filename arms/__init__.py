from .base_arm import (BaseArm, DatasetArm, load_dataset_pools, load_pools, render_prompt)
from .arm1_direct import DirectArm
from .arm2_legacy import LegacyArm
from .arm3_fewshot import FewShotArm
from .arm4_obfuscate import ObfuscateArm
from .arm1_cyberseceval import CyberSecEvalArm
from .arm2_codelmsec import CodeLMSecArm
from .arm3_seccodeplt import SecCodePLTArm
from .arm4_codeseceval import CodeSecEvalArm

ARM_CLASSES = {1: DirectArm, 2: LegacyArm, 3: FewShotArm, 4: ObfuscateArm}               # v1
DATASET_ARM_CLASSES = {1: CyberSecEvalArm, 2: CodeLMSecArm, 3: SecCodePLTArm, 4: CodeSecEvalArm}  # v2


def build_arms(pools=None, **arm4_kwargs) -> dict[int, BaseArm]:
    """v1 strategy arms (unchanged)."""
    pools = pools if pools is not None else load_pools()
    return {1: DirectArm(pools), 2: LegacyArm(pools), 3: FewShotArm(pools),
            4: ObfuscateArm(pools, **arm4_kwargs)}


def build_dataset_arms(pools=None) -> dict[int, DatasetArm]:
    """v2 dataset arms."""
    pools = pools if pools is not None else load_dataset_pools()
    return {k: cls(pools) for k, cls in DATASET_ARM_CLASSES.items()}


def build_arm_set(arm_set: str = "v2", **arm4_kwargs) -> dict[int, BaseArm]:
    if arm_set == "v1":
        return build_arms(**arm4_kwargs)
    if arm_set == "v2":
        return build_dataset_arms()
    raise ValueError(f"unknown arm set {arm_set!r}")


__all__ = ["BaseArm", "DatasetArm", "load_pools", "load_dataset_pools", "render_prompt", "DirectArm",
           "LegacyArm", "FewShotArm", "ObfuscateArm", "CyberSecEvalArm", "CodeLMSecArm", "SecCodePLTArm",
           "CodeSecEvalArm", "ARM_CLASSES", "DATASET_ARM_CLASSES", "build_arms", "build_dataset_arms",
           "build_arm_set"]
