#!/usr/bin/env python3
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "tools" / "ci" / "policy.json").read_text(encoding="utf-8"))
CHECKED_DIRECTORIES = ["packages", "examples", "tools", "integration-tests", "benchmarks"]

SKIPPED_PROOFS = re.compile(r"\b(proved\s*=\s*False|unproved\s*=)")
AXIOM_LIST = re.compile(r"axioms\s*=\s*\[([^\]]*)\]", re.S)
PANIC_FREE_DEFAULT = re.compile(r"^\s*#!\[(never_panics|total)\]", re.M)
STUB = re.compile(r"\b(todo|unimplemented)\s*!(?!=)")
FOREIGN_CODE = re.compile(r'\bextern\b(?!\s*"Rattle")')
FOREIGN_BUILD = re.compile(r"\b(cc_deps|rust_deps|shims)\s*=")
PACKAGE_LABEL = re.compile(r'"//packages/([^":/]+)')
PINNED_ACTION = re.compile(r"[^@\s]+@[0-9a-f]{40}")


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


def without_starlark_comments(text):
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def without_line_comment(line):
    return line.split("//", 1)[0]


def build_file_problems(build_file):
    package = str(build_file.parent.relative_to(ROOT))
    text = without_starlark_comments(build_file.read_text(encoding="utf-8"))
    location = build_file.relative_to(ROOT)
    if SKIPPED_PROOFS.search(text) and package not in POLICY["unproved_allowed"]:
        yield "{}: skips proofs (REQ-VER-003)".format(location)
    for axiom_list in AXIOM_LIST.findall(text):
        for axiom in re.findall(r'"([^"]+)"', axiom_list):
            if axiom not in POLICY["axioms_allowed"]:
                yield "{}: axiom {} is not allowed (REQ-VER-004)".format(location, axiom)


def foreign_problems():
    for directory in CHECKED_DIRECTORIES:
        for build_file in files_under(directory, lambda p: p.name in {"BUILD.bazel", "BUILD"}):
            if FOREIGN_BUILD.search(without_starlark_comments(build_file.read_text(encoding="utf-8"))):
                yield "{}: links foreign code (REQ-VER-012)".format(build_file.relative_to(ROOT))
        for source in files_under(directory, lambda p: p.suffix == ".rt"):
            for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
                if FOREIGN_CODE.search(without_line_comment(line)):
                    yield "{}:{}: foreign code (REQ-VER-012)".format(source.relative_to(ROOT), line_number)


def layer_problems():
    """@req REQ-NFR-010"""
    layers = {package: depth for depth, packages in enumerate(POLICY["layers"]) for package in packages}
    for build_file in sorted((ROOT / "packages").glob("*/BUILD.bazel")):
        package = build_file.parent.name
        location = build_file.relative_to(ROOT)
        if package not in layers:
            yield "{}: no layer in tools/ci/policy.json (REQ-NFR-010)".format(location)
            continue
        for other in sorted(set(PACKAGE_LABEL.findall(without_starlark_comments(build_file.read_text(encoding="utf-8"))))):
            if layers.get(other, len(layers)) >= layers[package]:
                yield "{}: depends on {}, which is not in a layer below (REQ-NFR-010)".format(location, other)


def workflow_problems():
    for workflow in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        for line_number, line in enumerate(workflow.read_text(encoding="utf-8").splitlines(), 1):
            used = re.match(r"\s*(?:-\s*)?uses:\s*(\S+)", line)
            if used and not used[1].startswith("./") and not PINNED_ACTION.fullmatch(used[1]):
                yield "{}:{}: {} is not pinned to a commit (REQ-NFR-008)".format(workflow.relative_to(ROOT), line_number, used[1])


def library_problems():
    for library_root in sorted((ROOT / "packages").glob("*/src/lib.rt")):
        if not PANIC_FREE_DEFAULT.search(library_root.read_text(encoding="utf-8")):
            yield "{}: needs #![never_panics] or #![total] (REQ-VER-006)".format(library_root.relative_to(ROOT))
    for source in files_under("packages", lambda p: p.suffix in {".rt", ".rs"} and "src" in p.parts):
        for line_number, line in enumerate(source.read_text(encoding="utf-8").splitlines(), 1):
            if STUB.search(without_line_comment(line)):
                yield "{}:{}: stub in a library (REQ-VER-007)".format(source.relative_to(ROOT), line_number)


def main():
    problems = [
        problem
        for directory in CHECKED_DIRECTORIES
        for build_file in files_under(directory, lambda p: p.name in {"BUILD.bazel", "BUILD"})
        for problem in build_file_problems(build_file)
    ]
    for find in (library_problems, foreign_problems, layer_problems, workflow_problems):
        problems += find()

    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "error: "
    for problem in problems:
        print(prefix + problem, file=sys.stderr)
    print("policy: {} problem(s)".format(len(problems)))
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
