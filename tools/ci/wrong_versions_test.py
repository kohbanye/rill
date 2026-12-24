#!/usr/bin/env python3
"""@req REQ-VER-009"""
import tempfile
import unittest
from pathlib import Path

import wrong_versions

TACTIC = "`accept-accept` has goals that its tactic doesn't prove"
GOAL = TACTIC + ": returns : ⟦result ≡ specs.accept head.now"
REFUSAL = """error: `accept-accept` has goals that its tactic doesn't prove
   --> src/pool.rt:1:1
    |
1   | fn lend() {
    | ^^^^^^^^^
    goal returns, line 319 : ⟦result ≡ specs.accept head.now⟧ where head = args.head
"""
SOURCE = """fn lend() {
    keep(session, only);
    return session;
}

pub(crate) fn send() {
    return session;
}
"""


def moved(line_number):
    return """error: this value may have been moved. Clone it
   --> src/pool.rt:{0}:12
    |
{0} |     return session;
    |            ^^^^^^^
note: the move is at src/pool.rt:2:10
    |
2 |     keep(session, only);
    |          ^^^^^^^
""".format(line_number)


def found(*errors):
    return "\n".join(errors) + "\nfound {} error{}\n".format(len(errors), "" if len(errors) == 1 else "s")


class Judge(unittest.TestCase):
    def reasons(self, output):
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "src").mkdir()
            (Path(folder) / "src" / "pool.rt").write_text(SOURCE)
            return wrong_versions.reasons_in(output, Path(folder))

    def judge(self, status, output, *expected):
        return wrong_versions.judge(status, output, self.reasons(output), list(expected))

    def test_takes_the_expected_refusal(self):
        self.assertIsNone(self.judge(1, found(REFUSAL), GOAL))

    def test_reports_a_version_that_is_accepted(self):
        self.assertIn("is accepted", self.judge(0, "rill_http passes its trial.", GOAL))

    def test_reads_each_goal_of_a_function(self):
        overflow = "    goal add-fits, line 300 : hosts + 1 < 2 ^ 64\n"
        self.assertEqual(self.reasons(found(REFUSAL + overflow)), [TACTIC + ": add-fits : hosts + 1 < 2 ^ 64", GOAL])
        self.assertIn("other reasons", self.judge(1, found(REFUSAL + overflow), GOAL))

    def test_tells_a_failed_tactic_from_a_missing_proof(self):
        unanswered = REFUSAL.replace("its tactic doesn't prove", "`proofs/` doesn't answer")
        self.assertEqual(self.reasons(found(unanswered)), [GOAL.replace("its tactic doesn't prove", "`proofs/` doesn't answer")])

    def test_tells_apart_places_of_one_message(self):
        in_lend = "src/pool.rt, lend, `session`: this value may have been moved."
        in_send = in_lend.replace("lend", "send")
        self.assertIsNone(self.judge(1, found(moved(3), moved(7)), in_send, in_lend))
        self.assertIn("other reasons", self.judge(1, found(moved(3), moved(3)), in_send, in_lend))
        self.assertIn("other reasons", self.judge(1, found(moved(3)), in_lend, in_lend))

    def test_takes_no_report_that_it_cannot_read(self):
        unreadable = [
            "",
            REFUSAL,
            found(REFUSAL).replace("1 error", "2 errors"),
            found(REFUSAL + "    goal add-fits, line 43 :\n      hosts + 1 < 2 ^ 64\n"),
            found(REFUSAL, "error: `other` has goals that its tactic doesn't prove\n"),
            found(REFUSAL, "error: out of memory\n"),
        ]
        for output in unreadable:
            self.assertIn("no report that can be read", self.judge(1, output, GOAL))
        self.assertIn("status 137", self.judge(137, found(REFUSAL), GOAL))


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
