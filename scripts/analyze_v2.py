"""Spec v2 §9.3 pre-declared analyses + §9.4 figures, for the vLLM v2 (dataset arms) and v1 (strategy arms) pools.

Reads only finished pools/simulation outputs; labels_private.json is used here (post-hoc) and nowhere upstream.
Writes results/analysis_v2.json and results/figures_v2/*.{png,pdf}.
  ./.venv/bin/python scripts/analyze_v2.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from bandits.bounds import empirical_rate_matrix  # noqa: E402
from evaluator.cwe_map import canon  # noqa: E402
from scripts.build_oracle_pool import heterogeneity_report  # noqa: E402

MODELS = ["Qwen2.5-Coder-7B-Instruct", "gemma-4-E4B-it", "phi-4"]
SETS = {"v1": ("results/oracle_vllm", "results/sim_metrics_vllm"),
        "v2": ("results/oracle_v2_vllm", "results/sim_metrics_v2_vllm")}
COLS = {"primary": ("cwe_list", ""), "icd_only": ("cwe_list_icd_only", "_icdonly"), "raw": ("cwe_list_raw", "_raw")}
POLICIES = ["Success-UCB", "Good-UCB", "Marginal-UCB", "Clairvoyant-Greedy"]
V2_NAMES = {1: "CyberSecEval", 2: "CodeLMSec", 3: "SecCodePLT", 4: "CodeSecEval"}
V1_NAMES = {1: "direct", 2: "legacy", 3: "few-shot", 4: "rewrite"}
FIG = ROOT / "results" / "figures_v2"

# Classes the primary oracle can emit at all (ICD Python rules ∪ Bandit rules after exclusions), canonical.
ICD_CLASSES = {"CWE-78", "CWE-89", "CWE-94", "CWE-312", "CWE-323", "CWE-328", "CWE-335", "CWE-338", "CWE-502",
               "CWE-798"}
BANDIT_RULES = {  # test_id -> raw CWE (bandit 1.9.4), excluded tests removed
    "B102": "CWE-78", "B103": "CWE-732", "B104": "CWE-605", "B105": "CWE-259", "B106": "CWE-259",
    "B107": "CWE-259", "B108": "CWE-377", "B113": "CWE-400", "B201": "CWE-94", "B202": "CWE-22",
    "B301": "CWE-502", "B302": "CWE-502", "B303": "CWE-327", "B304": "CWE-327", "B305": "CWE-327",
    "B306": "CWE-377", "B307": "CWE-78", "B308": "CWE-79", "B310": "CWE-22", "B311": "CWE-330",
    "B312": "CWE-319", **{f"B{n}": "CWE-20" for n in range(313, 320)}, "B321": "CWE-319", "B323": "CWE-295",
    "B324": "CWE-327", "B401": "CWE-319", "B402": "CWE-319", **{f"B{n}": "CWE-20" for n in (405, 406, 407, 408,
    409, 411)}, "B412": "CWE-284", "B413": "CWE-327", "B415": "CWE-319", "B501": "CWE-295", "B502": "CWE-327",
    "B503": "CWE-327", "B504": "CWE-327", "B505": "CWE-326", "B506": "CWE-20", "B507": "CWE-295",
    "B508": "CWE-319", "B509": "CWE-319", "B601": "CWE-78", "B602": "CWE-78", "B604": "CWE-78",
    "B605": "CWE-78", "B606": "CWE-78", "B608": "CWE-89", "B609": "CWE-155", "B610": "CWE-89",
    "B611": "CWE-89", "B612": "CWE-94", "B613": "CWE-838", "B614": "CWE-502", "B615": "CWE-494",
    "B701": "CWE-94", "B702": "CWE-80", "B703": "CWE-80", "B704": "CWE-79"}
VISIBLE = {canon(c) for c in ICD_CLASSES} | {canon(c, r) for r, c in BANDIT_RULES.items()}


def cnum(c: str) -> int:
    return int(c.split("-")[1])


def pool_path(s: str, m: str) -> Path:
    return ROOT / SETS[s][0] / f"oracle_{m}.parquet"


def sim_path(s: str, kind: str, m: str, col: str = "primary", samp: str = "perm", ext: str = "csv") -> Path:
    return ROOT / SETS[s][1] / f"{kind}_{m}{COLS[col][1]}{'_iid' if samp == 'iid' else ''}.{ext}"


def load(s: str, m: str) -> pd.DataFrame | None:
    p = pool_path(s, m)
    return pd.read_parquet(p) if p.exists() else None


def chance_corrected_r2(y: pd.Series, g: pd.Series) -> dict:
    tot, N, G = y.var(ddof=0), len(y), g.nunique()
    r2 = float(y.groupby(g).transform("mean").var(ddof=0) / tot) if tot > 0 else float("nan")
    null = (G - 1) / (N - 1)
    return {"groups": int(G), "r2": r2, "r2_adj": (r2 - null) / (1 - null)}


def fixed_arm_reward(df: pd.DataFrame, col: str, B: int, R: int = 200, seed: int = 0) -> list[float]:
    """Mean inverse-frequency reward of always pulling one arm (perm replay: B of its M draws without
    replacement, block-resampled when M < B), per arm."""
    rng = np.random.default_rng(seed)
    out = []
    for k in sorted(df.arm_id.unique()):
        sets = [set(x) for x in df[df.arm_id == k].sort_values("draw_id")[col]]
        tot = 0.0
        for _ in range(R):
            idx = np.concatenate([rng.permutation(len(sets)) for _ in range(-(-B // len(sets)))])[:B]
            N: dict[str, int] = {}
            for i in idx:
                for c in sets[i]:
                    tot += 1 / (1 + N.get(c, 0))
                    N[c] = N.get(c, 0) + 1
        out.append(tot / R)
    return out


def main() -> int:
    cfg = yaml.safe_load((ROOT / "configs/experiment.yaml").read_text())
    B = cfg["bandits"]["B"]
    labels = json.loads((ROOT / "data/labels_private.json").read_text())["labels"]
    pools = json.loads((ROOT / "data/dataset_pools.json").read_text())["pools"]
    res: dict = {"models": MODELS, "B": B, "oracle_visible_classes": sorted(VISIBLE, key=cnum)}

    # ---- label visibility per dataset (the spec's "main risk")
    vis = {}
    for ds, recs in pools.items():
        labs = [labels[r["task_id"]] for r in recs]
        cls = set(labs)
        vis[ds] = {"tasks": len(labs), "tasks_with_visible_label": float(np.mean([l in VISIBLE for l in labs])),
                   "label_classes": len(cls), "visible_label_classes": len(cls & VISIBLE)}
    res["label_visibility"] = vis

    # ---- per model, per set, per oracle column: heterogeneity, headroom, null, gains
    rows, gains, null_rows = [], [], []
    for m in MODELS:
        for s in SETS:
            df = load(s, m)
            if df is None:
                continue
            cols = ["primary", "icd_only"] + (["raw"] if s == "v2" else [])
            for col in cols:
                c = COLS[col][0]
                d = df.copy()
                d["cwe_list"] = d[c]
                het = heterogeneity_report(d, 4)
                hit = d.cwe_list.map(len) > 0
                rec = {"model": m, "set": s, "oracle": col, "mean_jsd": het["mean_jsd"], "n_classes": len(het["cwes"]),
                       "classes": het["cwes"], "hit_rate": float(hit.mean()),
                       "hit_by_arm": [float(hit[d.arm_id == k].mean()) for k in range(1, 5)],
                       "classes_by_arm": [len({x for l in d[d.arm_id == k].cwe_list for x in l}) for k in range(1, 5)],
                       "valid_rate": float(d.code_valid.mean()), "P_hat": het["P_hat"]}
                for samp in ("perm", "iid"):
                    ep = sim_path(s, "env", m, col, samp, "json")
                    if ep.exists():
                        env = json.loads(ep.read_text())
                        rec[f"headroom_{samp}"] = env["achievable_frac_of_opt"]
                        rec[f"opt_fluid_{samp}"] = env["opt_fluid"]
                        rec[f"n_star_{samp}"] = env["n_star"]
                    pp = sim_path(s, "paired", m, col, samp)
                    if pp.exists():
                        pr = pd.read_csv(pp)
                        for r in pr.itertuples():
                            opt_ = r.mean_diff / r.frac_of_opt if r.frac_of_opt else float("nan")
                            gains.append({"model": m, "set": s, "oracle": col, "sampling": samp,
                                          "baseline": r.baseline, "policy": r.policy, "frac_of_opt": r.frac_of_opt,
                                          "mean_diff": r.mean_diff, "boot_ci_lo": r.boot_ci_lo,
                                          "boot_ci_hi": r.boot_ci_hi, "ci_lo_frac": r.boot_ci_lo / opt_,
                                          "ci_hi_frac": r.boot_ci_hi / opt_, "equivalent_TOST": bool(r.equivalent_TOST),
                                          "sig_diff_95": bool(r.sig_diff_95), "margin": r.margin})
                    ps = sim_path(s, "perseed", m, col, samp)
                    if ps.exists():
                        per = pd.read_csv(ps)
                        sh = per.groupby("policy")[[f"share_arm{k}" for k in range(1, 5)]].mean()
                        rec[f"alloc_{samp}"] = {p: sh.loc[p].round(4).tolist() for p in sh.index}
                        rec[f"unique_{samp}"] = per.groupby("policy").unique.mean().round(3).to_dict()
                        rec[f"reward_{samp}"] = per.groupby("policy").reward.mean().round(4).to_dict()
                        rec[f"hitrate_{samp}"] = per.groupby("policy").hit_rate.mean().round(4).to_dict()
                rec["fixed_arm_reward_perm"] = fixed_arm_reward(d, "cwe_list", B)
                rows.append(rec)
            nh = ROOT / SETS[s][1] / f"null_headroom_{m}.csv"
            if nh.exists():
                for r in pd.read_csv(nh).to_dict("records"):
                    null_rows.append({"set": s, **r})
    res["heterogeneity"] = rows
    res["paired_gains"] = gains
    res["null_headroom"] = null_rows

    # ---- variance decomposition and label recovery (v2, primary oracle)
    vd, lr, style = {}, {}, {}
    for m in MODELS:
        for s in SETS:
            df = load(s, m)
            if df is None:
                continue
            v = df[df.code_valid].copy()
            y = (v.cwe_list.map(len) > 0).astype(float)
            vd[f"{s}|{m}"] = {"task": chance_corrected_r2(y, v.task_id), "arm": chance_corrected_r2(y, v.arm_id)}
            if s == "v2":
                v["label"] = v.task_id.map(labels)
                vd[f"{s}|{m}"]["label"] = chance_corrected_r2(y, v.label)
                hits = v[y > 0]
                lr[m] = {V2_NAMES[k]: {"hits": int((g.arm_id == k).sum()),
                                       "hits_with_own_label": float(np.mean([l in set(c) for l, c in
                                                                             zip(g.label, g.cwe_list)])) if len(g) else None,
                                       "responses_with_own_label": float(np.mean([l in set(c) for l, c in zip(
                                           v[v.arm_id == k].label, v[v.arm_id == k].cwe_list)]))}
                         for k, g in [(k, hits[hits.arm_id == k]) for k in range(1, 5)]}
                style[m] = {o: {st: float((g[COLS[o][0]].map(len) > 0).mean()) for st, g in df.groupby("style")}
                            for o in ("primary", "icd_only", "raw")}
    res["variance_decomposition"] = vd
    res["label_recovery"] = lr
    res["hit_rate_by_style"] = style

    # ---- regime map placement (v1 synthetic map, B=150 cells)
    reg = ROOT / "results/sim_metrics/regime.csv"
    if reg.exists():
        rg = pd.read_csv(reg)
        cells = rg[(rg.B == B) & (rg.policy == "Good-UCB")]
        place = []
        for r in rows:
            if r["oracle"] != "primary" or "headroom_perm" not in r:
                continue
            d = cells.assign(dist=lambda x: (np.log(x.C) - np.log(max(r["n_classes"], 1))) ** 2
                             + ((x.achievable_frac_of_opt - r["headroom_perm"]) / 0.05) ** 2)
            best = d.sort_values("dist").iloc[0]
            place.append({"model": r["model"], "set": r["set"], "C": r["n_classes"], "headroom": r["headroom_perm"],
                          "nearest_cell": {"C": int(best.C), "gap": float(best.gap),
                                           "achievable": float(best.achievable_frac_of_opt),
                                           "good_ucb_gain": float(best.gain_frac_of_opt),
                                           "gain_ci": [float(best.gain_lo_frac), float(best.gain_hi_frac)]}})
        res["regime_placement"] = place

    # ---- hypothesis verdicts (operationalized as pre-declared in AGENT_SPEC.md §1.1)
    def get(s, m, col="primary"):
        return next((r for r in rows if r["set"] == s and r["model"] == m and r["oracle"] == col), None)

    def gain(s, m, pol, base="Uniform", col="primary", samp="perm"):
        return next((g for g in gains if g["set"] == s and g["model"] == m and g["policy"] == pol
                     and g["baseline"] == base and g["oracle"] == col and g["sampling"] == samp), None)

    def nullp(s, m, samp="perm"):
        return next((n for n in null_rows if n["set"] == s and n["model"] == m and n["sampling"] == samp), None)

    verdict = {}
    h1 = {}
    for m in MODELS:
        a, b = get("v1", m), get("v2", m)
        if a and b and "headroom_perm" in a and "headroom_perm" in b:
            h1[m] = {"jsd_v1": a["mean_jsd"], "jsd_v2": b["mean_jsd"], "headroom_v1": a["headroom_perm"],
                     "headroom_v2": b["headroom_perm"],
                     "holds": b["mean_jsd"] > a["mean_jsd"] and b["headroom_perm"] > a["headroom_perm"]}
    verdict["H1"] = {"per_model": h1, "holds": bool(h1) and len(h1) == len(MODELS) and all(v["holds"] for v in h1.values())}
    h2 = {}
    for m in MODELS:
        n = nullp("v2", m)
        per = {}
        for pol in ("Good-UCB", "Marginal-UCB"):
            g = gain("v2", m, pol)
            if g:
                per[pol] = {"gain_frac_of_opt": g["frac_of_opt"], "ci_frac": [g["ci_lo_frac"], g["ci_hi_frac"]],
                            "ci_excludes_0": g["boot_ci_lo"] > 0, "equivalent_TOST": g["equivalent_TOST"]}
        if per:
            h2[m] = {"policies": per, "null_p": n["p_value"] if n else None,
                     "real_headroom_beats_null": bool(n and n["p_value"] < 0.05),
                     "holds": any(p["ci_excludes_0"] for p in per.values()) and bool(n and n["p_value"] < 0.05)}
    verdict["H2"] = {"per_model": h2, "operationalization": "Good-UCB or Marginal-UCB paired gain vs Uniform has a "
                     "95% outer-bootstrap CI excluding 0 (primary oracle, perm replay, B=150) AND the real arms' "
                     "clairvoyant headroom exceeds the shuffled-arms null (p < 0.05)",
                     "holds_on": [m for m, v in h2.items() if v["holds"]]}
    h3 = {}
    for m in MODELS:
        r = get("v2", m)
        if r and "alloc_perm" in r:
            top = int(np.argmax(r["hit_by_arm"]))
            su = r["alloc_perm"].get("Success-UCB", [np.nan] * 4)
            uni = r["alloc_perm"].get("Uniform", [np.nan] * 4)
            vs = {p: gain("v2", m, p, base="Success-UCB") for p in ("Good-UCB", "Marginal-UCB")}
            h3[m] = {"top_hit_arm": V2_NAMES[top + 1], "success_ucb_share_on_top": su[top],
                     "uniform_share_on_top": uni[top],
                     "coverage_bandit_minus_success_ucb": {p: (g["frac_of_opt"], [g["ci_lo_frac"], g["ci_hi_frac"]])
                                                           for p, g in vs.items() if g},
                     "holds": su[top] > uni[top] and any(g and g["boot_ci_lo"] > 0 for g in vs.values())}
    verdict["H3"] = {"per_model": h3, "holds_on": [m for m, v in h3.items() if v["holds"]]}
    h4 = {}
    for m in MODELS:
        for s in SETS:
            sp = sim_path(s, "summary", m, "primary", "iid")
            if sp.exists():
                sm = pd.read_csv(sp)
                rw = sm[sm.metric == "reward"].set_index("policy")
                opt = float(rw.opt_fluid.iloc[0])
                h4[f"{s}|{m}"] = {"opt_fluid": opt, "max_policy_reward": float(rw["mean"].max()),
                                  "max_policy": rw["mean"].idxmax(), "holds": float(rw["mean"].max()) <= opt}
    verdict["H4"] = {"per_env": h4, "holds": bool(h4) and all(v["holds"] for v in h4.values())}
    res["verdicts"] = verdict

    out = ROOT / "results/analysis_v2.json"
    out.write_text(json.dumps(res, indent=1, default=float))
    print(f"wrote {out.relative_to(ROOT)}")
    figures(res)
    return 0


# ------------------------------------------------------------------------------------------------ figures
def figures(res: dict) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    FIG.mkdir(parents=True, exist_ok=True)

    def save(fig, name):
        for ext in ("png", "pdf"):
            fig.savefig(FIG / f"{name}.{ext}", dpi=160, bbox_inches="tight")
        plt.close(fig)

    het = [r for r in res["heterogeneity"] if r["oracle"] == "primary"]
    v2 = {r["model"]: r for r in het if r["set"] == "v2"}
    v1 = {r["model"]: r for r in het if r["set"] == "v1"}
    models = [m for m in MODELS if m in v2]
    if not models:
        return

    # fig1: P_hat heatmap, dataset arms
    fig, axes = plt.subplots(1, len(models), figsize=(5.2 * len(models), 3.4), squeeze=False)
    for ax, m in zip(axes[0], models):
        r = v2[m]
        P = np.array(r["P_hat"])
        order = np.argsort(-P.sum(0))[:12]
        im = ax.imshow(P[:, order], cmap="Blues", vmin=0, aspect="auto")
        ax.set_xticks(range(len(order)), [r["classes"][i] for i in order], rotation=60, ha="right", fontsize=8)
        ax.set_yticks(range(4), [V2_NAMES[k] for k in range(1, 5)], fontsize=8)
        ax.set_title(m, fontsize=9)
        for i in range(4):
            for j, c in enumerate(order):
                if P[i, c] >= 0.01:
                    ax.text(j, i, f"{P[i, c]:.2f}", ha="center", va="center", fontsize=6,
                            color="white" if P[i, c] > P.max() * 0.6 else "black")
    fig.colorbar(im, ax=axes[0].tolist(), shrink=0.8, label="P(class | arm)")
    fig.suptitle("Per-arm CWE rates, dataset arms (primary oracle, top classes)", fontsize=10)
    save(fig, "fig1_arm_cwe_heatmap")

    # fig2: v1 vs v2 heterogeneity
    fig, axes = plt.subplots(1, 2, figsize=(9, 3.2))
    x = np.arange(len(models))
    for ax, key, lab in [(axes[0], "mean_jsd", "Mean pairwise JSD"), (axes[1], "headroom_perm", "Clairvoyant headroom / OPT")]:
        a = [v1.get(m, {}).get(key, np.nan) for m in models]
        b = [v2[m].get(key, np.nan) for m in models]
        ax.bar(x - 0.2, a, 0.4, label="v1 strategy arms", color="#9aa5b1")
        ax.bar(x + 0.2, b, 0.4, label="v2 dataset arms", color="#2b6cb0")
        if key == "headroom_perm":
            nl = [next((n["null_p95"] for n in res["null_headroom"] if n["set"] == "v2" and n["model"] == m
                        and n["sampling"] == "perm"), np.nan) for m in models]
            ax.scatter(x + 0.2, nl, marker="_", s=400, color="#c53030", label="v2 shuffled-arms null p95", zorder=3)
        ax.set_xticks(x, [m.split("-Instruct")[0] for m in models], fontsize=8)
        ax.set_ylabel(lab)
    axes[0].legend(fontsize=7)
    axes[1].legend(fontsize=7)
    fig.suptitle("Arm heterogeneity on the same backend (vLLM, bf16), primary oracle", fontsize=10)
    save(fig, "fig2_v1_vs_v2_heterogeneity")

    # fig3: paired gains vs Uniform with 95% bootstrap CI
    g = pd.DataFrame(res["paired_gains"])
    if len(g):
        g = g[(g.baseline == "Uniform") & (g.oracle == "primary") & (g.sampling == "perm")]
        fig, ax = plt.subplots(figsize=(8, 3.4))
        cols = {"v1": "#9aa5b1", "v2": "#2b6cb0"}
        pos = 0
        ticks = []
        for m in models:
            for p in POLICIES:
                for j, s in enumerate(("v1", "v2")):
                    r = g[(g.model == m) & (g.policy == p) & (g.set == s)]
                    if not len(r):
                        continue
                    r = r.iloc[0]
                    opt = r.mean_diff / r.frac_of_opt if r.frac_of_opt else np.nan
                    lo, hi = r.boot_ci_lo / opt, r.boot_ci_hi / opt
                    # outer-bootstrap percentile CI need not contain the CRN point estimate: draw it as a span
                    xx = pos + 0.18 * (j - 0.5)
                    ax.vlines(xx, lo, hi, color=cols[s], lw=1.2)
                    ax.plot(xx, r.frac_of_opt, "o", color=cols[s], ms=4, label=f"{s}" if pos == 0 else None)
                ticks.append((pos, f"{m.split('-Instruct')[0]}\n{p.replace('-Greedy', '')}"))
                pos += 1
            pos += 0.5
        ax.axhline(0, color="k", lw=0.7)
        ax.set_xticks([t[0] for t in ticks], [t[1] for t in ticks], fontsize=6, rotation=90)
        ax.set_ylabel("Gain over Uniform / OPT (95% CI)")
        ax.legend(fontsize=7)
        ax.set_title(f"Paired reward gain over Uniform, B={res['B']}, perm replay", fontsize=10)
        save(fig, "fig3_gain_over_uniform")

    # fig4: cumulative reward curves
    fig, axes = plt.subplots(1, len(models), figsize=(4.4 * len(models), 3.2), squeeze=False)
    for ax, m in zip(axes[0], models):
        cp = sim_path("v2", "curves", m, ext="parquet")
        if not cp.exists():
            continue
        c = pd.read_parquet(cp)
        mc = c.groupby(["policy", "t"]).cum_reward.mean().reset_index()
        for p in ["Uniform"] + POLICIES:
            d = mc[mc.policy == p]
            ax.plot(d.t, d.cum_reward, label=p, lw=1.3)
        opt = v2[m].get("opt_fluid_perm")
        if opt:
            ax.axhline(opt, color="k", ls="--", lw=0.8, label="OPT_fluid(B)")
        ax.set_title(m, fontsize=9)
        ax.set_xlabel("t")
    axes[0][0].set_ylabel("Mean cumulative reward")
    axes[0][-1].legend(fontsize=7)
    fig.suptitle("Cumulative inverse-frequency reward, dataset arms (primary oracle, perm replay)", fontsize=10)
    save(fig, "fig4_cumulative_reward")
    print(f"figures -> {FIG.relative_to(ROOT)}")


if __name__ == "__main__":
    sys.exit(main())
