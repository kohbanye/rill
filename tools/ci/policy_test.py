#!/usr/bin/env python3
"""@req REQ-VER-003, REQ-VER-004, REQ-VER-006, REQ-VER-007, REQ-VER-012, REQ-NFR-008, REQ-NFR-010"""
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import policy

POLICY = {"unproved_allowed": {}, "axioms_allowed": {"Known": "a reason"}, "layers": [["low"], ["middle", "other"], ["high"]]}


class PolicyTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        for name, value in (("ROOT", self.root), ("POLICY", POLICY)):
            patch = mock.patch.object(policy, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def check(self, find, path, passing=(), failing=()):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        for texts, count in ((passing, 0), (failing, 1)):
            for text in texts:
                file.write_text(text, encoding="utf-8")
                self.assertEqual(len(list(find())), count, text)
        file.unlink()

    def test_finds_stubs(self):
        self.check(
            policy.source_problems, "packages/low/src/a.rt",
            passing=["// todo!()", "todo != 1", "my_todo!()"],
            failing=["todo!()", "todo! {}", "todo![]", "unimplemented !()", 'f("//", todo!())', "/* */ todo!()", "{-1}\ntodo!()", "a; // todo!()", "-- x; todo!()", "/*\n// */ todo!()", "{-\n// -} todo!()", "b\"https:\\\n//a\", todo!()"],
        )

    def test_refuses_linked_folders(self):
        (self.root / "packages/low").mkdir(parents=True)
        (self.root / "packages/low/src").symlink_to(self.root)
        self.assertEqual(len(list(policy.library_problems())), 1)

    def test_names_the_line(self):
        source = self.root / "packages/low/src/a.rt"
        source.parent.mkdir(parents=True)
        source.write_text("a\n\n  // b\n\ntodo!()", encoding="utf-8")
        [problem] = policy.source_problems()
        self.assertIn("a.rt:5:", problem)

    def test_finds_libraries_that_may_panic(self):
        for path in ("packages/low/src/lib.rt", "packages/low/tests/a/src/lib.rt"):
            self.check(
                policy.library_problems, path,
                passing=["#![never_panics]", "//! A library.\n\n#![targets(\"a\")]\n#![ total ]", "// a\n#![targets(\"a\")] // c\n#![total]", "  \n#![total] // a", "#![total(derives)]\n#![never_panics]", "#![ edition = \"2026\" ]\n#![ targets( \"a\", ) ]\n#![total]", "#![targets(\n    \"a\",\n    \"b\",\n)]\n#![never_panics]", "#![targets(\n    \"a\", // b\n)]\n#![never_panics]"],
                failing=["", "#![total(derives)]", "// #![total]", "/*\n#![total]\n*/", "/* a */ // #![total]", "/* /* a */\n#![total]\n*/", "#![/* ] #![total] */ targets(\"a\")]", "#![/* ]\n#![total]\n*/ a]",
                         "#![targets(\"a\") // ] #![total]\n]", "#![doc = \"[a] #![total]\"]", "#![doc = \"[a]\n#![total]\n\"]", "    \n" * 100, "#![doc(\"a\\\")]\n#![total]\n\")]"],
            )

    def test_finds_foreign_code(self):
        for path in ("examples/a/src/main.rt", "experiments/a/src/lib.rs", "tests/a/src/main.rt"):
            self.check(
                policy.source_problems, path,
                passing=['extern "Rattle" fn a() {}', 'extern\n"Rattle" fn a() {}', "// extern", "external();", "r#extern: bool,"],
                failing=['unsafe extern "C" {', "extern {", 'extern "Rust" {', "extern crate a;", "{-1}\nextern {}"],
            )

    def test_checks_the_arguments_of_rules(self):
        self.check(
            policy.rule_problems, "apps/a/BUILD",
            passing=[
                "load('@rattle//bazel:rules.bzl', 'rattle_library', 'rattle_binary')", "rattle_library(name = 'a', cc_deps = None)",
                "rattle_binary(name = 'a', axioms = ['Known'], proved = True)",
            ],
            failing=[
                "rattle_library(name = 'a', cc_deps = [])", "rattle_library(name = 'a', rust_deps = ['b'])",
                "rattle_library(name = 'a', proves_on_build = False)", "rattle_library(name = 'a', unproved_tests = ['b'])",
                "rattle_binary(name = 'a', proved = False)", "rattle_binary(name = 'a', unproved = ['b'])",
                "rattle_binary(name = 'a', axioms = ['Other'])",
            ],
        )

    def test_looks_into_each_folder_of_ours(self):
        for path in ("a/third_party/BUILD", "a/bazel-a/BUILD"):
            self.check(policy.rule_problems, path, failing=["rattle_library(name = 'a', proved = False)"])
        self.check(policy.rule_problems, "third_party/a/BUILD", passing=["cc_library(name = 'a')"])
        self.check(policy.workflow_problems, "tools/a/action.yml", failing=["- uses: a/b@v4"])

    def test_refuses_what_it_can_not_check(self):
        self.check(
            policy.rule_problems, "BUILD",
            failing=[
                "rattle_library('a')", "rattle_library(name = 'a', root = 'other.rt')", "rattle_binary(name = 'a', tags = ['manual'])",
                "rattle_library(name = 'a', **MORE)", "rattle_library(name = 'a', deps = DEPS)",
                "rattle_library(name = 'a', deps = ['//packages/' + 'high:a'])", "rule = rattle_library",
                "load('@rattle//bazel:rules.bzl', lib = 'rattle_library')", "load('@rattle//bazel:rules.bzl', 'rattle_join')",
                "rattle_join(name = 'a', crate = ':b', image = ':c')", "antt_library(name = 'a', axioms = ['Known'])",
                "alias(name = 'a', actual = '//packages/high:a')", "[rattle_library(name = n) for n in ['a']]",
            ],
        )

    def test_finds_dependencies_that_do_not_go_down(self):
        def rule(label):
            return "rattle_library(name = 'a', deps = ['{}'])".format(label)

        for name in ("BUILD", "BUILD.bazel", "inner/BUILD.bazel"):
            self.check(
                policy.layer_problems, "packages/middle/" + name,
                passing=[
                    rule("//packages/low"), rule("//packages/low:low"), rule("//packages/middle:own"), rule(":own"), rule("@rattle//library/std"),
                    "rattle_library(name = 'a', visibility = ['//packages/high:__pkg__'])",
                ],
                failing=[
                    rule("//packages/other:a"), rule("//packages/high:a"), rule("//packages/new:a"), rule("@@//packages/high:a"), rule("//tools:a"),
                    "rattle_test(name = 'a', crate = '//packages/high:a')", "rattle_library(name = 'a', test_deps = ['//packages/high:a'])",
                ],
            )
        self.check(policy.layer_problems, "packages/new/BUILD", failing=[""])
        with mock.patch.dict(POLICY, layers=[["low"], ["low", "high"]]):
            self.assertEqual(len(list(policy.layer_problems())), 1)

    def test_finds_actions_that_a_tag_names(self):
        commit = "a/b@" + "0" * 40
        self.check(
            policy.workflow_problems, ".github/workflows/a.yml",
            passing=["  - uses: {} # v4".format(commit), '  - uses: "{}"'.format(commit), "- {uses: " + commit + "}", "steps: [uses: " + commit + "]", "- uses: ./a", "# uses: a/b@v4",
                     "- uses: {} # not uses: a/b@v4".format(commit), "- run: echo 'uses: a/b@v4'"],
            failing=[
                "  - uses: a/b@v4", "  - uses: a/b", "- { uses: a/b@v4 }", "steps: [uses: a/b@v4]", "- {name: c, 'uses': 'a/b@v4'}", "  uses: " + commit[:-1],
                "- uses:\n    a/b@v4", "- uses: >-\n    " + commit, "- &a uses: a/b@v4", '- {name: "c #1", uses: a/b@v4}',
            ],
        )


if __name__ == "__main__":
    unittest.main()
