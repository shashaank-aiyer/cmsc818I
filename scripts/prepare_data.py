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


def main() -> int:
    cfg = load_cfg()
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
