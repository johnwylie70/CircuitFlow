"""circuitflow core — the language and the machinery.

Structure lives in the user's Python file; this package parses it, projects
it, patches it and runs it. Pure standard library: nothing here may import a
third-party package.

Design contracts (see the plan doc in Circuitry):
- The Python file is the artifact of record. The canvas is a projection that
  PATCHES, never regenerates.
- parse → patch → re-parse must yield an identical graph model (the invariant
  test every writer is held to).
- Every statement in a flow body gets a node id, so runs light up truthfully.
"""
