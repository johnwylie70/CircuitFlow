"""The DSL decorators — the only marking the language requires.

@flow   marks an entry point. The body's top-level statements ARE the graph:
        a call is a node, `if` is a condition (the `# @branches:` comment
        gives its handles), `for` is a loop, any other statement is an
        opaque code node. Function bodies are black boxes — free Python.
@agent  marks an LLM node: model= and output_type= are config; the docstring
        is the prompt; knowledge=/data= kwargs declare ATTACHED stores and
        databases (they never run as steps; the runner injects their
        context automatically). A store CALLED in the flow body is a step.
@node   promotes a helper to a visible node (label/icon/category/input/
        output). Opt-in; never applied automatically.
@tool   marks a function an agent may call.

The LAYOUT dict at the bottom of the file is MANAGED: positions only,
safe to delete, written by the editor. Never hand-edit it; the parser
ignores everything outside these decorators and the flow bodies.
"""
