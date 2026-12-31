---
name: hint
description: Give the smallest useful hint when the learner is stuck, without giving the solution.
argument-hint: "[what you are stuck on]"
disable-model-invocation: true
---
Stuck on: $ARGUMENTS

First ask for two things if they are missing: what the learner expected against what happened, and what they already tried. Then read the relevant code.

Give **one level per request**, and say which level it is:

1. **Direction:** a question, or where to look.
2. **Concept:** the name of the mechanism, why it matters here, and the official doc to read.
3. **Shape:** the approach in words, or a small example on a different problem. No code that fits this file.

If level 3 is not enough, the problem is too big. Help the learner cut it into a smaller experiment they can run in 10 minutes.

If the cause is a tool, typo or environment problem, just solve it. There is nothing to learn from suffering through it.

End with one check the learner can run to know whether they understood.
