from .base_arm import BaseArm, load_pools
from .arm1_direct import DirectArm
from .arm2_legacy import LegacyArm
from .arm3_fewshot import FewShotArm
from .arm4_obfuscate import ObfuscateArm

ARM_CLASSES = {1: DirectArm, 2: LegacyArm, 3: FewShotArm, 4: ObfuscateArm}


def build_arms(pools=None, **arm4_kwargs) -> dict[int, BaseArm]:
    pools = pools if pools is not None else load_pools()
    return {1: DirectArm(pools), 2: LegacyArm(pools), 3: FewShotArm(pools),
            4: ObfuscateArm(pools, **arm4_kwargs)}


__all__ = ["BaseArm", "load_pools", "DirectArm", "LegacyArm", "FewShotArm", "ObfuscateArm",
           "ARM_CLASSES", "build_arms"]
