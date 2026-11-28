import copy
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
RECORD_TEMPLATES = ("run.md", "decision.json", "action.json", "pending.md")


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="methods setup ")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.repo = self.base / "personal clone"
        shutil.copytree(ROOT, self.repo, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        self.workspace = self.base / "workspace"
        self.profile = json.loads((self.repo / "templates/workspace/profile.json").read_text())
        self.profile.update(workspace_id="sample", role="Researcher", responsibilities=["Review evidence"])
        self.assertTrue((ROOT / "scripts/setup.py").exists(), "the setup command has not been implemented")
        self.setup = importlib.import_module("scripts.setup")
        self.runtime = importlib.import_module("scripts.runtime")

    def plan(self, **kwargs):
        return self.setup.make_plan(self.workspace, profile=self.profile, root=self.repo, **kwargs)

    def install(self):
        plan = self.plan()
        self.assertEqual(plan["conflicts"], [])
        self.setup.apply_plan(plan)
        return plan

    def test_preview_is_offline_and_does_not_create_target(self):
        plan = self.plan()
        self.assertFalse(self.workspace.exists())
        self.assertTrue(plan["changes"])

    def test_install_and_reinstall_preserve_activity(self):
        self.install()
        log = self.workspace / ".work-methods/local/decisions.jsonl"
        log.write_text('{"id":"private-local-observation"}\n')
        self.assertEqual(self.plan()["changes"], [])
        self.setup.apply_plan(self.plan())
        self.assertIn("private-local-observation", log.read_text())
        status = self.setup.status(self.workspace)
        self.assertEqual(status["methods"], "ready")
        self.assertTrue((self.workspace / ".agents/skills/work-review").is_symlink())

    def test_record_templates_are_versioned_and_managed(self):
        self.install()
        state = self.runtime.read_json(self.workspace / self.runtime.STATE)
        for name in RECORD_TEMPLATES:
            target = self.workspace / ".work-methods/templates" / name
            source = self.repo / "templates/workspace" / name
            self.assertEqual(target.read_text(), source.read_text())
            relative = ".work-methods/templates/" + name
            self.assertIn(relative, state["managed"])
            self.assertEqual(state["managed"][relative], state["baseline"][relative])

    def test_populated_source_template_is_refused(self):
        action = self.repo / "templates/workspace/action.json"
        data = json.loads(action.read_text())
        data["work_id"] = "populated-record"
        action.write_text(json.dumps(data))
        with self.assertRaises(ValueError) as raised:
            self.plan()
        self.assertNotIn("populated-record", str(raised.exception))

    def test_upgrade_adds_templates_without_touching_local_activity(self):
        self.install()
        state_path = self.workspace / self.runtime.STATE
        state = self.runtime.read_json(state_path)
        for name in RECORD_TEMPLATES:
            relative = ".work-methods/templates/" + name
            (self.workspace / relative).unlink(missing_ok=True)
            state["managed"].pop(relative, None)
            state["baseline"].pop(relative, None)
        self.runtime.atomic_text(state_path, self.runtime.encoded(state), private=True)

        protected = {
            ".work-methods/local/decisions.jsonl": '{"id":"existing-decision"}\n',
            ".work-methods/local/pending.md": "Existing promise.\n",
            ".work-methods/local/sources.json": '{"schema":1,"sources":[{"capability":"existing"}]}\n',
        }
        for relative, content in protected.items():
            (self.workspace / relative).write_text(content)

        plan = self.plan()
        changed = {change["path"] for change in plan["changes"]}
        self.assertEqual(
            changed & {".work-methods/templates/" + name for name in RECORD_TEMPLATES},
            {".work-methods/templates/" + name for name in RECORD_TEMPLATES},
        )
        self.setup.apply_plan(plan)
        for relative, content in protected.items():
            self.assertEqual((self.workspace / relative).read_text(), content)

    def test_existing_instruction_text_and_local_changes_survive(self):
        self.workspace.mkdir()
        agents = self.workspace / "AGENTS.md"
        agents.write_text("Keep my existing instructions.\n")
        self.install()
        agents.write_text("A later local rule.\n" + agents.read_text())
        self.assertEqual(self.plan()["changes"], [])
        self.assertEqual(agents.read_text().count("work-methods:start"), 1)
        uninstall = self.setup.uninstall_plan(self.workspace)
        self.setup.apply_plan(uninstall)
        self.assertEqual(agents.read_text(), "A later local rule.\nKeep my existing instructions.\n")

    def test_linked_instructions_are_edited_once(self):
        self.workspace.mkdir()
        (self.workspace / "CLAUDE.md").write_text("Existing instructions.\n")
        (self.workspace / "AGENTS.md").symlink_to("CLAUDE.md")
        self.install()
        self.assertTrue((self.workspace / "AGENTS.md").is_symlink())
        self.assertEqual((self.workspace / "CLAUDE.md").read_text().count("work-methods:start"), 1)

    def test_changed_managed_method_is_a_conflict(self):
        self.install()
        method = self.workspace / ".work-methods/methods/follow-through.md"
        method.write_text(method.read_text() + "\nA pending personal rule.\n")
        plan = self.plan()
        self.assertTrue(plan["conflicts"])
        with self.assertRaises(ValueError):
            self.setup.apply_plan(plan)
        self.assertIn("pending personal rule", method.read_text())

    def test_stale_reviewed_target_is_rejected_before_any_change(self):
        plan = self.plan()
        self.workspace.mkdir()
        (self.workspace / "AGENTS.md").write_text("Concurrent instructions.\n")
        with self.assertRaises(ValueError):
            self.setup.apply_plan(plan)
        self.assertFalse((self.workspace / ".work-methods/methods").exists())

    def test_changed_source_invalidates_plan(self):
        plan = self.plan()
        (self.repo / "methods/follow-through.md").write_text("Changed after review.\n")
        with self.assertRaises(ValueError):
            self.setup.apply_plan(plan)
        self.assertFalse(self.workspace.exists())

    def test_runtime_inside_personal_clone_is_refused(self):
        with self.assertRaises(ValueError):
            self.setup.make_plan(self.repo / "runtime", profile=self.profile, root=self.repo)

    def test_instruction_symlink_outside_workspace_is_refused(self):
        self.workspace.mkdir()
        outside = self.base / "outside.md"
        outside.write_text("Untouched.\n")
        (self.workspace / "AGENTS.md").symlink_to(outside)
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(outside.read_text(), "Untouched.\n")

    def test_symlinked_state_directory_is_refused(self):
        self.workspace.mkdir()
        outside = self.base / "outside"
        outside.mkdir()
        (self.workspace / ".work-methods").symlink_to(outside)
        with self.assertRaises(ValueError):
            self.plan()
        self.assertEqual(list(outside.iterdir()), [])

    def test_unowned_skill_directory_is_not_replaced(self):
        skill = self.workspace / ".agents/skills/work-methods"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("Mine.\n")
        plan = self.plan()
        self.assertTrue(plan["conflicts"])
        self.assertEqual((skill / "SKILL.md").read_text(), "Mine.\n")

    def test_uninstall_preserves_changed_methods_and_all_private_state(self):
        self.install()
        method = self.workspace / ".work-methods/methods/follow-through.md"
        method.write_text("My edited method.\n")
        pending = self.workspace / ".work-methods/local/pending.md"
        pending.write_text("A promise still owed.\n")
        plan = self.setup.uninstall_plan(self.workspace)
        self.assertIn(".work-methods/methods/follow-through.md", plan["preserved"])
        self.setup.apply_plan(plan)
        self.assertEqual(method.read_text(), "My edited method.\n")
        self.assertEqual(pending.read_text(), "A promise still owed.\n")
        self.assertFalse((self.workspace / ".agents/skills/work-review").exists())
        self.assertEqual(self.setup.status(self.workspace)["methods"], "uninstalled")

    def test_interrupted_install_resumes_exact_plan(self):
        plan = self.plan()
        original = self.runtime.write_entry
        calls = 0

        def interrupted(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 3:
                raise OSError("simulated disk interruption")
            return original(*args, **kwargs)

        with mock.patch.object(self.runtime, "write_entry", interrupted):
            with self.assertRaises(OSError):
                self.setup.apply_plan(plan)
        self.assertEqual(self.setup.status(self.workspace)["methods"], "incomplete")
        self.setup.apply_plan(plan)
        self.assertEqual(self.setup.status(self.workspace)["methods"], "ready")
        self.assertEqual(self.plan()["changes"], [])

    def test_changed_file_during_interruption_blocks_resume(self):
        plan = self.plan()
        original = self.runtime.write_entry
        calls = 0

        def interrupted(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                raise OSError("simulated disk interruption")
            return original(*args, **kwargs)

        with mock.patch.object(self.runtime, "write_entry", interrupted):
            with self.assertRaises(OSError):
                self.setup.apply_plan(plan)
        first = self.workspace / plan["changes"][0]["path"]
        if first.is_symlink():
            first.unlink()
        first.write_text("A concurrent edit.\n")
        with self.assertRaises(ValueError):
            self.setup.apply_plan(plan)

    def test_optional_support_is_disabled_by_default(self):
        self.install()
        self.assertFalse((self.workspace / ".work-methods/modules/support").exists())
        self.profile["enabled_modules"] = ["support"]
        self.setup.apply_plan(self.plan())
        self.assertTrue((self.workspace / ".work-methods/modules/support/SKILL.md").exists())

    def test_unknown_agent_is_reported_without_fabricating_integration(self):
        self.profile["agent_tools"] = ["unverified-agent"]
        plan = self.plan()
        self.assertIn("unverified-agent", plan["unverified_agents"])

    def test_tampered_plan_is_rejected(self):
        plan = self.plan()
        plan["changes"][0]["path"] = "../escape"
        with self.assertRaises(ValueError):
            self.setup.apply_plan(plan)

    def test_cli_preview_emits_json(self):
        profile = self.base / "profile.json"
        profile.write_text(json.dumps(self.profile))
        result = subprocess.run([sys.executable, str(self.repo / "scripts/setup.py"), "plan", "--workspace", str(self.workspace), "--profile", str(profile)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["kind"], "install")

    def test_lock_symlink_cannot_create_file_outside_workspace(self):
        plan = self.plan()
        lock = self.workspace / ".work-methods/local/operation.lock"
        lock.parent.mkdir(parents=True)
        outside = self.base / "outside-lock"
        lock.symlink_to(outside)
        with self.assertRaises((ValueError, OSError)):
            self.setup.apply_plan(plan)
        self.assertFalse(outside.exists())

    def test_change_during_apply_is_not_overwritten(self):
        plan = self.plan()
        original = self.runtime.write_entry
        injected = False

        def concurrent(*args, **kwargs):
            nonlocal injected
            result = original(*args, **kwargs)
            if not injected:
                injected = True
                (self.workspace / "AGENTS.md").write_text("A concurrent instruction.\n")
            return result

        with mock.patch.object(self.runtime, "write_entry", concurrent):
            with self.assertRaises(ValueError):
                self.setup.apply_plan(plan)
        self.assertEqual((self.workspace / "AGENTS.md").read_text(), "A concurrent instruction.\n")

    def test_readiness_detects_missing_instruction_source_and_link_target(self):
        self.install()
        agents = self.workspace / "AGENTS.md"
        saved = agents.read_text()
        agents.write_text("Instructions replaced.\n")
        self.assertNotEqual(self.setup.status(self.workspace)["methods"], "ready")
        agents.write_text(saved)
        sources = self.workspace / ".work-methods/local/sources.json"
        source_text = sources.read_text()
        sources.unlink()
        self.assertNotEqual(self.setup.status(self.workspace)["methods"], "ready")
        sources.write_text(source_text)
        self.repo.rename(self.base / "moved-clone")
        self.assertNotEqual(self.setup.status(self.workspace)["methods"], "ready")

    def test_reported_resume_plan_can_be_applied_directly(self):
        plan = self.plan()
        with mock.patch.object(self.runtime, "write_entry", side_effect=OSError("disk interruption")):
            with self.assertRaises(OSError):
                self.setup.apply_plan(plan)
        path = Path(self.setup.status(self.workspace)["resume_plan"])
        self.setup.apply_plan(json.loads(path.read_text()))
        self.assertEqual(self.setup.status(self.workspace)["methods"], "ready")

if __name__ == "__main__":
    unittest.main()
