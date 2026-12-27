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
answer = json.loads((here / "answers").read_text()).get(sys.argv[1], {})
print(answer.get("says", ""))
sys.exit(answer.get("status", 0))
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
        self.answer(query={"says": "apps/shop"}, info={"says": str(self.root / "out")}, test={"status": 4})

    def answer(self, **answers):
        self.answers = {**getattr(self, "answers", {}), **answers}
        (self.programs / "answers").write_text(json.dumps(self.answers))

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
        verdict = self.root / "out/apps" / name / (name + ".verdict")
        verdict.parent.mkdir(parents=True)
        verdict.write_text("a program")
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
        self.assertEqual([call.split()[0] for call in self.calls()], ["query", "build", "test", "info"])
        self.assertIn("build --run_validations --output_groups=default //apps/shop/...", self.calls())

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

    def test_looks_at_what_the_application_is_built_from(self):
        self.make()
        library = self.root / "mine/BUILD.bazel"
        library.parent.mkdir()
        library.write_text('rattle_library(name = "mine", proved = False)')
        self.assertEqual(self.rill("verify", "shop").returncode, 0)
        self.answer(query={"says": "apps/shop\nmine"})
        self.assertRefused(self.rill("verify", "shop"), "mine/BUILD.bazel:1: skips proofs")

    def test_takes_the_verdict_of_bazel(self):
        self.make()
        for command, reason in (("query", "`bazel query"), ("build", "the build refused it"), ("test", "a test failed"), ("info", "`bazel info")):
            before = self.answers[command] if command in self.answers else {}
            self.answer(**{command: {**before, "status": 1}})
            self.assertRefused(self.rill("verify", "shop"), reason)
            self.answer(**{command: before})
        self.answer(test={"status": 0})
        self.assertEqual(self.rill("verify", "shop").returncode, 0)

    def test_wants_a_verified_executable_without_axioms(self):
        self.make()
        verdict = self.root / "out/apps/shop/shop.verdict"
        axioms = verdict.with_name("shop.verdict.axioms")
        axioms.write_text("Prim.Axiom.lem")
        self.assertRefused(self.rill("verify", "shop"), "assume the axioms")
        axioms.unlink()
        for spoil in (lambda: verdict.write_text(""), verdict.unlink):
            spoil()
            self.assertRefused(self.rill("verify", "shop"), "no verified executable")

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
