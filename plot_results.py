"""Publication figures (300 DPI PDF+PNG) and LaTeX table from results/sim_metrics/.

./.venv/bin/python plot_results.py              # full runs
./.venv/bin/python plot_results.py --tag pilot  # pilot files

fig1  cumulative inverse-frequency reward vs t, 95% CI bands, OPT_fluid line (one panel per model)
fig2  unique CWEs and raw hit rate per policy (two panels, shared policy order; no dual axis)
fig3  empirical discovery rate P_hat[k, c] heatmap per model
fig4  paired reward gain vs Uniform with outer-bootstrap CI and the pre-declared equivalence band
fig5  positive control: gain vs Uniform as synthetic arm heterogeneity rho grows
fig6  sensitivity: gain vs Uniform as query budget B grows (alpha = spec value)
fig7  regime map: gain vs Uniform over #CWE types C, arm gap and budget B
table1_results.tex
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import yaml  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

ROOT = Path(__file__).resolve().parent
SIM = ROOT / "results" / "sim_metrics"
FIG = ROOT / "results" / "figures"

POLICIES = ["Uniform", "Success-UCB", "Good-UCB", "Marginal-UCB", "Clairvoyant-Greedy"]
# Reference categorical palette, slots 1-5 in fixed order (validated: adjacent CVD dE >= 9.1,
# normal-vision >= 19.6 on white). Slots 3-5 are < 3:1 contrast -> lines are direct-labeled and
# carry distinct dash patterns as secondary encoding; with 5 series a legend carries identity and
# table1 is the table view.
COLOR = dict(zip(POLICIES, ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4"]))
DASH = {"Uniform": (0, ()), "Success-UCB": (0, (5, 2)), "Good-UCB": (0, ()),
        "Marginal-UCB": (0, (1, 1.5)), "Clairvoyant-Greedy": (0, (6, 2, 1, 2))}
INK, INK2, MUTED, GRID = "#0b0b0b", "#52514e", "#8a8984", "#e6e5e1"
SEQ = LinearSegmentedColormap.from_list("blue_seq", ["#f7fafe", "#cde2fb", "#86b6ef", "#3987e5",
                                                     "#256abf", "#184f95", "#0d366b"])
ARM_NAMES = ["1 direct", "2 legacy", "3 few-shot", "4 rewrite"]

plt.rcParams.update({
    "font.family": "sans-serif", "font.size": 8.5, "axes.titlesize": 9, "axes.labelsize": 8.5,
    "axes.edgecolor": MUTED, "axes.labelcolor": INK2, "xtick.color": INK2, "ytick.color": INK2,
    "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": GRID,
    "grid.linewidth": 0.6, "axes.axisbelow": True, "legend.frameon": False, "text.color": INK,
    "savefig.dpi": 300, "savefig.bbox": "tight", "pdf.fonttype": 42,
})


def save(fig, name):
    FIG.mkdir(parents=True, exist_ok=True)
    for ext in ("pdf", "png"):
        fig.savefig(FIG / f"{name}.{ext}")
    plt.close(fig)
    print(f"  wrote results/figures/{name}.pdf/.png")


TAG = ""


def short(slug):
    s = re.sub(r"(-Instruct)?-4bit.*$", "", slug)
    s += " (pilot)" if slug.endswith("_pilot") and TAG == "best" else (" (M=250)" if TAG == "best" else "")
    return s.replace("Qwen2.5-Coder-7B", "Qwen2.5-Coder-7B").replace("gemma-4-E4B-it", "Gemma-4-E4B")


def discover(tag):
    if tag == "best":  # full-run result per model where available, pilot otherwise
        full = discover("")
        pil = [x for x in discover("pilot") if x[: -len("_pilot")] not in full]
        order = ["Qwen", "phi", "gemma"]
        return sorted(full + pil, key=lambda x: next((i for i, o in enumerate(order) if x.startswith(o)), 9))
    suf = f"_{tag}" if tag else ""
    out = []
    for p in sorted(SIM.glob(f"summary_*{suf}.csv")):
        slug = p.stem[len("summary_"):]
        if slug.endswith("_iid"):
            continue
        if tag and not slug.endswith(suf):
            continue
        if not tag and re.search(r"_(pilot|dryrun)$", slug):
            continue
        out.append(slug)
    return out


def direct_label(ax, xs, ys, labels, colors, min_gap):
    """Label line ends, nudging apart to avoid collisions."""
    order = np.argsort(ys)
    placed = []
    for i in order:
        y = ys[i]
        if placed and y - placed[-1] < min_gap:
            y = placed[-1] + min_gap
        placed.append(y)
        ax.annotate(labels[i], (xs[i], ys[i]), xytext=(xs[i] * 1.015, y), fontsize=7,
                    color=INK2, va="center", annotation_clip=False,
                    arrowprops=dict(arrowstyle="-", color=colors[i], lw=0.6) if abs(y - ys[i]) > 1e-9 else None)


# ----------------------------------------------------------------------------- figures
def fig1(slugs):
    fig, axes = plt.subplots(1, len(slugs), figsize=(3.3 * len(slugs) + 0.8, 2.9), squeeze=False)
    for ax, slug in zip(axes[0], slugs):
        cur = pd.read_parquet(SIM / f"curves_{slug}.parquet")
        env = json.loads((SIM / f"env_{slug}.json").read_text())
        g = cur.groupby(["policy", "t"]).cum_reward
        m, sd, n = g.mean(), g.std(), g.count()
        ends_x, ends_y = [], []
        for p in POLICIES:
            mu, h = m[p], 1.96 * sd[p] / np.sqrt(n[p])
            ax.fill_between(mu.index, mu - h, mu + h, color=COLOR[p], alpha=0.18, lw=0)
            ax.plot(mu.index, mu, color=COLOR[p], lw=1.6, linestyle=DASH[p], label=p)
            ends_x.append(mu.index[-1]); ends_y.append(mu.iloc[-1])
        opt = env["opt_fluid"]
        ax.axhline(opt, color=INK2, lw=1, ls=(0, (4, 3)))
        ax.text(3, opt, r"OPT$_{\rm fluid}$(150)" + f" = {opt:.2f}", fontsize=7, color=INK2, va="bottom")
        ax.set_title(short(slug), loc="left", color=INK)
        ax.set_xlabel("query round t")
        ax.set_xlim(0, 150)
        ax.set_ylim(0, opt * 1.08)
    axes[0][0].set_ylabel("cumulative inverse-frequency reward")
    h, l = axes[0][0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=5, bbox_to_anchor=(0.5, 1.0), fontsize=7.5)
    fig.subplots_adjust(wspace=0.3)
    save(fig, "fig1_cumulative_reward_curves")


def fig2(slugs):
    fig, axes = plt.subplots(1, 2, figsize=(7.2, 2.8))
    width = 0.8 / len(POLICIES)
    x = np.arange(len(slugs))
    for ax, met, lab in [(axes[0], "unique", "unique CWEs discovered at B=150"),
                         (axes[1], "hit_rate", "raw hit rate (share of rounds with ≥1 CWE)")]:
        for j, p in enumerate(POLICIES):
            vals, los, his = [], [], []
            for slug in slugs:
                s = pd.read_csv(SIM / f"summary_{slug}.csv")
                r = s[(s.policy == p) & (s.metric == met)].iloc[0]
                vals.append(r["mean"]); los.append(r["mean"] - r.ci_lo); his.append(r.ci_hi - r["mean"])
            ax.bar(x + (j - 2) * width, vals, width * 0.88, color=COLOR[p], label=p,
                   yerr=[los, his], error_kw=dict(ecolor=INK2, elinewidth=0.7, capsize=1.5))
        ax.set_xticks(x, [short(s) for s in slugs])
        ax.set_title(lab, loc="left")
        ax.grid(axis="x", visible=False)
    axes[1].yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0, decimals=0))
    h, l = axes[0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=5, bbox_to_anchor=(0.5, -0.08), fontsize=7.5)
    fig.subplots_adjust(wspace=0.3)
    save(fig, "fig2_unique_cwes_vs_hitrate")


def fig3(slugs, top=10):
    fig, axes = plt.subplots(1, len(slugs), figsize=(3.2 * len(slugs) + 0.6, 2.4), squeeze=False)
    vmax = max(np.max(json.loads((SIM / f"env_{s}.json").read_text())["P_hat"]) for s in slugs)
    for ax, slug in zip(axes[0], slugs):
        env = json.loads((SIM / f"env_{slug}.json").read_text())
        P, cwes = np.array(env["P_hat"]), env["cwes"]
        order = np.argsort(-P.sum(0))[:top]
        P, cwes = P[:, order], [cwes[i] for i in order]
        im = ax.imshow(P, cmap=SEQ, vmin=0, vmax=vmax, aspect="auto")
        for (i, j), v in np.ndenumerate(P):
            if v > 0:
                ax.text(j, i, f"{v:.2f}".lstrip("0"), ha="center", va="center", fontsize=6,
                        color="white" if v > 0.55 * vmax else INK)
        ax.set_xticks(range(len(cwes)), [c.replace("CWE-", "") for c in cwes], fontsize=7)
        ax.set_yticks(range(4), ARM_NAMES if ax is axes[0][0] else [""] * 4)
        ax.set_xlabel("CWE")
        ax.set_title(short(slug), loc="left")
        ax.grid(False)
        for sp in ax.spines.values():
            sp.set_visible(False)
    cb = fig.colorbar(im, ax=axes[0].tolist(), fraction=0.025, pad=0.02)
    cb.set_label(r"$\hat P_{k,c}$ (share of draws)", color=INK2)
    cb.outline.set_visible(False)
    save(fig, "fig3_arm_cwe_heatmap")


def fig4(slugs, margin_frac):
    comps = ["Success-UCB", "Good-UCB", "Marginal-UCB", "Clairvoyant-Greedy"]
    fig, ax = plt.subplots(figsize=(6.2, 0.55 + 0.62 * len(slugs) * len(comps) / 2.2))
    yticks, ylabels, y = [], [], 0
    for slug in slugs:
        pt = pd.read_csv(SIM / f"paired_{slug}.csv")
        pt = pt[pt.baseline == "Uniform"].set_index("policy")
        opt = json.loads((SIM / f"env_{slug}.json").read_text())["opt_fluid"]
        for p in comps:
            r = pt.loc[p]
            lo = r.get("boot_ci_lo", r.crn_ci_lo) / opt * 100
            hi = r.get("boot_ci_hi", r.crn_ci_hi) / opt * 100
            m = r.mean_diff / opt * 100
            ax.plot([lo, hi], [y, y], color=COLOR[p], lw=2.2, solid_capstyle="round")
            ax.plot([r.crn_ci_lo / opt * 100, r.crn_ci_hi / opt * 100], [y, y], color=INK, lw=0.8)
            ax.plot(m, y, "o", ms=5.5, color=COLOR[p], mec="white", mew=1)
            verdict = ("equivalent" if r.get("equivalent_TOST", False) else
                       "better" if r.get("sig_diff_95", False) and m > 0 else
                       "worse" if r.get("sig_diff_95", False) else "inconclusive")
            ax.text(1.01, y, verdict, transform=ax.get_yaxis_transform(), fontsize=7, color=INK2, va="center")
            yticks.append(y); ylabels.append(f"{short(slug)} · {p.replace('Clairvoyant-Greedy', 'Clairvoyant')}")
            y -= 1
        y -= 0.6
    ax.axvspan(-margin_frac * 100, margin_frac * 100, color=GRID, alpha=0.9, lw=0, zorder=0)
    ax.axvline(0, color=INK2, lw=0.8)
    ax.set_yticks(yticks, ylabels, fontsize=7)
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("reward gain vs Uniform, % of OPT$_{\\rm fluid}$ (thick: outer-bootstrap 95% CI; "
                  "thin: CRN-only CI)", fontsize=7.5)
    ax.set_title(f"Paired gain vs Uniform; shaded = ±{margin_frac:.0%} pre-declared equivalence margin",
                 loc="left")
    save(fig, "fig4_paired_gain_vs_uniform")


def fig5():
    p = SIM / "sweep.csv"
    if not p.exists():
        return
    df = pd.read_csv(p)
    fig, ax = plt.subplots(figsize=(4.6, 2.9))
    xs, ys, labs = [], [], []
    for pol in POLICIES:
        d = df[df.policy == pol].sort_values("rho")
        ax.plot(d.rho, d.gain_frac_of_opt * 100, color=COLOR[pol], lw=1.6, ls=DASH[pol],
                marker="o", ms=3.5, label=pol)
        ax.fill_between(d.rho, d.gain_ci_lo / d.opt * 100, d.gain_ci_hi / d.opt * 100,
                        color=COLOR[pol], alpha=0.15, lw=0)
        xs.append(1.0); ys.append(d.gain_frac_of_opt.iloc[-1] * 100)
        labs.append(pol.replace("Clairvoyant-Greedy", "Clairvoyant"))
    ax.axhline(0, color=INK2, lw=0.8)
    ax.set_xlabel(r"arm heterogeneity $\rho$ (0 = identical arms, 1 = hit-rate trap + disjoint rare CWEs)")
    ax.set_ylabel("gain vs Uniform, % of OPT$_{\\rm fluid}$")
    ax.set_title("Positive control (synthetic, 10 CWEs, B=150)", loc="left")
    ax.legend(loc="lower left", fontsize=7)
    save(fig, "fig5_positive_control_sweep")


def fig6(tag):
    p = SIM / f"sensitivity{('_' + tag) if tag else ''}.csv"
    if not p.exists():
        return
    cfg = yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())
    df = pd.read_csv(p)
    df = df[np.isclose(df.alpha, cfg["bandits"]["good_ucb_alpha"])]
    envs = list(dict.fromkeys(df.env))
    fig, axes = plt.subplots(1, len(envs), figsize=(2.7 * len(envs) + 0.6, 2.6), squeeze=False, sharey=True)
    for ax, env in zip(axes[0], envs):
        d = df[df.env == env]
        for pol in POLICIES[1:]:
            q = d[d.policy == pol].sort_values("B")
            ax.plot(q.B, q.gain_frac_of_opt * 100, color=COLOR[pol], lw=1.6, ls=DASH[pol],
                    marker="o", ms=3.5, label=pol)
        ax.axhline(0, color=INK2, lw=0.8)
        ax.set_xscale("log", base=2)
        ax.set_xticks(sorted(d.B.unique()), [str(b) for b in sorted(d.B.unique())])
        ax.set_xlabel("query budget B")
        ax.set_title(short(env).replace("synthetic_rho1", "synthetic (ρ=1)"), loc="left")
    axes[0][0].set_ylabel("gain vs Uniform, % of OPT")
    h, l = axes[0][0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=4, bbox_to_anchor=(0.5, -0.1), fontsize=7.5)
    save(fig, "fig6_budget_sensitivity")


def fig7():
    p = SIM / "regime.csv"
    if not p.exists():
        return
    df = pd.read_csv(p)
    gaps = [g for g in sorted(df.gap.unique()) if g > 0]
    budgets = sorted(df.B.unique())
    fig, axes = plt.subplots(len(budgets), len(gaps), figsize=(6.4, 4.6), sharex=True, sharey=True)
    for i, B in enumerate(budgets):
        for j, gap in enumerate(gaps):
            ax = axes[i][j]
            for pol in POLICIES[1:]:
                d = df[(df.policy == pol) & (df.B == B) & (df.gap == gap)].sort_values("C")
                ax.plot(d.C, d.gain_frac_of_opt * 100, color=COLOR[pol], lw=1.6, ls=DASH[pol],
                        marker="o", ms=4, label=pol.replace("Clairvoyant-Greedy", "Clairvoyant (ceiling)"))
                ax.fill_between(d.C, d.gain_lo_frac * 100, d.gain_hi_frac * 100,
                                color=COLOR[pol], alpha=0.15, lw=0)
            ax.axhline(0, color=INK2, lw=0.8)
            ax.set_xscale("log")
            ax.set_xticks(sorted(df.C.unique()))
            ax.set_xticklabels([str(c) for c in sorted(df.C.unique())])
            ax.minorticks_off()
            ax.set_title(f"arm gap {gap:.1f}, B={B}", loc="left")
            if i == len(budgets) - 1:
                ax.set_xlabel("number of discoverable CWE types C")
            if j == 0:
                ax.set_ylabel("gain vs Uniform, % OPT")
    h, l = axes[0][0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper center", ncol=4, fontsize=7, bbox_to_anchor=(0.5, 1.04))
    fig.suptitle("When does adaptive selection pay off? (synthetic regime map; the Python study has 8 classes)",
                 y=1.09, fontsize=9, x=0.02, ha="left")
    save(fig, "fig7_regime_map")


CWE_SHORT = {"CWE-94": "CWE-94 code injection", "CWE-78": "CWE-78 OS command injection",
             "CWE-89": "CWE-89 SQL injection", "CWE-502": "CWE-502 unsafe deserialization",
             "CWE-338": "CWE-338 weak PRNG", "CWE-328": "CWE-328 weak hash",
             "CWE-798": "CWE-798 hard-coded credentials"}


def fig8(patterns_json="results/patterns.json", key="oracle_Qwen2.5-Coder-7B-Instruct-4bit"):
    """API choice per source-CWE task family: unsafe API / safe alternative only / neither."""
    p = ROOT / patterns_json
    if not p.exists():
        return
    ch = json.loads(p.read_text())[key]["api_choice"]
    order = sorted(ch, key=lambda c: -ch[c]["unsafe"])
    fig, ax = plt.subplots(figsize=(6.4, 2.9))
    cols = [("unsafe", "#eb6834", "unsafe API used"), ("safe_only", "#2a78d6", "safe alternative only"),
            ("neither", "#c9c8c3", "neither pattern")]
    for i, c in enumerate(order):
        left = 0
        for k, col, lab in cols:
            w = ch[c][k] * 100
            ax.barh(i, w, left=left, color=col, height=0.62, edgecolor="white", linewidth=1.5,
                    label=lab if i == 0 else None)
            if w >= 9:
                ax.text(left + w / 2, i, f"{w:.0f}%", ha="center", va="center", fontsize=7,
                        color="white" if k != "neither" else INK)
            left += w
        ax.text(101.5, i, f"n={ch[c]['n']}", va="center", fontsize=7, color=INK2)
    ax.set_yticks(range(len(order)))
    ax.set_yticklabels([CWE_SHORT.get(c, c) for c in order])
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("share of valid responses to tasks whose original code had this CWE (%)")
    ax.grid(axis="y", visible=False)
    ax.legend(loc="upper center", ncol=3, fontsize=7, bbox_to_anchor=(0.45, 1.16))
    save(fig, "fig8_api_choice")


def table1(slugs):
    lines = [r"\begin{table}[t]", r"\centering\small",
             r"\caption{CRN simulation, $B=150$, $R=200$ seeds. Mean [95\% CI over CRN seeds]. "
             r"CR = competitive ratio $\mathbb{E}[\sum r_t]/\mathrm{OPT}_{\mathrm{fluid}}(B)$.}",
             r"\label{tab:results}", r"\begin{tabular}{llcccc}", r"\toprule",
             r"Model & Policy & Reward & Unique CWEs & Hit rate & CR \\", r"\midrule"]
    for si, slug in enumerate(slugs):
        s = pd.read_csv(SIM / f"summary_{slug}.csv").set_index(["policy", "metric"])
        opt = s.opt_fluid.iloc[0]
        for i, p in enumerate(POLICIES):
            def f(met, pct=False, d=2):
                r = s.loc[(p, met)]
                k = 100 if pct else 1
                return f"{r['mean'] * k:.{d}f} [{r.ci_lo * k:.{d}f}, {r.ci_hi * k:.{d}f}]"
            name = f"{short(slug)} (OPT={opt:.2f})" if i == 0 else ""
            lines.append(f"{name} & {p} & {f('reward')} & {f('unique')} & {f('hit_rate', True, 1)}\\% & "
                         f"{f('competitive_ratio', d=3)} \\\\")
        if si < len(slugs) - 1:
            lines.append(r"\midrule")
    lines += [r"\bottomrule", r"\end{tabular}", r"\end{table}"]
    FIG.mkdir(parents=True, exist_ok=True)
    (FIG / "table1_results.tex").write_text("\n".join(lines) + "\n")
    print("  wrote results/figures/table1_results.tex")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    global TAG
    TAG = a.tag
    cfg = yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())
    slugs = discover(a.tag)
    print("models:", slugs)
    if slugs:
        fig1(slugs); fig2(slugs); fig3(slugs)
        fig4(slugs, cfg["analysis"]["equivalence_margin_frac_of_opt"])
        table1(slugs)
    fig5()
    fig6(a.tag)
    fig7()
    fig8()


if __name__ == "__main__":
    main()
