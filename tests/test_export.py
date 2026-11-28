"""Export-boundary tests using synthetic content and disposable Git histories."""

import importlib.util
import json
import os
from pathlib import Path
import py_compile
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "export_check.py"
PERSONAL_EMAIL = "writer" + "@" + "example.test"


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue(SCRIPT.is_file(), "The export scanner has not been implemented")
        spec = importlib.util.spec_from_file_location("export_check_under_test", SCRIPT)
        self.api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.api)
        self.temp = tempfile.TemporaryDirectory(prefix="methods export ")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name) / "candidate with spaces"
        self.root.mkdir()
        self.files = ["README.md", "export-manifest.json"]
        self.write("README.md", "# Personal methods\nKeep evidence local.\n")
        self.manifest()

    def write(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding="utf-8")

    def manifest(self, **changes):
        data = {"schema": 1, "files": self.files, "author_emails": [PERSONAL_EMAIL]}
        data.update(changes)
        self.write("export-manifest.json", json.dumps(data, indent=2) + "\n")

    def git(self, *args, author=None, committer=None):
        environment = os.environ.copy()
        environment.update({
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_AUTHOR_NAME": "Example Writer",
            "GIT_COMMITTER_NAME": "Example Writer",
            "GIT_AUTHOR_EMAIL": author or PERSONAL_EMAIL,
            "GIT_COMMITTER_EMAIL": committer or PERSONAL_EMAIL,
        })
        result = subprocess.run(
            ["git", "-c", "core.hooksPath=" + os.devnull,
             "-c", "commit.gpgsign=false", "-C", str(self.root), *args],
            env=environment, capture_output=True, check=True,
        )
        return result.stdout.decode("utf-8").strip()

    def init(self):
        self.git("init", "--quiet")

    def commit(self, message="Update generic methods", **identity):
        self.git("add", "--all")
        self.git("commit", "--quiet", "-m", message, **identity)
        return self.git("rev-parse", "HEAD")

    def assert_finding(self, findings, kind, private=None):
        output = "\n".join(findings)
        self.assertTrue(any(item.startswith(kind + " at ") for item in findings), output)
        if private:
            self.assertNotIn(private, output)

    def test_clean_tree_and_public_source_links_pass(self):
        self.write("README.md", "\n".join([
            "Use UTF-8 and SHA-256.",
            "https://github.com/example/methods",
            "https://developers.openai.com/",
            "https://docs.python.org/3/",
        ]))
        self.assertEqual([], self.api.check_tree(self.root))

    def test_content_patterns_report_locations_without_values(self):
        payloads = {
            "secret": "s" + "k-" + "a" * 24,
            "email": "person" + "@" + "example.test",
            "handle": "@" + "private_helper",
            "internal-url": "https://" + "console.private" + ".internal/cases",
            "machine-path": "/" + "Users" + "/fixture/private.txt",
            "ticket-id": "CASE" + "-" + str(314),
        }
        for kind, payload in payloads.items():
            with self.subTest(kind=kind):
                self.write("README.md", "Generic introduction.\n" + payload + "\n")
                findings = self.api.check_tree(self.root)
                self.assert_finding(findings, kind, payload)
                self.assertTrue(any("README.md:2" in item for item in findings))

    def test_secret_assignments_and_private_addresses_are_detected(self):
        payloads = [
            ("secret", "api_" + 'key = "' + "syntheticcredentialvalue" + '"'),
            ("secret", "Bearer " + "a" * 24),
            ("secret", "-----BEGIN " + "PRIVATE KEY-----"),
            ("internal-url", "https://" + "10.20.30.40" + "/logs"),
        ]
        for kind, payload in payloads:
            with self.subTest(kind=kind, length=len(payload)):
                self.write("README.md", payload)
                self.assert_finding(self.api.check_tree(self.root), kind, payload)

    def test_personal_email_exception_is_only_manifest_identity_field(self):
        self.assertEqual([], self.api.check_tree(self.root))
        self.write("README.md", PERSONAL_EMAIL)
        self.assert_finding(self.api.check_tree(self.root), "email", PERSONAL_EMAIL)

    def test_denylist_is_local_case_insensitive_and_sanitized(self):
        term = "Fictitious" + "Employer"
        denylist = Path(self.temp.name) / "local-terms.txt"
        denylist.write_text("# Local review terms\n" + term + "\n", encoding="utf-8")
        self.write("README.md", term.lower())
        self.assert_finding(self.api.check_tree(self.root, denylist), "denied-term", term.lower())

    def test_denylist_cannot_be_inside_export_tree(self):
        denylist = self.root / "private-terms.txt"
        denylist.write_text("LocalEmployer\n", encoding="utf-8")
        with self.assertRaises(self.api.ExportError):
            self.api.check_tree(self.root, denylist)

    def test_unexpected_file_is_rejected_and_private_filename_is_redacted(self):
        private = "CASE" + "-" + str(482)
        self.write(private + ".txt", "Generic text")
        findings = self.api.check_tree(self.root)
        self.assert_finding(findings, "unexpected-path", private)
        self.assert_finding(findings, "ticket-id", private)

    def test_missing_allowlisted_file_is_rejected(self):
        self.files.append("methods/missing.md")
        self.manifest()
        self.assert_finding(self.api.check_tree(self.root), "missing-file")

    def test_unreadable_directory_is_not_reported_as_an_empty_success(self):
        if os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0:
            self.skipTest("POSIX permission check requires a non-root user")
        private = self.root / "unreadable"
        private.mkdir()
        self.addCleanup(os.chmod, private, 0o700)
        private.chmod(0)
        with self.assertRaises(self.api.ExportError):
            self.api.check_tree(self.root)

    def test_allowlisted_binary_is_rejected(self):
        self.files.append("artifact.bin")
        self.manifest()
        self.write("artifact.bin", b"text\x00binary\xff")
        self.assert_finding(self.api.check_tree(self.root), "binary")

    def test_symlink_file_and_directory_are_rejected_without_reading_target(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (outside / "private.md").write_text("Keep this outside", encoding="utf-8")
        self.files.extend(["linked.md", "linked/private.md"])
        self.manifest()
        (self.root / "linked.md").symlink_to(outside / "private.md")
        (self.root / "linked").symlink_to(outside, target_is_directory=True)
        self.assert_finding(self.api.check_tree(self.root), "symlink")

    def test_manifest_paths_must_be_exact_relative_non_git_paths(self):
        bad_paths = ["../outside.md", "/absolute.md", "C:/absolute.md", "nested/../file.md",
                     "nested\\file.md", ".git/config", "file.md/"]
        for path in bad_paths:
            with self.subTest(path=path):
                self.manifest(files=["export-manifest.json", path])
                self.assert_finding(self.api.check_tree(self.root), "invalid-manifest")

    def test_manifest_duplicate_keys_and_unknown_fields_are_rejected(self):
        self.write("export-manifest.json", '{"schema": 1, "schema": 1}')
        self.assert_finding(self.api.check_tree(self.root), "invalid-manifest")
        self.manifest(extra="unreviewed metadata")
        self.assert_finding(self.api.check_tree(self.root), "invalid-manifest")

    def test_genuine_untracked_bytecode_is_skipped_but_directory_is_not_exempt(self):
        self.files.append("helper.py")
        self.manifest()
        self.write("helper.py", "value = 1\n")
        py_compile.compile(str(self.root / "helper.py"), doraise=True)
        self.assertEqual([], self.api.check_tree(self.root))
        self.write("__pycache__/private.txt", "Generic but unlisted")
        self.assert_finding(self.api.check_tree(self.root), "unexpected-path")

    def test_fake_bytecode_header_does_not_hide_untracked_content(self):
        self.write("__pycache__/private.pyc", importlib.util.MAGIC_NUMBER + b"\x00" * 12 + b"unreviewed content")
        self.assert_finding(self.api.check_tree(self.root), "unexpected-path")

    def test_python_decorator_is_code_but_comment_handle_is_private_content(self):
        self.files.append("helper.py")
        self.manifest()
        decorator = "@" + "staticmethod"
        self.write("helper.py", "class Example:\n    " + decorator + "\n    def run():\n        pass\n")
        self.assertEqual([], self.api.check_tree(self.root))
        handle = "@" + "private_helper"
        self.write("helper.py", "# " + handle + "\n")
        self.assert_finding(self.api.check_tree(self.root), "handle", handle)

    def test_scanner_and_tests_are_reviewable_without_directory_exceptions(self):
        self.files.extend(["scripts/export_check.py", "tests/test_export.py"])
        self.manifest()
        self.write("scripts/export_check.py", SCRIPT.read_bytes())
        self.write("tests/test_export.py", Path(__file__).read_bytes())
        self.assertEqual([], self.api.check_tree(self.root))

    def test_git_ignored_files_are_skipped_but_tracked_ignored_files_are_scanned(self):
        self.init()
        self.files.append(".gitignore")
        self.manifest()
        self.write(".gitignore", "ignored.tmp\n")
        payload = "s" + "k-" + "b" * 24
        self.write("ignored.tmp", payload)
        self.assertEqual([], self.api.check_tree(self.root))
        self.git("add", "--force", "ignored.tmp")
        findings = self.api.check_tree(self.root)
        self.assert_finding(findings, "unexpected-path")
        self.assert_finding(findings, "secret", payload)

    def test_clean_initial_history_and_outgoing_range_pass(self):
        self.init()
        base = self.commit("Initial generic methods")
        self.write("README.md", "Recheck the result before closing.\n")
        self.commit()
        self.assertEqual([], self.api.check_range(self.root, initial=True))
        self.assertEqual([], self.api.check_range(self.root, base=base))
        self.assertEqual([], self.api.check_range(self.root, base="HEAD"))

    def test_ambient_git_directory_does_not_override_requested_root(self):
        self.init()
        self.commit()
        previous = os.environ.get("GIT_DIR")
        os.environ["GIT_DIR"] = str(Path(self.temp.name) / "nonexistent")
        try:
            self.assertEqual([], self.api.check_range(self.root, initial=True))
        finally:
            if previous is None:
                os.environ.pop("GIT_DIR", None)
            else:
                os.environ["GIT_DIR"] = previous

    def test_history_root_cannot_silently_resolve_to_an_enclosing_repository(self):
        self.init()
        self.commit()
        nested = self.root / "nested"
        nested.mkdir()
        with self.assertRaises(self.api.ExportError):
            self.api.check_range(nested, initial=True)

    def test_deleted_intermediate_secret_remains_in_initial_and_outgoing_scan(self):
        self.init()
        base = self.commit()
        payload = "s" + "k-" + "c" * 24
        self.files.append("notes.md")
        self.manifest()
        self.write("notes.md", payload)
        contaminated = self.commit("Add example")
        (self.root / "notes.md").unlink()
        self.files.remove("notes.md")
        self.manifest()
        self.commit("Remove example")
        self.assertEqual([], self.api.check_tree(self.root))
        for kwargs in [{"initial": True}, {"base": base}]:
            findings = self.api.check_range(self.root, **kwargs)
            self.assert_finding(findings, "secret", payload)
            self.assertTrue(any(contaminated[:12] in item for item in findings))

    def test_contaminated_commit_messages_are_not_hidden_by_later_commits(self):
        self.init()
        payload = "CASE" + "-" + str(739)
        contaminated = self.commit("Handle " + payload)
        self.write("README.md", "Generic content updated\n")
        self.commit()
        findings = self.api.check_range(self.root, initial=True)
        self.assert_finding(findings, "ticket-id", payload)
        self.assertTrue(any(contaminated[:12] + " message" in item for item in findings))

    def test_author_and_committer_must_match_reviewed_final_manifest(self):
        self.init()
        workplace = "staff" + "@" + "workplace.test"
        self.commit(author=workplace, committer=workplace)
        findings = self.api.check_range(self.root, initial=True)
        self.assert_finding(findings, "unapproved-author-email", workplace)
        self.assert_finding(findings, "unapproved-committer-email", workplace)

    def test_earlier_manifest_cannot_authorize_private_identity(self):
        self.init()
        workplace = "staff" + "@" + "workplace.test"
        self.manifest(author_emails=[PERSONAL_EMAIL, workplace])
        self.commit(author=workplace)
        self.manifest()
        self.commit()
        findings = self.api.check_range(self.root, initial=True)
        self.assert_finding(findings, "unapproved-author-email", workplace)
        self.assert_finding(findings, "email", workplace)

    def test_outgoing_range_excludes_ancestors_of_base(self):
        self.init()
        payload = "CASE" + "-" + str(953)
        self.write("README.md", payload)
        self.commit()
        self.write("README.md", "Clean generic content\n")
        base = self.commit()
        self.write("README.md", "Another generic change\n")
        self.commit()
        self.assertEqual([], self.api.check_range(self.root, base=base))
        self.assert_finding(self.api.check_range(self.root, initial=True), "ticket-id", payload)

    def test_historical_symlink_is_rejected(self):
        self.init()
        self.files.append("link.md")
        self.manifest()
        (self.root / "link.md").symlink_to("README.md")
        self.commit()
        self.assert_finding(self.api.check_range(self.root, initial=True), "symlink")

    def test_invalid_range_modes_and_refs_raise_sanitized_errors(self):
        self.init()
        self.commit()
        for kwargs in [{}, {"initial": True, "base": "HEAD"},
                       {"initial": True, "head": "unknown-ref"}]:
            with self.subTest(kwargs=kwargs), self.assertRaises(self.api.ExportError):
                self.api.check_range(self.root, **kwargs)

    def test_cli_supports_initial_mode_and_returns_failure_for_findings(self):
        self.init()
        self.commit()
        command = [sys.executable, str(SCRIPT), "range", "--root", str(self.root), "--initial"]
        clean = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(0, clean.returncode, clean.stderr)
        payload = "s" + "k-" + "d" * 24
        self.write("README.md", payload)
        self.commit()
        blocked = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(1, blocked.returncode)
        self.assertNotIn(payload, blocked.stdout + blocked.stderr)


if __name__ == "__main__":
    unittest.main()
