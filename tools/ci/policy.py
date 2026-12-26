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

PANIC_FREE_DEFAULT = re.compile(r"^\s*#!\[(never_panics|total)\]", re.M)
STUB = re.compile(r"\b(todo|unimplemented)\s*!(?!=)")
FOREIGN_CODE = re.compile(r'(?<!r#)\bextern\b(?!\s*"Rattle")')
COMMENT_EDGES = {"/*": re.compile(r"/\*|\*/"), "{-": re.compile(r"\{-|-\}")}
LINE_COMMENT = r"(?://|--)[^\n]*"
RAW_TEXT = r'\b[bc]?r(\#*)".*?"\1'
TEXT = r'"(?:\\.|[^"\\])*"'
CHARACTER = r"'(?:\\.[^'\n]*|[^'\\\n])'"
NOT_CODE = re.compile("|".join([LINE_COMMENT, r"/\*|\{-", RAW_TEXT, TEXT, CHARACTER]), re.S)
LOCAL_LABEL = re.compile(r"(?:@@?(?:rill)?)?//(?:packages/([^:/]+)|([^:]*))")
USED_ACTION = re.compile(r"""(?:^[ \t]*(?:-[ \t]+)?|[{,]\s*)["']?uses["']?\s*:\s*["']?([^\s"',}]+)""", re.M)
WORKFLOW_COMMENT = re.compile(r"^\s*#.*", re.M)
PINNED_ACTION = re.compile(r"[^@\s]+@[0-9a-f]{40}")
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
            subdirectories[:] = [d for d in subdirectories if d not in NOT_OURS and not d.startswith("bazel-")]
        for name in names:
            path = Path(parent) / name
            if accept(path):
                yield path


def end_of_comment(text, start):
    """Where the block comment ends that starts at `start`. Those of Rattle and of AnTT nest."""
    depth, opening = 0, text[start : start + 2]
    for edge in COMMENT_EDGES[opening].finditer(text, start):
        depth += 1 if edge.group() == opening else -1
        if depth == 0:
            return edge.end()
    return len(text)


def code_of(source):
    """A source without its literals and comments, also those of its contracts, and with the same lines. `"Rattle"` stays,
    since it may name an ABI."""
    text, code, at = source.read_text(encoding="utf-8"), "", 0
    while True:
        found = NOT_CODE.search(text, at)
        if not found:
            return code + text[at:]
        end = end_of_comment(text, found.start()) if found.group() in COMMENT_EDGES else found.end()
        skipped = text[found.start() : end]
        code += text[at : found.start()] + (skipped if skipped == '"Rattle"' else " " + "\n" * skipped.count("\n"))
        at = end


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
        code = code_of(source)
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


def library_problems():
    for library_root in sorted(files_under("packages", lambda p: p.parent.name == "src" and p.name in ("lib.rt", "lib.rs"))):
        if not PANIC_FREE_DEFAULT.search(code_of(library_root)):
            yield "{}: needs #![never_panics] or #![total] (REQ-VER-006)".format(library_root.relative_to(ROOT))


def main():
    problems = [
        problem
        for find in (library_problems, rule_problems, source_problems, layer_problems, workflow_problems)
        for problem in find()
    ]

    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "error: "
    for problem in problems:
        print(prefix + problem, file=sys.stderr)
    print("policy: {} problem(s)".format(len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
