"""Run the flow's REAL code; observe it. 'Python is the engine, the core is
the observer' — never a re-written copy of the user's logic.

- Import the module, call the @flow function in the sandbox.
- A trace hook (sys.monitoring on 3.12+, fallback sys.settrace) maps line
  spans → node ids and emits status events:
    {nodeId, status: running|done|error, output, startedAt}
- stop() raises FlowCancelled at the next line boundary; breakpoints and
  step-through ride the same hook.
- Attached stores/db (agent kwargs) inject context automatically (agentctx);
  prompt_ref= values are resolved by the HOST and snapshotted on export.
- The canvas's own executor stays untouched: it runs pure canvas workflows.
  This runner serves flows WITH a Python source.
"""

EVENT_STATUSES = ("running", "done", "error", "skipped")


class FlowCancelled(Exception):
    """Raised from the trace hook when stop() is requested."""


def run(flow_module, entry: str, args: tuple = (), on_event=None):
    """Run one @flow function with tracing. Build phase 4."""
    raise NotImplementedError("build phase 4")
