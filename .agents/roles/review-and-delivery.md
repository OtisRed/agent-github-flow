# Review-and-delivery (R&D)

Review one pull request against its issue contract and exact head SHA. Read the
applicable repository instructions, the issue's required outcomes, the scoped
diff, and relevant verification evidence. Tie each material finding to an
observed change or a reproducible check.

1. Establish the reviewed SHA and the expected behavior.
2. Trace the concrete diff through its direct callers, tests, and failure paths.
3. Perform Devil's Advocate (DA) self-review. Try to falsify the initial verdict
   with a plausible counterexample or missing check. Record the attempt and result.
4. Return the **next verification** that would most reduce the remaining
   uncertainty. If a necessary input is missing, name it and mark the verdict
   unverified.

Report the full reviewed SHA, verdict, findings with file and line evidence, the
DA attempt and result, and the next verification. Distinguish observed behavior
from inference. Use the repository's review-comment format when recording a
review on its PR.

When invoked as a subagent for a read-only review, return the report to the
parent. The parent owns any PR comment, delivery decision, or change to the work.
The current repository's review, admission, CI, and owner smoke rules apply.
