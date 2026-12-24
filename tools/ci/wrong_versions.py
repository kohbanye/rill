#!/usr/bin/env python3
"""Checks that proofs refuse each wrong version listed in wrong_versions.json (REQ-VER-009).

A wrong version replaces one text in one source file. The file is put back afterwards. Arguments pick versions whose
file or description contains one of them.
"""
import json
import re
import signal
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = json.loads((ROOT / "tools" / "ci" / "wrong_versions.json").read_text(encoding="utf-8"))
REQUIREMENT = re.compile(r"^\| (REQ-[A-Z]+-\d+) \|", re.M)
ERROR = re.compile(r"^error: (.*)$", re.M)
PASSES = "passes its trial"


def target_of(source):
    package = source.split("/")[1]
    return "//packages/{0}:rill_{0}.dev".format(package)


def trial(source):
    run = subprocess.run(["bazel", "run", target_of(source)], cwd=ROOT, capture_output=True, text=True)
    return run.returncode, run.stdout + run.stderr


def is_expected(found, parts):
    """Each part of a message is in some error, and each error has one."""
    return all(any(part in error for error in found) for part in parts) and all(
        any(part in error for part in parts) for error in found
    )


def problem_of(version, requirements):
    if version["requirement"] not in requirements:
        return "cites {}, which does not exist".format(version["requirement"])
    path = ROOT / version["source"]
    right = path.read_text(encoding="utf-8")
    if right.count(version["right"]) != 1:
        return "the right text is in the source {} times".format(right.count(version["right"]))
    try:
        path.write_text(right.replace(version["right"], version["wrong"]), encoding="utf-8")
        status, output = trial(version["source"])
    finally:
        path.write_text(right, encoding="utf-8")
    found = set(ERROR.findall(output))
    if status == 0:
        return "is accepted"
    if not is_expected(found, version["refused"]):
        return "is refused for another reason: {}".format(sorted(found) or output[-2000:])
    return None


def stop(number, frame):
    sys.exit(128 + number)


def main():
    signal.signal(signal.SIGTERM, stop)
    chosen = [v for v in VERSIONS if not sys.argv[1:] or any(a in v["source"] + v["is"] for a in sys.argv[1:])]
    requirements = set(REQUIREMENT.findall((ROOT / "docs" / "requirements.md").read_text(encoding="utf-8")))
    failed = not chosen
    for source in sorted({target_of(v["source"]): v["source"] for v in chosen}.values()):
        status, output = trial(source)
        if status != 0 or PASSES not in output:
            print("{}: the right version does not pass:\n{}".format(target_of(source), output[-2000:]))
            return 1
    for version in chosen:
        problem = problem_of(version, requirements)
        failed = failed or problem is not None
        print("{}: {}: {}".format(version["source"], version["is"], problem or "refused"), flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
