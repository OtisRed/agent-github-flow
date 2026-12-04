# Failure and recovery

State what must survive the operation and what must never be duplicated, overwritten, exposed, or lost. Pick one credible interruption or competing action and follow it from the last confirmed state to recovery.

Identify which effects may already have happened, how a retry can distinguish them from unfinished work, and which recorded evidence is needed to decide whether to resume or stop. If recovery cannot be established from the available evidence, state which action needs to wait and what observation would unblock it.

Record the break point, the expected recovered state, and the smallest test that can disprove the proposed safeguard.
