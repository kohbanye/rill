#!/usr/bin/env python3
"""tools/ci/new_application.py FOLDER: makes an application in a repository of its own with `tools/rill new`, clones that with its
submodules, as GitHub's checkout does, and runs the commands of the workflow that `tools/rill` wrote there. The steps that use an action
are left out, and what they would have restored is missing, as in the first run on GitHub. The commit of this checkout has to be on GitHub.
It runs on a runner of GitHub only.

@req REQ-DX-003
"""

import os
import re
import subprocess
import sys
import tempfile
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = "trial"
WORKFLOW = ".github/workflows/verify.yml"
SETTINGS = ("-c", "core.hooksPath=/dev/null", "-c", "user.name=Trial", "-c", "user.email=trial@example.invalid")
FAILED = "failure()"
# Each condition in the workflow, and whether it holds where no cache is restored.
CONDITIONS = {
    "": True,
    "steps.restore.outputs.cache-matched-key == ''": True,
    "steps.again.outcome == 'success' && steps.again.outputs.cache-matched-key == ''": True,
}
# What the variables of the repository are, if nobody has set them.
EXPRESSIONS = {"${{ vars.VERIFY_ANYWAY }}": ""}

# What stands above the steps, but for comments. Other settings there could change where or whether GitHub runs them.
ABOVE = re.compile(
    r"""name: .*
on:
(?:  .*
)+permissions:
  contents: read
jobs:
  [\w-]+:
    name: .*
    runs-on: .*
    timeout-minutes: \d+
"""
)
KEY = re.compile(r"(?:        )?([\w-]+):(?: (.*))?\n((?:          .*\n|\n)*)")
# How a value starts that YAML reads as something else than the text that is there.
MARKS = tuple("|>&*!%@`'\"[]{}#?,- ")

# As a hook of Git has them, they would have each command here change the repository of the hook.
for name in subprocess.run(["git", "rev-parse", "--local-env-vars"], check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout.split():
    os.environ.pop(name, None)

Step = namedtuple("Step", "name condition environment command")


class Unknown(Exception):
    """The workflow has something that this script can't run as GitHub does."""


def is_plain(value):
    """Whether YAML reads this as it stands there."""
    return not value.startswith(MARKS) and " #" not in value


def keys_of(step):
    keys, end = {}, 0
    while end < len(step):
        key = KEY.match(step, end)
        if not key or key[1] in keys:
            raise Unknown("the lines {!r}".format(step[end:][:200]))
        inside, is_block = re.sub(r"^          ", "", key[3], flags=re.M).rstrip("\n"), key[2] in (None, "|")
        if not is_block and (inside or not is_plain(key[2]) and key[1] != "uses"):
            raise Unknown("the value of {}: {}".format(key[1], key[2]))
        keys[key[1]], end = inside if is_block else key[2], key.end()
    return keys


def steps_of(workflow):
    """The steps that have a command, and the names of the others."""
    above, _, text = workflow.partition("    steps:\n")
    if not ABOVE.fullmatch(re.sub(r"^(?:#.*)?\n", "", above, flags=re.M)):
        raise Unknown("the settings above the steps")
    found, left_out = [], []
    for part in re.split(r"^      - ", text, flags=re.M)[1:]:
        keys = keys_of(part)
        if "uses" in keys:
            left_out.append(keys.get("name", keys["uses"]))
            continue
        if not {"name", "run"} <= set(keys) <= {"name", "run", "if", "env"}:
            raise Unknown("the keys {} of a step".format(", ".join(keys)))
        environment = dict(line.split(": ", 1) for line in keys.get("env", "").splitlines())
        if not all(re.fullmatch(r"\w+", name) and is_plain(value) for name, value in environment.items()):
            raise Unknown("the environment {}".format(environment))
        for name, value in environment.items():
            environment[name] = EXPRESSIONS.get(value, value)
        for value in (keys["run"], *environment.values()):
            if "${{" in value:
                raise Unknown("the expression in {}".format(value))
        if re.search("GITHUB_(ENV|PATH)", keys["run"]):
            raise Unknown("a command that sets what later steps have in their environment")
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
            with tempfile.NamedTemporaryFile() as for_later:
                files = dict.fromkeys(("GITHUB_ENV", "GITHUB_PATH"), for_later.name)
                environment = dict(os.environ, GITHUB_WORKSPACE=str(folder.resolve()), **files, **step.environment)
                done = subprocess.run(["bash", "-e", "-c", step.command], cwd=folder, env=environment)
                if Path(for_later.name).stat().st_size:
                    raise Unknown("the step `{}`, which sets what later steps have in their environment".format(step.name))
            print("::endgroup::", flush=True)
            if done.returncode:
                print("::error::The step `{}` failed with status {}".format(step.name, done.returncode), flush=True)
                has_failed = True
    return not has_failed


def make(made):
    subprocess.run([ROOT / "tools/rill", "new", NAME, "--repository", made], check=True)
    subprocess.run(["git", "-C", made, "add", "--all"], check=True)
    subprocess.run(["git", "-C", made, *SETTINGS, "commit", "--quiet", "--message=A new application"], check=True)


def main(folder):
    made, clone = Path(folder, "made"), Path(folder, "clone")
    make(made)
    subprocess.run(["git", "clone", "--quiet", made, clone], check=True)
    subprocess.run(["git", "-C", clone, "submodule", "--quiet", "update", "--init", "--recursive"], check=True)
    steps, left_out = steps_of((clone / WORKFLOW).read_text(encoding="utf-8"))
    print("left out: " + ", ".join(left_out), flush=True)
    return 0 if run(steps, clone) else 1


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: new_application.py FOLDER")
    if os.environ.get("GITHUB_ACTIONS") != "true":
        sys.exit("the workflow changes what is outside of the folder, such as /mnt/bazel, so this runs on a runner of GitHub only")
    sys.exit(main(sys.argv[1]))
