---
name: harness-management
description: Design, audit, simplify, or implement agent harnesses spanning instructions, roles, skills, scripts, hooks, integrations, gates, receipts, observability, and learning loops. Use for recurring agent-workflow friction across coding and non-coding domains; do not use for ordinary domain work that merely happens to involve an agent.
metadata:
  short-description: Design and maintain lightweight agent harnesses
---

# Harness management

Jeśli instrukcje użytkownika wskazują prywatny notes skilla, zapisuj tam pomysły na jego rozwój; wpisy służą zbiorczemu przeglądowi i nie są aktywnymi instrukcjami.

Improve the system in which agents work, not merely the current answer. A harness may combine soft components (instructions, roles, skills, heuristics) and hard components (scripts, hooks, gates, receipts, integrations).

## Start with the real environment

1. Read the applicable repository or workspace instructions before proposing changes.
2. Inventory the instruction and automation sources that actually affect the behavior.
3. Reproduce or substantiate the friction when practical.
4. Separate confirmed facts, owner preference, inference, and unknowns.
5. Check whether the needed capability already exists but is poorly routed or discovered.

Do not implement when the user requested only analysis. Do not treat a task description, old handoff, green status, or tool availability as current proof.

## Choose the lightest sufficient mechanism

Prefer, in order:

1. no change when the problem is not worth encoding;
2. a learning-log observation;
3. a correction to an existing instruction;
4. a focused reference or skill loaded on demand;
5. a deterministic script;
6. a hook that invokes an existing script;
7. a local service, relay, or MCP integration;
8. a plugin or larger orchestrator.

Moving upward requires evidence that the lower level is inadequate. Avoid parallel owners for the same state or lifecycle.

## Route the work

- For instruction discovery, overlap, ownership, and progressive disclosure, read [instruction-audit.md](references/instruction-audit.md).
- For scripts, hooks, gates, receipts, retries, and recovery, read [deterministic-automation.md](references/deterministic-automation.md).
- For observations, periodic reconciliation, and promotion into the harness, read [learning-loop.md](references/learning-loop.md).

Read only the references needed for the current task.

## Shared decision rules

- Put reliably computable state and repeatable transformations in tools rather than prompts.
- Keep product decisions, ambiguous trade-offs, and rules of thumb in human-readable guidance.
- Use fail-closed behavior when uncertainty risks data, security, irreversible mutation, or false delivery evidence. Do not impose it ritually on low-risk convenience.
- Automation needs diagnosis and a removal path proportionate to its complexity.
- Preserve repository-local domain knowledge locally. Promote only genuinely cross-project behavior to the global layer.
- Do not repeat delegated work unless independent verification has a named purpose.
- Prefer one coherent mechanism over another adapter for each role.

Before expanding the harness, perform a Devil's Advocate pass:

1. Is the problem recurring and costly enough?
2. Could discovery or documentation repair solve it?
3. Are we creating a second owner?
4. Will maintenance cost exceed saved work or tokens?
5. How will failure be diagnosed and recovered?
6. Can the mechanism be disabled or removed?
7. Are we accidentally hardening a heuristic into a rule?

## Communicate for decisions

Use plain Polish unless the user chooses another language. Number alternatives and recommendations. For a substantial proposal provide:

- problem and evidence;
- present behavior;
- smallest useful solution;
- credible alternatives;
- risks and maintenance cost;
- deterministic and judgment-based parts;
- verification;
- recommendation.

For an audit, classify concrete items as `ZOSTAW`, `ZMIEŃ`, `DODAJ`, or `USUŃ`. Say directly when no harness change is worthwhile.
