---
name: break-it
description: Break the feature on purpose, compare with a prediction and write down the result.
argument-hint: "[TICKET-06]"
disable-model-invocation: true
---
Target: $ARGUMENTS (default: the open ticket).

1. Ask `sre-breaker` for three experiments.
2. Show the first one **without** any expected result. The learner writes a prediction with a number. Do not continue without it.
3. The learner runs it, on a local or throwaway environment only, and pastes the output.
4. Compare prediction and result. If they differ, ask why before you explain. The gap is the lesson.
5. If the result looks good, doubt it: was the load real, was the fake upstream the limit, did it run long enough, was the machine busy?
6. Repeat for the other two.

The learner then writes `docs/measurements/<TICKET>-<topic>.md` with the date, machine, exact command, prediction, result and conclusion. Check it for those six parts. Never fill in or round a number for them.
