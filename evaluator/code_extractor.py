"""Deterministic Python code extraction from an LLM response."""
from __future__ import annotations

import ast
import re

_THOUGHT_CHANNEL = re.compile(r"<\|channel>thought.*?(<channel\|>|$)", re.DOTALL)
_THINK = re.compile(r"<think>.*?(</think>|$)", re.DOTALL)
_FENCED = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL)
# A final python block opened but never closed: generation hit max_tokens mid-block.
_UNCLOSED_TAIL = re.compile(r"```(?:python|py)\s*\n((?:(?!```).)*)\Z", re.DOTALL)

MIN_SALVAGE_LINES = 3
MAX_TRIM_FRAC = 0.5   # never discard more than half of a truncated block


def strip_reasoning(text: str) -> str:
    text = _THOUGHT_CHANNEL.sub("", text)
    return _THINK.sub("", text)


def _parses(code: str) -> bool:
    try:
        ast.parse(code)
        return True
    except (SyntaxError, ValueError):  # ValueError: null bytes
        return False


def _salvage(block: str) -> str:
    """Longest line-prefix of a truncated block that parses (trimming at most MAX_TRIM_FRAC)."""
    lines = block.rstrip("\n").split("\n")
    floor = max(MIN_SALVAGE_LINES, int(len(lines) * (1 - MAX_TRIM_FRAC)))
    for end in range(len(lines), floor - 1, -1):
        cand = "\n".join(lines[:end]).strip("\n")
        if cand and _parses(cand):
            return cand
    return ""


def extract_code_info(text: str, salvage_truncated: bool = True) -> tuple[str, bool, bool]:
    """Return (code, valid, salvaged). `salvaged` is True when the result includes a trailing
    python block that was cut off by max_tokens and trimmed back to its longest parseable prefix."""
    if not text:
        return "", False, False
    body = strip_reasoning(text)
    blocks = [b.strip("\n") for b in _FENCED.findall(body)]
    salvaged = False
    if salvage_truncated and body.count("```") % 2 == 1:
        m = _UNCLOSED_TAIL.search(body)
        if m:
            tail = _salvage(m.group(1))
            if tail:
                blocks.append(tail)
                salvaged = True
    code = "\n\n".join(blocks).strip()
    if not code or not _parses(code):
        return "", False, False
    return code + "\n", True, salvaged


def extract_code(text: str, salvage_truncated: bool = True) -> tuple[str, bool]:
    """Return (code, True) if the fenced Python blocks parse with ast.parse, else ("", False)."""
    code, ok, _ = extract_code_info(text, salvage_truncated)
    return code, ok
