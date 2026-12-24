#!/usr/bin/env python3
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from trace import malformed_tag


class MalformedTags(unittest.TestCase):
    def test_accepts_tags_and_other_text(self):
        for line in [
            "-- @req REQ-WEB-012",
            "-- @req-part REQ-WEB-012",
            "    /// @req REQ-WEB-001, REQ-WEB-003",
            'let path = b"/@request";',
            "-- An address such as user@required.test.",
        ]:
            self.assertFalse(malformed_tag(line), line)

    def test_refuses_misspelled_tags(self):
        for line in [
            "-- @req-part REQ-WEB-12",
            "-- @req-part REQ-WEB-0123",
            "-- @req-part REQ-WEB-012, REQ-X",
            "-- @req-part",
            "-- @req-parts REQ-WEB-012",
            "-- @Req-part REQ-WEB-012",
            "-- @ req-part REQ-WEB-012",
            "/// @rq REQ-WEB-012",
            "-- @req REQ-WEB-012 in part",
        ]:
            self.assertTrue(malformed_tag(line), line)


if __name__ == "__main__":
    unittest.main()
