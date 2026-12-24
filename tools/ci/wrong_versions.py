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
OPEN_GOALS = re.compile(r"`[^`]+` has goals that .+$")
GOAL_LINE = re.compile(r"^\s*goal\b", re.M)
GOAL = re.compile(r"^\s*goal (.+?)(?:, line \d+)? : (.+?)(?:⟧ where .*)?$", re.M)
PLACE = re.compile(r"^ *--> (\S+?):(\d+):\d+\n *\|\n *\d+ \| (.*)\n *\| ( *)(\^+)", re.M)
DECLARATION = re.compile(r"^\s*(?:(?:pub(?:\(crate\))?|abbrev|unfoldable) )*(?:fn (\w+)|(\S+)(?: \{[^}]*\})? : )")
FIRST_SENTENCE = re.compile(r"^.*?\.(?= )|^.*$")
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
        output = run.stdout + run.stderr
        return run.returncode, output, reasons_in(output, copy / WORKSPACE)


def declaration_at(path, line_number):
    lines = path.read_text(encoding="utf-8").splitlines()[:line_number]
    found = next(filter(None, map(DECLARATION.match, reversed(lines))), None)
    return found and (found.group(1) or found.group(2))


def reasons_in_error(error, folder):
    """Each open goal, or the message after its place: the file, the declaration and the text that is marked."""
    message, _, details = error.partition("\n")
    if OPEN_GOALS.match(message):
        goals = GOAL.findall(details)
        if not goals or len(goals) != len(GOAL_LINE.findall(details)):
            return None
        return ["{}: {} : {}".format(message, *goal) for goal in goals]
    place = PLACE.search(details)
    if place is None:
        return None
    path, line_number, line, before, marked = place.groups()
    declaration = declaration_at(folder / path, int(line_number))
    text = line[len(before) :][: len(marked)]
    return ["{}, {}, `{}`: {}".format(path, declaration, text, FIRST_SENTENCE.match(message).group())]


def reasons_in(output, folder):
    """All that the report says against the crate, or None if a part of it is cut or can't be read."""
    errors = ERROR.split(output)[1:]
    count = COUNT.search(output)
    reasons = [reasons_in_error(error, folder) for error in errors]
    if count is None or int(count.group(1)) != len(errors) or None in reasons:
        return None
    return sorted(reason for some in reasons for reason in some)


def judge(status, output, reasons, expected):
    """Why the trial's end is not the expected refusal, or None if it is."""
    if status == 0:
        return "is accepted"
    if status != REFUSED or not reasons:
        return "ends with status {} and no report that can be read: {}".format(status, output[-2000:])
    if reasons != sorted(expected):
        return "is refused for other reasons: {}".format(json.dumps(reasons, ensure_ascii=False, indent=2))
    return None


def are_reasons(refused):
    return isinstance(refused, list) and bool(refused) and all(isinstance(r, str) for r in refused)


def flaw_of(version, requirements):
    if version["requirement"] not in requirements:
        return "cites {}, which does not exist".format(version["requirement"])
    if not are_reasons(version["refused"]):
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
        status, output, _ = trial(source, (ROOT / source).read_bytes())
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
