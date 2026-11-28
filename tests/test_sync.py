import copy
import contextlib
import importlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
EMAIL = "writer" + chr(64) + "example.test"
METHODS = ["methods/evidence-and-decisions.md", "methods/follow-through.md", "methods/learning-and-sync.md"]
TEMPLATES = {
    "templates/workspace/run.md": ".work-methods/templates/run.md",
    "templates/workspace/decision.json": ".work-methods/templates/decision.json",
    "templates/workspace/action.json": ".work-methods/templates/action.json",
    "templates/workspace/pending.md": ".work-methods/templates/pending.md",
}
PORTABLE = {
    **{relative: ".work-methods/" + relative for relative in METHODS},
    **TEMPLATES,
}


def git(root, *args):
    result = subprocess.run(["git", "-C", str(root), *map(str, args)], capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(result.stderr)
    return result.stdout.strip()


class SyncTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((ROOT / "scripts/sync.py").exists(), "sync interface has not been implemented")
        self.sync = importlib.import_module("scripts.sync")
        self.rt = importlib.import_module("scripts.runtime")
        self.tmp = tempfile.TemporaryDirectory(prefix="method sync ")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "carrier"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.name", "Personal Writer")
        git(self.repo, "config", "user.email", EMAIL)
        for relative in PORTABLE:
            path = self.repo / relative
            path.parent.mkdir(exist_ok=True, parents=True)
            if path.suffix == ".json":
                content = '{"schema": 1}\n'
            elif relative.endswith("pending.md"):
                content = "# Pending work\n\n| Work ID | Status |\n| --- | --- |\n"
            elif relative.startswith("templates/"):
                content = "# Work record\n\n- Work ID:\n"
            else:
                content = "# Personal method\n\nCheck the evidence before deciding.\n"
            path.write_text(content)
        (self.repo / "README.md").write_text("# Personal methods\n")
        (self.repo / "export-manifest.json").write_text(json.dumps({"schema": 1, "files": [*PORTABLE, "README.md", "export-manifest.json"], "author_emails": [EMAIL]}))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "methods: starter")
        self.remote = self.base / "remote.git"
        git(self.repo, "init", "-q", "--bare", self.remote)
        git(self.repo, "remote", "add", "origin", self.remote)
        git(self.repo, "push", "-q", "origin", "main")
        self.initial = git(self.repo, "rev-parse", "HEAD")
        self.workspace = self.base / "workspace"
        self.install(self.workspace)

    def install(self, workspace):
        managed = {}
        for relative, target in PORTABLE.items():
            path = workspace / target
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text((self.repo / relative).read_text())
            managed[target] = self.rt.file_entry(path.read_text())
        state = {
            "schema": 1,
            "active": True,
            "repository": str(self.repo),
            "source_commit": git(self.repo, "rev-parse", "HEAD"),
            "managed": managed,
            "baseline": copy.deepcopy(managed),
            "blocks": {},
        }
        self.rt.atomic_text(workspace / self.rt.STATE, self.rt.encoded(state))
        (workspace / ".work-methods/local/private.json").write_text('{"case":"local evidence only"}\n')

    def local(self, text="Use one concrete next step.\n", index=0, workspace=None):
        path = (workspace or self.workspace) / ".work-methods" / METHODS[index]
        path.write_text(path.read_text() + text)

    def upstream(self, text="Record the promised follow-up.\n", index=0, extra=False, relative=None):
        other = self.base / ("other-" + str(len(list(self.base.iterdir()))))
        git(self.repo, "clone", "-q", "--branch", "main", self.remote, other)
        git(other, "config", "user.name", "Personal Writer")
        git(other, "config", "user.email", EMAIL)
        path = other / (relative or METHODS[index])
        path.write_text(path.read_text() + text)
        if extra:
            (other / "README.md").write_text("# Updated personal methods\n")
        git(other, "add", ".")
        git(other, "commit", "-qm", "methods: upstream rule")
        git(other, "push", "-q", "origin", "main")
        return git(other, "rev-parse", "HEAD")

    def state(self):
        return self.rt.read_json(self.workspace / self.rt.STATE)

    def test_identical_plan_does_not_mutate_any_source_or_workspace(self):
        before = self.state()
        plan = self.sync.make_plan(self.workspace)
        self.assertEqual(plan["changes"], [])
        self.assertEqual(plan["conflicts"], [])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.initial)
        self.assertEqual(self.state(), before)
        self.sync.apply_plan(plan)
        self.assertEqual(self.state()["baseline"], before["baseline"])

    def test_local_only_push_is_one_reviewed_commit_and_updates_source(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        self.assertEqual(plan["publication"]["base"], self.initial)
        self.assertIn("Use one concrete", json.dumps(plan["diffs"]))
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.initial)
        result = self.sync.apply_plan(plan)
        self.assertEqual(result["state"], "synced")
        head = git(self.remote, "rev-parse", "main")
        self.assertEqual(head, plan["target_commit"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual(git(self.repo, "diff-tree", "--no-commit-id", "--name-only", "-r", head), METHODS[0])
        self.assertEqual(self.sync.make_plan(self.workspace)["changes"], [])
        self.assertIn("local evidence only", (self.workspace / ".work-methods/local/private.json").read_text())

    def test_local_template_change_publishes_to_its_source_path(self):
        local = self.workspace / TEMPLATES["templates/workspace/action.json"]
        local.write_text('{"schema": 1, "new_optional_field": null}\n')
        plan = self.sync.make_plan(self.workspace)
        self.assertEqual(
            list(plan["publication"]["files"]),
            ["templates/workspace/action.json"],
        )
        self.sync.apply_plan(plan)
        self.assertEqual(
            (self.repo / "templates/workspace/action.json").read_text(),
            local.read_text(),
        )

    def test_populated_json_template_cannot_be_published(self):
        private = "populated-record"
        local = self.workspace / TEMPLATES["templates/workspace/action.json"]
        local.write_text(json.dumps({"schema": 1, "work_id": private}) + "\n")
        with self.assertRaises(ValueError) as raised:
            self.sync.make_plan(self.workspace)
        self.assertNotIn(private, str(raised.exception))

    def test_duplicate_json_keys_cannot_hide_populated_template_data(self):
        private = "populated-record"
        local = self.workspace / TEMPLATES["templates/workspace/action.json"]
        local.write_text(
            '{"schema":1,"work_id":"' + private + '","work_id":""}\n'
        )
        with self.assertRaises(ValueError) as raised:
            self.sync.make_plan(self.workspace)
        self.assertNotIn(private, str(raised.exception))

    def test_populated_markdown_template_cannot_be_published(self):
        local = self.workspace / TEMPLATES["templates/workspace/pending.md"]
        local.write_text(local.read_text() + "| work | reply | follow-up | owner | tomorrow | open | evidence |\n")
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace)

    def test_schema_one_install_rejects_populated_upstream_template(self):
        state = self.state()
        for installed in TEMPLATES.values():
            (self.workspace / installed).unlink()
            state["managed"].pop(installed)
            state["baseline"].pop(installed)
        self.rt.atomic_text(self.workspace / self.rt.STATE, self.rt.encoded(state))

        private = "populated-upstream-record"
        other = self.base / "populated-upstream"
        git(self.repo, "clone", "-q", "--branch", "main", self.remote, other)
        git(other, "config", "user.name", "Personal Writer")
        git(other, "config", "user.email", EMAIL)
        action = other / "templates/workspace/action.json"
        action.write_text(json.dumps({"schema": 1, "work_id": private}) + "\n")
        git(other, "add", ".")
        git(other, "commit", "-qm", "methods: populated fixture")
        git(other, "push", "-q", "origin", "main")

        with self.assertRaises(ValueError) as raised:
            self.sync.make_plan(self.workspace)
        self.assertNotIn(private, str(raised.exception))

    def test_upstream_pull_includes_and_updates_all_source_paths(self):
        head = self.upstream(extra=True)
        plan = self.sync.make_plan(self.workspace)
        self.assertIn("README.md", [change["path"] for change in plan["source_changes"]])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.initial)
        self.sync.apply_plan(plan)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), head)
        self.assertEqual((self.repo / "README.md").read_text(), "# Updated personal methods\n")
        self.assertEqual(self.state()["source_commit"], head)

    def test_both_sides_conflict_until_explicit_reviewed_direction(self):
        self.local()
        self.upstream()
        plan = self.sync.make_plan(self.workspace)
        self.assertTrue(plan["conflicts"])
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        selected = self.sync.make_plan(self.workspace, direction="pull")
        self.assertFalse(selected["conflicts"])
        self.sync.apply_plan(selected)
        self.assertNotIn("Use one concrete", (self.workspace / ".work-methods" / METHODS[0]).read_text())

    def test_missing_baseline_difference_requires_explicit_direction(self):
        self.local()
        state = self.state()
        state["baseline"] = {}
        self.rt.atomic_text(self.workspace / self.rt.STATE, self.rt.encoded(state))
        self.assertTrue(self.sync.make_plan(self.workspace)["conflicts"])
        self.assertFalse(self.sync.make_plan(self.workspace, direction="push")["conflicts"])

    def test_independent_edits_merge_by_file_without_workplace_state(self):
        self.local(index=0)
        self.upstream(index=1)
        plan = self.sync.make_plan(self.workspace)
        self.assertFalse(plan["conflicts"])
        self.sync.apply_plan(plan)
        self.assertIn("Use one concrete", (self.repo / METHODS[0]).read_text())
        self.assertIn("Record the promised", (self.repo / METHODS[1]).read_text())

    def test_stale_local_target_is_rejected_before_publication(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        self.local("Changed after review.\n")
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.initial)

    def test_stale_source_and_remote_are_rejected(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        (self.repo / "README.md").write_text("Concurrent source edit.\n")
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        git(self.repo, "restore", "README.md")
        self.upstream(index=2)
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)

    def test_dirty_staged_unpushed_and_wrong_branch_source_are_refused(self):
        self.local()
        path = self.repo / "README.md"
        path.write_text("Private unreviewed change.\n")
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace)
        git(self.repo, "add", "README.md")
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace)
        git(self.repo, "commit", "-qm", "methods: unreviewed local")
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace)
        git(self.repo, "switch", "-qc", "other")
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace)

    def test_failed_fetch_preserves_baseline(self):
        before = self.state()
        self.remote.rename(self.base / "unavailable.git")
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace)
        self.assertEqual(self.state(), before)

    def test_rejected_push_keeps_receipt_and_retry_publishes_same_candidate(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        before = self.state()
        hook = self.remote / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        self.assertEqual(self.state(), before)
        self.assertEqual(self.sync.status(self.workspace)["state"], "publication-pending")
        hook.unlink()
        self.sync.apply_plan(plan)
        self.assertEqual(git(self.remote, "rev-parse", "main"), plan["target_commit"])

    def test_ambiguous_success_is_verified_before_baseline_advance(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        original = self.sync.push_candidate

        def ambiguous(*args, **kwargs):
            original(*args, **kwargs)
            raise ValueError("simulated transport response loss")

        with mock.patch.object(self.sync, "push_candidate", ambiguous):
            self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], plan["target_commit"])

    def test_interrupted_local_update_resumes_after_source_advanced(self):
        self.upstream(index=0)
        self.upstream(index=1)
        plan = self.sync.make_plan(self.workspace)
        original = self.rt.write_entry
        calls = 0

        def interrupted(*args, **kwargs):
            nonlocal calls
            if Path(args[0]).is_relative_to(self.workspace):
                calls += 1
                if calls == 2:
                    raise OSError("simulated disk interruption")
            return original(*args, **kwargs)

        before = self.state()
        with mock.patch.object(self.rt, "write_entry", interrupted):
            with self.assertRaises(OSError):
                self.sync.apply_plan(plan)
        self.assertEqual(self.state(), before)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), plan["target_commit"])
        self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], plan["target_commit"])

    def test_two_workspaces_keep_independent_baselines_and_private_state(self):
        second = self.base / "second-workplace"
        self.install(second)
        second_state = self.rt.read_json(second / self.rt.STATE)
        self.local()
        self.sync.apply_plan(self.sync.make_plan(self.workspace))
        self.assertEqual(self.rt.read_json(second / self.rt.STATE), second_state)
        self.sync.apply_plan(self.sync.make_plan(second))
        self.assertIn("Use one concrete", (second / ".work-methods" / METHODS[0]).read_text())

    def test_denylist_blocks_leaked_rule_and_message_without_printing_it(self):
        denied = "SyntheticPrivateOrganization"
        denylist = self.base / "denylist.txt"
        denylist.write_text(denied + "\n")
        self.local(denied + " handles this case.\n")
        with self.assertRaises(ValueError) as raised:
            self.sync.make_plan(self.workspace, denylist=denylist)
        self.assertNotIn(denied, str(raised.exception))
        path = self.workspace / ".work-methods" / METHODS[0]
        path.write_text((self.repo / METHODS[0]).read_text() + "One clear decision.\n")
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace, message=denied, denylist=denylist)

    def test_workspace_metadata_symlinks_are_rejected(self):
        state = self.workspace / self.rt.STATE
        target = self.base / "private-state.json"
        target.write_bytes(state.read_bytes())
        state.unlink()
        state.symlink_to(target)
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace)

    def test_explicit_push_uses_local_text_even_if_only_upstream_changed(self):
        original = (self.repo / METHODS[0]).read_text()
        self.upstream()
        plan = self.sync.make_plan(self.workspace, direction="push")
        self.assertIsNotNone(plan["publication"])
        self.sync.apply_plan(plan)
        self.assertEqual((self.repo / METHODS[0]).read_text(), original)

    def test_remote_advancing_during_rejected_push_blocks_retry(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        hook = self.remote / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        hook.unlink()
        newer = self.upstream(index=2)
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        self.assertEqual(git(self.remote, "rev-parse", "main"), newer)
        self.assertEqual(self.state()["source_commit"], self.initial)

    def test_source_update_interruption_is_recoverable(self):
        self.upstream(index=0)
        self.upstream(index=1)
        plan = self.sync.make_plan(self.workspace)
        original = self.rt.write_entry
        calls = 0

        def interrupted(*args, **kwargs):
            nonlocal calls
            if Path(args[0]).is_relative_to(self.repo):
                calls += 1
                if calls == 2:
                    raise OSError("source write interrupted")
            return original(*args, **kwargs)

        with mock.patch.object(self.rt, "write_entry", interrupted):
            with self.assertRaises(OSError):
                self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], self.initial)
        self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], plan["target_commit"])

    def test_changed_source_after_head_advanced_is_not_accepted_on_resume(self):
        self.upstream()
        plan = self.sync.make_plan(self.workspace)
        original = (self.repo / METHODS[0]).read_text()
        with mock.patch.object(self.rt, "apply_files", side_effect=OSError("local operation interrupted")):
            with self.assertRaises(OSError):
                self.sync.apply_plan(plan)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), plan["target_commit"])
        (self.repo / METHODS[0]).write_text(original)
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], self.initial)

    def test_publication_ignores_content_filters_signing_hooks_and_tags(self):
        (self.repo / ".gitattributes").write_text("methods/*.md filter=personal\n")
        manifest = json.loads((self.repo / "export-manifest.json").read_text())
        manifest["files"].append(".gitattributes")
        (self.repo / "export-manifest.json").write_text(json.dumps(manifest))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "methods: filter fixture")
        git(self.repo, "push", "-q", "origin", "main")
        git(self.repo, "tag", "-a", "local-private-label", "-m", "local annotation")
        git(self.repo, "config", "push.followTags", "true")
        git(self.repo, "config", "commit.gpgSign", "true")
        hook = self.repo / ".git/hooks/pre-push"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        original = self.sync.publication_clone

        @contextlib.contextmanager
        def filtered_clone(remote):
            with original(remote) as clone:
                git(clone, "config", "filter.personal.clean", "sed 's/concrete/altered/g'")
                git(clone, "config", "filter.personal.smudge", "sed 's/concrete/altered/g'")
                git(clone, "config", "commit.gpgSign", "true")
                git(clone, "config", "push.followTags", "true")
                yield clone

        self.local()
        with mock.patch.object(self.sync, "publication_clone", filtered_clone):
            plan = self.sync.make_plan(self.workspace)
            self.sync.apply_plan(plan)
        self.assertEqual(git(self.remote, "tag", "--list"), "")
        raw = git(self.remote, "show", "main:" + METHODS[0])
        self.assertIn("concrete", raw)
        self.assertNotIn("altered", raw)

    def test_stale_denylist_is_rejected(self):
        self.local()
        deny = self.base / "deny.txt"
        deny.write_text("UnusedSyntheticName\n")
        plan = self.sync.make_plan(self.workspace, denylist=deny)
        deny.write_text("concrete\n")
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        self.assertEqual(git(self.remote, "rev-parse", "main"), self.initial)

    def test_unrelated_staged_file_survives_interrupted_source_recovery(self):
        self.upstream(index=0)
        self.upstream(index=1)
        plan = self.sync.make_plan(self.workspace)
        original = self.rt.write_entry
        calls = 0

        def interrupted(*args, **kwargs):
            nonlocal calls
            if Path(args[0]).is_relative_to(self.repo):
                calls += 1
                if calls == 2:
                    raise OSError("source interrupted")
            return original(*args, **kwargs)

        with mock.patch.object(self.rt, "write_entry", interrupted):
            with self.assertRaises(OSError):
                self.sync.apply_plan(plan)
        (self.repo / "private-staged.txt").write_text("local staged content\n")
        git(self.repo, "add", "private-staged.txt")
        with self.assertRaises(ValueError):
            self.sync.apply_plan(plan)
        self.assertIn("private-staged.txt", git(self.repo, "diff", "--cached", "--name-only"))
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), self.initial)

    def test_actual_setup_reinstall_after_sync_is_idempotent(self):
        for folder in ("skills", "templates"):
            shutil.copytree(ROOT / folder, self.repo / folder, dirs_exist_ok=True)
        manifest = json.loads((self.repo / "export-manifest.json").read_text())
        manifest["files"] = sorted(str(path.relative_to(self.repo)) for path in self.repo.rglob("*") if path.is_file() and ".git" not in path.relative_to(self.repo).parts)
        (self.repo / "export-manifest.json").write_text(json.dumps(manifest))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "methods: setup fixture")
        git(self.repo, "push", "-q", "origin", "main")
        setup = importlib.import_module("scripts.setup")
        workspace = self.base / "actual-install"
        profile = json.loads((self.repo / "templates/workspace/profile.json").read_text())
        profile.update(workspace_id="sample", role="Researcher", responsibilities=["Read evidence"])
        setup.apply_plan(setup.make_plan(workspace, profile=profile, root=self.repo))
        self.local(workspace=workspace)
        self.sync.apply_plan(self.sync.make_plan(workspace))
        reinstall = setup.make_plan(workspace, root=self.repo)
        self.assertEqual(reinstall["conflicts"], [])
        self.assertEqual(reinstall["changes"], [])

    def test_unverified_push_stays_pending_until_remote_can_be_read(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        original_push = self.sync.push_candidate
        original_read = self.sync.remote_head
        pushed = False

        def pushed_without_response(*args, **kwargs):
            nonlocal pushed
            original_push(*args, **kwargs)
            pushed = True
            raise ValueError("response lost")

        def read(*args, **kwargs):
            if pushed:
                raise ValueError("verification unavailable")
            return original_read(*args, **kwargs)

        with mock.patch.object(self.sync, "push_candidate", pushed_without_response), mock.patch.object(self.sync, "remote_head", read):
            with self.assertRaises(ValueError):
                self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], self.initial)
        self.assertEqual(self.sync.status(self.workspace)["state"], "publication-pending")
        later = self.upstream(index=2)
        with self.assertRaises(ValueError):
            self.sync.make_plan(self.workspace, direction="push")
        self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], plan["target_commit"])
        self.assertEqual(git(self.remote, "rev-parse", "main"), later)
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), plan["target_commit"])

    def test_explicit_replacement_preserves_rejected_candidate_and_uses_new_remote(self):
        self.local()
        rejected = self.sync.make_plan(self.workspace)
        hook = self.remote / "hooks/pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with self.assertRaises(ValueError):
            self.sync.apply_plan(rejected)
        hook.unlink()
        latest = self.upstream(index=2)
        self.local("A revised approved preference.\n")
        replacement = self.sync.make_plan(self.workspace, direction="push")
        self.assertEqual(replacement["supersedes"]["plan"]["id"], rejected["id"])
        self.assertEqual(replacement["remote_head"], latest)
        self.sync.apply_plan(replacement)
        self.assertEqual(self.state()["source_commit"], replacement["target_commit"])
        self.assertEqual(git(self.remote, "rev-parse", "main"), replacement["target_commit"])

    def test_published_candidate_ancestor_recovers_exact_target_before_later_pull(self):
        self.local()
        plan = self.sync.make_plan(self.workspace)
        with mock.patch.object(self.rt, "apply_files", side_effect=OSError("local update interrupted")):
            with self.assertRaises(OSError):
                self.sync.apply_plan(plan)
        later = self.upstream(index=1)
        self.sync.apply_plan(plan)
        self.assertEqual(self.state()["source_commit"], plan["target_commit"])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), plan["target_commit"])
        self.assertEqual(git(self.remote, "rev-parse", "main"), later)
        self.assertNotIn("Record the promised", (self.workspace / ".work-methods" / METHODS[1]).read_text())
        self.sync.apply_plan(self.sync.make_plan(self.workspace))
        self.assertEqual(self.state()["source_commit"], later)

    def test_optional_support_method_is_an_eligible_isolated_export(self):
        relative = "modules/support/SKILL.md"
        path = self.repo / relative
        path.parent.mkdir(parents=True)
        path.write_text("# Support method\n\nConfirm the reported outcome.\n")
        manifest = json.loads((self.repo / "export-manifest.json").read_text())
        manifest["files"].append(relative)
        (self.repo / "export-manifest.json").write_text(json.dumps(manifest))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-qm", "methods: optional module")
        git(self.repo, "push", "-q", "origin", "main")
        local_path = ".work-methods/" + relative
        local = self.workspace / local_path
        local.parent.mkdir(parents=True)
        local.write_text(path.read_text())
        state = self.state()
        state["managed"][local_path] = self.rt.file_entry(local.read_text())
        state["baseline"][local_path] = self.rt.file_entry(local.read_text())
        self.rt.atomic_text(self.workspace / self.rt.STATE, self.rt.encoded(state))
        local.write_text(local.read_text() + "Record the next customer-visible action.\n")
        plan = self.sync.make_plan(self.workspace)
        self.assertEqual(list(plan["publication"]["files"]), [relative])
        self.sync.apply_plan(plan)
        self.assertEqual(path.read_text(), local.read_text())


if __name__ == "__main__":
    unittest.main()
