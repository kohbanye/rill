#!/usr/bin/env python3
"""@req REQ-VER-007, REQ-VER-012, REQ-NFR-008, REQ-NFR-010"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import policy

LAYERS = {"unproved_allowed": {}, "axioms_allowed": {}, "layers": [["low"], ["middle", "other"], ["high"]]}


class PolicyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, value in (("ROOT", self.root), ("POLICY", LAYERS)):
            patch = mock.patch.object(policy, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def found(self, find, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        found = list(find())
        file.unlink()
        return len(found)

    def test_finds_stubs(self):
        for stub in ("todo!()", "todo! {}", "todo![]", "unimplemented !()"):
            self.assertEqual(self.found(policy.library_problems, "packages/low/src/a.rt", stub), 1, stub)
        for other in ("// todo!()", "todo != 1", "my_todo!()"):
            self.assertEqual(self.found(policy.library_problems, "packages/low/src/a.rt", other), 0, other)

    def test_finds_foreign_code(self):
        for source in ('unsafe extern "C" {', "extern {", 'extern "Rust" {', "extern crate a;", 'pub extern "C" fn a() {}'):
            self.assertEqual(self.found(policy.foreign_problems, "examples/a/src/main.rt", source), 1, source)
        for source in ('extern "Rattle" fn a() {}', "// extern", "external();"):
            self.assertEqual(self.found(policy.foreign_problems, "examples/a/src/main.rt", source), 0, source)
        self.assertEqual(self.found(policy.foreign_problems, "packages/low/BUILD.bazel", "cc_deps = []"), 1)

    def test_finds_dependencies_that_do_not_go_down(self):
        def found(package, other):
            return self.found(policy.layer_problems, "packages/{}/BUILD.bazel".format(package), 'deps = ["//packages/{}:a"]'.format(other))

        self.assertEqual([found("middle", "low"), found("high", "low"), found("high", "other")], [0, 0, 0])
        self.assertEqual([found("middle", "other"), found("low", "high"), found("high", "new"), found("new", "low")], [1, 1, 1, 1])

    def test_finds_actions_that_a_tag_names(self):
        def found(action):
            return self.found(policy.workflow_problems, ".github/workflows/a.yml", "      - uses: {}\n".format(action))

        self.assertEqual([found("a/b@v4"), found("a/b"), found("a/b@" + "0" * 39)], [1, 1, 1])
        self.assertEqual([found("a/b@" + "0" * 40 + " # v4"), found("./tools/action")], [0, 0])


if __name__ == "__main__":
    unittest.main()
