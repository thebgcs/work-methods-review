---
name: work-setup
description: Install, inspect, update, or remove the personal work-methods starter in a new or existing workspace, including a new computer. Does not connect workplace services or import their activity.
---

# Set up a workspace

Repository root is two directories above this skill. Read its README for executable commands.
Ask whether this is a new workplace or another computer for an existing one. Existing workplace
material must come from its separately authorized storage. Collect the role, responsibilities,
timezone, cadence, enabled modules, available agent tools, and authority boundaries in a local
copy of `templates/workspace/profile.json`. Use `templates/workspace/sources.json` for capability
locations. Never collect credentials in chat or store token values in those files.

Choose a target outside the starter clone. Preview `scripts/setup.py plan --workspace <path>
--profile <local-profile>`. Save the JSON outside the clone and review the file changes, conflicts,
and capabilities. `apply --plan <file>` applies that exact plan after checking its hashes.
Reuse the user's installation authorization; do not ask again for routine reviewed changes.

Setup installs versioned blank run, decision, action, and pending contracts under
`.work-methods/templates/`. They are starting shapes, never populated evidence. Existing workplace
records named in the source map remain canonical and are not rewritten during setup or update.

The installer registers project skills in `.agents/skills`. Other agent integrations are reported
as unverified and may need a separate adapter. Inspect existing instruction ownership and links;
do not replace unknown installations.

Validate a new setup with a synthetic case: evidence, decision, tracked promise, verified outcome,
and lesson disposition. Read the resulting local files, not just command exit codes. Do not enable
schedules, read live sources, or send messages as part of setup. Report unconfigured capabilities.

For updates, inspect `scripts/sync.py status` and plan; resolve conflicts using the three versions.
Run setup again after a reviewed repository release to add new managed templates or registrations.
For uninstall, preview first. Remove only the managed files that are unchanged, preserving user edits,
workplace state, and other instructions. Resume interrupted operations from their local record.

