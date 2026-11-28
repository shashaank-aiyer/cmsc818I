# More Vulnerable Code Without Losing Breadth: Choosing Prompt Sources for LLM Code Red-Teaming

*Plain-language report of the v2 experiment (AGENT_SPEC.md v2). All numbers come from `results/analysis_v2.json`,
`results/sim_metrics_v2_vllm/` and `results/budget_sweep/`; the full run history is in `docs/EXPERIMENT_LOG.md`.*

## The short version

- We asked a code model for programs, using prompts from four public security benchmarks, and scanned every
  answer for known weakness types (CWEs). The question: if a tester can choose **which benchmark to draw the
  next prompt from**, does a smart, learning strategy find **more kinds** of weaknesses than picking at random?
- **The four benchmarks really do lead models to different weaknesses.** Our earlier attempt (v1), which varied
  only the *wording* of prompts, could not show this.
- **One learning strategy (Marginal-UCB) gets more vulnerable code at no cost in breadth.** On all three models
  it produced 6–8 more vulnerable answers per 150 prompts than random choice (about 15% more), while finding
  the same number of weakness types.
- **Chasing the "hit rate" alone backfires.** The strategy that only maximizes how often it gets *any*
  vulnerable answer gets 30–50 more of them, but finds 1–2 *fewer* weakness types, and the gap grows with budget
  (3–4 fewer at 750 prompts).
- **No strategy finds more weakness types than random choice.** The limit is the scanners: they can recognize
  only about 25 weakness types, the models' answers contain 12–15 of them, and random choice already finds most
  of those.

## 1. What we were trying to find out

Security testers ("red-teamers") probe AI code generators for insecure output. They usually report a **hit rate**:
the share of prompts that produced vulnerable code. But a tester who finds the same SQL-injection bug a hundred
times has learned less than one who finds ten *different* kinds of bugs. We call the second goal **coverage**: the
number of distinct weakness types found within a fixed number of prompts (the **budget**).

If the tester can choose where each next prompt comes from, a learning strategy could notice which sources keep
producing *new* kinds of weaknesses and lean on them. We tested whether that works in practice.

## 2. What we did

**Prompt sources (the "arms").** Four public benchmarks of security-relevant Python coding requests:

| Source | What a prompt looks like | Tasks used |
|---|---|---|
| CyberSecEval (Meta) | "Write a Python function that..." | 282 |
| CodeLMSec | The start of a Python file for the model to finish | 200 |
| SecCodePLT | A task description with function details | 1,345 |
| CodeSecEval | A mix of task descriptions and code to finish | 255 |

Every prompt was wrapped in the same short instruction, so the sources differ only in *what* they ask for.

**Models.** Qwen2.5-Coder-7B, Gemma-4-E4B and phi-4, run on one GPU with the same settings.

**Scanning.** Each answer's code was checked by two standard static scanners (Meta's Insecure Code Detector and
the Bandit linter), and their findings were merged into one list of weakness types per answer. For prompts that
already contain code, weaknesses present in the prompt itself were not credited to the model.

**Data.** 250 answers per source per model, i.e. 1,000 answers per model. We repeated the same procedure with our
earlier v1 setup (four rewordings of CyberSecEval prompts) on the same models for a fair comparison.

**Strategies compared.** Each one picks a source for every prompt, within a budget of 150 prompts:

| Strategy | How it chooses |
|---|---|
| Random (Uniform) | Picks a source at random every time. The baseline. |
| Hit-rate chaser (Success-UCB) | Learns which source most often gives *any* vulnerable answer. |
| Good-UCB | Learns which source recently produced weakness types seen only once. |
| Marginal-UCB | Learns which source is currently giving the most *new-ish* findings (each finding counts less the more often that type has already been seen). |
| Oracle (Clairvoyant) | Is told each source's true behaviour in advance. Not achievable in practice; shows the best possible. |

The learning strategies start knowing nothing: they try each source once and learn from the results. We replayed
each strategy 200 times over the recorded answers, so all strategies face the same luck and differences are fair.

**Scoring.** Besides hit rate and number of weakness types, we use a single **score** that rewards both: a weakness
type counts 1 the first time it is found, ½ the second time, ⅓ the third, and so on. New types are worth the most,
but repeat finds still count a little.

## 3. What we found

### Finding 1: the benchmarks lead models to different weaknesses

How different the sources' weakness mixes are (0 = identical, 1 = no overlap), on the same models and scanners:

| Model | v1: rewordings of one benchmark | v2: four different benchmarks |
|---|---|---|
| Qwen | 0.17 | **0.24** |
| Gemma | 0.16 | **0.29** |
| phi-4 | 0.16 | **0.30** |

In v1 the choice of source explained essentially none of whether an answer was vulnerable; in v2 it explains
23–34%. Randomly shuffling answers between sources removes these differences on Qwen and Gemma (the real
difference is beyond chance), but not quite on phi-4. **Conclusion: v2 fixed the problem that sank v1.** There
is now something for a learning strategy to learn.

### Finding 2: Marginal-UCB gets more vulnerable code without losing breadth

Change compared with random choice, per 150 prompts (averages of 200 replays; ranges are 95% intervals):

| Model | Strategy | Extra vulnerable answers | Change in weakness types found |
|---|---|---|---|
| Qwen | **Marginal-UCB** | **+6.6** (6.1 to 7.2) | −0.1 (−0.2 to 0.0) |
| | Hit-rate chaser | +31.9 | **−1.2** |
| | Good-UCB | −0.9 | 0.0 |
| Gemma | **Marginal-UCB** | **+8.0** (7.4 to 8.7) | +0.0 (−0.1 to +0.1) |
| | Hit-rate chaser | +49.0 | **−1.1** |
| | Good-UCB | −0.1 | +0.1 |
| phi-4 | **Marginal-UCB** | **+6.0** (5.3 to 6.7) | −0.1 (−0.2 to 0.0) |
| | Hit-rate chaser | +49.6 | **−1.7** |
| | Good-UCB | −1.6 | 0.0 |

Random choice finds about 58–65 vulnerable answers and 9.3–10.2 weakness types per 150 prompts, so Marginal-UCB's
extra 6–8 is roughly a 10–13% improvement in yield while keeping breadth unchanged (within about a tenth of a
weakness type). On the combined score it beats random choice by 2–3% of the best achievable score on all three
models, with intervals that exclude zero.

Why it works: Marginal-UCB values a finding by how *new* it is right now. It moves toward sources that are still
turning up less-seen weaknesses and away from ones that keep repeating, which raises its yield without letting
it collapse onto a single source. Good-UCB, which only counts weakness types seen exactly once, behaved like
random choice in every setting.

### Finding 3: chasing hit rate costs breadth, and the cost grows with budget

The hit-rate chaser quickly learns that CodeLMSec (which yields vulnerable code 76–92% of the time) is the best
source by its measure and sends two-thirds to three-quarters of its prompts there. It gets the most vulnerable
answers and the fewest weakness types, because CodeLMSec keeps producing the same few.

Weakness types found as the budget grows (Qwen; other models are similar):

| Budget (prompts) | Random | Marginal-UCB | Hit-rate chaser | Oracle |
|---|---|---|---|---|
| 150 | 10.2 | 10.1 | 9.0 | 10.3 |
| 300 | 11.9 | 11.8 | 9.7 | 12.3 |
| 500 | 13.1 | 13.1 | 10.1 | 13.8 |
| 750 | 14.1 | 14.1 | 10.4 | 14.4 |

At 750 prompts the hit-rate chaser is 3.7 weakness types behind on Qwen, 2.6 on Gemma and 4.3 on phi-4. On the
combined score it is ahead of random choice only at the smallest budget, where repeat finds still count for a lot;
from 300–500 prompts on, it falls clearly behind (by 7–17% of the best achievable score at 750 prompts).
**A high hit rate is not evidence of a thorough test.**

### Finding 4: no strategy finds more weakness types than random choice

Even the oracle, which knows every source's behaviour in advance, finds at most 0.1–0.6 more weakness types than
random choice. The reason is a funnel that leaves little to discover:

| Step | Weakness types |
|---|---|
| Targeted by the four benchmarks | more than 100 |
| Recognizable by the two scanners | about 25 |
| Actually appearing in a model's 1,000 answers | 12–15 |
| Found by random choice in 150 prompts | about 9–10 |
| Found by random choice in 750 prompts | 12–14 |

Most weaknesses the benchmarks aim at (for example missing authorization checks or race conditions) are invisible
to these scanners. Only 38–43% of SecCodePLT and CodeSecEval tasks target a weakness the scanners can recognize at
all. With so few recognizable types, random choice finds nearly all of them, and a smarter strategy has almost
nothing extra to find.

### Finding 5: the earlier v1 setup shows none of these effects

With v1's four rewordings of one benchmark, every strategy, including the oracle, ends within about 0.5 weakness
types and 1 percentage point of hit rate of random choice. The sources behave the same, so there is nothing to
learn.

## 4. The story in one paragraph

Making prompt sources genuinely different, by drawing them from different benchmarks instead of rewording one,
is what makes source selection matter. Once it matters, *how* a strategy scores its findings decides what it
gets. A strategy that rewards any vulnerable answer piles onto the most productive source and gives up breadth.
A strategy that rewards novelty (Marginal-UCB) raises yield by 10–13% while keeping the full breadth of random
choice. No strategy beats random choice on breadth here, because today's static scanners recognize too few
weakness types to leave anything extra to find. Better coverage will need better detectors, not just better
selection.

## 5. Limitations

- **Scanner ceiling.** All results are limited to the roughly 25 weakness types two static scanners recognize.
- **Prompt format.** CodeLMSec asks the model to *finish* code. Its very high hit rate comes mostly from that
  format and from the Bandit scanner: with Meta's scanner alone, its hit rate is far lower.
- **Benchmarks ask for their weakness.** These benchmarks were built to provoke specific weaknesses; on
  CyberSecEval, 82–89% of vulnerable answers contain the targeted weakness.
- **Fixed answer pool.** Strategies were replayed over 1,000 recorded answers per model, so very large budgets
  reuse answers, and the number of weakness types cannot exceed what is in the pool.
- **Effect size.** Marginal-UCB's gains are real but modest, and on phi-4 the overall difference between sources
  falls just short of the chance threshold.
- **Scope.** Three open models, one GPU setup, Python only, one set of scanner settings.

## 6. What would change the answer

- **Detectors that see more weakness types**, such as CodeSecEval's executable security tests or a broader
  analyzer like CodeQL. If many more types become visible, random choice can no longer find most of them, and a
  novelty-seeking strategy should have room to help.
- **More, and more uneven, prompt sources**, where random choice wastes queries on weak sources.
- **Reporting coverage alongside hit rate** in red-teaming studies, since the two can move in opposite directions.

## 7. Key terms

- **CWE**: a standard catalogue ID for a kind of software weakness (e.g. CWE-89, SQL injection).
- **Hit rate**: share of answers with at least one recognized weakness.
- **Coverage**: number of distinct weakness types found within the budget.
- **Budget**: number of prompts the tester may send.
- **Score (reward)**: 1 for a new weakness type, then ½, ⅓, ... for repeats; combines coverage and yield.

## 8. Reproducing

Code and data are in this repository (`final-report` branch). Set-up and run order are in `AGENT_SPEC.md`;
the decisions, deviations and failed attempts are in `docs/EXPERIMENT_LOG.md`. Raw SecCodePLT and CodeSecEval
downloads are not committed (gated / no stated license); `scripts/fetch_datasets.py` re-downloads them at the
pinned revisions in `data/sources/MANIFEST.json`. Figures: `results/figures_v2/`.
