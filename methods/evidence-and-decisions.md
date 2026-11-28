# Evidence and decisions

Start from the question and the outcome that would resolve it. Read relevant prior work,
standing decisions, and the local source map before repeating an investigation. Load the
small index first, then the records that matter. Avoid assembling a new context dump every time.

Give material work a stable work ID. Keep display names, source references, and former IDs as
aliases rather than creating another item for the same work. Similar wording alone is not identity.
Translate the desired outcome into stable requirement IDs with expected results and the context
that makes each check meaningful.

For a material claim, retain its source, observation time, context, and practical limits in
the local run. Separate what was observed from what you infer. Recheck volatile facts before
recommending action. A remembered explanation is a hypothesis until the current evidence fits it.

Record source coverage independently from artifact creation time. A coverage receipt names the
source, bounded interval when applicable, read start and finish, and `complete`, `incomplete`, or
`unchecked`. A failed page, capped result, missing source, or interrupted read cannot certify complete
coverage. Preserve the last verified boundary when a later read fails.

Record a verification check against one requirement with its exact inputs and window, expected and
observed results, preconditions, evidence references, observation time, and whether the evidence is
`immutable` or `mutable`. Source results distinguish:

- `ok`: the requested evidence was produced within the stated coverage;
- `empty`: a valid bounded lookup returned no item, without proving global absence;
- `not_found`: an exact selector was absent from successfully analyzed scope;
- `partial`: only part of the requested scope or result was available;
- `stale`: the evidence identity or freshness no longer matches;
- `failed`: the check did not produce usable evidence.

Only a matching successful immutable check may replace the same check later. Mutable facts and checks
with changed inputs or windows run again. Requirement outcomes are `passed`, `failed`, `inconclusive`,
`blocked`, `not_attempted`, or `awaiting_external`. Passing or failing requires satisfied
preconditions and retained evidence; absence of relevant traffic or data usually makes a check
inconclusive rather than passed.

Use the cheapest useful check that can distinguish the leading explanations. Independent
read-only checks may run in parallel when available and authorized; shared sessions, rate limits,
and resource locks may require serial calls. Delegate bounded questions, not the whole task again.
Choose available models by needed capability and cost, not a hardcoded vendor or model name.

An unavailable source is unchecked. An incomplete search is incomplete. Neither means nothing
exists. Keep the last verified coverage point when a scan fails. A report timestamp is not proof
that all sources were read. For a failing request, obtain the system's correlation identifier and
minimal reproducible inputs when available; never ask for a credential to obtain them.

Before deciding, state the verified facts, conflicting evidence, remaining gap, and next action.
Keep the user-facing explanation proportional to the decision; detailed evidence belongs in the
local record. A missing essential fact deserves one focused question. Routine implementation
choices within the authorized task can proceed using the available context.

When only another party can observe an outcome, define an external verification contract before
waiting: source, expected result, context, earliest useful observation, and evidence window. Until
matching proof arrives, the requirement is `awaiting_external`, not `passed`. Ask for
evidence without asking for credentials or other secrets.

Prepare an external action concretely: exact destination, content, effect, and preconditions.
Reuse authorization already given for that action. If a decision remains, use selectable options
when supported and one concise plain-text question otherwise. Offer a meaningful skip or handoff
when those are valid outcomes. Elapsed time and silence never count as approval.

Record the actual decision locally, preserving the user's accepted wording. A requested edit is
not permission to alter unrelated meaning. Verify the resulting remote state and keep the receipt.
If the outcome of a request is unknown, inspect the destination before trying again.

Local workplace policy defines routing, authority, and source selection. Personal methods never
override a workplace's rules. Explain any constraint using its actual source rather than inventing
a precaution or asking for an approval that has already been given.

