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


def build(program, output):
    return subprocess.run([ROOT / "tools/build-unproved.sh", ROOT / program, output], capture_output=True, encoding="utf-8")


class UnprovedTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.output = Path(directory.name, "program")

    def test_builds_a_server_that_answers(self):
        built = build("tests/live/echo_server", self.output)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertTrue(Server(self.output).ends_well())

    def test_builds_a_program_with_every_library(self):
        built = build("examples/notes", self.output)
        self.assertEqual(built.returncode, 0, built.stderr)
        self.assertTrue(self.output.exists())

    def test_leaves_verified_builds_alone(self):
        axioms = self.output.with_name("program.axioms")
        axioms.touch()
        self.assertNotEqual(build("examples/hello", self.output).returncode, 0)
        self.assertFalse(self.output.exists())
        among_outputs = (ROOT / "bazel-bin").resolve() / "unproved"
        self.assertNotEqual(build("examples/hello", among_outputs).returncode, 0)
        self.assertFalse(among_outputs.exists())


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    unittest.main()
