#!/usr/bin/env python3
"""@req REQ-VER-009"""
import tempfile
import unittest
from pathlib import Path

import wrong_versions

GOAL = "accept-accept returns : ⟦result ≡ specs.accept head.now⟧"
REFUSAL = """error: `accept-accept` has goals that its tactic doesn't prove
   --> packages/http/src/accept.rt:292:1
    goal returns, line 319 : ⟦result ≡ specs.accept head.now⟧ where head = args.head

found 1 error
"""
OVERFLOW = REFUSAL.replace("returns, line 319 : ⟦result ≡ specs.accept head.now⟧", "add-fits, line 300 : hosts + 1 < 2 ^ 64")
MOVED = """error: this value may have been moved
   --> packages/db/src/pool.rt:121:35
    |
121 |                 return Ok(Lease { session, only });
    |                                   ^^^^^^^
note: the move is at packages/db/src/pool.rt:120:33
    |
120 |                 self.spare.push(Spare { session, only });
    |                                 ^^^^^^^^^^^^^^^^^^^^^^^

found 1 error
"""
MOVED_SESSION = "packages/db/src/pool.rt `session`: this value may have been moved"
OTHER_ERROR = "error: nothing named `hostz` is in scope\n\nfound 1 error\n"


class Judge(unittest.TestCase):
    def test_takes_the_expected_refusal(self):
        self.assertIsNone(wrong_versions.judge(1, REFUSAL, [GOAL]))

    def test_reports_a_version_that_is_accepted(self):
        self.assertIn("is accepted", wrong_versions.judge(0, "rill_http passes its trial.", [GOAL]))

    def test_tells_apart_goals_of_one_function(self):
        self.assertIn("other reasons", wrong_versions.judge(1, OVERFLOW, [GOAL]))

    def test_reports_an_error_beside_the_expected_one(self):
        both = REFUSAL.replace("found 1 error\n", "") + OTHER_ERROR.replace("1 error", "2 errors")
        self.assertIn("hostz", wrong_versions.judge(1, both, [GOAL]))

    def test_reports_an_expected_goal_that_is_not_there(self):
        self.assertIn("not for: ['another", wrong_versions.judge(1, REFUSAL, [GOAL, "another goal"]))

    def test_tells_apart_places_of_one_message(self):
        self.assertIsNone(wrong_versions.judge(1, MOVED, [MOVED_SESSION]))
        self.assertIn("`{ se", wrong_versions.judge(1, MOVED.replace("      ^^^^^^^\n", "    ^^^^^^^\n"), [MOVED_SESSION]))

    def test_counts_equal_reasons(self):
        twice = MOVED.replace("found 1 error\n", "") + MOVED.replace("1 error", "2 errors")
        self.assertIsNone(wrong_versions.judge(1, twice, [MOVED_SESSION, MOVED_SESSION]))
        self.assertIn("other reasons", wrong_versions.judge(1, twice, [MOVED_SESSION]))
        self.assertIn("not for", wrong_versions.judge(1, MOVED, [MOVED_SESSION, MOVED_SESSION]))

    def test_reports_goals_without_a_place(self):
        placeless = "error: `other` has goals that its tactic doesn't prove\ngoal returns : ⊥\n\nfound 2 errors\n"
        both = REFUSAL.replace("found 1 error\n", "") + placeless
        self.assertIn("other returns : ⊥", wrong_versions.judge(1, both, [GOAL]))
        self.assertIn("`other` has goals", wrong_versions.judge(1, both.replace("goal returns : ⊥", "?"), [GOAL]))

    def test_takes_no_report_that_was_cut(self):
        self.assertIn("no whole report", wrong_versions.judge(1, REFUSAL.split("found")[0], [GOAL]))
        self.assertIn("status 137", wrong_versions.judge(137, REFUSAL, [GOAL]))
        self.assertIn("no whole report", wrong_versions.judge(1, "", [GOAL]))


class Flaw(unittest.TestCase):
    version = {
        "requirement": "REQ-VER-009",
        "source": "tools/ci/wrong_versions_test.py",
        "right": "class " + "Flaw",
        "refused": [GOAL],
    }

    def flaw(self, **changes):
        return wrong_versions.flaw_of(dict(self.version, **changes), {"REQ-VER-009"})

    def test_takes_a_whole_entry(self):
        self.assertIsNone(self.flaw())

    def test_reports_an_entry_that_cannot_be_judged(self):
        self.assertIn("does not exist", self.flaw(requirement="REQ-VER-999"))
        self.assertIn("does not say", self.flaw(refused=[]))
        self.assertIn("does not say", self.flaw(refused=[" "]))
        self.assertIn("does not say", self.flaw(refused=[1]))
        self.assertIn("does not say", self.flaw(refused=GOAL))
        self.assertIn("0 times", self.flaw(right="class " + "Absent"))


class Overlay(unittest.TestCase):
    def test_changes_the_copy_alone(self):
        with tempfile.TemporaryDirectory() as folder:
            runfiles, copy = Path(folder) / "runfiles", Path(folder) / "copy"
            sources = runfiles / wrong_versions.WORKSPACE / "src"
            sources.mkdir(parents=True)
            (sources / "lib.rt").write_bytes(b"right\r\n")
            (sources / "other.rt").write_bytes(b"other")
            (runfiles / "logic").mkdir()
            wrong_versions.overlay(runfiles, copy, "src/lib.rt", b"wrong")
            copied = copy / wrong_versions.WORKSPACE / "src"
            self.assertEqual((copied / "lib.rt").read_bytes(), b"wrong")
            self.assertEqual((copied / "other.rt").read_bytes(), b"other")
            self.assertTrue((copy / "logic").is_dir())
            self.assertEqual((sources / "lib.rt").read_bytes(), b"right\r\n")


if __name__ == "__main__":
    unittest.main()
