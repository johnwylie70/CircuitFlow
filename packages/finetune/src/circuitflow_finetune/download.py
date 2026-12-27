"""Download reference models (and single GGUF files) from Hugging Face Hub.

    download_model("Qwen/Qwen3-4B", dest="models/qwen3-4b")
    download_model("Qwen/Qwen3-4B-GGUF", gguf_quant="q4_k_m")

Uses ``huggingface_hub`` (auto-installed when missing), honours ``HF_TOKEN``
for gated/private repositories and skips duplicate weight formats by default.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

_DEFAULT_IGNORE = ["*.bin", "*.h5", "*.msgpack", "*.onnx", "*.ot", "*.tflite"]


class DownloadError(RuntimeError):
    """A model download failed (missing repo, gated access, network)."""


def _hf(auto_install: Optional[bool], log: Callable[[str], None]):
    try:
        import huggingface_hub  # type: ignore

        return huggingface_hub
    except ImportError:
        pass
    enabled = os.environ.get("CIRCUITFLOW_FINETUNE_NO_INSTALL", "").strip().lower() not in ("1", "true", "yes")
    if auto_install is not None:
        enabled = bool(auto_install)
    if not enabled:
        raise DownloadError("huggingface_hub is needed for downloads: pip install huggingface_hub")
    from .installer import InstallError, pip_install

    log("installing huggingface_hub")
    try:
        pip_install(["huggingface_hub"], log=log)
    except InstallError as exc:
        raise DownloadError(str(exc)) from exc
    try:
        import huggingface_hub  # type: ignore

        return huggingface_hub
    except ImportError as exc:
        raise DownloadError("installed huggingface_hub but it is not importable") from exc


def _auth_hint(repo_id: str, exc: Exception, token: Optional[str]) -> DownloadError:
    text = str(exc).lower()
    if any(word in text for word in ("gated", "401", "403", "unauthorized", "token", "private", "access")):
        return DownloadError(
            "cannot access %s: accept the model licence on huggingface.co/%s and set HF_TOKEN "
            "(or pass token=...) — original error: %s" % (repo_id, repo_id, exc)
        )
    return DownloadError("failed to download %s: %s" % (repo_id, exc))


def _tree_size(path: Path) -> int:
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _pick_gguf(files: Sequence[str], quant: str) -> str:
    wanted = quant.lower().replace("gguf:", "")
    matches = [
        name for name in files
        if name.lower().endswith(".gguf")
        and "mmproj" not in name.lower()
        and wanted in name.lower()
    ]
    if not matches:
        available = sorted({Path(n).name for n in files if n.lower().endswith(".gguf") and "mmproj" not in n.lower()})
        raise DownloadError("no GGUF matching %r in repo (available: %s)" % (quant, ", ".join(available) or "none"))
    single = [m for m in matches if "-of-" not in m.lower()]
    return sorted(single or matches)[0]


def list_repo_files(repo_id: str, *, revision: str = "main", token: Optional[str] = None, auto_install: Optional[bool] = None, log: Optional[Callable[[str], None]] = None) -> List[str]:
    """List file paths in a Hugging Face model repository."""
    hf = _hf(auto_install, log or (lambda m: None))
    try:
        return list(hf.HfApi().list_repo_files(repo_id, revision=revision, token=token or os.environ.get("HF_TOKEN")))
    except Exception as exc:  # noqa: BLE001
        raise _auth_hint(repo_id, exc, token) from exc


def download_model(
    repo_id: str,
    *,
    dest: Optional[Any] = None,
    revision: str = "main",
    file: Optional[str] = None,
    gguf_quant: Optional[str] = None,
    include: Optional[Sequence[str]] = None,
    exclude: Optional[Sequence[str]] = None,
    token: Optional[str] = None,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """Download a reference model snapshot, or one GGUF file when asked.

    Returns ``{repo_id, revision, path, size_bytes, files, kind, quant?}``.
    ``dest`` defaults to ``models/<repo-name>``. Existing files are reused
    (resumable via huggingface_hub); ``HF_TOKEN`` is read from the environment.
    """
    log = log or (lambda m: None)
    repo_id = str(repo_id).strip()
    if not repo_id or "/" not in repo_id:
        raise ValueError("repo_id must look like 'org/model', got %r" % repo_id)
    dest_path = Path(dest) if dest else Path("models") / repo_id.split("/")[-1]
    dest_path.mkdir(parents=True, exist_ok=True)
    effective_token = token or os.environ.get("HF_TOKEN")
    hf = _hf(auto_install, log)

    if gguf_quant or file:
        filename = file
        if not filename:
            files = list_repo_files(repo_id, revision=revision, token=effective_token,
                                    auto_install=auto_install, log=log)
            filename = _pick_gguf(files, str(gguf_quant))
        log("downloading %s:%s" % (repo_id, filename))
        try:
            local = hf.hf_hub_download(
                repo_id, filename=filename, revision=revision, local_dir=str(dest_path),
                token=effective_token, resume_download=True,
            )
        except Exception as exc:  # noqa: BLE001
            try:
                local = hf.hf_hub_download(
                    repo_id, filename=filename, revision=revision, local_dir=str(dest_path),
                    token=effective_token,
                )
            except Exception as inner:  # noqa: BLE001
                raise _auth_hint(repo_id, inner, effective_token) from inner
        target = Path(local)
        return {
            "kind": "gguf",
            "repo_id": repo_id,
            "revision": revision,
            "file": filename,
            "quant": gguf_quant,
            "path": str(target),
            "size_bytes": _tree_size(target),
            "files": [filename],
        }

    ignore = list(_DEFAULT_IGNORE if exclude is None else exclude)
    log("downloading %s (%s) to %s" % (repo_id, revision, dest_path))
    kwargs = {
        "revision": revision,
        "local_dir": str(dest_path),
        "ignore_patterns": ignore,
        "token": effective_token,
    }
    if include:
        kwargs["allow_patterns"] = list(include)
    try:
        path = hf.snapshot_download(repo_id, **kwargs)
    except Exception as exc:  # noqa: BLE001
        raise _auth_hint(repo_id, exc, effective_token) from exc
    target = Path(path)
    files = sorted(str(p.relative_to(target)) for p in target.rglob("*") if p.is_file())
    return {
        "kind": "snapshot",
        "repo_id": repo_id,
        "revision": revision,
        "path": str(target),
        "size_bytes": _tree_size(target),
        "files": files,
    }
