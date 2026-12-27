"""Base-model catalog and hardware detection for planning a fine-tune."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class BaseModel:
    id: str
    params_b: float
    context: int
    licence: str
    notes: str = ""

    def vram_gb(self, quant: str = "q4") -> float:
        # weights (4-bit ≈ 0.6 GB/B, 8-bit ≈ 1.1) plus ~1.5 GB overhead / adapter
        per_b = {"q4": 0.65, "q5": 0.8, "q8": 1.15, "bf16": 2.1}.get(quant, 0.65)
        return round(self.params_b * per_b + 1.5, 1)


#: A small, curated shortlist. Any Hugging Face id or local path can be passed as ``base``.
CATALOG: List[BaseModel] = [
    BaseModel("Qwen/Qwen3-0.6B", 0.6, 32768, "Apache-2.0", "tiny task models; browser and CPU friendly"),
    BaseModel("Qwen/Qwen3-1.7B", 1.7, 32768, "Apache-2.0", "small classifier / extractor / router"),
    BaseModel("Qwen/Qwen3-4B", 4.0, 32768, "Apache-2.0", "best value on one consumer GPU"),
    BaseModel("Qwen/Qwen3-8B", 8.0, 40960, "Apache-2.0", "strong general domain model"),
    BaseModel("google/gemma-3-4b-it", 4.0, 131072, "Gemma Terms", "multilingual, long context"),
    BaseModel("meta-llama/Llama-3.1-8B-Instruct", 8.0, 131072, "Llama Community Licence", "widely supported"),
    BaseModel("mistralai/Mistral-7B-Instruct-v0.3", 7.2, 32768, "Apache-2.0", "stable ecosystem tooling"),
]

RECIPES = ("sft", "domain", "dpo")
TARGETS = ("auto", "local", "circuit", "ssh", "kubernetes", "slurm", "plugin")


@dataclass
class Hardware:
    platform: str
    machine: str
    python: str
    memory_gb: Optional[float] = None
    gpu_name: Optional[str] = None
    vram_gb: Optional[float] = None
    accelerator: str = "cpu"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "machine": self.machine,
            "python": self.python,
            "memory_gb": self.memory_gb,
            "gpu_name": self.gpu_name,
            "vram_gb": self.vram_gb,
            "accelerator": self.accelerator,
        }


def detect_hardware() -> Hardware:
    """Best-effort description of this machine (no heavy imports)."""
    hw = Hardware(platform=platform.system(), machine=platform.machine(), python=sys.version.split()[0])
    try:
        if hw.platform == "Darwin":
            out = subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True, timeout=5)
            hw.memory_gb = round(int(out.stdout.strip()) / (1024 ** 3), 1)
            hw.accelerator = "mlx"
            hw.gpu_name = "Apple Silicon"
        elif hw.platform == "Linux":
            try:
                with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                    for line in fh:
                        if line.startswith("MemTotal:"):
                            hw.memory_gb = round(int(line.split()[1]) / (1024 ** 2), 1)
                            break
            except OSError:
                pass
    except Exception:
        pass
    if shutil.which("nvidia-smi"):
        try:
            out = subprocess.run(
                ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5,
            )
            first = out.stdout.strip().splitlines()[0] if out.stdout.strip() else ""
            if first:
                name, _, mem = first.partition(",")
                hw.gpu_name = name.strip()
                hw.vram_gb = round(float(mem.strip()) / 1024.0, 1)
                hw.accelerator = "cuda"
        except Exception:
            pass
    if hw.gpu_name is None and shutil.which("rocminfo"):
        hw.accelerator = "rocm"
    return hw


def recommend(hardware: Optional[Hardware] = None, *, limit: int = 3) -> List[BaseModel]:
    """Candidate base models that fit this machine, smallest first among fits."""
    hardware = hardware or detect_hardware()
    budget_gb = hardware.vram_gb if hardware.vram_gb else (hardware.memory_gb or 8.0) * 0.6
    fits = [m for m in CATALOG if m.vram_gb("q4") <= max(budget_gb, 2.0)]
    if not fits:
        fits = sorted(CATALOG, key=lambda m: m.params_b)[:limit]
    # prefer the middle/upper fit for quality but keep the smallest reachable
    ordered = sorted(fits, key=lambda m: m.params_b)
    chosen = ordered[-limit:] if len(ordered) > limit else ordered
    return sorted(chosen, key=lambda m: m.params_b)


def resolve_base(base: Any, hardware: Optional[Hardware] = None) -> BaseModel:
    """Turn 'auto' or an id into a BaseModel."""
    if base in (None, "", "auto"):
        return recommend(hardware or detect_hardware())[-1]
    for model in CATALOG:
        if model.id == base:
            return model
    return BaseModel(str(base), 0.0, 0, "check the model card", "custom base")
