#!/usr/bin/env python3
"""@req REQ-PROC-007"""
import unittest

from trace import cited_in

# In two parts, so that trace.py does not read the lines below as citations.
TAG = "@" + "req "


class CitedIn(unittest.TestCase):
    def test_reads_each_id_of_a_list(self):
        self.assertEqual(cited_in(TAG + "REQ-WEB-001, REQ-DB-002"), (["REQ-WEB-001", "REQ-DB-002"], []))
        self.assertEqual(cited_in(TAG + "REQ-WEB-001 REQ-DB-002."), (["REQ-WEB-001", "REQ-DB-002"], []))

    def test_reports_what_is_no_id(self):
        for text in ("REQ-WEB-99", "REQ-WEB-0011", "REQ-web-001", "req-web-001", "REQ-WEB001", "REQ-WEB-001a"):
            self.assertEqual(cited_in(TAG + text), ([], [text]))
            self.assertEqual(cited_in(TAG + "REQ-DB-001, " + text), (["REQ-DB-001"], [text]))

    def test_lets_prose_name_the_form(self):
        self.assertEqual(cited_in("`{0}REQ-AREA-NNN`, or `{0}REQ-...`".format(TAG)), ([], []))


if __name__ == "__main__":
    unittest.main()
