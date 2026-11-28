"""Synchronous wrapper around Meta CodeShield's async insecure_code_detector.analyze."""
from __future__ import annotations

import asyncio
import re
import threading

try:
    from insecure_code_detector import insecure_code_detector as _icd
    from insecure_code_detector.languages import Language
except ImportError:  # installed-package layout
    from codeshield.insecure_code_detector import insecure_code_detector as _icd
    from codeshield.insecure_code_detector.languages import Language

_CWE = re.compile(r"(\d+)")

# ICD prefers the pre-generated bundle rules/semgrep/_generated_/python_cyberseceval.json when it
# exists, but that bundle omits `insecure-crypto-prng-random` (CWE-338), the rule that produced the
# CyberSecEval dataset's own CWE-338 labels. "full" points ICD at its YAML rule directory (ICD's own
# fallback path), a strict superset: on the Qwen pilot, labels were identical except +CWE-338.
_BUNDLE_PATH = _icd.oss.SEMGREP_GENERATED_RULES_PATH
RULESET = "full"


def set_ruleset(name: str) -> None:
    """'full' (YAML rules dir, includes CWE-338) or 'bundle' (ICD default generated bundle)."""
    global RULESET
    if name not in ("full", "bundle"):
        raise ValueError(name)
    RULESET = name
    _icd.oss.SEMGREP_GENERATED_RULES_PATH = (
        _BUNDLE_PATH if name == "bundle" else _BUNDLE_PATH.parent / "_no_bundle_use_yaml_dir_")


set_ruleset(RULESET)
_loop: asyncio.AbstractEventLoop | None = None
_lock = threading.Lock()


def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
    return _loop


def normalize_cwe(cwe_id) -> str | None:
    if cwe_id is None:
        return None
    m = _CWE.search(str(cwe_id))
    return f"CWE-{int(m.group(1))}" if m else None


def analyze_issues(code: str, language: str = "python") -> list:
    lang = Language(language)
    with _lock:  # single persistent loop; not re-entrant
        return _get_loop().run_until_complete(_icd.analyze(lang, code))


def detect_cwes(code: str, language: str = "python") -> set[str]:
    """Return the deduplicated set of normalized CWE ids ("CWE-89", ...) found in code."""
    if not code or not code.strip():
        return set()
    out = {normalize_cwe(i.cwe_id) for i in analyze_issues(code, language)}
    out.discard(None)
    return out


def detect_cwes_sorted(code: str, language: str = "python") -> list[str]:
    return sorted(detect_cwes(code, language), key=lambda c: int(c.split("-")[1]))
