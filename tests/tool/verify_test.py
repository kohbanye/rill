#!/usr/bin/env python3
"""Makes an application with `tools/rill`, runs it, verifies it with Bazel, and breaks it. It works in apps/ of this checkout.

@req REQ-DX-003, REQ-DX-002, REQ-DX-005
"""

import os
import random
import shutil
import signal
import socket
import string
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = "trial" + "".join(random.choice(string.ascii_lowercase) for _ in range(12))
APPLICATION = ROOT / "apps" / NAME
PATIENCE = 60
TIME_TO_BUILD = 1800
# With these a plain `bazel build` succeeds and leaves what an earlier one has built.
FORGOTTEN = "build --build_tests_only --build_tag_filters=none --nobuild --norun_validations --output_groups=code\n"


def rill(*arguments, path=os.environ["PATH"]):
    return subprocess.run([ROOT / "tools/rill", *arguments], env=dict(os.environ, PATH=path), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")


class VerifyTest(unittest.TestCase):
    def path_with_settings(self, settings):
        """A PATH where `bazel` has these settings, as if they were in user.bazelrc."""
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        Path(folder.name, "bazelrc").write_text(settings)
        program = Path(folder.name, "bazel")
        program.write_text('#!/bin/sh\nexec "{}" --bazelrc="{}/bazelrc" "$@"\n'.format(shutil.which("bazel"), folder.name))
        program.chmod(0o755)
        return "{}:{}".format(folder.name, os.environ["PATH"])

    def clean_up(self):
        shutil.rmtree(APPLICATION)
        if not any(APPLICATION.parent.iterdir()):
            APPLICATION.parent.rmdir()

    def answer(self, process, port):
        order = urllib.request.Request("http://127.0.0.1:{}/prices".format(port), b'{"price": 3, "quantity": 4}', {"Content-Type": "application/json"})
        direct = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        until = time.monotonic() + TIME_TO_BUILD
        while True:
            try:
                with direct.open(order, timeout=PATIENCE) as response:
                    return response.read()
            except urllib.error.HTTPError:
                raise
            except urllib.error.URLError:
                self.assertIsNone(process.poll())
                self.assertLess(time.monotonic(), until)
                time.sleep(0.1)

    def test_runs_a_new_application_until_it_is_told_to_end(self):
        self.make()
        with socket.create_server(("127.0.0.1", 0)) as free:
            port = free.getsockname()[1]
        source = APPLICATION / "src/main.rt"
        text = source.read_text(encoding="utf-8")
        self.assertEqual(text.count("PORT: u16 = 8080;"), 1)
        source.write_text(text.replace("PORT: u16 = 8080;", "PORT: u16 = {};".format(port)), encoding="utf-8")
        said = []
        process = subprocess.Popen([ROOT / "tools/rill", "run", NAME], stderr=subprocess.PIPE, encoding="utf-8")
        self.addCleanup(process.stderr.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.terminate)
        reader = threading.Thread(target=lambda: said.extend(process.stderr), daemon=True)
        reader.start()
        self.assertEqual(self.answer(process, port), b'{"total":12}')
        process.send_signal(signal.SIGINT)
        self.assertEqual(process.wait(timeout=PATIENCE), 130)
        with self.assertRaises(ConnectionRefusedError):
            socket.create_connection(("127.0.0.1", port), PATIENCE)
        reader.join(PATIENCE)
        self.assertIn("NOTHING IS PROVED", "".join(said))

    def make(self):
        made = rill("new", NAME)
        self.assertEqual(made.returncode, 0, made.stdout)
        self.addCleanup(self.clean_up)

    def test_a_new_application_verifies_until_its_code_breaks_the_rule(self):
        self.make()
        ignored = subprocess.run(["git", "check-ignore", "--quiet", APPLICATION / "BUILD.bazel"], cwd=ROOT)
        self.assertEqual(ignored.returncode, 1)
        verified = rill("verify", NAME)
        self.assertEqual(verified.returncode, 0, verified.stdout)
        self.assertIn(NAME + " is verified", verified.stdout)

        below = APPLICATION / "checks"
        (below / "src").mkdir(parents=True)
        (below / "BUILD.bazel").write_text('load("@rattle//bazel:rules.bzl", "rattle_library")\n\nrattle_library(name = "checks")\n')
        (below / "src/lib.rt").write_text("#![never_panics]\n")
        hidden = rill("verify", NAME, path=self.path_with_settings("build --deleted_packages=apps/{}/checks\n".format(NAME)))
        self.assertEqual(hidden.returncode, 1, hidden.stdout)
        self.assertIn("the build refused it", hidden.stdout)
        shutil.rmtree(below)

        source = APPLICATION / "src/main.rt"
        with (APPLICATION / "BUILD.bazel").open("a") as rules:
            rules.write('\nload("@rattle//bazel:rules.bzl", "rattle_test")\n\nrattle_test(name = "{0}_test", crate = ":{0}")\n'.format(NAME))
        with source.open("a") as code:
            code.write("\n#[test]\nfn runs() {}\n")
        tested = rill("verify", NAME)
        self.assertEqual(tested.returncode, 0, tested.stdout)
        forgotten = APPLICATION / "src/forgotten.rt"
        forgotten.write_text("#[test]\nfn is_in_no_module() {}\n")
        untested = rill("verify", NAME)
        self.assertEqual(untested.returncode, 1, untested.stdout)
        self.assertIn("src/forgotten.rt: is_in_no_module", untested.stdout)
        forgotten.unlink()

        text = source.read_text(encoding="utf-8")
        self.assertEqual(text.count("total > MOST_TOTAL"), 1)
        source.write_text(text.replace("total > MOST_TOTAL", "total >= MOST_TOTAL"), encoding="utf-8")
        path = self.path_with_settings(FORGOTTEN)
        plain = subprocess.run(["bazel", "build", "//apps/{0}:{0}".format(NAME)], cwd=ROOT, env=dict(os.environ, PATH=path))
        self.assertEqual(plain.returncode, 0)
        broken = rill("verify", NAME, path=path)
        self.assertEqual(broken.returncode, 1, broken.stdout)
        self.assertIn("`quote` has goals", broken.stdout)
        self.assertIn(NAME + " is NOT verified: the build refused it", broken.stdout)

    def test_a_new_repository_has_the_lock_that_bazel_would_make(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        repository, bazel = Path(folder.name, "own"), ["bazel", "--output_base={}/base".format(folder.name)]
        made = rill("new", NAME, "--repository", repository)
        self.assertEqual(made.returncode, 0, made.stdout)
        self.addCleanup(subprocess.run, [*bazel, "shutdown"], cwd=repository)
        lock = repository / "MODULE.bazel.lock"
        written = lock.read_text(encoding="utf-8")
        for is_there in (True, False):
            if not is_there:
                lock.unlink()
            subprocess.run([*bazel, "build", "--nobuild", "//apps/{}/...".format(NAME)], cwd=repository, check=True)
            self.assertEqual(lock.read_text(encoding="utf-8"), written)


if __name__ == "__main__":
    unittest.main()
