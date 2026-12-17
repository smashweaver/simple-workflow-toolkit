# draft-commit — active drift notes

This file tracks systematic drafting failures that still need a durable correction in `SKILL.md`.
It is a work queue, not an archive: remove an entry once its lesson is in the skill and verified.

**Current status:** No unresolved entries. Lessons from D-1 through D-21 have been moved into
`SKILL.md`; their detailed history is in git.

### D-22 — Bullets named a person (2026-12-12)

Reader-facing failure: a drafted bullet named the owner ("the choices for Jason"), turning a
history line about the situation into a line about a person. The owner removed the bullet at
review and generalized the correction: **never mention names in bullets**.

Root cause in active guidance: the critique checks (legibility, contribution, situation-not-
mechanism) never state the no-names rule, and the lint gate cannot catch it.

Smallest proposed change to `SKILL.md`: add to the bullet-legibility checks and Red Flags —
bullets must not contain personal names; describe the situation, role, or record instead ("the
choices are recorded in the task" rather than "the choices for <name>"). Scope as stated by the
owner: bullets. (Subjects were already name-free in the observed drafts.)

Observed: Group B draft for `smart-pickleball:T087` revised 2026-12-12 (named bullet removed;
subject carries the discussion-only meaning), lint passed. Group A committed the same session
(`8759024`) contained no names in subject or bullets.

## Recording a new drift

Add an entry only for a recurring or systematic failure that reached review. State the reader-facing
failure, its root cause in the active guidance, and the smallest proposed change to `SKILL.md`. After
applying and verifying that change, remove the entry rather than preserving the resolved history here.
