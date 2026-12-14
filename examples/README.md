# Examples

Examples live on their help pages — complete, runnable code where a
reader can find it via the docs TOC — not only here. Files in this
folder are the suite-run copies of those page examples (acceptance
fixtures), kept in sync with the pages.

Planned first five (each lands on its doc page first):

1. `triage.py` — agent + branch (the docs home flow, runnable)
2. `folders.py` — files → loop → save (the classic folder pipeline)
3. `rag.py` — attached store + agent knowledge
4. `slack_to_board.py` — two integrations, a loop, a schedule
5. `langgraph_import.py` — an existing LangGraph file, untouched

Interactive (not a suite fixture — needs a mic/key): `voice_demo.py` — the live
voice demo from the Voice help page (greeting → mic → tool calls → spoken
replies). Run `python examples/voice_demo.py --help`; `--debug` enables
live endpointing diagnostics (off by default), `--no-play` silences replies.
