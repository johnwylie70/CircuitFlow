# Procedures

> [Docs](README.md) · [Tutorial](tutorial.md) · [API](api.md) · [Models](models.md) · [Agents](agents.md) · [Harness](harness.md) · [Knowledge](knowledge.md) · [Procedures](procedures.md) · [Flows](flows.md) · [Factory](factory.md) · [Board](board.md) · [Issues](issues.md)


A procedure is a named sub-flow an agent can call. On the canvas it is a named
Start with a description and a parameter schema; in a file it is a function
marked `@proc`, in the same module as the agent.

```python
from circuitflow import agent, proc

@proc(description="Look up an order by its ID. Use when the user mentions an order number.")
def lookup_order(orderId: str) -> dict:
    return orders.get(orderId)

@agent(model="default")
def support(ticket: dict) -> str:
    'Answer the customer. Use proc_lookup_order for order questions.'
```

Every `@agent` in the module sees `proc_lookup_order`, with the description the
model reads and the parameter schema from the signature. There is nothing to
register and no wiring — the canvas behaves the same way.

## The description is the contract

The model decides *when* to call, not how it works. Write the trigger:

- Good: "Look up an order by its ID. Use when the user mentions an order number or asks about a delivery."
- Poor: "Helper function."

The schema matters as much as the description. Without typed arguments, models
tend to send empty ones.

## An explicit schema

When the function signature is not the shape you want the model to fill in,
supply the JSON Schema directly — this is the canvas's Parameters Schema:

```python
@proc(
    name="lookup_order",
    description="Look up an order by its ID.",
    parameters={
        "type": "object",
        "properties": {
            "orderId": {"type": "string", "description": "The order identifier"},
            "includeItems": {"type": "boolean", "description": "Include line items"},
        },
        "required": ["orderId"],
    },
)
def lookup_order(orderId, includeItems=False):
    ...
```

## Calling one from code

In a code node the call is just a function call — the `runSubFlow` equivalent,
without a registry:

```python
order = lookup_order(orderId="ABC123")
```

## Opting out

```python
@agent(model="default", procs=False)
def support(ticket: dict) -> str: ...
```

Useful when a module holds procedures for one agent and a second agent must not
see them.

## Designing them

- **One procedure, one job.** "Look up the order AND email the customer" is hard
  for a model to reason about; split it and let the agent orchestrate.
- **Keep them deterministic.** Use an agent inside a procedure only when the
  procedure genuinely needs judgement.
- **Return values the model can use.** A dict becomes JSON in the tool result;
  a sentence becomes prose.
