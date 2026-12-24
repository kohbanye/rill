#!/usr/bin/env python3
"""Checks that proofs refuse each wrong version listed in wrong_versions.json.

A wrong version replaces one text in a copy of one source file. The repository's own files are not changed.
Arguments pick versions whose source or description contains one of them.

@req REQ-VER-009
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORKSPACE = "_main"
REQUIREMENT = re.compile(r"^\| (REQ-[A-Z]+-\d+) \|", re.M)
ERROR = re.compile(r"^error: ", re.M)
OPEN_GOALS = re.compile(r"`([^`]+)` has goals that its tactic doesn't prove$")
GOAL = re.compile(r"^\s*goal (.+?)(?:, line \d+)? : (.+)$")
PLACE = re.compile(r"^ *--> (\S+?):\d+:\d+\n *\|\n *\d+ \| (.*)\n *\| ( *)(\^+)", re.M)
COUNT = re.compile(r"^found (\d+) errors?$", re.M)
PASSES = "passes its trial"
REFUSED = 1


def script_of(source):
    package = source.split("/")[1]
    return "packages/{0}/rill_{0}.dev".format(package)


def overlay(runfiles, copy, source, text):
    """Links to all of `runfiles`, but for `source`, which holds `text`."""
    original, place = runfiles, copy
    for part in (Path(WORKSPACE) / source).parts:
        place.mkdir()
        for entry in original.iterdir():
            if entry.name != part:
                (place / entry.name).symlink_to(entry.absolute())
        original, place = original / part, place / part
    place.write_bytes(text)


def trial(source, text):
    script = (ROOT / "bazel-bin" / script_of(source)).resolve()
    with tempfile.TemporaryDirectory() as folder:
        copy = Path(folder) / "runfiles"
        overlay(Path(str(script) + ".runfiles"), copy, source, text)
        run = subprocess.run(
            [str(script)],
            cwd=copy / WORKSPACE,
            env=dict(os.environ, RATTLE_DEV_STATE=str(script) + ".state"),
            capture_output=True,
            text=True,
        )
    return run.returncode, run.stdout + run.stderr


def reasons_in_error(error):
    """The open goals, each after its function's name, or the message after the place and the text that it marks."""
    message, _, details = error.partition("\n")
    function = OPEN_GOALS.match(message)
    if function:
        goals = [GOAL.match(line) for line in details.splitlines()]
        return ["{} {} : {}".format(function.group(1), *goal.groups()) for goal in goals if goal] or [message]
    place = PLACE.search(details)
    if place is None:
        return [message]
    path, line, before, marked = place.groups()
    return ["{} `{}`: {}".format(path, line[len(before) :][: len(marked)], message)]


def reasons_in(output):
    """None if the report is cut."""
    errors = ERROR.split(output)[1:]
    count = COUNT.search(output)
    if count is None or int(count.group(1)) != len(errors):
        return None
    return [reason for error in errors for reason in reasons_in_error(error)]


def judge(status, output, expected):
    """Why the trial's end is not the expected refusal, or None if it is. Each part expected stands for one reason."""
    if status == 0:
        return "is accepted"
    unexpected = reasons_in(output)
    if status != REFUSED or not unexpected:
        return "ends with status {} and no whole report: {}".format(status, output[-2000:])
    missing = []
    for part in expected:
        reason = next((reason for reason in unexpected if part in reason), None)
        if reason is None:
            missing.append(part)
        else:
            unexpected.remove(reason)
    if unexpected or missing:
        return "is refused for other reasons: {}; not for: {}".format(unexpected, missing)
    return None


def are_parts(refused):
    return isinstance(refused, list) and bool(refused) and all(isinstance(p, str) and p.strip() for p in refused)


def flaw_of(version, requirements):
    if version["requirement"] not in requirements:
        return "cites {}, which does not exist".format(version["requirement"])
    if not are_parts(version["refused"]):
        return "does not say what refuses it"
    count = (ROOT / version["source"]).read_bytes().count(version["right"].encode())
    return None if count == 1 else "has its right text in the source {} times".format(count)


def problem_of(version, requirements):
    flaw = flaw_of(version, requirements)
    if flaw is not None:
        return flaw
    right = (ROOT / version["source"]).read_bytes()
    wrong = right.replace(version["right"].encode(), version["wrong"].encode())
    return judge(*trial(version["source"], wrong), version["refused"])


def main():
    versions = json.loads((ROOT / "tools" / "ci" / "wrong_versions.json").read_text(encoding="utf-8"))
    chosen = [v for v in versions if not sys.argv[1:] or any(a in v["source"] + v["is"] for a in sys.argv[1:])]
    requirements = set(REQUIREMENT.findall((ROOT / "docs" / "requirements.md").read_text(encoding="utf-8")))
    sources = {script_of(v["source"]): v["source"] for v in chosen}
    targets = ["//{}:{}".format(*script.rsplit("/", 1)) for script in sources]
    if not targets or subprocess.run(["bazel", "build"] + targets, cwd=ROOT).returncode != 0:
        return 1
    for script, source in sources.items():
        status, output = trial(source, (ROOT / source).read_bytes())
        if status != 0 or PASSES not in output:
            print("{}: the right version does not pass: {}".format(script, output[-2000:]))
            return 1
    failed = False
    for version in chosen:
        problem = problem_of(version, requirements)
        failed = failed or problem is not None
        print("{}: {}: {}".format(version["source"], version["is"], problem or "refused"), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
