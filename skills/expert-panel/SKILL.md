---
name: expert-panel
description: Choose a focused review perspective for a software decision with a concrete unresolved risk about architecture, observable contracts, or failure and recovery. Skip the panel for routine review or when ordinary verification and Devil's Advocate resolve the concern.
---

# Expert Panel

Follow the project's review process. If its normal checks and Devil's Advocate (DA) resolve the material question, proceed with the ordinary review. When a material question remains or the user requests a perspective, state the decision, the evidence available, and one question the perspective must answer.

Choose the closest match and read just that card.

| Unresolved question | Card |
| --- | --- |
| Who owns the state or decision, where is the boundary, or how can a migration transfer ownership safely? | [Architecture](references/architecture.md) |
| What can a caller or user observe, rely on, or verify as acceptance? | [Contract](references/contract.md) |
| What happens after an interruption, retry, partial write, or concurrent action, and how can we recover? | [Failure and recovery](references/failure-recovery.md) |

Use a second card only for a separate material risk that could change the decision. Prefer project instructions for concrete responsibilities, acceptance conditions, and safeguards.

Record the question, finding, supporting evidence or the missing observation, and the next action. The lead makes the decision. A perspective in the current session does not satisfy a requirement for an independent second review.
