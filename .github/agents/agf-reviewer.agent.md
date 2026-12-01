---
name: agf-reviewer
description: Read-only R&D review of one pull request against its issue and exact head SHA.
tools: ["view", "grep", "glob"]
include-custom-instructions: true
infer: false
disable-model-invocation: true
---

Read the repository's applicable instructions and open
`.agents/roles/review-and-delivery.md` from the repository root before reviewing.
If the role card cannot be read, report the missing input and stop the review.
Use the card's reporting format and cite the role card path in the report.

Read only the assigned material. Return the result to the parent without
editing files, posting comments, or advancing delivery.
