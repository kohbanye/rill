#!/usr/bin/env python3
"""Collects what a release says about its executables: evidence.py OUTPUT_DIRECTORY BUILD_LOG release|rehearsal, after a build of all.

@req REQ-VER-010, REQ-NFR-009
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NO_AXIOMS = "none: the rule of this program lists no axiom, and Rattle refuses a proof that uses one which isn't listed\n"
NO_RELEASE = "This was built to try a release. It is no release.\n"

# As a hook of Git has them, they would send each command of this script and of tools/rill to another repository than it names. They are
# GIT_NAMESPACE and what `git rev-parse --local-env-vars` lists, but for GIT_NO_REPLACE_OBJECTS, which names none, and the settings of
# `git -c`, which Git too passes on to submodules.
for name in (
    "GIT_DIR", "GIT_WORK_TREE", "GIT_IMPLICIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_CONFIG",
    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_GRAFT_FILE", "GIT_SHALLOW_FILE", "GIT_REPLACE_REF_BASE",
):
    os.environ.pop(name, None)


def said(*command, at=ROOT):
    return subprocess.run(command, cwd=at, stdout=subprocess.PIPE, encoding="utf-8", check=True).stdout.strip()


def sha256(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def collect(output, build_log, kind, verdicts, about, source=ROOT):
    """Fills a new folder with the verified executables, named like the keys of `verdicts`, and what is known about their build,
    which was in the checkout `source`."""
    for folder in (output, output / "bin", output / "verdicts"):
        folder.mkdir()
    for name, verdict in verdicts.items():
        shutil.copy(verdict, output / "bin" / name)
        axioms, listed = Path("{}.axioms".format(verdict)), output / "verdicts" / (name + ".axioms")
        if axioms.is_file():
            shutil.copy(axioms, listed)
        else:
            listed.write_text(NO_AXIOMS)
    shutil.copy(build_log, output / "verdicts/build.log")
    if kind != "release":
        (output / "NOT-A-RELEASE.txt").write_text(NO_RELEASE)

    runner = "{} {}".format(os.environ.get("ImageOS", "unknown"), os.environ.get("ImageVersion", "unknown"))
    facts = {"kind": kind, **about, "bazel_version": said("bazel", "--version", at=source), "runner_image": runner}
    (output / "build-info.txt").write_text("".join("{}={}\n".format(*fact) for fact in facts.items()))
    files = sorted("./{}".format(file.relative_to(output)) for file in output.rglob("*") if file.is_file())
    (output / "SHA256SUMS").write_text("".join("{}  {}\n".format(sha256(output / file), file) for file in files))
    print((output / "build-info.txt").read_text() + (output / "SHA256SUMS").read_text(), end="")


def rattle(home, root=ROOT):
    """The commit and compiler of this Rattle, which have to be the ones that this checkout pins."""
    lines = (root / "tools/ci/rattle-toolchain.env").read_text().splitlines()
    pinned = dict(line.split("=", 1) for line in lines if "=" in line)
    if not (home / "build/rattle").is_file():
        raise ValueError("Rattle has no compiler in {}: see Setup in docs/development.md".format(home / "build"))
    commit, compiler = said("git", "-C", home, "rev-parse", "HEAD"), sha256(home / "build/rattle")
    if commit != pinned["RATTLE_COMMIT"] or said("git", "-C", home, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("Rattle is at {}, or changed, and not the pinned {}".format(commit, pinned["RATTLE_COMMIT"]))
    if compiler != pinned["RATTLE_SHA256"]:
        raise ValueError("Rattle's compiler has the hash {} and not the pinned {}".format(compiler, pinned["RATTLE_SHA256"]))
    return {"rattle_commit": commit, "rattle_compiler_sha256": compiler}


def without_repeats(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("specification-version.json has a name twice")
    return dict(pairs)


def specifications(commit, root=ROOT):
    """The version of the specifications in this commit of Rill, whatever its checkout has by now."""
    told = json.loads(said("git", "show", commit + ":specification-version.json", at=root), object_pairs_hook=without_repeats)
    version = told.get("specifications") if isinstance(told, dict) else None
    if not isinstance(version, str) or not re.fullmatch(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)", version):
        raise ValueError("specification-version.json needs `specifications` as a text of two numbers, such as \"1.2\", and has {!r}".format(version))
    return {"rill_specifications": version}


def main():
    if len(sys.argv) != 4 or sys.argv[3] not in ("release", "rehearsal"):
        sys.exit(__doc__.split(",")[0])
    output, build_log, kind = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3]
    try:
        # Before any query, which could put another one there than the build had.
        compiler = rattle(Path(said("bazel", "info", "output_base"), "external/rattle+").resolve())
        commit = said("git", "rev-parse", "HEAD")
        version = specifications(commit)
    except ValueError as reason:
        sys.exit("::error::{}".format(reason))
    if not said("git", "ls-files", "MODULE.bazel.lock"):
        sys.exit("::error::the commit has no MODULE.bazel.lock, so nothing says which dependencies the build has to take")
    changes = said("git", "status", "--porcelain", "--untracked-files=no")
    if changes:
        sys.exit("::error::the build changed files of the commit, as Bazel does if MODULE.bazel.lock isn't up to date: {}".format(changes))
    programs = sorted(said("bazel", "query", 'kind("^_binary rule", //examples/...)').splitlines())
    expected = sorted("//examples/{0}:{0}".format(folder.name) for folder in (ROOT / "examples").iterdir() if folder.is_dir())
    if programs != expected:
        sys.exit("::error::examples/ needs one program for each folder, named like it: expected {} but found {}".format(expected, programs))
    built = Path(said("bazel", "info", "bazel-bin"), "examples")
    verdicts = {name: built / name / (name + ".verdict") for name in (label.split(":")[1] for label in programs)}
    for name, verdict in verdicts.items():
        if not verdict.is_file() or not verdict.stat().st_size:
            sys.exit("::error::examples/{} has no verified executable".format(name))
    about = {"built_and_tested": "//...", "executables_here": "//examples/...", "rill_commit": commit, **version, **compiler}
    collect(output, build_log, kind, verdicts, about)


if __name__ == "__main__":
    main()
