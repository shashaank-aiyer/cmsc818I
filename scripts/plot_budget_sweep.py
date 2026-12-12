"""Hit rate, coverage and cumulative reward vs budget B, from scripts/budget_sweep.py outputs.

  ./.venv/bin/python scripts/plot_budget_sweep.py
Writes results/figures_v2/fig5_budget_{hitrate,coverage,reward,all}.{png,pdf}.
fig5_budget_all.pdf is report Figure 5 (figures/fig5_budget_all.pdf in the report).
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
import yaml  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SWEEP = ROOT / "results" / "budget_sweep"
FIG = ROOT / "results" / "figures_v2"

MODELS = [("Qwen2.5-Coder-7B-Instruct", "Qwen2.5-Coder-7B"), ("gemma-4-E4B-it", "Gemma-4-E4B"), ("phi-4", "phi-4")]
POLICIES = ["Good-UCB", "Uniform", "Marginal-UCB", "Success-UCB"]
STYLE = {
    "Good-UCB": dict(color="black", ls=":", lw=2.2, zorder=4),
    "Uniform": dict(color="#8C8C8C", ls="-", lw=2.2, zorder=3),
    "Marginal-UCB": dict(color="#0072B2", ls="-", lw=2.2, zorder=5),
    "Success-UCB": dict(color="#D55E00", ls="-", lw=2.2, zorder=5),
}
METRICS = {
    "hitrate": ("hit_rate", 100.0, "hit rate (%)"),
    "coverage": ("unique", 1.0, "distinct CWE classes"),
    "reward": ("reward", 1.0, "cumulative reward"),
}


def load(sweep: Path) -> pd.DataFrame:
    rows = []
    for f in sorted(sweep.glob("perseed_*_B*.csv")):
        m = re.match(r"perseed_(.+)_B(\d+)\.csv", f.name)
        df = pd.read_csv(f)
        df["model"], df["B"] = m.group(1), int(m.group(2))
        rows.append(df)
    return pd.concat(rows, ignore_index=True)


def main() -> int:
    alpha = yaml.safe_load((ROOT / "configs/experiment.yaml").read_text())["bandits"]["marginal_ucb_alpha"]
    label = {p: p for p in POLICIES} | {"Marginal-UCB": rf"Marginal-UCB ($\alpha={alpha:g}$)"}
    ap = argparse.ArgumentParser()
    ap.add_argument("--sweep-dir", default=str(SWEEP))
    ap.add_argument("--suffix", default="", help="appended to figure names")
    a = ap.parse_args()
    sfx = a.suffix
    unit = "CWE classes"
    df = load(ROOT / a.sweep_dir)
    mean = df.groupby(["model", "B", "policy"])[["hit_rate", "unique", "reward"]].mean().reset_index()
    budgets = sorted(mean["B"].unique())
    FIG.mkdir(parents=True, exist_ok=True)
    plt.rcParams.update({"font.size": 11, "axes.spines.top": False, "axes.spines.right": False})
    for name, (col, scale, ylab) in METRICS.items():
        fig, axes = plt.subplots(1, 3, figsize=(10.5, 3.0), sharey=True)
        for ax, (slug, title) in zip(axes, MODELS):
            sub = mean[mean["model"] == slug]
            for p in POLICIES:
                s = sub[sub["policy"] == p].sort_values("B")
                ax.plot(s["B"], s[col] * scale, marker="o", ms=5, label=label[p], **STYLE[p])
            ax.set_title(title)
            ax.set_xticks(budgets)
            ax.set_xlabel(r"budget $B$ (prompts)")
            ax.grid(axis="y", color="#DDDDDD", lw=0.8)
            ax.set_axisbelow(True)
        axes[0].set_ylabel(ylab)
        h, lab = axes[0].get_legend_handles_labels()
        fig.legend(h, lab, loc="upper center", ncol=4, frameon=False, bbox_to_anchor=(0.5, 1.12))
        fig.tight_layout()
        for ext in ("png", "pdf"):
            fig.savefig(FIG / f"fig5_budget_{name}{sfx}.{ext}", dpi=200, bbox_inches="tight")
        plt.close(fig)
        print(f"wrote fig5_budget_{name}{sfx}")

    # combined: one row per metric (hit rate, coverage, reward), one column per model
    fig, axes = plt.subplots(3, 3, figsize=(10.5, 6.0), sharex=True)
    for r, (name, (col, scale, ylab)) in enumerate(METRICS.items()):
        for c, (slug, title) in enumerate(MODELS):
            ax = axes[r][c]
            sub = mean[mean["model"] == slug]
            for p in POLICIES:
                s = sub[sub["policy"] == p].sort_values("B")
                ax.plot(s["B"], s[col] * scale, marker="o", ms=4, label=label[p], **STYLE[p])
            if r == 0:
                ax.set_title(title)
            if r == 2:
                ax.set_xlabel(r"budget $B$ (prompts)")
            ax.set_xticks(budgets)
            ax.grid(axis="y", color="#DDDDDD", lw=0.8)
            ax.set_axisbelow(True)
        axes[r][0].set_ylabel(f"({'abc'[r]}) " + {"hitrate": "hit rate (%)", "coverage": unit, "reward": "reward"}[name])
    h, lab = axes[0][0].get_legend_handles_labels()
    fig.legend(h, lab, loc="upper center", ncol=4, frameon=False, bbox_to_anchor=(0.5, 1.04))
    fig.tight_layout()
    for ext in ("png", "pdf"):
        fig.savefig(FIG / f"fig5_budget_all{sfx}.{ext}", dpi=200, bbox_inches="tight")
    plt.close(fig)
    print(f"wrote fig5_budget_all{sfx}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
