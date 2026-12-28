#!/usr/bin/env python3
"""tools/ci/new_application.py FOLDER: makes an application in a repository of its own with `tools/rill new`, clones that with its
submodules, as GitHub's checkout does, and runs the commands of the workflow that `tools/rill` wrote there. The steps that use an action
are left out, and what they would have restored is missing, as in the first run on GitHub. The commit of this checkout has to be on GitHub.

@req REQ-DX-003
"""

import os
import re
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = "trial"
WORKFLOW = ".github/workflows/verify.yml"
AUTHOR = ("-c", "user.name=Trial", "-c", "user.email=trial@example.invalid")
FAILED = "failure()"
# Each condition in the workflow, and whether it holds where no cache is restored.
CONDITIONS = {
    "": True,
    "steps.restore.outputs.cache-matched-key == ''": True,
    "steps.again.outcome == 'success' && steps.again.outputs.cache-matched-key == ''": True,
}
# What the variables of the repository are, if nobody has set them.
EXPRESSIONS = {"${{ vars.VERIFY_ANYWAY }}": ""}

Step = namedtuple("Step", "name condition environment command")


class Unknown(Exception):
    """The workflow has something that this script can't run as GitHub does."""


def steps_of(workflow):
    """The steps that have a command, and the names of the others."""
    _, _, text = workflow.partition("\n    steps:\n")
    found, left_out = [], []
    for part in re.split(r"^      - ", text, flags=re.M)[1:]:
        keys = {}
        for key in re.finditer(r"^(?:        )?([\w-]+):(?: (.*))?\n((?:          .*\n|\n)*)", part, re.M):
            inside = re.sub(r"^          ", "", key[3], flags=re.M).rstrip("\n")
            keys[key[1]] = inside if key[2] in (None, "|") else key[2]
        if "uses" in keys:
            left_out.append(keys.get("name", keys["uses"]))
            continue
        if not {"name", "run"} <= set(keys) <= {"name", "run", "if", "env"}:
            raise Unknown("the keys {} of a step".format(", ".join(keys)))
        environment = dict(line.split(": ", 1) for line in keys.get("env", "").splitlines())
        for name, value in environment.items():
            environment[name] = EXPRESSIONS.get(value, value)
        for value in (keys["run"], *environment.values()):
            if "${{" in value:
                raise Unknown("the expression in {}".format(value))
        if keys.get("if", "") not in {FAILED, *CONDITIONS}:
            raise Unknown("the condition {}".format(keys["if"]))
        found.append(Step(keys["name"], keys.get("if", ""), environment, keys["run"]))
    if not found:
        raise Unknown("a workflow without commands")
    return found, left_out


def run(steps, folder):
    """Whether all steps succeeded. After one that didn't, only those for a failure run."""
    has_failed = False
    for step in steps:
        if has_failed if step.condition == FAILED else not has_failed and CONDITIONS[step.condition]:
            print("::group::{}".format(step.name), flush=True)
            done = subprocess.run(["bash", "-e", "-c", step.command], cwd=folder, env=dict(os.environ, **step.environment))
            print("::endgroup::", flush=True)
            if done.returncode:
                print("::error::The step `{}` failed with status {}".format(step.name, done.returncode), flush=True)
                has_failed = True
    return not has_failed


def main(folder):
    made, clone = Path(folder, "made"), Path(folder, "clone")
    subprocess.run([ROOT / "tools/rill", "new", NAME, "--repository", made], check=True)
    subprocess.run(["git", "-C", made, "add", "--all"], check=True)
    subprocess.run(["git", "-C", made, *AUTHOR, "commit", "--quiet", "--message=A new application"], check=True)
    subprocess.run(["git", "clone", "--quiet", made, clone], check=True)
    subprocess.run(["git", "-C", clone, "submodule", "--quiet", "update", "--init", "--recursive"], check=True)
    steps, left_out = steps_of((clone / WORKFLOW).read_text(encoding="utf-8"))
    print("left out: " + ", ".join(left_out), flush=True)
    return 0 if run(steps, clone) else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: new_application.py FOLDER")
    sys.exit(main(sys.argv[1]))
