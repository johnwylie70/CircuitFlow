"""Trainer backends: thin wrappers over the installed training stacks.

- ``hf``  — PyTorch + transformers + peft (CUDA / ROCm / CPU), LoRA.
- ``mlx`` — Apple MLX via ``mlx_lm lora`` on Apple Silicon.

Neither backend is a dependency of the light layer; they are imported lazily
and the installer is told exactly what to add when one is missing.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from .records import read_jsonl, write_jsonl
from .renderer import IGNORE_INDEX, render_chat_dataset

EventFn = Callable[[Mapping[str, Any]], None]


class BackendUnavailable(RuntimeError):
    """No usable trainer stack is installed for this target."""


INSTALL_HINT = (
    "no trainer backend installed. On Apple Silicon: "
    "pip install 'circuitflow[finetune-mlx]' — on NVIDIA/ROCm: "
    "pip install 'circuitflow[finetune-cuda]' (or run on a cluster target)."
)


def _emit(on_event: Optional[EventFn], **event: Any) -> None:
    if on_event is not None:
        on_event(event)


class Backend:
    name = "base"
    display = "base"

    def available(self) -> bool:
        return False

    def train(self, job: Mapping[str, Any], bundle_dir: Path, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        raise NotImplementedError


def _normalise_messages(record: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """Chat-format messages for backends that rely on a chat template."""
    kind = record.get("kind")
    if kind == "completion":
        messages = [dict(m) for m in record.get("context") or []]
        messages.append({"role": "assistant", "content": record.get("target") or ""})
        return messages
    if kind == "conversation":
        train_on = set(record.get("train_on") or [])
        out = []
        for turn in record.get("turns") or []:
            role = "assistant" if turn.get("role") in train_on else (
                "system" if turn.get("role") == "system" else "user"
            )
            out.append({"role": role, "content": str(turn.get("content") or "")})
        return out
    if kind == "trace":
        train_on = set(record.get("train_on") or ["assistant"])
        out = []
        for message in record.get("messages") or []:
            if message.get("tool_call") is not None:
                content = json.dumps({"tool_call": message["tool_call"]}, ensure_ascii=False)
            else:
                content = str(message.get("content") or "")
            role = "assistant" if message.get("role") in train_on else "user"
            out.append({"role": role, "content": content})
        return out
    return []


class HFBackend(Backend):
    name = "hf"
    display = "Transformers + PEFT (LoRA)"

    def available(self) -> bool:
        return all(importlib.util.find_spec(mod) is not None for mod in ("torch", "transformers", "peft"))

    def train(self, job: Mapping[str, Any], bundle_dir: Path, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        if not self.available():
            raise BackendUnavailable(INSTALL_HINT)
        if job.get("recipe") == "dpo":
            raise NotImplementedError("the dpo trainer backend is not wired yet; use recipe='sft' or 'domain'")

        import torch  # type: ignore
        from peft import LoraConfig, get_peft_model  # type: ignore
        from transformers import AutoModelForCausalLM, AutoTokenizer  # type: ignore

        hyper = dict(job.get("hyperparams") or {})
        base_id = str(job.get("base"))
        tokenizer = AutoTokenizer.from_pretrained(base_id)
        if tokenizer.pad_token is None:
            tokenizer.pad_token = tokenizer.eos_token

        train_records = read_jsonl(bundle_dir / "data" / "train.jsonl")
        max_len = int(hyper.get("max_seq_len", 2048))
        samples: List[Dict[str, List[int]]] = []
        for sample in render_chat_dataset(train_records, tokenizer, max_len=max_len):
            if any(label != IGNORE_INDEX for label in sample.labels):
                samples.append({"input_ids": sample.input_ids, "labels": sample.labels})
        if not samples:
            raise ValueError("no trainable samples after rendering (check the dataset and split)")
        _emit(on_event, stage="train", message="%d rendered samples" % len(samples))

        torch_dtype = None
        quantization_config = None
        use_cuda = torch.cuda.is_available()
        if use_cuda:
            torch_dtype = torch.bfloat16
            if hyper.get("qlora", True) and importlib.util.find_spec("bitsandbytes") is not None:
                from transformers import BitsAndBytesConfig  # type: ignore

                quantization_config = BitsAndBytesConfig(
                    load_in_4bit=True, bnb_4bit_compute_dtype=torch.bfloat16, bnb_4bit_quant_type="nf4"
                )
        elif hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
            torch_dtype = torch.float16

        try:
            model = AutoModelForCausalLM.from_pretrained(
                base_id, dtype=torch_dtype, quantization_config=quantization_config
            )
        except TypeError:  # transformers < 4.56 uses torch_dtype
            model = AutoModelForCausalLM.from_pretrained(
                base_id, torch_dtype=torch_dtype, quantization_config=quantization_config
            )
        if use_cuda and quantization_config is not None:
            from peft import prepare_model_for_kbit_training  # type: ignore

            model = prepare_model_for_kbit_training(model)
        config = LoraConfig(
            r=int(hyper.get("rank", 16)),
            lora_alpha=int(hyper.get("alpha", 32)),
            lora_dropout=float(hyper.get("dropout", 0.05)),
            bias="none",
            task_type="CAUSAL_LM",
            target_modules="all-linear",
        )
        model = get_peft_model(model, config)
        device = "cuda" if use_cuda else ("mps" if getattr(getattr(torch.backends, "mps", None), "is_available", lambda: False)() else "cpu")
        model.to(device)
        model.train()

        epochs = int(hyper.get("epochs", 2))
        batch_size = max(1, int(hyper.get("batch_size", 1)))
        grad_accum = max(1, int(hyper.get("grad_accum", 8)))
        lr = float(hyper.get("learning_rate", 0.0002))
        seed = int(hyper.get("seed", 0))
        torch.manual_seed(seed)
        optimizer = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad], lr=lr)

        pad_id = tokenizer.pad_token_id if tokenizer.pad_token_id is not None else 0
        order = torch.randperm(len(samples), generator=torch.Generator().manual_seed(seed)).tolist()
        total_steps = epochs * ((len(samples) + batch_size - 1) // batch_size)
        step = 0
        losses: List[float] = []
        loop_started = time.perf_counter()
        for epoch in range(epochs):
            for start in range(0, len(order), batch_size):
                batch = [samples[i] for i in order[start:start + batch_size]]
                width = max(len(item["input_ids"]) for item in batch)
                input_ids = torch.full((len(batch), width), pad_id, dtype=torch.long)
                attention = torch.zeros((len(batch), width), dtype=torch.long)
                labels = torch.full((len(batch), width), IGNORE_INDEX, dtype=torch.long)
                for row, item in enumerate(batch):
                    length = len(item["input_ids"])
                    input_ids[row, :length] = torch.tensor(item["input_ids"])
                    attention[row, :length] = 1
                    labels[row, :length] = torch.tensor(item["labels"])
                loss = model(input_ids=input_ids.to(device), attention_mask=attention.to(device), labels=labels.to(device)).loss
                (loss / grad_accum).backward()
                step += 1
                if step % grad_accum == 0 or step == total_steps:
                    optimizer.step()
                    optimizer.zero_grad(set_to_none=True)
                    value = float(loss.detach().cpu())
                    losses.append(value)
                    elapsed = time.perf_counter() - loop_started
                    eta = (elapsed / step) * (total_steps - step) if step else 0.0
                    _emit(
                        on_event, stage="train", epoch=epoch + 1, epochs=epochs,
                        step=step, total_steps=total_steps, loss=round(value, 4),
                        elapsed_seconds=round(elapsed, 2), eta_seconds=round(eta, 1),
                    )

        adapter_dir = bundle_dir / "outputs" / "adapter"
        adapter_dir.mkdir(parents=True, exist_ok=True)
        model.save_pretrained(str(adapter_dir))
        tokenizer.save_pretrained(str(adapter_dir))
        return {
            "backend": self.name,
            "adapter": str(adapter_dir),
            "steps": step,
            "epochs": epochs,
            "samples": len(samples),
            "final_loss": losses[-1] if losses else None,
            "train_seconds": round(time.perf_counter() - loop_started, 2),
        }


class MLXBackend(Backend):
    name = "mlx"
    display = "Apple MLX"

    def available(self) -> bool:
        return importlib.util.find_spec("mlx_lm") is not None

    def train(self, job: Mapping[str, Any], bundle_dir: Path, on_event: Optional[EventFn] = None) -> Dict[str, Any]:
        if not self.available():
            raise BackendUnavailable(INSTALL_HINT)
        if job.get("recipe") == "dpo":
            raise NotImplementedError("the dpo trainer backend is not wired yet; use recipe='sft' or 'domain'")
        hyper = dict(job.get("hyperparams") or {})
        base_id = str(job.get("base"))
        train_records = read_jsonl(bundle_dir / "data" / "train.jsonl")
        train_rows: List[Dict[str, Any]] = []
        for record in train_records:
            if record.get("kind") == "text":
                train_rows.append({"text": record.get("text") or ""})
                continue
            messages = _normalise_messages(record)
            if messages:
                train_rows.append({"messages": messages})
        if not train_rows:
            raise ValueError("no trainable rows for MLX (check the dataset kind)")
        prepared = bundle_dir / "prepared" / "mlx"
        write_jsonl_rows(train_rows, prepared / "train.jsonl")
        write_jsonl_rows(train_rows[: max(1, len(train_rows) // 10)], prepared / "valid.jsonl")

        adapter_dir = bundle_dir / "outputs" / "adapter"
        adapter_dir.mkdir(parents=True, exist_ok=True)
        epochs = int(hyper.get("epochs", 2))
        iters = int(hyper.get("iters", max(10, len(train_rows) * epochs)))
        config = {
            "model": base_id,
            "train": True,
            "fine_tune_type": "lora",
            "data": str(prepared),
            "adapter_path": str(adapter_dir),
            "iters": iters,
            "batch_size": int(hyper.get("batch_size", 1)),
            "learning_rate": float(hyper.get("learning_rate", 1e-4)),
            "mask_prompt": bool(hyper.get("mask_prompt", True)),
            "max_seq_length": int(hyper.get("max_seq_len", 2048)),
            "seed": int(hyper.get("seed", 0)),
            "num_layers": int(hyper.get("num_layers", -1)),
            "lora_parameters": {
                "rank": int(hyper.get("rank", 8)),
                "dropout": float(hyper.get("dropout", 0.0)),
                "scale": float(hyper.get("alpha", 20)),
            },
        }
        config_path = prepared / "config.json"
        config_path.write_text(json.dumps(config, indent=2), encoding="utf-8")
        command = [sys.executable, "-m", "mlx_lm", "lora", "-c", str(config_path)]
        _emit(on_event, stage="train", message="mlx_lm lora · %d rows" % len(train_rows))
        started = time.perf_counter()
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        tail: List[str] = []
        assert process.stdout is not None
        for line in process.stdout:
            line = line.rstrip()
            if line:
                tail.append(line)
                _emit(on_event, stage="train", line=line)
        code = process.wait()
        if code != 0:
            raise RuntimeError("mlx_lm lora exited %d:\n%s" % (code, "\n".join(tail[-20:])))
        return {
            "backend": self.name, "adapter": str(adapter_dir), "iters": iters,
            "samples": len(train_rows), "train_seconds": round(time.perf_counter() - started, 2),
        }


def write_jsonl_rows(rows: Sequence[Mapping[str, Any]], path: Path) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    return len(rows)


def choose_backend(
    force: Optional[str] = None,
    *,
    auto_install: Optional[bool] = None,
    log: Optional[Callable[[str], None]] = None,
) -> Backend:
    """Pick the training backend, installing its packages when missing.

    Auto-install is on by default and can be disabled with
    ``CIRCUITFLOW_FINETUNE_NO_INSTALL=1`` (or ``auto_install=False``).
    """
    from .installer import InstallError, ensure_backend_deps

    def _ensure(backend: Backend) -> Backend:
        if backend.available():
            return backend
        try:
            ensure_backend_deps(backend.name, available=backend.available, auto=auto_install, log=log)
        except InstallError as exc:
            raise BackendUnavailable("%s — %s" % (exc, INSTALL_HINT)) from exc
        if not backend.available():
            raise BackendUnavailable(INSTALL_HINT)
        return backend

    choice = (force or os.environ.get("CIRCUITFLOW_FINETUNE_BACKEND") or "").lower()
    if choice in ("hf", "torch", "trl"):
        return _ensure(HFBackend())
    if choice == "mlx":
        return _ensure(MLXBackend())
    mlx, hf = MLXBackend(), HFBackend()
    if sys.platform == "darwin" and mlx.available():
        return mlx
    if hf.available():
        return hf
    if mlx.available():
        return mlx
    preferred = mlx if sys.platform == "darwin" else hf
    return _ensure(preferred)
