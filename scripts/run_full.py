"""Full generation run (the response pools the report's results replay), tuned for one CUDA pod.

Per model: the four benchmark arms, M=250 draws/arm -> results/oracle_v2_vllm/oracle_<model>.parquet
(same draw plan, seeds and scan as scripts/build_oracle_pool.py). Log of the run used in the report:
logs_v2/full_run.log.
Speed-ups (none changes a result): code scanning in a spawn process pool; the next model is prefetched
while the current one runs when disk allows; a model's weights are deleted from the HF cache when done.

  ./.venv/bin/python scripts/run_full.py                  # all models
  ./.venv/bin/python scripts/run_full.py --check-scan     # parallel scan == stored pilot findings
"""
from __future__ import annotations

import os

# One BLAS/OpenMP thread per process, set before numpy/scipy load. Without this, each of the N spawn scan
# workers starts a 64-thread OpenBLAS pool and the pod runs out of threads (first full-run attempt crashed
# with "pthread_create failed"). Scanning is subprocess/regex-bound, and vLLM limits its own CPU threads.
for _v in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_v, "1")

import argparse
import multiprocessing as mp
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pandas as pd
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from arms import build_dataset_arms  # noqa: E402
from evaluator import set_ruleset  # noqa: E402
from evaluator.oracle import scan_many  # noqa: E402
from inference import make_generator, model_id  # noqa: E402
from scripts.build_oracle_pool import run_model, select_models  # noqa: E402

ORDER = ["qwen2.5-coder-7b", "gemma-4-e4b", "phi-4"]   # phi-4 (29 GB) last: needs the disk to itself


class KeepOpen:
    """Hands run_model an already-loaded generator without letting it close the engine."""

    def __init__(self, gen):
        self.gen = gen

    def __enter__(self):
        return self.gen

    def __exit__(self, *exc):
        return False


def hf_cache_dir(repo: str) -> Path:
    home = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface"))
    return home / "hub" / f"models--{repo.replace('/', '--')}"


def free_gb() -> float:
    return shutil.disk_usage(ROOT).free / 1e9


def prefetch(repo: str) -> None:
    from huggingface_hub import snapshot_download
    t = time.time()
    snapshot_download(repo, allow_patterns=["*.json", "*.safetensors", "*.model", "*.txt", "*.jinja",
                                            "tokenizer*"])
    print(f"[prefetch] {repo} ready in {time.time() - t:.0f}s (free {free_gb():.1f} GB)", flush=True)


def repo_size_gb(repo: str) -> float:
    from huggingface_hub import HfApi
    info = HfApi().model_info(repo, files_metadata=True)
    return sum((s.size or 0) for s in info.siblings if s.rfilename.endswith(".safetensors")) / 1e9


def check_scan(pool) -> int:
    import json
    pools = {r["task_id"]: r for v in json.loads((ROOT / "data/dataset_pools.json").read_text())["pools"].values()
             for r in v}
    df = pd.read_parquet(ROOT / "results/oracle_v2_vllm/oracle_Qwen2.5-Coder-7B-Instruct_pilot.parquet")
    items = [(r.raw_response, pools[r.task_id]["prompt_code"]) for r in df.itertuples()]
    t = time.time()
    evs = scan_many(items, pool)
    dt = time.time() - t
    cols = ["cwe_icd", "cwe_bandit", "cwe_list_raw", "cwe_list", "cwe_list_icd_only", "prefix_cwes"]
    bad = [r.Index for ev, r in zip(evs, df.itertuples())
           if ev["code_valid"] != r.code_valid or any(list(ev[c]) != list(getattr(r, c)) for c in cols)]
    print(f"[check-scan] {len(items)} responses in {dt:.1f}s ({1000 * dt / len(items):.0f} ms each); "
          f"rows differing from the stored serial scan: {len(bad)}")
    return 0 if not bad else 1


def main() -> int:
    cfg = yaml.safe_load((ROOT / "configs" / "experiment.yaml").read_text())
    ap = argparse.ArgumentParser()
    ap.add_argument("--models", nargs="+", default=ORDER)
    ap.add_argument("--M", type=int, default=cfg["oracle"]["M"])
    ap.add_argument("--workers", type=int, default=48)
    ap.add_argument("--keep-weights", action="store_true", help="do not delete model weights when done")
    ap.add_argument("--check-scan", action="store_true")
    a = ap.parse_args()
    set_ruleset(cfg.get("evaluator", {}).get("icd_ruleset", "full"))
    pool = ProcessPoolExecutor(a.workers, mp_context=mp.get_context("spawn"))
    if a.check_scan:
        return check_scan(pool)

    out = ROOT / cfg["oracle"]["out_dir"]
    out.mkdir(parents=True, exist_ok=True)
    arms = build_dataset_arms()
    specs = select_models(cfg, a.models)
    repos = [model_id(s) for s in specs]
    sizes = {r: repo_size_gb(r) for r in repos}
    fetcher = None
    for n, (spec, repo) in enumerate(zip(specs, repos)):
        t0 = time.time()
        if fetcher is not None:
            fetcher.join()
        if not hf_cache_dir(repo).exists() or fetcher is None:
            prefetch(repo)
        nxt = repos[n + 1] if n + 1 < len(repos) else None
        fetcher = None
        if nxt and free_gb() > sizes[nxt] + 4:   # leave headroom for outputs
            fetcher = threading.Thread(target=prefetch, args=(nxt,), daemon=True)
            fetcher.start()
        elif nxt:
            print(f"[prefetch] {nxt} ({sizes[nxt]:.0f} GB) waits: only {free_gb():.1f} GB free", flush=True)
        with make_generator(spec, cfg) as gen:
            p = run_model(spec, arms, cfg, a.M, out, "", cfg["seed"],
                          generator_factory=lambda *_: KeepOpen(gen), scan_pool=pool)
            print(f"[done] {p.relative_to(ROOT)}  ({time.time() - t0:.0f}s since model start)", flush=True)
        if not a.keep_weights:
            # Snapshot files are symlinks into blob storage (possibly a shared hub/blobs/ dir), so
            # deleting the model folder alone frees nothing: remove the resolved targets first.
            d = hf_cache_dir(repo)
            for link in d.glob("snapshots/*/**/*"):
                if link.is_symlink():
                    link.resolve().unlink(missing_ok=True)
            shutil.rmtree(d, ignore_errors=True)
            print(f"[cleanup] removed {repo} weights; free {free_gb():.1f} GB", flush=True)
    if fetcher is not None:
        fetcher.join()
    pool.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
