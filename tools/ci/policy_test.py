#!/usr/bin/env python3
"""@req REQ-VER-003, REQ-VER-004, REQ-VER-006, REQ-VER-007, REQ-VER-010, REQ-VER-012, REQ-NFR-008, REQ-NFR-010"""
import json
import re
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


class ReleaseTest(unittest.TestCase):
    """What may write in the release workflow, and when."""

    source = policy.ROOT / ".github/workflows/release.yml"
    granted = json.loads((policy.ROOT / "tools/ci/policy.json").read_text(encoding="utf-8"))["may_write"][".github/workflows/release.yml:publish"]

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.text = self.source.read_text(encoding="utf-8")
        self.copy = Path(directory.name) / ".github/workflows/release.yml"
        self.copy.parent.mkdir(parents=True)
        patch = mock.patch.object(policy, "ROOT", Path(directory.name))
        patch.start()
        self.addCleanup(patch.stop)

    def problems_after(self, old, new):
        self.assertEqual(self.text.count(old), 1, old)
        self.copy.write_text(self.text.replace(old, new), encoding="utf-8")
        return list(policy.job_problems())

    def test_only_a_pushed_tag_of_a_release_reaches_publish(self):
        condition = self.granted["if"].replace("&&", "and").replace("github.event_name", "event").replace("github.ref", "ref")
        for event, ref, runs in (
            ("push", "refs/tags/v1.0.0", True), ("push", "refs/heads/main", False), ("push", "refs/heads/v1", False), ("push", "refs/tags/rattle-1", False),
            ("workflow_dispatch", "refs/heads/main", False), ("workflow_dispatch", "refs/tags/v1.0.0", False),
        ):
            names = {"event": event, "ref": ref, "startsWith": str.startswith}
            self.assertEqual(eval(condition, {"__builtins__": {}}, names), runs, (event, ref))

    def test_refuses_other_ways_to_write(self):
        condition, limit = "    if: " + self.granted["if"] + "\n", "    timeout-minutes: 360\n"
        reads, writes = "permissions:\n  contents: read\n", "      contents: write\n"
        self.assertEqual(self.problems_after(condition, condition), [])
        for old, new in (
            (condition, ""), (condition, "    if: always()\n"), (condition, condition.replace("\n", " || true\n")), (condition, "    # " + condition.strip() + "\n"),
            (condition, condition + "      || github.event_name == 'workflow_dispatch'\n"), (condition, condition + "\n      || true\n"),
            (condition, condition.replace("if: ", "if: >-\n      ")), (condition, condition + "    if: always()\n"), (condition, condition + "    IF: always()\n"),
            (reads, ""), (reads, "permissions: write-all\n"), (reads, reads + "  id-token: write\n"), (reads, reads.replace("read", "write")), (reads, reads + reads),
            (writes, writes + "      packages: write\n"), (writes, ""),
            *((limit, limit + "    " + line) for line in (
                "permissions: {contents: write}\n", "permissions:\n      contents: write\n", "permissions: write-all\n", "Permissions: write-all\n",
                '"permissions": write-all\n', "'permissions': write-all\n", '"permi\\u0073sions": write-all\n', "? permissions\n    : write-all\n",
                "permissions : write-all\n", "&a permissions: write-all\n", "<<: *a\n", "\u2028    permissions: write-all\n", "\r    permissions: write-all\n",
                "!!str permissions: write-all\n", "name: \"\n", "name: 'a\n", "name: [a,\n", "name: [\"a]\n", "strategy:\n      matrix:\n        a:\n          - - \"b\n", "strategy:\n      matrix:\n        a:\n          - \"b\n", "name: \"\\x41\"\n",
            )),
            ("  publish:\n", "  other:\n"), ("  publish:\n", "  other: {permissions: write-all}\n  publish:\n"),
        ):
            self.assertNotEqual(self.problems_after(old, new), [], new)

    def test_refuses_runners_that_change(self):
        old = "    runs-on: ubuntu-26.04\n    timeout-minutes: 360\n"
        for new in ("ubuntu-latest", "[ubuntu-latest]", "${{ format('ubuntu-{0}', 'latest') }}", "ubuntu-26.04\n      -latest", "\n      group: a", "\"ubuntu-latest\"", "self-hosted"):
            self.assertNotEqual(self.problems_after(old, "    runs-on: {}\n    timeout-minutes: 360\n".format(new)), [], new)
        self.assertNotEqual(self.problems_after(old, "    timeout-minutes: 360\n"), [])

    def test_reads_keys_in_any_case(self):
        jobs = "    runs-on: ubuntu-26.04\n    timeout-minutes: 360\n"
        self.assertEqual(self.problems_after(jobs, jobs.replace("runs-on", "Runs-On")), [])
        self.assertNotEqual(self.problems_after("jobs:\n", "Jobs:\n  other:\n    runs-on: ubuntu-latest\n"), [])

    def test_refuses_actions_that_can_change(self):
        for action in ("actions/checkout", "actions/download-artifact", "actions/attest-build-provenance"):
            pinned = re.search(re.escape(action) + "@[0-9a-f]{40}", self.text)[0]
            for new in (pinned + ",latest", pinned + "x", pinned[:-1], action + "@v4", '"' + pinned + ',latest"'):
                self.assertNotEqual(self.problems_after(pinned, new), [], new)
        step = "      - name: Verification policy\n"
        self.assertNotEqual(self.problems_after(step, "      - Uses: a/b@v4\n" + step), [])

    def test_allows_other_keys_named_permissions(self):
        limit = "    timeout-minutes: 360\n"
        self.assertEqual(self.problems_after(limit, limit + "    env:\n      PERMISSIONS: read\n"), [])

    def test_reads_a_script_as_one_value(self):
        self.assertEqual(self.problems_after("          chmod +x evidence/bin/*\n", "          permissions: write-all\n"), [])

    def test_publish_takes_only_the_evidence_of_its_run_and_checks_it_first(self):
        publish = self.text.split("\n  publish:\n")[1]
        for name in ("checkout", "run-id", "github-token", "repository:"):
            self.assertNotIn(name, publish)
        steps = [publish.index(step) for step in ("needs: build", "actions/download-artifact@", "xargs -0r sha256sum | cmp - SHA256SUMS", "tar -czf evidence.tar.gz evidence", "actions/attest-build-provenance@", "gh release create")]
        self.assertEqual(steps, sorted(steps))
        self.assertIn("--draft --verify-tag", publish)
        self.assertIn('case "$TAG" in *-*) prerelease=true ;; *) prerelease=false ;; esac', publish)
        self.assertEqual(publish.count("\"$(tagged)\" = \"$GITHUB_SHA\""), 2)
        self.assertEqual(self.text.count("gh release create"), 1)


if __name__ == "__main__":
    unittest.main()
