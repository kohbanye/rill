# Reading AnTT specifications

Specs in this repository are written in AnTT, a dependently typed proof language with Agda-like syntax. This page is enough to read them, not to write them (for that, see `.claude/skills/antt/SKILL.md`).

## Syntax

- `from M use a, b` imports. `◌++◌` names the infix operator `++`. A file sees nothing it does not import.
- `abbrev pub f : A → B → C` declares a public, transparent function. The lines `f x y = ...` below it are its clauses, by pattern matching, tried top to bottom.
- `ℕ` is the natural numbers, where `-` stops at 0 and division by 0 gives 0. A byte is a `ℕ`, and `Bytes = List ℕ`, so nothing in the type says a byte is below 256.
- `[]` is the empty list, `x ∷ xs` adds `x` in front, `[ 1, 2 ]` is a list, `++` appends. Lists of numbers such as `[ 72, 84, 84, 80 ]` are usually ASCII ("HTTP"): decode them.
- `Bool` has `true` and `false`, with `&&`, `||`, `not`, `leb a b` (a ≤ b), `ltb` (a < b), `eqb` (a = b). `cond b x y` is if-then-else. A `Bool` is not a proposition: a spec says `f x ≡ true`.
- `pub record R : Type 0 where` with fields `pub name : T`. `record { name = ...; ... }` builds one and `r.name` reads a field.
- `pub data D : Type 0 where` lists constructors. `Result A E` has `Ok a` and `Err e`. `Option A` has `Some a` and `None`.
- `elim (e) [ p ↦ x | q ↦ y ]` matches `e`. `λ x y. e` is a function.
- `-- ...` is a comment. `-- @req REQ-AREA-NNN` cites a requirement.

## Propositions

A definition whose type ends in `Type 0` is a proposition, which an implementation must prove.

| AnTT | Reads |
|---|---|
| `A × B` | A and B (flat: `A × B × C` is a triple) |
| `(x : A) × P x` | there is an x with P x (the proof supplies x) |
| `(x : A) → P x` | for every x, P x |
| `A → B` | if A then B |
| `A ⊎ B` | A or B |
| `a ≡ b` | a equals b |
| `⊤`, `⊥` | true, false |
| `P → ⊥` | not P |

A proof of `P` is a term of type `P`. `refl` proves `a ≡ a` by computation, so `pub e : f x ≡ y` with `e = refl` checks that `f x` computes to `y`. Files under `proofs/` hold such examples. They show what the author meant, and are worth checking against the source too.

## Traps

These read one way and mean another. For contracts in `.rt` files, Rattle's `rattle/docs/THREAT_MODEL_DETAILS.md`, section "Contracts that mislead", has the full list.

- A contract that is `⊤` for some outcome says nothing about when that outcome may happen. `Decodes _ None = ⊤` lets an implementation return `None` always.
- A clause that holds only on one branch (`result ≡ Some x → ...`) is met by never taking that branch.
- An existential over a record ignores any invariant the code's type has. The invariant has to be stated beside it.
- A premise that can never hold (a `u8` field above 255, an impossible combination of limits) makes the whole claim empty.
- `-` stops at 0, so `a - b < c` may hold because `a < b`. `/` and `%` by 0 give 0.
- In a pattern, a name that is not a constructor in scope binds a variable and matches anything. The compiler refuses this in a function's own clauses when the name is a definition, but not every such case.
- Clauses are tried in order, so a catch-all clause above a specific one hides it.
- A Boolean helper used as `f x ≡ true` in one place and `f x ≡ false` in another must be right on both sides: check the inputs where it returns `false` too.

## Checking a hypothesis

The surest way to know what a definition does on an input is to state it as an example and let the checker compute it:

```antt
pub probe : framing (request 1 0 [ field transfer_encoding chunked_coding ]) ≡ Ok chunked
probe = refl
```

Add it to a scratch copy of the package, or to `proofs/` temporarily and then restore the file exactly, and run `bazel run //<package>:<crate>.dev` from the repository root. If it is refused, the error shows what the left side computes to.
