#!/usr/bin/env python3
import ast
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "tools" / "ci" / "policy.json").read_text(encoding="utf-8"))
CHECKED_DIRECTORIES = ["packages", "examples", "experiments", "tests", "tools", "integration-tests", "benchmarks"]

PANIC_FREE_DEFAULT = re.compile(r"^\s*#!\[(never_panics|total)\]", re.M)
STUB = re.compile(r"\b(todo|unimplemented)\s*!(?!=)")
FOREIGN_CODE = re.compile(r'(?<!r#)\bextern\b(?!\s*"Rattle")')
COMMENT = r"//[^\n]*|/\*.*?\*/"
RAW_TEXT = r'\bb?r(\#*)".*?"\1'
TEXT = r'"(?:\\.|[^"\\])*"'
CHARACTER = r"'(?:\\[^\n]*?|[^'\\\n])'"
NOT_CODE = re.compile("|".join([COMMENT, RAW_TEXT, TEXT, CHARACTER]), re.S)
PACKAGE_LABEL = re.compile(r"(?:@@?(?:rill)?)?//packages/([^:/]+)")
USED_ACTION = re.compile(r"""(?<![\w-])["']?uses["']?\s*:\s*["']?([^\s"',}]+)""")
WORKFLOW_COMMENT = re.compile(r"(?:^|(?<=\s))#[^\n]*", re.M)
PINNED_ACTION = re.compile(r"[^@\s]+@[0-9a-f]{40}")
BUILD_FILES = ("BUILD.bazel", "BUILD")
SOURCES = {".rt", ".rs"}


def files_under(directory, accept):
    base = ROOT / directory
    if not base.is_dir():
        return
    for parent, subdirectories, names in os.walk(base):
        subdirectories[:] = [d for d in subdirectories if not d.startswith("bazel-")]
        for name in names:
            path = Path(parent) / name
            if accept(path):
                yield path


def code_of(source):
    """A source without its comments and literals, but for `"Rattle"`, which may name an ABI. Its lines keep their numbers."""
    def blank(found):
        return found.group() if found.group() == '"Rattle"' else " " + "\n" * found.group().count("\n")

    return NOT_CODE.sub(blank, source.read_text(encoding="utf-8"))


def rattle_rules(build_file):
    """The calls of Rattle's rules in a build file. Starlark's calls and literals are also Python's."""
    for node in ast.walk(ast.parse(build_file.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id.startswith("rattle_"):
            yield node


def renamed_rules(build_file):
    for node in ast.walk(ast.parse(build_file.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "load":
            for name in node.keywords:
                if isinstance(name.value, ast.Constant) and str(name.value.value).startswith("rattle_"):
                    yield node


def is_literally(node, value):
    return isinstance(node, ast.Constant) and node.value is value


def rule_problems():
    for directory in CHECKED_DIRECTORIES:
        for build_file in files_under(directory, lambda p: p.name in BUILD_FILES):
            package = str(build_file.parent.relative_to(ROOT))
            for load in renamed_rules(build_file):
                yield "{}:{}: load Rattle's rules by their own names, so that they can be checked".format(
                    build_file.relative_to(ROOT), load.lineno
                )
            for rule in rattle_rules(build_file):
                location = "{}:{}".format(build_file.relative_to(ROOT), rule.lineno)
                arguments = {argument.arg: argument.value for argument in rule.keywords}
                if rule.args or None in arguments:
                    yield "{}: name each argument, so that it can be checked".format(location)
                is_proved = not {"unproved", "unproved_tests"} & set(arguments) and all(
                    is_literally(arguments.get(name, ast.Constant(True)), True) for name in ("proved", "proves_on_build")
                )
                if not is_proved and package not in POLICY["unproved_allowed"]:
                    yield "{}: skips proofs (REQ-VER-003)".format(location)
                axioms = arguments.get("axioms", ast.List([]))
                allowed = isinstance(axioms, ast.List) and all(
                    isinstance(axiom, ast.Constant) and axiom.value in POLICY["axioms_allowed"] for axiom in axioms.elts
                )
                if not allowed:
                    yield "{}: names an axiom that is not allowed (REQ-VER-004)".format(location)
                if any(not is_literally(arguments.get(name, ast.Constant(None)), None) for name in ("cc_deps", "rust_deps", "shims")):
                    yield "{}: links foreign code (REQ-VER-012)".format(location)


def source_problems():
    for directory in CHECKED_DIRECTORIES:
        for source in files_under(directory, lambda p: p.suffix in SOURCES):
            is_library = directory == "packages" and "src" in source.parts
            code = code_of(source)
            for pattern, problem in ((STUB, "stub in a library (REQ-VER-007)"), (FOREIGN_CODE, "foreign code (REQ-VER-012)")):
                for found in pattern.finditer(code):
                    if pattern is FOREIGN_CODE or is_library:
                        yield "{}:{}: {}".format(source.relative_to(ROOT), code.count("\n", 0, found.start()) + 1, problem)


def dependencies(rule):
    """The packages that a rule depends on, and whether all of its dependencies are written out."""
    found, is_written_out = set(), True
    for argument in rule.keywords:
        if argument.arg in ("deps", "test_deps"):
            for label in argument.value.elts if isinstance(argument.value, ast.List) else [None]:
                if isinstance(label, ast.Constant) and isinstance(label.value, str):
                    package = PACKAGE_LABEL.match(label.value)
                    found |= {package[1]} if package else set()
                else:
                    is_written_out = False
    return found, is_written_out


def layer_problems():
    """@req REQ-NFR-010"""
    layers = {package: depth for depth, packages in enumerate(POLICY["layers"]) for package in packages}
    for build_file in sorted(files_under("packages", lambda p: p.name in BUILD_FILES)):
        package = build_file.relative_to(ROOT / "packages").parts[0]
        location = build_file.relative_to(ROOT)
        if package not in layers:
            yield "{}: no layer in tools/ci/policy.json (REQ-NFR-010)".format(location)
            continue
        for rule in rattle_rules(build_file):
            others, is_written_out = dependencies(rule)
            if not is_written_out:
                yield "{}:{}: write the dependencies as a list of labels (REQ-NFR-010)".format(location, rule.lineno)
            for other in sorted(others - {package}):
                if layers.get(other, len(layers)) >= layers[package]:
                    yield "{}:{}: depends on {}, which is not in a layer below (REQ-NFR-010)".format(location, rule.lineno, other)


def workflow_problems():
    for workflow in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        text = WORKFLOW_COMMENT.sub("", workflow.read_text(encoding="utf-8"))
        for used in USED_ACTION.finditer(text):
            if not used[1].startswith("./") and not PINNED_ACTION.fullmatch(used[1]):
                line_number = text.count("\n", 0, used.start()) + 1
                yield "{}:{}: {} is not pinned to a commit (REQ-NFR-008)".format(workflow.relative_to(ROOT), line_number, used[1])


def library_problems():
    for library_root in sorted((ROOT / "packages").glob("*/src/lib.rt")):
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
