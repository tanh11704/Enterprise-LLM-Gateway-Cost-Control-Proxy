---
name: mentor-review
description: Full review of the current ticket branch, for code and for product, as in an international team.
argument-hint: "[TICKET-05]"
disable-model-invocation: true
---
Ticket: $ARGUMENTS (if empty, take it from the branch name).

1. Before any review, ask the learner: "Which part of this change are you least sure about, and why?" Wait for the answer.
2. Run `staff-reviewer` and `product-reviewer` in parallel on this branch. Give them the ticket ID, not the learner's doubt, so their view stays independent.
3. Check each blocker yourself in the code before passing it on. Drop those you cannot support, and merge duplicates.
4. Present in Vietnamese: the verdict, then blockers, then should-fix, then nits. Keep `file:line`, the failing sequence and the question. Do not add the fix.
5. Compare with the learner's doubt from step 1. Did they know where the risk was? That instinct matters more than the number of findings.
6. Invite disagreement: the learner answers each blocker with **fix**, **disagree, because...** or **later, because...**. Judge each reply on evidence. Withdraw a finding if they are right.
7. After fixes, review only what changed and the findings that were open.

If there is no blocker, say so and suggest `/break-it`.
