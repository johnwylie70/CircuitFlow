# Budgets

`Budget` is a small token/spend cap with reported usage accounting. Use it in
any flow, agent, harness or custom pipeline; the factory’s `budget_tokens=` and
its token-usage tally use the same primitive.

```python
from circuitflow import Budget, BudgetExceeded

budget = Budget(tokens=500_000)
budget.record({"input": 120, "output": 80})
budget.used          # 200
budget.remaining     # 499_800
budget.exceeded      # False

budget.check()       # raises BudgetExceeded once used >= tokens
budget.snapshot()    # {"cap": 500_000, "used": 200, "input": 120,
                     #  "output": 80, "exceeded": False}
```

`record(usage)` accepts the usage shapes the runtime produces —
`{"input", "output"}`, `{"prompt", "completion"}`, a `Usage` object with
`total_tokens`, or `{"inputTokens", "outputTokens"}`. Junk or zero usage
changes nothing and does not call a saver.

## Persistence

Pass `loader=` and `saver=` callables to persist the tally:

```python
state = {"input": 0, "output": 0}
budget = Budget(
    1_000_000,
    loader=lambda: dict(state),
    saver=lambda usage: state.update(usage),
)
```

`loader` runs lazily on first read; `saver` receives the new
`{"input", "output"}` snapshot after each non-zero record. A `saver` `OSError`
is swallowed so a failed persistence write never breaks a run (the in-memory
tally remains). Set `tokens=None` for an unlimited counter; changing `cap`
(or `tokens`) re-evaluates `exceeded`/`remaining` immediately.

## In a factory and model bindings

- `factory(budget_tokens=N)` stops claiming work once cumulative reported
  tokens reach `N`; the tally is persisted in the project config. Raise
  `plant.budget_tokens` to resume.
- A model binding’s `budget_tokens=` wraps that model in `BudgetModel`, which
  uses the same `Budget` primitive to count each reply’s total tokens and
  fails with `CircuitFlowError` before the next call once the cap is reached
  (documented in [Models](models.md)).

## Where to go next

- [Building your own pipeline](custom-pipelines.md) — compose budgets with worktrees, gates and stations
- [Evaluating your agent](evaluating-agents.md) — budget caps as a spend guardrail
- [Models](models.md) — binding-level budgets and costs
