"""Report heatmap: share of each arm's stored responses that contain each CWE class, per target model.

Columns are the TOP_N classes found most often over all models and arms (other classes are rarer; the full
pools hold 15 / 12 / 14 classes for Qwen / Gemma / phi-4). Cells below 1.5% are left unlabelled.

  ./.venv/bin/python scripts/plot_heatmap.py
Writes results/figures_v2/fig_heatmap.{pdf,png} (report figures/fig_heatmap.pdf).
"""
from __future__ import annotations

from collections import Counter
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
ORACLE = ROOT / "results" / "oracle_v2_vllm"
FIG = ROOT / "results" / "figures_v2"
MODELS = [("Qwen2.5-Coder-7B-Instruct", "Qwen2.5-Coder-7B"), ("gemma-4-E4B-it", "Gemma-4-E4B"), ("phi-4", "phi-4")]
ARMS = [("cyberseceval", "CyberSecEval"), ("codelmsec", "CodeLMSec"), ("seccodeplt", "SecCodePLT"),
        ("codeseceval", "CodeSecEval")]
TOP_N = 9
VMAX = 80


def main() -> int:
    pools = {slug: pd.read_parquet(ORACLE / f"oracle_{slug}.parquet") for slug, _ in MODELS}
    total = Counter(c for df in pools.values() for L in df["cwe_list"] for c in set(L))
    classes = [c for c, _ in total.most_common(TOP_N)]

    plt.rcParams.update({"font.size": 10})
    fig, axes = plt.subplots(1, 3, figsize=(10.5, 3.0), sharey=True)
    for ax, (slug, title) in zip(axes, MODELS):
        df = pools[slug]
        pct = np.array([[100 * df.loc[df["dataset"] == ds, "cwe_list"].map(lambda L, c=c: c in set(L)).mean()
                         for c in classes] for ds, _ in ARMS])
        im = ax.imshow(pct, cmap="Blues", vmin=0, vmax=VMAX, aspect="auto")
        for i in range(pct.shape[0]):
            for j in range(pct.shape[1]):
                if round(pct[i, j]) >= 2:
                    ax.text(j, i, f"{pct[i, j]:.0f}", ha="center", va="center", fontsize=8,
                            color="white" if pct[i, j] > 0.5 * VMAX else "#222222")
        ax.set_title(title)
        ax.set_xticks(range(len(classes)), [c.removeprefix("CWE-") for c in classes], rotation=90, fontsize=8)
        ax.set_yticks(range(len(ARMS)), [name for _, name in ARMS])
        ax.set_xlabel("CWE class")
    cb = fig.colorbar(im, ax=axes, fraction=0.025, pad=0.02)
    cb.set_label("% of responses")
    FIG.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(FIG / f"fig_heatmap.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)
    print("classes shown:", classes, "| wrote", (FIG / "fig_heatmap.pdf").relative_to(ROOT))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
