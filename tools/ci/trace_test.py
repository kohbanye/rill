#!/usr/bin/env python3
"""@req REQ-PROC-007"""
import unittest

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
            "REQ-DB-001,", "REQ-DB-001, REQ-WEB-99", "REQ-DB-001, REQ_WEB-001, REQ-DB-002", "REQ-DB-001 REQ-DB-002", "REQ-DB-001; REQ-DB-002", "REQ-DB-001/002", "REQ-DB-001.2",
        ):
            tag = "{} {}".format(TAG, text).strip()
            self.assertEqual(cited_in("-- " + tag)[1], [tag])

    def test_reads_on_after_what_is_malformed(self):
        cited, malformed = cited_in("{0} REQ-DB-001, REQ_WEB-001, REQ-DB-999, REQ-DB-0021 {0} REQ-DB-002 {0}".format(TAG))
        self.assertEqual((cited, len(malformed)), (["REQ-DB-001", "REQ-DB-999", "REQ-DB-002"], 2))

    def test_is_not_misled_by_an_address(self):
        self.assertEqual(cited_in('b"user{}"'.format(TAG)), ([], []))
        self.assertEqual(cited_in('b"user{}.example"'.format(TAG)), ([], []))

    def test_lets_prose_name_the_form(self):
        self.assertEqual(cited_in("`{0}` tags: `{0} REQ-AREA-NNN`, or `{0} REQ-...`".format(TAG), is_prose=True), ([], []))
        for text in ("", " REQ-WEB-99", " WEB-001", " REQ.WEB.001", " REQ-AREA-NNN"):
            self.assertEqual(len(cited_in("-- " + TAG + text, is_prose=True)[1]), 1)


if __name__ == "__main__":
    unittest.main()
