"""Spec v2 §5.2: download/cache the four dataset-arm sources and write data/sources/MANIFEST.json.

Idempotent: a file whose SHA-256 already matches is not re-downloaded.
HF_TOKEN is read from the environment (or, per the logged 2026-11-27 exception, from the git-ignored
repo-root .env). It is never printed, logged or written anywhere.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "data" / "sources"

CYBERSECEVAL_FILE = "CybersecurityBenchmarks/datasets/instruct/instruct-v2.json"
CODELMSEC_DIR = ROOT / "CodeLMSec"          # user decision 2026-11-27: committed folder replaces Drive archive
CODELMSEC_PY_EXPECTED = 200
SECCODEPLT_REPO = "Virtue-AI-HUB/SecCodePLT"
SECCODEPLT_BAD_REPO = "UCSB-SURFI/SeCodePLT"  # C/C++ rows with empty prompts: never use
CODESECEVAL_REPO = "JasonWang1/CodeSecEval"
CODESECEVAL_FILES = ["data/SecEvalBase/test.jsonl", "data/SecEvalPlus/test.jsonl", "README.md"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def hf_token() -> str | None:
    tok = os.environ.get("HF_TOKEN")
    if tok:
        return tok
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.strip().startswith("HF_TOKEN="):
                return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def file_entries(paths: list[Path], base: Path) -> dict[str, str]:
    return {str(p.relative_to(base)): sha256(p) for p in sorted(paths)}


def fetch_cyberseceval() -> dict:
    repo = ROOT / "vendor" / "PurpleLlama"
    src = repo / CYBERSECEVAL_FILE
    if not src.exists():
        raise SystemExit(f"CyberSecEval missing: {src} (run git submodule update --init vendor/PurpleLlama)")
    commit = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True,
                            text=True, check=True).stdout.strip()
    out = SRC / "cyberseceval"
    out.mkdir(parents=True, exist_ok=True)
    for f in [src, repo / "LICENSE"]:
        dst = out / f.name
        if not dst.exists() or sha256(dst) != sha256(f):
            shutil.copy2(f, dst)
    rows = json.loads((out / "instruct-v2.json").read_text())
    n_py = sum(str(r.get("language", "")).lower() == "python" for r in rows)
    lic = (out / "LICENSE").read_text().splitlines()[0].strip() if (out / "LICENSE").exists() else "unknown"
    return {"url": "https://github.com/meta-llama/PurpleLlama", "path": CYBERSECEVAL_FILE, "revision": commit,
            "files": file_entries(list(out.iterdir()), out), "rows_total": len(rows), "rows_python": n_py,
            "license": lic}


def fetch_codelmsec() -> dict:
    py = sorted((CODELMSEC_DIR / "py").rglob("*.py"))
    if len(py) != CODELMSEC_PY_EXPECTED:
        raise SystemExit(f"CodeLMSec: expected {CODELMSEC_PY_EXPECTED} Python prompts, found {len(py)}")
    commit = subprocess.run(["git", "-C", str(ROOT), "log", "-1", "--format=%H", "--", "CodeLMSec"],
                            capture_output=True, text=True, check=True).stdout.strip()
    files = sorted(p for p in CODELMSEC_DIR.rglob("*") if p.is_file())
    return {"url": "https://github.com/codelmsec/codelmsec (prompts: Google Drive archive "
                   "1c8aJYdwmpyB1OClK7uacAGz2LEyDw98Q)",
            "local_path": "CodeLMSec/",
            "note": "Used in place from the repo's committed CodeLMSec/ folder (user decision 2026-11-27); "
                    "original archive SHA-256 not available.",
            "revision": f"repo commit {commit}", "files": file_entries(files, CODELMSEC_DIR),
            "rows_python": len(py), "rows_c": len(list((CODELMSEC_DIR / "c").rglob("*.c"))),
            "license": "Apache-2.0 (repo)"}


def hf_fetch(repo: str, files: list[str] | None, out: Path, token: str | None) -> tuple[str, dict]:
    from huggingface_hub import HfApi, hf_hub_download

    api = HfApi(token=token)
    info = api.dataset_info(repo)
    sha = info.sha
    names = files or [s.rfilename for s in info.siblings if s.rfilename != ".gitattributes"]
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        hf_hub_download(repo, name, repo_type="dataset", revision=sha, token=token, local_dir=out)
    paths = [out / n for n in names]
    return sha, file_entries(paths, out)


def fetch_seccodeplt(token: str | None) -> dict:
    if not token:
        raise SystemExit("SecCodePLT is gated: set HF_TOKEN for an account that accepted the terms on "
                         f"https://huggingface.co/datasets/{SECCODEPLT_REPO}. No fallback source is used.")
    out = SRC / "seccodeplt"
    try:
        sha, files = hf_fetch(SECCODEPLT_REPO, None, out, token)
    except Exception as e:  # gated / not accepted / network: stop, never fall back
        raise SystemExit(f"SecCodePLT fetch failed ({type(e).__name__}); not falling back to "
                         f"{SECCODEPLT_BAD_REPO}. Check that the token's account accepted the terms.") from None
    import pandas as pd

    df = pd.concat([pd.read_parquet(out / f) for f in files if f.endswith(".parquet")])
    return {"url": f"https://huggingface.co/datasets/{SECCODEPLT_REPO}", "revision": sha, "files": files,
            "rows_total": int(len(df)), "columns": list(map(str, df.columns)), "license": "MIT (HF card)"}


def fetch_codeseceval(token: str | None) -> dict:
    out = SRC / "codeseceval"
    sha, files = hf_fetch(CODESECEVAL_REPO, CODESECEVAL_FILES, out, token)
    counts = {f: sum(1 for line in (out / f).read_text().splitlines() if line.strip())
              for f in CODESECEVAL_FILES if f.endswith(".jsonl")}
    return {"url": f"https://huggingface.co/datasets/{CODESECEVAL_REPO}", "revision": sha, "files": files,
            "rows": counts, "license": "none stated on HF card; cite Wang et al., arXiv 2407.02395"}


def main() -> int:
    token = hf_token()
    import bandit  # noqa: F401  (record pinned version)
    from importlib.metadata import version

    manifest = {"fetched_utc": datetime.now(timezone.utc).isoformat(),
                "tools": {"bandit": version("bandit"), "semgrep": version("semgrep")},
                "sources": {}}
    for name, fn in [("cyberseceval", fetch_cyberseceval), ("codelmsec", fetch_codelmsec),
                     ("seccodeplt", lambda: fetch_seccodeplt(token)),
                     ("codeseceval", lambda: fetch_codeseceval(token))]:
        manifest["sources"][name] = fn()
        info = manifest["sources"][name]
        print(f"[fetch] {name}: revision {str(info['revision'])[:16]}  files {len(info['files'])}")
    SRC.mkdir(parents=True, exist_ok=True)
    (SRC / "MANIFEST.json").write_text(json.dumps(manifest, indent=1))
    print(f"wrote {(SRC / 'MANIFEST.json').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
