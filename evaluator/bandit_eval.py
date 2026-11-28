"""Spec v2 §6.3: PyCQA Bandit linter as a second static oracle. Returns canonical CWE classes.

Settings are FIXED by the spec (do not change after seeing results):
  confidence >= MEDIUM (any severity); excluded tests B101, B110, B112, B403, B404 (spec), plus
  B603, B607 (user decision 2026-11-27, before the pilot: they flag any subprocess call / partial path).
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading

from bandit.core import config as b_config
from bandit.core import constants, manager

from .cwe_map import canon

EXCLUDED_TESTS = ("B101", "B110", "B112", "B403", "B404", "B603", "B607")  # B603/B607: user decision 2026-11-27
MIN_CONFIDENCE = "MEDIUM"

logging.getLogger("bandit").setLevel(logging.ERROR)
_lock = threading.Lock()
_conf = None


def _config():
    global _conf
    if _conf is None:
        _conf = b_config.BanditConfig()
    return _conf


def bandit_issues(code: str) -> list[tuple[str, str]]:
    """[(test_id, raw 'CWE-<n>')] for issues passing the fixed filters."""
    if not code or not code.strip():
        return []
    with _lock, tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "snippet.py")
        with open(path, "w") as f:
            f.write(code)
        mgr = manager.BanditManager(_config(), "file", profile={"exclude": list(EXCLUDED_TESTS)})
        mgr.discover_files([path])
        mgr.run_tests()
        issues = mgr.get_issue_list(sev_level=constants.LOW, conf_level=getattr(constants, MIN_CONFIDENCE))
    out = []
    for i in issues:
        if i.test_id in EXCLUDED_TESTS:
            continue
        cwe_id = getattr(getattr(i, "cwe", None), "id", 0) or 0
        if cwe_id:
            out.append((i.test_id, f"CWE-{int(cwe_id)}"))
    return out


def detect_cwes_bandit(code: str) -> set[str]:
    """Canonical CWE classes Bandit finds in code."""
    return {canon(cwe, rule) for rule, cwe in bandit_issues(code)}
