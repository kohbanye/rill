#!/usr/bin/env python3
import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REQUIREMENTS = ROOT / "docs" / "requirements.md"
PARTIAL = ROOT / "tools" / "ci" / "partial.json"
WRONG_VERSIONS = ROOT / "tools" / "ci" / "wrong_versions.json"
POLICY = ROOT / "tools" / "ci" / "policy.json"
REQUIREMENT_ID = r"REQ-[A-Z]+-\d{3}"
HEADER = ["ID", "Requirement", "Method", "Target"]
METHODS_HEADER = ["Method", "Meaning", "Enforced by"]
METHODS = {"Proof", "Test", "Review", "Operations"}
TARGETS = {"v1", "later"}
AREA = "(?:APP|CODEC|DB|DX|HTTP|IO|NFR|PROC|REL|RT|VER|WEB)"
SHORT_ID = AREA + r"-\d{1,3}(?!\w)"
NUMBER = r"\d{1,3}(?!\w)"
RANGE = (r"(?:[-–—→:/~&+;]|->|\s*(?:to|through)\s+-?)" + NUMBER + r"|\s*(?:[-–—→:/~&+;]|->|to|through|and|or)\s*" + SHORT_ID
         + r"|\s*(?:[-–—→/~&+;]|->|and|or)\s*0\d\d(?!\w)")
ENDS = r"(?!\w|-(?!\})|[./]\w|\s*(?:\.\.|…)|" + RANGE + ")"
WHOLE_ID = re.compile(r"(?<![\w-])" + REQUIREMENT_ID + ENDS)
TAG_START = r"(?:(?:(?<![\w@/])|(?<=//))@req(?:\b|(?=REQ))|@req(?=\s+REQ))"
REQ_TAG = re.compile(TAG_START + "(.*?)(?=" + TAG_START + "|$)")
CITATION = re.compile(r"\s+" + REQUIREMENT_ID + r"(?:\s*,\s*" + REQUIREMENT_ID + r")*" + ENDS + r"(?!\s*,)")
LIKE_AN_ID = re.compile(r"\bREQ[-_]|\breq[-_]\w+[-_]\d|\b" + AREA + r"-\d|(?:(?<!\d),|[;&/]|\band|\bor)\s*0\d\d(?!\w)")
SEE_ALSO = re.compile(r"\bsee\s+" + REQUIREMENT_ID + ENDS)
SENTENCE_END = re.compile(r"\.(?:\s|$)")
REMARK = re.compile(r"\([^()]*\)")
NAMES_THE_FORM = re.compile(r"`(?!\w)|\s+REQ-(?:AREA-NNN|\.\.\.)`")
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
    requirements, explains_methods = {}, False
    for line_number, line in enumerate(REQUIREMENTS.read_text(encoding="utf-8").splitlines(), 1):
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", re.sub(r"^\||(?<!\\)\|$", "", line.strip()))]
        is_rule = all(re.fullmatch(r":?-+:?", cell) for cell in cells)
        explains_methods = "|" in line and (explains_methods or cells == METHODS_HEADER)
        is_method = explains_methods and len(cells) == 3 and cells[0] in METHODS
        if "|" not in line or cells in (HEADER, METHODS_HEADER) or is_rule or is_method:
            continue
        requirement_id, *cells = cells
        location = "{}:{}".format(REQUIREMENTS.relative_to(ROOT), line_number)
        if not re.fullmatch(REQUIREMENT_ID, requirement_id):
            report.error("{}: malformed requirement ID {!r}".format(location, requirement_id))
        elif requirement_id in requirements:
            report.error("{}: {} is already defined at {}".format(
                location, requirement_id, requirements[requirement_id]["location"]))
        elif not line.startswith("| ") or not line.endswith(" |") or len(cells) != 3 or not cells[0]:
            report.error("{}: {} needs the form | ID | requirement | method | target |".format(location, requirement_id))
        elif cells[1] not in METHODS or cells[2] not in TARGETS:
            report.error("{}: {} has an unknown method or target".format(location, requirement_id))
        else:
            text, method, target = cells
            requirements[requirement_id] = {"text": text, "method": method, "target": target, "location": location}
    return requirements


def searched_files():
    for directory, subdirectories, files in os.walk(ROOT):
        if Path(directory) == ROOT:
            subdirectories[:] = [d for d in subdirectories if d not in IGNORED_DIRECTORIES]
        for name in files:
            path = Path(directory) / name
            if (path.suffix in SEARCHED_SUFFIXES or name == "BUILD") and path != Path(__file__).resolve():
                yield path


def without_remarks(text):
    while REMARK.search(text):
        text = REMARK.sub(" ", text)
    return text


def cited_in(line, is_prose=False):
    """The IDs that a line cites, and the tags in it that are not a list of IDs. Prose may also name the form of a tag."""
    cited, malformed = [], []
    for tag in REQ_TAG.finditer(line):
        text = without_remarks(tag.group(1))
        if is_prose and line[: tag.start()].endswith("`"):
            text = re.match(r"[^`]*(?:`\w?)?", text).group()
        if is_prose and NAMES_THE_FORM.match(text):
            continue
        citation = CITATION.match(text)
        if not citation or LIKE_AN_ID.search(SENTENCE_END.split(SEE_ALSO.sub("", text[citation.end() :]))[0]):
            malformed.append(tag.group().strip())
        cited += re.findall(WHOLE_ID, citation.group() if citation else text)
    return cited, malformed


def find_citations(report):
    citations = []
    for path in searched_files():
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            continue
        for line_number, line in enumerate(lines, 1):
            cited, malformed = cited_in(line, is_prose=path.suffix == ".md")
            citations += [(requirement_id, path.relative_to(ROOT), line_number) for requirement_id in cited]
            for tag in malformed:
                report.error("{}:{}: {!r} is no list of requirement IDs".format(path.relative_to(ROOT), line_number, tag))
    return citations


def evidenced(versions):
    """The requirements with a wrong version that more than a hand-written proof refuses."""
    return {version["requirement"] for version in versions if not version.get("proof_only")}


def wrong_version_problems(stated, tried, excepted):
    """What keeps each of the stated requirements from having either a wrong version that counts or a reason to have none."""
    for requirement_id in stated:
        if requirement_id not in tried and not (excepted.get(requirement_id) or "").strip():
            yield "{}: {} has no wrong version that counts, and `without_wrong_version` in {} gives no reason (REQ-VER-009)".format(
                WRONG_VERSIONS.relative_to(ROOT), requirement_id, POLICY.relative_to(ROOT))
    for requirement_id in excepted:
        if requirement_id in tried or requirement_id not in stated:
            yield "{}: `without_wrong_version` lists {}, which has a wrong version that counts or needs none (REQ-VER-009)".format(
                POLICY.relative_to(ROOT), requirement_id)


def main():
    parser = argparse.ArgumentParser(description="Check that @req tags match docs/requirements.md.")
    parser.add_argument("--strict", action="store_true",
                        help="fail when a v1 proof requirement is not cited by any specification")
    arguments = parser.parse_args()

    report = Report()
    requirements = read_requirements(report)
    citations = find_citations(report)

    for requirement_id, path, line_number in citations:
        if requirement_id not in requirements:
            report.error("{}:{}: @req cites unknown requirement {}".format(path, line_number, requirement_id))

    specified = {rid for rid, path, _ in citations if path.suffix in SPECIFICATION_SUFFIXES}

    listed = json.loads(PARTIAL.read_text(encoding="utf-8"), object_pairs_hook=list)
    gaps = dict(listed)
    if len(gaps) < len(listed):
        report.error("{}: a requirement is listed twice".format(PARTIAL.relative_to(ROOT)))
    for requirement_id in gaps:
        if requirement_id not in requirements:
            report.error("{}: unknown requirement {}".format(PARTIAL.relative_to(ROOT), requirement_id))
        elif requirement_id not in specified:
            report.error("{}: no specification cites {}".format(PARTIAL.relative_to(ROOT), requirement_id))

    proof_requirements = [rid for rid, r in requirements.items() if r["method"] == "Proof" and r["target"] == "v1"]
    partial = [rid for rid in proof_requirements if rid in gaps]
    unspecified = [rid for rid in proof_requirements if rid not in specified]
    versions = json.loads(WRONG_VERSIONS.read_text(encoding="utf-8"))
    proof_only = [version for version in versions if version.get("proof_only")]
    tried = evidenced(versions)
    excepted = json.loads(POLICY.read_text(encoding="utf-8"))["without_wrong_version"]
    weakly_tried = {version["requirement"] for version in proof_only}
    stated = [rid for rid in requirements if rid in weakly_tried or rid in proof_requirements and rid in specified]
    for problem in wrong_version_problems(stated, tried, excepted):
        report.error(problem)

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
        "| Wrong versions that count as evidence | {} |".format(len(versions) - len(proof_only)),
        "| ... that don't, since only a proof refuses them | {} |".format(len(proof_only)),
    ]
    if unspecified:
        report.lines += ["", "<details><summary>v1 proof requirements without a specification</summary>", ""]
        report.lines += ["- {}: {}".format(rid, requirements[rid]["text"]) for rid in unspecified]
        report.lines += ["", "</details>"]
    if partial:
        report.lines += ["", "<details><summary>v1 proof requirements stated only in part, and what is missing</summary>", ""]
        report.lines += ["- {}: {}".format(rid, gaps[rid]) for rid in partial]
        report.lines += ["", "</details>"]
    if proof_only:
        report.lines += ["", "<details><summary>Wrong versions that only a proof refuses</summary>", ""]
        report.lines += [
            "- {}: {}{}".format(v["requirement"], v["is"], "" if v["requirement"] in tried else " (it has no other)") for v in proof_only
        ]
        report.lines += ["", "</details>"]
    if arguments.strict and unspecified:
        report.error("{} v1 proof requirements have no specification".format(len(unspecified)))
    if arguments.strict and partial:
        report.error("{} v1 proof requirements are stated only in part".format(len(partial)))

    report.emit()
    return 1 if report.errors else 0


if __name__ == "__main__":
    sys.exit(main())
