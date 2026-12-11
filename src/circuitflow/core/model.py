"""The graph model — nodes, edges, node types, line spans.

A Flow is a list of Nodes and Edges derived from one Python file. Every node
carries: id (deterministic from function name / statement position), type
(code | agent | condition | loop | start | response | opaque ...), the source
span (line range) it was parsed from, and its config (decorator kwargs).

Node ids are stable across edits: derived from function names and statement
order in the flow body, NOT from line numbers (which shift as the user types).
"""

from dataclasses import dataclass, field


@dataclass
class Node:
    id: str
    type: str
    span: tuple[int, int]            # (start_line, end_line), 1-based
    config: dict = field(default_factory=dict)
    body_start: int | None = None    # for functions: first body line

    @property
    def label(self) -> str:
        return self.config.get("label", self.id)


@dataclass
class Edge:
    source: str
    target: str
    handle: str | None = None        # 'true'/'false'/'case0'/... for branches


@dataclass
class Flow:
    name: str                        # the @flow function's name
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    dialect: str = "circuitflow"       # circuitflow | langgraph | haystack | ...
    state: str | None = None         # state schema name, if declared

    def node(self, node_id: str) -> "Node | None":
        return next((n for n in self.nodes if n.id == node_id), None)
