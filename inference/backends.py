"""Text-generation backends: MLX (Apple Silicon, local) and vLLM (CUDA, e.g. RunPod).

Both expose the same interface so the pipeline does not depend on the hardware:

    gen = make_generator("auto", model_spec, cfg)
    texts = gen.generate(prompts, seeds, temp=0.7, max_tokens=768)
    gen.close()

`prompts` are raw user messages; the backend applies the model's chat template.
`seeds` gives one seed per prompt so every draw is reproducible on a given backend.
Outputs are NOT identical across backends (different weights/precision and samplers).
"""
from __future__ import annotations

import gc
import platform
import sys
from typing import Sequence


def chat_prompt(tokenizer, prompt: str) -> str:
    """Single-turn chat formatting; disables Gemma-style thinking where the template supports it."""
    msgs = [{"role": "user", "content": prompt}]
    try:
        return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True,
                                             enable_thinking=False)
    except TypeError:
        return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)


def resolve_backend(backend: str) -> str:
    """'auto' -> 'mlx' on Apple Silicon macOS, else 'vllm'."""
    if backend != "auto":
        if backend not in ("mlx", "vllm"):
            raise ValueError(f"unknown backend {backend!r}; use auto, mlx or vllm")
        return backend
    return "mlx" if (sys.platform == "darwin" and platform.machine() == "arm64") else "vllm"


def model_id(spec: str | dict, backend: str) -> str:
    """A model is either a plain string (used as-is) or {name, mlx, vllm} with per-backend IDs."""
    if isinstance(spec, str):
        return spec
    if backend not in spec:
        raise KeyError(f"model {spec.get('name')} has no {backend!r} ID in configs/experiment.yaml")
    return spec[backend]


class Generator:
    name: str

    def generate(self, prompts: Sequence[str], seeds: Sequence[int], temp: float,
                 max_tokens: int) -> list[str]:
        raise NotImplementedError

    def close(self) -> None:
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class MLXGenerator(Generator):
    """Sequential generation with mlx-lm; one MLX seed per prompt (v1 behaviour)."""

    def __init__(self, name: str):
        from mlx_lm import load
        self.name = name
        print(f"[load:mlx] {name}", flush=True)
        self.model, self.tokenizer = load(name)

    def generate(self, prompts, seeds, temp, max_tokens):
        import mlx.core as mx
        from mlx_lm import generate
        from mlx_lm.sample_utils import make_sampler
        sampler = make_sampler(temp=temp)
        out = []
        for p, s in zip(prompts, seeds, strict=True):
            mx.random.seed(int(s))
            out.append(generate(self.model, self.tokenizer, prompt=chat_prompt(self.tokenizer, p),
                                max_tokens=max_tokens, sampler=sampler, verbose=False))
        return out

    def close(self):
        import mlx.core as mx
        del self.model, self.tokenizer
        gc.collect()
        (mx.clear_cache if hasattr(mx, "clear_cache") else mx.metal.clear_cache)()


class VLLMGenerator(Generator):
    """Batched generation with vLLM; per-request seeds via SamplingParams."""

    def __init__(self, name: str, engine_kwargs: dict | None = None):
        from vllm import LLM
        self.name = name
        kw = dict(engine_kwargs or {})
        print(f"[load:vllm] {name} {kw}", flush=True)
        self.llm = LLM(model=name, **kw)
        self.tokenizer = self.llm.get_tokenizer()

    def generate(self, prompts, seeds, temp, max_tokens):
        from vllm import SamplingParams
        texts = [chat_prompt(self.tokenizer, p) for p in prompts]
        params = [SamplingParams(temperature=temp, max_tokens=max_tokens, seed=int(s))
                  for s in seeds]
        if len(params) != len(texts):
            raise ValueError("one seed per prompt required")
        outs = self.llm.generate(texts, sampling_params=params, use_tqdm=False)
        return [o.outputs[0].text for o in outs]  # vLLM preserves input order

    def close(self):
        import torch
        try:
            from vllm.distributed.parallel_state import (destroy_distributed_environment,
                                                         destroy_model_parallel)
            destroy_model_parallel()
            destroy_distributed_environment()
        except Exception:  # older/newer vLLM layouts; freeing the engine is what matters
            pass
        del self.llm, self.tokenizer
        gc.collect()
        if torch.cuda.is_available():
            torch.cuda.empty_cache()


def make_generator(backend: str, spec: str | dict, cfg: dict | None = None) -> Generator:
    """Build a generator. `cfg` is the full experiment config (reads its `vllm:` block)."""
    backend = resolve_backend(backend)
    name = model_id(spec, backend)
    if backend == "mlx":
        return MLXGenerator(name)
    vcfg = dict((cfg or {}).get("vllm", {}).get("engine", {}))
    if isinstance(spec, dict):
        vcfg.update(spec.get("vllm_engine", {}))
    return VLLMGenerator(name, vcfg)
