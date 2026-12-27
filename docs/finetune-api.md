# Fine-tune API reference

Auto-generated from `circuitflow_finetune.__all__` — run
`python3 scripts/build_finetune_reference.py` after changing the public API.
Install with `pip install "circuitflow[finetune]"`; import
`from circuitflow_finetune import fine_tune, download_model, ...`.

## Functions

### `available_runtimes`

```python
available_runtimes() -> 'List[str]'
```

Runtimes installed on this machine, in auto-preference order.

### `auto_install_enabled`

```python
auto_install_enabled() -> 'bool'
```



### `build_dataset`

```python
build_dataset(source: 'Any', kind: 'Optional[str]' = None, *, holdout: 'float' = 0.2, val: 'float' = 0.0, seed: 'int' = 0, name: 'Optional[str]' = None, eval_inputs: 'Optional[Iterable[Any]]' = None, **options: 'Any') -> 'Dataset'
```

Build records, split them by group, and describe them with a data card.

### `build_records`

```python
build_records(source: 'Any', kind: 'Optional[str]' = None, *, holdout: 'float' = 0.2, val: 'float' = 0.0, seed: 'int' = 0, **options: 'Any') -> 'List[Record]'
```

Build split training records from a source.

### `build_server_command`

```python
build_server_command(runtime: 'str', model: 'str', *, adapter: 'Optional[str]' = None, host: 'str' = '127.0.0.1', port: 'int' = 8080, name: 'Optional[str]' = None, extra_args: 'Sequence[str]' = (), command: 'Optional[Sequence[str]]' = None) -> 'List[str]'
```

The argv for a runtime's OpenAI-compatible server.

### `choose_backend`

```python
choose_backend(force: 'Optional[str]' = None, *, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'Backend'
```

Pick the training backend, installing its packages when missing.

### `contamination`

```python
contamination(records: 'Iterable[Mapping[str, Any]]', eval_inputs: 'Iterable[Any]', *, normalize: 'bool' = True) -> 'List[str]'
```

Return record ids whose input also appears in the eval inputs.

### `data_card`

```python
data_card(records: 'Sequence[Mapping[str, Any]]', *, name: 'str' = 'dataset', flags: 'Optional[Sequence[str]]' = None, skipped: 'Optional[Sequence[str]]' = None, eval_inputs: 'Optional[Iterable[Any]]' = None, samples: 'Optional[Mapping[str, Any]]' = None) -> 'DataCard'
```

Summarise records: counts, splits, sources, estimated tokens, overlaps.

### `default_format`

```python
default_format(role: 'str', content: 'str') -> 'str'
```

The plain, model-neutral message rendering used when none is supplied.

### `package_artifacts`

```python
package_artifacts(bundle_dir: 'Any', name: 'str', target: 'str', *, out_dir: 'Any' = None, quant: 'Optional[str]' = 'auto', base_id: 'str' = 'base', scorecard: 'Optional[Mapping[str, Any]]' = None, lineage: 'Optional[Mapping[str, Any]]' = None, chat: 'bool' = False, title: 'Optional[str]' = None, system_prompt: 'Optional[str]' = None, vendor_wllama: 'bool' = False) -> 'Dict[str, Any]'
```

Write manifest + target artifacts and register the model. Returns paths + entry.

### `push_to_hub`

```python
push_to_hub(bundle_dir: 'Any', name: 'str', *, repo: 'str', kind: 'str' = 'adapter', quant: 'Optional[str]' = None, private: 'bool' = True, token: 'Optional[str]' = None, auto_install: 'Optional[bool]' = None, commit_message: 'Optional[str]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'Dict[str, Any]'
```

Upload adapter, merged weights or a GGUF variant to a Hugging Face repo.

### `check_hf_connection`

```python
check_hf_connection(*, token: 'Optional[str]' = None, repo: 'Optional[str]' = None, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'Dict[str, Any]'
```

Read-only Hugging Face check: who am I, can I write, does ``repo`` exist?

### `detect_hardware`

```python
detect_hardware() -> 'Hardware'
```

Best-effort description of this machine (no heavy imports).

### `ensure_backend_deps`

```python
ensure_backend_deps(backend: 'str', *, available: 'Callable[[], bool]', auto: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'List[str]'
```

Make ``backend`` importable, installing its packages if needed.

### `ensure_llamacpp`

```python
ensure_llamacpp(*, auto: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'List[str]'
```



### `ensure_ollama`

```python
ensure_ollama(*, auto: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'List[str]'
```



### `ensure_package`

```python
ensure_package(module: 'str', package: 'str', *, auto: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'bool'
```

Make an optional module importable (for example pypdf for PDFs).

### `ensure_serving_runtime`

```python
ensure_serving_runtime(runtime: 'str', *, available: 'Callable[[], bool]', auto: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'List[str]'
```

Make a serving runtime available, installing it when needed.

### `fine_tune`

```python
fine_tune(name: 'str', data: 'Any', **options: 'Any') -> 'FineTuneJob'
```

Start a fine-tuning job. ``job.plan() · job.run() · job.evaluate() · job.package() · job.deploy()``.

### `get_runner`

```python
get_runner(target: 'Any' = 'auto', **options: 'Any') -> 'Runner'
```

Resolve a target name/URI into a Runner.

### `http_predictor`

```python
http_predictor(base_url: 'str', model: 'str', *, api_key: 'Optional[str]' = None, timeout: 'float' = 60.0, temperature: 'float' = 0.0, max_tokens: 'int' = 256) -> 'Predictor'
```

Call any OpenAI-compatible ``/chat/completions`` endpoint.

### `llama_server_available`

```python
llama_server_available() -> 'bool'
```



### `llamacpp_python_available`

```python
llamacpp_python_available() -> 'bool'
```



### `make_record`

```python
make_record(kind: 'str', *, id: 'Optional[str]' = None, split: 'str' = 'train', source: 'Optional[Mapping[str, Any]]' = None, **fields: 'Any') -> 'Record'
```

Build and validate a record. A missing id is derived from the content.

### `pip_install`

```python
pip_install(packages: 'Sequence[str]', *, python: 'Optional[str]' = None, log: 'Optional[Callable[[str], None]]' = None, index_url: 'Optional[str]' = None) -> 'None'
```

Install packages into the current (or given) Python environment.

### `recommended_install_plan`

```python
recommended_install_plan() -> 'Dict[str, List[str]]'
```

What this machine needs for training and serving, for display or install.

### `pick_runtime`

```python
pick_runtime(preferred: 'str' = 'auto', *, auto_install: 'Optional[bool]' = None, log=None, model: 'Optional[str]' = None) -> 'str'
```



### `predict_exact`

```python
predict_exact(records: 'Sequence[Mapping[str, Any]]', predictor: 'Predictor', judge: 'Optional[Judge]' = None) -> 'EvalScore'
```

Score predictions on completion records.

### `read_jsonl`

```python
read_jsonl(path: 'Any') -> 'List[Record]'
```

Read a JSONL file of records, validating each one.

### `recommend`

```python
recommend(hardware: 'Optional[Hardware]' = None, *, limit: 'int' = 3) -> 'List[BaseModel]'
```

Candidate base models that fit this machine, smallest first among fits.

### `register_runner`

```python
register_runner(name: 'str', factory: 'Callable[..., Runner]') -> 'None'
```

Register a custom runner for ``target='<name>'`` (or subclass and pass it).

### `render_chat_dataset`

```python
render_chat_dataset(records: 'Iterable[Mapping[str, Any]]', tokenizer: 'Any', *, max_len: 'Optional[int]' = None, formatter: 'Optional[Formatter]' = None) -> 'Iterator[RenderedSample]'
```

Template-aware samples for every trainable record.

### `render_chat_record`

```python
render_chat_record(record: 'Mapping[str, Any]', tokenizer: 'Any', *, max_len: 'Optional[int]' = None, formatter: 'Optional[Formatter]' = None) -> 'List[RenderedSample]'
```

Template-aware rendering (base model chat template) with exact mask.

### `render_dataset`

```python
render_dataset(records: 'Iterable[Mapping[str, Any]]', tokenizer: 'Any', *, formatter: 'Optional[Formatter]' = None, drop_empty: 'bool' = True) -> 'Iterator[RenderedSample]'
```

Render every trainable record; preference rows are skipped (use DPO).

### `render_record`

```python
render_record(record: 'Mapping[str, Any]', tokenizer: 'Any', *, formatter: 'Optional[Formatter]' = None) -> 'RenderedSample'
```

Tokenise a record and mask every non-trainable token with -100.

### `resolve_base`

```python
resolve_base(base: 'Any', hardware: 'Optional[Hardware]' = None) -> 'BaseModel'
```

Turn 'auto' or an id into a BaseModel.

### `running_server`

```python
running_server(server: 'ModelServer')
```

Start a server, yield it, always stop it.

### `scorecard`

```python
scorecard(train_records: 'Sequence[Mapping[str, Any]]', holdout_records: 'Sequence[Mapping[str, Any]]', tuned_predictor: 'Predictor', base_predictor: 'Optional[Predictor]' = None, *, margin: 'float' = 0.0, judge: 'Optional[Judge]' = None) -> 'ScoreCard'
```

Score tuned (and optionally base) on holdout, plus tuned on fit.

### `segments_for`

```python
segments_for(record: 'Mapping[str, Any]', *, formatter: 'Optional[Formatter]' = None) -> 'List[Segment]'
```

Return the ordered segments of a record with their trainable flags.

### `serve`

```python
serve(model: 'str', *, runtime: 'str' = 'auto', adapter: 'Optional[str]' = None, **options: 'Any') -> 'ModelServer'
```

Create a local model server (call ``.start()`` or use ``with serve(...)``).

### `split_records`

```python
split_records(records: 'Sequence[Mapping[str, Any]]', *, holdout: 'float' = 0.2, val: 'float' = 0.0, seed: 'int' = 0, group_by: 'Optional[Callable[[Mapping[str, Any]], str]]' = None) -> 'List[Record]'
```

Assign train/val/holdout splits by group (document, thread or row).

### `validate_record`

```python
validate_record(record: 'Mapping[str, Any]') -> 'Record'
```

Check a record's envelope and kind-specific fields. Returns it as a dict.

### `write_jsonl`

```python
write_jsonl(records: 'Iterable[Mapping[str, Any]]', path: 'Any') -> 'int'
```

Write validated records as JSONL (one object per line). Returns the count.

### `search_models`

```python
search_models(query: 'str', *, source: 'str' = 'auto', limit: 'int' = 10, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'List[Dict[str, Any]]'
```

Find models by id pattern in the local catalog and/or Hugging Face Hub.

### `build_chat_site`

```python
build_chat_site(model_dir: 'Any', *, title: 'str' = 'CircuitFlow model chat', system_prompt: 'Optional[str]' = None, model_file: 'Optional[str]' = None, vendor: 'bool' = False, log: 'Optional[Callable[[str], None]]' = None) -> 'Path'
```

Write ``index.html`` (reference wllama chat) into a deployed model folder.

### `serve_chat_site`

```python
serve_chat_site(site_dir: 'Any', *, host: 'str' = '127.0.0.1', port: 'int' = 8080) -> 'None'
```

Serve a chat site directory over HTTP until Ctrl-C (static files only).

### `vendor_wllama`

```python
vendor_wllama(model_dir: 'Any', *, version: 'str' = '4.1.0', log: 'Optional[Callable[[str], None]]' = None) -> 'Path'
```

Download the pinned wllama runtime (index.js + wllama.wasm) next to the chat page.

### `download_model`

```python
download_model(repo_id: 'str', *, dest: 'Optional[Any]' = None, revision: 'str' = 'main', file: 'Optional[str]' = None, gguf_quant: 'Optional[str]' = None, include: 'Optional[Sequence[str]]' = None, exclude: 'Optional[Sequence[str]]' = None, token: 'Optional[str]' = None, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'Dict[str, Any]'
```

Download a reference model snapshot, or one GGUF file when asked.

### `list_repo_files`

```python
list_repo_files(repo_id: 'str', *, revision: 'str' = 'main', token: 'Optional[str]' = None, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'List[str]'
```

List file paths in a Hugging Face model repository.

### `estimate_size_bytes`

```python
estimate_size_bytes(params_b: 'float', quant: 'str') -> 'int'
```

Rough weight size in bytes for params_b billion params at a quant.

### `export_gguf`

```python
export_gguf(bundle_dir: 'Any', quant: 'str' = 'q4_k_m', *, out_dir: 'Optional[Any]' = None, source: 'Optional[Any]' = None, llama_dir: 'Optional[Any]' = None, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'Variant'
```

Convert + quantise a tuned bundle to a GGUF variant via llama.cpp.

### `export_mlx`

```python
export_mlx(bundle_dir: 'Any', bits: 'int' = 4, *, out_dir: 'Optional[Any]' = None, source: 'Optional[Any]' = None, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'Variant'
```

Quantise a tuned bundle to an MLX model directory (Apple Silicon).

### `export_variant`

```python
export_variant(bundle_dir: 'Any', spec: 'str', *, out_dir: 'Optional[Any]' = None, source: 'Optional[Any]' = None, llama_dir: 'Optional[Any]' = None, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'Variant'
```

Dispatch a spec: ``gguf:q4_k_m``, ``q4_k_m``, ``mlx:4bit``, ``mlx-8bit``.

### `find_llama_tools`

```python
find_llama_tools(llama_dir: 'Optional[Any]' = None, *, auto_install: 'Optional[bool]' = None, log: 'Optional[Callable[[str], None]]' = None) -> 'LlamaTools'
```

Locate llama-quantize, llama-server and the HF->GGUF converter.

### `parse_quant_spec`

```python
parse_quant_spec(spec: 'str') -> 'Tuple[str, str]'
```

'gguf:q4_k_m' -> ('gguf', 'q4_k_m'); bare ids pass through.

### `select_variant`

```python
select_variant(variants: 'Sequence[Mapping[str, Any]]', *, quant: 'str' = 'auto', runtime: 'Optional[str]' = None, devices: 'Optional[Sequence[str]]' = None, memory_gb: 'Optional[float]' = None, tolerance: 'float' = 0.02, params_b: 'Optional[float]' = None) -> 'Dict[str, Any]'
```

Pick a variant for a target.

### `update_manifest_variant`

```python
update_manifest_variant(manifest_path: 'Any', variant: 'Mapping[str, Any]', *, selected: 'bool' = False) -> 'Dict[str, Any]'
```

Insert/replace a variant in ``manifest.json``'s ``variants`` list.

### `variant_table`

```python
variant_table(variants: 'Sequence[Mapping[str, Any]]', *, best: 'Optional[float]' = None) -> 'str'
```

A small human-readable comparison table for the CLI/docs.

## Classes

### class `BaseModel`

```python
class BaseModel(id: 'str', params_b: 'float', context: 'int', licence: 'str', notes: 'str' = '') -> None
```

BaseModel(id: 'str', params_b: 'float', context: 'int', licence: 'str', notes: 'str' = '')

### class `Backend`

```python
class Backend()
```



### class `BackendUnavailable`

```python
class BackendUnavailable(...)
```

No usable trainer stack is installed for this target.

### class `DataCard`

```python
class DataCard(name: 'str', total: 'int', kinds: 'Dict[str, int]' = <factory>, splits: 'SplitStats' = <factory>, sources: 'List[str]' = <factory>, flagged: 'List[str]' = <factory>, skipped: 'List[str]' = <factory>, est_target_tokens: 'int' = 0, contamination: 'List[str]' = <factory>, samples: 'Dict[str, Any]' = <factory>) -> None
```

A summary of a built dataset — the thing you read before training.

### class `Dataset`

```python
class Dataset(records: 'List[Record]', card: 'DataCard', skipped: 'List[str]' = <factory>) -> None
```

Records plus the data card that describes how they were made.

### class `EvalScore`

```python
class EvalScore(n: 'int' = 0, passed: 'int' = 0) -> None
```

EvalScore(n: 'int' = 0, passed: 'int' = 0)

### class `FineTuneJob`

```python
class FineTuneJob(name: 'str', data: 'Any', *, base: 'str' = 'auto', recipe: 'str' = 'sft', eval: 'Any' = None, target: 'str' = 'auto', holdout: 'float' = 0.2, val: 'float' = 0.0, seed: 'int' = 0, system: 'Optional[str]' = None, kind: 'Optional[str]' = None, prompt: 'Optional[str]' = None, response: 'Optional[str]' = None, train_on: 'Optional[Sequence[str]]' = None, max_chars: 'int' = 1500, hyperparams: 'Optional[Mapping[str, Any]]' = None, out: 'Any' = None) -> 'None'
```

A fine-tuning run: data + recipe + target, built into a portable bundle.

### class `HFBackend`

```python
class HFBackend()
```



### class `Hardware`

```python
class Hardware(platform: 'str', machine: 'str', python: 'str', memory_gb: 'Optional[float]' = None, gpu_name: 'Optional[str]' = None, vram_gb: 'Optional[float]' = None, accelerator: 'str' = 'cpu') -> None
```

Hardware(platform: 'str', machine: 'str', python: 'str', memory_gb: 'Optional[float]' = None, gpu_name: 'Optional[str]' = None, vram_gb: 'Optional[float]' = None, accelerator: 'str' = 'cpu')

### class `InstallError`

```python
class InstallError(...)
```

A needed dependency could not be installed.

### class `MLXBackend`

```python
class MLXBackend()
```



### class `ModelServer`

```python
class ModelServer(model: 'str', *, adapter: 'Optional[str]' = None, runtime: 'str' = 'auto', host: 'str' = '127.0.0.1', port: 'Optional[int]' = None, name: 'Optional[str]' = None, timeout: 'float' = 120.0, log_path: 'Optional[Any]' = None, extra_args: 'Sequence[str]' = (), command: 'Optional[Sequence[str]]' = None, env: 'Optional[Dict[str, str]]' = None) -> 'None'
```

A managed local OpenAI-compatible model server.

### class `Plan`

```python
class Plan(name: 'str', recipe: 'str', base: 'BaseModel', hardware: 'Hardware', candidates: 'List[BaseModel]', target: 'str', card: 'DataCard', est_minutes: 'Optional[float]' = None, bundle_dir: 'str' = '') -> None
```

Plan(name: 'str', recipe: 'str', base: 'BaseModel', hardware: 'Hardware', candidates: 'List[BaseModel]', target: 'str', card: 'DataCard', est_minutes: 'Optional[float]' = None, bundle_dir: 'str' = '')

### class `RenderedSample`

```python
class RenderedSample(id: 'str', kind: 'str', input_ids: 'List[int]' = <factory>, labels: 'List[int]' = <factory>) -> None
```

One tokenised record: inputs and target labels (masked with -100).

### class `Runner`

```python
class Runner()
```



### class `RunnerError`

```python
class RunnerError(...)
```

Unspecified run-time error.

### class `ScoreCard`

```python
class ScoreCard(base: 'EvalScore' = <factory>, tuned: 'EvalScore' = <factory>, fit: 'EvalScore' = <factory>, margin: 'float' = 0.0, promoted: 'bool' = False) -> None
```

ScoreCard(base: 'EvalScore' = <factory>, tuned: 'EvalScore' = <factory>, fit: 'EvalScore' = <factory>, margin: 'float' = 0.0, promoted: 'bool' = False)

### class `ServerError`

```python
class ServerError(...)
```

A local model server failed to start, become ready, or stop.

### class `SplitStats`

```python
class SplitStats(train: 'int' = 0, val: 'int' = 0, holdout: 'int' = 0) -> None
```

Row counts per split.

### class `SearchError`

```python
class SearchError(...)
```

A model search failed.

### class `DownloadError`

```python
class DownloadError(...)
```

A model download failed (missing repo, gated access, network).

### class `ExportError`

```python
class ExportError(...)
```

An export tool is missing or a conversion/quantisation step failed.

### class `LlamaTools`

```python
class LlamaTools(quantize: 'str', converter: 'str', server: 'Optional[str]' = None, version: 'str' = 'llama.cpp') -> None
```

LlamaTools(quantize: 'str', converter: 'str', server: 'Optional[str]' = None, version: 'str' = 'llama.cpp')

### class `Variant`

```python
class Variant(id: 'str', format: 'str', path: 'Optional[str]' = None, bits: 'Optional[int]' = None, group_size: 'Optional[int]' = None, size_bytes: 'Optional[int]' = None, devices: 'List[str]' = <factory>, runtimes: 'List[str]' = <factory>, tool: 'Optional[str]' = None, calibration: 'Optional[str]' = None, scorecard: 'Optional[Dict[str, Any]]' = None) -> None
```

Variant(id: 'str', format: 'str', path: 'Optional[str]' = None, bits: 'Optional[int]' = None, group_size: 'Optional[int]' = None, size_bytes: 'Optional[int]' = None, devices: 'List[str]' = <factory>, runtimes: 'List[str]' = <factory>, tool: 'Optional[str]' = None, calibration: 'Optional[str]' = None, scorecard: 'Optional[Dict[str, Any]]' = None)

## Constants and other names

- `CATALOG` — [BaseModel(id='Qwen/Qwen3-0.6B', params_b=0.6, context=32768, licence='Apache-2.0', notes='tiny task models; browser and
- `DEFAULT_HYPERPARAMS` — {'epochs': 2, 'learning_rate': 0.0002, 'rank': 16, 'alpha': 32, 'batch_size': 1, 'max_seq_len': 2048}
- `GGUF_QUANTS` — ('q4_k_m', 'q4_k_s', 'q4_0', 'q5_k_m', 'q5_k_s', 'q8_0')
- `IGNORE_INDEX` — -100
- `Judge` — typing.Callable[[str, str], typing.Any]
- `KINDS` — ('completion', 'conversation', 'text', 'trace', 'preference')
- `PACKAGE_TARGETS` — ('ollama', 'llamacpp', 'vllm', 'transformers', 'merged', 'wasm', 'in-process')
- `RECIPES` — ('sft', 'domain', 'dpo')
- `Record` — typing.Dict[str, typing.Any]
- `SPLITS` — ('train', 'val', 'holdout')
- `__version__` — '0.1.0'
