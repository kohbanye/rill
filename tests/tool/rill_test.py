#!/usr/bin/env python3
"""Tests what `tools/rill` does with files and with the answers of Bazel, for which a small script stands in here.

@req REQ-DX-003
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BAZEL = """#!/usr/bin/env python3
import json, sys
from pathlib import Path
here = Path(__file__).parent
with open(here / "calls", "a") as calls:
    calls.write(" ".join(sys.argv[1:]) + "\\n")
for part, says, status in json.loads((here / "answers").read_text()):
    if part in " ".join(sys.argv[1:]):
        print(says)
        sys.exit(status)
sys.exit("nothing to say to " + " ".join(sys.argv[1:]))
"""


class ToolTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name, "rill")
        self.programs = Path(folder.name, "programs")
        self.programs.mkdir()
        for path in ("tools/rill", "tools/ci/policy.py", "tools/ci/policy.json"):
            (self.root / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / path, self.root / path)
        shutil.copytree(ROOT / "templates/service", self.root / "templates/service")
        (self.programs / "bazel").write_text(BAZEL)
        (self.programs / "bazel").chmod(0o755)
        self.answers = {}

    def answer(self, **changes):
        """What Bazel says of the application `shop`, or of the one made last."""
        self.answers.update(changes)
        (self.programs / "answers").write_text(json.dumps([[part, *answer] for part, answer in self.answers.values()]))

    def says(self, name, packages="", tests=""):
        out = "out/apps/{0}/{0}".format(name)
        self.answer(**{
            name + "_programs": ('kind("^_binary rule$", //apps/{}/...)'.format(name), ("//apps/{0}:{0}".format(name), 0)),
            name + "_packages": ("deps(//apps/{}/...)".format(name), ("apps/{}\n{}".format(name, packages), 0)),
            name + "_tests": ("tests(//apps/{}/...)".format(name), (tests, 0)),
            name + "_outputs": ("cquery --output=files //apps/{0}:{0}".format(name), (out, 0)),
            "root": ("info execution_root", (str(self.root), 0)),
            "build": ("build --build", ("", 0)),
            "test": ("test --build", ("", 0)),
        })
        return self.root / out

    def fail(self, key, says=None, status=1):
        part, (before, _) = self.answers[key]
        self.answer(**{key: (part, (before if says is None else says, status))})

    def calls(self):
        file = self.programs / "calls"
        return file.read_text().splitlines() if file.exists() else []

    def rill(self, *arguments, path=None):
        environment = dict(os.environ, PATH=path or "{}:{}".format(self.programs, os.environ["PATH"]))
        environment.pop("GITHUB_ACTIONS", None)
        return subprocess.run([self.root / "tools/rill", *arguments], cwd="/", env=environment, capture_output=True, encoding="utf-8")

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
        self.assertEqual(build, ["build", "--build", "--run_validations", "--output_groups=default", "//apps/shop:shop", "//apps/shop/..."])
        self.assertFalse([call for call in self.calls() if call.startswith("test")])

    def test_runs_each_test_whatever_the_settings_of_bazel_leave_out(self):
        self.make()
        self.says("shop", tests="//apps/shop:shop_test\n//apps/shop/more:more_test")
        self.assertEqual(self.rill("verify", "shop").returncode, 0)
        [test] = [call for call in self.calls() if call.startswith("test")]
        self.assertIn("--test_tag_filters= ", test)
        self.assertTrue(test.endswith(" //apps/shop:shop_test //apps/shop/more:more_test"))
        for status in (1, 3, 4):
            self.fail("test", status=status)
            self.assertRefused(self.rill("verify", "shop"), "a test failed")

    def test_refuses_what_a_build_would_not_show(self):
        for file, old, new, reason in (
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    proved = False,', "skips proofs"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    unproved = ["quote"],', "skips proofs"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    axioms = ["Prim.Axiom.lem"],', "axiom Prim.Axiom.lem"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    tags = ["manual"],', "has tags"),
            ("BUILD.bazel", '    name = "shop",', '    name = "shop",\n    rust_deps = [],', "links foreign code"),
            ("BUILD.bazel", "rattle_binary(", "genrule(", "can be checked"),
            ("src/main.rt", "fn main()", "#[unconfined]\nfn main()", "unconfined"),
            ("src/main.rt", "    always io", "    requires io", "`always` clause"),
            ("src/main.rt", "fn main()", "fn main() -> always { 7 }\nfn other()", "`always` clause"),
            ("src/main.rt", "fn main()", 'extern "C" { fn exit(); }\nfn main()', "foreign code"),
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
        application.rename(self.root / "shop")
        application.symlink_to(self.root / "shop")
        self.assertRefused(self.rill("verify", "shop"), "there is no apps/shop/BUILD.bazel")

    def test_looks_at_what_the_application_is_built_from_and_at_nothing_else(self):
        self.make()
        for path, text, reason in (
            ("mine/BUILD.bazel", 'rattle_library(name = "mine", proved = False)', "mine/BUILD.bazel:1: skips proofs"),
            ("packages/low/src/lib.rt", "pub fn a() ensures { ⊤ } {}", "packages/low/src/lib.rt: needs #![never_panics]"),
            ("packages/low/src/a.rt", "pub fn a() {}", "no clause says what the public function a does"),
        ):
            with self.subTest(path):
                file, package = self.root / path, "/".join(path.split("/")[: 1 if path.startswith("mine") else 2])
                file.parent.mkdir(parents=True, exist_ok=True)
                (self.root / package / "BUILD.bazel").write_text("")
                file.write_text(text, encoding="utf-8")
                self.says("shop")
                self.assertEqual(self.rill("verify", "shop").returncode, 0)
                self.says("shop", packages=package)
                self.assertRefused(self.rill("verify", "shop"), reason)
                file.unlink()
                (self.root / package / "BUILD.bazel").write_text("")
                below = self.root / package / "tests/below/BUILD.bazel"
                below.parent.mkdir(parents=True, exist_ok=True)
                below.write_text('rattle_library(name = "below", proved = False)')
                self.assertEqual(self.rill("verify", "shop").returncode, 0)

    def test_takes_the_verdict_of_bazel(self):
        self.make()
        for key, reason in (("shop_programs", "`bazel query"), ("shop_packages", "`bazel query"), ("shop_tests", "`bazel query"),
                            ("build", "the build refused it"), ("shop_outputs", "`bazel cquery"), ("root", "`bazel info")):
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
            ("shop_outputs", "out/apps/shop/shop\nout/apps/shop/shop.verdict.axioms", "shop.verdict.axioms and not"),
            ("shop_outputs", "", "nothing and not"),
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
        self.assertRefused(self.rill("verify", "shop"), "there is no apps/shop/BUILD.bazel")
        self.make()
        python = Path(shutil.which("python3")).resolve()
        only_python = self.programs.parent / "only"
        only_python.mkdir()
        (only_python / "python3").symlink_to(python)
        self.assertRefused(self.rill("verify", "shop", path=str(only_python)), "there is no `bazel`")


if __name__ == "__main__":
    unittest.main()
