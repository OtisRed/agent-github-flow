# Deterministic automation

Use this reference when recurring agent reasoning can be replaced with a script, hook, gate, receipt, queue, relay, or integration.

## When code is justified

Automate when the operation is sufficiently repeatable and at least one applies:

- state can be computed unambiguously;
- manual execution is error-prone;
- rediscovery consumes meaningful tokens or time;
- several roles need the same answer;
- a transition needs auditable evidence;
- recovery after interruption matters.

Do not automate a speculative future workflow or encode an unresolved product decision.

## Proportional contract

Choose only the properties warranted by risk:

- explicit inputs and bounded, machine-readable output;
- read-only inspection or plan mode before mutation;
- stable result and error codes;
- exact identity of the state evaluated when freshness matters;
- idempotency for repeatable writes;
- atomic state changes or a recoverable receipt for multi-step writes;
- timeout and retry semantics that distinguish unknown from failed;
- privacy-safe diagnostics;
- contract tests for important invariants;
- an operator-facing recovery or removal path.

Not every helper needs a service, queue, receipt, or full recovery protocol. A small read-only script can remain a small script.

## Integration boundary

Instructions should say when and why to run the tool and how to interpret its result. The tool should calculate facts and enforce invariants. Do not duplicate its algorithm in prose.

Verify the narrow behavior first, then realistic integration. Report what actually ran. A successful process launch is not proof of the intended result.
