#!/usr/bin/env python3
"""Tests of `tools/build-unproved.sh`.

@req REQ-DX-005
"""

import os
import random
import resource
import shutil
import signal
import string
import subprocess
import tempfile
import unittest
from pathlib import Path

from client import ROOT, Server

ANSWER = 42
# With these a plain `bazel build` succeeds and leaves what an earlier one has built.
FORGOTTEN = "build --build_tests_only --build_tag_filters=none --nobuild --output_groups=default\n"
# The tables of a program take more than this, unless its rule says otherwise.
LITTLE_MEMORY = 128 << 20


def build(program, output, **settings):
    environment = dict(os.environ, **settings)
    return subprocess.run([ROOT / "tools/build-unproved.sh", ROOT / program, output], env=environment, capture_output=True, encoding="utf-8")


def replace(file, old, new):
    text = file.read_text(encoding="utf-8")
    assert old in text
    file.write_text(text.replace(old, new), encoding="utf-8")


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

    def copy(self):
        """The folder of a copy of tests/unfinished, whose files a test may change."""
        folder = ROOT / "apps" / ("trial" + "".join(random.choice(string.ascii_lowercase) for _ in range(12)))
        self.addCleanup(lambda: any(folder.parent.iterdir()) or folder.parent.rmdir())
        self.addCleanup(shutil.rmtree, folder)
        shutil.copytree(ROOT / "tests/unfinished", folder)
        replace(folder / "program/BUILD.bazel", "//tests/unfinished/", "//apps/{}/".format(folder.name))
        return folder

    def test_builds_what_the_sources_say_now(self):
        folder, settings = self.copy(), self.output.with_name("bazelrc")
        settings.write_text(FORGOTTEN)
        for answer in (ANSWER, ANSWER + 1):
            replace(folder / "answer/src/lib.rt", "    {}\n".format(ANSWER), "    {}\n".format(answer))
            built = build(folder / "program", self.output, BAZELRC=str(settings))
            self.assertEqual(built.returncode, 0, built.stderr)
            self.assertEqual(subprocess.run([self.output]).returncode, answer)

    def test_gives_a_program_the_sizes_of_its_rule(self):
        folder = self.copy()
        limit = lambda: resource.setrlimit(resource.RLIMIT_AS, (LITTLE_MEMORY, LITTLE_MEMORY))
        rules, programs = folder / "program/BUILD.bazel", set()
        plain = rules.read_text(encoding="utf-8")
        for size, status in (("", -signal.SIGSEGV), ("    table_space = 1048576,\n", ANSWER), ("    stack_size = 1048576,\n", -signal.SIGSEGV)):
            rules.write_text(plain, encoding="utf-8")
            replace(rules, '    name = "program",\n', '    name = "program",\n' + size)
            built = build(folder / "program", self.output)
            self.assertEqual(built.returncode, 0, built.stderr)
            self.assertEqual(subprocess.run([self.output], preexec_fn=limit).returncode, status)
            programs.add(self.output.read_bytes())
        self.assertEqual(len(programs), 3)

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
