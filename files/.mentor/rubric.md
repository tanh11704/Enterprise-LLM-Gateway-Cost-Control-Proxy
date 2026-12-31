# Rubric: what Middle level looks like

Score each area 1 to 4 for every ticket. A score needs evidence: a file and line, a test, a number, or the learner's own words. No evidence means "not shown", not a low score.

| Area | 1 Beginner | 2 Junior | 3 Middle | 4 Strong Middle |
| --- | --- | --- | --- | --- |
| Problem framing | Starts coding at once | Restates the ticket | Finds a gap or conflict in the spec and asks | Proposes a smaller or better scope, with reasons |
| Failure thinking | Happy path only | Handles errors named in the ticket | Finds failures the ticket did not name | Decides which failures not to handle, and says why |
| Trade-offs | "It is best practice" | Names one alternative | Compares two on this system's constraints | Says what would change the decision |
| Verification | Tried it by hand | Tests the happy path | Tests fail without the fix; races and limits are tested | Measures before and after, and doubts the number |
| Operability | None | Logs exist | A stranger can diagnose a failure from logs and metrics | Has broken it on purpose and written it up |
| Communication | Cannot explain | Explains what the code does | Explains why, in clear English | Changes a mind, or changes their own, using evidence |

A ticket passes when no area is 1, and Failure thinking, Trade-offs and Verification are at least 3.

These levels were written for this project. They are not an industry standard.
