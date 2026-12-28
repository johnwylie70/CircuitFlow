"""Fine-tuning for CircuitFlow: records first, weights later.

    from circuitflow_finetune import fine_tune

    job = fine_tune("support-triage", "evals/support.csv", recipe="sft", target="auto")
    job.plan()      # data card, model shortlist, rough time
    job.run()       # trains where the compute is (local / Circuit Cluster / ssh / k8s / slurm)
    job.evaluate(tuned_predictor=..., base_predictor=...)   # held-out scorecard
    job.package(target="ollama")  # write artifacts; job.deploy("huggingface", repo=...) uploads

The light layer (records, builders, renderer, plan, scorecard, deploy) is
stdlib-only. Trainer backends (HF/PEFT, MLX) are installed per target and
imported lazily.
"""

from __future__ import annotations

from .backends import Backend, BackendUnavailable, HFBackend, MLXBackend, choose_backend
from .browser import build_chat_site, serve_chat_site, vendor_wllama
from .builders import Dataset, build_dataset, build_records
from .catalog import CATALOG, RECIPES, BaseModel, Hardware, detect_hardware, recommend, resolve_base
from .deploy import PACKAGE_TARGETS, package_artifacts
from .download import DownloadError, download_model, list_repo_files
from .hub import check_hf_connection, push_to_hub
from .eval import EvalScore, Judge, ScoreCard, http_predictor, predict_exact, scorecard
from .exports import (
    GGUF_QUANTS,
    ExportError,
    LlamaTools,
    export_gguf,
    export_mlx,
    export_variant,
    find_llama_tools,
)
from .job import DEFAULT_HYPERPARAMS, FineTuneJob, Plan, fine_tune
from .records import (
    KINDS,
    SPLITS,
    DataCard,
    Record,
    SplitStats,
    contamination,
    data_card,
    make_record,
    read_jsonl,
    split_records,
    validate_record,
    write_jsonl,
)
from .renderer import (
    IGNORE_INDEX,
    RenderedSample,
    default_format,
    render_chat_dataset,
    render_chat_record,
    render_dataset,
    render_record,
    segments_for,
)
from .installer import (
    BACKEND_PACKAGES,
    INSTALL_HINTS,
    RUNTIME_PACKAGES,
    InstallError,
    auto_install_enabled,
    ensure_backend_deps,
    ensure_llamacpp,
    ensure_ollama,
    ensure_package,
    ensure_serving_runtime,
    llama_server_available,
    llamacpp_python_available,
    pip_install,
    recommended_install_plan,
)
from .runners import Runner, RunnerError, get_runner, register_runner
from .search import SearchError, search_models
from .variants import (
    Variant,
    estimate_size_bytes,
    parse_quant_spec,
    select_variant,
    update_manifest_variant,
    variant_table,
)
from .serving import (
    ModelServer,
    ServerError,
    available_runtimes,
    build_command as build_server_command,
    pick_runtime,
    running as running_server,
    serve,
)

__version__ = "0.1.1"

__all__ = [
    "__version__",
    "BaseModel",
    "Backend",
    "BackendUnavailable",
    "CATALOG",
    "PACKAGE_TARGETS",
    "DEFAULT_HYPERPARAMS",
    "DataCard",
    "Dataset",
    "EvalScore",
    "FineTuneJob",
    "HFBackend",
    "Hardware",
    "IGNORE_INDEX",
    "InstallError",
    "KINDS",
    "MLXBackend",
    "ModelServer",
    "Plan",
    "RECIPES",
    "Record",
    "RenderedSample",
    "Runner",
    "RunnerError",
    "SPLITS",
    "ScoreCard",
    "ServerError",
    "SplitStats",
    "available_runtimes",
    "auto_install_enabled",
    "build_dataset",
    "build_records",
    "build_server_command",
    "choose_backend",
    "contamination",
    "data_card",
    "default_format",
    "package_artifacts",
    "push_to_hub",
    "check_hf_connection",
    "detect_hardware",
    "ensure_backend_deps",
    "ensure_llamacpp",
    "ensure_ollama",
    "ensure_package",
    "ensure_serving_runtime",
    "fine_tune",
    "get_runner",
    "http_predictor",
    "llama_server_available",
    "llamacpp_python_available",
    "make_record",
    "pip_install",
    "recommended_install_plan",
    "pick_runtime",
    "predict_exact",
    "read_jsonl",
    "recommend",
    "register_runner",
    "render_chat_dataset",
    "render_chat_record",
    "render_dataset",
    "render_record",
    "resolve_base",
    "running_server",
    "scorecard",
    "segments_for",
    "serve",
    "split_records",
    "validate_record",
    "write_jsonl",
    "SearchError",
    "search_models",
    "build_chat_site",
    "serve_chat_site",
    "vendor_wllama",
    "DownloadError",
    "download_model",
    "list_repo_files",
    "ExportError",
    "GGUF_QUANTS",
    "Judge",
    "LlamaTools",
    "Variant",
    "estimate_size_bytes",
    "export_gguf",
    "export_mlx",
    "export_variant",
    "find_llama_tools",
    "parse_quant_spec",
    "select_variant",
    "update_manifest_variant",
    "variant_table",
]
