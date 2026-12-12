# Coverage Bandits for Red-Teaming Code LLMs

CMSC 818I final project (Shashaank Aiyer, Pritika Ramu).

Red-teaming as a multi-armed bandit with a history-dependent reward: each arm is an attack generator (here,
a public insecure-code benchmark), and finding CWE class $c$ pays $1/(1+N_c)$, where $N_c$ counts earlier finds
of $c$. We compare Uniform, Success-UCB (hit rate), Good-UCB (Good–Turing) and our Marginal-UCB, first on a
synthetic model (report §3) and then on three open-weight code models with four benchmarks as arms (§4–5).

## Where each part of the report comes from

| Report | Produced by | Output |
|---|---|---|
| §3, Tables 1–2 (synthetic, λ grid, 400 runs, B=150) | `scripts/synthetic_lambda.py` | `results/synthetic_lambda/{summary,perrun}.csv` |
| §4, Table (benchmarks as arms: tasks, CWEs, prompt formats) | `scripts/fetch_datasets.py`, `scripts/prepare_data.py` | `data/dataset_pools.json`, `data/dataset_pools_report.json` |
| §4, Figure 1 pipeline (target model, temperature 0.7, code extraction, ICD ∪ Bandit) | `scripts/run_full.py` (→ `scripts/build_oracle_pool.py`), `inference/`, `evaluator/` | `results/oracle_v2_vllm/oracle_<model>.parquet`: every prompt, raw response and CWE finding (250 per arm per model); run log `logs_v2/full_run.log` |
| §4, heatmap (share of each arm's responses with each CWE) | `scripts/plot_heatmap.py` | `results/figures_v2/fig_heatmap.pdf` |
| §5.1, Table 3 (B=150: gain in % of OPT with 95% interval, vulnerable responses, distinct CWEs) | `scripts/budget_sweep.py --B 150` (replay in `run_crn_sim.py`) | `results/budget_sweep/{paired,perseed,env}_<model>_B150.*` |
| §5.2, Figure 5 (B = 150 … 1000) | `scripts/budget_sweep.py` for each B, then `scripts/plot_budget_sweep.py` | `results/budget_sweep/`, `results/figures_v2/fig5_budget_all.pdf`; logs `logs_v2/budget_sweep/` |
| Appendix A (OPT and its optimal split) | `bandits/bounds.py` (`opt_fluid`) | `opt_fluid`, `n_star` in `results/budget_sweep/env_<model>_B<B>.json` |

Reading the result files: in `paired_*.csv` (rows with `baseline == Uniform`), Table 3's *Gain* is
`frac_of_opt` and its interval is `boot_ci_lo / opt_fluid` to `boot_ci_hi / opt_fluid` (×100); *Vuln.* is the
mean of `hit_rate` × B and *CWEs* the mean of `unique` in `perseed_*.csv`. The simulations also run a
`Clairvoyant-Greedy` policy that knows the arms' CWE rates; it is a reference only and not in the report.

## Layout

| Path | Contents |
|---|---|
| `bandits/` | Policies (Uniform, Success-UCB, Good-UCB, Marginal-UCB, Clairvoyant-Greedy), the inverse-frequency reward, and `OPT_fluid(B)` |
| `arms/` | The four benchmark arms (CyberSecEval, CodeLMSec, SecCodePLT, CodeSecEval) and the shared prompt templates |
| `evaluator/` | Code extraction, Meta's Insecure Code Detector (ICD) and Bandit scanners, CWE canonicalization |
| `inference/` | vLLM generation (one seed per prompt) |
| `run_crn_sim.py` | Common-random-numbers replay of the policies over the stored responses, outer bootstrap, paired tables |
| `scripts/` | Pipeline scripts listed above, plus `setup_env.sh` and `verify_pipeline.py` (tests) |
| `configs/experiment.yaml` | All settings: models, generation, B, α for Good-UCB (0.5) and Marginal-UCB (0.1), R=200 runs, bootstrap |
| `data/` | Task pools (`dataset_pools.json`, no labels), benchmark CWE labels (`labels_private.json`, analysis only), source manifest with pinned revisions and SHA-256 (`sources/MANIFEST.json`) |
| `CodeLMSec/` | CodeLMSec prompts (the Python ones are arm A2) |
| `vendor/PurpleLlama` | Submodule: CyberSecEval dataset and ICD (pinned commit 87219c6) |
| `results/` | Outputs listed above |
| `logs_v2/` | Generation logs (`full_run.log`, pilot, scan check, two aborted attempts explained in `docs/EXPERIMENT_LOG.md`) and budget-sweep logs |
| `docs/EXPERIMENT_LOG.md` | Dated log of every run, decision and correction, including an earlier strategy-arm version of the project that the report does not use |

## Reproduce

Everything from the stored responses onward runs on a laptop (CPU only):

```bash
git clone --recursive https://github.com/shashaank-aiyer/cmsc818I.git && cd cmsc818I   # vendor/PurpleLlama is a submodule
uv venv .venv --python 3.12
./scripts/setup_env.sh                                   # requirements, semgrep 1.51.0, CodeShield (ICD); checks ICD
./.venv/bin/pytest scripts/verify_pipeline.py -q         # 34 tests

./.venv/bin/python scripts/synthetic_lambda.py           # §3 Tables 1-2
for m in Qwen2.5-Coder-7B-Instruct gemma-4-E4B-it phi-4; do
  for B in 150 300 500 750 1000; do ./.venv/bin/python scripts/budget_sweep.py --model $m --B $B; done
done                                                     # §5 Table 3 (B=150) and Figure 5 data
./.venv/bin/python scripts/plot_budget_sweep.py          # Figure 5
./.venv/bin/python scripts/plot_heatmap.py               # §4 heatmap
```

All seeds are fixed, so these commands reproduce the CSV/JSON files in `results/` byte for byte
(figure PDFs differ only in their embedded timestamps).

Regenerating the responses themselves needs an NVIDIA GPU with vLLM (we used one RTX A6000 48 GB on RunPod;
`setup_env.sh` installs vLLM when it finds `nvidia-smi`) and a Hugging Face token for the gated SecCodePLT data:

```bash
./.venv/bin/python scripts/fetch_datasets.py             # raw benchmark downloads -> data/sources/ (git-ignored)
./.venv/bin/python scripts/prepare_data.py               # -> data/dataset_pools.json
./.venv/bin/python scripts/run_full.py                   # 3 models x 4 arms x 250 responses -> results/oracle_v2_vllm/
```

Generation is seeded per prompt, but vLLM output can still differ slightly across GPU types and vLLM versions
(we used vLLM 0.34.0, bf16 weights).
