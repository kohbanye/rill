# Versions

Nothing is released yet, so nothing here has been promised so far. This page says how versions count from v1.0.0 on (REQ-NFR-009).

Rill has two numbers for the whole repository, since an application takes all of it at one commit:

| | Written | Covers |
|---|---|---|
| API | The tag, such as `v1.2.3`, by [Semantic Versioning](https://semver.org/spec/v2.0.0.html) | The public names and types in `packages/*/src`, and the settings and commands that these documents describe |
| Specifications | `specifications` in [`specification-version.json`](../specification-version.json), such as `1.2` | The public contracts in `packages/*/src`, `packages/*/specs`, and the statements of public lemmas in `packages/*/lemmas` |

`build-info.txt` of a release names the version of the specifications next to the commit.

## What is compatible

A change of a specification is compatible if whoever relied on the old statement still has it. Then the second number of the specifications goes up. Which statement has to imply which depends on who proves it:

| Statement | Compatible if |
|---|---|
| `ensures` or `always` of a function that applications call, what a program is said to do, or a lemma's conclusion | the new one implies the old one |
| `requires` of such a function, or a lemma's premise | the old one implies the new one |
| A clause of a trait's method that applications implement | it is unchanged, or new with a default that asks nothing. A stronger one breaks who implements the method, and a weaker one breaks who calls it |
| A new name | always, though it can clash with one of an application that imports everything |

Any other change is breaking, such as removing or renaming a definition. Then the first number of the specifications goes up, and so does that of the API, since the proofs of applications cite contracts. The API can also break while the specifications don't, for instance when only a function's name changes. What counts as breaking for the API follows [Cargo's page on compatibility](https://doc.rust-lang.org/cargo/reference/semver.html).

Compatible is said of statements, not of proofs. A proof that unfolds a definition, or that a tactic found, may need repair after a compatible change. The release notes say which definitions changed.

## The lemma

A compatible change of a statement keeps the old one, as it was in the last release, in `lemmas/` of its package, together with a lemma that what was promised still holds. The file is named after the release, such as `Since_1_0.antt`. A statement that is only added needs none.

[`tests/pauses`](../tests/pauses) is a made example. The function there first promised a pause of 60 seconds at most, after fewer than 10 failures. Now it promises 30 at most, after any number. `lemmas/Since_1_0.antt` has the first contract, and proves that today's keeps it. If the contract became weaker than that, the build would fail.

With the first release after v1.0.0 comes a check in `tools/ci` that compares the contracts and specifications with those of the last tag, and asks for such a lemma or a new first number where a text changed. Whether a change is compatible is for the lemma to prove and for the review to judge. Until that check exists, only the review of a pull request sees to this rule.
