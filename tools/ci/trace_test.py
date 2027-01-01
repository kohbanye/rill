#!/usr/bin/env python3
"""@req REQ-PROC-007, REQ-VER-009"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import trace
from trace import cited_in

# In two parts, so that trace.py does not read the lines below as citations.
TAG = "@" + "req"


class CitedIn(unittest.TestCase):
    def test_reads_each_id_of_a_list(self):
        for line in ("-- {} REQ-WEB-001, REQ-DB-002", '"""{} REQ-WEB-001, REQ-DB-002"""', "/// {} REQ-WEB-001, REQ-DB-002 for the req_id field. See REQ-DB-003."):
            self.assertEqual(cited_in(line.format(TAG)), (["REQ-WEB-001", "REQ-DB-002"], []))

    def test_reports_what_is_no_list(self):
        for text in (
            "", "REQ-WEB-99", "REQ-WEB-0011", "REQ-web-001", "req-web-001", "REQ_WEB-001", "REQ-WEB-001a", "REQ-AREA-NNN", "WEB-001",
            "REQ-DB-001,", "REQ-DB-001, REQ-WEB-99", "REQ-DB-001, REQ_WEB-001, REQ-DB-002", "REQ-DB-001 REQ-DB-002", "REQ-DB-001; REQ-DB-002", "REQ-DB-001/002", "REQ-DB-001.2", "REQ-DB-001..003", "REQ-DB-001–003", "REQ-DB-001 – 003", "REQ-DB-001 / 002", "REQ-DB-001 .. 003", "REQ-DB-001…003", "REQ-DB-001 to 003", "REQ-DB-001 to DB-003", "REQ-DB-001~003", "REQ-DB-001:003", "REQ-DB-001 to 003 for queries", "REQ-DB-001 and DB-002 for queries", "REQ-DB-001 – 003 for queries",
            "REQ-DB-001 (request) REQ-DB-002 (response)", "REQ-DB-001 (request) through 003 (response)", "REQ-DB-001 (request),", "REQ-DB-001; see DB-002", "REQ-DB-001 (request), REQ-DB-02", "REQ-DB-001 (request), DB-002 (response)", "REQ-DB-001 (request), 002 (response)", "REQ-DB-001, 002", "REQ-DB-001,002", "REQ-DB-001 (request, REQ-DB-002 (response)", "REQ-DB-001–999 apply here", "REQ-DB-001–03", "REQ-DB-001 to DB-99", "REQ-DB-001→003", "REQ-DB-001->003", "REQ-DB-001 -> 003", "REQ-DB-001 -> DB-003", "REQ-DB-001 + DB-002", "REQ-DB-001; DB-002", "REQ-DB-001 through -003", "REQ-DB-001 and DB-002", "REQ-DB-001–DB-003",
        ):
            tag = "{} {}".format(TAG, text).strip()
            self.assertEqual(cited_in("-- " + tag)[1], [tag])

    def test_reads_on_after_what_is_malformed(self):
        cited, malformed = cited_in("{0} REQ-DB-001, REQ_WEB-001, REQ-DB-999, REQ-DB-0021 {0} REQ-DB-002 {0}".format(TAG))
        self.assertEqual((cited, len(malformed)), (["REQ-DB-001", "REQ-DB-999", "REQ-DB-002"], 2))

    def test_reports_a_tag_joined_to_its_id(self):
        self.assertEqual(len(cited_in("-- {}REQ-DB-001".format(TAG))[1]), 1)
        cited, malformed = cited_in("-- {0} REQ-DB-001 {0}REQ-DB-002".format(TAG))
        self.assertEqual((cited[0], len(malformed)), ("REQ-DB-001", 1))

    def test_reads_a_tag_right_after_a_sentence(self):
        self.assertEqual(cited_in("-- This.{} REQ-DB-001".format(TAG)), (["REQ-DB-001"], []))
        self.assertEqual(cited_in("-- This{} REQ-DB-001".format(TAG)), (["REQ-DB-001"], []))

    def test_reads_a_citation_within_other_text(self):
        for line in ("(@{} REQ-DB-001 – 003)", "{{- @{} REQ-DB-001 – 003 -}}"):
            self.assertEqual(len(cited_in(line.replace("@{}", "{}").format(TAG))[1]), 1)
        self.assertEqual(cited_in("-- {} REQ-DB-001 for the head (see REQ-DB-002).".format(TAG)), (["REQ-DB-001"], []))

    def test_reads_a_list_with_remarks(self):
        self.assertEqual(cited_in("-- {} REQ-DB-001 (request), REQ-DB-002 (response)".format(TAG)), (["REQ-DB-001", "REQ-DB-002"], []))

    def test_reads_past_many_parentheses(self):
        self.assertEqual(cited_in(TAG + " REQ-DB-001 " + "(" * 2000 + ")" * 2000), (["REQ-DB-001"], []))

    def test_reads_a_comment_without_spaces(self):
        self.assertEqual(cited_in("{-" + TAG + " REQ-DB-001-}"), (["REQ-DB-001"], []))
        self.assertEqual(cited_in("{-" + TAG + " REQ-DB-001, REQ-DB-002-}"), (["REQ-DB-001", "REQ-DB-002"], []))

    def test_lets_numbers_follow(self):
        for text in (": 2xx responses", ": 404 Not Found", " — 100 Continue", " — 404 (Not Found)", ": UTF-8 validation", ": SHA-256 of a file", " and SHA-256", " — 3-digit codes", " - 404 Not Found", " and 16 more", " - 1 byte", " — 400, 413, 415 and 422", " — 405, not 404", ": -0 decodes as zero", ": 01 is not JSON", " for more than 1,000 pieces", " — 1,001 bytes", " — -0 and 01", " (as REQ-DB-002 (a) says)", " for the head; see REQ-DB-002 for the target"):
            self.assertEqual(cited_in("-- {} REQ-DB-001{}".format(TAG, text)), (["REQ-DB-001"], []))

    def test_is_not_misled_by_an_address(self):
        self.assertEqual(cited_in('b"user{}"'.format(TAG)), ([], []))
        self.assertEqual(cited_in('b"user{}.example"'.format(TAG)), ([], []))
        self.assertEqual(cited_in('b"/users/{}-dev"'.format(TAG)), ([], []))
        self.assertEqual(cited_in("//{} REQ-DB-001".format(TAG)), (["REQ-DB-001"], []))
        for text in ("", " WEB-001", "REQ-WEB-001"):
            self.assertEqual(len(cited_in("///" + TAG + text)[1]), 1)

    def test_lets_prose_name_the_form(self):
        self.assertEqual(cited_in("`{0}` tags: `{0} REQ-AREA-NNN`, or `{0} REQ-...`".format(TAG), is_prose=True), ([], []))
        self.assertEqual(cited_in("See `{} REQ-DB-001` and `REQ-DB-002`.".format(TAG), is_prose=True), (["REQ-DB-001"], []))
        self.assertEqual(len(cited_in("`{} REQ-DB-001 REQ-DB-002`".format(TAG), is_prose=True)[1]), 1)
        for line in ("See {}`REQ-DB-001` here.", "See `{}`REQ-DB-001` here."):
            self.assertEqual(len(cited_in(line.format(TAG), is_prose=True)[1]), 1)
        for text in ("", " REQ-WEB-99", " WEB-001", " REQ.WEB.001", " REQ-AREA-NNN"):
            self.assertEqual(len(cited_in("-- " + TAG + text, is_prose=True)[1]), 1)


class ReadRequirements(unittest.TestCase):
    def test_knows_each_area(self):
        for requirement_id in trace.read_requirements(trace.Report()):
            self.assertRegex(requirement_id, "^REQ-" + trace.AREA + "-")

    def test_reports_malformed_rows(self):
        with tempfile.TemporaryDirectory() as directory:
            table = Path(directory) / "requirements.md"
            with mock.patch.object(trace, "ROOT", Path(directory)), mock.patch.object(trace, "REQUIREMENTS", table):
                for row, errors in (
                    ("| REQ-DB-001 | a | Test | v0.1 |", 0), (" | REQ-DB-001 | a | Test | v0.1", 1), ("| REQ_DB-001 | a | Test | v0.1 |", 1),
                    ("| RQE-DB-001 | a | Test | v0.1 |", 1), ("| REQ-DB-001 | a | Test |", 1), ("REQ-DB-001 | a | Test | v0.1 |", 1),
                    ("| REQ-DB-001 | a | test | v0.1 |", 1), ("| REQ-DB-001 | a | Test | V0.1 |", 1), ("\n| RQE-DB-001 | a | Test | v0.1 |", 1),
                    ("RQE-DB-001 | a | Test | v0.1 |", 1), ("| ID | a | Test | v0.1 |", 1), ("| Test | Proof | v0.1 |", 1), ("| Method | a | Test | v0.1 |", 1), ("|| REQ-DB-001 | a | Test | v0.1 |", 1),
                    ("| REQ-DB-001 | a | Test | v1 |", 1), ("| REQ-DB-001 | a \\| b | Test | v0.1 |", 0), ("| REQ-DB-001 | a \\| Test | v0.1 |", 1),
                    ("| REQ-DB-001 | a | Test | v0.1 ||", 1), ("| REQ-DB-001 | | Test | v0.1 |", 1), ("| Test | a | Test | v0.1 |", 1),
                ):
                    table.write_text("| ID | Requirement | Method | Target |\n|---|---|---|---|\n" + row, encoding="utf-8")
                    report = trace.Report()
                    self.assertEqual(len(trace.read_requirements(report)), 1 - errors, row)
                    self.assertEqual(len(report.errors), errors, row)

    def test_finds_a_requirement_among_the_methods(self):
        with tempfile.TemporaryDirectory() as directory:
            table = Path(directory) / "requirements.md"
            table.write_text("| Method | Meaning | Enforced by |\n|---|---|---|\n| Test | a | b |\n| REQ-DB-001 | a | Test | v0.1 |", encoding="utf-8")
            with mock.patch.object(trace, "ROOT", Path(directory)), mock.patch.object(trace, "REQUIREMENTS", table):
                report = trace.Report()
                self.assertEqual((list(trace.read_requirements(report)), report.errors), (["REQ-DB-001"], []))


class WrongVersions(unittest.TestCase):
    def count(self, stated=("REQ-DB-001",), tried=(), excepted=(), reason="a reason"):
        return len(list(trace.wrong_version_problems(list(stated), set(tried), dict.fromkeys(excepted, reason))))

    def test_wants_one_or_a_reason(self):
        self.assertEqual(self.count(tried=["REQ-DB-001"]), 0)
        self.assertEqual(self.count(excepted=["REQ-DB-001"]), 0)
        self.assertEqual(self.count(tried=["REQ-DB-002"]), 1)
        for reason in (None, "", " "):
            self.assertEqual(self.count(excepted=["REQ-DB-001"], reason=reason), 1)

    def test_leaves_out_what_does_not_count(self):
        weak, strong = {"requirement": "REQ-DB-001", "uncounted": True}, {"requirement": "REQ-DB-001"}
        self.assertEqual(self.count(tried=trace.evidenced([weak])), 1)
        self.assertEqual(self.count(tried=trace.evidenced([weak, strong])), 0)

    def test_refuses_a_reason_that_is_not_needed(self):
        self.assertEqual(self.count(tried=["REQ-DB-001"], excepted=["REQ-DB-001"]), 1)
        self.assertEqual(self.count(stated=[], excepted=["REQ-DB-001"]), 1)


if __name__ == "__main__":
    unittest.main()
