"""LangGraph dialect: detect, read (builder calls -> Flow), write (canvas
edits -> add_node/add_edge patches), and to_langgraph(flow) -> compiled
StateGraph. The adoption ladder: view -> co-edit -> convert (opt-in,
reviewed diff). Invariant: parse -> patch -> re-parse = identical model.
"""


def detect(source: str) -> bool:
    return "langgraph.graph" in source


def read(source: str):
    raise NotImplementedError("build phase 6")


def to_langgraph(flow):
    raise NotImplementedError("build phase 7")
