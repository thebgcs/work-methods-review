import argparse
import copy
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import runtime as rt

START = "<!-- work-methods:start -->"
END = "<!-- work-methods:end -->"
IGNORE_START = "# work-methods:start"
IGNORE_END = "# work-methods:end"


def block(text, start, end):
    if start not in text and end not in text:
        return None
    if text.count(start) != 1 or text.count(end) != 1 or text.index(end) < text.index(start):
        raise ValueError("Malformed managed instruction block")
    return text[text.index(start):text.index(end) + len(end)]


def with_block(text, new, start, end):
    old = block(text, start, end)
    if old:
        return text.replace(old, new.rstrip("\n"), 1)
    return text + ("\n" if text and not text.endswith("\n") else "") + new.rstrip("\n") + "\n"


def without_block(text, start, end):
    old = block(text, start, end)
    return text.replace(old + ("\n" if old + "\n" in text else ""), "", 1) if old else text


def read_source(root, relative, checks):
    path = root / relative
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        raise ValueError("Source symlink is not a distributable file")
    value = rt.entry(path)
    if not value or value["kind"] != "file":
        raise ValueError("Missing source file: " + relative)
    checks[str(path)] = value
    return value["text"]


def validate_profile(profile):
    if profile.get("schema") != 1 or not profile.get("workspace_id") or not profile.get("role"):
        raise ValueError("Fill workspace_id and role in the schema-1 local profile")
    if not isinstance(profile.get("responsibilities"), list):
        raise ValueError("Responsibilities must be a list")
    if set(profile.get("enabled_modules", [])) - {"support"}:
        raise ValueError("Unknown optional module")
    if not isinstance(profile.get("agent_tools", []), list):
        raise ValueError("Agent tools must be a list")
    ZoneInfo(profile["timezone"])


def make_plan(workspace, profile=None, sources=None, root=ROOT):
    root = Path(root).resolve()
    workspace = Path(workspace).expanduser().resolve()
    if workspace.is_relative_to(root) or root.is_relative_to(workspace):
        raise ValueError("Use a workspace separate from the personal clone")
    state_path = rt.destination(workspace, rt.STATE)
    before = rt.read_json(state_path)
    profile = copy.deepcopy(profile or rt.read_json(rt.destination(workspace, ".work-methods/local/profile.json")))
    if not profile:
        raise ValueError("Provide a local profile for the initial installation")
    validate_profile(profile)
    checks, expected, conflicts = {}, {}, []
    for source, installed in rt.portable_files(profile.get("enabled_modules", [])).items():
        text = read_source(root, source, checks)
        rt.validate_portable_content(source, text)
        expected[installed] = rt.file_entry(text)
    for skill in ("work-setup", "work-methods", "work-review"):
        read_source(root, "skills/" + skill + "/SKILL.md", checks)
        expected[".agents/skills/" + skill] = {"kind": "link", "target": str(root / "skills" / skill)}
    if "support" in profile.get("enabled_modules", []):
        expected[".agents/skills/work-support"] = {"kind": "link", "target": str(root / "modules/support")}
    guard = rt.destination(workspace, "AGENTS.md")
    if guard.is_symlink():
        checks[str(guard)] = rt.entry(guard)
        if not guard.resolve().is_relative_to(workspace):
            raise ValueError("Instruction link escapes workspace")
    instruction = str(guard.resolve().relative_to(workspace))
    rt.destination(workspace, instruction)
    fragment = read_source(root, "templates/workspace/AGENTS.fragment.md", checks).rstrip("\n")
    ignore = IGNORE_START + "\n.work-methods/\n.agents/skills/work-setup\n.agents/skills/work-methods\n.agents/skills/work-review\n.agents/skills/work-support\n" + IGNORE_END
    owned_blocks = {instruction: (START, END, fragment), ".gitignore": (IGNORE_START, IGNORE_END, ignore)}
    previous = before.get("managed", {}) if before else {}
    for path, (start, end, content) in owned_blocks.items():
        current = rt.entry(rt.destination(workspace, path))
        if current and current["kind"] != "file":
            conflicts.append(path)
            continue
        text = current["text"] if current else ""
        existing = block(text, start, end)
        old_block = before.get("blocks", {}).get(path, {}).get("text") if before else None
        if existing is not None and existing not in (content, old_block):
            conflicts.append(path)
        expected[path] = rt.file_entry(with_block(text, content, start, end))
    changes = []
    for relative, after in expected.items():
        current = rt.entry(rt.destination(workspace, relative))
        if relative not in owned_blocks and current is not None and current not in (after, previous.get(relative)):
            conflicts.append(relative)
        candidate = rt.change(workspace, relative, after)
        if candidate:
            changes.append(candidate)
    for relative, old in previous.items():
        if relative not in expected and relative not in before.get("blocks", {}):
            current = rt.entry(rt.destination(workspace, relative))
            if current == old:
                changes.append({"path": relative, "before": current, "after": None})
            elif current is not None:
                conflicts.append(relative)
    defaults = {
        ".work-methods/local/profile.json": rt.encoded(profile),
        ".work-methods/local/sources.json": rt.encoded(sources) if sources is not None else read_source(root, "templates/workspace/sources.json", checks),
        ".work-methods/local/pending.md": read_source(root, "templates/workspace/pending.md", checks),
        ".work-methods/local/decisions.jsonl": "",
        ".work-methods/local/runs/.keep": "",
        ".work-methods/local/proposals/.keep": "",
    }
    for relative, content in defaults.items():
        current = rt.entry(rt.destination(workspace, relative))
        replace = relative.endswith("profile.json") or (relative.endswith("sources.json") and sources is not None)
        if current is None or replace:
            candidate = rt.change(workspace, relative, rt.file_entry(content))
            if candidate:
                changes.append(candidate)
    tracked = rt.git(workspace, "ls-files", "--", ".work-methods", ".agents/skills/work-setup", ".agents/skills/work-methods", ".agents/skills/work-review", ".agents/skills/work-support", check=False)
    if tracked:
        conflicts.append("Managed runtime/registration paths are already tracked; ignore rules do not untrack them")
    blocks = {p: {"start": s, "end": e, "text": t, "created": before.get("blocks", {}).get(p, {}).get("created", rt.entry(rt.destination(workspace, p)) is None) if before else rt.entry(rt.destination(workspace, p)) is None} for p, (s, e, t) in owned_blocks.items()}
    after = {
        "schema": 1,
        "active": True,
        "repository": str(root),
        "source_commit": rt.git(root, "rev-parse", "HEAD", check=False),
        "bundle": rt.digest(checks),
        "managed": {path: value for path, value in expected.items() if path not in owned_blocks},
        "blocks": blocks,
        "baseline": {path: value for path, value in expected.items() if path.startswith(".work-methods/")},
    }
    return rt.seal({
        "schema": 1,
        "kind": "install",
        "workspace": str(workspace),
        "repository": str(root),
        "source_checks": checks,
        "state_before": before,
        "state_after": after,
        "changes": changes,
        "conflicts": sorted(set(conflicts)),
        "unverified_agents": [agent for agent in profile.get("agent_tools", []) if agent != "codex"],
    })


def apply_plan(plan):
    if "plan" in plan and "completed_paths" in plan:
        plan = plan["plan"]
    rt.apply_files(plan)
    return status(Path(plan["workspace"]))


def status(workspace):
    workspace = Path(workspace).expanduser().resolve()
    state = rt.read_json(rt.destination(workspace, rt.STATE))
    operation = rt.read_json(rt.destination(workspace, rt.OPERATION))
    if operation and not operation.get("complete"):
        return {"methods": "incomplete", "resume_plan": str(workspace / rt.OPERATION)}
    if not state:
        return {"methods": "not-installed"}
    changed = [p for p, v in state["managed"].items() if rt.entry(rt.destination(workspace, p)) != v]
    for relative, value in state["managed"].items():
        if value["kind"] == "link" and not (rt.destination(workspace, relative) / "SKILL.md").is_file():
            changed.append(relative + " (missing target)")
    for relative, info in state["blocks"].items():
        current = rt.entry(rt.destination(workspace, relative))
        try:
            current_block = block(current["text"], info["start"], info["end"]) if current and current["kind"] == "file" else None
        except ValueError:
            current_block = None
        if current_block != info["text"]:
            changed.append(relative + " (managed block)")
    for name in ("profile.json", "sources.json", "decisions.jsonl", "pending.md"):
        path = rt.destination(workspace, ".work-methods/local/" + name)
        if not path.is_file() or path.is_symlink():
            changed.append(".work-methods/local/" + name)
    return {
        "methods": "uninstalled" if not state["active"] else "modified" if changed else "ready",
        "source_commit": state.get("source_commit"),
        "changed": changed,
    }


def uninstall_plan(workspace):
    workspace = Path(workspace).expanduser().resolve()
    before = rt.read_json(rt.destination(workspace, rt.STATE))
    if not before:
        raise ValueError("Workspace has no installation to remove")
    changes, preserved = [], []
    for relative, value in before["managed"].items():
        current = rt.entry(rt.destination(workspace, relative))
        if current == value:
            changes.append({"path": relative, "before": current, "after": None})
        elif current is not None:
            preserved.append(relative)
    for relative, info in before["blocks"].items():
        current = rt.entry(rt.destination(workspace, relative))
        if current and current["kind"] == "file" and block(current["text"], info["start"], info["end"]) == info["text"]:
            text = without_block(current["text"], info["start"], info["end"])
            after = None if not text and info["created"] else rt.file_entry(text)
            changes.append({"path": relative, "before": current, "after": after})
        elif current:
            preserved.append(relative)
    after = copy.deepcopy(before)
    after["active"] = False
    after["preserved"] = preserved
    return rt.seal({"schema": 1, "kind": "uninstall", "workspace": str(workspace), "repository": before["repository"], "state_before": before, "state_after": after, "source_checks": {}, "changes": changes, "conflicts": [], "preserved": preserved})


def main():
    parser = argparse.ArgumentParser(description="Preview and install personal work methods")
    sub = parser.add_subparsers(dest="command", required=True)
    preview = sub.add_parser("plan")
    preview.add_argument("--workspace", required=True)
    preview.add_argument("--profile")
    preview.add_argument("--sources")
    apply = sub.add_parser("apply")
    apply.add_argument("--plan", required=True)
    status_parser = sub.add_parser("status")
    status_parser.add_argument("--workspace", required=True)
    uninstall = sub.add_parser("uninstall")
    uninstall.add_argument("--workspace", required=True)
    mode = uninstall.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply")
    args = parser.parse_args()
    try:
        if args.command == "plan":
            result = make_plan(args.workspace, rt.read_json(args.profile) if args.profile else None, rt.read_json(args.sources) if args.sources else None)
        elif args.command == "apply":
            result = apply_plan(rt.read_json(args.plan))
        elif args.command == "status":
            result = status(args.workspace)
        elif args.apply:
            plan = rt.read_json(args.apply)
            if plan["kind"] != "uninstall" or Path(plan["workspace"]).resolve() != Path(args.workspace).resolve():
                raise ValueError("Uninstall plan does not match the workspace")
            result = apply_plan(plan)
        else:
            result = uninstall_plan(args.workspace)
        print(rt.encoded(result), end="")
    except (OSError, ValueError, KeyError) as error:
        print(str(error), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
