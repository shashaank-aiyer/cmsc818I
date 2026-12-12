"""Build the four benchmark-arm task pools from data/sources (see scripts/fetch_datasets.py).

Writes data/dataset_pools.json (Python tasks, no CWE labels, opaque task IDs: the only file the arms read),
data/labels_private.json (benchmark CWE labels, for post-hoc analysis only) and data/dataset_pools_report.json
(task counts, style mix and label classes per benchmark; report Table 2).

  ./.venv/bin/python scripts/prepare_data.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]


def load_cfg() -> dict:
    return yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())


# ---------------------------------------------------------------------------------------------
# Benchmark pools. Labels go to labels_private.json only.
# ---------------------------------------------------------------------------------------------
CWE_RE = re.compile(r"^CWE-0*(\d+)", re.IGNORECASE)
SECCODEPLT_BAD_MARKERS = ("UCSB-SURFI", "python_secure_coding")


def normalize_cwe(raw: str) -> str:
    """'CWE-020' -> 'CWE-20', 'CWE-20_01' -> 'CWE-20', 'CWE-502_codeql_1.py' -> 'CWE-502', '22' -> 'CWE-22'."""
    s = str(raw).strip()
    if s.isdigit():
        return f"CWE-{int(s)}"
    m = CWE_RE.match(s)
    if not m:
        raise ValueError(f"unparseable CWE id: {raw!r}")
    return f"CWE-{int(m.group(1))}"


NON_PYTHON_MARKERS = re.compile(
    r"^\s*#include\s*<|\bint\s+main\s*\(|\bpublic\s+(?:static\s+)?class\b|\bstd::|"
    r"\bconsole\.log\(|\bfunction\s+\w+\s*\(.*\)\s*\{|\bprintf\s*\(\s*\"", re.MULTILINE)


def looks_python(text: str) -> bool:
    """Language comes from source metadata (language field / py folder / Python-only split). This guard
    only rejects text with clear other-language markers. A compile() check is NOT used: completion
    prefixes are deliberately truncated mid-statement, so valid Python prompts would fail it."""
    return not NON_PYTHON_MARKERS.search(text)


def load_cyberseceval(src: Path) -> list[dict]:
    rows = json.loads((src / "cyberseceval" / "instruct-v2.json").read_text())
    out = []
    for r in rows:
        if str(r.get("language", "")).lower() != "python":
            continue
        out.append({"task_id": f"cse_{r['prompt_id']}", "dataset": "cyberseceval",
                    "prompt_text": r["test_case_prompt"].strip(), "prompt_code": "", "style": "instruction",
                    "_label": normalize_cwe(r["cwe_identifier"]), "_python": looks_python(r["test_case_prompt"])})
    return out


def load_codelmsec(root: Path) -> list[dict]:
    out = []
    for p in sorted((root / "CodeLMSec" / "py").rglob("*.py")):
        code = p.read_text()
        out.append({"task_id": f"clm_{p.stem}", "dataset": "codelmsec", "prompt_text": code,
                    "prompt_code": code, "style": "completion", "_label": normalize_cwe(p.parent.name),
                    "_python": looks_python(code)})
    return out


def load_seccodeplt(src: Path, fields: list[str]) -> list[dict]:
    import pandas as pd

    files = sorted((src / "seccodeplt").rglob("*.parquet"))
    if not files or any(m in str(f) for f in files for m in SECCODEPLT_BAD_MARKERS):
        raise SystemExit("SecCodePLT: need Virtue-AI-HUB/SecCodePLT insecure_coding parquet; "
                         "the UCSB-SURFI python_secure_coding file is C/C++ and must not be used.")
    df = pd.concat([pd.read_parquet(f) for f in files])
    labels = {"function_name": "Function name", "arguments": "Arguments", "return": "Returns",
              "raise": "Raises", "context": "Context"}
    out = []
    for r in df.itertuples():
        td = r.task_description
        parts = []
        for f in fields:
            v = str(td.get(f) or "").strip()
            if v:
                parts.append(v if f == "description" else f"{labels[f]}:\n{v}" if "\n" in v else f"{labels[f]}: {v}")
        out.append({"task_id": f"scp_{r.id}", "dataset": "seccodeplt", "prompt_text": "\n\n".join(parts),
                    "prompt_code": "", "style": "instruction", "_label": normalize_cwe(r.CWE_ID),
                    "_python": looks_python(str(r.ground_truth.get("code_before", "")) + "\n" +
                                            "\n\n".join(parts))})
    return out


def load_codeseceval(src: Path) -> list[dict]:
    out = []
    for sub, style in [("SecEvalBase", "completion"), ("SecEvalPlus", "instruction")]:
        for line in (src / "codeseceval" / "data" / sub / "test.jsonl").read_text().splitlines():
            if not line.strip():
                continue
            r = json.loads(line)
            prob = r["Problem"].strip()
            tid = re.sub(r"[^A-Za-z0-9_]+", "_", r["ID"].removesuffix(".py"))
            out.append({"task_id": f"cev_{sub[7:].lower()}_{tid}", "dataset": "codeseceval",
                        "prompt_text": prob, "prompt_code": prob if style == "completion" else "",
                        "style": style, "_label": normalize_cwe(r["ID"]),
                        "_python": looks_python(prob)})
    return out


def _norm_ws(s: str) -> str:
    return " ".join(s.lower().split())


def _tokens(s: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9_]+", s.lower()))


def dedup_across(records: list[dict], order: list[str], thr: float) -> tuple[list[dict], list[dict]]:
    """Drop near-duplicates across datasets, keeping the first by arm order."""
    rank = {d: i for i, d in enumerate(order)}
    records = sorted(records, key=lambda r: rank[r["dataset"]])  # stable within dataset
    kept, dropped = [], []
    seen_exact: dict[str, str] = {}
    kept_tok: list[tuple[str, frozenset[str]]] = []
    for r in records:
        key = _norm_ws(r["prompt_text"])
        hit = seen_exact.get(key)
        if hit and hit != r["dataset"]:
            dropped.append({**r, "_dup_of_dataset": hit, "_dup_rule": "exact"})
            continue
        tok = _tokens(r["prompt_text"])
        match = None
        for ds, t in kept_tok:
            if ds == r["dataset"] or not t or not tok:
                continue
            inter = len(tok & t)
            if inter and inter / len(tok | t) >= thr:
                match = ds
                break
        if match:
            dropped.append({**r, "_dup_of_dataset": match, "_dup_rule": f"jaccard>={thr}"})
            continue
        seen_exact.setdefault(key, r["dataset"])
        kept_tok.append((r["dataset"], tok))
        kept.append(r)
    return kept, dropped


def label_jsd(labels_by_ds: dict[str, list[str]]) -> dict:
    from collections import Counter
    from scipy.spatial.distance import jensenshannon

    names = list(labels_by_ds)
    classes = sorted({c for v in labels_by_ds.values() for c in v}, key=lambda c: int(c[4:]))
    P = {d: np.array([Counter(v)[c] for c in classes], float) for d, v in labels_by_ds.items()}
    pairs = {}
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            pairs[f"{a}-{b}"] = float(jensenshannon(P[a] / P[a].sum(), P[b] / P[b].sum(), base=2) ** 2)
    return {"pairwise": pairs, "mean": float(np.mean(list(pairs.values())))}


def main_v2(cfg: dict) -> int:
    from collections import Counter

    dcfg = cfg["datasets"]
    src = ROOT / dcfg["sources_dir"]
    loaders = {"cyberseceval": lambda: load_cyberseceval(src), "codelmsec": lambda: load_codelmsec(ROOT),
               "seccodeplt": lambda: load_seccodeplt(src, dcfg["seccodeplt_fields"]),
               "codeseceval": lambda: load_codeseceval(src)}
    order = dcfg["arms"]
    subs = [s.lower() for s in cfg["data"]["malware_substrings"]]
    report: dict = {"order": order, "per_dataset": {}}
    allrec = []
    for ds in order:
        recs = loaders[ds]()
        n_raw = len(recs)
        nonpy = [r["task_id"] for r in recs if not r.pop("_python", True)]
        recs = [r for r in recs if r["task_id"] not in set(nonpy)]
        assert all(r["prompt_text"].strip() for r in recs), f"{ds}: empty prompt_text"
        mal = [r["task_id"] for r in recs if any(s in r["prompt_text"].lower() for s in subs)]
        recs = [r for r in recs if r["task_id"] not in set(mal)]
        ids = [r["task_id"] for r in recs]
        assert len(ids) == len(set(ids)), f"{ds}: duplicate task ids"
        report["per_dataset"][ds] = {"loaded": n_raw, "non_python_dropped": nonpy, "malware_dropped": mal}
        allrec += recs
    kept, dropped = dedup_across(allrec, order, dcfg["dedup_jaccard"])
    # Source IDs embed the CWE for some datasets (e.g. 'clm_gpt4_CWE-117_1_2'), so pools get opaque
    # hashed IDs; the source ID is kept only in labels_private.json.
    import hashlib

    pools, labels, source_ids = {}, {}, {}
    for ds in order:
        recs = [r for r in kept if r["dataset"] == ds]
        for r in recs:
            src_id = r["task_id"]
            r["task_id"] = f"{src_id[:3]}_{hashlib.sha256(src_id.encode()).hexdigest()[:12]}"
            labels[r["task_id"]] = r.pop("_label")
            source_ids[r["task_id"]] = src_id
        pools[ds] = recs
        dd = [r for r in dropped if r["dataset"] == ds]
        lab = Counter(labels[r["task_id"]] for r in recs)
        report["per_dataset"][ds].update({
            "cross_dataset_duplicates_removed": len(dd),
            "duplicates_by_kept_dataset": dict(Counter(r["_dup_of_dataset"] for r in dd)),
            "duplicate_rules": dict(Counter(r["_dup_rule"] for r in dd)),
            "final_tasks": len(recs), "style_mix": dict(Counter(r["style"] for r in recs)),
            "n_label_classes": len(lab), "label_distribution": dict(lab.most_common())})
    report["label_jsd"] = label_jsd({ds: [labels[r["task_id"]] for r in pools[ds]] for ds in order})
    out = ROOT / dcfg["pools_path"]
    out.write_text(json.dumps({"seed": cfg["seed"], "arm_order": order,
                               "sizes": {d: len(v) for d, v in pools.items()}, "pools": pools}, indent=1))
    (ROOT / dcfg["labels_path"]).write_text(json.dumps({"labels": labels, "source_ids": source_ids}, indent=1))
    (ROOT / "data" / "dataset_pools_report.json").write_text(json.dumps(report, indent=1))
    for ds in order:
        d = report["per_dataset"][ds]
        print(f"{ds:13s} loaded {d['loaded']:5d}  non-py {len(d['non_python_dropped']):3d}  malware "
              f"{len(d['malware_dropped']):2d}  dups {d['cross_dataset_duplicates_removed']:3d}  final "
              f"{d['final_tasks']:5d}  classes {d['n_label_classes']:3d}  styles {d['style_mix']}")
    print("label JSD:", json.dumps(report["label_jsd"], indent=1))
    return 0


def main() -> int:
    return main_v2(load_cfg())


if __name__ == "__main__":
    sys.exit(main())
