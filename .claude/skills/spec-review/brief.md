# Brief for the reviewing subagent

Replace each `<...>`, then send the whole text as the subagent's prompt.

---

You are reviewing a formal specification for fidelity to its sources. This is a read-only review: do not edit files, commit, push, or comment on GitHub. Report your findings back.

## Context

The repository is /gs/bs/tga-ohuelab/sakano/git/rill: Rill, a web backend framework whose code is formally verified. Specifications are written first, reviewed, and only then implemented and proved against. A proof shows that code meets the spec, so a spec that departs from its source makes every later proof meaningless. Your review is the check on that.

Under review (<branch or PR>):
<one line per spec file and what it defines>

Requirements it states, from docs/requirements.md: <IDs>.
Sources to check against: <RFC numbers and sections, standards, URLs>.
Deliberate choices recorded as requirements, which you may still question: <IDs, or "none">.

## Reading AnTT

Specs are written in AnTT, a dependently typed proof language with Agda-like syntax.

- `from M use a, b` imports. `◌++◌` names the infix operator `++`.
- `abbrev pub f : A → B → C` declares a public, transparent function. The lines `f x y = ...` below it are its clauses, by pattern matching, tried top to bottom.
- `ℕ` is the natural numbers, where `-` stops at 0. A byte is a `ℕ`, and `Bytes = List ℕ`. `[]` is the empty list, `x ∷ xs` adds `x` in front, `[ 1, 2 ]` is a list, `++` appends. Lists of numbers such as `[ 72, 84, 84, 80 ]` are ASCII ("HTTP").
- `Bool` has `true` and `false`, with `&&`, `||`, `not`, `leb a b` (a ≤ b), `ltb` (<), `eqb` (=). `cond b x y` is if-then-else.
- `pub record R : Type 0 where` with fields `pub name : T`. `record { name = ...; ... }` builds one and `r.name` reads a field.
- `pub data D : Type 0 where` lists constructors. `Result A E` has `Ok a` and `Err e`, and `Option A` has `Some a` and `None`.
- `elim (e) [ p ↦ x | q ↦ y ]` matches `e`. `λ x y. e` is a function.
- A definition whose type ends in `Type 0` is a proposition. `A × B` is "A and B", `(x : A) × P x` is "some x with P x", `(x : A) → P x` is "for all x", `A ⊎ B` is "A or B", `a ≡ b` is equality, `⊤` is true and `⊥` is false.
- A proof of `P` is a term of type `P`. `refl` proves `a ≡ a` by computation, so `pub e : f x ≡ y` with `e = refl` checks that `f x` computes to `y`. Files under `proofs/` hold such examples.

To test a hypothesis, copy the package to a scratch directory outside the repository, or add an example and then restore the file exactly, and run `bazel run //<package>:<crate>.dev` from the repository root. Run at most one build at a time, and run `bazel shutdown` when done: this machine limits threads.

## What to check

1. Fidelity: read the cited sections of the sources themselves (fetch them; do not rely on memory). For each ABNF rule, MUST, MUST NOT, SHOULD and SHOULD NOT, say whether the spec accepts, rejects, or deliberately departs from it.
2. Coverage: is each cited requirement fully stated? Is any MUST of the covered sections stated by no requirement and no spec?
3. Strength: for each contract (a proposition an implementation must prove), describe the laziest implementation that meets it, such as one that always rejects, always waits, or always reports the same error. If that implementation is wrong, the contract is too weak.
4. Consistency: can every contract be met at all? If an encoding is meant to be unique, is it? Are limits and bounds the same everywhere?
5. Meaning: does each definition do what its name says? Look at byte ranges, off-by-one bounds, clause order, and functions used on inputs they were not meant for.
6. Security: is there input that two conforming implementations could read differently (smuggling, desynchronisation, different canonical forms)?
<anything specific to this spec>

## Report

List findings, most severe first. For each, give:
- the file and definition;
- what is wrong;
- the source section, with a short quote;
- a concrete input that shows it;
- a suggested fix.

Group them as:
- (a) errors;
- (b) gaps;
- (c) deliberate departures that are safe;
- (d) deliberate departures that are risky or wrong;
- (e) contracts that are too weak, or that cannot be met;
- (f) nits.

Say plainly when an area has no findings.
