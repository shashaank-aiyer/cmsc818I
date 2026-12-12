"""Text generation with vLLM (CUDA GPU, e.g. a RunPod pod).

    gen = make_generator(model_spec, cfg)
    texts = gen.generate(prompts, seeds, temp=0.7, max_tokens=768)
    gen.close()

`prompts` are raw user messages; the generator applies the model's chat template.
`seeds` gives one seed per prompt so every draw is reproducible.
"""
from __future__ import annotations

import gc
from typing import Sequence


def chat_prompt(tokenizer, prompt: str) -> str:
    """Single-turn chat formatting; disables Gemma-style thinking where the template supports it."""
    msgs = [{"role": "user", "content": prompt}]
    try:
        return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True,
                                             enable_thinking=False)
    except TypeError:
        return tokenizer.apply_chat_template(msgs, tokenize=False, add_generation_prompt=True)


def model_id(spec: str | dict) -> str:
    """A model is either a plain Hugging Face ID or a config entry {name, vllm, [vllm_engine]}."""
    if isinstance(spec, str):
        return spec
    if "vllm" not in spec:
        raise KeyError(f"model {spec.get('name')} has no 'vllm' ID in configs/experiment.yaml")
    return spec["vllm"]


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


def make_generator(spec: str | dict, cfg: dict | None = None) -> Generator:
    """Build a generator. `cfg` is the full experiment config (reads its `vllm:` block)."""
    vcfg = dict((cfg or {}).get("vllm", {}).get("engine", {}))
    if isinstance(spec, dict):
        vcfg.update(spec.get("vllm_engine", {}))
    return VLLMGenerator(model_id(spec), vcfg)
