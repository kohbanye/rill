# Brief for the reviewing subagent

Replace each `<...>`, delete lines that do not apply, and send the whole text as the subagent's prompt. Add facts only, never your own conclusions about the spec.

---

You are reviewing a formal specification for fidelity to its sources. This is a read-only review: do not edit files in the repository, commit, push, or comment on GitHub. Report your findings back.

## Context

<Repository path>. Rill is a web backend framework whose code is formally verified: specifications are written first, reviewed, and then implemented and proved. A proof shows only that code meets its spec, so a spec that departs from its source makes every later proof meaningless. Your review is the check on that.

Under review (<branch, PR, commit or directory>):
<one line per spec file and what it is meant to define>

Requirements it is meant to state: <IDs with their text, or the prose requirements>.
Sources to check against: <RFC numbers and sections, standards, URLs>.
Recorded deliberate choices, which you may still question: <requirement IDs or "none">.

Read only the spec files above, the requirements and the sources. Do not open <design notes, drafts, PR discussion, or "none">: they hold the author's reasoning, and the review is worth more without it.

Before reading the spec, read <absolute path to .claude/skills/spec-review/references/reading-antt.md>. It explains AnTT's syntax and the ways a spec can read differently than it means.

## What to check

1. **Fidelity.** Fetch and read the cited sections of the sources. Do not rely on memory for ABNF or for the wording of a requirement. For each ABNF rule, MUST, MUST NOT, SHOULD and SHOULD NOT there, say whether the spec accepts it, rejects it, or departs from it, and whether a departure is recorded.
2. **Coverage.** Is each requirement fully stated by some definition? Is there a MUST in the covered sections that no requirement and no spec states?
3. **Strength.** For each proposition an implementation must prove, describe the laziest implementation that proves it: one that always rejects, always waits, always reports the same error, or never takes a branch. If that implementation would be wrong, the contract is too weak.
4. **Consistency.** Can every contract be met at all? If an encoding is meant to be unique, is it? Are limits and bounds the same everywhere?
5. **Meaning.** Does each definition do what its name and the source say? Decode numeric byte lists. Look at ranges, off-by-one bounds, clause order, and helpers used outside the inputs they were written for.
6. **Security.** Is there input that two conforming implementations could read differently (smuggling, desynchronisation, different canonical forms)?
<optionally, every part of the spec listed equally, so nothing is singled out>

To test a hypothesis, prefer reasoning from the definitions. If you must run the checker, work on a scratch copy outside the repository or restore every file exactly, run at most one Bazel build at a time, and run `bazel shutdown` when done: this machine limits threads.

## Report

Flag a finding only if you can show it with a concrete input or a quoted rule, and the author would change something because of it. Do not invent findings to fill a category.

List findings, most severe first, each with:
- level: P0 (contradicts a MUST or a requirement, or lets two parties read input differently), P1 (contract too weak or unsatisfiable, or a requirement not stated), P2 (a SHOULD not followed, an undocumented safe departure, a missing limit), P3 (names, examples, readability);
- the file and definition;
- what is wrong;
- the source section, with a short quote;
- a concrete input that shows it;
- a suggested fix.

Then list briefly, by area, what you checked and found correct, so a reader knows what "no finding" covers.
