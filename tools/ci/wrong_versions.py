#!/usr/bin/env python3
"""Checks that proofs refuse each wrong version listed in wrong_versions.json, for the reasons in refusals.txt.

A wrong version replaces one text in a copy of one source file. The repository's own files are not changed.
Arguments pick versions whose source or description contains one of them. With --record, the reasons found are
written to refusals.txt instead, to be read before they are committed. With --part 1/3, only the first of three
parts is tried, where all versions of one package are in the same part.

@req REQ-VER-009
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from difflib import unified_diff
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSIONS = ROOT / "tools" / "ci" / "wrong_versions.json"
REFUSALS = ROOT / "tools" / "ci" / "refusals.txt"
WORKSPACE = "_main"
REQUIREMENT = re.compile(r"^\| (REQ-[A-Z]+-\d+) \|", re.M)
SECTION = re.compile(r"^==== (.+) ====\n", re.M)
ERROR = re.compile(r"^(?=error: )", re.M)
CAUGHT_LIMIT = re.compile(r"antt: stopped at a definition that it had to unfold, whose body this check was not handed: .*\n+")
COUNT = re.compile(r"\nfound (\d+) errors?\n\Z")
ARROW = re.compile(r"^ *--> (\S+?):(\d+):(\d+)$", re.M)
NOTED = re.compile(r"(?<= at )(\S+?):(\d+):(\d+)$", re.M)
OPEN_GOALS = re.compile(r"error: `[^`]+` has goals that ")
KNOWN_FACT = re.compile(r"^ {6,}(?:[^\s:]+ : .*|\}|-- (?:no longer known: |as in the way before, ).*|\| in[lr] .+)\n", re.M)
REFUSED_AT = re.compile(r"^(\S+\.(?:rt|antt)), ", re.M)
HAND_WRITTEN = re.compile(r"/(?:proofs|lemmas)/")
GOAL = re.compile(r"^ {4}goal ([^\s,]+)", re.M)
OF_A_PROOF = re.compile(r"^prove(?:-|$)|(?<!-clause)-(?:init|preserved|smaller|settled|bounded|finite)(?:-\d+)?$")
OF_A_CONTRACT = re.compile(
    r"^(?:returns|canceled|invariant_of|cast|in_bounds|overflow_\w+)(?:-|$)|-(?:(?:requires|canceled)(?:-clause-\w+)?|always|allowed)(?:-\d+)?$")
EXCERPT = re.compile(r"^(?:\|.*| *\^+|\S+\.\w+, .*column \d+)\n", re.M)
VALUES = re.compile(r"the (?:goal|part) fails, .*?`\s+(?:-- )?=\s+\S", re.S)
CRATE = re.compile(r"(.+?)/(?:src|specs|lemmas|proofs)/")
POSITION = re.compile(r"(\d+):(\d+)")
MENTIONED = re.compile(r"(?<= at )\d+:\d+\b(?:(?:–|, | and )\d+:\d+\b)*")
GOAL_LINE = re.compile(r"(?<=, line )(\d+)(?= : )")
GUTTER = re.compile(r"^ *\d* *\|", re.M)
DECLARATION = re.compile(r"\s*(?:pub(?:\(crate\))? )?(?:async )?fn (\w+)|\s*(impl(?=[\s<]|$).*?)(?: \{.*)?$|(?:(?:pub|abbrev|unfoldable) )*(\S+)(?: \{[^}]*\})? :(?:\s|$)")
PASSES = "passes its trial"
REFUSED = 1


def script_of(source):
    folder = CRATE.match(source).group(1)
    crate = folder.rsplit("/", 1)[1]
    return "{}/{}{}.dev".format(folder, "rill_" if folder == "packages/" + crate else "", crate)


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
    """The exit status, the output, and the refusal in it."""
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
        return run.returncode, output, refusal_in(run.returncode, output, copy / WORKSPACE)


def place_of(path, line_number):
    """The line, counted from the start of the declaration that it is in."""
    lines = path.read_text(encoding="utf-8").splitlines()
    for number in range(line_number, 0, -1):
        declaration = DECLARATION.match(lines[number - 1])
        if declaration:
            return "{} + {}".format(declaration.group(declaration.lastindex), line_number - number)
    return "+ {}".format(line_number)


def mention_of(path, mention):
    return POSITION.sub(
        lambda m: "{}, column {}".format(place_of(path, int(m.group(1))), m.group(2)), mention.group().replace("–", " to ")
    )


def reason_in(error, folder):
    """The error without its line numbers, and an open goal without the list of what is known there."""
    if OPEN_GOALS.match(error):
        error = KNOWN_FACT.sub("", error)
    arrow = ARROW.search(error)
    if arrow:
        path = folder / arrow.group(1)
        error = GOAL_LINE.sub(lambda m: place_of(path, int(m.group(1))), error)
        error = MENTIONED.sub(lambda m: mention_of(path, m), error)
    for place in (ARROW, NOTED):
        error = place.sub(
            lambda m: "{}, {}, column {}".format(m.group(1), place_of(folder / m.group(1), int(m.group(2))), m.group(3)), error
        )
    return GUTTER.sub("|", error).rstrip() + "\n"


def refusal_in(status, output, folder):
    """The whole report, with places that stay when other declarations change. None if there is none, or it is cut.

    With a warm cache, antt may lack a definition's body while it puts an error into words. It says so first, and then reports as always."""
    count = COUNT.search(output)
    if status != REFUSED or count is None:
        return None
    before, *errors = ERROR.split(output[: count.start() + 1])
    if CAUGHT_LIMIT.sub("", before, count=1).strip() or not errors or len(errors) != int(count.group(1)):
        return None
    return "\n".join(sorted(reason_in(error, folder) for error in errors))


def breaks_a_contract(refusal):
    """Whether a goal is open that is about a contract, or about what a call or an operation needs. Others, such as those of a `prove!` or of a loop's
    invariant or measure, are parts of a hand-written proof, which may just have to be written anew."""
    errors = filter(OPEN_GOALS.match, ERROR.split(refusal)[1:])
    return any(OF_A_CONTRACT.search(goal) and not OF_A_PROOF.search(goal) for error in errors for goal in GOAL.findall(error))


def is_from_the_code(refusal):
    """Whether the compiler refuses something in a Rattle source, such as a type that lacks a trait."""
    errors = [error for error in ERROR.split(refusal)[1:] if not OPEN_GOALS.match(error)]
    return any(place and place.group(1).endswith(".rt") for place in map(REFUSED_AT.search, errors))


def prints_values(refusal):
    """Whether an error says with which values the goal fails."""
    return any(VALUES.search(EXCERPT.sub("", part)) for error in ERROR.split(refusal)[1:] for part in GOAL.split(error))


def label_flaw(version, refusal):
    """Why the version doesn't say what its refusal shows, or None if it does. `policy.py` looks for the lemma."""
    case, uncounted, lemma = (version.get("case") or "").strip(), version.get("uncounted", False), "lemma" in version
    if type(uncounted) is not bool:
        return "has an `uncounted` that is neither true nor false"
    if breaks_a_contract(refusal):
        return "needs no `case` without a lemma: a goal of a contract is open" if bool(case) != lemma or case and uncounted else None
    if bool(case) == uncounted:
        return "leaves no goal of a contract open: it needs either a `case` or `uncounted`"
    if lemma and not case:
        return "names a lemma without a `case`"
    if case and not lemma and not prints_values(refusal) and not is_from_the_code(refusal):
        return "has a `case` that neither a lemma, nor values with which a goal fails, nor an error in the code shows"
    return None


def flaw_of(version, requirements):
    if version["requirement"] not in requirements:
        return "cites {}, which does not exist".format(version["requirement"])
    if HAND_WRITTEN.search(version["source"]):
        return "changes a proof, not what is proved"
    count = (ROOT / version["source"]).read_bytes().count(version["right"].encode())
    return None if count == 1 else "has its right text in the source {} times".format(count)


def judge(status, output, refusal, expected):
    """Why the trial's end is not the expected refusal, or None if it is."""
    if status == 0:
        return "is accepted"
    if refusal is None:
        return "ends with status {} and no whole report:\n{}".format(status, output[-2000:])
    if refusal != expected:
        return "is refused for other reasons:\n" + "\n".join(
            unified_diff((expected or "").splitlines(), refusal.splitlines(), "expected", "found", lineterm="")
        )
    return None


def read_refusals(text):
    """None if two refusals have one name."""
    parts = SECTION.split(text)[1:]
    refusals = {name: refusal.rstrip("\n") + "\n" for name, refusal in zip(parts[::2], parts[1::2])}
    return refusals if len(refusals) == len(parts) // 2 else None


def write_refusals(refusals):
    return "\n".join("==== {} ====\n{}".format(name, refusal) for name, refusal in refusals.items())


def builds(sources):
    targets = ["//{}:{}".format(*script_of(source).rsplit("/", 1)) for source in sources]
    if subprocess.run(["bazel", "build"] + targets, cwd=ROOT).returncode != 0:
        return False
    for source in sources:
        status, output, _ = trial(source, (ROOT / source).read_bytes())
        if status != 0 or PASSES not in output:
            print("{}: the right version does not pass:\n{}".format(script_of(source), output[-2000:]))
            return False
    return True


def part_of(versions, number, count):
    """Of `count` parts of about the same size, the one with this number, from 1 on."""
    if not 1 <= number <= count:
        raise ValueError("there is no part {}/{}".format(number, count))
    sizes = Counter(script_of(version["source"]) for version in versions)
    parts = [[] for _ in range(count)]
    for script, _ in sorted(sizes.items(), key=lambda it: (-it[1], it[0])):
        min(parts, key=lambda scripts: sum(sizes[it] for it in scripts)).append(script)
    return [version for version in versions if script_of(version["source"]) in parts[number - 1]]


def main(arguments):
    parser = argparse.ArgumentParser()
    parser.add_argument("--record", action="store_true")
    parser.add_argument("--part", default="1/1")
    parser.add_argument("words", nargs="*")
    given = parser.parse_intermixed_args(arguments)
    records, words = given.record, given.words
    versions = json.loads(VERSIONS.read_text(encoding="utf-8"))
    names = [version["is"] for version in versions]
    refusals = read_refusals(REFUSALS.read_text(encoding="utf-8")) if REFUSALS.exists() else {}
    if refusals is None or len(set(names)) != len(names) or not records and list(refusals) != names:
        print("refusals.txt has to hold one refusal for each version, in the same order")
        return 1
    part = part_of(versions, *map(int, given.part.split("/")))
    chosen = [v for v in part if not words or any(word in v["source"] + v["is"] for word in words)]
    requirements = set(REQUIREMENT.findall((ROOT / "docs" / "requirements.md").read_text(encoding="utf-8")))
    if not chosen or not builds({script_of(v["source"]): v["source"] for v in chosen}.values()):
        return 1
    failed = False
    for version in chosen:
        problem = flaw_of(version, requirements)
        if problem is None:
            right = (ROOT / version["source"]).read_bytes()
            wrong = right.replace(version["right"].encode(), version["wrong"].encode())
            status, output, refusal = trial(version["source"], wrong)
            if records and refusal is not None:
                refusals[version["is"]] = refusal
            problem = judge(status, output, refusal, refusals.get(version["is"])) or label_flaw(version, refusal)
        failed = failed or problem is not None
        print("{}: {}: {}".format(version["source"], version["is"], problem or "refused"), flush=True)
    if records:
        REFUSALS.write_text(write_refusals({n: refusals[n] for n in names if n in refusals}), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
