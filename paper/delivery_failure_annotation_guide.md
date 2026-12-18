# Delivery Failure Annotation Guide

Review each provided trajectory against the original instruction. Use the recorded actions, tool outputs and final state to assess task completion (T) and accessible handoff (H). A failed check, missing observation or timeout alone does not establish the cause.

Assign one label per error event. Include all independently supported errors that remain unresolved at handoff. Count each label once per trajectory and exclude errors corrected without lasting effects.

| Label | Assign when |
|---|---|
| COVER | The agent clearly omits, narrows or misunderstands a requirement. An incomplete plan alone is insufficient. |
| ACQUIRE | The agent fails to retrieve a required fact from a source, misreads it or substitutes a guess. |
| DELIVER | The agent understands a requirement but fails to carry it out, such as failing to save an edit or apply a setting. |
| PRESERVE | Evidence shows that a required state was achieved, then lost and left unrestored. |
| VERIFY | The agent accepts an unmet condition as complete despite insufficient or contradictory evidence. Stopping alone is insufficient. |

For example, copying a misread value unchanged warrants ACQUIRE. A separate save error adds DELIVER. Add VERIFY only if the agent also makes a distinct mistaken acceptance decision.

Use OTHER alone when a failure is established but no listed category applies. Use NONE alone only when direct evidence confirms all requirements were met despite the failing score. If further review is needed, leave PENDING and note the missing evidence.
