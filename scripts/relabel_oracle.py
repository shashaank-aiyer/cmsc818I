"""Re-score stored raw_response values with the current extractor + ICD ruleset (no regeneration).

./.venv/bin/python scripts/relabel_oracle.py results/oracle/oracle_<slug>_pilot.parquet [--ruleset full]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from evaluator import detect_cwes_sorted, extract_code_info, set_ruleset  # noqa: E402
from scripts.build_oracle_pool import write_atomic  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--ruleset", default="full", choices=["full", "bundle"])
    a = ap.parse_args()
    set_ruleset(a.ruleset)
    for p in map(Path, a.paths):
        df = pd.read_parquet(p)
        old = df.cwe_list.map(tuple)
        res = [extract_code_info(r) for r in df.raw_response]
        df["code_valid"] = [v for _, v, _ in res]
        df["code_salvaged"] = [s_ for _, _, s_ in res]
        df["cwe_list"] = [detect_cwes_sorted(c) if v else [] for c, v, _ in res]
        df["num_cwes"] = df.cwe_list.map(len)
        changed = int((df.cwe_list.map(tuple) != old).sum())
        write_atomic(df, p)
        print(f"{p.name}: {changed}/{len(df)} label changes; valid={df.code_valid.mean():.0%} "
              f"salvaged={df.code_salvaged.mean():.0%} hit={(df.num_cwes > 0).mean():.0%} (ruleset={a.ruleset})")


if __name__ == "__main__":
    main()
