#!/usr/bin/env python3
"""Checks that the code in docs/handlers.md is that of templates/service, tests/replies or tests/books, and that its wrong
version and the refusal shown for it are those that wrong_versions.py checks.

@req REQ-DX-002
"""
import json
import re
import unittest
from pathlib import Path

from wrong_versions import read_refusals

ROOT = Path(__file__).resolve().parents[2]
PROGRAMS = [ROOT / "templates" / "service", ROOT / "tests" / "replies", ROOT / "tests" / "books"]
SOURCE = "templates/service/src/main.rt"
BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.M | re.S)
FENCE = re.compile(r"^[ \t>]*(?:`{3}|~{3}).*$", re.M)
PLACE = re.compile(r"line (?:\w+ \+ )?\d+ :")


def without_places(text):
    return PLACE.sub("line N :", text)


class GuideTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.blocks = {}
        guide = (ROOT / "docs" / "handlers.md").read_text(encoding="utf-8")
        cls.fences = FENCE.findall(guide)
        cls.found = BLOCK.findall(guide)
        for language, text in cls.found:
            cls.blocks.setdefault(language, []).append(text)
        cls.version = next(v for v in json.loads((ROOT / "tools/ci/wrong_versions.json").read_text(encoding="utf-8")) if v["source"] == SOURCE)

    def test_no_block_is_overlooked_or_empty(self):
        self.assertEqual(self.fences, [fence for language, _ in self.found for fence in (f"```{language}", "```")])
        for _, text in self.found:
            self.assertTrue(text.strip())

    def test_each_kind_of_block_is_checked(self):
        self.assertEqual(set(self.blocks), {"sh", "rattle", "antt", "diff", "text"})

    def test_code_is_that_of_a_program(self):
        for language, pattern in (("rattle", "*.rt"), ("antt", "*.antt")):
            sources = [path.read_text(encoding="utf-8") for program in PROGRAMS for path in program.rglob(pattern)]
            for block in self.blocks[language]:
                self.assertTrue(any(block in source for source in sources), block)

    def test_the_wrong_version_is_one_that_is_refused(self):
        shown = "-{right}\n+{wrong}\n".format(**self.version)
        self.assertEqual([re.sub(r"^([-+])\s+", r"\1", block, flags=re.M) for block in self.blocks["diff"]], [shown])

    def test_the_refusal_is_the_one_recorded(self):
        refusal = read_refusals((ROOT / "tools/ci/refusals.txt").read_text(encoding="utf-8"))[self.version["is"]]
        for block in self.blocks["text"]:
            for line in block.splitlines():
                self.assertIn(without_places(line) + "\n", without_places(refusal))


if __name__ == "__main__":
    unittest.main()
