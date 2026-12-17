# Recipes

Starting points to customize, not libraries: a recipe is a small
`factory(...)` declaration with the wiring for a known shape of work —
plant, queue, stations, gate — that you point at your project and adapt.
Copy one, rename things, run it. Each is plain Python; nothing is
generated around it.

| Recipe | Shape of work |
|---|---|
| [`triage_factory.py`](https://github.com/johnwylie70/CircuitFlow/blob/main/recipes/triage_factory.py) | one repo, ticket queue → plan/build/validate/review → human gate → release steps |
| [`qa_lab.py`](https://github.com/johnwylie70/CircuitFlow/blob/main/recipes/qa_lab.py) | validation-only plant: reviewers walk the protocol, verdicts ride the trail |
| [`release_train.py`](https://github.com/johnwylie70/CircuitFlow/blob/main/recipes/release_train.py) | several repos coordinated by the Fleet Manager, train sign-off at the end |
| [`spec_split.py`](https://github.com/johnwylie70/CircuitFlow/blob/main/recipes/spec_split.py) | specs on the board split into ordered child tickets, claimed in dependency order |

[The ticket's journey](journey.md) tells the story these declarations
automate; [Factory](factory.md) and [Fleet Manager](fleet.md) are the
references they lean on.

## Adding your own

A recipe earns its place when a team repeats it: declare it beside the
others with a docstring saying when to reach for it, and link it from the
table above.
