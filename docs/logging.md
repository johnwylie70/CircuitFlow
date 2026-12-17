# Logging

Silent by default. Turn it on in one line:

```python
from circuitflow import configure_logging

configure_logging("DEBUG")   # stderr: plant lifecycle, claims, gate holds,
                             # station finishes, retry verdicts, failures
```

Then run your factory or flow as usual — that is the whole API. The
variants below are separate boxes; pick the shape your setup wants.

To a file (add a filename):

```python
configure_logging("DEBUG", filename="factory.log")
```

From the environment only (no code change — e.g. in a container):

```bash
CIRCUITFLOW_LOG=INFO CIRCUITFLOW_LOG_FILE=/var/log/factory.log python my_factory.py
```

## JSON lines to stdout (containers, log shippers)

```python
import json
import logging
import sys

from circuitflow import configure_logging


class JsonFormatter(logging.Formatter):
    def format(self, record):
        return json.dumps({
            "ts": self.formatTime(record),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        })


handler = logging.StreamHandler(sys.stdout)
handler.setFormatter(JsonFormatter())
configure_logging("INFO", handlers=[handler])
```

## Into your database

Any `logging.Handler` plugs in — this one is complete and runnable:

```python
import logging
import sqlite3

from circuitflow import configure_logging

conn = sqlite3.connect("logs.db", check_same_thread=False)
conn.execute(
    "CREATE TABLE IF NOT EXISTS circuitflow_log "
    "(level TEXT, logger TEXT, message TEXT)"
)


class SqliteHandler(logging.Handler):
    def emit(self, record):
        conn.execute(
            "INSERT INTO circuitflow_log VALUES (?, ?, ?)",
            (record.levelname, record.name, record.getMessage()),
        )
        conn.commit()


configure_logging("INFO", handlers=[SqliteHandler()])
```

Swap the `emit` body for your database (Postgres, warehouse, whatever
you already run) — the seam is the handler, nothing else changes.

## To an event API

Stdlib only — POSTs each record to your ingest endpoint:

```python
import logging.handlers

from circuitflow import configure_logging

handler = logging.handlers.HTTPHandler(
    "logs.example.com", "/ingest", method="POST", secure=True
)
configure_logging("INFO", handlers=[handler])
```

## To your cloud (your SDK, your choice)

CircuitFlow needs none of these installed; if you already run one of
these stacks, its handler plugs into the same `handlers=` seam:

AWS CloudWatch — `pip install watchtower`:

```python
import watchtower

from circuitflow import configure_logging

configure_logging("INFO", handlers=[
    watchtower.CloudWatchLogHandler(log_group="circuitflow")])
```

Google Cloud Logging — `pip install google-cloud-logging`:

```python
from google.cloud import logging as gclogging
from google.cloud.logging.handlers import CloudLoggingHandler

from circuitflow import configure_logging

configure_logging("INFO", handlers=[
    CloudLoggingHandler(gclogging.Client())])
```

Azure Event Hubs — a small handler of your own over the SDK
(`pip install azure-eventhub`); the shape is the same `emit` seam as
the database example above:

```python
import logging

from azure.eventhub import EventHubProducerClient

from circuitflow import configure_logging


class EventHubHandler(logging.Handler):
    def __init__(self, conn_str, hub):
        super().__init__()
        self._client = EventHubProducerClient.from_connection_string(conn_str)

    def emit(self, record):
        with self._client.create_batch() as batch:
            batch.add(self.format(record))  # encode/set properties to taste
            self._client.send_batch(batch)


configure_logging("INFO", handlers=[EventHubHandler(cs, "circuitflow")])
```

Or skip `configure_logging` entirely — it is plain Python logging:

```python
import logging

logging.getLogger("circuitflow").addHandler(logging.StreamHandler())
logging.getLogger("circuitflow").setLevel(logging.DEBUG)
```

## OpenTelemetry, cloud and SIEM sinks

`handlers=` accepts any stdlib or third-party `logging.Handler`, so cloud and
SIEM log pipelines plug in without extra code:

```python
from circuitflow import configure_logging
from circuitflow.telemetry import otel_log_handler

configure_logging("INFO", handlers=[otel_log_handler(service_name="my-factory")])
# or swap in watchtower.CloudWatchLogHandler, google-cloud-logging,
# azure-eventhub, your Datadog/Splunk/Elastic handler, SysLogHandler, HTTPHandler...
```

`otel_log_handler` bridges `circuitflow` logs through OpenTelemetry
(`pip install circuitflow[otel]`, OTLP/HTTP exporter included). See
[Monitoring your first agent](monitoring-agents.md) and
[Integrations](integrations.md#logging-siem-and-cloud-log-sinks)
for the system matrix.

## Reference

`configure_logging(level=None, *, filename=None, stream=None, handlers=None)`
→ returns the `circuitflow` logger.

| Argument | Meaning |
|---|---|
| `level` | `DEBUG`/`INFO`/`WARNING`/`ERROR` name or int; default `$CIRCUITFLOW_LOG`, else `DEBUG` |
| `filename` | write to this file; default `$CIRCUITFLOW_LOG_FILE` |
| `stream` | write to this stream (stderr by default) |
| `handlers` | your own `logging.Handler` list, installed as-is (removed, never closed by us, on reconfigure) |

What is logged: plant lifecycle (claims, passes, gate dispositions,
spec splits), connection-cycle backoff, board actions, model/provider
failures, web-search refusals — ids, counts, provider names, truncated
error text. **Never** prompts, ticket notes, or credentials.

Run-level detail (per-node events) lives in run records instead —
see [In production](enterprise.md). The two compose: records answer
"what did that run do", logs narrate "what is the plant doing now".
