"""Prepare deployment artifacts: manifest, target files/scripts, registry entry.

Targets: ``ollama``, ``llamacpp``, ``vllm``, ``transformers``, ``merged``,
``wasm``, ``in-process``. These functions only write files under ``out_dir``
on the local machine — they do not upload, push to a model hub, or start or
provision a remote server.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

PACKAGE_TARGETS = ("ollama", "llamacpp", "vllm", "transformers", "merged", "wasm", "in-process")

_DEVICES = {
    "ollama": ["cpu", "cuda", "rocm"],
    "llamacpp": ["cpu", "cuda", "metal"],
    "vllm": ["cuda", "rocm"],
    "wasm": ["wasm", "webgpu"],
    "in-process": ["cpu", "cuda", "mlx"],
    "transformers": ["cpu", "cuda", "mlx"],
    "merged": ["cpu", "cuda", "mlx"],
}


def _manifest(
    name: str,
    *,
    base_id: str,
    target: str,
    quant: str,
    scorecard: Optional[Mapping[str, Any]] = None,
    lineage: Optional[Mapping[str, Any]] = None,
    adapter: Optional[str] = None,
    context: int = 8192,
) -> Dict[str, Any]:
    return {
        "name": name,
        "base": {"id": base_id},
        "format": "gguf" if target in ("ollama", "llamacpp", "wasm") else ("merged" if target == "merged" else "peft"),
        "quant": quant if target in ("ollama", "llamacpp", "wasm") else None,
        "context": context,
        "tools": False,
        "structured_output": False,
        "devices": _DEVICES.get(target, ["cpu"]),
        "adapter": adapter,
        "scorecard": dict(scorecard or {}),
        "lineage": dict(lineage or {}),
    }


def _registry_write(models_dir: Path, name: str, entry: Mapping[str, Any]) -> Path:
    models_dir.mkdir(parents=True, exist_ok=True)
    path = models_dir / "registry.json"
    registry: Dict[str, Any] = {"models": {}}
    if path.exists():
        try:
            registry = json.loads(path.read_text(encoding="utf-8"))
            registry.setdefault("models", {})
        except json.JSONDecodeError:
            pass
    registry["models"][name] = dict(entry)
    path.write_text(json.dumps(registry, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def _wasm_loader() -> str:
    return """// Loads a tuned model in the browser with llama.cpp compiled to WASM (wllama).
// Base GGUF is shared and cached; the adapter is loaded on top.
import { Wllama } from '@wllama/wllama';

export async function loadModel(baseUrl = '/models', name = '') {
  const manifest = await (await fetch(`${baseUrl}/${name}/manifest.json`)).json();
  const wllama = new Wllama([`${baseUrl}/wllama.wasm`]);
  const file = manifest.gguf || `${manifest.base.id.split('/').pop()}.gguf`;
  await wllama.loadModelFromUrl(`${baseUrl}/${name}/${file}`);
  if (manifest.adapter) {
    const adapter = await fetch(`${baseUrl}/${name}/${manifest.adapter}`).then((r) => r.arrayBuffer());
    await wllama.applyLora(adapter, 1.0);
  }
  return { manifest, wllama };
}
"""


def merge_adapter(
    bundle_dir: Any,
    *,
    out_dir: Any = None,
    dtype: str = "auto",
) -> str:
    """Merge a LoRA adapter into the base weights and save a standalone model.

    Needs ``torch``, ``transformers`` and ``peft`` in this environment (the
    same packages the HF backend uses). The merged folder loads with the
    ``transformers`` serving runtime or any HF-compatible server.
    """
    try:
        import torch  # type: ignore
        from peft import PeftModel  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "merging an adapter needs torch, transformers and peft — "
            "run this on a machine with the fine-tuning backend installed"
        ) from exc
    bundle = Path(bundle_dir)
    job = json.loads((bundle / "job.json").read_text(encoding="utf-8"))
    base_id = str(job.get("base"))
    adapter_dir = bundle / "outputs" / "adapter"
    if not adapter_dir.exists():
        raise FileNotFoundError("no adapter at %s — train the bundle first" % adapter_dir)
    use_cuda = torch.cuda.is_available()
    if dtype == "auto":
        torch_dtype = torch.bfloat16 if use_cuda else torch.float32
    else:
        torch_dtype = getattr(torch, dtype)
    tokenizer_src = str(adapter_dir) if (adapter_dir / "tokenizer_config.json").exists() else base_id
    tokenizer = AutoTokenizer.from_pretrained(tokenizer_src)
    try:
        model = AutoModelForCausalLM.from_pretrained(base_id, dtype=torch_dtype)
    except TypeError:
        model = AutoModelForCausalLM.from_pretrained(base_id, torch_dtype=torch_dtype)
    merged = PeftModel.from_pretrained(model, str(adapter_dir)).merge_and_unload()
    target = Path(out_dir) if out_dir is not None else (bundle / "outputs" / "merged")
    target.mkdir(parents=True, exist_ok=True)
    merged.save_pretrained(str(target))
    tokenizer.save_pretrained(str(target))
    return str(target)


def package_artifacts(
    bundle_dir: Any,
    name: str,
    target: str,
    *,
    out_dir: Any = None,
    quant: Optional[str] = "auto",
    base_id: str = "base",
    scorecard: Optional[Mapping[str, Any]] = None,
    lineage: Optional[Mapping[str, Any]] = None,
    chat: bool = False,
    title: Optional[str] = None,
    system_prompt: Optional[str] = None,
    vendor_wllama: bool = False,
) -> Dict[str, Any]:
    """Write manifest + target artifacts and register the model. Returns paths + entry."""
    if target not in PACKAGE_TARGETS:
        raise ValueError("unknown package target %r (choose from %s)" % (target, ", ".join(PACKAGE_TARGETS)))
    bundle = Path(bundle_dir)
    adapter_src = bundle / "outputs" / "adapter"
    if not bundle.exists():
        raise FileNotFoundError("bundle not found: %s" % bundle)
    if target not in ("wasm",) and not adapter_src.exists() and not (bundle / "outputs" / "trained").exists():
        # allow deploying a bundle that only has outputs/report (test/plan flows); note it
        pass
    out_root = Path(out_dir) if out_dir is not None else (bundle / "deploy")
    model_dir = out_root / "models" / name
    model_dir.mkdir(parents=True, exist_ok=True)

    adapter_rel: Optional[str] = None
    if adapter_src.exists():
        dest = model_dir / "adapter"
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(adapter_src, dest)
        adapter_rel = "adapter"

    variants: List[Dict[str, Any]] = []
    selected = None
    selection_reason = None
    gguf_file: Optional[str] = None
    src_manifest = bundle / "outputs" / "manifest.json"
    if src_manifest.exists():
        try:
            variants = list(json.loads(src_manifest.read_text(encoding="utf-8")).get("variants") or [])
        except json.JSONDecodeError:
            variants = []
    if variants and target in ("llamacpp", "ollama", "wasm"):
        from .variants import select_variant

        choice = select_variant(variants, quant=quant or "auto", runtime=target)
        selected = choice["variant"]
        selection_reason = choice["reason"]
        chosen_quant = str(selected.get("id"))
        chosen_path = selected.get("path")
        if chosen_path and Path(chosen_path).exists():
            gguf_file = Path(chosen_path).name
            shutil.copy2(chosen_path, model_dir / gguf_file)
        quant = chosen_quant

    manifest = _manifest(
        name, base_id=base_id, target=target, quant=str(quant or "q4_k_m"),
        scorecard=scorecard, lineage=lineage, adapter=adapter_rel,
    )
    if variants:
        manifest["variants"] = variants
    if selected is not None:
        manifest["selected_variant"] = selected
        manifest["selection_reason"] = selection_reason
        manifest["gguf"] = gguf_file
        manifest["adapter"] = None
        adapter_rel = None
    manifest_path = model_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    written: List[Path] = [manifest_path]
    if target == "ollama":
        modelfile = model_dir / "Modelfile"
        if gguf_file:
            lines = ["FROM ./%s" % gguf_file]
        else:
            lines = ["FROM %s" % base_id]
            if adapter_rel:
                lines.append("ADAPTER ./adapter")
        modelfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
        written.append(modelfile)
        entry: Dict[str, Any] = {"provider": "ollama", "model": name, "base_url": "http://localhost:11434"}
    elif target == "llamacpp":
        serve = model_dir / "serve.sh"
        model_file = gguf_file or ("model-%s.gguf" % quant)
        note = "" if gguf_file else "# Convert + quantize the merged weights first (circuitflow-finetune export --quant %s).\n" % quant
        serve.write_text(
            "#!/usr/bin/env bash\n" + note +
            "set -euo pipefail\n"
            "llama-server -m ./%s --port 8080 --host 0.0.0.0\n" % model_file,
            encoding="utf-8",
        )
        serve.chmod(0o755)
        written.append(serve)
        entry = {"provider": "openai", "base_url": "http://localhost:8080/v1", "model": name,
                 "model_file": model_file}
    elif target == "vllm":
        serve = model_dir / "serve.sh"
        serve.write_text(
            "#!/usr/bin/env bash\n"
            "# Serve the base weights with the LoRA adapter on vLLM.\n"
            "set -euo pipefail\n"
            "vllm serve %s --enable-lora --lora-modules %s=./adapter --port 8000\n" % (base_id, name),
            encoding="utf-8",
        )
        serve.chmod(0o755)
        written.append(serve)
        entry = {"provider": "openai", "base_url": "http://localhost:8000/v1", "model": name}
    elif target == "transformers":
        serve = model_dir / "serve.sh"
        serve.write_text(
            "#!/usr/bin/env bash\n"
            "# Serve base + adapter with the built-in transformers runtime:\n"
            "set -euo pipefail\n"
            "python -m circuitflow_finetune.hfserver --model %s --adapter ./adapter --port 8080\n" % base_id,
            encoding="utf-8",
        )
        serve.chmod(0o755)
        written.append(serve)
        entry = {"provider": "openai", "base_url": "http://localhost:8080/v1", "model": name}
    elif target == "merged":
        merged_path = merge_adapter(bundle, out_dir=model_dir / "merged")
        manifest["format"] = "merged"
        manifest["quant"] = None
        manifest["adapter"] = None
        manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
        entry = {"provider": "transformers", "model": merged_path, "path": merged_path}
    elif target == "wasm":
        loader = model_dir / "loader.js"
        loader.write_text(_wasm_loader(), encoding="utf-8")
        written.append(loader)
        if gguf_file and (model_dir / gguf_file).exists():
            written.append(model_dir / gguf_file)
        entry = {"provider": "wasm", "asset": str(manifest_path), "model": name}
    else:  # in-process
        entry = {"provider": "local", "path": str(model_dir), "model": name}

    if target == "wasm" and chat:
        from .browser import build_chat_site

        if not gguf_file:
            raise ValueError(
                "chat=True needs a GGUF variant: export one first "
                "(job.export_quant('gguf:q4_k_m')) and deploy wasm again"
            )
        page = build_chat_site(
            model_dir, title=title or name, model_file=gguf_file,
            system_prompt=system_prompt, vendor=vendor_wllama,
        )
        written.append(page)

    registry_path = _registry_write(out_root / "models", name, entry)
    written.append(registry_path)
    return {
        "name": name,
        "target": target,
        "model_dir": str(model_dir),
        "manifest": str(manifest_path),
        "files": [str(p) for p in written],
        "entry": entry,
        "registry": str(registry_path),
    }
