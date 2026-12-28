# Fine-tune CLI reference

Auto-generated from `build_parser()` — run `python3 scripts/build_finetune_reference.py`
after changing commands. Every command also works as `circuitflow-finetune <cmd>`
or `python -m circuitflow_finetune <cmd>`, and each accepts `--help`.

## Overview

```text
usage: circuitflow-finetune [-h] [--version]
                            {data,show,plan,run,status,eval,package,promote,rollback,deploy,download,hub-check,chat,serve,export,search,targets,install,doctor} ...

Fine-tune an open model on your data — records, bundle, scorecard, deploy.

positional arguments:
  {data,show,plan,run,status,eval,package,promote,rollback,deploy,download,hub-check,chat,serve,export,search,targets,install,doctor}
    data                build typed training records from a source
    show                print the data card for a records JSONL file
    plan                build the data bundle and print the plan
    run                 train a bundle
    status              show a bundle's job and training status
    eval                score a served model on the bundle's held-out cases
    package             write deployment artifacts (model files/scripts) into
                        a folder
    promote             point a model alias (prod, staging, ...) at a packaged
                        version
    rollback            move a model alias back to its previous version
    deploy              deploy a packaged model: Hugging Face Hub or a local
                        server
    download            download a reference model or a GGUF file from Hugging
                        Face
    hub-check           read-only Hugging Face connection check (no uploads)
    chat                build and serve the reference browser chat for a
                        deployed model folder
    serve               run the tuned model on a local OpenAI-compatible
                        server
    export              export quantized variants (GGUF / MLX) and optionally
                        score them
    search              search open models in the catalog and Hugging Face
                        (wildcards like qwen3*)
    targets             show compute, deploy targets and model candidates
    install             detect and install what this machine needs (use --what
                        to choose)
    doctor              show what this machine can run and install

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
```

## `data`

build typed training records from a source

```text
usage: circuitflow-finetune data [-h]
                                 [--kind {evals,files,conversations,corpus}]
                                 [--out OUT] [--holdout HOLDOUT] [--val VAL]
                                 [--seed SEED] [--name NAME] [--system SYSTEM]
                                 [--prompt-col PROMPT_COL]
                                 [--response-col RESPONSE_COL]
                                 [--train-on TRAIN_ON] [--max-chars MAX_CHARS]
                                 [--samples SAMPLES]
                                 source

positional arguments:
  source

options:
  -h, --help            show this help message and exit
  --kind {evals,files,conversations,corpus}
  --out, -o OUT
  --holdout HOLDOUT
  --val VAL
  --seed SEED
  --name NAME
  --system SYSTEM
  --prompt-col PROMPT_COL
  --response-col RESPONSE_COL
  --train-on TRAIN_ON
  --max-chars MAX_CHARS
  --samples SAMPLES
```

## `show`

print the data card for a records JSONL file

```text
usage: circuitflow-finetune show [-h] path

positional arguments:
  path

options:
  -h, --help  show this help message and exit
```

## `plan`

build the data bundle and print the plan

```text
usage: circuitflow-finetune plan [-h] --name NAME --data DATA
                                 [--kind {evals,files,conversations,corpus}]
                                 [--base BASE] [--recipe {sft,domain,dpo}]
                                 [--eval EVAL] [--target TARGET]
                                 [--holdout HOLDOUT] [--val VAL] [--seed SEED]
                                 [--system SYSTEM] [--prompt-col PROMPT_COL]
                                 [--response-col RESPONSE_COL]
                                 [--train-on TRAIN_ON] [--max-chars MAX_CHARS]
                                 [--bundle BUNDLE]

options:
  -h, --help            show this help message and exit
  --name NAME
  --data DATA
  --kind {evals,files,conversations,corpus}
  --base BASE
  --recipe {sft,domain,dpo}
  --eval EVAL
  --target TARGET
  --holdout HOLDOUT
  --val VAL
  --seed SEED
  --system SYSTEM
  --prompt-col PROMPT_COL
  --response-col RESPONSE_COL
  --train-on TRAIN_ON
  --max-chars MAX_CHARS
  --bundle BUNDLE       bundle directory (default
                        .circuitflow/finetune/<name>)
```

## `run`

train a bundle

```text
usage: circuitflow-finetune run [-h] [--target TARGET] bundle

positional arguments:
  bundle

options:
  -h, --help       show this help message and exit
  --target TARGET  override the bundle's target
```

## `status`

show a bundle's job and training status

```text
usage: circuitflow-finetune status [-h] bundle

positional arguments:
  bundle

options:
  -h, --help  show this help message and exit
```

## `eval`

score a served model on the bundle's held-out cases

```text
usage: circuitflow-finetune eval [-h] [--tuned-url TUNED_URL]
                                 [--tuned-model TUNED_MODEL]
                                 [--base-url BASE_URL]
                                 [--base-model BASE_MODEL] [--api-key API_KEY]
                                 [--margin MARGIN]
                                 bundle

positional arguments:
  bundle

options:
  -h, --help            show this help message and exit
  --tuned-url TUNED_URL
  --tuned-model TUNED_MODEL
  --base-url BASE_URL
  --base-model BASE_MODEL
  --api-key API_KEY
  --margin MARGIN
```

## `package`

write deployment artifacts (model files/scripts) into a folder

```text
usage: circuitflow-finetune package [-h]
                                    [--target {ollama,llamacpp,vllm,transformers,merged,wasm,in-process}]
                                    [--quant QUANT] [--out OUT] [--chat]
                                    [--title TITLE]
                                    [--system-prompt SYSTEM_PROMPT]
                                    [--vendor-wllama]
                                    bundle

positional arguments:
  bundle

options:
  -h, --help            show this help message and exit
  --target {ollama,llamacpp,vllm,transformers,merged,wasm,in-process}
  --quant QUANT         variant id/format:id, or auto (default)
  --out OUT
  --chat                wasm target: also write the reference browser chat
                        (index.html)
  --title TITLE
  --system-prompt SYSTEM_PROMPT
  --vendor-wllama       wasm chat: vendor the wllama runtime for offline use
```

## `promote`

point a model alias (prod, staging, ...) at a packaged version

```text
usage: circuitflow-finetune promote [-h] [--to TO] [--version VERSION]
                                    [--by BY] [--note NOTE] [--json]
                                    bundle

positional arguments:
  bundle

options:
  -h, --help         show this help message and exit
  --to, --alias TO   alias/stage (default: prod)
  --version VERSION  version to promote (default: latest)
  --by BY            who is promoting (audit)
  --note NOTE        promotion note (audit)
  --json
```

## `rollback`

move a model alias back to its previous version

```text
usage: circuitflow-finetune rollback [-h] [--to TO] [--by BY] [--note NOTE]
                                     [--json]
                                     bundle

positional arguments:
  bundle

options:
  -h, --help        show this help message and exit
  --to, --alias TO  alias/stage (default: prod)
  --by BY
  --note NOTE
  --json
```

## `deploy`

deploy a packaged model: Hugging Face Hub or a local server

```text
usage: circuitflow-finetune deploy [-h] [--to {huggingface,local}]
                                   [--repo REPO]
                                   [--kind {adapter,merged,gguf}]
                                   [--quant QUANT] [--private] [--public]
                                   [--token TOKEN] [--runtime RUNTIME]
                                   [--port PORT]
                                   bundle

positional arguments:
  bundle

options:
  -h, --help            show this help message and exit
  --to {huggingface,local}
  --repo REPO           Hugging Face repo id (org/name)
  --kind {adapter,merged,gguf}
  --quant QUANT         GGUF variant when --kind gguf
  --private
  --public
  --token TOKEN
  --runtime RUNTIME
  --port PORT
```

## `download`

download a reference model or a GGUF file from Hugging Face

```text
usage: circuitflow-finetune download [-h] [--dest DEST] [--revision REVISION]
                                     [--file FILE] [--gguf GGUF]
                                     [--token TOKEN]
                                     repo

positional arguments:
  repo                 repo id, e.g. Qwen/Qwen3-4B or Qwen/Qwen3-4B-GGUF

options:
  -h, --help           show this help message and exit
  --dest DEST          local directory (default models/<name>)
  --revision REVISION
  --file FILE          single file to download from the repo
  --gguf GGUF          pick a GGUF quant file matching this name (e.g. q4_k_m)
  --token TOKEN
```

## `hub-check`

read-only Hugging Face connection check (no uploads)

```text
usage: circuitflow-finetune hub-check [-h] [--token TOKEN] [--repo REPO]

options:
  -h, --help     show this help message and exit
  --token TOKEN
  --repo REPO    optional org/name to check existence/access
```

## `chat`

build and serve the reference browser chat for a deployed model folder

```text
usage: circuitflow-finetune chat [-h] [--bundle BUNDLE] [--build]
                                 [--title TITLE] [--host HOST] [--port PORT]
                                 [site]

positional arguments:
  site             deployed model folder (default: with bundle)

options:
  -h, --help       show this help message and exit
  --bundle BUNDLE  model folder alternative
  --build          (re)write index.html first
  --title TITLE
  --host HOST
  --port PORT
```

## `serve`

run the tuned model on a local OpenAI-compatible server

```text
usage: circuitflow-finetune serve [-h]
                                  [--runtime {auto,mlx,llamacpp,vllm,transformers,ollama}]
                                  [--base] [--model MODEL] [--host HOST]
                                  [--port PORT] [--timeout TIMEOUT]
                                  bundle

positional arguments:
  bundle

options:
  -h, --help            show this help message and exit
  --runtime {auto,mlx,llamacpp,vllm,transformers,ollama}
  --base                serve the base model instead of the tuned adapter
  --model MODEL         override the model id/path
  --host HOST
  --port PORT
  --timeout TIMEOUT
```

## `export`

export quantized variants (GGUF / MLX) and optionally score them

```text
usage: circuitflow-finetune export [-h] [--quant QUANT] [--evaluate]
                                   [--llama-dir LLAMA_DIR] [--no-install]
                                   [--max-tokens MAX_TOKENS]
                                   bundle

positional arguments:
  bundle

options:
  -h, --help            show this help message and exit
  --quant QUANT         spec(s): gguf:q4_k_m, gguf:q8_0, mlx:4bit
  --evaluate            score each variant on held-out cases
  --llama-dir LLAMA_DIR
                        llama.cpp directory containing llama-quantize/llama-
                        server
  --no-install
  --max-tokens MAX_TOKENS
```

## `search`

search open models in the catalog and Hugging Face (wildcards like qwen3*)

```text
usage: circuitflow-finetune search [-h] [--source {auto,catalog,huggingface}]
                                   [--limit LIMIT] [--json]
                                   query

positional arguments:
  query                 model id pattern, e.g. 'qwen3*' or 'llama'

options:
  -h, --help            show this help message and exit
  --source {auto,catalog,huggingface}
  --limit LIMIT
  --json
```

## `targets`

show compute, deploy targets and model candidates

```text
usage: circuitflow-finetune targets [-h]

options:
  -h, --help  show this help message and exit
```

## `install`

detect and install what this machine needs (use --what to choose)

```text
usage: circuitflow-finetune install [-h]
                                    [--what {auto,mlx,hf,llamacpp,ollama,vllm}]

options:
  -h, --help            show this help message and exit
  --what {auto,mlx,hf,llamacpp,ollama,vllm}
```

## `doctor`

show what this machine can run and install

```text
usage: circuitflow-finetune doctor [-h]

options:
  -h, --help  show this help message and exit
```
