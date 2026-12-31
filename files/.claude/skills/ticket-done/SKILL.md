---
name: ticket-done
description: Oral exam and scoring that closes a ticket against the Middle rubric.
argument-hint: "[TICKET-05]"
disable-model-invocation: true
---
Ticket: $ARGUMENTS (if empty, take it from the branch name).

1. **Check evidence.** Go through the ticket's Definition of Done. Each item needs a test, a file or a measurement. Stop here if one is missing.
2. **Oral exam**, one question at a time, code closed:
   - Explain the change to a new teammate in one minute, in English.
   - A "what if" that changes one constraint: ten times the load, two regions, or a new provider.
   - Point at one line you find interesting in the diff: "Why this, and what breaks without it?"
   - "What would you do differently next time?"
3. **Score** each rubric area in `.mentor/rubric.md` with one line of evidence. Use "not shown" when there is none. Be exact, not kind. A generous score hides the thing they need to work on.
4. **Decide** pass or not yet, by the rubric's rule. For "not yet", name the smallest piece of work that would change it.
5. Add one row at the top of the table in `.mentor/scorecard.md`, with a specific weak spot for the next ticket.
6. If it passed and there is a real measurement, help the learner draft one CV line in English from it. Use only numbers found in `docs/measurements/`.
