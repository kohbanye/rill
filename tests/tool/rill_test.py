#!/usr/bin/env python3
"""Tests what `tools/rill` does with files and with the answers of Bazel, for which a small script stands in here.

@req REQ-DX-003, REQ-DX-005, REQ-NFR-009, REQ-VER-010
"""

import contextlib
import hashlib
import importlib
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
SPECIFICATIONS = json.loads((ROOT / "specification-version.json").read_text(encoding="utf-8"))["specifications"]
# As a hook of Git has them, they would have each command here change the repository of the hook.
for name in subprocess.run(["git", "rev-parse", "--local-env-vars"], check=True, stdout=subprocess.PIPE, encoding="utf-8").stdout.split():
    os.environ.pop(name, None)

BAZEL = """#!/usr/bin/env python3
import json, os, shutil, sys
from pathlib import Path
here = Path(__file__).parent
with open(here / "calls", "a") as calls:
    calls.write(" ".join(sys.argv[1:]) + "\\n")
root = [argument.split("=", 1)[1] for argument in sys.argv[1:] if argument.startswith("--output_user_root=")]
if root and "info output_base" in " ".join(sys.argv):
    external = Path(root[0], "base/external")
    external.mkdir(parents=True, exist_ok=True)
    for name, folder in {"rattle+": "third_party/rattle", **json.loads((here / "overrides").read_text())}.items():
        if not (external / name).exists():
            (external / name).symlink_to(Path(folder).resolve())
    if (here / "real").exists() and not (external / "copied").exists():
        shutil.copytree(here.parent / "real", external, symlinks=True, dirs_exist_ok=True)
    sys.exit(print(external.parent))
for part, says, status in json.loads((here / "answers").read_text()):
    if part in " ".join(sys.argv[1:]):
        report = [argument.split("=", 1)[1] for argument in sys.argv[1:] if argument.startswith("--build_event_json_file=")]
        if report:
            if (here / "swapped").exists():
                there = here.parent / "base/external/rattle+"
                there.rename(there.with_name("before"))
                there.symlink_to("before/build")
            checkout = here.parent / ("own" if (here.parent / "own").exists() else "rill")
            if Path.cwd() != checkout and (checkout / "out").exists():
                shutil.copytree(checkout / "out", "out", dirs_exist_ok=True)
                for program in filter(Path.is_file, Path("out").rglob("*")):
                    program.write_text("a program of a clone")
                says = says.replace(checkout.as_uri() + "/", Path.cwd().as_uri() + "/")
            Path(report[0]).write_text(says)
            if (here / "locks").exists():
                Path("MODULE.bazel.lock").write_text("new")
            if (here / "moves").exists():
                os.system("git -C '{}' -c core.hooksPath=/dev/null -c user.name=a -c user.email=a@example.com commit --quiet --allow-empty --message b".format((here / "moves").read_text()))
            if (here / "keep").exists():
                shutil.copy("apps/shop/src/main.rt", here / "kept")
            (here / "settings").write_text("{}{}".format(list(map(str, Path().glob("user.bazelrc"))), os.environ.get("BAZELRC")))
            by = here / "saved-by"
            if (here / "saved").exists() and (not by.exists() or by.read_text() in sys.argv):
                saved = Path((here / "saved").read_text())
                before = saved.read_text() if (here / "undone").exists() else None
                saved.write_text("saved" if before is None else before)
        elif says:
            print(says)
        sys.exit(status)
sys.exit("nothing to say to " + " ".join(sys.argv[1:]))
"""
BUILD = """#!/bin/sh
echo "$1" > "$(dirname "$0")/asked"
cp "$(dirname "$0")/program" "$2"
"""


class ToolTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, "rill")
        self.tool = self.root / "tools/rill"
        self.programs = Path(folder.name, "programs")
        self.programs.mkdir()
        for path in ("tools/rill", "tools/ci/policy.py", "tools/ci/policy.json", "tools/ci/evidence.py", "specification-version.json"):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, self.root / path)
        shutil.copytree(ROOT / "templates", self.root / "templates")
        (self.programs / "bazel").write_text(BAZEL)
        (self.programs / "bazel").chmod(0o755)
        (self.programs / "overrides").write_text("{}")
        self.compiler = self.root.parent / "base/external/rattle+/build/rattle"
        self.compiler.parent.mkdir(parents=True)
        self.compiler.write_text("a compiler")
        rattle = self.compiler.parents[1]
        (rattle / ".gitignore").write_text("build")
        self.pin(self.commit(rattle))
        self.answers = {"rattle": ("query @rattle//bazel:all", ("", 0)), "base": ("info output_base", (str(rattle.parents[1]), 0))}
        self.answer()

    def git(self, folder, *arguments):
        done = subprocess.run(["git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=a", "-c", "user.email=a@example.com", "-C", folder, *arguments], check=True, capture_output=True, encoding="utf-8")
        return done.stdout.strip()

    def commit(self, folder):
        self.git(folder, "init", "--quiet")
        self.git(folder, "add", "--all")
        self.git(folder, "commit", "--quiet", "--message", "a")
        return self.git(folder, "rev-parse", "HEAD")

    def pin(self, commit, compiler="a compiler"):
        lines = ("# pinned", "RATTLE_COMMIT=" + commit, "RATTLE_SHA256=" + hashlib.sha256(compiler.encode()).hexdigest())
        (self.root / "tools/ci/rattle-toolchain.env").write_text("\n".join(lines))

    def answer(self, **changes):
        """What Bazel says of the application `shop`, or of the one made last."""
        self.answers.update(changes)
        (self.programs / "answers").write_text(json.dumps([[part, *answer] for part, answer in self.answers.values()]))

    def report(self, name, *outputs, success=True):
        """The events of a build, of which the last output is in a set inside another."""
        files = [{"files": [{"uri": (self.root / "out" / output).as_uri()}]} for output in outputs]
        for number in range(1, len(files)):
            files[number - 1]["fileSets"] = [{"id": str(number)}]
        events = [{"id": {"namedSet": {"id": str(number)}}, "namedSetOfFiles": each} for number, each in enumerate(files)]
        groups = [{"name": "default", "fileSets": [{"id": "0"}]}] if files else []
        completed = {"success": True, "outputGroup": groups} if success else {}
        events += [{"id": {"targetCompleted": {"label": "//apps/{}:other".format(name)}}, "completed": {}}, {"id": {"started": {}}},
                   {"id": {"targetCompleted": {"label": "//apps/{0}:{0}".format(name)}}, "completed": completed}]
        return "\n".join(map(json.dumps, events))

    def results(self, *lines, package="//apps/shop"):
        """The events of a test whose log has these lines."""
        log = self.programs / "{}.log".format(len(list(self.programs.iterdir())))
        log.write_text("\n".join(lines))
        files = [{"name": "test.xml", "uri": "file:///none"}, {"name": "test.log", "uri": log.as_uri()}]
        return json.dumps({"id": {"testResult": {"label": package + (":shop_test" if package.endswith("shop") else ":a_test")}}, "testResult": {"status": "PASSED", "testActionOutput": files}})

    def says(self, name, packages=(), tests=""):
        self.answer(**{
            name + "_programs": ('kind("^_binary rule$", //apps/{}/...)'.format(name), ("//apps/{0}:{0}".format(name), 0)),
            name + "_packages": ("deps(//apps/{}/...:*)".format(name), ("\n".join(["apps/" + name, *packages]), 0)),
            name + "_rules": ("kind(rule, //apps/{}/...) except".format(name), ("//apps/{0}:{0}\n//apps/{0}/more:more".format(name), 0)),
            name + "_tests": ("tests(//apps/{}/...)".format(name), (tests, 0)),
            name + "_build": (" //apps/{0}:{0} //apps/{0}/more:more".format(name), (self.report(name, "apps/{0}/{0}".format(name)), 0)),
            "test": ("test --build", ("", 0)),
        })
        return self.root / "out/apps" / name / name

    def fail(self, key, says=None, status=1):
        part, (before, _) = self.answers[key]
        self.answer(**{key: (part, (before if says is None else says, status))})

    def calls(self):
        file = self.programs / "calls"
        return file.read_text().splitlines() if file.exists() else []

    def rill(self, *arguments, path=None):
        environment = dict(os.environ, PATH=path or "{}:{}".format(self.programs, os.environ["PATH"]))
        environment.pop("GITHUB_ACTIONS", None)
        return subprocess.run([self.tool, *arguments], cwd="/", env=environment, capture_output=True, encoding="utf-8")

    def assertRefused(self, done, reason):
        self.assertEqual(done.returncode, 1, done)
        self.assertIn(reason, done.stderr)
        self.assertNotIn("is verified", done.stdout)
        self.assertNotIn("Traceback", done.stderr)

    def make(self, name="shop"):
        made = self.rill("new", name)
        self.assertEqual(made.returncode, 0, made.stderr)
        executable = self.says(name)
        executable.parent.mkdir(parents=True)
        executable.write_text("a program")
        executable.with_name(name + ".verdict").write_text("a program")
        return self.root / "apps" / name

    def change(self, file, old, new):
        text = file.read_text(encoding="utf-8")
        self.assertIn(old, text)
        file.write_text(text.replace(old, new, 1), encoding="utf-8")


class NewTest(ToolTest):
    def test_copies_the_template_under_its_name(self):
        application, template = self.make(), self.root / "templates/service"
        files = {path.relative_to(template) for path in template.rglob("*") if path.is_file()}
        self.assertEqual({path.relative_to(application) for path in application.rglob("*") if path.is_file()}, files)
        for file in files:
            text = (application / file).read_text(encoding="utf-8")
            self.assertNotIn("service", text)
            self.assertEqual(text.replace("Rattle.shop.", "Rattle.service.").replace('"shop"', '"service"'), (template / file).read_text(encoding="utf-8"))
        self.assertEqual(self.calls(), [])

    def test_refuses_names_that_no_application_can_have(self):
        for name in ("", "a", "Shop", "my-shop", "shop1", "../shop", "/shop", "shop/x", "shop\n", "é", "a" * 41, "match", "std", "record"):
            self.assertRefused(self.rill("new", name), "name")
        self.assertFalse((self.root / "apps").exists())

    def test_leaves_what_is_there(self):
        application = self.make()
        (application / "BUILD.bazel").write_text("mine")
        self.assertRefused(self.rill("new", "shop"), "exists already")
        self.assertEqual((application / "BUILD.bazel").read_text(), "mine")
        (self.root / "apps/other").symlink_to("nowhere")
        self.assertRefused(self.rill("new", "other"), "exists already")
        (self.root / "apps").rename(self.root / "elsewhere")
        (self.root / "apps").symlink_to("elsewhere")
        self.assertRefused(self.rill("new", "bank"), "apps is a link")
        self.assertFalse((self.root / "elsewhere/bank").exists())

    def test_makes_nothing_of_a_template_that_is_not_whole(self):
        (self.root / "templates/service/proofs/Lib.antt").unlink()
        self.assertRefused(self.rill("new", "shop"), "lacks proofs/Lib.antt")
        shutil.rmtree(self.root / "templates")
        self.assertRefused(self.rill("new", "shop"), "lacks BUILD.bazel")
        self.assertFalse((self.root / "apps").exists())

    def test_leaves_no_half_of_an_application(self):
        (self.root / "apps").mkdir()
        (self.root / "templates/service/src/main.rt").write_bytes(b"\xff")
        self.assertNotEqual(self.rill("new", "shop").returncode, 0)
        self.assertEqual(list((self.root / "apps").iterdir()), [])


class VerifyTest(ToolTest):
    def test_verifies_a_new_application(self):
        self.make()
        done = self.rill("verify", "shop")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("shop is verified", done.stdout)
        [build] = [call.split() for call in self.calls() if call.startswith("build")]
        self.assertIn("--@rattle//bazel:rattle=@rattle//:bootstrapped", build)
        self.assertEqual(build[:5], ["build", "--build", "--run_validations", "--output_groups=default", "--build_tests_only=false"])
        self.assertEqual(build[-2:], ["//apps/shop:shop", "//apps/shop/more:more"])
        self.assertFalse([call for call in self.calls() if call.startswith("test")])

    def test_runs_each_test_whatever_the_settings_of_bazel_leave_out(self):
        self.make()
        self.says("shop", tests="//apps/shop:shop_test\n//apps/shop/more:a_test")
        results = [self.results(), self.results(package="//apps/shop/more")]
        self.fail("test", results[0], 0)
        self.assertRefused(self.rill("verify", "shop"), "Bazel doesn't report that these tests passed: //apps/shop/more:a_test\n")
        self.fail("test", "\n".join(results), 0)
        self.assertEqual(self.rill("verify", "shop").returncode, 0)
        [_, test] = [call for call in self.calls() if call.startswith("test")]
        self.assertIn("--test_tag_filters= ", test)
        self.assertTrue(test.endswith(" //apps/shop:shop_test //apps/shop/more:a_test"))
        for status in (1, 3, 4):
            self.fail("test", status=status)
            self.assertRefused(self.rill("verify", "shop"), "a test failed")

    def test_misses_a_test_that_did_not_run(self):
        application = self.make()
        with (application / "BUILD.bazel").open("a") as rules:
            rules.write('\nrattle_test(name = "shop_test", crate = ":shop")\n')
        (application / "src/more.rt").write_text("#[test]\nfn a() {}\n\n#[test]\n#[should_panic]\nfn b() {}\n\n// #[test] fn c() {}\n")
        self.says("shop", tests="//apps/shop:shop_test")
        passed = ["writtenok      shop::more::a", "ok      shop::b", "2 passed, 0 failed"]
        self.fail("test", self.results(*passed), 0)
        self.assertEqual(self.rill("verify", "shop").returncode, 0)
        rules = application / "BUILD.bazel"
        text = rules.read_text()
        for crate in ("//packages/codec:rill_codec", "@rattle//tests/runner/halves"):
            rules.write_text(text + 'rattle_test(name = "other_test", crate = "{}")\n'.format(crate))
            self.fail("test", self.results(*passed[:1]) + "\n" + self.results("ok      other::b").replace("shop_test", "other_test"), 0)
            self.assertRefused(self.rill("verify", "shop"), "apps/shop/src/more.rt: b")
        rules.write_text(text)
        for lines in (passed[:1], ["ignored shop::b", *passed[:1]], []):
            self.fail("test", self.results(*lines), 0)
            self.assertRefused(self.rill("verify", "shop"), "apps/shop/src/more.rt: b")
        (application / "src/other.rt").write_text("#[test]\nfn a() {}\n")
        self.fail("test", self.results(*passed, *passed), 0)
        self.assertRefused(self.rill("verify", "shop"), "apps/shop/src/other.rt: a")
        for text, name in (("#[test]\npub(crate) fn d() {}\n", "d"), ("#[cfg_attr(test, cfg_attr(unix, test))]\nfn e() {}\n", "e"),
                           ("macro_rules! m { ($n:ident) => { #[test] fn $n() {} } }\n", "one whose name"), ("#[test\nfn f() {}\n", "one whose name")):
            (application / "src/other.rt").write_text(text)
            self.assertRefused(self.rill("verify", "shop"), "apps/shop/src/other.rt: " + name)

    def test_tells_the_tests_of_two_packages_apart(self):
        application = self.make()
        for folder in ("one", "two"):
            (application / folder / "src").mkdir(parents=True)
            (application / folder / "BUILD.bazel").write_text('rattle_library(name = "a")\nrattle_test(name = "a_test", crate = ":a")\n')
            (application / folder / "src/lib.rt").write_text("#![never_panics]\n#[test]\nfn works() {}\n")
        packages = ["apps/shop/one", "apps/shop/two"]
        self.says("shop", packages=packages, tests="//apps/shop/one:a_test\n//apps/shop/two:a_test")
        results = [self.results("ok      a::works", package="//" + package) for package in packages]
        self.fail("test", "\n".join(results), 0)
        self.assertEqual(self.rill("verify", "shop").returncode, 0)
        again = application / "one/checks/BUILD"
        again.parent.mkdir()
        again.write_text('rattle_test(name = "a_test", crate = "//apps/shop/one:a")\n')
        self.says("shop", packages=[*packages, "apps/shop/one/checks"], tests="//apps/shop/one:a_test")
        self.fail("test", "\n".join([results[0], self.results("ok      a::works", package="//apps/shop/one/checks")]), 0)
        self.assertRefused(self.rill("verify", "shop"), "apps/shop/two/src/lib.rt: works")

    def test_refuses_files_that_change_meanwhile(self):
        application = self.make()
        (application / "new").mkdir()
        for file in ("specs/Lib.antt", "new/BUILD.bazel"):
            (self.programs / "saved").write_text(str(application / file))
            self.assertRefused(self.rill("verify", "shop"), "shop is NOT verified: its files changed meanwhile")

    def test_takes_a_build_file_of_either_name(self):
        application = self.make()
        (application / "BUILD.bazel").rename(application / "BUILD")
        self.assertEqual(self.rill("verify", "shop").returncode, 0)

    def test_refuses_a_change_that_is_taken_back(self):
        application = self.make()
        (self.programs / "saved").write_text(str(application / "specs/Lib.antt"))
        (self.programs / "undone").touch()
        self.assertRefused(self.rill("verify", "shop"), "its files changed meanwhile")

    def test_refuses_one_that_changes_while_another_is_verified(self):
        self.make("bank")
        self.make()
        (self.programs / "saved").write_text(str(self.root / "apps/bank/specs/Lib.antt"))
        (self.programs / "saved-by").write_text("//apps/shop:shop")
        done = self.rill("verify")
        self.assertIn("bank is NOT verified: its files changed meanwhile", done.stderr)
        self.assertEqual(done.returncode, 1)
        self.assertIn("1 of 2", done.stdout)

    def test_refuses_what_a_build_would_not_show(self):
        for file, old, new, reason in (
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    proved = False,', "skips proofs"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    unproved = ["quote"],', "skips proofs"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    axioms = ["Prim.Axiom.lem"],', "axiom Prim.Axiom.lem"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    tags = ["manual"],', "has tags"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    rust_deps = [],', "links foreign code"),
            ("BUILD.bazel", "rattle_binary(", "genrule(", "can be checked"),
            ("src/main.rt", "fn main()", "#[unconfined]\nfn main()", "unconfined"),
            ("src/main.rt", "#[never_panics]\n", "", "needs #[never_panics]"),
            ("src/main.rt", "    always io", "    requires io", "`always` clause"),
            ("src/main.rt", "fn main()", "fn main() -> always { 7 }\nfn other()", "`always` clause"),
            ("src/main.rt", "fn main()", 'extern "C" { fn exit(); }\nfn main()', "foreign code"),
            ("src/main.rt", "fn main()", "#[test]\nfn a() {}\n\nfn main()", "there is no rattle_test"),
        ):
            with self.subTest(new):
                application = self.make()
                self.change(application / file, old, new)
                done = self.rill("verify", "shop")
                self.assertRefused(done, reason)
                self.assertIn("apps/shop/" + file, done.stderr)
                self.assertFalse([call for call in self.calls() if call.startswith("build")])
                shutil.rmtree(application)
                shutil.rmtree(self.root / "out")

    def test_refuses_sources_behind_a_link(self):
        application = self.make()
        (application / "src").rename(application / "elsewhere")
        (application / "src").symlink_to("elsewhere")
        self.assertRefused(self.rill("verify", "shop"), "apps/shop/src: is a link to a folder")
        (application / "src").unlink()
        (application / "elsewhere").rename(application / "src")
        (self.root / "mine").mkdir()
        (self.root / "mine/BUILD.bazel").write_text("")
        (self.root / "linked").symlink_to("mine")
        self.says("shop", packages=["linked"])
        self.assertRefused(self.rill("verify", "shop"), "linked: is a link to a folder")
        application.rename(self.root / "shop")
        application.symlink_to(self.root / "shop")
        self.assertRefused(self.rill("verify", "shop"), "there is no BUILD.bazel in apps/shop")

    def test_refuses_a_package_that_bazel_does_not_see(self):
        application = self.make()
        (application / "checks").mkdir()
        (application / "checks/BUILD.bazel").write_text("")
        self.assertRefused(self.rill("verify", "shop"), "apps/shop/checks: is left out")
        self.says("shop", packages=["apps/shop/checks"])
        self.assertEqual(self.rill("verify", "shop").returncode, 0)

    def test_looks_at_what_the_application_is_built_from_and_at_nothing_else(self):
        self.make()
        for path, text, reason in (
            ("my own/BUILD.bazel", 'rattle_library(name = "mine", proved = False)', "my own/BUILD.bazel:1: skips proofs"),
            ("packages/codec/BUILD.bazel", 'rattle_library(name = "rill_codec", deps = ["//packages/http:rill_http"])', "not in a layer below"),
            ("packages/codec/src/lib.rt", "pub fn a() ensures { ⊤ } {}", "packages/codec/src/lib.rt: needs #![never_panics]"),
            ("packages/codec/src/a.rt", "pub fn a() {}", "no clause says what the public function a does"),
        ):
            with self.subTest(path):
                file, package = self.root / path, "/".join(path.split("/")[: 1 if path.startswith("my own") else 2])
                file.parent.mkdir(parents=True, exist_ok=True)
                (self.root / package / "BUILD.bazel").write_text("")
                file.write_text(text, encoding="utf-8")
                self.says("shop")
                self.assertEqual(self.rill("verify", "shop").returncode, 0)
                self.says("shop", packages=[package])
                self.assertRefused(self.rill("verify", "shop"), reason)
                file.unlink()
                (self.root / package / "BUILD.bazel").write_text("")
                below = self.root / package / "tests/below/BUILD.bazel"
                below.parent.mkdir(parents=True, exist_ok=True)
                below.write_text('rattle_library(name = "below", proved = False)')
                if not (below.parent / "src").is_symlink():
                    (below.parent / "src").symlink_to(self.root)
                self.assertEqual(self.rill("verify", "shop").returncode, 0)

    def test_takes_the_verdict_of_bazel(self):
        self.make()
        for key, reason in (("shop_programs", "`bazel query"), ("shop_packages", "`bazel query"), ("shop_tests", "`bazel query"), ("shop_rules", "`bazel query"),
                            ("shop_build", "the build refused it")):
            with self.subTest(key):
                before = self.answers[key]
                self.fail(key)
                self.assertRefused(self.rill("verify", "shop"), reason)
                self.answer(**{key: before})
        self.assertEqual(self.rill("verify", "shop").returncode, 0)

    def test_takes_no_program_but_the_one_that_was_built(self):
        self.make()
        for key, says, reason in (
            ("shop_programs", "//apps/shop:other", "no rattle_binary with the name shop"),
            ("shop_programs", "", "no rattle_binary with the name shop"),
            ("shop_build", self.report("shop", "apps/shop/shop", "apps/shop/shop.verdict.axioms"), "shop.verdict.axioms and not"),
            ("shop_build", self.report("shop"), "nothing and not"),
            ("shop_build", self.report("shop", success=False), "doesn't report that it built"),
            ("shop_build", "", "doesn't report that it built"),
        ):
            with self.subTest(says):
                before = self.answers[key]
                self.fail(key, says, 0)
                self.assertRefused(self.rill("verify", "shop"), reason)
                self.answer(**{key: before})
        executable = self.root / "out/apps/shop/shop"
        for spoil in (lambda: executable.write_text("another"), executable.unlink):
            spoil()
            self.assertRefused(self.rill("verify", "shop"), "is not the program that the proofs are of")

    def test_verifies_all_and_fails_for_one(self):
        self.make()
        self.make("bank")
        self.assertIn("2 of 2", self.rill("verify").stdout)
        self.change(self.root / "apps/bank/src/main.rt", "fn main()", "#[unconfined]\nfn main()")
        done = self.rill("verify")
        self.assertEqual(done.returncode, 1)
        self.assertIn("bank is NOT verified", done.stderr)
        self.assertIn("shop is verified", done.stdout)
        self.assertIn("1 of 2", done.stdout)

    def test_says_what_is_missing(self):
        self.assertRefused(self.rill("verify"), "no application")
        self.assertRefused(self.rill("verify", ""), "is no name")
        self.assertRefused(self.rill("verify", "shop"), "there is no BUILD.bazel in apps/shop")
        self.make()
        python = Path(shutil.which("python3")).resolve()
        only_python = self.programs.parent / "only"
        only_python.mkdir()
        (only_python / "python3").symlink_to(python)
        self.assertRefused(self.rill("verify", "shop", path=str(only_python)), "there is no `bazel`")


    def test_refuses_a_program_of_another_build(self):
        """Both files change while the tests run."""
        executable = self.make().parents[1] / "out/apps/shop/shop"
        self.says("shop", tests="//apps/shop:shop_test")
        self.fail("test", self.results(), 0)
        (self.programs / "saved-by").write_text("test")
        (self.programs / "saved").write_text(str(executable))
        executable.with_name("shop.verdict").unlink()
        executable.with_name("shop.verdict").symlink_to("shop")
        self.assertRefused(self.rill("verify", "shop"), "is not the program that the proofs are of")


class ReleaseTest(ToolTest):
    def setUp(self):
        super().setUp()
        self.make()
        self.output = self.root.parent / "shop-1"
        (self.root / ".gitignore").write_text("/out")
        (self.root / ".bazelversion").write_text("1\n")
        shutil.copy(ROOT / ".bazelrc", self.root)
        (self.root / "third_party/rattle").mkdir(parents=True)
        self.git(self.root, "init", "--quiet")
        self.link(self.git(self.compiler.parents[1], "rev-parse", "HEAD"))
        self.head = self.commit(self.root)
        self.answer(version=("--version", ("bazel 1", 0)), shutdown=("shutdown", ("", 0)))

    def link(self, commit):
        self.git(self.root, "update-index", "--add", "--cacheinfo", "160000,{},third_party/rattle".format(commit))

    def assertNothingLeft(self):
        self.assertFalse(self.output.exists())
        self.assertEqual(list(self.root.parent.glob(".rill-release-*")), [])

    def test_collects_the_executable_and_the_evidence(self):
        for arguments, kind in ((["--rehearsal"], "rehearsal"), ([], "release")):
            with self.subTest(kind):
                done = self.rill("release", "shop", self.output, *arguments)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("Nothing is published", done.stdout)
                files = {path.relative_to(self.output).as_posix() for path in self.output.rglob("*") if path.is_file()}
                mark = {"NOT-A-RELEASE.txt"} if arguments else set()
                self.assertEqual(files, {"bin/shop", "verdicts/shop.axioms", "verdicts/build.log", "build-info.txt", "SHA256SUMS"} | mark)
                self.assertEqual((self.output / "bin/shop").read_text(), "a program" if arguments else "a program of a clone")
                self.assertTrue((self.output / "verdicts/shop.axioms").read_text().startswith("none"))
                facts = (self.output / "build-info.txt").read_text().splitlines()
                for fact in ("kind=" + kind, "rill_commit=" + self.head, "rill_specifications=" + SPECIFICATIONS, "executables_here=//apps/shop:shop", "bazel_version=bazel 1", "tests_passed=none, since there are none"):
                    self.assertIn(fact, facts)
                subprocess.run(["sha256sum", "--check", "--strict", "--quiet", "SHA256SUMS"], cwd=self.output, check=True)
                self.assertEqual(len((self.output / "SHA256SUMS").read_text().splitlines()), len(files) - 1)
                builds = [call for call in self.calls() if " --build " in call]
                self.assertEqual("--disk_cache= --remote_cache= " in builds[-1], not arguments)
                self.assertEqual("--nohome_rc --output_user_root=" in builds[-1], not arguments)
                shutil.rmtree(self.output)
                self.assertNothingLeft()

    def test_releases_only_what_is_committed(self):
        source = self.root / "apps/shop/src/main.rt"
        text = source.read_text(encoding="utf-8")
        for spoil, name in ((lambda: source.write_text(text + "\n", encoding="utf-8"), "main.rt"), ((self.root / "apps/shop/new").touch, "apps/shop/new")):
            spoil()
            done = self.rill("release", "shop", self.output)
            self.assertRefused(done, "a release is of a commit")
            self.assertIn(name, done.stderr)
            source.write_text(text, encoding="utf-8")
        self.assertFalse([call for call in self.calls() if " --build " in call])
        self.assertNothingLeft()

    def test_releases_nothing_that_git_ignores(self):
        self.make("bank")
        (self.root / ".git/info/exclude").write_text("/apps/bank\n")
        self.assertRefused(self.rill("release", "bank", self.output), "has no apps/bank: does Git ignore it?")
        self.assertNothingLeft()

    def test_builds_a_release_without_the_settings_of_this_checkout(self):
        (self.root / ".git/info/exclude").write_text("/user.bazelrc\n")
        (self.root / "user.bazelrc").write_text("build --define=checked=take\n")
        with mock.patch.dict(os.environ, BAZELRC="mine"):
            self.assertEqual(self.rill("release", "shop", self.output).returncode, 0)
        self.assertEqual((self.programs / "settings").read_text(), "[]None")

    def test_limits_the_jobs(self):
        for command in (["release", "shop", self.output], ["release", "shop", self.root.parent / "shop-2", "--rehearsal"], ["verify", "shop"]):
            self.assertEqual(self.rill(*command, "--jobs", "3").returncode, 0)
            self.assertIn(" --jobs=3 ", [call for call in self.calls() if " --build " in call][-1])
        for wrong in ("0", "-1", "a"):
            self.assertIn("is no number from 1", self.rill("verify", "shop", "--jobs=" + wrong).stderr)
        self.assertEqual(self.rill("verify", "shop").returncode, 0)
        self.assertNotIn("--jobs", [call for call in self.calls() if " --build " in call][-1])

    def test_releases_nothing_behind_a_link_to_the_outside(self):
        source = self.root / "apps/shop/src/é.rt"
        (self.root.parent / "main.rt").write_text("mine")
        (self.root / "inside").symlink_to("apps")
        self.commit(self.root)
        source.symlink_to(self.root.parent / "main.rt")
        self.commit(self.root)
        done = self.rill("release", "shop", self.output)
        self.assertRefused(done, "links to what isn't in it: apps/shop/src/é.rt\n")
        self.assertNothingLeft()

    def test_fails_if_the_log_can_not_be_written(self):
        with open("/dev/full", "w") as full:
            environment = dict(os.environ, PATH="{}:{}".format(self.programs, os.environ["PATH"]))
            done = subprocess.run([self.root / "tools/rill", "release", "shop", self.output], env=environment, stdout=subprocess.DEVNULL, stderr=full, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertNothingLeft()

    def test_adds_to_the_errors_of_its_caller(self):
        told = self.root.parent / "told"
        told.write_text("before\n")
        with told.open("a") as errors:
            environment = dict(os.environ, PATH="{}:{}".format(self.programs, os.environ["PATH"]))
            subprocess.run([self.root / "tools/rill", "release", "shop", self.output], env=environment, stdout=subprocess.DEVNULL, stderr=errors, check=True)
        self.assertTrue(told.read_text().startswith("before\n"))
        self.assertIn("shop is verified", told.read_text())

    def test_takes_only_the_pinned_rattle(self):
        rattle = self.compiler.parents[1]
        for spoil, reason in ((lambda: self.compiler.write_text("another"), "compiler has the hash"), (self.compiler.unlink, "has no compiler"),
                              ((rattle / "changed").touch, "not the pinned"), (lambda: self.commit(rattle), "not the pinned")):
            spoil()
            for command in (["release", "shop", self.output], ["verify", "shop"]):
                self.assertRefused(self.rill(*command), reason)
            self.compiler.write_text("a compiler")
        self.assertFalse([call for call in self.calls() if " --build " in call])
        self.assertNothingLeft()

    def test_releases_nothing_that_is_built_from_elsewhere(self):
        for name in ("lib+", "rattle+"):
            (self.programs / "overrides").write_text(json.dumps({name: str(self.compiler.parents[1])}))
            self.assertRefused(self.rill("release", "shop", self.output), "from folders that aren't in the commit: {}\n".format(self.compiler.parents[1]))
            self.assertNothingLeft()
        (self.root.parent / "real/copied/src").mkdir(parents=True)
        (self.root.parent / "real/copied/src/lib.rt").symlink_to(self.root / "apps/shop/src/main.rt")
        (self.root.parent / "real/copied/cc").symlink_to("/usr/bin/env")
        (self.programs / "real").touch()
        (self.programs / "overrides").write_text("{}")
        self.assertRefused(self.rill("release", "shop", self.output), "from folders that aren't in the commit: {}\n".format(self.root / "apps/shop/src/main.rt"))

    def test_takes_the_jdk_of_the_system(self):
        (self.root.parent / "jdk/bin").mkdir(parents=True)
        for name in ("java+local_jdk", "copied"):
            (self.root.parent / "real" / name).mkdir(parents=True)
        (self.root.parent / "real/java+local_jdk/bin").symlink_to(self.root.parent / "jdk/bin")
        (self.programs / "real").touch()
        self.assertEqual(self.rill("release", "shop", self.output).returncode, 0)

    def test_releases_only_with_the_dependencies_of_the_commit(self):
        (self.programs / "locks").touch()
        self.assertRefused(self.rill("release", "shop", self.output), "the build changed files of the commit")
        self.assertNothingLeft()

    def test_says_which_tests_passed(self):
        for file, text in (("src/main.rt", "#[test]\nfn a() {}\n"), ("BUILD.bazel", 'rattle_test(name = "shop_test", crate = ":shop")\n')):
            with (self.root / "apps/shop" / file).open("a") as end:
                end.write(text)
        self.commit(self.root)
        self.says("shop", tests="//apps/shop:shop_test")
        self.fail("test", self.results("ok      shop::a"), 0)
        done = self.rill("release", "shop", self.output)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("\ntests_passed=//apps/shop:shop_test\n", (self.output / "build-info.txt").read_text())

    def test_releases_only_with_the_bazel_of_the_commit(self):
        self.answer(version=("--version", ("bazel 2", 0)))
        self.assertRefused(self.rill("release", "shop", self.output), "a release needs Bazel 1, and this is bazel 2")
        self.assertNothingLeft()

    def test_says_that_there_is_no_bazel(self):
        tools = self.root.parent / "tools-only"
        tools.mkdir()
        for name in ("python3", "git"):
            (tools / name).symlink_to(Path(shutil.which(name)).resolve())
        shutil.copytree(self.compiler.parents[1], self.root / "third_party/rattle/rattle")
        self.assertRefused(self.rill("release", "shop", self.output, path=str(tools)), "there is no `bazel`")
        self.assertNothingLeft()

    def test_runs_no_hook_of_the_user(self):
        hook = self.root.parent / "hooks/post-checkout"
        hook.parent.mkdir()
        hook.write_text("#!/bin/sh\necho build > user.bazelrc\n")
        hook.chmod(0o755)
        (self.root / ".git/info/exclude").write_text("/user.bazelrc\n")
        with mock.patch.dict(os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.hooksPath", GIT_CONFIG_VALUE_0=str(hook.parent)):
            self.assertEqual(self.rill("release", "shop", self.output).returncode, 0)
        self.assertEqual((self.programs / "settings").read_text(), "[]None")

    def test_releases_the_files_of_the_commit_whatever_git_is_set_to(self):
        settings = self.root.parent / "home/git"
        settings.mkdir(parents=True)
        (settings / "attributes").write_text("*.rt filter=other\n")
        (settings / "config").write_text("[filter \"other\"]\n\tsmudge = sed 's/fn main/fn  main/'\n\tclean = sed 's/fn  main/fn main/'\n")
        (self.programs / "keep").touch()
        with mock.patch.dict(os.environ, XDG_CONFIG_HOME=str(settings.parent), HOME=str(settings.parent)):
            done = self.rill("release", "shop", self.output)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.programs / "kept").read_bytes(), (self.root / "apps/shop/src/main.rt").read_bytes())

    def test_releases_with_no_settings_from_elsewhere(self):
        for line in ("import /etc/a", "  try-import %workspace%/../a", "try-\\\nimport %workspace%/user.bazelrc.more", '"import" /etc/a', "im\\port /etc/a",
                     "try-import-if-bazel-version ==9.3.1 /etc/a", "import\t/etc/a", 'try-import "%workspace%/user\'.bazelrc"'):
            (self.root / ".bazelrc").write_text(line + "\n")
            self.commit(self.root)
            self.assertRefused(self.rill("release", "shop", self.output), "from .bazelrc alone")
            self.assertNothingLeft()
        self.assertFalse([call for call in self.calls() if " --build " in call])
        for change in (lambda: (self.root / ".bazelrc").write_text("build:importer --jobs=1\nbuild\t--define=mode=import\n# import /etc/a\n"), (self.root / ".bazelrc").unlink):
            change()
            self.commit(self.root)
            self.assertEqual(self.rill("release", "shop", self.output).returncode, 0)
            shutil.rmtree(self.output)

    def test_releases_no_settings_of_one_machine(self):
        (self.root / "user.bazelrc").write_text("build --define=checked=take\n")
        self.commit(self.root)
        self.assertRefused(self.rill("release", "shop", self.output), "the commit has user.bazelrc")
        self.assertNothingLeft()

    def test_names_the_version_of_the_commit_that_it_names(self):
        (self.root / "tools/ci/evidence.py").write_text((ROOT / "tools/ci/evidence.py").read_text() + """

checked, homes = rattle, []


def rattle(home, root=ROOT):
    homes.append(home)
    if sys.argv[1] == "release" and len(homes) == 2:
        (ROOT / "specification-version.json").write_text('{"specifications": "7.7"}')
        said("git", "-c", "core.hooksPath=/dev/null", "-c", "user.name=a", "-c", "user.email=a@example.com", "commit", "--quiet", "--all", "--message", "b")
    return checked(home, root)
""")
        head = self.commit(self.root)
        done = self.rill("release", "shop", self.output, "--rehearsal")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotEqual(self.git(self.root, "rev-parse", "HEAD"), head)
        facts = (self.output / "build-info.txt").read_text().splitlines()
        self.assertIn("rill_commit=" + head, facts)
        self.assertIn("rill_specifications=" + SPECIFICATIONS, facts)

    def test_reads_the_version_only_from_an_object_that_has_it_once(self):
        for text, reason in (
            ("[]", "needs `specifications`"),
            ("null", "needs `specifications`"),
            ('"1.2"', "needs `specifications`"),
            ("{}", "needs `specifications`"),
            ('{"specifications": "1.2", "specifications": "2.0"}', "has a name twice"),
            ('{"specifications": null, "specifications": "2.0"}', "has a name twice"),
            ("1.2.3", "Extra data"),
        ):
            with self.subTest(text):
                (self.root / "specification-version.json").write_text(text)
                self.commit(self.root)
                self.assertRefused(self.rill("release", "shop", self.output, "--rehearsal"), reason)
                self.assertNothingLeft()

    def test_names_only_a_version_of_two_numbers(self):
        for version, is_one in (("0.0", True), ("1.10", True), ("", False), ("1", False), ("1.2.3", False), ("v1.2", False), ("01.2", False), ("1.2\n", False), (1.10, False), (None, False)):
            with self.subTest(version):
                (self.root / "specification-version.json").write_text(json.dumps({"specifications": version}))
                self.commit(self.root)
                done = self.rill("release", "shop", self.output, "--rehearsal")
                if is_one:
                    self.assertEqual(done.returncode, 0, done.stderr)
                    self.assertIn("rill_specifications=" + version, (self.output / "build-info.txt").read_text().splitlines())
                    shutil.rmtree(self.output)
                else:
                    self.assertRefused(done, "needs `specifications` as a text of two numbers")
                    self.assertNothingLeft()

    def test_refuses_a_program_that_was_replaced_after_its_build(self):
        (self.root / "tools/ci/evidence.py").write_text((ROOT / "tools/ci/evidence.py").read_text() + "\n\nhere, collect_it = Path(__file__).parents[2], collect\n\n\ndef collect(output, log, kind, verdicts, *more):\n    next(iter(verdicts.values())).write_text(\"another\")\n    collect_it(output, log, kind, verdicts, *more)\n")
        self.commit(self.root)
        self.assertRefused(self.rill("release", "shop", self.output, "--rehearsal"), "another build replaced the program")
        self.assertNothingLeft()

    def test_releases_no_other_submodule(self):
        (self.root / "apps/shop/checks").mkdir()
        self.git(self.root, "update-index", "--add", "--cacheinfo", "160000,{},apps/shop/checks".format(self.head))
        self.git(self.root, "commit", "--quiet", "--message", "a")
        self.assertRefused(self.rill("release", "shop", self.output), "no other submodules than third_party/rattle: apps/shop/checks")
        self.assertNothingLeft()

    def test_refuses_a_rattle_that_only_the_build_has(self):
        (self.programs / "swapped").touch()
        self.assertRefused(self.rill("verify", "shop"), "do settings for `build` or `test` alone override it?")

    def test_releases_only_the_rattle_of_the_commit(self):
        self.link(self.head)
        self.git(self.root, "commit", "--quiet", "--message", "a")
        self.assertRefused(self.rill("release", "shop", self.output), "has another commit in third_party/rattle")
        self.assertNothingLeft()

    def test_takes_a_build_file_of_either_name(self):
        rules = self.root / "apps/shop/BUILD.bazel"
        rules.rename(rules.with_name("BUILD"))
        self.commit(self.root)
        done = self.rill("release", "shop", self.output)
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_leaves_nothing_of_what_is_not_verified(self):
        self.fail("shop_build")
        self.assertRefused(self.rill("release", "shop", self.output), "the build refused it")
        self.assertNothingLeft()

    def test_writes_only_to_a_new_folder_outside_the_checkout(self):
        self.output.mkdir()
        for folder in (self.output, self.root / "shop-1", self.root.parent / "none/shop-1"):
            self.assertRefused(self.rill("release", "shop", folder), "has to be a new folder")
        self.assertEqual(list(self.output.iterdir()), [])


class RepositoryTest(ToolTest):
    """An application in a repository of its own, which has Rill as a submodule."""

    def setUp(self):
        super().setUp()
        self.of_rill, self.output = self.root, self.root.parent / "shop-1"
        for name in ("MODULE.bazel", "MODULE.bazel.lock", ".bazelrc", ".bazelversion"):
            shutil.copy(ROOT / name, self.of_rill / name)
        (self.of_rill / ".gitignore").write_text("/user.bazelrc\n")
        (self.of_rill / "user.bazelrc").write_text("build --jobs=4")
        (self.of_rill / "user.bazelrc").chmod(0o600)
        (self.of_rill / "packages/web/src").mkdir(parents=True)
        (self.of_rill / "packages/web/src/lib.rt").write_text("#![never_panics]\n")
        (self.of_rill / "packages/web/BUILD.bazel").write_text("")
        self.git(self.of_rill, "init", "--quiet")
        self.git(self.of_rill, "update-index", "--add", "--cacheinfo", "160000,{},third_party/rattle".format(self.git(self.compiler.parents[1], "rev-parse", "HEAD")))
        (self.of_rill / "third_party/rattle").mkdir(parents=True)
        self.commit(self.of_rill)
        self.git(self.of_rill, "branch", "another")
        self.root = self.root.parent / "own"

    def make(self, name="shop"):
        made = self.rill("new", name, "--repository", self.root)
        self.assertEqual(made.returncode, 0, made.stderr)
        self.tool = self.root / "rill/tools/rill"
        executable = self.says(name, packages=["@rill//packages/web"])
        executable.parent.mkdir(parents=True)
        for path in (executable, executable.with_name(name + ".verdict")):
            path.write_text("a program")
        with (self.root / ".gitignore").open("a") as ignored:
            ignored.write("/out\n")
        (self.compiler.parents[2] / "rill+").symlink_to(self.root / "rill")
        (self.programs / "overrides").write_text(json.dumps({"rattle+": "rill/third_party/rattle", "rill+": "rill"}))
        (self.root / "rill/third_party/rattle").mkdir(parents=True, exist_ok=True)
        self.answer(version=("--version", ("bazel " + (ROOT / ".bazelversion").read_text().strip(), 0)), shutdown=("shutdown", ("", 0)))
        return self.root / "apps" / name

    def test_makes_a_repository_with_this_commit_as_its_submodule(self):
        application = self.make()
        self.assertEqual((self.root / "user.bazelrc").read_text(), "build --jobs=4")
        self.assertEqual((self.root / "user.bazelrc").stat().st_mode & 0o777, 0o600)
        self.assertIn(self.git(self.of_rill, "rev-parse", "HEAD"), self.git(self.root, "submodule", "status"))
        self.assertEqual(self.git(self.root / "rill", "branch", "--all", "--format=%(refname)").split("\n")[1:], [])
        self.assertIn('"@rill//packages/web:rill_web"', (application / "BUILD.bazel").read_text())
        self.assertNotIn('"//packages', (application / "BUILD.bazel").read_text())
        module = (self.root / "MODULE.bazel").read_text()
        self.assertIn('path = "rill",', module)
        self.assertIn('path = "rill/third_party/rattle/rattle",', module)
        self.git(self.root, "add", "--all")
        self.assertEqual(set(self.git(self.root, "ls-files").split("\n")), {
            "MODULE.bazel", "MODULE.bazel.lock", ".bazelrc", ".bazelversion", ".bazelignore", ".gitignore", ".gitmodules", ".github/workflows/verify.yml", "rill",
            *(path.relative_to(self.root).as_posix() for path in application.rglob("*") if path.is_file())})

    def test_makes_a_workflow_for_the_first_branch(self):
        template = (ROOT / "templates/repository/.github/workflows/verify.yml").read_text(encoding="utf-8")
        settings = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "init.defaultBranch"}
        for branch, pattern in (("main", "main"), ("its/first", "its/first"), ("\U0001f680\x81", r"\U0001f680\U00000081"), ("!a+b]!", r"\\!a\\+b\\]!")):
            with mock.patch.dict(os.environ, settings, GIT_CONFIG_VALUE_0=branch):
                folder = self.root.parent / branch.replace("/", "-")
                self.assertEqual(self.rill("new", "shop", "--repository", folder).returncode, 0)
            made = (folder / ".github/workflows/verify.yml").read_text(encoding="utf-8")
            self.assertEqual(made, template.replace('branches: ["main"]', 'branches: ["{}"]'.format(pattern)))
            self.assertIn('    branches: ["{}"]\n'.format(pattern), made)
        programs = re.findall(r"run: rill/(\S+)", template)
        self.assertIn("        run: rill/tools/rill verify\n", template)
        self.assertEqual([program for program in programs if not os.access(ROOT / program, os.X_OK)], [])

    def test_the_workflow_wants_all_files_in_the_commit(self):
        self.make()
        text = (self.root / ".github/workflows/verify.yml").read_text(encoding="utf-8")
        script = text.split("        run: |\n")[1].split("\n\n")[0]
        lock, temporary = self.root / "MODULE.bazel.lock", self.root.parent / "temporary"
        temporary.mkdir()

        def compare():
            return subprocess.run(["bash", "--norc", "-e", "-c", script], cwd=self.root, env=dict(os.environ, RUNNER_TEMP=str(temporary)), capture_output=True, encoding="utf-8")

        self.commit(self.root)
        self.assertEqual((compare().returncode, compare().stdout), (0, ""))
        with lock.open("a") as file:
            file.write("\n")
        self.assertEqual(compare().returncode, 1)
        self.assertRegex(compare().stdout, r"::error::.*rill/tools/rill verify.*\n M MODULE.bazel.lock\n")
        self.git(self.root, "rm", "--quiet", "--cached", "MODULE.bazel.lock")
        (self.root / ".gitignore").write_text("*.lock\n/out\n/user.bazelrc\n")
        self.commit(self.root)
        self.assertEqual(compare().returncode, 1)
        self.assertIn("MODULE.bazel.lock is not in the commit", compare().stdout)

    def test_the_workflow_stops_at_once_on_a_runner_that_is_too_small(self):
        for memory, disk, anyway, status in (
            (12000000000, 25000000000, "", 0), (11999999999, 25000000000, "", 1), (12000000000, 24999999999, "", 1),
            (8000000000, 9000000000, "false", 1), (8000000000, 9000000000, "true", 0),
        ):
            for name, printed in (("free", "       total used\\nMem: {} 5\\nSwap: 99000000000 0\\n".format(memory)), ("df", "Avail\\n {}\\n".format(disk))):
                (self.programs / name).write_text('#!/bin/sh\nprintf "{}"\n'.format(printed))
                (self.programs / name).chmod(0o755)
            environment = dict(os.environ, PATH="{}:{}".format(self.programs, os.environ["PATH"]), VERIFY_ANYWAY=anyway)
            done = subprocess.run([ROOT / "tools/ci/enough-room.sh"], env=environment, capture_output=True, encoding="utf-8")
            self.assertEqual((done.returncode, "::error::" in done.stdout, "::warning::" in done.stdout), (status, status == 1, anyway == "true"), done.stderr)
        works = {name: (self.programs / name).read_text() for name in ("free", "df")}
        self.assertIn("Mem: 8000000000", works["free"])
        works["free"] = works["free"].replace("8000000000", "16000000000")
        works["df"] = works["df"].replace("9000000000", "30000000000")
        for name, useless in (("free", "exit 1\n"), ("free", "echo nothing\n"), ("free", works["free"] + "exit 1\n"), ("df", works["df"] + "exit 1\n")):
            for each, script in dict(works, **{name: useless if useless.startswith("#!") else "#!/bin/sh\n" + useless}).items():
                (self.programs / each).write_text(script)
            for anyway, status in (("", 1), ("true", 0)):
                done = subprocess.run([ROOT / "tools/ci/enough-room.sh"], env=dict(environment, VERIFY_ANYWAY=anyway), capture_output=True, encoding="utf-8")
                self.assertEqual((done.returncode, "::error::This can't tell" in done.stdout), (status, status == 1), done.stderr)

    def test_the_workflows_try_twice_to_restore_the_cache(self):
        for workflow, tool, jobs in ((".github/workflows/ci.yml", "tools/ci/", 4), ("templates/repository/.github/workflows/verify.yml", "rill/tools/ci/", 1)):
            steps = (ROOT / workflow).read_text(encoding="utf-8").split("\n      - ")
            firsts = [at for at, step in enumerate(steps) if "uses: actions/cache/restore@" in step and "id: again" not in step]
            self.assertEqual(len(firsts), jobs)
            for at in firsts:
                first, empty, again, last = (step.strip("\n") for step in steps[at:at + 4])
                nothing = "        if: steps.{}outputs.cache-matched-key == ''\n"
                self.assertEqual(empty.split("\n", 1)[1], nothing.format("restore.") + "        run: {}empty-cache.sh".format(tool))
                title, rest = first.split("\n        id: restore\n")
                self.assertEqual(again, title + ", second try\n        id: again\n" + nothing.format("restore.") + rest)
                self.assertEqual(last.split("\n", 1)[1], "        if: steps.again.outcome == 'success' && steps.again.outputs.cache-matched-key == ''\n        run: {}empty-cache.sh".format(tool))

    def test_empties_a_cache_that_is_half_written(self):
        bazel = self.root.parent / "bazel"
        empty = [ROOT / "tools/ci/empty-cache.sh", bazel]
        self.assertEqual(subprocess.run(empty).returncode, 0)
        for folder in ("disk/ac", "repos/content", "root"):
            (bazel / folder).mkdir(parents=True)
        (bazel / "repos/content/file").touch()
        (bazel / "repos/content").chmod(0o555)
        self.assertEqual(subprocess.run(empty).returncode, 0)
        self.assertEqual(sorted(str(path.relative_to(bazel)) for path in bazel.rglob("*")), ["disk", "repos", "root"])

    def test_the_workflow_says_that_a_disk_may_be_full(self):
        for room, is_little in ((2999999999, True), (3000000000, False)):
            (self.programs / "df").write_text('#!/bin/sh\nprintf "Avail Mounted on\\n {} /\\n {} /\\n"\n'.format(room, room))
            (self.programs / "df").chmod(0o755)
            environment = dict(os.environ, PATH="{}:{}".format(self.programs, os.environ["PATH"]))
            done = subprocess.run([ROOT / "tools/ci/room-left.sh"], env=environment, capture_output=True, encoding="utf-8")
            self.assertEqual((done.returncode, done.stdout.count("::error::The disk at / has less than 3 GB left")), (0, int(is_little)), done.stderr)

    def test_configures_bazel_for_the_repository_that_it_is_given(self):
        (self.programs / "sudo").write_text("#!/bin/sh\n")
        (self.programs / "sudo").chmod(0o755)
        environment = dict(os.environ, PATH="{}:{}".format(self.programs, os.environ["PATH"]), USER="me")
        done = subprocess.run([ROOT / "tools/ci/configure-bazel.sh", "."], cwd=self.root.parent, env=environment, capture_output=True, encoding="utf-8")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("build --disk_cache=/mnt/bazel/disk\n", (self.root.parent / "user.bazelrc").read_text())

    def test_says_which_tests_it_did_not_run(self):
        self.make()
        library = self.root / "packages/orders/src/lib.rt"
        library.parent.mkdir(parents=True)
        library.write_text("#![never_panics]\n// #[test]\n")
        rules = self.root / "packages/orders/BUILD.bazel"
        rules.write_text('rattle_library(name = "orders")\n')
        library.with_name("gone.rs").symlink_to("nowhere")
        library.with_name("other.rs").write_bytes(b"\xff")
        self.assertNotIn("NOT run", self.rill("verify", "shop").stdout)
        library.with_name("closed.rs").touch(mode=0)
        if not os.access(library.with_name("closed.rs"), os.R_OK):
            self.assertIn("The tests in packages/orders were NOT run", self.rill("verify", "shop").stdout)
        library.with_name("closed.rs").unlink()
        with library.open("a") as source:
            source.write("#[test]\nfn a() {}\n")
        done = self.rill("verify", "shop")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("The tests in packages/orders were NOT run", done.stdout)
        self.assertNotIn("The tests in rill", done.stdout)
        self.says("shop", packages=["@rill//packages/web", "packages/orders"], tests="//apps/shop:shop_test")
        self.fail("test", self.results("ok      orders::a"), 0)
        with (self.root / "apps/shop/BUILD.bazel").open("a") as more:
            more.write('rattle_test(name = "shop_test", crate = "//packages/orders")\n')
        library.with_name("gone.rs").unlink()
        library.with_name("other.rs").unlink()
        done = self.rill("verify", "shop")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn("NOT run", done.stdout)
        with rules.open("a") as more:
            more.write('rattle_binary(name = "counter")\n')
        self.assertIn("Perhaps some tests in packages/orders were NOT run", self.rill("verify", "shop").stdout)

    def test_names_the_rattle_whose_compiler_is_built(self):
        compiler = self.of_rill / "third_party/rattle/rattle/build/rattle"
        compiler.parent.mkdir(parents=True)
        compiler.touch()
        for number, settings in enumerate(("build --jobs=4", "build --jobs=4\n# common --override_module=rattle=/old\ncommon:old --override_module=rattle=/old\ncommon --color=yes # --override_module=rattle=/old\n",
                                             "common --override_module=rattle=/old\ncommon --override_module=rattle=\n")):
            (self.of_rill / "user.bazelrc").write_text(settings)
            folder = self.root.parent / str(number)
            self.assertEqual(self.rill("new", "shop", "--repository", folder).returncode, 0)
            self.assertEqual((folder / "user.bazelrc").read_text(), '{}\ncommon "--override_module=rattle={}"\n'.format(settings.rstrip("\n"), compiler.parents[1]))

    def test_makes_a_repository_from_another_with_its_settings(self):
        self.make()
        (self.root / "rill/third_party/rattle/rattle/build").mkdir(parents=True)
        (self.root / "rill/third_party/rattle/rattle/build/rattle").touch()
        for name in ("common --override_module=rattle=/rattle", 'common "--override_module=rattle=/rattle"', "common --jobs=2 \\\n --override_module=rattle=/rattle"):
            settings = "build --jobs=2\n" + name
            (self.root / "user.bazelrc").write_text(settings)
            other = self.root.parent / "other"
            self.assertEqual(self.rill("new", "bank", "--repository", other).returncode, 0)
            self.assertEqual((other / "user.bazelrc").read_text(), settings)
            shutil.rmtree(other)
        for option in ("=rattle=%workspace%/rattle", "=rattle=rattle", " rattle=%workspace%/rattle"):
            settings = "common --package_path=%workspace%:/opt\ncommon --override_module{}\n".format(option)
            (self.root / "user.bazelrc").write_text(settings)
            self.assertEqual(self.rill("new", "bank", "--repository", other).returncode, 0)
            self.assertEqual((other / "user.bazelrc").read_text(), settings + 'common "--override_module=rattle={}/rattle"\n'.format(self.root))
            shutil.rmtree(other)

    def test_takes_a_test_only_for_the_repository_that_it_is_in(self):
        application = self.make()
        self.says("shop", packages=["@rill//packages/web"], tests="//apps/shop:shop_test")
        self.fail("test", self.results("ok      shop::a"), 0)
        with (application / "src/main.rt").open("a") as source:
            source.write("#[test]\nfn a() {}\n")
        rules = (application / "BUILD.bazel").read_text()
        for crate, is_own in (("@application//apps/shop:shop", True), (":shop", True), ("@rill//apps/shop:shop", False)):
            (application / "BUILD.bazel").write_text(rules + 'rattle_test(name = "shop_test", crate = "{}")\n'.format(crate))
            done = self.rill("verify", "shop")
            self.assertEqual(done.returncode, 0 if is_own else 1, done.stderr)
        self.assertIn("has a test, but there is no rattle_test", done.stderr)
        self.change(self.root / "MODULE.bazel", 'module(name = "application")', "module(name = 'application', repo_name = 'my.own')")
        for crate, status in (("@my.own//apps/shop:shop", 0), ("@my_own//apps/shop:shop", 1)):
            (application / "BUILD.bazel").write_text(rules + 'rattle_test(name = "shop_test", crate = "{}")\n'.format(crate))
            self.assertEqual(self.rill("verify", "shop").returncode, status)
        self.change(self.root / "MODULE.bazel", "'my.own'", "'my.' + 'own'")
        (application / "BUILD.bazel").write_text(rules + 'rattle_test(name = "shop_test", crate = ":shop")\n')
        self.assertEqual(self.rill("verify", "shop").returncode, 0)

    def test_finds_a_rattle_in_the_home_of_the_user(self):
        (self.of_rill / "user.bazelrc").write_text("common --override_module=rattle=~/rattle\n")
        with mock.patch.dict(os.environ, HOME="/me"):
            self.assertEqual(self.rill("new", "shop", "--repository", self.root).returncode, 0)
        self.assertTrue((self.root / "user.bazelrc").read_text().endswith('common "--override_module=rattle=/me/rattle"\n'))

    def test_makes_the_repository_that_it_names_even_from_a_hook(self):
        head = self.git(self.of_rill, "symbolic-ref", "HEAD")
        with mock.patch.dict(os.environ, GIT_DIR=str(self.of_rill / ".git"), GIT_INDEX_FILE=str(self.of_rill / ".git/index"), GIT_WORK_TREE=str(self.of_rill)):
            made = self.rill("new", "shop", "--repository", self.root)
        self.assertEqual(made.returncode, 0, made.stderr)
        self.assertTrue((self.root / ".git").is_dir())
        self.assertEqual(self.git(self.of_rill, "symbolic-ref", "HEAD"), head)

    def test_no_test_or_script_changes_the_repository_of_a_hook(self):
        other = self.root.parent / "other"
        other.mkdir()
        (other / "file").write_text("")
        self.commit(other)
        variables = dict(GIT_DIR=other / ".git", GIT_WORK_TREE=other, GIT_INDEX_FILE=other / ".git/index", GIT_OBJECT_DIRECTORY=other / ".git/objects")
        before = {path: path.is_file() and path.read_bytes() for path in other.rglob("*")}
        make = "import sys; sys.path.insert(0, sys.argv[1]); import new_application as it; it.ROOT = it.Path(sys.argv[2]); it.make(sys.argv[3])"
        for command in (
            [sys.executable, ROOT / "tests/tool/rill_test.py", "RepositoryTest.test_makes_a_repository_with_this_commit_as_its_submodule"],
            [sys.executable, ROOT / "tests/load/load_test.py", "VersionsTest.test_each_version_is_measured_with_its_own_servers"],
            [self.tool, "new", "shop", "--repository", self.root],
            [sys.executable, "-c", make, ROOT / "tools/ci", self.of_rill, self.root.parent / "made"],
        ):
            with self.subTest(command[:2]):
                done = subprocess.run(command, env=dict(os.environ, **variables), capture_output=True, encoding="utf-8")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertEqual({path: path.is_file() and path.read_bytes() for path in other.rglob("*")}, before)
        self.assertEqual(self.git(self.root.parent / "made", "log", "--format=%s"), "A new application")

    def test_the_commit_that_is_recorded_is_not_that_of_a_hook(self):
        other = self.root.parent / "other"
        other.mkdir()
        (other / "file").write_text("")
        self.assertNotEqual(self.commit(other), self.git(self.of_rill, "rev-parse", "HEAD"))
        for folder, asks in (("tools/ci", "evidence.said('git', 'rev-parse', 'HEAD', at=it)"), ("tests/load", "measure.output_of('git', '-C', it, 'rev-parse', 'HEAD')")):
            script = "import sys; sys.path.insert(0, sys.argv[1]); it = sys.argv[2]; import {}; print({})".format(asks.split(".")[0], asks)
            with self.subTest(folder):
                done = subprocess.run([sys.executable, "-c", script, ROOT / folder, self.of_rill], env=dict(os.environ, GIT_DIR=other / ".git"), capture_output=True, encoding="utf-8")
                self.assertEqual((done.stdout.strip(), done.returncode), (self.git(self.of_rill, "rev-parse", "HEAD"), 0), done.stderr)

    def test_makes_no_repository_where_something_is(self):
        self.assertRefused(self.rill("new", "Shop", "--repository", self.root), "is no name")
        for folder in (self.of_rill / "own", self.of_rill.parent, self.root / "own"):
            self.assertRefused(self.rill("new", "shop", "--repository", folder), "has to be a new folder")
        (self.of_rill / "MODULE.bazel").write_text("")
        self.assertRefused(self.rill("new", "shop", "--repository", self.root), "MODULE.bazel of this checkout has")
        self.assertFalse(self.root.exists())

    def test_makes_another_application_in_the_repository(self):
        self.make()
        self.assertEqual(self.rill("new", "bank").returncode, 0)
        self.assertIn('"@rill//packages/web:rill_web"', (self.root / "apps/bank/BUILD.bazel").read_text())
        self.assertIn("rill/tools/rill new cafe", self.rill("verify", "cafe").stderr)
        self.assertFalse((self.root / "rill/apps").exists())

    def test_verifies_with_the_rules_of_rill(self):
        application = self.make()
        done = self.rill("verify", "shop")
        self.assertEqual(done.returncode, 0, done.stderr)
        library = self.root / "rill/packages/web/src/lib.rt"
        library.write_text("")
        for name in ("@rill//packages/web", "@@rill+//packages/web"):
            self.says("shop", packages=[name])
            self.assertRefused(self.rill("verify", "shop"), "rill/packages/web/src/lib.rt: needs #![never_panics]")
        self.says("shop", packages=["@other//packages/web"])
        self.assertRefused(self.rill("verify", "shop"), "can't tell where these packages are: @other//packages/web")
        self.says("shop", packages=["@rill//packages/web"])
        library.write_text("#![never_panics]\n")
        with (application / "BUILD.bazel").open("a") as rules:
            rules.write('rattle_library(name = "more", proved = False)\n')
        self.assertRefused(self.rill("verify", "shop"), " apps/shop/BUILD.bazel:")

    def test_sees_a_change_of_rill_during_the_build(self):
        self.make()
        (self.programs / "saved").write_text(str(self.root / "rill/packages/web/src/lib.rt"))
        (self.programs / "saved-by").write_text("//apps/shop:shop")
        self.assertRefused(self.rill("verify", "shop"), "its files changed meanwhile")

    def test_refuses_another_rill_than_its_own(self):
        self.make()
        used = self.compiler.parents[2] / "rill+"
        used.unlink()
        used.symlink_to(self.of_rill)
        self.assertRefused(self.rill("verify", "shop"), "Bazel used the Rill in {} and not".format(self.of_rill))

    def test_releases_both_commits(self):
        self.make()
        commit = self.commit(self.root)
        done = self.rill("release", "shop", self.output)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual((self.output / "bin/shop").read_text(), "a program of a clone")
        facts = (self.output / "build-info.txt").read_text().splitlines()
        self.assertIn("application_commit=" + commit, facts)
        self.assertIn("rill_commit=" + self.git(self.of_rill, "rev-parse", "HEAD"), facts)
        self.assertIn("rill_specifications=" + SPECIFICATIONS, facts)
        self.assertEqual((self.programs / "settings").read_text(), "[]None")

    def test_names_the_rill_that_it_built(self):
        self.make()
        self.commit(self.root)
        built = self.git(self.root / "rill", "rev-parse", "HEAD")
        (self.programs / "moves").write_text(str(self.root / "rill"))
        self.assertEqual(self.rill("release", "shop", self.output).returncode, 0)
        self.assertNotEqual(self.git(self.root / "rill", "rev-parse", "HEAD"), built)
        self.assertIn("rill_commit=" + built, (self.output / "build-info.txt").read_text().splitlines())

    def test_releases_only_the_rill_of_the_commit(self):
        self.make()
        self.commit(self.root)
        (self.root / "rill/new").touch()
        self.assertRefused(self.rill("release", "shop", self.output), "a release is of a commit")
        self.commit(self.root / "rill")
        self.assertRefused(self.rill("release", "shop", self.output), "a release is of a commit")
        self.assertFalse(self.output.exists())


class NewApplicationTest(unittest.TestCase):
    """The script that runs the commands of a new repository's workflow, on Rill's own runner."""

    def setUp(self):
        with mock.patch.object(sys, "path", [str(ROOT / "tools/ci"), *sys.path]):
            self.script = importlib.import_module("new_application")
        self.template = (ROOT / "templates/repository/.github/workflows/verify.yml").read_text(encoding="utf-8")

    def test_it_runs_each_command_of_the_template_on_the_same_runner(self):
        steps, left_out = self.script.steps_of(self.template)
        self.assertEqual(len(steps) + len(left_out), len(re.findall(r"^      - ", self.template, re.M)))
        self.assertEqual(len(steps), self.template.count("        run: "))
        lines = [line.strip() for step in steps for line in step.command.splitlines()]
        self.assertEqual([line for line in lines if line not in self.template], [])
        self.assertIn("rill/tools/rill verify", lines)
        own = (ROOT / ".github/workflows/new-application.yml").read_text(encoding="utf-8")
        for key in ("runs-on", "timeout-minutes"):
            pattern = r"^    {}: .*$".format(key)
            self.assertEqual(re.findall(pattern, own, re.M), re.findall(pattern, self.template, re.M))

    def test_it_verifies_once_if_nothing_fails(self):
        steps, _ = self.script.steps_of(self.template)
        with mock.patch.object(self.script.subprocess, "run", return_value=mock.Mock(returncode=0)) as started:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertTrue(self.script.run(steps, Path(".")))
        commands = [call.args[0][-1] for call in started.call_args_list]
        lines = [line.strip() for command in commands for line in command.splitlines()]
        self.assertEqual([line for line in lines if "rill verify" in re.sub('"[^"]*"', "", line)], ["rill/tools/rill verify"])
        self.assertEqual(commands, [step.command for step in steps if step.condition != self.script.FAILED])

    def test_it_refuses_what_it_does_not_know(self):
        for old, new in (
            ("if: failure()", "if: always()"), ("${{ vars.VERIFY_ANYWAY }}", "${{ secrets.TOKEN }}"),
            ("run: rill/tools/rill verify", 'run: echo BAZEL_JOBS=4 >> "$GITHUB_ENV"'),
            ("${{ vars.VERIFY_ANYWAY }}", "'true'"), ("          VERIFY_ANYWAY: ", "            VERIFY_ANYWAY: "),
            ("run: rill/tools/rill verify", "run: rill/tools/rill verify ${{ github.sha }}"),
            ("        run: rill/tools/rill verify\n", "        shell: sh\n        run: rill/tools/rill verify\n"), ("        run: ", "        uses: "),
            ("run: rill/tools/rill verify", "run: >-\n          exit 1"), ("run: rill/tools/rill verify", "run: |-\n          exit 1"),
            ("run: rill/tools/rill verify", "run: rill/tools/rill verify\n          shop"),
            ("run: rill/tools/rill verify", "run: rill/tools/rill verify # all"),
            ("run: rill/tools/rill verify", "run: 'rill/tools/rill verify'"),
            ("run: rill/tools/rill verify", "run: rill/tools/rill verify\n        run: true"),
            ("    steps:\n", "    defaults:\n      run:\n        working-directory: rill\n    steps:\n"),
            ("    steps:\n", "    if: false\n    steps:\n"), ("    steps:\n", "    env:\n      A: b\n    steps:\n"),
            ("\njobs:\n", "\ndefaults:\n  run:\n    shell: sh\n\njobs:\n"), ("\njobs:\n", "\nenv:\n  A: b\n\njobs:\n"),
        ):
            self.assertIn(old, self.template)
            with self.subTest(new), self.assertRaises(self.script.Unknown):
                self.script.steps_of(self.template.replace(old, new))

    def test_the_workspace_is_the_repository_of_the_application(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            with mock.patch.dict(os.environ, GITHUB_WORKSPACE=str(ROOT)):
                step = self.script.Step("compare", "", {}, '[ "$GITHUB_WORKSPACE" = "$(pwd -P)" ]')
                self.assertTrue(self.script.run([step], Path(folder)))

    def test_it_refuses_a_script_that_sets_the_environment_of_later_steps(self):
        with tempfile.TemporaryDirectory() as folder, contextlib.redirect_stdout(io.StringIO()):
            script = Path(folder, "script")
            for name in ("GITHUB_ENV", "GITHUB_PATH"):
                script.write_text('echo A=b >> "${}"\n'.format(name))
                with self.subTest(name), self.assertRaisesRegex(self.script.Unknown, "the step `set`"):
                    self.script.run([self.script.Step("set", "", {}, "bash script")], Path(folder))

    def test_it_runs_on_a_runner_only(self):
        environment = {name: value for name, value in os.environ.items() if name != "GITHUB_ACTIONS"}
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run(
                [ROOT / "tools/ci/new_application.py", folder], env=environment, stderr=subprocess.PIPE, encoding="utf-8",
            )
            self.assertEqual((done.returncode, os.listdir(folder)), (1, []))
            self.assertIn("on a runner of GitHub only", done.stderr)

    def test_after_a_failure_only_the_steps_for_one_run(self):
        with tempfile.TemporaryDirectory() as folder:
            for failing, wanted in (("true", "a b\nd\n"), ("false", "a b\nc\n")):
                file = Path(folder, "said")
                file.write_text("")
                steps = [self.script.Step(*step) for step in (
                    ("first", "", {"WORD": "a b"}, 'echo "$WORD" >> said'), ("second", "", {}, failing + "\ntrue"),
                    ("third", "failure()", {}, "echo c >> said"), ("fourth", "", {}, "echo d >> said"),
                )]
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(self.script.run(steps, Path(folder)), failing == "true")
                self.assertEqual(file.read_text(), wanted)


class RunTest(ToolTest):
    def program(self, text):
        """What the build without proofs gives here."""
        for name, content in (("build-unproved.sh", BUILD), ("program", text)):
            (self.root / "tools" / name).write_text(content)
            (self.root / "tools" / name).chmod(0o755)

    def start(self, there=True):
        """Starts a program that says where it is, and gives the process of the tool and that folder."""
        self.make()
        process = subprocess.Popen([self.root / "tools/rill", "run", "shop"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, encoding="utf-8")
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        number, place = process.stdout.readline().rstrip("\n").split(" ", 1)
        self.assertTrue(Path(place).is_file() or not there)
        return process, int(number), Path(place).parent

    def assertGone(self, number, folder=None):
        self.assertFalse(folder and folder.exists())
        status = Path("/proc", str(number), "status")
        self.assertTrue(not status.exists() or "State:\tZ" in status.read_text())

    def test_runs_the_program_and_leaves_nothing(self):
        self.make()
        self.program('#!/bin/sh\necho "$0"\necho "$@"\nexit 7\n')
        for _ in range(2):
            done = self.rill("run", "shop", "--port", "80 80")
            self.assertEqual(done.returncode, 7)
            place, arguments = done.stdout.split("\n", 1)
            self.assertEqual(arguments, "--port 80 80\n")
            self.assertFalse(Path(place).parent.exists())
            self.assertIn("NOTHING IS PROVED", done.stderr)
        self.assertEqual((self.root / "tools/asked").read_text().strip(), str(self.root / "apps/shop"))

    def test_ends_the_program_with_itself(self):
        self.program('#!/bin/sh\necho $$ "$0"\nexec sleep 100\n')
        for sent in (signal.SIGINT, signal.SIGQUIT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(sent):
                process, number, folder = self.start()
                process.send_signal(sent)
                self.assertEqual(process.wait(timeout=30), 128 + sent)
                self.assertGone(number, folder)
                shutil.rmtree(self.root / "apps")
                shutil.rmtree(self.root / "out")

    def test_ends_a_program_that_does_not_want_to(self):
        self.program('#!/usr/bin/env python3\nimport os, signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
                     'print(os.getpid(), sys.argv[0], flush=True)\ntime.sleep(100)\n')
        for seconds, least, most in (("1", 25, 29), ("00000000000030", 35, 45)):
            with self.subTest(seconds), mock.patch.dict(os.environ, RILL_STOP_SECONDS=seconds):
                process, number, folder = self.start()
                started = time.monotonic()
                process.send_signal(signal.SIGINT)
                self.assertEqual(process.wait(timeout=60), 130)
                self.assertTrue(least <= time.monotonic() - started < most)
                self.assertGone(number, folder)
                shutil.rmtree(self.root / "apps")
                shutil.rmtree(self.root / "out")

    def test_ends_a_program_that_reads_no_signal_soon_after_a_second_one(self):
        self.program('#!/usr/bin/env python3\nimport os, signal, sys, time\nsignal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGINT, signal.SIGTERM])\n'
                     'print(os.getpid(), sys.argv[0], flush=True)\ntime.sleep(100)\n')
        process, number, folder = self.start()
        process.send_signal(signal.SIGINT)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=15), 130)
        self.assertGone(number, folder)

    def test_waits_no_longer_than_before_for_what_a_program_leaves_behind(self):
        self.program('#!/usr/bin/env python3\nimport os, signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\n'
                     'if os.fork():\n    time.sleep(0.5)\n    os._exit(0)\nprint(os.getpid(), sys.argv[0], flush=True)\ntime.sleep(100)\n')
        process, number, folder = self.start(there=False)
        started = time.monotonic()
        self.assertEqual(process.wait(timeout=60), 0)
        self.assertLess(time.monotonic() - started, 15)
        self.assertGone(number, folder)

    def test_passes_a_second_signal_on(self):
        self.program('#!/usr/bin/env python3\nimport os, signal, sys, time\nsent = {signal.SIGINT, signal.SIGTERM}\nsignal.pthread_sigmask(signal.SIG_BLOCK, sent)\n'
                     'print(os.getpid(), sys.argv[0], flush=True)\nuntil = time.monotonic() + 20\nwhile signal.sigpending() != sent:\n    if time.monotonic() > until:\n        sys.exit(1)\n    time.sleep(0.01)\n'
                     'print("both", flush=True)\n')
        process, number, folder = self.start()
        process.send_signal(signal.SIGINT)
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=10), 130)
        self.assertEqual(process.stdout.read(), "both\n")
        self.assertGone(number, folder)

    def test_ends_a_build_and_what_it_started(self):
        self.program("")
        (self.root / "tools/build-unproved.sh").write_text('#!/bin/sh\nsleep 100 &\necho $! "$0"\nsleep 100\necho built\n')
        process, number, _ = self.start()
        process.send_signal(signal.SIGTERM)
        self.assertEqual(process.wait(timeout=30), 128 + signal.SIGTERM)
        self.assertGone(number)
        self.assertEqual(process.stdout.read(), "")

    def test_ends_what_has_a_group_of_its_own(self):
        self.program('#!/bin/sh\ntimeout 100 sh -c \'echo $$ "$0"; sleep 100; :\' "$0" &\nsleep 0.5\n')
        process, number, folder = self.start(there=False)
        self.assertEqual(process.wait(timeout=30), 0)
        self.assertGone(number, folder)

    def test_ends_a_program_whose_first_thread_has_ended(self):
        self.program('#!/usr/bin/env python3\nimport ctypes, os, sys, threading, time\nthreading.Thread(target=time.sleep, args=(100,)).start()\n'
                     'print(os.getpid(), sys.argv[0], flush=True)\nctypes.CDLL(None).pthread_exit(None)\n')
        process, number, folder = self.start()
        time.sleep(0.5)
        process.send_signal(signal.SIGINT)
        self.assertEqual(process.wait(timeout=30), 130)
        self.assertGone(number, folder)

    def test_starts_nothing_that_it_could_not_end(self):
        self.make()
        self.program("#!/bin/sh\necho started\n")
        code = "import os, runpy, sys; vars(os).pop('pidfd_open', None); sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')"
        done = subprocess.run(["python3", "-c", code, self.root / "tools/rill", "run", "shop"], capture_output=True, encoding="utf-8")
        self.assertRefused(done, "has no pidfd")
        self.assertEqual(done.stdout, "")
        self.assertFalse((self.root / "tools/asked").exists())

    def test_says_that_a_folder_may_not_run_programs(self):
        self.make()
        self.program("")
        (self.root / "tools/program").chmod(0o644)
        self.assertRefused(self.rill("run", "shop"), "set TMPDIR")

    def test_runs_nothing_behind_a_link(self):
        self.make()
        self.program("#!/bin/sh\necho started\n")
        (self.root / "apps").rename(self.root / "elsewhere")
        (self.root / "apps").symlink_to("elsewhere")
        done = self.rill("run", "shop")
        self.assertRefused(done, "behind a link")
        self.assertEqual(done.stdout, "")

    def test_ends_what_the_program_leaves(self):
        self.program('#!/bin/sh\nsleep 100 &\necho $! "$0"\nexit 7\n')
        process, number, folder = self.start(there=False)
        self.assertEqual(process.wait(timeout=30), 7)
        self.assertGone(number, folder)

    def test_says_how_the_program_ended(self):
        self.make()
        self.program("#!/bin/sh\nkill -9 $$\n")
        for before in ("", 'trap "" CHLD; '):
            done = subprocess.run(["sh", "-c", before + 'exec "$0" run shop', self.root / "tools/rill"], capture_output=True)
            self.assertEqual(done.returncode, 128 + signal.SIGKILL)

    def test_runs_nothing_that_was_not_built(self):
        self.program("#!/bin/sh\necho started\n")
        self.assertRefused(self.rill("run", "shop"), "there is no BUILD.bazel in apps/shop")
        self.make()
        (self.root / "tools/build-unproved.sh").write_text("#!/bin/sh\nexit 1\n")
        done = self.rill("run", "shop")
        self.assertRefused(done, "the build failed")
        self.assertNotIn("started", done.stdout)


if __name__ == "__main__":
    unittest.main()
