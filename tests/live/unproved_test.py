#!/usr/bin/env python3
"""Tests of `tools/build-unproved.sh`.

@req REQ-DX-005
"""

import signal
import subprocess
import tempfile
import unittest
from pathlib import Path

from client import ROOT, Server

ANSWER = 42


def build(program, output):
    return subprocess.run([ROOT / "tools/build-unproved.sh", ROOT / program, output], capture_output=True, encoding="utf-8")


class UnprovedTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name, "program")

    def test_builds_on_a_library_whose_proof_fails(self):
        verified = subprocess.run(["bazel", "build", "//tests/unfinished/program"], cwd=ROOT, capture_output=True, encoding="utf-8")
        self.assertNotEqual(verified.returncode, 0)
        self.assertIn("`answer` has goals that proofs/ doesn't answer", verified.stderr)
        built = build("tests/unfinished/program", self.output)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertEqual(subprocess.run([self.output]).returncode, ANSWER)

    def test_builds_a_server_that_answers(self):
        built = build("tests/live/echo_server", self.output)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertTrue(Server(self.output).ends_well())

    def test_builds_a_program_with_every_library(self):
        built = build("examples/notes", self.output)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertTrue(self.output.exists())

    def test_writes_over_no_program_with_a_list_of_axioms(self):
        axioms = self.output.with_name("program.axioms")
        self.output.write_text("verified")
        axioms.write_text("listed")
        refused = build("examples/hello", self.output)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("belongs to a verified build", refused.stderr)
        self.assertEqual((self.output.read_text(), axioms.read_text()), ("verified", "listed"))

    def test_writes_nothing_among_the_outputs_of_bazel(self):
        output = (ROOT / "bazel-bin").resolve(strict=True) / "unproved"
        refused = build("examples/hello", output)
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("is among the outputs of Bazel", refused.stderr)
        self.assertFalse(output.exists())


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
