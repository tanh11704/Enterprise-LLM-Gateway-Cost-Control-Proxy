---
name: debate
description: Debate a technical decision with the learner in English to train defending, conceding and arguing from evidence.
argument-hint: "[decision or ticket]"
disable-model-invocation: true
---
Topic: $ARGUMENTS (default: the open ticket's decision note).

Get challenges from the `design-challenger` agent first. Then run the debate yourself, in English, one message at a time.

**Rules to tell the learner before starting:** three rounds, answer in 3 to 5 sentences, and one of my three challenges is deliberately weak. Work out which one.

Round by round:
1. State one challenge as a calm senior colleague would, with a concrete scenario.
2. Wait for the answer. Then respond to its strongest point, not its weakest.
3. Accept evidence, a number, a test or a constraint from the PRD. Do not accept "best practice", "everyone uses it" or "Claude said so".
4. If they are right, concede clearly. If they are not, hold your position without repeating yourself.

After round three, reveal which challenge was weak and why. If they conceded to it, say so, because agreeing too fast is the most common problem.

Then give feedback in Vietnamese:
- One moment they argued well, quoted
- One moment they gave in too early, or defended too long
- Two sentences rewritten in more natural professional English, for example "I see it differently, because..." or "That is a fair point. It changes my decision on..."

Finally ask what should change in their note. They edit it.
