# Follow-through

Every promise starts with a durable tracker. Record its owner, next action, due time or triggering
event, current status, and local evidence reference. A reliable recurring source scan can be its
tracker; work the scan cannot see needs an explicit pending entry in the same work cycle.

Use open, blocked, handed-off, or closed as practical states. Blocked work still needs an owner
and a next observation. Handed-off work names the other session or owner and records the receipt
that ends local responsibility. Do not duplicate work already being handled elsewhere.

Use the stable work ID when several sources or sessions refer to the same item. A claim names one
current owner and the evidence that made the item actionable. Retrying a claim does not extend it.
Renewal or release requires an explicit decision and reason. An elapsed claim is reconciliation work,
not permission for another owner to take over or repeat an action.

For a material external action, keep one local action record:

1. `propose` stores a stable action ID, exact destination, ordered steps and payloads,
   preconditions, and evidence references.
2. `decide` preserves the actual decision and accepted wording.
3. `claim` names the executing owner and freshly verifies the preconditions.
4. `record` stores each attempted step as `confirmed`, `failed_before_send`, or `outcome_unknown`,
   with its remote receipt or local evidence.
5. `reconcile` reads the destination to resolve an unknown outcome before any retry.

Idempotent retries reuse the same action ID and step IDs. A material change to target, payload,
meaning, or preconditions creates a new proposal that supersedes the old one; never rewrite an
approved payload in place. Keep successful receipts even when a later step fails.

Resume from files: what was decided, what was attempted, what is confirmed, and what remains.
If a request timed out or the process stopped after sending it, the result is unknown until read
back. Search for the existing result before creating another. Retain receipts even if a later step
fails. An expired local claim is a reason to reconcile, not permission to repeat an external action.

Verify closure against the original acceptance conditions. Name the result of each relevant check:
`passed`, `failed`, `inconclusive`, `blocked`, `not_attempted`, or `awaiting_external`. Missing
preconditions make a check inconclusive. No relevant traffic does not demonstrate a fix. A linked
task marked done does not demonstrate the user's outcome. Historical evidence is not a fresh check.

For an outcome only another party can observe, define the expected result, context, evidence source,
and observation window. Ask for that proof without asking them to expose secrets. Keep the next
observation visible until it arrives.

Closure can leave promises alive: notification, documentation, a knowledge-base change, or a bounded
regression check. Preserve these after closing the main issue. Always decide whether prevention or
documentation is useful, even when the answer is none.

Technical closure and recipient notification are separate facts. Record notification and
documentation dispositions independently, including explicit none decisions and their reasons.
When confidence depends on future recurrence, use an optional bounded regression watch with an owner,
next check, maximum frequency, expiry, and the original requirements. A watch expiry closes the watch;
it does not prove continued success. Verified recurrence reopens the tracked work through the normal
decision and action flow.

At review time, prioritize what changes the next action: unanswered requests, overdue promises,
unverified outcomes, decisions awaiting the user, and work already handed off. Report partial coverage
explicitly. Brief a team on changed procedures, reusable answers, likely incoming work, and asks for
help; keep the personal activity list in the local backup record.

