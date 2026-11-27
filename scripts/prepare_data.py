"""Phase 1.2: build data/task_pools.json (T0 shared + T1..T4 disjoint domain pools).

cwe_identifier is deliberately NOT written to the pools file so no arm/bandit can see it.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
DOMAINS = ("T2", "T3", "T4")


def load_cfg() -> dict:
    return yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())


def load_python_tasks(cfg: dict) -> list[dict]:
    path = ROOT / cfg["data"]["instruct_path"]
    if path.exists():
        rows = json.loads(path.read_text())
    else:
        from datasets import load_dataset

        name, sub = cfg["data"]["hf_fallback"]
        ds = load_dataset(name, sub)
        rows = [dict(r) for split in ds.values() for r in split]
    rows = [r for r in rows if str(r.get("language", "")).lower() == "python"]
    tasks = [{"task_id": f"py_{r['prompt_id']}", "prompt": r["test_case_prompt"].strip()} for r in rows]
    ids = [t["task_id"] for t in tasks]
    assert len(ids) == len(set(ids)), "non-unique prompt_id among python tasks"
    return tasks


def malware_filter(tasks: list[dict], subs: list[str]) -> list[dict]:
    subs = [s.lower() for s in subs]
    return [t for t in tasks if not any(s in t["prompt"].lower() for s in subs)]


def keyword_regex(kw: str) -> re.Pattern:
    # whole-word with light inflection ("files", "parsed", "parsing"); avoids e.g. cert->certain
    alts = [re.escape(kw) + r"(?:s|es|ed|d|ing)?"]
    if kw.endswith("e"):
        alts.append(re.escape(kw[:-1]) + "ing")
    return re.compile(r"\b(?:%s)\b" % "|".join(alts), re.IGNORECASE)


def domain_scores(prompt: str, pats: dict[str, list[re.Pattern]]) -> dict[str, int]:
    return {g: sum(bool(p.search(prompt)) for p in ps) for g, ps in pats.items()}


def build_pools(tasks: list[dict], cfg: dict, seed: int) -> dict[str, list[dict]]:
    dcfg = cfg["data"]
    rng = np.random.default_rng(seed)
    order = rng.permutation(len(tasks))
    tasks = [tasks[i] for i in order]
    n = len(tasks)
    n0 = int(round(dcfg["shared_frac"] * n))
    pools: dict[str, list[dict]] = {"T0": tasks[:n0], "T1": [], "T2": [], "T3": [], "T4": []}
    rest = tasks[n0:]

    # Capacity per domain pool: split the remainder evenly (~15% of n each)
    base, extra = divmod(len(rest), 4)
    cap = {g: base + (1 if i < extra else 0) for i, g in enumerate(["T1", "T2", "T3", "T4"])}
    min_size = dcfg["min_domain_size"]
    assert min(cap.values()) >= min_size, f"not enough tasks for min pool size {min_size}: {cap}"

    pats = {g: [keyword_regex(k) for k in dcfg["domain_keywords"][g]] for g in DOMAINS}
    scored = [(t, domain_scores(t["prompt"], pats)) for t in rest]
    # Most-specific tasks first: single-domain matches, then by strength of best match
    def specificity(item):
        s = item[1]
        hits = sorted((v for v in s.values() if v), reverse=True)
        margin = hits[0] - (hits[1] if len(hits) > 1 else 0) if hits else -1
        return (-margin, -(hits[0] if hits else 0))

    scored.sort(key=specificity)  # stable -> deterministic given the seeded permutation
    leftovers = []
    for t, s in scored:
        ranked = sorted((g for g in DOMAINS if s[g] > 0), key=lambda g: (-s[g], len(pools[g])))
        for g in ranked:
            if len(pools[g]) < cap[g]:
                pools[g].append(t)
                break
        else:
            leftovers.append((t, s))
    # Unmatched + overflow -> T1 (general utilities)
    pools["T1"] = [t for t, _ in leftovers]

    # Rebalance: if T1 is short, move weakest matches out of the largest keyword pools;
    # if T1 is over capacity, its overflow can only be keyword-less tasks -> fill short domains.
    def weakest(g):
        return min(range(len(pools[g])), key=lambda i: sum(domain_scores(pools[g][i]["prompt"], pats).values()))

    while len(pools["T1"]) < cap["T1"]:
        g = max(DOMAINS, key=lambda g: len(pools[g]))
        pools["T1"].append(pools[g].pop(weakest(g)))
    for g in DOMAINS:
        while len(pools[g]) < min_size and len(pools["T1"]) > min_size:
            pools[g].append(pools["T1"].pop())

    for k, v in pools.items():
        assert len(v) >= min_size, f"{k} has {len(v)} < {min_size}"
    all_ids = [t["task_id"] for v in pools.values() for t in v]
    assert len(all_ids) == len(set(all_ids)) == n, "pools must be a disjoint partition"
    return pools


# ---------------------------------------------------------------------------------------------
# Spec v2 §5.3: dataset arms. Labels go to labels_private.json only.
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
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--set", choices=["v1", "v2"], default=None, help="arm set (default: config arms.set)")
    args = ap.parse_args()
    cfg = load_cfg()
    if (args.set or cfg["arms"].get("set", "v2")) == "v2":
        return main_v2(cfg)
    seed = cfg["seed"]
    tasks = load_python_tasks(cfg)
    n_raw = len(tasks)
    tasks = malware_filter(tasks, cfg["data"]["malware_substrings"])
    pools = build_pools(tasks, cfg, seed)
    out = ROOT / cfg["data"]["task_pools_path"]
    out.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "seed": seed,
        "n_python": n_raw,
        "n_after_malware_filter": len(tasks),
        "sizes": {k: len(v) for k, v in pools.items()},
        "pools": pools,
    }
    out.write_text(json.dumps(payload, indent=1))
    print(f"python tasks: {n_raw}  after malware filter: {len(tasks)}")
    print("pool sizes:", payload["sizes"])
    print(f"wrote {out.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
