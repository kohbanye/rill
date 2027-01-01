# Versions

Nothing is released yet, so nothing here has been promised so far. The first release is v0.1.0, and the specifications get the version `0.1` with it. A version that begins with 0 promises no compatibility, so v0.1.0 may be followed by breaking changes. The promises of this page begin with v1.0.0, where the specifications get the version `1.0` (REQ-NFR-009).

Rill has two numbers for the whole repository, since an application takes all of it at one commit:

| | Written | Covers |
|---|---|---|
| API | The tag, such as `v1.2.3`, by [Semantic Versioning](https://semver.org/spec/v2.0.0.html) | The public names and types in `packages/*/src`, and the settings and commands that these documents describe |
| Specifications | `specifications` in [`specification-version.json`](../specification-version.json), such as `1.2` | The public contracts in `packages/*/src`, `packages/*/specs`, and the statements of public lemmas in `packages/*/lemmas` |

`build-info.txt` names the version of the specifications next to Rill's commit, for a release of Rill and for one that `tools/rill release` makes of an application.

## What is compatible

A change of a specification is compatible if whoever relied on the old statement still has it. Then the second number of the specifications goes up.

| Changed | Compatible if |
|---|---|
| The contract of a function that applications call | whoever met the old `requires` meets the new one, and then the new `ensures` says at least what the old one said: `old_requires → new_requires × (new_ensures → old_ensures)` |
| What else a contract promises, such as `always`, `canceled`, `total_if` and `panics_only_if`, or a crate for all its functions, such as `#![total]` | for whoever met the old `requires`, it still holds wherever it held before. So a function ends and does not panic in each case in which it did before, and what held at each moment, or of a future that is dropped, still does |
| A lemma | the same holds of its premises and its conclusion |
| A clause of a trait's method that applications both call and implement | the new clause is as the old one, or computes to the same. A stronger `requires` or a weaker `ensures` breaks those who call the method, and a weaker `requires` or a stronger `ensures` those who implement it. The clauses of the second row count here as well |
| A definition | the changes of all statements of Rill that use it are compatible. If applications are meant to use it in statements of their own, they can do so in any way, also by taking a part of it such as `.0`. So it has to stay as it was, or compute to the same. That it is equivalent is not enough |
| Something new | nothing that exists changes by it, as with a new function, lemma or definition. A new constructor, a new field or a new member of a trait changes what exists. Such a member is compatible only if it has a default with which each implementation of before still holds, and with which generic functions still promise what they did |

Any other change is breaking, such as removing or renaming a definition. So is one after which a name no longer fits where it was used, even if the table allows it. For instance, a function that gets its first `requires` is no longer `Unconditional`, so it can't be passed where that is asked for, even if the clause always holds. Then the first number of the specifications goes up, and so does that of the API, since the proofs of applications cite contracts. The API can also break while the specifications don't, for instance when only a function's name changes.

What breaks the API follows [Cargo's page on compatibility](https://doc.rust-lang.org/cargo/reference/semver.html) as far as it is about libraries. For settings and commands the rule is Rill's own: what a document describes goes on working as described. As on Cargo's page, a new name counts as compatible though it can clash with one that an application has.

For functions, compatible means compatible for those who call them as the old `requires` allows and rely on what the contract promises of such a call. It covers no other statement about a function. One is what the `ensures` says of arguments that the old `requires` refuses, another that a pause of 45 seconds would be allowed. Such statements can be made of a function that is passed as a value, whose clauses are `Fn.pre` and `Fn.post` there, each for itself. A compatible change can make one false, so an application that has one has to look at it again after each change of the contract.

Compatible is said of statements, not of proofs. A proof that unfolds a definition, or that a tactic found, may need repair after a compatible change. The release notes say which definitions changed.

## The lemma

A compatible change of a statement keeps the old one, as it was in the last release, in `lemmas/` of its package, together with a lemma of the form above, for each clause that changed. The file is named after the release, such as `Since_1_0.antt`. Such a lemma is about definitions, and a function could stop using them. So for a function's contract, a crate in `tests/` has a caller with the whole old contract, also with what no lemma can say, such as that the function ends. The caller does nothing but call the function. Something that is only added needs neither.

[`tests/pauses`](../tests/pauses) is a made example. The function there first promised a pause of 60 seconds at most, after fewer than 10 failures. Now it promises 30 at most, after any number. `lemmas/Since_1_0.antt` has the first contract, and proves that today's keeps it. [`tests/pauses_caller`](../tests/pauses_caller) is the caller. The build fails if the definitions promise less than the first contract, and also if the contract of `pause` does.

With the first release after v1.0.0 comes a check in `tools/ci` that compares the contracts and specifications with those of the last tag, and asks for such a lemma or a new first number where a text changed. Whether a change is compatible is for the lemma to prove and for the review to judge. Until that check exists, only the review of a pull request sees to this rule.
