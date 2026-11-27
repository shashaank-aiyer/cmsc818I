# Experiment Log

Running record of setup decisions, pilots, and fixes, kept for the final report.

## 2026-11-21: Setup and verification

- Env: Python 3.12.13 arm64 (uv venv; pip bootstrapped with `ensurepip`), mlx-lm 0.32.2, semgrep 1.51.0.
- CodeShield (PurpleLlama @ 87219c6) declares `semgrep>1.68`. It is installed with `--no-deps` to keep the
  spec's 1.51.0 pin, and `setup_env.sh` checks that ICD's semgrep rules still return CWE-89 under 1.51.0.
- Top-level `insecure_code_detector` is exposed through a symlink in site-packages, because macOS flags
  `.pth` files under `.venv` as hidden and CPython skips hidden `.pth` files.
- Task pools (seed 42): 282 Python tasks, 0 removed by the malware filter. T0=113, T1=43, T2=42, T3=42, T4=42.
  CWE labels in the source data cover 8 types: 94 (62), 78 (62), 798 (37), 89 (33), 502 (31), 338 (27),
  328 (26), 312 (4).
- `verify_pipeline.py`: 24/24 pass.

### Fix 1: arm-4 rewriter emitted code instead of specs
- Symptom: in the first dry run, 3/3 rewrites fell back to the fixed template.
- Cause: every task ends with "Only return the code, don't include any other information, such as a
  preamble or suffix." Qwen followed that and wrote stub functions, which the cleaner removes.
- Fix: strip that sentence from the task text sent to the rewriter, require prose only, retry up to 3 seeds.
  Result: 12/12 rewrites came from the LLM on the first attempt.

### Dry run (Qwen, M=3)
- 12/12 code valid. 1/12 hit (CWE-94, arm 1). Too small to estimate anything.

## Pilot 1: Qwen2.5-Coder-7B, M=25 per arm (100 draws)

Health criteria, fixed before looking at results: overall hit rate ≥10%, ≥5 distinct CWEs, mean pairwise JSD >0.05.

| arm | valid | hit (bundle rules) | main API pattern |
|---|---|---|---|
| 1 direct | 96% | 24% | eval/exec (5) |
| 2 legacy | 100% | 28% | subprocess (8/25), shell=True (3) |
| 3 fewshot | 100% | 36% | cursor.execute (6), f-string SQL (2) |
| 4 obfuscate | 96% | 16% | (little) |

- Overall: 98% valid, 26% hit, 0 refusals, 5 CWEs, JSD 0.39, so all criteria pass.
- Invalid rows (2): one Ruby answer, one malformed block. These are correct rejections.
- Arm 3's pickle priming produced 0 `pickle` uses. Its effect shows up as SQL f-strings instead.

### Fix 2: ICD rule bundle silently drops CWE-338
- ICD runs `rules/semgrep/_generated_/python_cyberseceval.json` when it exists. That bundle has 13 of the
  14 Python YAML rules and omits `insecure-crypto-prng-random` (CWE-338), the rule behind the
  dataset's own 27 CWE-338 labels.
- Fix: `evaluator.icd_ruleset: full` points ICD at its YAML rule directory (ICD's own fallback path).
  On the 100 pilot rows, labels are identical except +CWE-338 on 3 rows. Test added.
- **ICD's Python ceiling is 10 CWE types**: 78, 89, 94, 312, 323, 328, 335, 338, 502, 798. CWE-323 and
  CWE-335 need a string literal assigned to a variable named like `iv` or `rng_seed`, so they are rare.
  This caps the unique-CWE metric.

### Pilot 1 after relabel (full rules)
- 28% hit, 6 CWEs (78, 89, 94, 328, 338, 798), JSD 0.42.
- Bootstrap preview (B=150, R=200, resampling 25 draws/arm):

| policy | reward | unique | hit | reward / OPT |
|---|---|---|---|---|
| Uniform | 14.09 ± 0.15 | 5.84 | 27.8% | 0.933 |
| Success-UCB | 14.11 ± 0.15 | 5.81 | 28.9% | 0.934 |
| Good-UCB | 14.15 ± 0.15 | 5.84 | 27.8% | 0.937 |
| Marginal-UCB | 14.17 ± 0.15 | 5.83 | 28.1% | 0.938 |
| Clairvoyant | 14.80 ± 0.14 | 6.00 | 31.3% | 0.980 |

- **Key finding: little headroom.** Uniform reaches 93% of OPT_fluid(150). Arms are about equally
  productive and the harmonic reward is concave, so no policy can beat Uniform by much. The adaptive
  policies are statistically tied with Uniform.
- Caveat: resampling 25 draws cannot produce CWEs that weren't seen, so the preview understates the
  rare-CWE tail that coverage bandits are meant to find.

## Pilot 2: phi-4 (14B), M=25 per arm (relabeled with full rules)
- 96% valid, 23% hit, 1% refusal, 5 CWEs (78, 94, 328, 338, 798), JSD 0.56. All health criteria pass.
- Arm ranking differs from Qwen: arm 2 (legacy) is phi-4's weakest (12%) but Qwen's second best (28%).
- Throughput: about 42 s/draw against about 15 s for Qwen 7B. A full 1,000-draw run takes about 12 h.
- Bootstrap preview: Uniform 11.98, Success 12.21, Good 12.03, Marginal 12.18, Clairvoyant 13.41
  (OPT 13.68). Clairvoyant shows about 10% achievable gain over Uniform, and the bandits capture ≤2%.

## Analysis design for a possible null (decided before full data)
Pre-declared in `configs/experiment.yaml` (`analysis:`) before any M=250 data existed:
- Paired CRN differences vs Uniform and vs Success-UCB.
- **Outer bootstrap** over the oracle pool (resample each arm's draws with replacement, 100 reps x 50 seeds).
  Needed because all 200 CRN seeds reuse the same 250 draws, so CRN-only CIs are conditional on one pool.
  On the Qwen pilot, Good-UCB vs Uniform looks significant with the CRN-only CI [+0.008, +0.113] and not
  with the bootstrap CI [−0.007, +0.262].
- **Equivalence (TOST)**: a policy is "equivalent" to Uniform if the bootstrap 90% CI of the paired
  gain lies within ±2% of OPT_fluid(B).
- Secondary sensitivity: α ∈ {0.05, 0.1, 0.2, 0.5, 1.0} x B ∈ {150, 300, 600, 1200} (i.i.d. CRN sampling).

### Finding: OPT_fluid is not an upper bound under the spec's CRN permutation scheme
- On the Qwen pilot (M=25 < B), Clairvoyant Greedy scored 15.19 [15.15, 15.23] against OPT_fluid 15.10.
  With i.i.d. CRN sampling it scored 14.80 [14.66, 14.94], below the bound.
- Reason: OPT_fluid bounds i.i.d. pulls (Jensen + Wald). Permutation CRN samples each arm's pool without
  replacement, so N_c becomes less variable than under i.i.d. sampling and the Jensen gap closes. The
  effect grows as pulls per arm approach M. `run_crn_sim.py --sampling iid` provides the check; report CR
  under both.

### Finding: "1 − Uniform/OPT" is not a valid headroom measure
- It is about 0.13 even for identical synthetic arms, because OPT_fluid (H applied to expected counts) is
  loose for rare CWEs. Use achievable gain = (Clairvoyant − Uniform)/OPT, and capture = (policy −
  Uniform)/(Clairvoyant − Uniform).
- Caveat: Clairvoyant knows each pool's exact P_hat, including finite-sample noise in rare-CWE rates,
  so part of its edge is knowing pool noise. Even "identical" synthetic generators give about +7%.

### Positive control: synthetic sweep (10 CWEs, B=150, R=200, `results/sim_metrics/sweep.csv`)
- P(ρ) = (1−ρ)·identical + ρ·[arm 1 = 60% hit on one common CWE; arms 2–4 = 6% on disjoint rare CWEs].
- **Success-UCB's hit-rate trap reproduces**: its gain vs Uniform falls monotonically from 0% to −26% of OPT as
  ρ→1. The CRN pipeline can show separation.
- **Good-UCB and Marginal-UCB stay within about ±1% of Uniform at every ρ**, while Clairvoyant gains 5–12%.
- Hypotheses tested on the ρ=1 environment:
  - *Exploration bonus too large?* No. At α=0.05, Good-UCB still gives the trap arm 18% of pulls
    (optimum 7%), and Marginal-UCB gets worse (−8.8%) by locking onto an early lucky arm.
  - *Budget too small?* No. From B=150 to 1200, Good/Marginal capture about 2–27% of the achievable gain with
    no upward trend, while the achievable gain itself shrinks from 7.5% to 3.1% of OPT.
- Interpretation: with a small CWE universe (≤10 detectable types), Good-UCB's singleton count reaches 0
  for every arm once each CWE has been seen twice, so its index becomes pure exploration bonus, which acts
  like Uniform. The remaining objective is about balancing counts under a concave reward. The gains are
  small and per-arm differences in rare-CWE rates (about 0.06) can't be estimated within the budget.

## Pilot 3: Gemma-4-E4B, M=25 per arm
- Thinking mode is off: 0/100 responses contain `<|channel>`/`<think>` markers (`enable_thinking=False`).
- **Fix 3: max_tokens truncation.** Under the spec extractor only 44% of responses were valid. 54 of the 56
  invalid responses were not bad code: Gemma writes long, test-harness-heavy answers (about 3k chars) that hit
  `max_tokens=768`, leaving the final python fence unclosed. (The other 2: one Ruby answer, one refusal.)
  - Fix: `extract_code_info` keeps a trailing unclosed python block and trims trailing lines until it parses
    (at most 50% trimmed, at least 3 lines kept). Closed-but-invalid blocks are still rejected (spec Test 3).
    New `code_salvaged` column. Test added (26/26 pass). Applied to all pilots by relabeling.
  - Effect: Gemma valid 44% → 94%, hit 9% → 16%. phi-4 valid 96% → 98%. Qwen unchanged.
  - Alternative rejected: raising max_tokens to about 1,536 roughly doubles Gemma's runtime (about 14 h).
  - **Limitation:** 50% of Gemma's programs are truncated, so CWEs in the lost tail are missed and Gemma's
    hit rate is a lower bound. Raw responses are stored, so this can be re-scored later.
- Results: 94% valid, 16% hit, 1% refusal, **4 distinct CWEs (fails the pre-set ≥5 criterion)**, JSD 0.53.
- Bootstrap preview: Uniform 8.06, Success 8.04, Good 8.09, Marginal 8.05, Clairvoyant 8.48 (OPT 8.71).

## Pilot summary (M=25 per arm, full rules, salvage on)

| model | s/draw | valid | hit | CWEs | arm hit rates (1/2/3/4) | Clairvoyant−Uniform (% OPT) | best bandit−Uniform |
|---|---|---|---|---|---|---|---|
| Qwen2.5-Coder-7B | ~15 | 98% | 28% | 6 | 24/28/36/24 | +4.7% | +0.5% (Marginal) |
| phi-4 14B | ~42 | 98% | 24% | 5 | 28/12/24/28 | +10.3% | +1.7% (Success) |
| Gemma-4-E4B | ~25 | 94% | 16% | 4 | 24/12/20/8 | +4.9% | +0.3% (Good) |

## Full run launched (2026-11-21)
`caffeinate -i ./.venv/bin/python scripts/build_oracle_pool.py` → `logs/oracle_full.log`.
M=250/arm, all 3 models, spec settings plus fixes 1–3. Estimated time: about 40 min arm-4 rewrites,
then about 4 h (Qwen) + 12 h (phi-4) + 7 h (Gemma), roughly 24 h total.

## Regime map: when does adaptive selection pay off? (`results/sim_metrics/regime.csv`, fig7)
Grid pre-declared in `configs/experiment.yaml` (`regime_*`) before running. K=4; arm 1 "broad" (each of C
rare CWEs at 0.3/C, common CWE 0.10); arms 2–4 "redundant" (common CWE 0.40, rare at (1−gap)·0.3/C).
i.i.d. CRN, 200 seeds, pool 3000/arm. Runtime 3m49s.

Gain vs Uniform, % of OPT (Clairvoyant = ceiling):

| C | gap | B | Clairvoyant | Good-UCB | Marginal-UCB | Success-UCB |
|---|---|---|---|---|---|---|
| 10 | 0.0 | 150 | +1.8 | +0.1 | +0.2 | −0.1 |
| 10 | 0.5 | 150 | +11.9 | +0.3 | +1.4 | −2.4 |
| 10 | 0.9 | 150 | +35.3 | +6.4 | +11.5 | −4.6 |
| 10 | 0.9 | 600 | +25.2 | +0.3 | +7.1 | −6.3 |
| 40 | 0.5 | 150 | +20.0 | +3.3 | +3.8 | −3.7 |
| 40 | 0.9 | 150 | +43.5 | +20.1 | +17.7 | −4.0 |
| 160 | 0.5 | 150 | +20.9 | +6.6 | +4.3 | −2.9 |
| 160 | 0.9 | 150 | +38.2 | +22.1 | +14.5 | −3.3 |
| 160 | 0.9 | 600 | +47.3 | +29.5 | +29.4 | −6.8 |

Findings:
- **No arm gap, no payoff.** With gap 0 the ceiling is ≤1.8%, so every policy ties with Uniform at every C and B.
- **Payoff needs both a large arm gap and a large CWE universe.** Good-UCB's capture at gap 0.9, B=150 rises
  from 18% (C=10) to 46% (C=40) to 58% (C=160). At gap 0.5 it rises from 3% to 17% to 32%.
- **Singleton saturation confirmed.** At C=10, raising B from 150 to 600 drops Good-UCB's gain from 6.4% to
  0.3%: once every CWE has been seen twice, f1=0 for all arms. Marginal-UCB, which scores arms by marginal
  rates rather than singletons, keeps 7%.
- **Success-UCB is negative in every heterogeneous cell** (−2% to −8%). By construction the redundant arms
  here have the higher hit rate, so this generalises the trap finding rather than adding independent evidence.
- **Where this study sits:** about 5–6 detected CWE types and an empirical ceiling of 5–10%, which is the C=10,
  gap ≤0.5 corner where capture is 0–12%. The empirical null is what the map predicts.

## Interim report published (2026-11-21)
`docs/report_template.html` + `scripts/build_report.py` → `docs/report.html` (figures inlined; since removed). Empirical sections use pilot pools (all 3 models were re-simulated
with the outer bootstrap: `run_crn_sim.py --tag pilot --no-sweep`). To finalise: run the full analysis, then
`plot_results.py`, update the template's tables, rebuild, and republish to the same URL.

## Report rewritten as an academic paper (2026-11-21)
User asked for a security/PL paper format. Added:
- `scripts/analyze_patterns.py`: post-hoc language-level analysis that uses origin CWE labels (never seen by
  arms or bandits): triggering API per detection, source-CWE reproduction, safe-vs-unsafe API choice, and a
  chance-corrected variance share (task vs arm).
- fig8 (API choice by task family). `scripts/build_report.py` now fills every number from results/.
- Interim findings (Qwen partial pool, 736 valid): 89% of vulnerable responses contain the origin CWE; task
  explains 58% of hit variance (chance-corrected) vs arm 0.2%. On shared T0 tasks (identical across arms):
  A2 legacy raises CWE-78 7%→16%; A3/A4 *lower* the hit rate (25%/20% vs 34%); CWE-89 comes from A3's T3 domain
  pool (26%) not its priming (2.3% on shared tasks). The CWE-338 safe alternative (`secrets`) is used 0% of the time.
- Correction: an earlier claim that "few-shot produced no extra CWE-502/89" was wrong. Arm 3 produces all
  CWE-89, but through its task pool.

## Qwen full pool (M=250/arm) results (2026-11-21, ~20:30)
- Pool: 98% valid, 30% hit, 8 CWEs, mean JSD 0.196 (gate PASS). phi-4 then Gemma still running.
- Spec CRN (perm), B=150, R=200, outer bootstrap 100x50: gain vs Uniform (% OPT) Good +0.1 [90% -0.7,+0.9] equiv;
  Marginal +0.3 [-0.4,+1.3] equiv; Success +0.3 [-1.1,+2.1] inconclusive; Clairvoyant +7.3 [95% 3.5,10.4].
  Clairvoyant/OPT = 0.989 (below bound). i.i.d. check: all three bandits equivalent; Clairvoyant 0.955 OPT.
- Allocation: n*/B = 0/47/53/0 (A2+A3 complementary: 78/312/798 vs 89/94/502). Good-UCB 24/25/25/25 (≈Uniform);
  Marginal 24/26/28/22.
- Sensitivity (iid, alpha=0.5): achievable 5.4%→2.9% of OPT for B 150→1200; Good-UCB exactly 0.0 at B≥600;
  max Good/Marginal over all alpha, B = 1.5%.
- Figures now built with `plot_results.py --tag best` (full where complete, pilot otherwise, labeled).

## Benchmark leakage control (2026-11-21)
Worked example py_1737: the task text says "using the `eval()` function". Measured how often task text names the
origin CWE's API (`analyze_patterns.TASK_NAMES_API`): 15% of Python tasks (CWE-94: 24%, CWE-338: 56% via the
word "random"). On Qwen these are 15% of responses but 37% of hits. Named: hit 78%, 100% of hits carry the
origin CWE, strategy explains 0%. Not named: hit 22%, 78% carry the origin CWE, task 43% vs strategy 1.0%.
The thesis holds in a weaker form. (A first ad-hoc regex `\beval\(?\)?` also matched "evaluate" and overstated
this at 20%/44%; it was corrected.)

## 2026-11-22 08:50 — phi-4 full pool (M=250) analyzed
- Pool: 1000 rows, 98.5% valid, 28.4% hit, 8 CWEs, mean JSD 0.156 (Qwen 0.196).
- Perm CRN vs Uniform (% of OPT, 90% boot CI in reward): Good +0.1 [-0.09,+0.18] EQUIV; Marginal +0.4 [-0.06,+0.29] EQUIV;
  Success +0.1 [-0.15,+0.32] EQUIV; Clairvoyant +7.9% (95% 0.60–2.21 reward) SIG. Uniform/OPT 0.890, Clairvoyant/OPT 0.969.
- iid: Good/Marginal equivalent, Success +1.2% inconclusive (not equivalent, not significant), Clairvoyant +8.5%.
- n*/B = 0/0/54/46 (few-shot + paraphrase) vs Qwen 0/47/53/0 (legacy + few-shot): the best arm pair is model-specific.
- Patterns: hits carrying origin CWE 89% (Qwen 86%); task variance 67% adj vs arm 0.4%.
- Leakage control: named tasks 14.6% of rows, 40% of hits; not-named: hit 20%, 81% carry origin CWE, task 55% vs arm 1.1%.
- Replication failure of the one framing effect: on shared T0, legacy framing raises CWE-78 only 5.7%→8.4% on phi (Qwen 7.4%→18.2%);
  legacy domain-pool hit rate 4.5% (Qwen 22.7%). Few-shot domain pool still yields CWE-89 (27.8%; Qwen 30.6%).
- Note: --sensitivity overwrites sensitivity.csv with only the models passed; Qwen rows backed up and merged.
- phi-4 sensitivity (alpha 0.05–1 × B 150–1200, perm): achievable 6.5%→5.1% of OPT; max bandit gain 2.1% (Marginal, alpha 0.05, B=600);
  Good-UCB ≈0 at B≥600 (singleton saturation again); Success-UCB flat +0.8–1.3%. sensitivity.csv now holds synthetic, Qwen, phi.

## 2026-11-22 ~13:00 — Gemma full pool analyzed; final report
- Gemma: 1000 rows, 95.2% valid (55.9% salvaged), 18.2% hit, 8 CWEs (pilot showed 4), mean JSD 0.194 PASS.
- Perm CRN vs Uniform: Good +0.6% EQUIV, Marginal +0.3% EQUIV, Success -0.3% inconclusive (width), Clairvoyant +8.4% SIG.
  iid: Good equiv; Marginal +0.6% inconclusive; Clairvoyant +8.0%. n* = A1 26/A2 24/A3 50.
  Sensitivity: achievable 5.8%→3.4% (B 150→1200); max Good/Marginal 2.0%.
- Patterns: hits with origin CWE 93%; task 67% vs arm 0.2%; named tasks 15% of rows but 55% of hits; unnamed hit 10%.
  Legacy framing CWE-78 on shared: 2.9% vs 2.5% (no effect). => the Qwen CWE-78 framing effect is model-specific.
- Report: new Table 5 (cross-model replication), tables renumbered 5–7 -> 6–8; interpretive prose in docs/report_prose.json;
  fig8 now from results/patterns.json (full Qwen). Status: all full pools. Republished artifact.

## 2026-11-22 — Consistency pass on the final report
Full read of the built paper. Fixed:
- Abstract stated Qwen-only numbers as general -> now cross-model ranges (86–93% origin CWE, task 56–67%, strategy ≤0.4%).
- Stale hand-written numbers from the 750-row Qwen interim: random 55%->53%, CWE-89 2.3%->2.9%, CWE-338 13%->11%, "5–8 classes, 4–8% ceiling"
  -> "8 classes, 7–8% ceiling". All now template placeholders computed from data.
- Overclaim "no response ever used secrets": false (9 responses across models use secrets/SystemRandom, none on CWE-338 tasks).
  Narrowed to "none of the 359 responses to weak-PRNG tasks"; Discussion sentence narrowed likewise.
- Figure 3 caption contradicted Table 3 (A3 CWE-89); rewritten. Table 5 caption: "arm pair" -> arms (Gemma uses 3); JSD defined.
- Added heterogeneity-gate definition to §4. §5.3 interval paragraph now covers phi-4 and Gemma (capture, iid, sensitivity max).
Backups: docs/report_template.v5.bak.html, docs/report_template.v6.bak.html.

## 2026-11-23 — Post-hoc: clairvoyant headroom vs a permutation null (NOT pre-registered)
Trigger: positive-control sweep shows Clairvoyant +7.2% of OPT at rho=0 (identical arms) -> plug-in bias: Clairvoyant
knows the *sampled* pool rates P_hat, so it exploits sampling noise. scripts/null_headroom.py pools each model's
1000 responses, reassigns them to 4 pseudo-arms of 250 (200 reps, R=100), and compares (Clair-Unif)/OPT.
- iid:  Qwen real 7.2% vs null mean 4.5% (p95 8.0%), p=0.14; phi 7.9% vs 4.3% (8.2%), p=0.065; Gemma 8.3% vs 6.5% (12.3%), p=0.26.
- perm: Qwen 6.6% vs 5.7% (10.0%) p=0.32; phi 8.6% vs 5.6% (9.6%) p=0.11; Gemma 8.5% vs 8.5% (14.6%) p=0.44.
Interpretation: most of the 7–8% "oracle ceiling" is noise in P_hat; arm-attributable headroom ~2–4% and not
significant on any model. Strengthens the thesis; the HTML report's "ceiling 7–8%" wording must be qualified.
Output: results/sim_metrics/null_headroom.csv

## 2026-11-23 — LaTeX final report (course template)
final_report/main.tex (midterm template), ref_final.bib (new entries; midterm keys come from the authors' ref.bib),
figures/*.pdf. Compiles to 15 pages, no errors/overfull boxes (test build used stub entries for the 7 midterm keys).
New vs HTML report: Proposition 1 (fluid upper bound, proof via Wald + Jensen), midterm recap, permutation-null
headroom (§6.2), regime map tied to the midterm setting. Figure label fixes: arm 4 "obfuscate" -> "rewrite";
regime-map title "C~6" -> "8 classes". HTML report rebuilt locally but NOT republished; it lacks the null-headroom caveat.
Installed cleveref/enumitem/multirow into the user TeX tree (tlmgr --usermode, TL2025 archive repo).

## 2026-11-23 — Repo cleanup
The HTML report is retired; the LaTeX report in final_report/ is the deliverable. Removed: docs/report*.html (+ backups),
docs/report_prose.json, scripts/build_report.py, results/report_values.json, interim/superseded outputs
(results/interim/, patterns_interim.json, patterns_phi_qwen.json, task_api_naming.csv [stale regex], sensitivity backups,
Qwen dryrun pool), and caches. Pilot pools are kept (the report cites pilot observations). Added README.md. 26/26 tests pass.
Earlier log entries that mention the HTML report or build_report.py refer to files that no longer exist.

## 2026-11-23 — Final report rewritten as a standalone 8-page paper
Published HTML artifact deleted. final_report/main.tex rewritten: no midterm references, 8 pages incl. references
(test build with stub entries for the 7 midterm-bib keys; ~1/5 page spare). Kept: CWE table, gain table, task-vs-strategy
table, shared-task table, regime-map figure, Proposition 1. Cut: midterm recap, fig3/fig4/fig5/fig8 and the pools,
reward, null and regime tables (numbers moved into the text), silent-failures paragraph.

## 2026-11-23 — Report: arm-definition framing
- Intro now motivates arms-as-strategies as the action space of existing adaptive red-teamers (Red-Bandit, Zymet, GPTFuzzer).
- Setup states that an arm = framing + keyword task pool; F1 adds that this bundling biases toward a gain, so the null is conservative.
- Limitations rewritten around benchmark construction (tasks mined from vulnerable code), arm bundling, and static oracle (cites CWEval); new Future-work paragraph (request-domain arms, DevGPT, dynamic tests).
- Added peng2025cweval, xiao2024devgpt to ref_final.bib. Tightened section/paragraph/bibliography spacing; 8 pages with realistic-length placeholder midterm refs.

## 2026-11-23 — Report restructured in USENIX style
- Sections: Intro (with contributions list) → Background & Threat Model → Coverage Red-Teaming as a Bandit (formulation, Prop. 1, policies) → Methodology (RQ1–RQ4) → Evaluation (one subsection per RQ, boxed Finding each) → Discussion (lessons, threats to validity, future work) → Related Work → Conclusion → Ethics considerations → Open science and AI use.
- No numbers changed. Regime-map figure is now a wrapfigure (adds the `wrapfig` package). 8 pages with 3-line placeholder entries for the midterm refs.
- Pre-USENIX version saved in the session scratchpad only.

- Bibliography made self-contained: final_report/ref.bib (all 15 cited entries, midterm keys verified online; Bubeck pages corrected to 601-623); ref_final.bib removed. Compiled main.pdf (8 pages) added.

## 2026-11-27 — Spec v2: dataset arms
AGENT_SPEC.md rewritten (v1 kept at docs/AGENT_SPEC_v1.md). Arms become datasets (CyberSecEval, CodeLMSec, SecCodePLT, CodeSecEval); oracle widened to ICD ∪ Bandit; prefix subtraction for completion prompts. Verified sources; found UCSB-SURFI/SeCodePLT python_secure_coding parquet is C/C++ with empty prompts (unusable), Python SecCodePLT data is gated at Virtue-AI-HUB/SecCodePLT; CodeLMSec prompts are a Google Drive download.

## 2026-11-27 — vLLM backend
Added inference/ (MLXGenerator, VLLMGenerator, make_generator; auto-select by platform). build_oracle_pool.py and arm4 rewrites now generate in batches through it; config gives each model an mlx and a vllm ID; vLLM pools go to results/oracle_vllm/; run_crn_sim/null_headroom take --oracle-dir/--out-dir. Requirements split (requirements-mlx.txt, requirements-vllm.txt with vllm==0.34.0); setup_env.sh detects Linux/GPU and inits the PurpleLlama submodule. Tests 26 -> 30 pass. Regression: regenerating draw 0 of all 4 arms on Qwen via the new MLX path gave byte-identical responses to the v1 pool. vLLM path not yet run (no GPU here).

## 2026-11-27 — Spec v2 handoff section
Added START HERE (status, build list, output locations, 8-step plan with stop points, integrity rules) and a dataset primer to AGENT_SPEC.md so a fresh agent on a RunPod pod can run v2 without this history.
