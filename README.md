# Coverage Bandits for Red-Teaming Code LLMs

CMSC 818I final project (Shashaank Aiyer, Pritika Ramu).

We test whether adaptive strategy selection (Good-UCB and an overlap-aware Marginal-UCB) discovers more
distinct CWE classes than uniform selection. The setup uses 282 CyberSecEval Python tasks, four prompting
strategies, and three local 4-bit models, with Meta's Insecure Code Detector (ICD) as the oracle.

## Layout

| Path | Contents |
|---|---|
| `configs/experiment.yaml` | All experiment and pre-declared analysis settings |
| `arms/` | The four attack strategies. `arm4_obfuscate.py` is the specification-rewriting arm (A4). |
| `bandits/` | Policies (Uniform, Success-UCB, Good-UCB, Marginal-UCB, Clairvoyant greedy) and the fluid upper bound `OPT(B)` |
| `evaluator/` | Code extraction and truncation salvage, plus the ICD wrapper |
| `data/` | Task pools (shared T0 + domain T1–T4) and cached A4 rewrites |
| `inference/` | Generation backends: MLX (Apple Silicon) and vLLM (CUDA), same interface |
| `scripts/` | Pipeline: `setup_env.sh`, `prepare_data.py`, `build_oracle_pool.py`, `analyze_patterns.py`, `null_headroom.py`, `verify_pipeline.py` (tests), and pilot helpers |
| `run_crn_sim.py` | Offline CRN replay of policies, plus the outer bootstrap, sensitivity sweep, positive control and regime map |
| `plot_results.py` | Figures, written to `results/figures/` |
| `results/oracle/` | Cached generations with ICD findings: full pools (250 per arm per model) and pilot pools (25 per arm) |
| `results/sim_metrics/` | Simulation outputs per model (`_iid` = i.i.d. replay), plus `sweep.csv`, `regime.csv`, `sensitivity.csv`, `null_headroom.csv` |
| `results/patterns.json` | Task-vs-strategy, API-choice and leakage analyses |
| `docs/EXPERIMENT_LOG.md` | Dated log of every run, decision and correction |
| `AGENT_SPEC.md` | Original experiment specification |
| `logs/` | Run logs |
| `vendor/PurpleLlama` | CyberSecEval dataset and ICD (pinned commit 87219c6) |

## Reproduce

```bash
git clone --recursive https://github.com/shashaank-aiyer/cmsc818I.git && cd cmsc818I   # vendor/PurpleLlama is a submodule
uv venv .venv --python 3.12                              # Apple Silicon (arm64) required
./scripts/setup_env.sh                                   # installs requirements, semgrep 1.51.0, CodeShield; checks ICD
./.venv/bin/pytest scripts/verify_pipeline.py -q         # 26 tests
./.venv/bin/python scripts/build_oracle_pool.py          # ~20 h on an M4: 3 models x 4 arms x 250 draws
./.venv/bin/python run_crn_sim.py                        # perm replay, bootstrap, positive control
./.venv/bin/python run_crn_sim.py --sampling iid --no-sweep
./.venv/bin/python run_crn_sim.py --sensitivity --no-sweep
./.venv/bin/python run_crn_sim.py --regime
./.venv/bin/python scripts/null_headroom.py --reps 200 --R 100
./.venv/bin/python scripts/analyze_patterns.py --files results/oracle/oracle_Qwen2.5-Coder-7B-Instruct-4bit.parquet \
    results/oracle/oracle_phi-4-4bit.parquet results/oracle/oracle_gemma-4-E4B-it-4bit.parquet --out results/patterns.json
./.venv/bin/python plot_results.py --tag best
```

### On a CUDA GPU (e.g. a RunPod pod) with vLLM

`./scripts/setup_env.sh` detects Linux and installs `requirements-vllm.txt` (override with `BACKEND=mlx|vllm`).
Generation then uses bf16 Hugging Face models and writes to `results/oracle_vllm/`:

```bash
./.venv/bin/python scripts/build_oracle_pool.py --backend vllm            # all models; --models phi-4 for one
./.venv/bin/python run_crn_sim.py --oracle-dir results/oracle_vllm --out-dir results/sim_metrics_vllm
./.venv/bin/python scripts/null_headroom.py --oracle-dir results/oracle_vllm --out results/sim_metrics_vllm/null_headroom.csv
```

MLX and vLLM outputs differ (4-bit vs bf16 weights, different samplers), so never mix their pools.

Note: `--sensitivity` rewrites `sensitivity.csv` with only the models passed via `--models`. Run it on all
models at once, or merge the outputs.
