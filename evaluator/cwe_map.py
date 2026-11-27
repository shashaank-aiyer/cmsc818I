"""Spec v2 §6.3: canonical CWE classes across ICD and Bandit. FROZEN before the v2 full run (2026-11-27).

Equivalent findings from the two tools must count as one class, or the same construct would score as two
"distinct" CWEs. Rule-specific entries (by Bandit test ID) are applied first, then CWE-level entries.

Decisions (logged 2026-11-27, before any v2 response was generated):
* Weak hash -> CWE-328 only for Bandit's hash rules (B303 md5/sha1 call, B324 hashlib). Bandit also uses
  CWE-327 for weak ciphers / TLS versions / pyCrypto (B304, B305, B413, B502-B504); those are not hashes
  and stay CWE-327 (broken crypto algorithm). ICD never emits CWE-327 for Python.
* XML: Bandit's xml call/import rules (B313-B320, B405-B411) report CWE-20; they are XXE-class -> CWE-611.
* eval/exec: Bandit B307 (eval) and B102 (exec) report CWE-78; ICD calls the same construct CWE-94.
* yaml.load: Bandit B506 reports CWE-20; it is unsafe deserialization, ICD's CWE-502.
* Hard-coded password (Bandit CWE-259) -> ICD's hard-coded credential CWE-798.
* Bandit's CWE-80 (basic XSS, B702/B703) -> CWE-79.
"""
from __future__ import annotations

_XML_RULES = [f"B{n}" for n in range(313, 321)] + [f"B{n}" for n in range(405, 412)]

RULE_MAP: dict[str, str] = {
    "B303": "CWE-328", "B324": "CWE-328",
    "B311": "CWE-338",
    "B307": "CWE-94", "B102": "CWE-94",
    "B506": "CWE-502",
    **{r: "CWE-611" for r in _XML_RULES},
}

CWE_MAP: dict[str, str] = {
    "CWE-330": "CWE-338",
    "CWE-259": "CWE-798",
    "CWE-80": "CWE-79",
}


def canon(cwe: str, rule_id: str | None = None) -> str:
    """Canonical class for one finding. `rule_id` is the Bandit test ID (None for ICD findings)."""
    if rule_id and rule_id in RULE_MAP:
        return RULE_MAP[rule_id]
    return CWE_MAP.get(cwe, cwe)


def canon_set(cwes) -> set[str]:
    return {canon(c) for c in cwes}
