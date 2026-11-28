# Work methods

My reusable way of working: establish the current state, verify the evidence, make a concrete
decision, follow through, and keep the lesson that will help next time. Support workflows are an
optional module.

This is a starter to install in a workplace. It contains general methods, skills, and blank
templates. A workplace's profile, source map, decisions, examples, pending work, and activity stay
in that workspace. Changing employers starts with blank local state. Moving computers brings
workplace state only from its separately authorized storage.

## Start on another computer

Requirements: Git, Python 3.11 or later, and access to this repository. The installer targets
macOS and Linux. Windows needs a separate adapter.
The scripts use the Python standard library. GitHub access is needed for clone and sync;
installation and everyday methods work offline.

1. Clone this repository into a permanent directory, separate from the workplace it will configure.
2. Open the clone in your agent and say: **“Read `skills/work-setup/SKILL.md` and set up my workspace.”**
3. Supply the destination, role, responsibilities, timezone, cadence, and whether to enable Support.
   The agent saves a local profile, previews the changes, and uses your setup authorization to apply them.
4. Open the destination. Run `work-review` to orient from your local state, or `work-methods` for a task.

The setup skill asks for missing context, preserves existing instructions, and reports unavailable
sources. It does not require access to any workplace service to finish a core installation.

For manual setup, copy `templates/workspace/profile.json` and `sources.json` to a location outside
this clone, fill the profile, and run these from the clone:

```sh
python3 scripts/setup.py plan --workspace <workspace-path> --profile <local-profile.json> --sources <local-sources.json> > <local-install-plan.json>
python3 scripts/setup.py apply --plan <local-install-plan.json>
python3 scripts/setup.py status --workspace <workspace-path>
```

Replace the angle-bracket placeholders with your own paths and quote paths containing spaces.
Read the plan before applying it; a changed source, changed destination, or ownership conflict
requires a fresh review. Planning leaves the destination untouched. Repeat setup is safe.

## What gets installed

| Location in the workplace | Purpose |
| --- | --- |
| `.work-methods/methods/` | Local copies of the generic methods, editable for a proposed personal rule |
| `.work-methods/modules/support/` | Optional Support method |
| `.work-methods/templates/` | Versioned blank run, decision, action, and pending contracts |
| `.work-methods/local/profile.json` | Role, preferences, modules, and authority boundaries |
| `.work-methods/local/sources.json` | Capability locations and verified access; credential references only |
| `.work-methods/local/decisions.jsonl` | Local decisions, corrections, and promotion disposition |
| `.work-methods/local/pending.md` | Promises with an owner and a next check |
| `.work-methods/local/runs/` and `proposals/` | Local outcomes and evidence behind candidate rules |
| `.work-methods/local/install.json` and `operation.json` | Ownership, baselines, and interrupted-operation recovery |
| `.agents/skills/work-*` | Project links to skills in the permanent clone |
| Managed blocks in `AGENTS.md` and `.gitignore` | Instructions and exclusions for this installation |

The installer follows an existing `AGENTS.md` link only within the target workspace. Existing
instructions outside its marked block remain intact. Runtime and registration paths must stay
untracked. The installer refuses them if Git already tracks them. Ignoring a file does not remove
it from old Git history.

For an established workplace, point the local-history source at its existing run, decision, and
pending records. The skills reuse those records; the blank local files are defaults for new workspaces.

## Work contracts

The blank contracts give different workspaces the same vocabulary without sharing their records.
A run ties stable work identity and requirements to source coverage and outcomes. A decision
preserves the accepted choice. An action keeps exact proposed steps, preconditions, claims, receipts,
and reconciliation together. Pending rows retain obligations that survive the current session or
technical closure.

Use an established workplace schema when one already exists. Otherwise copy the applicable installed
contract into local workspace storage and populate it there. Never put completed records, source
receipts, or workplace identifiers into this repository. Setup and sync reject managed templates
that contain populated values or table rows.

Codex project registration is the supported agent integration, using
[the documented `.agents/skills` directory and skill links](https://learn.chatgpt.com/docs/build-skills).
Other agent tools are reported as unverified. Keep the permanent clone available so links work.

## Keep the methods current

Read [learning and sync](methods/learning-and-sync.md) when a decision or correction teaches a
reusable method. An explicit personal preference can become a rule immediately within the current
authorization. An inferred pattern needs repeated evidence. The source examples stay local.

| Learning | Destination |
| --- | --- |
| How I investigate, decide, or follow through | A generic method in this repository |
| Workplace policy, customer facts, product behavior, or service configuration | Workplace storage |
| A one-off decision without a reusable method | Local run or decision record |

The installed skills check for relevant learning during work and when asked to review or sync.
They do not create background jobs. Keep accepted changes small and rewrite their meaning in
generic terms; removing names alone does not make company knowledge portable.

The sync utility compares each installed method or blank contract with its saved baseline and the
live remote version: unchanged, local change, upstream change, or conflict. Source code and skill
changes arrive only from a reviewed repository revision. Only installed generic method and blank
contract paths are eligible for sync publication.

```sh
python3 scripts/sync.py status --workspace <workspace-path>
python3 scripts/sync.py plan --workspace <workspace-path> --direction pull > <local-sync-plan.json>
python3 scripts/sync.py apply --plan <local-sync-plan.json>
```

Configure a personal Git name and email in the clone before sync; the email must be declared in
`export-manifest.json`. Use repository-local `git config user.name` and `git config user.email`
settings so a workplace's default identity does not enter personal commits.

Use `--direction push` to propose a personal rule for the repository. Inspect the full plan, its
diff, destination, exact commit, and generic commit message before applying. A local-only
`--denylist <local-terms.txt>` adds workplace terms to the publication checks. Keep that file and
the plan outside the clone. Plan and status may read the remote but never publish.

Sync refuses unrelated local commits, uncommitted source changes, stale plans, and unresolved
conflicts. It publishes the reviewed files through a temporary Git clone, then verifies the remote
before recording success. For a conflict, reconcile the baseline, local text, and upstream text,
then generate a new plan. Do not resolve one by overwriting an unreviewed side.

After pulling source updates, run setup again to review registration, templates, and module choices.
Your filled profile and activity remain local.

## Recovery and removal

Run setup or sync `status` first if an operation stops. Resume the exact saved plan it identifies;
the local receipt lets sync check whether a push succeeded before attempting it again. A failed
push leaves the old baseline in place. Do not delete receipts or force-push to clear a pending state.

If another computer advanced the remote after it accepted your commit, resume completes only your
reviewed local update. Pull the later changes in a new plan. If the candidate was rejected and the
remote advanced without it, an explicit new `plan --direction pull` or `push` can replace that
unverified candidate after review; the replacement preserves its previous receipt. Published or
partially applied candidates require exact-plan recovery first.

```sh
python3 scripts/setup.py uninstall --workspace <workspace-path> --dry-run > <local-uninstall-plan.json>
python3 scripts/setup.py uninstall --workspace <workspace-path> --apply <local-uninstall-plan.json>
```

Uninstall removes unchanged files and blocks owned by this starter. It preserves edited methods,
private state, and other instructions.

## Maintaining this repository

Every distributable file must appear in `export-manifest.json`. Review a new file's purpose and
content before adding it. Personal author identities are declared there; workplace identities
must not enter commit metadata. Do not copy another workspace's Git history.

```sh
python3 -m unittest discover -s tests
python3 scripts/export_check.py tree --root . --denylist <local-terms.txt>
python3 scripts/export_check.py range --root . --initial --head HEAD --denylist <local-terms.txt>
```

For a later change, replace `--initial` with `--base <reviewed-remote-commit>`. The range check reads
every outgoing commit and historical file, so deleting a private file in a later commit does not
make the earlier commit safe. Symlinks, binaries, unexpected paths, common secret patterns,
identifiers, and unapproved author metadata fail the checks. The checks supplement a human review
of ownership and confidentiality; they cannot establish that a rewritten method is yours.

The synthetic tests cover installation, conflicts, recovery, publication boundaries, and independent
workspaces using local Git remotes. They need no customer data, external credentials, or live services.
