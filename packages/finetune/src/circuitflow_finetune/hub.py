"""Publish a bundled model to the Hugging Face Hub (a real remote deploy).

    job.deploy("huggingface", repo="acme/support-routing", kind="adapter", private=True)
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from .download import _hf


def _model_card(name: str, base: str, kind: str, quant: Optional[str], scorecard: Any, lineage: Any) -> str:
    library = {"adapter": "peft", "merged": "transformers", "gguf": "gguf"}.get(kind, "transformers")
    lines = [
        "---",
        "library_name: %s" % library,
        "base_model: %s" % (base or "unknown"),
        "pipeline_tag: text-generation",
        "tags: [circuitflow, fine-tuned]",
        "---",
        "",
        "# %s" % name,
        "",
        "Fine-tuned with [CircuitFlow](https://www.circuitry.dev/circuitflow) (`circuitflow-finetune`).",
        "",
        "- **Base model:** `%s`" % (base or "unknown"),
        "- **Artifact:** %s%s" % (kind, (" · quant %s" % quant) if quant else ""),
    ]
    if scorecard:
        tuned = scorecard.get("tuned", scorecard)
        if isinstance(tuned, dict):
            lines.append("- **Held-out eval:** %s (n=%s) vs base %s" % (
                tuned.get("pass_rate"), tuned.get("n"), (scorecard.get("base") or {}).get("pass_rate")))
    if lineage:
        lines.append("- **Lineage:** `%s`" % json.dumps(lineage, sort_keys=True))
    lines += [
        "",
        "## Use",
        "",
        "```python",
        "from transformers import AutoModelForCausalLM, AutoTokenizer",
        "# or load the GGUF with llama.cpp / Ollama / the CircuitFlow browser chat",
        "```",
        "",
    ]
    return "\n".join(lines)


def push_to_hub(
    bundle_dir: Any,
    name: str,
    *,
    repo: str,
    kind: str = "adapter",
    quant: Optional[str] = None,
    private: bool = True,
    token: Optional[str] = None,
    auto_install: Optional[bool] = None,
    commit_message: Optional[str] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Upload adapter, merged weights or a GGUF variant to a Hugging Face repo.

    Creates the repo if missing; private by default. Requires `HF_TOKEN` (or
    ``token=``) with write access.
    """
    log = log or (lambda m: None)
    if not repo or "/" not in repo:
        raise ValueError("repo must look like 'org/model', got %r" % repo)
    kind = kind.lower()
    if kind not in ("adapter", "merged", "gguf"):
        raise ValueError("kind must be adapter, merged or gguf")
    bundle = Path(bundle_dir)
    job_path = bundle / "job.json"
    job = json.loads(job_path.read_text(encoding="utf-8")) if job_path.exists() else {}
    base = str(job.get("base") or "")
    scorecard = None
    eval_path = bundle / "outputs" / "eval.json"
    if eval_path.exists():
        try:
            scorecard = json.loads(eval_path.read_text(encoding="utf-8")).get("scorecard")
        except json.JSONDecodeError:
            pass
    lineage = {"dataset_sha1": job.get("dataset_sha1"), "recipe": job.get("recipe")}

    hf = _hf(auto_install, log)
    effective_token = token or os.environ.get("HF_TOKEN")
    if not effective_token:
        raise RuntimeError("Hugging Face upload needs HF_TOKEN (or token=...) with write access")

    if kind == "gguf":
        manifest_path = bundle / "outputs" / "manifest.json"
        variants = []
        if manifest_path.exists():
            variants = list(json.loads(manifest_path.read_text(encoding="utf-8")).get("variants") or [])
        if not variants:
            ggufs = sorted((bundle / "outputs").rglob("*.gguf"))
            if not ggufs:
                raise FileNotFoundError("no GGUF variant — run job.export_quant('gguf:q4_k_m') first")
            src = ggufs[0]
            selected_id = quant or src.stem
        else:
            from .variants import select_variant

            choice = select_variant(variants, quant=quant or "auto", runtime="llamacpp")
            src = Path(choice["variant"]["path"])
            selected_id = choice["variant"]["id"]
        if not src.exists():
            raise FileNotFoundError("GGUF variant file missing: %s" % src)
        log("uploading %s to %s" % (src.name, repo))
        api = hf.HfApi()
        api.create_repo(repo_id=repo, private=private, exist_ok=True, token=effective_token)
        api.upload_file(path_or_fileobj=str(src), path_in_repo=src.name, repo_id=repo,
                        commit_message=commit_message or "Add GGUF model from CircuitFlow",
                        token=effective_token)
        files = [src.name]
        quant_used: Optional[str] = str(selected_id)
        source_dir = None
    else:
        source_dir = bundle / "outputs" / ("adapter" if kind == "adapter" else "merged")
        if kind == "merged" and not (source_dir / "config.json").exists():
            from .deploy import merge_adapter

            log("merging adapter into standalone weights first")
            merge_adapter(bundle, out_dir=source_dir)
        if kind == "adapter" and not source_dir.exists():
            raise FileNotFoundError("no adapter at %s — train the bundle first" % source_dir)
        log("uploading %s folder to %s" % (kind, repo))
        api = hf.HfApi()
        api.create_repo(repo_id=repo, private=private, exist_ok=True, token=effective_token)
        api.upload_folder(repo_id=repo, folder_path=str(source_dir),
                          commit_message=commit_message or ("Upload %s from CircuitFlow" % kind),
                          token=effective_token)
        files = sorted(p.name for p in source_dir.iterdir())
        quant_used = None

    card = _model_card(name, base, kind, quant_used, scorecard, lineage)
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as fh:
        fh.write(card)
        card_path = fh.name
    try:
        api.upload_file(path_or_fileobj=card_path, path_in_repo="README.md", repo_id=repo,
                        commit_message="Add model card", token=effective_token)
    finally:
        Path(card_path).unlink(missing_ok=True)
    return {"repo_id": repo, "url": "https://huggingface.co/%s" % repo, "kind": kind,
            "private": bool(private), "files": files + ["README.md"]}


def check_hf_connection(
    *,
    token: Optional[str] = None,
    repo: Optional[str] = None,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Read-only Hugging Face check: who am I, can I write, does ``repo`` exist?

    Performs no uploads or repository writes. Returns
    ``{authenticated, user, orgs, token_role, write_access, repo, repo_exists}``.
    """
    effective_token = token or os.environ.get("HF_TOKEN")
    result: Dict[str, Any] = {
        "authenticated": False, "user": None, "orgs": [], "token_role": None,
        "write_access": False, "repo": repo, "repo_exists": None,
    }
    if not effective_token:
        result["reason"] = "HF_TOKEN is not set (needed to publish; public downloads work without it)"
        return result
    hf = _hf(auto_install, log or (lambda m: None))
    api = hf.HfApi()
    try:
        info = api.whoami(token=effective_token)
    except Exception as exc:  # noqa: BLE001
        result["reason"] = "token rejected: %s" % exc
        return result
    result["authenticated"] = True
    result["user"] = info.get("name") or info.get("fullname") or (info.get("auth", {}).get("accessToken", {}) or {}).get("displayName")
    orgs = []
    for org in info.get("orgs") or []:
        if isinstance(org, dict):
            orgs.append(org.get("name") or org.get("preferred_username") or org.get("id"))
        else:
            orgs.append(str(org))
    result["orgs"] = [o for o in orgs if o]
    auth = info.get("auth") or {}
    access = (auth.get("accessToken") or {}) if isinstance(auth, dict) else {}
    role = access.get("role") or auth.get("type")
    result["token_role"] = role
    result["write_access"] = str(role).lower() in ("write", "admin", "finegrained", "fine-grained") or bool(access.get("permissions"))
    if repo:
        try:
            api.repo_info(repo_id=repo, token=effective_token, repo_type="model")
            result["repo_exists"] = True
        except Exception as exc:  # noqa: BLE001
            status = getattr(getattr(exc, "response", None), "status_code", None) or getattr(exc, "status_code", None)
            if status == 404 or "404" in str(exc) or "not found" in str(exc).lower():
                result["repo_exists"] = False
            else:
                result["repo_error"] = str(exc)
    return result
