#!/usr/bin/env python3
import argparse
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = ROOT / "docs" / "requirements.md"
UNSEARCHED = {REQUIREMENTS, Path(__file__).resolve(), ROOT / "tools" / "ci" / "trace_test.py"}
REQUIREMENT_ID = r"REQ-[A-Z]+-\d{3}"
TABLE_ROW = re.compile(r"^\|\s*(REQ-[^|\s]*)\s*\|(.*)\|\s*$")
TAGGED_IDS = r"\s+(" + REQUIREMENT_ID + r"(?:\s*,\s*" + REQUIREMENT_ID + r")*)"
REQ_TAG = re.compile(r"@req" + TAGGED_IDS)
PART_TAG = re.compile(r"@req-part" + TAGGED_IDS)
TAG_COMMENT = re.compile(r"^\s*(?:--|//[/!]?)\s*(@.*)")
WHOLE_TAG = re.compile(r"@req(?:-part)?" + TAGGED_IDS + r"\s*")
IGNORED_DIRECTORIES = {".git", "third_party"}
SEARCHED_SUFFIXES = {".rt", ".rs", ".antt", ".bazel", ".bzl", ".py", ".sh", ".md", ".yml", ".yaml"}
SPECIFICATION_SUFFIXES = {".antt", ".rt"}


class Report:
    def __init__(self):
        self.errors = []
        self.lines = []

    def error(self, message):
        self.errors.append(message)

    def emit(self):
        text = "\n".join(self.lines)
        print(text)
        summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
        if summary_path:
            with open(summary_path, "a", encoding="utf-8") as summary:
                summary.write(text + "\n")
        prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") else "error: "
        for message in self.errors:
            print(prefix + message, file=sys.stderr)


def read_requirements(report):
    requirements = {}
    for line_number, line in enumerate(REQUIREMENTS.read_text(encoding="utf-8").splitlines(), 1):
        row = TABLE_ROW.match(line)
        if not row:
            continue
        location = "{}:{}".format(REQUIREMENTS.relative_to(ROOT), line_number)
        requirement_id = row.group(1)
        cells = [cell.strip() for cell in row.group(2).split("|")]
        if not re.fullmatch(REQUIREMENT_ID, requirement_id):
            report.error("{}: malformed requirement ID {!r}".format(location, requirement_id))
        elif requirement_id in requirements:
            report.error("{}: {} is already defined at {}".format(
                location, requirement_id, requirements[requirement_id]["location"]))
        elif len(cells) != 3:
            report.error("{}: {} needs the columns ID, requirement, method and target".format(location, requirement_id))
        else:
            text, method, target = cells
            requirements[requirement_id] = {"text": text, "method": method, "target": target, "location": location}
    return requirements


def searched_files():
    for directory, subdirectories, files in os.walk(ROOT):
        subdirectories[:] = [d for d in subdirectories if d not in IGNORED_DIRECTORIES and not d.startswith("bazel-")]
        for name in files:
            path = Path(directory) / name
            if path.suffix in SEARCHED_SUFFIXES and path not in UNSEARCHED:
                yield path


def find_citations(pattern):
    citations = []
    for path in searched_files():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for line_number, line in enumerate(lines, 1):
            for tag in pattern.finditer(line):
                for requirement_id in re.findall(REQUIREMENT_ID, tag.group(1)):
                    citations.append((requirement_id, path.relative_to(ROOT), line_number))
    return citations


def malformed_tag(line):
    comment = TAG_COMMENT.match(line)
    return comment and not WHOLE_TAG.fullmatch(comment.group(1))


def check_tags(report):
    for path in searched_files():
        if path.suffix not in SPECIFICATION_SUFFIXES:
            continue
        for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if malformed_tag(line):
                report.error("{}:{}: malformed tag {!r}".format(path.relative_to(ROOT), line_number, line.strip()))


def main():
    parser = argparse.ArgumentParser(description="Check that @req tags match docs/requirements.md.")
    parser.add_argument("--strict", action="store_true",
                        help="fail when a v1 proof requirement is not cited by any specification")
    arguments = parser.parse_args()

    report = Report()
    requirements = read_requirements(report)
    check_tags(report)
    citations = find_citations(REQ_TAG)
    parts = find_citations(PART_TAG)

    for requirement_id, path, line_number in citations + parts:
        if requirement_id not in requirements:
            report.error("{}:{}: @req cites unknown requirement {}".format(path, line_number, requirement_id))

    specified = {rid for rid, path, _ in citations if path.suffix in SPECIFICATION_SUFFIXES}
    proof_requirements = [rid for rid, r in requirements.items() if r["method"] == "Proof" and r["target"] == "v1"]
    partial = [rid for rid in proof_requirements if rid in {part for part, _, _ in parts}]
    unspecified = [rid for rid in proof_requirements if rid not in specified]

    report.lines += [
        "## Requirement traceability",
        "",
        "| | |",
        "|---|---|",
        "| Requirements | {} |".format(len(requirements)),
        "| `@req` citations | {} |".format(len(citations)),
        "| v1 proof requirements | {} |".format(len(proof_requirements)),
        "| ... cited by a specification | {} |".format(len(proof_requirements) - len(unspecified)),
        "| ... stated only in part | {} |".format(len(partial)),
    ]
    if unspecified:
        report.lines += ["", "<details><summary>v1 proof requirements without a specification</summary>", ""]
        report.lines += ["- {}: {}".format(rid, requirements[rid]["text"]) for rid in unspecified]
        report.lines += ["", "</details>"]
    if partial:
        report.lines += ["", "<details><summary>v1 proof requirements stated only in part</summary>", ""]
        report.lines += ["- {}: {}".format(rid, requirements[rid]["text"]) for rid in partial]
        report.lines += ["", "</details>"]
    if arguments.strict and unspecified:
        report.error("{} v1 proof requirements have no specification".format(len(unspecified)))
    if arguments.strict and partial:
        report.error("{} v1 proof requirements are stated only in part".format(len(partial)))

    report.emit()
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
