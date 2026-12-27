#!/usr/bin/env python3
"""Uses each library of packages/ from another Bazel module: builds and runs the programs of tests/outside, of which each names one
library of Rill. Fails unless each library has exactly one.

@req REQ-NFR-010
"""

import os
import subprocess
import sys
from pathlib import Path

OUTSIDE = Path(__file__).resolve().parents[2] / "tests/outside"
PACKAGES = "@rill//packages/"
ENVIRONMENT = {name: value for name, value in os.environ.items() if not name.startswith("RILL_")}


def bazel(*arguments, **options):
    return subprocess.run(["bazel", *arguments], cwd=OUTSIDE, env=ENVIRONMENT, check=True, encoding="utf-8", **options)


def query(expression):
    return bazel("query", expression, stdout=subprocess.PIPE).stdout.split()


def main():
    bazel("build", "//...")
    found = query('kind("^_library rule$", {}...)'.format(PACKAGES))
    libraries = [label for label in found if "/tests/" not in label and not label.endswith(".tests")]
    programs = query('kind("^_binary rule$", //...)')
    named = [" and ".join(label for label in query("labels(deps, {})".format(program)) if label.startswith("@rill//")) for program in programs]
    if not libraries or sorted(named) != sorted(libraries):
        print("tests/outside needs one program for each library, which names no other one:", file=sys.stderr)
        for library in libraries:
            print("  library {}".format(library), file=sys.stderr)
        for program, names in zip(programs, named):
            print("  program {} names {}".format(program, names or "none"), file=sys.stderr)
        return 1
    for program in programs:
        bazel("run", program)
    return 0


if __name__ == "__main__":
    sys.exit(main())
