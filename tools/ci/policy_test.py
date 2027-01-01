#!/usr/bin/env python3
"""@req REQ-APP-004, REQ-VER-001, REQ-VER-003, REQ-VER-004, REQ-VER-006, REQ-VER-007, REQ-VER-008, REQ-VER-009, REQ-VER-010, REQ-VER-012, REQ-NFR-008, REQ-NFR-010, REQ-APP-002, REQ-APP-003, REQ-DB-002"""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import policy

POLICY = {"unproved_allowed": {}, "left_out_allowed": {"tests/failing": "a reason"}, "axioms_allowed": {"Known": "a reason"}, "without_contract": {}, "must_run": {}, "layers": [["low"], ["middle", "other"], ["high"]]}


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
        self.assertEqual(len(list(policy.link_problems())), 1)
        (self.root / "packages/low/tests").mkdir()
        (self.root / "packages/low/tests/BUILD").write_text("")
        (self.root / "packages/low/tests/src").symlink_to(self.root)
        (self.root / "linked").symlink_to("packages")
        for packages, count in ((["packages/low"], 1), (["packages/low/tests"], 1), (["linked/low/tests"], 2), ([], 0)):
            self.assertEqual(len(list(policy.link_problems(packages))), count, packages)

    def test_finds_tests_that_nothing_runs(self):
        build_file = self.root / "apps/a/BUILD"
        build_file.parent.mkdir(parents=True)
        build_file.write_text('rattle_binary(\n    name = "a",\n)')
        source = "apps/a/src/a.rt"
        self.check(policy.test_problems, source, passing=[
            "fn a() {}", "// #[test]", "#[cfg_attr(any(unix, test), inline)] fn a() {}", "#[cfg_attr(all(unix, any(a, test)), inline, b)] fn a() {}",
            "#[test::skip] fn a() {}", "#[cfg_attr] #[cfg_attr()] fn a() {}"
        ], failing=[
            "#[test]\nfn a() {}", "#[ test ] fn a() {}", "#[test()] fn a() {}", "#[cfg_attr(test, test)] fn a() {}", "#[cfg_attr(test, test, should_panic)] fn a() {}",
            "#[cfg_attr({}test{}, inline, test)] fn a() {{}}".format("all(" * 9, ")" * 9), "#[cfg_attr(test, cfg_attr(unix, test))] fn a() {}",
            "#[doc(a[b])] #[inline] #[test] fn a() {}", "$(#[$a:meta])* #[test] fn a() {}",
            "#[cfg(test)\n#[test] fn a() {}", "mod b { #[cfg(test] #[test] fn a() {} }", "#[inline] #[cfg(test #[test] fn a() {}",
            "#[test\nfn a() {}", "#[test)\nfn a() {}", "#[inline] #[cfg_attr(unix, test]\nfn a() {}",
            "#[{}test{}] fn a() {{}}".format("cfg_attr(a, " * 1100, ")" * 1100)
        ])
        for crate, count in ((":a", 0), ("a", 0), ("//apps/a:a", 0), ("//apps/a", 0), ("//packages/a", 1), ("//packages/low:a", 1), (":b", 1), (":lib", 0)):
            build_file.write_text('rattle_binary(name = "a")\nrattle_library(name = "lib")\nrattle_test(name = "a_test", crate = "{}")'.format(crate))
            texts = ["#[test]\nfn a() {}"]
            self.check(policy.test_problems, source, **{"failing" if count else "passing": texts})
        build_file.write_text('rattle_binary(name = "a")')
        below = self.root / "tests/a/BUILD"
        below.parent.mkdir(parents=True)
        for crate, count in (("//apps/a", 0), ("@rill//apps/a:a", 0), (":a", 1)):
            below.write_text('rattle_test(name = "a_test", crate = "{}")'.format(crate))
            for packages in (None, ["apps/a"]):
                self.check(lambda: policy.test_problems(packages), source, **{"failing" if count else "passing": texts})
        below.write_text('rattle_test(name = "a_test", crate = "//apps/a")')
        below.with_name("BUILD.bazel").write_text("")
        self.check(lambda: policy.test_problems(["apps/a"]), source, failing=texts)
        build_file.write_text('rattle_binary(name = "a")\nrattle_test(name = "a_test", crate = ":a")')
        self.check(policy.test_problems, source, passing=["// #[ignore]", "#[cfg_attr(ignore, test)] fn a() {}"],
                   failing=["#[test]\n#[ignore]\nfn a() {}", "#[cfg_attr(test, test, ignore)] fn a() {}", '#[test] #[cfg_attr(unix, ignore = "slow")] fn a() {}', '#[ignore = "slow"] fn a() {}'])

    def test_refuses_a_build_file_that_it_can_not_read(self):
        self.check(policy.rule_problems, "apps/a/BUILD", failing=["rattle_binary(", "rattle_library(name = 'a', deps = {[]: []})", "load('@rattle//bazel:rules.bzl', ['rattle_test'])"])
        ignored = self.root / "apps/a/BUILD"
        ignored.write_bytes(b"\xff")
        self.assertEqual(len(list(policy.rule_problems())), 1)
        ignored.write_text("")
        ignored.with_name("BUILD.bazel").write_text("")
        self.assertEqual(len(list(policy.rule_problems())), 1)
        unfinished = self.root / "tests/a/BUILD"
        unfinished.parent.mkdir(parents=True)
        unfinished.write_text("rattle_test(")
        self.assertEqual(list(policy.test_problems(["apps/a"])), [])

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

    def test_finds_queries_with_more_than_one_text(self):
        named = "use rill_db::Query;\n"
        self.check(
            policy.query_problems, "apps/a/src/main.rt",
            passing=[
                "impl rill_db::Query for A {", named + "impl<'a> Query for A<'a> {", named + "impl<'a, 'b: 'a,> Query for A<'a, 'b> {", named + "impl<> Query for A {",
                named + "impl<T> Extract for web::Query<T> {", named + "impl<T> Queryable for A<T> {", "// impl<T> rill_db::Query for A<T> {",
                'f("impl<T> rill_db::Query for A<T> {")', "impl<T> search::Query for A<T> {",
                "impl<T> Query<T> {", named + "impl<T> crate::search::Query for A<T> {",
            ],
            failing=[
                named + "impl<T> Query for A<T> {", "impl<T: Drop> rill_db::Query for A<T> {", "impl <const N: usize> ::rill_db::Query\nfor A<N> {",
                named + "impl<'a, T> Query for A<'a, T> {", named + "unsafe impl<T: B<C<u8>, D>> r#Query for A<T> {",
                named + "impl<F: Fn(u8) -> u8> Query for A<F> {", named + "impl<const N: usize = { 1 }> Query for A<N> {",
                "impl</* a */ T> rill_db :: Query for A<T> {", "impl<T> rill_db::Query<> for A<T> {", "impl<T> rill_db::Query::<> for A<T> {",
                "impl<T: B<[u8; 1 << 10]>> rill_db::Query for A<T> {", "impl<T: B<[u8; 9 >> 1]>, U> rill_db::Query for A<T> {",
                "impl<T> self::Query for A<T> {", "impl<T> super::Query for A<T> {", "impl<T> Query for A<T> {", named + "mod b { pub trait Query {} }\nimpl<T> Query for A<T> {",
            ],
        )

    def test_finds_programs_that_promise_nothing(self):
        kept = "#[never_panics]\nfn main() -> u8\n    ensures { result ≡ 1 }\n    always io { Own specs.Serves io.log }\n{\n    1\n}\n"
        for folder in ("examples/a", "templates/a", "apps/a/b"):
            self.check(
                policy.program_problems, folder + "/src/main.rt",
                passing=[kept, "// unconfined\n" + kept, "mod a { fn main() {} }\n" + kept, kept.replace("fn main", "#[doc = \"a\"]\npub fn main"), "#[never_panics] fn main() always io { ⊤ } {}"],
                failing=["", kept.replace("#[never_panics]", ""), kept.replace("#[never_panics]", "#[partial]"), kept.replace("#[never_panics]", "#[never_panics] fn a() {}"), kept.replace("always io", "ensures io"), kept.replace("    always", "    // always"), "#[unconfined]\n" + kept,
                         "#[cfg(a)]\nfn main() {}\n" + kept, "fn main() { always { ⊤ } }", "fn domain() -> u8 always { ⊤ } { 1 }", "type always = u8;\nfn main() -> always { 7 }", "fn main() -> a::always { 7 }", "fn main() -> &always { 7 }"],
            )
        self.check(policy.program_problems, "apps/a/src/main.rs", failing=["fn main() {}"])
        self.check(policy.program_problems, "apps/a/src/other.rt", passing=["fn main() {}"], failing=["#[unconfined] fn a() {}"])
        self.check(policy.program_problems, "tests/a/src/main.rt", passing=["fn main() {}"])

    def test_finds_public_functions_without_a_contract(self):
        self.check(
            policy.contract_problems, "packages/low/src/a.rt",
            passing=[
                "pub fn a() ensures { x } {}", "pub fn a()\n    ensures named { x }\n{\n}", "pub fn a() -> [[u8; 2]; 3] ensures { x } {}",
                "pub fn a(b: [u8; 2])\n    requires { { x } }\n    ensures { y }\n{\n}", "pub fn a() ghost b: { x } always c { y } {}",
                "fn a() {}", "pub(crate) fn a() {}", "// pub fn a() {}", "trait A {\n    fn a();\n}", "impl A for B {\n    fn a() {}\n}",
                "pub trait A {\n    fn a() spec { x };\n}\n\nfn b() {}",
                "pub fn a(spec: u8) ensures { x } {}", "pub fn a(b: A) -> C where A: B always* c { y } {}", "\"pub fn a() {}\"", "pub fn a()\n    requires {\n        x\n        --\n    }\n    ensures { y } {}",
                "pub async fn a() canceled { x } ensures { y } {}", "pub trait A {\n    fn a() ensures { x } {\n        fn b() {}\n    }\n}", "/* pub fn a() {} */", "/* /* */ pub fn a() {} */", "/* /* /* */ */ pub fn a() {} */", "pub fn a() ensures { {- { {- { -} -} x } {}",
                "macro_rules! A {\n    ($seen:vis) => {\n        $seen fn a() ensures { x } {}\n    };\n}", "macro_rules! A {\n    ($seen:vis $name:ident) => {\n        $seen struct $name; fn a() {}\n    };\n}",
                "macro_rules! A {\n    ($seen:vis) => {\n        $seen struct B;\n    };\n    ($seen:item) => {\n        $seen fn a() {}\n    };\n}",
                "macro_rules! A {\n    ($item:item) => {\n        $item fn a() {}\n    };\n}", "macro_rules! A {\n    ($seen:vis $seen_by:item) => {\n        $seen_by fn a() {}\n    };\n}",
            ],
            failing=[
                "pub fn a() {}", "pub fn a() // ensures\n{\n}", "pub fn a() {\n    ensures { x }\n}", "pub fn a() requires { ensures } {}",
                "pub fn a() panics_only_if { x } {}", "pub fn a() {}\npub fn b() ensures { x } {}", "pub const unsafe fn a() {}", 'pub extern "Rattle" fn a() {}',
                "#[inline] pub fn r#a() {}", "pub fn a(spec: &[u8]) -> usize {}", "pub fn a(r#always: u8) {}", "pub fn $name() {}", "pub async fn a() canceled { x } {}", "pub fn a() spec defaults { x } {}",
                "pub trait A {\n    fn a()\n        ensures {\n            x -- }\n        };\n    fn b();\n}",
                "pub trait A {\n    fn a() ensures { {- } -} x };\n    fn b();\n}", "// a file with a brace too few\nfn a() {", "pub/* b */fn a() {}", "pub fn a() /* /* /* b */ */ ensures { x } */ {}", "/* b\npub fn a() {}", "pub fn a() -> spec::B {}", "pub fn a<'spec>(b: &'spec str) -> &'spec str {}",
                'const A: &[u8] = br#"{"b\\"}"#;\npub fn a() {}\nconst B: &str = "";', "#[c] pub trait A {\n    fn a();\n}", "pub trait A {} pub trait B { fn a(); }", '#[doc = "https://a"] pub fn a() {}',
                "impl A for B {} // c\npub trait A {\n    fn a();\n}", "impl A for B { const C: char = '}'; }\npub trait A {\n    fn a();\n}", "impl A { pub fn a() {} }", "pub trait A {\n    fn a();\n    fn b() ensures { x };\n}",
                "pub trait A: B {\n    ghost b: { x };\n    fn a() {\n    }\n}", "macro_rules! A {\n    () => {\n        pub fn a() {}\n    };\n}",
                "macro_rules! A {\n    ($seen:vis) => {\n        $seen fn a() {}\n    };\n}", "macro_rules! A {\n    ($seen:vis $name:ident) => {\n        impl $name { $seen const unsafe fn a() {} }\n    };\n}",
                "macro_rules! A {\n    ($seen:vis $($name:ident)*) => { $($seen trait $name { fn a(); })* };\n}", "macro_rules! A {\n    derive() ($(#[$mark:meta])* $seen:vis) => { $(#[$mark])* $seen trait A { fn a(); } };\n}",
                "macro_rules! A {\n    ($ seen : vis) => ( $ seen fn a() {} );\n}",
                "macro_rules /* A */ ! A { ($seen:vis) => [ $seen trait A { fn a(); } ]; }",
                "macro_rules! A { ($seen:item) => { macro_rules! B { ($seen:vis) => { $seen fn a() {} }; } }; }",
                "macro_rules! A {\n    ($seen:vis) => {\n        $seen trait A { fn a(); }\n    };\n}",
            ],
        )

    def test_looks_at_all_sources_of_a_library(self):
        self.check(policy.contract_problems, "packages/low/src/a.rs", passing=["fn a() {}"], failing=["pub fn a() {}"])
        for path in ("packages/low/tests/a/src/lib.rt", "packages/a.rs"):
            self.check(policy.contract_problems, path, passing=["pub fn a() {}"])

    def test_finds_a_wrong_version_without_its_lemma(self):
        lemma = self.root / "packages/low/proofs/A.antt"
        lemma.parent.mkdir(parents=True)
        build_file = self.root / "packages/low/BUILD"
        build_file.write_text('rattle_library(name = "low")\n', encoding="utf-8")
        lemma.write_text("-- @" + "req REQ-IO-001\npub refused : 1 < 2\nrefused = omega\n", encoding="utf-8")
        versions = self.root / "tools/ci/wrong_versions.json"
        versions.parent.mkdir(parents=True)

        def count(mods, **version):
            lemma.with_name("Lib.antt").write_text(mods, encoding="utf-8")
            versions.write_text(json.dumps([dict({"requirement": "REQ-IO-001"}, **version)]), encoding="utf-8")
            return len(list(policy.lemma_problems()))

        named = "packages/low/proofs/A.antt, refused"
        self.assertEqual(count("pub mod A\n"), 0)
        self.assertEqual(count("pub mod A\n", lemma=named), 0)
        self.assertEqual(count("-- @" + "req REQ-IO-001\nrefused : 1 < 2\nrefused = omega\n", lemma="packages/low/proofs/Lib.antt, refused"), 0)
        self.assertEqual(count("-- pub mod A\n", lemma=named), 1)
        self.assertEqual(count("pub mod A\n", lemma=named + "s"), 1)
        self.assertEqual(count("pub mod A\n", lemma=named, requirement="REQ-IO-002"), 1)
        for rules in ("", 'rattle_test(name = "low_test", crate = ":low")\n'):
            build_file.write_text(rules, encoding="utf-8")
            self.assertEqual(count("pub mod A\n", lemma=named), 1)

    def test_finds_a_wrong_version_whose_lemma_is_not_in_the_specification(self):
        lemma = self.root / "tests/low/inner/lemmas/A.antt"
        entry = self.root / "tests/low/inner/specs/Lib.antt"
        versions = self.root / "tools/ci/wrong_versions.json"
        for path in (lemma, entry, versions):
            path.parent.mkdir(parents=True)
        (self.root / "tests/low/inner/BUILD").write_text('rattle_library(name = "low")\n', encoding="utf-8")
        lemma.write_text("-- @" + "req REQ-IO-001\npub refused : 1 < 2\nrefused = omega\n", encoding="utf-8")
        entry.with_name("Lemmas.antt").write_text("pub mod A\n", encoding="utf-8")
        versions.write_text(json.dumps([{"requirement": "REQ-IO-001", "lemma": "tests/low/inner/lemmas/A.antt, refused"}]), encoding="utf-8")
        for mods, count in (("pub mod Lemmas\n", 0), ("-- pub mod Lemmas\n", 1)):
            entry.write_text(mods, encoding="utf-8")
            self.assertEqual(len(list(policy.lemma_problems())), count)
        entry.write_text("pub mod Lemmas\n", encoding="utf-8")
        (self.root / ".bazelignore").write_text("tests/low\n", encoding="utf-8")
        self.assertEqual(len(list(policy.lemma_problems())), 1)
        (self.root / ".bazelignore").write_text("tests/lower\n", encoding="utf-8")
        for declared, count in (("pub refused {𝓁}", 0), ("  refused", 1), ("  pub refused", 1)):
            lemma.write_text("-- @" + "req REQ-IO-001\n" + declared + " : 1 < 2\n" + ("" if count else "refused = omega\n"), encoding="utf-8")
            self.assertEqual(len(list(policy.lemma_problems())), count)
        nested = "mod _ (a : ℕ) where\n  mod _ where\n    -- @" + "req REQ-IO-001\n    pub refused : Holds (record it { a = a })\n      → 1 < 2\n    refused _ = omega\n"
        lemma.write_text(nested, encoding="utf-8")
        self.assertEqual(list(policy.lemma_problems()), [])
        lemma.write_text("mutual\n  -- @" + "req REQ-IO-002 (here), REQ-IO-001\n  pub refused : 1 < 2\n  refused = omega\n", encoding="utf-8")
        self.assertEqual(list(policy.lemma_problems()), [])
        for left_out in ("left_out_allowed", "unproved_allowed"):
            with mock.patch.dict(policy.POLICY, {left_out: ["tests/low/inner"]}):
                self.assertEqual(len(list(policy.lemma_problems())), 1)

    def test_runs_as_in_ci(self):
        run = subprocess.run([sys.executable, "-I", policy.__file__], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(run.returncode, 0, run.stdout.decode())

    def test_finds_preconditions_without_a_lemma(self):
        lemma = self.root / "packages/low/proofs/A.antt"
        lemma.parent.mkdir(parents=True)
        (self.root / "packages/low/BUILD").write_text('rattle_library(name = "low")\n', encoding="utf-8")
        lemma.with_name("Lib.antt").write_text("pub mod A\npub mod B\n-- pub mod D\n", encoding="utf-8")
        lemma.write_text("-- @req REQ-VER-008\npub met : 1 < 2\nmet = omega\n\nlong\n  : 1 < 2\n\n{-out\nout : 1 < 2\n-}\n", encoding="utf-8")
        lemma.with_name("D.antt").write_text(lemma.read_text(encoding="utf-8"), encoding="utf-8")
        lemma.with_name("B.antt").write_text("-- once REQ-VER-008\nmet : 1 < 2\n", encoding="utf-8")
        source = "packages/low/src/a.rt"
        kept = "pub fn a() requires { b < 2 } {}"
        entry = {"functions": [source + ", a"], "requires": "{ b < 2 }", "met_by": ["packages/low/proofs/A.antt, met"]}
        file = self.root / "tools/ci/preconditions.json"
        file.parent.mkdir(parents=True)

        def check(entries, **sources):
            file.write_text(json.dumps(entries), encoding="utf-8")
            self.check(policy.precondition_problems, source, **sources)

        check([], passing=["pub fn a() ensures { x } {}", "fn a() requires { x } {}", "// pub fn a() requires { x } {}", "\"pub fn a() requires { x } {}\""],
              failing=[kept, "pub fn a() ensures { x } requires named { y } {}", "pub trait A {\n    fn a() requires { x };\n}", "mod b { pub trait A { fn a() requires { x }; } }", 'pub extern "Rattle" fn a() requires { x } {}',
                       "pub trait A<const B: usize>: C<[u8; B]> { fn a() requires { x }; }", "pub trait A: B<[[u8; 2]; 3]> { fn a() requires { x }; }", "pub fn a() ensures { x } requires * { y } {}",
                       "pub fn a() ensures { x } requires*b { y } {}", "pub fn a() spec { total x } {}", 'pub fn a() ensures { x } for "b" { c } requires { y } {}'])
        check([entry], passing=[kept, "pub fn a()\n    ensures { x }\n    requires named {\n        b < 2 // c\n    }\n{}"],
              failing=["", "pub fn a() {}", "pub fn a() requires { b < 1 } {}", "pub fn a() requires { b < 2 } requires { x } {}"])
        check([dict(entry, requires="{ b \"c}\" }")], passing=['pub fn a() requires { b "c}" } {}'], failing=['pub fn a() requires { b "d}" } {}'])
        check([dict(entry, met_by=["packages/low/proofs/A.antt, long"])], passing=[kept])
        for name in ("A.antt, omega", "A.antt, me", "A.antt, out", "B.antt, met", "C.antt, met", "D.antt, met", "../lemmas/A.antt, met"):
            check([dict(entry, met_by=["packages/low/proofs/" + name])], failing=[kept])
        (self.root / "packages/other/proofs").mkdir(parents=True)
        for name in ("Lib.antt", "A.antt"):
            (self.root / "packages/other/proofs" / name).write_text(lemma.with_name(name).read_text(encoding="utf-8"), encoding="utf-8")
        check([dict(entry, met_by=["packages/other/proofs/A.antt, met"])], failing=[kept])
        for reason in ({}, {"not_shown": " "}):
            check([dict(entry, met_by=[], **reason)], failing=[kept])
        check([dict(entry, met_by=[], not_shown="a reason")], passing=[kept], failing=["pub fn a() requires { b < 1 } {}"])
        check([entry, dict(entry, functions=[])], failing=[kept])
        check([entry, entry], failing=[kept])

    def test_allows_only_the_exceptions_that_it_lists(self):
        listed = {"packages/low/src/a.rt, A::a": "a reason"}
        with mock.patch.dict(POLICY, without_contract=listed):
            self.check(
                policy.contract_problems, "packages/low/src/a.rt",
                passing=["impl<B: C<D>> A<B> {\n    pub fn a() {}\n}", "impl<B, C: Fn(D<B>) -> B> A<B, C> {\n    pub fn a() {}\n}", "pub trait A<B>: C {\n    fn a();\n}"],
                failing=["", "impl A {\n    pub fn a() ensures { x } {}\n}", "impl A {\n    pub fn a() {}\n    pub fn b() {}\n}",
                         "impl A {\n    pub fn a() {}\n}\nmod b {\n    impl A {\n        pub fn a() {}\n    }\n}"],
            )

    def test_wants_a_reason_for_an_exception(self):
        for reason in (None, "", " "):
            with mock.patch.dict(POLICY, without_contract={"packages/low/src/a.rt, a": reason}):
                self.check(policy.contract_problems, "packages/low/src/a.rt", failing=["pub fn a() {}"])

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

    def test_finds_what_a_build_of_everything_leaves_out(self):
        left_out = "rattle_library(name = 'a', tags = ['manual'])"
        for path in ("packages/low/BUILD", "tests/failing/more/BUILD", "tests/BUILD"):
            self.check(policy.rule_problems, path, failing=[left_out])
        self.check(policy.rule_problems, "tests/failing/BUILD", passing=[left_out], failing=["rattle_library(name = 'a', proved = False)"])

    def test_looks_into_each_folder_of_ours(self):
        for path in ("a/third_party/BUILD", "a/bazel-a/BUILD"):
            self.check(policy.rule_problems, path, failing=["rattle_library(name = 'a', proved = False)"])
        self.check(policy.rule_problems, "third_party/a/BUILD", passing=["cc_library(name = 'a')"])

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


class WorkflowTest(unittest.TestCase):
    """Changes a copy of a workflow."""

    must_run = {}

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.text = (policy.ROOT / self.name).read_text(encoding="utf-8")
        self.copy = Path(directory.name) / self.name
        self.copy.parent.mkdir(parents=True)
        for target in (mock.patch.object(policy, "ROOT", Path(directory.name)), mock.patch.dict(policy.POLICY, must_run=self.must_run)):
            target.start()
            self.addCleanup(target.stop)

    def problems_after(self, old, new):
        self.assertEqual(self.text.count(old), 1, old)
        self.copy.write_text(self.text.replace(old, new), encoding="utf-8")
        return list(policy.job_problems())


class ReleaseTest(WorkflowTest):
    """What may write in the release workflow, and when."""

    name = ".github/workflows/release.yml"
    granted = json.loads((policy.ROOT / "tools/ci/policy.json").read_text(encoding="utf-8"))["may_write"][".github/workflows/release.yml:publish"]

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
        commit = "actions/a@" + "0" * 40
        for used in ("uses: " + commit, "uses: actions/a/b@" + "0" * 40, "Uses: {} # v4".format(commit)):
            self.assertEqual(self.problems_after(step, "      - {}\n".format(used) + step), [])
        for used in ("Uses: actions/a@v4", "uses: actions/a", "uses: ./tools/a", "uses: ./tools/" + commit, "uses: ./" + commit, "uses: kohbanye/rill/tools/a@" + "0" * 40, "uses: actions/../a@" + "0" * 40, "uses: docker://a:latest", "uses:\n          " + commit, "'uses': " + commit, "{uses: a/b@v4}"):
            self.assertNotEqual(self.problems_after(step, "      - {}\n".format(used) + step), [], used)

    def test_publish_finds_a_release_of_the_tag(self):
        [script] = [part for part in self.text.split("run: |\n") if "released=$(" in part]
        script = script.split("\n\n")[0]
        for listed, status, passes in (("v1.0.0-rc.1\nv11.0.0", 0, True), ("", 0, True), ("v0.1.0\nv1.0.0", 0, False), ("v1.0.0", 0, False), ("", 1, False)):
            fake = 'gh() { case "$2" in */commits/*) echo built ;; *) echo "$LISTED"; return "$STATUS" ;; esac; }\n'
            names = {"PATH": os.environ["PATH"], "GH_REPO": "a/b", "TAG": "v1.0.0", "GITHUB_SHA": "built", "LISTED": listed, "STATUS": str(status)}
            ran = subprocess.run(["bash", "--norc", "-e", "-c", fake + script], env=names, stdin=subprocess.DEVNULL, capture_output=True)
            self.assertEqual(ran.returncode == 0, passes, (listed, status, ran.stderr))

    def test_allows_other_keys_named_permissions(self):
        limit = "    timeout-minutes: 360\n"
        self.assertEqual(self.problems_after(limit, limit + "    env:\n      PERMISSIONS: read\n"), [])

    def test_reads_a_script_as_one_value(self):
        self.assertEqual(self.problems_after("          chmod +x evidence/bin/*\n", "          permissions: write-all\n"), [])

    def test_publish_takes_only_the_evidence_of_its_run_and_checks_it_first(self):
        publish = self.text.split("\n  publish:\n")[1]
        for name in ("checkout", "run-id", "github-token", "repository:"):
            self.assertNotIn(name, publish)
        steps = [publish.index(step) for step in ("needs: build", "actions/download-artifact@", "xargs -0r sha256sum | cmp - SHA256SUMS", "releases\" --paginate", "tar -czf evidence.tar.gz evidence", "actions/attest-build-provenance@", "gh release create")]
        self.assertEqual(steps, sorted(steps))
        self.assertIn("--draft --verify-tag", publish)
        self.assertIn('case "$TAG" in *-*) prerelease=true ;; *) prerelease=false ;; esac', publish)
        self.assertEqual(publish.count("\"$(tagged)\" = \"$GITHUB_SHA\""), 2)
        self.assertEqual(self.text.count("gh release create"), 1)


class TemplateTest(WorkflowTest):
    """The workflow that `tools/rill new --repository` copies follows the same rules."""

    name = "templates/repository/.github/workflows/verify.yml"

    def test_refuses_what_our_own_may_not_have(self):
        for old, new in (
            ("  contents: read\n", "  contents: write\n"), ("    runs-on: ubuntu-26.04\n", "    runs-on: ubuntu-latest\n"),
            (re.search(r"actions/checkout@\w+", self.text)[0], "actions/checkout@v4"),
        ):
            self.assertEqual(self.problems_after(old, old), [])
            self.assertNotEqual(self.problems_after(old, new), [], new)


class ChecksTest(WorkflowTest):
    """What the workflow of pull requests has to run.

    @req REQ-PROC-005, REQ-VER-009
    """

    name = ".github/workflows/ci.yml"
    must_run = policy.POLICY["must_run"]

    def test_misses_each_check(self):
        for commands in self.must_run[self.name].values():
            for command in commands:
                step = "        run: {}\n".format(command)
                for same in (step, step + "  # a\n", step + "\n# a\n        # b\n"):
                    self.assertEqual(self.problems_after(step, same), [], same)
                named = re.search(r"      - (name: .*\n){}".format(re.escape(step)), self.text)
                for first in ("if: false", "continue-on-error: true"):
                    self.assertNotEqual(self.problems_after(named[0], "      - {}\n        {}{}".format(first, named[1], step)), [], first)
                for new in (
                    step + "\n        if: false\n", "", "        run: true\n", "        run: {} || true\n".format(command), "        if: false\n" + step, step + "        if: false\n",
                    step + "  # a\n        if: false\n", step + "# a\n\n      # b\n        if: false\n", step + "        continue-on-error: true\n", step + "        shell: echo {0}\n", step + "        env:\n          PATH: a\n", "        # " + step.strip() + "\n",
                ):
                    self.assertNotEqual(self.problems_after(step, new), [], new)

    def test_misses_the_job_that_collects_the_results(self):
        verify, needs = re.search(r"^(  verify:\n(?:    .*\n)*?    needs: )\[(.*)\]\n", self.text, re.M).groups()
        others = needs.split(", ")
        for left_out in others:
            fewer = ", ".join(job for job in others if job != left_out)
            self.assertNotEqual(self.problems_after("{}[{}]\n".format(verify, needs), "{}[{}]\n".format(verify, fewer)), [], left_out)
        for old, new in (
            ("    if: always()\n", ""), ("    if: always()\n", "    if: success()\n"), ("|| exit 1", "|| true"),
            ("name: Verify (bazel build and test)", "name: Verify"), ("  verify:\n", "  other:\n    runs-on: ubuntu-26.04\n  verify:\n"),
            ('for result in $RESULTS; do [ "$result" = success ] || exit 1; done\n', 'for result in $RESULTS; do [ "$result" = success ] || exit 1; done\n    continue-on-error: true\n'),
        ):
            self.assertNotEqual(self.problems_after(old, new), [], new)

    def test_misses_jobs_and_runs_that_may_be_left_out(self):
        soak = "  soak:\n"
        for new in ("  soak:\n    if: false\n", "  soak:\n    continue-on-error: true\n", "  soak:\n    strategy:\n      matrix:\n        a: []\n", "  other:\n"):
            self.assertNotEqual(self.problems_after(soak, new), [], new)
        asked = "  pull_request:\n"
        for new in ("", asked + "    paths: [docs]\n", "  pull_request: [a]\n", "  workflow_dispatch:\n"):
            self.assertNotEqual(self.problems_after(asked, new), [], new)
        self.assertNotEqual(self.problems_after("jobs:\n", "defaults:\n  run:\n    shell: echo {0}\njobs:\n"), [])

    def test_collects_only_success(self):
        script = self.text.split("run: |\n")[-1]
        for results, passes in (("success success", True), ("success failure", False), ("skipped success", False), ("cancelled", False)):
            ran = subprocess.run(["bash", "--norc", "-e", "-c", script], env={"RESULTS": results}, stdin=subprocess.DEVNULL, capture_output=True)
            self.assertEqual(ran.returncode == 0, passes, results)

    def test_tries_each_part_of_the_wrong_versions(self):
        tried = [command for commands in self.must_run[self.name].values() for command in commands if "wrong_versions.py" in command]
        self.assertEqual(tried, ["python3 -I tools/ci/wrong_versions.py --part {}/3".format(number) for number in (1, 2, 3)])

    def test_misses_the_workflow_itself(self):
        self.assertEqual(len(list(policy.job_problems())), 1)


if __name__ == "__main__":
    unittest.main()
