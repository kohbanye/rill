#!/usr/bin/env python3
"""@req REQ-VER-009"""
import json
import tempfile
import unittest
from pathlib import Path

import wrong_versions

SOURCE = """fn lend() {
    keep(session, only);
    return session;
    return session;
}

pub(crate) fn send() {
    return session;
}
"""
PROOF = """pub lend-returns {𝓁} :
  (known : ℕ)
    → known ≡ known
lend-returns _ = refl
"""
GOALS = """error: `lend` has goals that its tactic doesn't prove
 --> src/pool.rt:1:1
  |
1 | fn lend() {
  | ^^^^^^^^^
      args : { count : ℕ; }
      match-count : { branch :
        | inl way
          -- no longer known: count
        | inr (inl way)
          -- as in the way before, through match-count
      }
    goal returns, line 3 : ⟦result ≡ count⟧ where count = args.count, result = 0
      -- the goal fails at `known.args.count` = `58`
"""


def moved(line_number, moved_at=2):
    return """error: this value may have been moved
 --> src/pool.rt:{0}:12
  |
{0} |     return session;
  |            ^^^^^^^
note: the move is at src/pool.rt:{1}:10
  |
{1} |     keep(session, only);
  |          ^^^^^^^
""".format(line_number, moved_at)


def mismatch(found_type):
    return """error: as printed, the two types differ only where one has `file` (expected)
 --> proofs/Pool.antt:3:7
  |
3 |     → known ≡ known
  |       ^^^^^
      and the other has `{}` (found)
""".format(found_type)


def found(*errors):
    return "\n".join(errors) + "\nfound {} error{}\n".format(len(errors), "" if len(errors) == 1 else "s")


def refusal(output, status=1, source=SOURCE, proof=PROOF):
    with tempfile.TemporaryDirectory() as folder:
        for name, text in [("src/pool.rt", source), ("proofs/Pool.antt", proof)]:
            (Path(folder) / name).parent.mkdir()
            (Path(folder) / name).write_text(text, encoding="utf-8")
        return wrong_versions.refusal_in(status, output, Path(folder))


class Refusal(unittest.TestCase):
    def assertDiffer(self, *outputs):
        refusals = [refusal(output) for output in outputs]
        self.assertNotIn(None, refusals)
        self.assertEqual(len(set(refusals)), len(refusals))

    def test_holds_a_goal_with_its_values(self):
        self.assertEqual(
            refusal(found(GOALS)).splitlines()[-2:],
            [
                "    goal returns, line lend + 2 : ⟦result ≡ count⟧ where count = args.count, result = 0",
                "      -- the goal fails at `known.args.count` = `58`",
            ],
        )
        self.assertDiffer(
            found(GOALS),
            found(GOALS.replace("result = 0", "result = 1")),
            found(GOALS.replace("result = 0", "result =")),
            found(GOALS.replace("its tactic doesn't prove", "`proofs/` doesn't answer")),
            found(GOALS + "    goal add-fits, line 3 : count + 1 < 2 ^ 64\n"),
            found(GOALS + "    goal add-fits, line 3 :\n      count + 1 < 2 ^ 64\n"),
            found(GOALS + "    goal add-fits, line 3 :\n      count + 2 < 2 ^ 64\n"),
            found(GOALS.replace("`58`", "`59`")),
        )

    def test_leaves_out_what_is_known(self):
        without = [line for line in GOALS.splitlines() if not line.startswith("      ") or "goal" in line]
        self.assertEqual(refusal(found(GOALS)), refusal(found("\n".join(without) + "\n")))

    def test_tells_apart_places(self):
        self.assertDiffer(found(moved(3)), found(moved(4)), found(moved(8)), found(moved(3, moved_at=3)))

    def test_stays_when_other_declarations_move(self):
        self.assertEqual(refusal(found(moved(8, 7))), refusal(found(moved(9, 8)), source="\n" + SOURCE))
        introduced = mismatch("the argument introduced at 3:7")
        further = introduced.replace("3:7", "4:7").replace("\n3 |", "\n4 |")
        self.assertIn("introduced at lend-returns + 2, column 7", refusal(found(introduced)))
        self.assertEqual(refusal(found(introduced)), refusal(found(further), proof="\n" + PROOF))
        ranged = mismatch("the text at 3:7–4:2")
        moved_range = ranged.replace("3:7–4:2", "4:7–5:2").replace("3:7", "4:7").replace("\n3 |", "\n4 |")
        self.assertIn("at lend-returns + 2, column 7 to lend-returns + 3, column 2", refusal(found(ranged)))
        self.assertEqual(refusal(found(ranged)), refusal(found(moved_range), proof="\n" + PROOF))
        several = mismatch("the names at 3:7 and 4:2")
        moved_several = several.replace("4:2", "5:2").replace("3:7", "4:7").replace("\n3 |", "\n4 |")
        self.assertIn("at lend-returns + 2, column 7 and lend-returns + 3, column 2", refusal(found(several)))
        self.assertEqual(refusal(found(several)), refusal(found(moved_several), proof="\n" + PROOF))

    def test_places_an_impl_by_itself(self):
        source = SOURCE + "\nimpl Drop for Session {\n    const LEFT: u8 = 0;\n}\n"
        self.assertIn("src/pool.rt, impl Drop for Session + 1, column 12", refusal(found(moved(12)), source=source))
        longer = source.replace("}\n\nimpl", "\n}\n\nimpl")
        self.assertEqual(refusal(found(moved(12)), source=source), refusal(found(moved(13)), source=longer))
        in_a_macro = SOURCE + "\nmacro_rules! Row {\n    impl Row for $name {\n        const LEFT: u8 = 0;\n"
        self.assertIn("src/pool.rt, impl Row for $name + 1, column 12", refusal(found(moved(13)), source=in_a_macro))

    def test_places_an_async_function_by_itself(self):
        source = SOURCE + "\npub async fn ask() {\n    wait()\n}\n"
        line = source.splitlines().index("pub async fn ask() {") + 2
        self.assertIn("src/pool.rt, ask + 1, column 12", refusal(found(moved(line)), source=source))

    def test_takes_no_proof_for_an_impl(self):
        proof = PROOF.replace("lend-returns", "impl-Pool-lend-returns")
        equation = mismatch("listener").replace(":3:7", ":4:7").replace("\n3 |", "\n4 |")
        self.assertIn("proofs/Pool.antt, impl-Pool-lend-returns + 3, column 7", refusal(found(equation), proof=proof))

    def test_holds_both_sides_of_a_mismatch(self):
        self.assertIn("proofs/Pool.antt, lend-returns + 2, column 7", refusal(found(mismatch("listener"))))
        self.assertDiffer(found(mismatch("listener")), found(mismatch("connection")))

    def test_counts_errors_in_any_order(self):
        self.assertEqual(refusal(found(GOALS, moved(3))), refusal(found(moved(3), GOALS)))
        self.assertDiffer(found(moved(3)), found(moved(3), moved(3)))

    def test_leaves_out_that_a_body_was_not_at_hand(self):
        notice = "antt: stopped at {}: do this [said by antt's panic hook, once for each kind of limit]\n"
        body = notice.format("a definition that it had to unfold, whose body this check was not handed")
        self.assertEqual(refusal(body + found(GOALS)), refusal(found(GOALS)))
        self.assertIsNone(refusal(body + found(GOALS), status=101))
        self.assertIsNone(refusal(body))
        self.assertIsNone(refusal(notice.format("its limit of steps") + found(GOALS)))

    def test_is_none_for_a_cut_report(self):
        cut = ["", GOALS, "killed\n" + found(GOALS), found(GOALS).replace("1 error", "2 errors"), found(GOALS) + "more\n", found()]
        for output in cut:
            self.assertIsNone(refusal(output))
        self.assertIsNone(refusal(found(GOALS), status=137))


class Judge(unittest.TestCase):
    def test_takes_the_expected_refusal_alone(self):
        self.assertIsNone(wrong_versions.judge(1, "", "this", "this"))
        self.assertIn("is accepted", wrong_versions.judge(0, "", None, "this"))
        self.assertIn("no whole report", wrong_versions.judge(137, "", None, "this"))
        self.assertIn("+that", wrong_versions.judge(1, "", "that", "this"))
        self.assertIn("+that", wrong_versions.judge(1, "", "that", None))


class Refusals(unittest.TestCase):
    def test_are_read_as_written(self):
        refusals = {"one": refusal(found(GOALS, moved(3))), "two": refusal(found(moved(3)))}
        self.assertEqual(wrong_versions.read_refusals(wrong_versions.write_refusals(refusals)), refusals)

    def test_have_one_name_each(self):
        text = wrong_versions.write_refusals({"one": "this\n"})
        self.assertIsNone(wrong_versions.read_refusals(text + "\n" + text))


class Flaw(unittest.TestCase):
    version = {
        "requirement": "REQ-VER-009",
        "source": "tools/ci/wrong_versions_test.py",
        "right": "class " + "Flaw",
    }

    def flaw(self, **changes):
        return wrong_versions.flaw_of(dict(self.version, **changes), {"REQ-VER-009"})

    def test_takes_a_whole_entry(self):
        self.assertIsNone(self.flaw())

    def test_reports_an_entry_that_cannot_be_judged(self):
        self.assertIn("does not exist", self.flaw(requirement="REQ-VER-999"))
        self.assertIn("0 times", self.flaw(right="class " + "Absent"))

    def test_reports_a_change_of_a_proof(self):
        self.assertIn("changes a proof", self.flaw(source="packages/http/proofs/Invariants.antt"))


class Label(unittest.TestCase):
    in_proof = "error: the two types differ\npackages/a/proofs/Lib.antt, one + 1, column 2\n|\n"
    in_lemma = in_proof.replace("proofs", "lemmas")
    in_specification = in_proof.replace("proofs", "specs")
    in_source = "error: `One` doesn't implement `Two`\npackages/a/src/lib.rt, one + 1, column 2\n|\n"
    goal = "error: `one` has goals that its tactic doesn't prove\npackages/a/src/lib.rt, one + 0, column 1\n    goal {}, line one + 1 : ⊥\n"
    preserved, of_contract = goal.format("loop-pair-preserved"), goal.format("returns")
    fails = in_proof + "      the goal fails, at `one` = `1`\n"
    lemma = "packages/a/proofs/A.antt, one"

    def flaw(self, refusal, **label):
        return wrong_versions.label_flaw(label, refusal)

    def test_is_wanted_if_no_contract_is_broken(self):
        of_proofs = [self.goal.format(name) for name in ("scan-init", "scan-smaller-2", "scan-settled", "scan-bounded", "scan-finite", "prove", "prove-2", "prove-in-Some", "prove-then-allowed",
                                                               "returns-preserved", "cast-init", "overflow_add-smaller")]
        for refusal in (*of_proofs, self.in_proof, self.in_lemma, self.in_specification, self.preserved, self.fails, self.in_source, self.in_proof + "\n" + self.preserved):
            self.assertIsNotNone(self.flaw(refusal))
            self.assertIsNotNone(self.flaw(refusal, case=" "))
            self.assertIsNotNone(self.flaw(refusal, case="A case.", uncounted=True))
            self.assertIsNone(self.flaw(refusal, uncounted=True))
            self.assertIsNone(self.flaw(refusal, case="A case.", lemma=self.lemma))

    def test_needs_no_case_if_one_is(self):
        of_contracts = [self.goal.format(name) for name in ("returns-clause-bounded", "ask-in-Err-requires", "call-requires-clause-method", "listen-always",
                                                                  "canceled", "in_bounds-value-2", "await-told-canceled", "canceled-clause-dropped")]
        both = self.of_contract + "    goal loop-pair-preserved, line one + 1 : ⊥\n"
        for refusal in (self.of_contract, *of_contracts, both, self.in_proof + "\n" + self.of_contract, self.in_source + "\n" + self.of_contract):
            self.assertIsNone(self.flaw(refusal))
            self.assertIsNone(self.flaw(refusal, uncounted=True))
            self.assertIsNone(self.flaw(refusal, case="A case.", lemma=self.lemma))
            for label in ({"case": "A case."}, {"lemma": self.lemma}, {"uncounted": True, "case": "A case.", "lemma": self.lemma}):
                self.assertIsNotNone(self.flaw(refusal, **label))

    def test_takes_only_true_and_false_for_uncounted(self):
        for refusal in (self.of_contract, self.in_proof):
            for uncounted in ("false", 0, 1, None):
                self.assertIn("neither", self.flaw(refusal, uncounted=uncounted))

    def test_holds_a_case_that_can_be_seen(self):
        apart = "error: the goal fails, at `length one`\npackages/a/proofs/Lib.antt, one + 1, column 2\n|\n| one = omega\n|       ^^^^^\n      = 99\n"
        wrapped = self.fails.replace("= `1`", "=\n        `1`")
        for refusal in (self.fails, self.fails.replace("goal", "part"), apart, wrapped, self.in_source):
            self.assertIsNone(self.flaw(refusal, case="A case."))
        without_values = self.in_proof + "      the goal fails, where it asks for `one ≡ 2`\n| let one = 1\n"
        of_another_goal = self.preserved + "      the goal fails, where it asks for `one ≡ 2`\n    goal loop-init, line 2 : ⊥\n      It read `one` = `1`\n"
        out_of_steps = self.in_proof + "      to decide whether all that it read can hold while the goal fails took more than 9 steps. It read `one` = 1\n"
        for refusal in (self.in_proof, self.in_specification, self.preserved, without_values, of_another_goal, out_of_steps):
            self.assertIsNotNone(self.flaw(refusal, case="A case."))
        self.assertIsNotNone(self.flaw(self.in_proof, uncounted=True, lemma=self.lemma))

    def test_fits_what_is_recorded(self):
        refusals = wrong_versions.read_refusals(wrong_versions.REFUSALS.read_text(encoding="utf-8"))
        for version in json.loads(wrong_versions.VERSIONS.read_text(encoding="utf-8")):
            self.assertIsNone(wrong_versions.label_flaw(version, refusals[version["is"]]), version["is"])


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


class Script(unittest.TestCase):
    def test_names_the_crate_that_holds_the_source(self):
        for source, script in (
            ("packages/a/src/x.rt", "packages/a/rill_a.dev"),
            ("packages/a/specs/b/X.antt", "packages/a/rill_a.dev"),
            ("packages/a/lemmas/X.antt", "packages/a/rill_a.dev"),
            ("examples/b/src/main.rt", "examples/b/b.dev"),
            ("packages/a/tests/c/src/x.rt", "packages/a/tests/c/c.dev"),
        ):
            self.assertEqual(wrong_versions.script_of(source), script)


class PartTest(unittest.TestCase):
    versions = [{"source": source, "is": str(number)} for number, source in enumerate(
        ["packages/a/src/x.rt"] * 5 + ["packages/b/src/x.rt"] * 3 + ["examples/c/src/x.rt"] * 2 + ["packages/a/src/y.rt"])]

    def test_parts_hold_each_version_once(self):
        for count in range(1, 6):
            parts = [wrong_versions.part_of(self.versions, number, count) for number in range(1, count + 1)]
            self.assertCountEqual([version["is"] for part in parts for version in part], [version["is"] for version in self.versions])

    def test_parts_hold_each_version_of_a_list_that_grows(self):
        versions = json.loads(wrong_versions.VERSIONS.read_text(encoding="utf-8"))
        for number in range(40):
            parts = [wrong_versions.part_of(versions, part, 3) for part in (1, 2, 3)]
            self.assertCountEqual([version["is"] for part in parts for version in part], [version["is"] for version in versions])
            self.assertTrue(all(parts))
            versions.append({"source": "packages/{}/src/lib.rt".format("abcdefg"[number % 7]), "is": "more {}".format(number)})

    def test_a_package_is_in_one_part(self):
        first, second = (wrong_versions.part_of(self.versions, number, 2) for number in (1, 2))
        self.assertEqual({version["source"][:10] for version in first}, {"packages/a"})
        self.assertEqual(len(second), 5)

    def test_refuses_parts_that_do_not_exist(self):
        for number, count in ((0, 3), (4, 3)):
            with self.assertRaises(ValueError):
                wrong_versions.part_of(self.versions, number, count)


if __name__ == "__main__":
    unittest.main()
