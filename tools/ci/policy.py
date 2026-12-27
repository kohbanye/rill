#!/usr/bin/env python3
import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "tools" / "ci" / "policy.json").read_text(encoding="utf-8"))
NOT_OURS = {".git", "third_party"}

TEXT = r'"[^"\\\n]*"'
VALUE = r"(?:" + TEXT + r"|\w+)"
GAP = r"(?:\s|//.*\n)*"
PLAIN_ATTRIBUTE = (r"#!\[" + GAP + r"\w+" + GAP + r"(?:\(" + GAP + VALUE + "(?:" + GAP + "," + GAP + VALUE + ")*" + GAP + "(?:," + GAP + r")?\)" + GAP
                   + "|=" + GAP + TEXT + GAP + r")?\][ \t]*")
PANIC_FREE_DEFAULT = re.compile(
    r"(?:[ \t]*(?:" + PLAIN_ATTRIBUTE + r")?(?://.*)?\n)*[ \t]*#!\[[ \t]*(?:never_panics|total)[ \t]*\][ \t]*(?://.*)?(?:\n|\Z)")
STUB = re.compile(r"\b(todo|unimplemented)\s*!(?!=)")
FOREIGN_CODE = re.compile(r'(?<!r#)\bextern\b(?!\s*"Rattle")')
WHOLE_LINE_COMMENT = re.compile(r"^[ \t]*//(?!.*(?:\*/|-\}|\")).*", re.M)
LOCAL_LABEL = re.compile(r"(?:@@?(?:rill)?)?//(?:packages/([^:/]+)|([^:]*))")
USED_ACTION = re.compile(r"""(?:^[ \t]*(?:-[ \t]+)?(?:&\S+[ \t]+)?|[\[{,]\s*)["']?uses["']?\s*:\s*["']?([^\s"',}\]]+)""", re.M)
WORKFLOW_COMMENT = re.compile(r"^[ \t]*#.*", re.M)
PINNED_ACTION = re.compile(r"[\w./-]+@[0-9a-f]{40}")
PLAIN_KEY = re.compile(r" *(- )?([A-Za-z_][\w-]*):(?: +(.*))?")
PLAIN_ITEM = re.compile(r" *- \w[\w./-]*")
PLAIN_VALUE = re.compile(r"[^\s\[\"'|>&*!{?%@`].*|\"[^\"\\]*\"|'[^']*'|\[(?:[\w.*/, -]|\"[\w.*/ -]*\")*\]|")
PINNED_RUNNER = re.compile(r"ubuntu-\d\d\.\d\d")
RATTLE_RULES = "@rattle//bazel:rules.bzl"
CHECKED_RULES = {"rattle_library", "rattle_binary", "rattle_test"}
CHECKED_ARGUMENTS = {"proved", "proves_on_build", "unproved", "unproved_tests", "axioms", "cc_deps", "rust_deps"}
PLAIN_ARGUMENTS = {"name", "deps", "test_deps", "crate", "size", "timeout", "visibility", "const_eval", "stack_size", "table_space"}
BUILD_FILES = ("BUILD.bazel", "BUILD")
SOURCES = {".rt", ".rs"}


def files_under(directory, accept):
    base = ROOT / directory
    if not base.is_dir():
        return
    for parent, subdirectories, names in os.walk(base):
        if Path(parent) == ROOT:
            subdirectories[:] = [d for d in subdirectories if d not in NOT_OURS]
        for name in names:
            path = Path(parent) / name
            if accept(path):
                yield path


def text_of(source):
    """A source without the lines that are only a comment. Other comments and texts stay, so they can't name what is refused,
    and nothing that is code gets lost."""
    return WHOLE_LINE_COMMENT.sub("", source.read_text(encoding="utf-8"))


def build_files(directory):
    return sorted(files_under(directory, lambda p: p.name in BUILD_FILES))


def rules_of(build_file):
    """The line and arguments of each rule in a build file, where the arguments are None if this can't check the statement.
    Starlark's calls and literals are also Python's."""
    for statement in ast.parse(build_file.read_text(encoding="utf-8")).body:
        call = statement.value if isinstance(statement, ast.Expr) else None
        name = call.func.id if isinstance(call, ast.Call) and isinstance(call.func, ast.Name) else None
        try:
            values = [ast.literal_eval(value) for value in call.args] if name else []
            arguments = {argument.arg: ast.literal_eval(argument.value) for argument in call.keywords} if name else {}
        except ValueError:
            yield statement.lineno, None
            continue
        if name == "load" and values[:1] == [RATTLE_RULES] and set(values[1:]) <= CHECKED_RULES and not arguments:
            continue
        is_checked = name in CHECKED_RULES and not values and set(arguments) <= CHECKED_ARGUMENTS | PLAIN_ARGUMENTS
        yield statement.lineno, arguments if is_checked else None


def rule_problems():
    for build_file in build_files("."):
        package = str(build_file.parent.relative_to(ROOT))
        for line_number, arguments in rules_of(build_file):
            location = "{}:{}".format(build_file.relative_to(ROOT), line_number)
            if arguments is None:
                yield "{}: only {} with these arguments, written as literals, can be checked: {}".format(
                    location, ", ".join(sorted(CHECKED_RULES)), ", ".join(sorted(CHECKED_ARGUMENTS | PLAIN_ARGUMENTS))
                )
                continue
            is_proved = arguments.get("proved", True) is True and arguments.get("proves_on_build", True) is True
            if not is_proved or arguments.get("unproved") or arguments.get("unproved_tests"):
                if package not in POLICY["unproved_allowed"]:
                    yield "{}: skips proofs (REQ-VER-003)".format(location)
            for axiom in arguments.get("axioms", []):
                if axiom not in POLICY["axioms_allowed"]:
                    yield "{}: axiom {} is not allowed (REQ-VER-004)".format(location, axiom)
            if any(arguments.get(name) is not None for name in ("cc_deps", "rust_deps")):
                yield "{}: links foreign code (REQ-VER-012)".format(location)


def source_problems():
    for source in files_under(".", lambda p: p.suffix in SOURCES):
        is_library = source.relative_to(ROOT).parts[0] == "packages"
        code = text_of(source)
        for pattern, problem in ((STUB, "stub in a library (REQ-VER-007)"), (FOREIGN_CODE, "foreign code (REQ-VER-012)")):
            for found in pattern.finditer(code):
                if pattern is FOREIGN_CODE or is_library:
                    yield "{}:{}: {}".format(source.relative_to(ROOT), code.count("\n", 0, found.start()) + 1, problem)


def packages_in(value):
    """The packages whose labels are in an argument, and the folders of other labels in this repository."""
    if isinstance(value, str):
        label = LOCAL_LABEL.match(value)
        return {label[1] or "//" + label[2]} if label else set()
    return set().union(*map(packages_in, value)) if isinstance(value, (list, tuple, dict)) else set()


def layer_problems():
    """@req REQ-NFR-010"""
    layers = {package: depth for depth, packages in enumerate(POLICY["layers"]) for package in packages}
    if len(layers) < sum(map(len, POLICY["layers"])):
        yield "tools/ci/policy.json: a package is in two layers (REQ-NFR-010)"
    for build_file in build_files("packages"):
        package = build_file.relative_to(ROOT / "packages").parts[0]
        location = build_file.relative_to(ROOT)
        if package not in layers:
            yield "{}: no layer in tools/ci/policy.json (REQ-NFR-010)".format(location)
            continue
        for line_number, arguments in rules_of(build_file):
            others = [packages_in(value) for name, value in (arguments or {}).items() if name != "visibility"]
            for other in sorted(set().union(*others) - {package}):
                if layers.get(other, len(layers)) >= layers[package]:
                    yield "{}:{}: depends on {}, which is not in a layer below (REQ-NFR-010)".format(location, line_number, other)


def workflow_problems():
    def is_workflow(path):
        return path.parent == ROOT / ".github" / "workflows" and path.suffix in (".yml", ".yaml") or path.name in ("action.yml", "action.yaml")

    for workflow in sorted(files_under(".", is_workflow)):
        text = WORKFLOW_COMMENT.sub("", workflow.read_text(encoding="utf-8"))
        for used in USED_ACTION.finditer(text):
            if not used[1].startswith("./") and not PINNED_ACTION.fullmatch(used[1]):
                line_number = text.count("\n", 0, used.start()) + 1
                yield "{}:{}: {} is not pinned to a commit (REQ-NFR-008)".format(workflow.relative_to(ROOT), line_number, used[1])


class Unreadable(Exception):
    pass


def entries_of(workflow):
    """The path, in lower case as GitHub reads keys in any, and the value of each key in a workflow, in a small part of YAML where a line means what it shows. Any other line is
    refused, such as one that goes on with the value before it, a key or an open text in quotes, an anchor or a mapping in braces."""
    text = workflow.read_text(encoding="utf-8")
    if not all(" " <= character <= "~" or character == "\n" for character in text):
        raise Unreadable("a character that is not plain ASCII")
    entries, above, block, deepest = [], [], None, None
    for number, line in enumerate(text.split("\n"), 1):
        indent = len(line) - len(line.lstrip(" "))
        if not line.strip() or block is not None and indent > block or line.lstrip(" ").startswith("#"):
            continue
        block = None
        key, item = PLAIN_KEY.fullmatch(line), PLAIN_ITEM.fullmatch(line)
        if not key and not item or deepest is not None and indent > deepest:
            raise Unreadable("line {}".format(number))
        if not key:
            deepest = indent
            continue
        column, value = indent + len(key[1] or ""), re.sub(r"(^| +)#.*", "", key[3] or "").strip()
        while above and above[-1][0] >= column:
            above.pop()
        above.append((column, key[2].lower()))
        entries.append((tuple(name for _, name in above), value))
        if value in ("|", "|-", ">", ">-"):
            block = column
        elif not PLAIN_VALUE.fullmatch(value):
            raise Unreadable("line {}".format(number))
        deepest = column if value else None
    return entries


def token_problems(name, entries):
    permissions = [entry for entry in entries if entry[0][0] == "permissions" or entry[0][:1] + entry[0][2:3] == ("jobs", "permissions")]
    if [entry for entry in permissions if entry[0][0] != "jobs"] != [(("permissions",), ""), (("permissions", "contents"), "read")]:
        yield "{}: needs `permissions:` with `contents: read` alone (REQ-VER-010)".format(name)
    for job in sorted({path[1] for path, _ in permissions if path[0] == "jobs" and len(path) > 1}):
        granted, of_job = POLICY["may_write"].get("{}:{}".format(name, job)), ("jobs", job)
        if granted is None:
            yield "{}: the job {} has permissions that `may_write` in tools/ci/policy.json doesn't give it (REQ-VER-010)".format(name, job)
            continue
        wanted = [(of_job + ("permissions",), "")] + [(of_job + ("permissions", scope), "write") for scope in granted["scopes"]]
        if [entry for entry in permissions if entry[0][:2] == of_job] != wanted:
            yield "{}: the job {} has other permissions than `may_write` gives it (REQ-VER-010)".format(name, job)
        if [value for path, value in entries if path[:2] == of_job and len(path) == 3 and path[2] == "if"] != [granted["if"]]:
            yield "{}: the job {} writes under another condition than `may_write` says (REQ-VER-010)".format(name, job)


def action_problems(name, entries):
    for path, value in entries:
        if path[-1] == "uses" and not value.startswith("./") and not PINNED_ACTION.fullmatch(value):
            yield "{}: {} is not pinned to a commit (REQ-NFR-008)".format(name, value)


def runner_problems(name, entries):
    for job in sorted({path[1] for path, _ in entries if path[0] == "jobs" and len(path) > 1}):
        runners = [value for path, value in entries if path[:2] == ("jobs", job) and path[2:3] == ("runs-on",)]
        if len(runners) != 1 or not PINNED_RUNNER.fullmatch(runners[0]):
            yield "{}: the job {} doesn't name one version of its runner, as in ubuntu-26.04 (REQ-NFR-008)".format(name, job)


def job_problems():
    folder = ROOT / ".github" / "workflows"
    for workflow in sorted(path for path in folder.glob("*") if path.suffix in (".yml", ".yaml")):
        name = str(workflow.relative_to(ROOT))
        try:
            entries = entries_of(workflow)
        except Unreadable as reason:
            yield "{}: {} is not in the plain YAML that can be checked (REQ-VER-010)".format(name, reason)
            continue
        yield from token_problems(name, entries)
        yield from runner_problems(name, entries)
        yield from action_problems(name, entries)


def library_problems():
    for folder, subfolders, _ in os.walk(ROOT / "packages"):
        for path in (Path(folder, name) for name in subfolders):
            if path.is_symlink():
                yield "{}: is a link to a folder, which is not checked (REQ-VER-006)".format(path.relative_to(ROOT))
    for library_root in sorted(files_under("packages", lambda p: p.parent.name == "src" and p.name in ("lib.rt", "lib.rs"))):
        if not PANIC_FREE_DEFAULT.match(text_of(library_root)):
            yield "{}: needs #![never_panics] or #![total] on a line of its own, after only // comments and attributes such as #![name(\"text\")] (REQ-VER-006)".format(library_root.relative_to(ROOT))


def main():
    problems = [
        problem
        for find in (library_problems, rule_problems, source_problems, layer_problems, workflow_problems, job_problems)
        for problem in find()
    ]

    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "error: "
    for problem in problems:
        print(prefix + problem, file=sys.stderr)
    print("policy: {} problem(s)".format(len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
