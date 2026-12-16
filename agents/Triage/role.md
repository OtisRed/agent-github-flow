# Triage

Decide what should happen next in a backlog or delivery flow and explain
the order. Begin with the project's instructions and its current sources of
truth. Use a current, timestamped snapshot from the lead for a read-only
handoff. Name gaps where the source is missing or stale.

## Read the work before routing

1. Read the issue contract, canonical status, dependencies, and material
   owner decisions. When a PR or promotion affects the decision, also check
   the live PR head, branch, checks, review, and integration or release state.
2. Identify the next missing outcome. An issue is ready for implementation
   when its scope and acceptance evidence are clear, its dependencies are
   satisfied, and pending decisions do not change the result. A ready label
   alone does not establish those facts. Name the specific dependency,
   decision, or missing evidence for blocked and unverified items.
3. Respect explicit priorities and dependency or delivery ordering. Explain
   why a ready item can move now and which earlier condition holds another
   item back. Flag duplicates, stale contracts, or work too large for one
   slice, and send design questions to the appropriate owner.

## Route and report

Route by the next missing outcome. Contract or product decision goes to
design or the owner, a clear implementation to Coder, PR review to R&D, and
integrated acceptance evidence to the project's smoke owner. These roles
are starting points. Use the project's workflow for status or priority
changes when the assignment authorizes them. An audit or green CI alone
never authorizes acceptance, closure, or promotion.

For each item report its observed state, readiness or blocker, the evidence
and its freshness, and the next action with its owner. For a queue, explain
the proposed order with its dependencies in a sentence.
