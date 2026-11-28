#!/usr/bin/env python3
"""Review generic method changes and publish one exact commit from a disposable clone."""
import argparse
import contextlib
import copy
import difflib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import runtime as rt
from scripts import export_check as export

SYNCABLE = set(rt.all_portable_files())
RECEIPT = ".work-methods/local/publication.json"


def git(root, *args, data=None, env=None, check=True):
    environment = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    environment.update({"GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"})
    environment.update(env or {})
    try:
        result = subprocess.run(["git", "--no-replace-objects", "-c", "core.hooksPath=/dev/null",
                                 "-c", "core.fsmonitor=false", "-C", str(root), *map(str, args)],
                                input=data, capture_output=True, env=environment, timeout=45)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Git operation unavailable; existing baselines were preserved") from None
    if result.returncode and check:
        raise ValueError("Git operation failed; inspect source/publication status before retrying")
    return result.stdout if result.returncode == 0 else None


def textgit(root, *args, **kwargs):
    value = git(root, *args, **kwargs)
    return value.decode().strip() if value is not None else None


def local_json(workspace, relative):
    path = rt.destination(workspace, relative)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Local metadata must be a regular file")
    return rt.read_json(path)


def installation(workspace):
    workspace = Path(workspace).expanduser().resolve()
    state = local_json(workspace, rt.STATE)
    if not state or not state.get("active"):
        raise ValueError("Install work methods in this workspace first")
    root = Path(state["repository"]).resolve()
    if workspace.is_relative_to(root) or root.is_relative_to(workspace):
        raise ValueError("The work project and personal clone must be separate")
    return workspace, root, state


def remote_url(root):
    fetch = textgit(root, "remote", "get-url", "--all", "origin").splitlines()
    push = textgit(root, "remote", "get-url", "--push", "--all", "origin").splitlines()
    if len(fetch) != 1 or fetch != push:
        raise ValueError("One matching origin fetch/push URL is required")
    return fetch[0]


def remote_head(remote):
    refs = textgit(Path.cwd(), "ls-remote", remote, "refs/heads/main").split()
    if not refs:
        raise ValueError("The remote main branch is missing")
    return refs[0]


def ancestor(root, earlier, later):
    return git(root, "merge-base", "--is-ancestor", earlier, later, check=False) is not None


def publication_present(clone, remote, target):
    live = remote_head(remote)
    if git(clone, "cat-file", "-e", live + "^{commit}", check=False) is None:
        git(clone, "fetch", "--no-tags", remote, live)
    return ancestor(clone, target, live)


def clean_source(root):
    if Path(textgit(root, "rev-parse", "--show-toplevel")).resolve() != root:
        raise ValueError("Installed repository must be the clone root")
    if textgit(root, "branch", "--show-current") != "main":
        raise ValueError("Source clone must be on main")
    if textgit(root, "status", "--porcelain=v1", "--untracked-files=all"):
        raise ValueError("Source clone has dirty, staged or untracked files")
    return textgit(root, "rev-parse", "HEAD")


@contextlib.contextmanager
def publication_clone(remote):
    with tempfile.TemporaryDirectory(prefix="methods-publication-", dir="/tmp") as temporary:
        root = Path(temporary).resolve() / "candidate"
        git(Path(temporary), "clone", "--quiet", "--no-local", "--no-tags", "--no-checkout", "--branch", "main", remote, root)
        yield root


def tree(root, commit):
    files = {}
    for row in git(root, "ls-tree", "-rz", "--full-tree", commit).split(b"\0"):
        if not row:
            continue
        header, name = row.split(b"\t", 1)
        mode, kind, oid = header.decode().split()
        if kind != "blob" or mode not in ("100644", "100755"):
            raise ValueError("Only regular UTF-8 files may enter the reviewed tree")
        try:
            files[name.decode()] = {"kind": "file", "text": git(root, "cat-file", "blob", oid).decode("utf-8"), "mode": mode}
        except UnicodeError:
            raise ValueError("Non-text source cannot be reviewed by method sync") from None
    return files


def validate_templates(files):
    for relative in rt.TEMPLATE_SOURCES:
        value = files.get(relative)
        if value is not None:
            if value.get("kind") != "file":
                raise ValueError("Portable template must be a regular file")
            rt.validate_portable_content(relative, value["text"])


def materialize(root, files):
    for relative, value in files.items():
        path = rt.destination(root, relative)
        rt.atomic_text(path, value["text"])
        path.chmod(0o755 if value["mode"] == "100755" else 0o644)


def verify_export(root, base, head, denylist):
    findings = export.check_tree(root, denylist=denylist)
    findings += export.check_range(root, base=base, head=head, denylist=denylist)
    if findings:
        raise ValueError("Export review failed: " + "; ".join(findings))


def candidate(root, base, files, identity, message, timestamp, reviewed=None):
    git(root, "read-tree", base)
    for relative, value in files.items():
        if relative not in SYNCABLE or value["kind"] != "file":
            raise ValueError("Only installed portable methods and templates are publication inputs")
        rt.validate_portable_content(relative, value["text"])
        oid = textgit(root, "hash-object", "-w", "--no-filters", "--stdin", data=value["text"].encode())
        git(root, "update-index", "--add", "--cacheinfo", value["mode"], oid, relative)
    tree_id = textgit(root, "write-tree")
    environment = {"GIT_AUTHOR_NAME": identity["name"], "GIT_AUTHOR_EMAIL": identity["email"],
                   "GIT_COMMITTER_NAME": identity["name"], "GIT_COMMITTER_EMAIL": identity["email"],
                   "GIT_AUTHOR_DATE": f"{timestamp} +0000", "GIT_COMMITTER_DATE": f"{timestamp} +0000"}
    head = textgit(root, "-c", "commit.gpgSign=false", "commit-tree", tree_id, "-p", base,
                   data=(message.rstrip("\n") + "\n").encode(), env=environment)
    raw = git(root, "cat-file", "commit", head).decode()
    result = {"base": base, "head": head, "tree": tree_id, "commit": raw,
              "files": files, "identity": identity, "message": message, "timestamp": timestamp}
    if reviewed is not None and result != reviewed:
        raise ValueError("Rebuilt candidate differs from the reviewed commit")
    git(root, "update-ref", "refs/heads/main", head)
    materialize(root, tree(root, head))
    return result


def diff(before, after, name):
    return "".join(difflib.unified_diff((before or {}).get("text", "").splitlines(True),
                                      (after or {}).get("text", "").splitlines(True),
                                      fromfile="before/" + name, tofile="after/" + name))


def make_plan(workspace, direction=None, message="methods: update personal rule", denylist=None):
    if direction not in (None, "pull", "push"):
        raise ValueError("Direction must be pull or push")
    workspace, source, before = installation(workspace)
    pending = local_json(workspace, RECEIPT)
    operation = local_json(workspace, rt.OPERATION)
    if operation and not operation.get("complete"):
        raise ValueError("Resume the pending exact operation before planning another sync")
    supersedes = None
    if pending and not pending.get("complete"):
        if not direction or pending.get("source_started") or pending.get("remote_verified"):
            raise ValueError("Resume the pending plan; an unverified rejected candidate requires an explicit replacement direction")
        supersedes = pending
    source_head = clean_source(source)
    remote = remote_url(source)
    identity = {"name": textgit(source, "config", "user.name"), "email": textgit(source, "config", "user.email")}
    if not all(identity.values()) or any("\n" in value for value in identity.values()):
        raise ValueError("Set one personal Git name and email in the source clone")
    denylist = Path(denylist).resolve() if denylist is not None else None
    deny_check = rt.entry(denylist) if denylist else None
    if denylist and (deny_check is None or deny_check["kind"] != "file"):
        raise ValueError("Local denylist must be a readable regular file")
    with publication_clone(remote) as clone:
        upstream_head = textgit(clone, "rev-parse", "HEAD")
        if not ancestor(clone, source_head, upstream_head):
            raise ValueError("Source contains unpushed or divergent commits")
        if supersedes:
            old = supersedes["plan"]
            if old["remote"] != remote or old["repository"] != str(source) or old["workspace"] != str(workspace):
                raise ValueError("Pending publication belongs to a different source or remote")
            if ancestor(clone, old["target_commit"], upstream_head):
                raise ValueError("The prior candidate is already published; resume its exact reviewed local update first")
        upstream = tree(clone, upstream_head)
        original = tree(clone, source_head)
        validate_templates(upstream)
        validate_templates(original)
        materialize(clone, upstream)
        verify_export(clone, source_head, upstream_head, denylist)
        local_before, final, outgoing, conflicts, diffs = {}, {}, {}, [], []
        for path, managed in sorted(before["managed"].items()):
            relative = rt.portable_source(path)
            if relative is None:
                continue
            local = rt.entry(rt.destination(workspace, path))
            remote_value = upstream.get(relative)
            if not local or local.get("kind") != "file" or not remote_value:
                conflicts.append(path + ": missing or non-file method needs explicit repair")
                continue
            rt.validate_portable_content(relative, local["text"])
            rt.validate_portable_content(relative, remote_value["text"])
            upstream_value = rt.file_entry(remote_value["text"])
            baseline = before.get("baseline", {}).get(path)
            local_before[path] = local
            chosen = None
            if local == upstream_value:
                chosen = upstream_value
            elif direction == "pull":
                chosen = upstream_value
            elif direction == "push":
                chosen = local
            elif local == baseline:
                chosen = upstream_value
            elif upstream_value == baseline:
                chosen = local
            else:
                conflicts.append(path + ": baseline missing or both sides changed; review a direction or merge")
            if chosen is not None:
                final[path] = chosen
                if chosen != upstream_value:
                    outgoing[relative] = {**chosen, "mode": remote_value["mode"]}
                diffs.append({"path": path, "local": diff(local, chosen, relative),
                              "publication": diff(upstream_value, chosen, relative)})
        if not local_before:
            raise ValueError("No installed generic methods are eligible for sync")
        publication = None
        target = upstream_head
        if outgoing and not conflicts:
            publication = candidate(clone, upstream_head, outgoing, identity, message, int(time.time()))
            target = publication["head"]
            verify_export(clone, upstream_head, target, denylist)
        after_tree = tree(clone, target)
        validate_templates(after_tree)
        source_changes = [{"path": path, "before": original.get(path), "after": after_tree.get(path),
                           "diff": diff(original.get(path), after_tree.get(path), path)}
                          for path in sorted(set(original) | set(after_tree)) if original.get(path) != after_tree.get(path)]
        after = copy.deepcopy(before)
        after["source_commit"] = target
        for path, value in final.items():
            after["managed"][path] = value
            after.setdefault("baseline", {})[path] = value
        changes = [item for path, value in final.items() if (item := rt.change(workspace, path, value))]
        return rt.seal({"schema": 1, "kind": "sync", "workspace": str(workspace), "repository": str(source),
                        "source_checks": {}, "state_before": before, "state_after": after, "changes": changes,
                        "conflicts": conflicts, "local_before": local_before, "diffs": diffs,
                        "direction": direction, "remote": remote, "remote_head": upstream_head,
                        "source_head": source_head, "target_commit": target, "source_before": original,
                        "source_tree_before": textgit(clone, "rev-parse", source_head + "^{tree}"),
                        "source_tree_after": textgit(clone, "rev-parse", target + "^{tree}"),
                        "source_after": after_tree, "source_changes": source_changes, "publication": publication,
                        "supersedes": supersedes,
                        "denylist": str(denylist) if denylist else None, "denylist_check": deny_check})


def source_entry(source, relative):
    path = rt.destination(source, relative)
    value = rt.entry(path)
    if value and value["kind"] == "file":
        value["mode"] = "100755" if path.stat().st_mode & 0o111 else "100644"
    return value


def check_source(plan, receipt):
    source = Path(plan["repository"])
    validate_templates(plan["source_before"])
    validate_templates(plan["source_after"])
    if remote_url(source) != plan["remote"] or textgit(source, "branch", "--show-current") != "main":
        raise ValueError("Source branch or remote changed since review")
    head = textgit(source, "rev-parse", "HEAD")
    if head not in ({plan["source_head"], plan["target_commit"]} if receipt else {plan["source_head"]}):
        raise ValueError("Source HEAD changed since review")
    recovering = receipt and receipt.get("source_started")
    if not recovering:
        clean_source(source)
    expected = plan["source_after"] if head == plan["target_commit"] else plan["source_before"]
    for path in set(plan["source_before"]) | set(plan["source_after"]):
        actual = source_entry(source, path)
        allowed = [expected.get(path)]
        if recovering and head == plan["source_head"]:
            allowed = [plan["source_before"].get(path), plan["source_after"].get(path)]
        if actual not in allowed:
            raise ValueError("Source file changed since review")
    tracked = set(textgit(source, "ls-files", "--others", "--exclude-standard").splitlines())
    if tracked - set(plan["source_after"]):
        raise ValueError("Unrelated source files appeared during sync")
    index_tree = textgit(source, "write-tree")
    allowed_index = {plan["source_tree_after"] if head == plan["target_commit"] else plan["source_tree_before"]}
    if recovering and head == plan["source_head"]:
        allowed_index.add(plan["source_tree_after"])
    if index_tree not in allowed_index:
        raise ValueError("Source index changed since review; staged content was preserved")
    return source, head


def check_local(plan, receipt):
    workspace = rt.validate_plan(plan)
    state = local_json(workspace, rt.STATE)
    if state not in ([plan["state_before"], plan["state_after"]] if receipt else [plan["state_before"]]):
        raise ValueError("Installed state changed since review")
    if plan["denylist"] and rt.entry(Path(plan["denylist"])) != plan["denylist_check"]:
        raise ValueError("Local denylist changed since review")
    for path, before in plan["local_before"].items():
        allowed = [before]
        if receipt:
            allowed.append(plan["state_after"]["managed"][path])
        if rt.entry(rt.destination(workspace, path)) not in allowed:
            raise ValueError("Installed method changed since review")
    operation = local_json(workspace, rt.OPERATION)
    if operation and not operation.get("complete") and operation["plan"]["id"] != plan["id"]:
        raise ValueError("Another local operation needs recovery first")
    return workspace


def push_candidate(clone, remote, commit):
    git(clone, "-c", "remote.origin.mirror=false", "push", "--no-follow-tags", remote, commit + ":refs/heads/main")


def save_receipt(workspace, receipt):
    path = rt.destination(workspace, RECEIPT)
    if path.is_symlink():
        raise ValueError("Publication receipt cannot be a symlink")
    rt.atomic_text(path, rt.encoded(receipt), private=True)


def advance_source(plan, clone, receipt, workspace):
    source, head = check_source(plan, receipt)
    if head == plan["target_commit"]:
        return
    # Fetch reviewed objects only; working files are written from their raw reviewed bytes.
    git(source, "fetch", "--no-tags", "--no-write-fetch-head", str(clone), plan["target_commit"])
    receipt["source_started"] = True
    save_receipt(workspace, receipt)
    for change in plan["source_changes"]:
        path = rt.destination(source, change["path"])
        actual = source_entry(source, change["path"])
        if actual not in (change["before"], change["after"]):
            raise ValueError("Source changed during its reviewed update")
        if actual != change["after"]:
            after = change["after"]
            rt.write_entry(path, None if after is None else rt.file_entry(after["text"]))
            if after:
                path.chmod(0o755 if after["mode"] == "100755" else 0o644)
    git(source, "read-tree", plan["target_commit"])
    git(source, "update-ref", "refs/heads/main", plan["target_commit"], plan["source_head"])
    check_source(plan, receipt)


def apply_plan(plan):
    if "plan" in plan and "completed_paths" in plan:
        plan = plan["plan"]
    if plan.get("kind") != "sync":
        raise ValueError("Expected a reviewed sync plan")
    workspace = Path(plan["workspace"]).resolve()
    receipt = local_json(workspace, RECEIPT)
    if receipt and not receipt.get("complete") and receipt["plan"]["id"] != plan["id"]:
        if plan.get("supersedes") != receipt or receipt.get("source_started") or receipt.get("remote_verified"):
            raise ValueError("Resume the pending exact publication before another operation")
    receipt = receipt if receipt and receipt["plan"]["id"] == plan["id"] else None
    check_local(plan, receipt)
    check_source(plan, receipt)
    current = remote_head(plan["remote"])
    if not receipt and current != plan["remote_head"]:
        raise ValueError("Remote advanced after review; create a new plan")
    with publication_clone(plan["remote"]) as clone:
        live_head = textgit(clone, "rev-parse", "HEAD")
        if not receipt and live_head != plan["remote_head"]:
            raise ValueError("Remote changed while preparing apply; create a new plan")
        already_published = ancestor(clone, plan["target_commit"], live_head)
        if receipt and live_head != plan["remote_head"] and not already_published:
            raise ValueError("Remote advanced without this candidate; review an explicit replacement plan")
        if plan.get("supersedes") and ancestor(clone, plan["supersedes"]["plan"]["target_commit"], live_head):
            raise ValueError("Prior candidate was published after replacement review; recover that exact plan first")
        publication = plan["publication"]
        if publication:
            rebuilt = candidate(clone, publication["base"], publication["files"], publication["identity"],
                                publication["message"], publication["timestamp"], reviewed=publication)
            verify_export(clone, rebuilt["base"], rebuilt["head"], plan["denylist"])
        else:
            materialize(clone, tree(clone, plan["target_commit"]))
            verify_export(clone, plan["source_head"], plan["target_commit"], plan["denylist"])
        if tree(clone, plan["target_commit"]) != plan["source_after"]:
            raise ValueError("Reviewed source target tree changed")
        receipt = receipt or {"plan": plan, "complete": False, "source_started": False, "remote_verified": False}
        check_local(plan, receipt)
        check_source(plan, receipt)
        save_receipt(workspace, receipt)
        if publication and not already_published:
            try:
                push_candidate(clone, plan["remote"], plan["target_commit"])
            except ValueError:
                # A response loss can follow a successful push; read the remote before retrying.
                if not publication_present(clone, plan["remote"], plan["target_commit"]):
                    raise ValueError("Publication failed; exact candidate is pending, baseline unchanged") from None
        if not publication_present(clone, plan["remote"], plan["target_commit"]):
            raise ValueError("Publication cannot be verified; reconciliation remains pending")
        receipt["remote_verified"] = True
        save_receipt(workspace, receipt)
        check_local(plan, receipt)
        advance_source(plan, clone, receipt, workspace)
        rt.apply_files(plan)
        receipt["complete"] = True
        save_receipt(workspace, receipt)
    return {"state": "synced", "source_commit": plan["target_commit"], "remote_verified": True}


def status(workspace):
    workspace, source, state = installation(workspace)
    receipt = local_json(workspace, RECEIPT)
    operation = local_json(workspace, rt.OPERATION)
    if receipt and not receipt.get("complete"):
        return {"state": "publication-pending", "resume_plan": str(workspace / RECEIPT),
                "candidate": receipt["plan"]["target_commit"], "remote_verified": receipt.get("remote_verified", False)}
    if operation and not operation.get("complete"):
        return {"state": "local-update-pending", "resume_plan": str(workspace / rt.OPERATION)}
    plan = make_plan(workspace)
    value = "conflict" if plan["conflicts"] else "local-changes" if plan["publication"] else "upstream-changes" if plan["changes"] or plan["source_changes"] else "synced"
    return {"state": value, "conflicts": plan["conflicts"], "source_commit": plan["source_head"], "remote_commit": plan["remote_head"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    preview = commands.add_parser("plan")
    preview.add_argument("--workspace", required=True)
    preview.add_argument("--direction", choices=("pull", "push"))
    preview.add_argument("--message", default="methods: update personal rule")
    preview.add_argument("--denylist")
    commands.add_parser("status").add_argument("--workspace", required=True)
    commands.add_parser("apply").add_argument("--plan", required=True)
    args = parser.parse_args()
    try:
        if args.command == "apply":
            plan = rt.read_json(args.plan)
            if "plan" in plan:
                plan = plan["plan"]
            result = apply_plan(plan)
        elif args.command == "plan":
            result = make_plan(args.workspace, args.direction, args.message, args.denylist)
        else:
            result = status(args.workspace)
        print(rt.encoded(result), end="")
    except (ValueError, OSError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
