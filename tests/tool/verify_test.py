#!/usr/bin/env python3
"""Makes an application with `tools/rill`, verifies it with Bazel, and breaks it. It works in apps/ of this checkout.

@req REQ-DX-003, REQ-DX-002
"""

import random
import shutil
import string
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NAME = "trial" + "".join(random.choice(string.ascii_lowercase) for _ in range(12))
APPLICATION = ROOT / "apps" / NAME


def rill(*arguments):
    return subprocess.run([ROOT / "tools/rill", *arguments], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8")


class VerifyTest(unittest.TestCase):
    def clean_up(self):
        shutil.rmtree(APPLICATION)
        if not any(APPLICATION.parent.iterdir()):
            APPLICATION.parent.rmdir()

    def test_a_new_application_verifies_until_its_code_breaks_the_rule(self):
        made = rill("new", NAME)
        self.assertEqual(made.returncode, 0, made.stdout)
        self.addCleanup(self.clean_up)
        ignored = subprocess.run(["git", "check-ignore", "--quiet", APPLICATION / "BUILD.bazel"], cwd=ROOT)
        self.assertEqual(ignored.returncode, 1)
        verified = rill("verify", NAME)
        self.assertEqual(verified.returncode, 0, verified.stdout)
        self.assertIn(NAME + " is verified", verified.stdout)

        source = APPLICATION / "src/main.rt"
        text = source.read_text(encoding="utf-8")
        self.assertEqual(text.count("total > MOST_TOTAL"), 1)
        source.write_text(text.replace("total > MOST_TOTAL", "total >= MOST_TOTAL"), encoding="utf-8")
        broken = rill("verify", NAME)
        self.assertEqual(broken.returncode, 1, broken.stdout)
        self.assertIn("`quote` has goals", broken.stdout)
        self.assertIn(NAME + " is NOT verified: the build refused it", broken.stdout)


if __name__ == "__main__":
    unittest.main()
