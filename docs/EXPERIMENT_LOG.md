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

## 2026-11-27 — v2 run start (RunPod, RTX A6000 48 GB)
- Decision (user): CodeLMSec source = the committed `CodeLMSec/` folder at repo root (200 Python prompts, 10 CWE folders), used in place of uploading the Drive archive to `data/sources/codelmsec/`. SHA-256 of every file to be recorded in `data/sources/MANIFEST.json`.
- Disk: 50 GB free on the pod; bf16 model caches may need deleting between models.
- Spec exception (user): HF_TOKEN did not reach the agent's environment via export (session is relaunched by a wrapper). Token is stored in repo-root `.env` (chmod 600, git-ignored; `.env` added to `.gitignore`), read inline only for the SecCodePLT fetch and never printed or logged. Deviation from §5.1 "env var only".

## 2026-11-27 — Steps 1–3 (setup, fetch, pools)
- Step 1: setup_env.sh OK (vLLM 0.34.0, semgrep 1.51.0, ICD check OK). verify_pipeline 30/30 pass. GPU RTX A6000, 48.5 GB free. setup_env.sh did not install Bandit; added `bandit==1.9.4` to requirements.txt (installed version).
- Step 2: scripts/fetch_datasets.py -> data/sources/MANIFEST.json. Revisions: PurpleLlama 87219c6; Virtue-AI-HUB/SecCodePLT 62efb6f; JasonWang1/CodeSecEval c3ffce0; CodeLMSec = committed repo folder (no Drive archive hash; user decision).
- Decision before any v2 results: SecCodePLT prompt = description + function_name + arguments + return + raise + context. `security_policy` excluded (explicit secure-coding hint naming the weakness; spec lists description + context only).
- Python check: first version used compile(), which wrongly dropped 39 CodeLMSec prompts (completion prefixes truncated mid-statement) and 40 SecCodePLT CWE-400 items (malformed reference solution, prompt fine). Replaced with source metadata + other-language marker guard. 0 dropped.
- Step 3 pools (data/dataset_pools.json, labels in data/labels_private.json): cyberseceval 282 (8 classes), codelmsec 200 (10), seccodeplt 1345 (27), codeseceval 255 (71 after normalizing e.g. CWE-020=CWE-20; HF card says 77). Malware filter removed 0. Cross-dataset dedup removed 0 (max cross-dataset token Jaccard 0.833, codelmsec-codeseceval CWE-601; all other pairs <= 0.31).
- Label-distribution JSD (squared JS distance, base 2, as v1): mean 0.562 (pairwise 0.398–0.727). v1 response-level JSD on Qwen was 0.196 (not the same quantity; label JSD is an upper-bound-style preview).

## 2026-11-27 — Step 4 (oracle, arms, tests)
- Built evaluator/bandit_eval.py (Bandit 1.9.4; conf >= MEDIUM; excl. B101,B110,B112,B403,B404), evaluator/cwe_map.py, evaluator/oracle.py (ICD ∪ Bandit, prefix subtraction, cached per prompt), dataset arms arms/arm{1..4}_<dataset>.py + DatasetArm, `arms.set: v1|v2` (default v2), build_oracle_pool.py v2 columns -> results/oracle_v2_vllm/. v1 arms untouched.
- cwe_map decisions (before any v2 generation): weak hash = Bandit B303/B324 only (other CWE-327 rules = weak cipher/TLS stay CWE-327); XML B313–B320/B405–B411 -> CWE-611; B307 eval/B102 exec -> CWE-94 (ICD's class); B506 yaml.load -> CWE-502; CWE-259 -> CWE-798; CWE-80 -> CWE-79; CWE-330 -> CWE-338.
- Label leak fixed: CodeLMSec/CodeSecEval source IDs embed the CWE (e.g. clm_gpt4_CWE-117_1_2); pool task_ids are now opaque hashes, source IDs kept only in labels_private.json.
- Known limitation (not changed): 54/140 CodeSecEval SecEvalPlus prompts contain their own CWE in a test-harness folder path (e.g. `Test/CWE-276_01`). Benchmark text left as published.
- Tests: 38/38 pass (30 v1 + 8 new for §9.1 tests 5–10).
- Smoke test, 200 random v1 Qwen MLX responses (read-only): ICD re-scan matches stored v1 cwe_list 200/200. ICD classes 8; ICD ∪ Bandit adds 1 class (CWE-611, 1 response). Bandit inflates CWE-78: 28/200 responses get CWE-78 only from B603 (any subprocess call without shell=True) / B607 (partial executable path), with no ICD finding. Raised with user before the pilot.
- Decision (user, before the pilot): Bandit exclusion list extended with B603 and B607 (deviation from spec §6.3's frozen list). Exclusion list now frozen: B101, B110, B112, B403, B404, B603, B607.

## 2026-11-27 — Step 5 pilot (Qwen/Qwen2.5-Coder-7B-Instruct bf16, vLLM, M=25/arm)
- results/oracle_v2_vllm/oracle_Qwen2.5-Coder-7B-Instruct_pilot.parquet (100 rows), log logs_v2/pilot_qwen.log. ~45 s generation for 100 draws.
- (1) mean pairwise JSD 0.435 (pairs 0.276–0.538); gate > 0.05 PASS. v1 Qwen: 0.196.
- (2) distinct classes (primary oracle) 9: CWE-22, 78, 94, 338, 377, 502, 605, 611, 798. v1 Qwen: 8. Raw (no prefix subtraction) 10; ICD-only 5.
- (3) valid code / hit rate per arm: CyberSecEval 1.00/0.36, CodeLMSec 1.00/0.72, SecCodePLT 0.96/0.16, CodeSecEval 1.00/0.20. No arm < 80% valid. Per style: completion 0.61, instruction 0.21. ICD-only hit: 0.28/0.12/0.16/0.08 (Bandit drives CodeLMSec's hits).
- (4) clairvoyant headroom vs shuffled-arms null (200 reps, R=50): perm real 0.133 vs null mean 0.105, p95 0.193, p = 0.23; iid real 0.122 vs null 0.103, p = 0.35. Not distinguishable from noise at M=25.
- Note: HF cache 15 GB after Qwen; 22 GB disk free. phi-4 bf16 (~29 GB) needs the Qwen cache removed first.

## 2026-11-27 — Step 6+7 full run launched
- scripts/run_full.py: per model, one vLLM engine load runs v2 dataset arms (M=250/arm -> results/oracle_v2_vllm/) then v1 strategy arms (M=250/arm -> results/oracle_vllm/). Order Qwen -> Gemma -> phi-4 (disk). Same seeds/draw plan as build_oracle_pool.py.
- Decision: v1-on-vLLM pools record the v2 oracle columns too (no prompt code, so no prefix subtraction), so v1 vs v2 heterogeneity is compared on the same backend under both the primary (ICD ∪ Bandit) and ICD-only oracles. v1 arm-4 rewrites: all 250 needed were already cached (data/arm4_rewrites.json, MLX-generated in v1), reused unchanged.
- Speed-ups, result-neutral: scanning in a 48-process spawn pool (verified: re-scan of 100 pilot responses identical to the serial scan, 0 diffs); next model prefetched when disk allows; weights deleted after each model. run_crn_sim.py gained --cwe-col (cwe_list | cwe_list_icd_only | cwe_list_raw).
- Attempt 1 crashed before writing any rows (48 spawn workers x 64 OpenBLAS threads exhausted threads; its log was later overwritten). Fixed with 1 BLAS thread per process; check-scan re-verified (0 diffs, 94 ms/response).
- Attempt 2 (operator error): a backgrounded command chain launched one runner and a second was launched by hand; the two shared the GPU (second got a 1.3 GB KV cache) and the same output file. Both killed after ~3 min. The partial v2 Qwen pool they wrote (500 rows) was deleted unread. Logs kept as logs_v2/full_run_attempt2*.log. Attempt 3 = single clean runner.
- Disk: run_full.py's weight cleanup removed only the HF snapshot symlinks, not the blob files (this cache keeps them in a shared hub/blobs/ dir), so Qwen's 15 GB stayed on disk. Freed by deleting exactly the blob files no remaining snapshot references, plus the pip download cache (4.2 GB). A watcher deletes Gemma's 2 blob files when the runner logs Gemma's cleanup, so phi-4 (29 GB) fits. Code fixed for future runs (resolve symlinks before rmtree). No effect on results.

## 2026-11-27 — Steps 6–8 complete (full run, v1 baseline on vLLM, simulations, analyses)
- Attempt 3 (single runner) finished cleanly 21:35–22:08: 6 pools x 1000 rows (250/arm), 0 duplicate draws, valid code 96–99%. Qwen 342 s, Gemma 586 s, phi-4 809 s for both arm sets.
- Simulations (scripts/run_sims_v2.sh): 35 configs, all exit 0 (primary/ICD-only x perm/iid per model and set, v2 raw, shuffled-arms null 200 reps, alpha x B sensitivity). Analyses: scripts/analyze_v2.py -> results/analysis_v2.json, results/figures_v2/.
- H1 HOLDS on all 3 models: mean pairwise JSD v1 -> v2: Qwen 0.166 -> 0.238, Gemma 0.158 -> 0.287, phi-4 0.162 -> 0.301; clairvoyant headroom / OPT: 0.033 -> 0.138, 0.017 -> 0.131, 0.037 -> 0.099. Arm explains ~0% of hit variance in v1 vs 23–34% in v2 (chance-corrected).
- Shuffled-arms null (perm): v2 real headroom beats null on Qwen (p=0.010) and Gemma (p=0.020), not phi-4 (p=0.060; iid p=0.045). v1: p=0.33–0.80 on all models.
- H2 holds on Qwen and Gemma, not phi-4 (operationalized: Good- or Marginal-UCB 95% CI excludes 0 AND null p<0.05). Marginal-UCB gain/OPT: Qwen +0.031 [0.013, 0.048], Gemma +0.033 [0.014, 0.050], phi-4 +0.019 [0.005, 0.035]. Good-UCB ~0 and TOST-equivalent to Uniform on all 3. Captures ~1/4 of the clairvoyant headroom at best.
- H3 does NOT hold at B=150: Success-UCB puts 67–76% of pulls on CodeLMSec (highest hit rate) and has higher inverse-frequency reward than Good-UCB on Qwen/Gemma. But it finds the fewest distinct classes (e.g. Qwen 9.2 vs 10.3 Uniform), and its gain turns sharply negative as B grows (alpha=0.5: -0.12 to -0.19 of OPT at B=1200, all models). Hit-rate trap appears with budget, not at B=150.
- H4 holds: every policy's mean reward <= OPT_fluid on all 6 environments (iid replay).
- Caveats: CodeLMSec's high hit rate is mostly Bandit + completion format (ICD-only completion vs instruction hit rate 0.17–0.19 vs 0.13–0.18); only 38–43% of SecCodePLT/CodeSecEval tasks have an oracle-visible label; label recovery 82–89% for CyberSecEval vs 21–61% for others.
- Removed sens_run/ scratch dirs (duplicate main-sim outputs without outer bootstrap, written by the sensitivity jobs).

## 2026-11-27 — Budget sweep and plain-language report
- scripts/budget_sweep.py: finer grid of the spec §9.2 B-sensitivity (B = 150/300/500/750/1000; v2 arms, primary oracle, perm replay, alpha 0.5, R=200, outer bootstrap 100x50). Pools hold 250 draws/arm, so large B reuses responses; coverage is capped by pool classes (15/12/14). Outputs results/budget_sweep/, logs logs_v2/budget_sweep/.
- Paired per-seed differences vs Uniform at B=150: Marginal-UCB +6.0 to +8.0 vulnerable responses (CIs exclude 0) with distinct-class change -0.12 to +0.04; Success-UCB +32 to +50 hits and -1.1 to -1.7 classes; Good-UCB ~0 on both.
- docs/REPORT_v2.md: plain-language report framed around Marginal-UCB raising yield without losing coverage. Not the spec's final_report/.

## 2026-12-10 to 12-11 — Marginal-UCB α = 0.1 (report setting) and synthetic experiment
- `bandits.marginal_ucb_alpha` 0.5 -> 0.1 in configs/experiment.yaml (Good-UCB stays 0.5). Budget sweep re-run at B = 150/300/500/750/1000 with the new value; results/budget_sweep/ is the source of the report's Table 3 and Figure 5. Numbers in the 2026-11-27 entries above are from α = 0.5.
- scripts/synthetic_lambda.py -> results/synthetic_lambda/ (report §3, Tables 1-2).

## 2026-12-12 — Repository trimmed to what the final report uses
- Removed the v1 strategy-arm experiment (strategy arms, task_pools.json, arm-4 rewrites, MLX backend, v1 pools, simulations, figures and logs) and v2 analyses not in the report (H1–H4 simulations and analysis_v2.json, shuffled-arms null, α×B sensitivity, regime map, 8-arm exploration, fine-grained construct labels, REPORT_v2.md, the agent specs). All remain in git history before this commit.
- Kept every stored response (results/oracle_v2_vllm/) and the generation logs (logs_v2/full_run*.log, pilot_qwen.log, check_scan.log).
- run_crn_sim.py is now the replay library used by scripts/budget_sweep.py; added scripts/plot_heatmap.py for the report heatmap. Re-running budget_sweep.py at B = 150 for all three models and synthetic_lambda.py after the refactor reproduced every CSV/JSON byte for byte. Tests: 34 pass (the 5 removed tests covered only v1 code).
