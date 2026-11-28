import contextlib
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import tempfile


STATE = ".work-methods/local/install.json"
OPERATION = ".work-methods/local/operation.json"
PORTABLE_FILES = {
    "methods/evidence-and-decisions.md": ".work-methods/methods/evidence-and-decisions.md",
    "methods/follow-through.md": ".work-methods/methods/follow-through.md",
    "methods/learning-and-sync.md": ".work-methods/methods/learning-and-sync.md",
    "templates/workspace/run.md": ".work-methods/templates/run.md",
    "templates/workspace/decision.json": ".work-methods/templates/decision.json",
    "templates/workspace/action.json": ".work-methods/templates/action.json",
    "templates/workspace/pending.md": ".work-methods/templates/pending.md",
}
OPTIONAL_FILES = {
    "support": {
        "modules/support/SKILL.md": ".work-methods/modules/support/SKILL.md",
    },
}
TEMPLATE_SOURCES = {
    source for source in PORTABLE_FILES if source.startswith("templates/workspace/")
}
TEMPLATE_DEFAULTS = {
    "classification": {"one-off"},
    "promotion_state": {"local"},
    "status": {"pending", "unclaimed"},
}


def portable_files(enabled_modules=()):
    files = dict(PORTABLE_FILES)
    for module in enabled_modules:
        files.update(OPTIONAL_FILES.get(module, {}))
    return files


def all_portable_files():
    files = dict(PORTABLE_FILES)
    for module_files in OPTIONAL_FILES.values():
        files.update(module_files)
    return files


def portable_source(installed_path):
    for source, installed in all_portable_files().items():
        if installed == installed_path:
            return source
    return None


def validate_portable_content(source, text):
    if source not in TEMPLATE_SOURCES:
        return
    if source.endswith(".json"):
        def unique_object(pairs):
            value = {}
            for key, item in pairs:
                if key in value:
                    raise ValueError("duplicate template key")
                value[key] = item
            return value

        try:
            value = json.loads(text, object_pairs_hook=unique_object)
        except (TypeError, ValueError):
            raise ValueError("Blank template must contain valid JSON") from None

        def blank(item, key=None):
            if item in (None, ""):
                return True
            if isinstance(item, dict):
                return all(blank(child, child_key) for child_key, child in item.items())
            if isinstance(item, list):
                return not item
            if key == "schema":
                return isinstance(item, int) and not isinstance(item, bool) and item > 0
            return isinstance(item, str) and item in TEMPLATE_DEFAULTS.get(key, set())

        if not isinstance(value, dict) or not blank(value):
            raise ValueError("Template contains populated workplace data")
        return

    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if source.endswith("pending.md"):
        valid = (
            len(lines) == 3
            and lines[0].startswith("# ")
            and lines[1].startswith("|")
            and lines[1].endswith("|")
            and lines[2].startswith("|")
            and lines[2].endswith("|")
            and set(lines[2]) <= {"|", "-", " ", ":"}
        )
    else:
        valid = (
            bool(lines)
            and lines[0].startswith("# ")
            and all(line.startswith("- ") and line.endswith(":") for line in lines[1:])
        )
    if not valid:
        raise ValueError("Template contains populated workplace data")


def encoded(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2) + "\n"


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def read_json(path, default=None):
    path = Path(path)
    return json.loads(path.read_text()) if path.is_file() else default


def git(root, *args, check=True):
    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=45)
    if check and result.returncode:
        raise ValueError("Git operation failed: " + " ".join(args[:2]))
    return result.stdout.strip() if result.returncode == 0 else None


def entry(path):
    path = Path(path)
    if path.is_symlink():
        return {"kind": "link", "target": os.readlink(path)}
    if path.is_file():
        return {"kind": "file", "text": path.read_text()}
    if path.exists():
        return {"kind": "directory"}
    return None


def file_entry(text):
    return {"kind": "file", "text": text}


def destination(workspace, relative):
    workspace = Path(workspace).resolve()
    rel = PurePosixPath(relative)
    if rel.is_absolute() or ".." in rel.parts or "\\" in str(relative) or not rel.parts:
        raise ValueError("Invalid managed path")
    path = workspace / str(rel)
    cursor = workspace
    for part in rel.parts[:-1]:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ValueError("Symlinked destination directory: " + str(rel))
    if not path.parent.resolve().is_relative_to(workspace):
        raise ValueError("Destination escapes workspace")
    return path


def atomic_text(path, text, private=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".methods-write-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o600 if private else 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_entry(path, value):
    path = Path(path)
    if value is None:
        if path.exists() or path.is_symlink():
            path.unlink()
    elif value["kind"] == "file":
        atomic_text(path, value["text"], "/local/" in path.as_posix())
    elif value["kind"] == "link":
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            raise ValueError("Cannot replace unowned path")
        path.symlink_to(value["target"], target_is_directory=True)
    else:
        raise ValueError("Unsupported file operation")


def seal(plan):
    plan["id"] = digest({k: v for k, v in plan.items() if k != "id"})
    return plan


def validate_plan(plan):
    if plan.get("schema") != 1 or plan.get("id") != digest({k: v for k, v in plan.items() if k != "id"}):
        raise ValueError("Plan changed or has an unsupported schema; generate a new plan")
    if plan.get("conflicts"):
        raise ValueError("Resolve plan conflicts before applying")
    workspace = Path(plan["workspace"]).resolve()
    for change in plan["changes"]:
        destination(workspace, change["path"])
    for name, expected in plan.get("source_checks", {}).items():
        if entry(Path(name)) != expected:
            raise ValueError("Source changed since review; generate a new plan")
    return workspace


@contextlib.contextmanager
def workspace_lock(workspace):
    import fcntl

    path = destination(workspace, ".work-methods/local/operation.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError("Operation lock must be a regular local file")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError("Another operation is running for this workspace") from error
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def preflight(plan, workspace, operation):
    resuming = operation and not operation.get("complete")
    if resuming and operation["plan"]["id"] != plan["id"]:
        raise ValueError("Resume the pending exact plan before another operation")
    current = read_json(destination(workspace, STATE))
    if resuming and current == plan["state_after"]:
        pass
    elif current != plan["state_before"]:
        raise ValueError("Installed state changed since review")
    for change in plan["changes"]:
        actual = entry(destination(workspace, change["path"]))
        allowed = [change["before"]]
        if resuming:
            allowed.append(change["after"])
        if actual not in allowed:
            raise ValueError("Target changed since review: " + change["path"])


def apply_files(plan):
    workspace = validate_plan(plan)
    op_path = destination(workspace, OPERATION)
    operation = read_json(op_path)
    if operation and operation.get("complete") and operation["plan"]["id"] == plan["id"]:
        if read_json(destination(workspace, STATE)) == plan["state_after"]:
            return
    preflight(plan, workspace, operation)
    with workspace_lock(workspace):
        operation = read_json(op_path)
        preflight(plan, workspace, operation)
        if not operation or operation.get("complete"):
            operation = {"plan": plan, "complete": False, "completed_paths": []}
            atomic_text(op_path, encoded(operation), private=True)
        for change in plan["changes"]:
            path = destination(workspace, change["path"])
            current = entry(path)
            if current not in (change["before"], change["after"]):
                raise ValueError("Target changed during apply: " + change["path"])
            if current != change["after"]:
                write_entry(path, change["after"])
            if change["path"] not in operation["completed_paths"]:
                operation["completed_paths"].append(change["path"])
            atomic_text(op_path, encoded(operation), private=True)
        atomic_text(destination(workspace, STATE), encoded(plan["state_after"]), private=True)
        operation["complete"] = True
        atomic_text(op_path, encoded(operation), private=True)


def change(workspace, relative, after):
    before = entry(destination(workspace, relative))
    return {"path": relative, "before": before, "after": after} if before != after else None
