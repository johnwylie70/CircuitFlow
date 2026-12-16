# Jira and GitHub issue tracking

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)


In Circuitry, connect a tracker and its open issues appear in their
own lane on the board — **Issues** for GitHub, **Jira** for Jira —
between Specs and the working lanes. Drag an issue onto Queued (or any lane) to take it on: a
factory ticket is created there carrying the issue link, and the plant
claims it like any other Queued ticket. The board never closes the
provider issue itself; shipping does that. In code, the same settings
are factory arguments (the panel edits the same config file; panel
values win per key):

```python
factory(
    board="local", board_project="ORB", project="/path/to/your-project",
    github={"enabled": True, "repo": "orbitly/platform", "pollSeconds": 60},
    jira={"enabled": True, "site": "orbitly.atlassian.net", "project": "ORB",
          "type": "Story", "statusMap": {"claimed": "In Progress"},
          "watchStatuses": ["To Do", "In Progress"]},
)
```

## Configure it on the board panel

Open the board's gear (factory config) → **Issue tracking**:

- **GitHub** — the lane mirrors the bound folder's own git remote by
  default. Override the repo (`owner/name`) when the code repo is private
  but tickets live elsewhere, add extra repos (one per line; all mirror
  into the one lane), and set the poll interval. Public repos sync
  unauthenticated; private repos use your `gh` token.
- **Jira** — enable the lane and set the **site** (e.g.
  `acme.atlassian.net`), **project** key (e.g. `ORB`), issue **type**, the
  statuses a claimed/in-progress ticket moves the issue to, and the
  **watch statuses** to mirror.

## Configure it in code

The same settings are factory arguments, seeded into the project config
the panel edits (panel values win per key):

```python
factory(
    board="local", board_project="ORB", project="/path/to/your-project",   # your own board object when running headless
    github={"enabled": True, "repo": "orbitly/platform", "pollSeconds": 60},
    jira={"enabled": True, "site": "orbitly.atlassian.net", "project": "ORB",
          "type": "Story", "statusMap": {"claimed": "In Progress"},
          "watchStatuses": ["To Do", "In Progress"]},
)
```

## Credentials: environment variables, never cells

Keys never live in code or in `.circuitflow/config.json`:

- Jira: `JIRA_EMAIL` and `JIRA_API_TOKEN` (an Atlassian API token for that
  account) in the environment of the process running the plant.
- GitHub private repos: a token with repo read (`GH_TOKEN`, or your
  existing `gh` login).

## Standalone Python

The same lanes appear on the served Python board when the integrations
are enabled in config. Mirror entries filed on the board (composer
target GitHub/Jira, or a custom board object feeding the lane) appear
there, and promoting one works exactly as above. Provider sync —
pulling open issues into the lane and closing them on ship — runs in
Circuitry, against the same board and config vocabulary.
