"""Dialect plugins and adapters. Each dialect: detect(), read() -> Flow,
write() -> file patch (write may be None = view-only canvas).

Priority (market-grounded): langgraph first, haystack second (same builder
shape), pydantic-ai near-native; llamaindex/langchain partial; crewai/autogen
read-only. Extras stay one-per-dependency-family so generated projects list
only what they use.
"""
