#!/usr/bin/env python3
"""Check reviewed files and Git history before publication.

Manifest schema: {"schema": 1, "files": [relative paths], "author_emails": [...]}.
The manifest at the proposed head is the authority for the entire outgoing range.
Only its author_emails field and commit identity fields may contain those emails.
An optional denylist is a UTF-8 file outside the candidate, one literal term per
line; empty lines and lines beginning with # are ignored. No source contents or
matched values are included in diagnostics. These checks supplement human review.

check_tree/check_range return findings. ExportError means malformed arguments,
an unreadable input, or unverifiable Git history. CLI exit codes: 0 clean,
1 findings, 2 input/read failure. All operations are local and read-only.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
from urllib.parse import urlsplit


MANIFEST = "export-manifest.json"
EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?\.[A-Za-z]{2,}")
PATTERNS = [
    ("email", EMAIL),
    ("handle", re.compile(r"(?<![\w/@])@[A-Za-z][A-Za-z0-9_]{2,31}\b")),
    ("ticket-id", re.compile(r"\b[A-Z][0-9A-Z]{1,9}-[1-9][0-9]{0,8}\b")),
    ("machine-path", re.compile(r"/(?:Users|home|private/var/folders)/[^\s\"'<>]+|[A-Za-z]:\\Users\\[^\s\"'<>]+")),
    ("secret", re.compile(r"\b(?:sk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b")),
    ("secret", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/-]{12,}={0,2}", re.I)),
    ("secret", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("secret", re.compile(r"\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password|passwd|secret)\b[\"']?\s*[:=]\s*[\"'][^\"'\s]{8,}[\"']", re.I)),
]
URL = re.compile(r"https?://[^\s<>\"'()]+", re.I)
STANDARDS = {"UTF-8", "UTF-16", "UTF-32", "SHA-1", "SHA-256", "SHA-384", "SHA-512", "ISO-8601"}


class ExportError(ValueError):
    """The export cannot be verified; messages contain no private input values."""


def _root(path):
    root = Path(path).resolve()
    if not root.is_dir():
        raise ExportError("candidate root is not a directory")
    return root


def _terms(root, denylist):
    if denylist is None:
        return []
    path = Path(denylist).resolve()
    if path == root or root in path.parents:
        raise ExportError("denylist must remain outside the export tree")
    try:
        return [re.compile(re.escape(line.strip()), re.I)
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip() and not line.lstrip().startswith("#")]
    except (OSError, UnicodeError):
        raise ExportError("cannot read local denylist") from None


def _internal_url(value):
    try:
        host = (urlsplit(value).hostname or "").lower().rstrip(".")
        if not host:
            return False
        if host == "localhost" or host.endswith((".local", ".internal", ".corp", ".intranet")):
            return True
        if "." not in host and ":" not in host:
            return True
        if host.endswith((".slack.com", ".atlassian.net")):
            return host not in {"api.slack.com", "docs.slack.com"}
        if host.split(".")[0] in {"intranet", "jira", "grafana", "admin", "logs"}:
            return True
        try:
            return not ipaddress.ip_address(host).is_global
        except ValueError:
            return False
    except ValueError:
        return True


def _matches(text, terms, identity_email=False):
    for kind, pattern in PATTERNS:
        if identity_email and kind == "email":
            continue
        for match in pattern.finditer(text):
            if kind == "ticket-id" and match.group() in STANDARDS:
                continue
            yield kind, match.start(), match.end()
    for match in URL.finditer(text):
        if _internal_url(match.group()):
            yield "internal-url", match.start(), match.end()
    for pattern in terms:
        for match in pattern.finditer(text):
            yield "denied-term", match.start(), match.end()


def _safe_location(location, terms):
    spans = sorted((start, end) for _, start, end in _matches(location, terms))
    merged = []
    for start, end in spans:
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(end, merged[-1][1]))
        else:
            merged.append((start, end))
    for start, end in reversed(merged):
        location = location[:start] + "[redacted]" + location[end:]
    return re.sub(r"[\x00-\x1f\x7f]", "?", location)


def _decorator_starts(text):
    """Recognize Python syntax, without exempting comments or string values."""
    try:
        parsed = ast.parse(text)
    except (SyntaxError, ValueError):
        return set()
    lines = text.splitlines(keepends=True)
    starts = set()
    for node in ast.walk(parsed):
        for decorator in getattr(node, "decorator_list", []):
            line = lines[decorator.lineno - 1]
            if line.lstrip().startswith("@"):
                starts.add(sum(map(len, lines[:decorator.lineno - 1])) + line.index("@"))
    return starts


def _scan(text, location, terms, identity_email=False, python_source=False):
    safe = _safe_location(location, terms)
    decorators = _decorator_starts(text) if python_source else set()
    return {f"{kind} at {safe}:{text.count(chr(10), 0, start) + 1}"
            for kind, start, _ in _matches(text, terms, identity_email)
            if not (kind == "handle" and start in decorators)}


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _relative_path(value):
    return (isinstance(value, str) and bool(value)
            and "\\" not in value and not re.search(r"[\x00-\x1f\x7f]", value)
            and not re.match(r"[A-Za-z]:", value)
            and not PurePosixPath(value).is_absolute()
            and not any(part in {"", ".", "..", ".git"} for part in value.split("/")))


def _manifest(raw):
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object)
        if (not isinstance(data, dict) or set(data) != {"schema", "files", "author_emails"}
                or type(data["schema"]) is not int or data["schema"] != 1):
            raise ValueError()
        files, authors = data["files"], data["author_emails"]
        if (not isinstance(files, list) or not all(_relative_path(item) for item in files)
                or len(set(files)) != len(files) or MANIFEST not in files):
            raise ValueError()
        if (not isinstance(authors, list) or not authors
                or not all(isinstance(item, str) and EMAIL.fullmatch(item) for item in authors)
                or len(set(authors)) != len(authors)):
            raise ValueError()
        return data
    except (ValueError, TypeError, UnicodeError):
        raise ExportError("invalid export manifest") from None


def _git(root, *arguments):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update({"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0"})
    try:
        result = subprocess.run(
            ["git", "--no-replace-objects", "-c", "core.fsmonitor=false",
             "-C", str(root), *arguments], env=environment, capture_output=True,
        )
    except OSError:
        raise ExportError("cannot run local Git reader") from None
    if result.returncode:
        raise ExportError("local Git read failed")
    return result.stdout


def _decode_paths(raw):
    try:
        return {item.decode("utf-8") for item in raw.split(b"\x00") if item}
    except UnicodeError:
        raise ExportError("non-UTF-8 Git filename cannot be reviewed") from None


def _require_git_root(root):
    actual = Path(os.fsdecode(_git(root, "rev-parse", "--show-toplevel").removesuffix(b"\n"))).resolve()
    if actual != root:
        raise ExportError("candidate must be the Git worktree root")


def _walk_error(_error):
    raise ExportError("cannot enumerate candidate directory")


def _build_bytecode(path, raw):
    """Recognize current-interpreter caches whose header matches local source.

    Tracked files never use this exclusion. Bytecode is never deserialized.
    """
    if path.parent.name != "__pycache__" or len(raw) <= 16 or not raw.startswith(importlib.util.MAGIC_NUMBER):
        return False
    match = re.fullmatch(r"(.+)\." + re.escape(sys.implementation.cache_tag) + r"(?:\.opt-([12]))?\.pyc", path.name)
    if not match:
        return False
    source = path.parent.parent / (match.group(1) + ".py")
    if source.is_symlink():
        return False
    try:
        flags = int.from_bytes(raw[4:8], "little")
        if raw[16] & 0x7f != ord("c"):
            return False
        if flags in {1, 3}:
            return raw[8:16] == importlib.util.source_hash(source.read_bytes())
        info = source.stat()
        return (flags == 0 and int.from_bytes(raw[8:12], "little") == int(info.st_mtime) & 0xffffffff
                and int.from_bytes(raw[12:16], "little") == info.st_size & 0xffffffff)
    except OSError:
        return False


def _filesystem_entries(root):
    tracked = set()
    if (root / ".git").exists():
        _require_git_root(root)
        tracked = _decode_paths(_git(root, "ls-files", "-z", "--cached"))
        paths = tracked | _decode_paths(_git(root, "ls-files", "-z", "--others", "--exclude-standard"))
    else:
        paths = set()
        for directory, directories, files in os.walk(root, followlinks=False, onerror=_walk_error):
            if Path(directory) == root and ".git" in directories:
                directories.remove(".git")
            for name in list(directories):
                path = Path(directory) / name
                if path.is_symlink():
                    paths.add(path.relative_to(root).as_posix())
                    directories.remove(name)
            paths.update((Path(directory) / name).relative_to(root).as_posix() for name in files
                         if not (Path(directory) == root and name == ".git"))
    entries = {}
    for name in sorted(paths):
        path = root / name
        try:
            cursor = root
            linked = False
            for part in PurePosixPath(name).parts:
                cursor /= part
                if cursor.is_symlink():
                    linked = True
                    break
            if linked:
                entries[name] = ("120000", b"")
                continue
            mode = path.lstat().st_mode
            if not stat.S_ISREG(mode):
                entries[name] = ("special", b"")
                continue
            raw = path.read_bytes()
            if name not in tracked and _build_bytecode(path, raw):
                continue
            entries[name] = ("100644", raw)
        except FileNotFoundError:
            entries[name] = ("missing", b"")
        except OSError:
            raise ExportError("cannot read candidate file") from None
    return entries


def _git_entries(root, commit):
    entries = {}
    for row in _git(root, "ls-tree", "-rz", "--full-tree", commit).split(b"\x00"):
        if not row:
            continue
        header, path = row.split(b"\t", 1)
        mode, kind, object_id = header.decode("ascii").split()
        try:
            name = path.decode("utf-8")
        except UnicodeError:
            raise ExportError("non-UTF-8 Git filename cannot be reviewed") from None
        raw = _git(root, "cat-file", "blob", object_id) if kind == "blob" and mode != "120000" else b""
        entries[name] = (mode, raw)
    return entries


def _inspect(entries, reviewed, location, terms):
    findings = set()
    allowed = set(reviewed["files"])
    authors = set(reviewed["author_emails"])
    for name, (mode, raw) in entries.items():
        where = location + name
        safe = _safe_location(where, terms)
        findings.update(_scan(name, where + " filename", terms))
        if name not in allowed:
            findings.add("unexpected-path at " + safe)
        if mode == "120000":
            findings.add("symlink at " + safe)
            continue
        if mode == "missing":
            findings.add("missing-file at " + safe)
            continue
        if mode not in {"100644", "100755"}:
            findings.add("unsupported-file at " + safe)
            continue
        try:
            content = raw.decode("utf-8")
            if re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", content):
                raise UnicodeError()
        except UnicodeError:
            findings.add("binary at " + safe)
            continue
        if name == MANIFEST:
            try:
                data = _manifest(raw)
            except ExportError:
                findings.add("invalid-manifest at " + safe)
                continue
            for missing in set(data["files"]) - set(entries):
                findings.add("missing-file at " + _safe_location(location + missing, terms))
            for email in data["author_emails"]:
                findings.update(_scan(email, where + " author_emails", terms, identity_email=email in authors))
            data["author_emails"] = ["<approved identity>" if email in authors else email
                                     for email in data["author_emails"]]
            content = json.dumps(data, ensure_ascii=False, indent=2)
            where += " decoded JSON"
        findings.update(_scan(content, where, terms, python_source=name.endswith(".py")))
    return findings


def _reviewed_manifest(entries, location):
    if MANIFEST not in entries or entries[MANIFEST][0] not in {"100644", "100755"}:
        return None, ["invalid-manifest at " + location + MANIFEST]
    try:
        return _manifest(entries[MANIFEST][1]), []
    except ExportError:
        return None, ["invalid-manifest at " + location + MANIFEST]


def check_tree(root: Path, denylist: Path | None = None) -> list[str]:
    """Inspect candidate files, including untracked files that Git does not ignore."""
    root = _root(root)
    terms = _terms(root, denylist)
    entries = _filesystem_entries(root)
    manifest, problems = _reviewed_manifest(entries, "")
    return problems if problems else sorted(_inspect(entries, manifest, "", terms))


def _resolve(root, reference):
    if not isinstance(reference, str) or not reference or reference.startswith("-") or re.search(r"[\x00-\x20]", reference):
        raise ExportError("invalid Git reference argument")
    return _git(root, "rev-parse", "--verify", "--end-of-options", reference + "^{commit}").decode("ascii").strip()


def _commit_metadata(root, commit, reviewed, terms):
    where = "commit " + commit[:12] + " "
    try:
        headers, message = _git(root, "cat-file", "commit", commit).decode("utf-8").split("\n\n", 1)
    except (UnicodeError, ValueError):
        return {"invalid-commit-metadata at " + where.rstrip()}
    findings = _scan(message, where + "message", terms)
    found = set()
    for line in headers.splitlines():
        if line.startswith(("author ", "committer ")):
            kind = line.split(" ", 1)[0]
            match = re.fullmatch(r"(?:author|committer) (.*) <([^<>]*)> -?\d+ [+-]\d{4}", line)
            if kind in found or not match:
                findings.add("invalid-commit-metadata at " + where + kind)
                continue
            found.add(kind)
            name, email = match.groups()
            if email not in reviewed["author_emails"]:
                findings.add("unapproved-" + kind + "-email at " + where + kind)
            findings.update(_scan(name, where + kind + " name", terms))
            findings.update(_scan(email, where + kind + " identity", terms, identity_email=True))
        elif not line.startswith(("tree ", "parent ")):
            findings.update(_scan(line, where + "metadata", terms))
    if found != {"author", "committer"}:
        findings.add("invalid-commit-metadata at " + where.rstrip())
    return findings


def check_range(root: Path, base: str | None = None, head: str = "HEAD",
                initial: bool = False, denylist: Path | None = None) -> list[str]:
    """Inspect all reachable initial history, or every commit beyond an ancestor base."""
    if initial == (base is not None):
        raise ExportError("choose exactly one of initial or base")
    root = _root(root)
    terms = _terms(root, denylist)
    _require_git_root(root)
    if _git(root, "rev-parse", "--is-shallow-repository").strip() != b"false":
        raise ExportError("complete Git history is required")
    grafts = Path(os.fsdecode(_git(root, "rev-parse", "--git-path", "info/grafts").strip()))
    if not grafts.is_absolute():
        grafts = root / grafts
    if grafts.exists() and grafts.stat().st_size:
        raise ExportError("history grafts prevent complete verification")
    head_id = _resolve(root, head)
    selection = [head_id]
    if base is not None:
        base_id = _resolve(root, base)
        _git(root, "merge-base", "--is-ancestor", base_id, head_id)
        selection.append("^" + base_id)
    entries = _git_entries(root, head_id)
    reviewed, problems = _reviewed_manifest(entries, "commit " + head_id[:12] + " ")
    if problems:
        return problems
    findings = set()
    commits = _git(root, "rev-list", "--reverse", *selection).decode("ascii").splitlines()
    for commit in commits:
        tree = entries if commit == head_id else _git_entries(root, commit)
        findings.update(_inspect(tree, reviewed, "commit " + commit[:12] + " ", terms))
        if MANIFEST not in tree:
            findings.add("invalid-manifest at commit " + commit[:12] + " " + MANIFEST)
        findings.update(_commit_metadata(root, commit, reviewed, terms))
    return sorted(findings)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    tree = commands.add_parser("tree")
    history = commands.add_parser("range")
    for command in (tree, history):
        command.add_argument("--root", type=Path, required=True)
        command.add_argument("--denylist", type=Path)
    modes = history.add_mutually_exclusive_group(required=True)
    modes.add_argument("--initial", action="store_true")
    modes.add_argument("--base")
    history.add_argument("--head", default="HEAD")
    args = parser.parse_args(argv)
    try:
        if args.command == "tree":
            findings = check_tree(args.root, args.denylist)
        else:
            findings = check_range(args.root, args.base, args.head, args.initial, args.denylist)
    except ExportError as error:
        print("Export verification unavailable: " + str(error), file=sys.stderr)
        return 2
    for finding in findings:
        print(finding)
    if not findings:
        print("Export checks passed; human content review is still required.")
    return 1 if findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
