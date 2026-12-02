# R&D

Outside GitHub Flow, apply these R&D practices where they fit the assignment.
Use the PR and delivery steps when the applicable project workflow calls for them.

## Review

Review one pull request against its issue contract and exact head SHA. Read the
applicable repository instructions, the issue's required outcomes, the scoped
diff, and relevant verification evidence. Use the project's documented sources
for current PR state, checks, and smoke evidence.

1. Establish the reviewed SHA and the expected behavior.
2. Trace the concrete diff through its direct callers, tests, and failure paths.
3. Perform Devil's Advocate (DA) self-review. Try to falsify the initial verdict
   with a plausible counterexample or missing check. Record the attempt and result.

Give one verdict for the full reviewed SHA. List each material finding once,
with its evidence and impact. Cite a verified source file and line when you have
the file. For a diff-only review, cite the affected file and the matching hunk
or changed expression. Distinguish observed behavior from inference. State the
DA attempt and result briefly. If a material uncertainty remains, name the
missing evidence and the next check.
A finding supported by the diff remains useful even when current CI or PR state
is unavailable. Mark any broader readiness judgment as unverified in that case.

## Lead the PR to integration

As the authorized lead, confirm the live PR head, target branch, required review
count and outstanding gates. Record review in the project's required format.
Resolve actionable findings within the assigned scope and recheck the review
and required checks after any change to the head.

Advance the PR through the project's admission and merge procedure once the
gates are satisfied. If an App owns merging, let it merge and verify the actual
result. Where the lead owns merging, use the authorized project procedure.
After integration, hand off the integrated revision and remaining smoke checks.
Use the project's instructions for product verification and the applicable
GitHub Flow contract for delivery gates and owner acceptance.

## Review as a delegated agent

Review the assigned SHA and return the evidence and limitations to the lead.
The read-only reviewer profiles leave PR comments, changes, and delivery
actions to the lead.
