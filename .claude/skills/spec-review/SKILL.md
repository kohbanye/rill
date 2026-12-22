---
name: spec-review
description: Review formal specifications (`specs/*.antt`, public contracts in `.rt`) against what they claim to state — RFCs and other standards, `docs/requirements.md`, or requirements given in prose — by briefing a fresh subagent and checking its findings. Use whenever a spec has just been written or changed and before code or proofs are written against it, when asked to review, audit or sanity-check a spec, to compare a spec with an RFC, or before a spec PR is merged — even if the request only says "check the specs" or "is this spec right".
---

# Reviewing a specification against its sources

A verified build proves that code meets its spec, and nothing more. If the spec drifts from the RFC or requirement it claims to state, every later proof still passes, and the bug ships with a certificate. So review a spec as soon as it is written, before code depends on it, and have the review done by an agent that did not write it.

You orchestrate; a fresh subagent reviews. The subagent is fresh so that it reads the spec as a stranger would, not as its author meant it. Your job is to brief it without steering it, and then to check what it says.

## 1. Collect the scope

- The spec files under review, and the earlier specs they import.
- The requirement IDs they cite (`-- @req REQ-...`), with the requirement text from `docs/requirements.md`, or the prose requirements the user gave.
- Every source those requirements or the spec name: RFC numbers and sections, other standards, URLs. If a requirement says "the ABNF of RFC 9112", list the sections that hold that ABNF.
- Which choices are deliberate and recorded (a requirement that says "stricter than the RFC"), so the reviewer can tell a recorded decision from an accident. A recorded choice may still be questioned.
- Where the files are: a branch, a PR, a commit, or a directory.

## 2. Brief a fresh subagent

Fill in [references/brief.md](references/brief.md) and send it as the whole prompt of one `general-purpose` subagent, in the background. Not a fork: a fork inherits this conversation, which is what you are trying to keep out.

Keep your own view out of the brief. Do not list the defects you suspect, the design you intended, or the trade-offs you weighed: a reviewer told where to look confirms it and stops looking elsewhere. Give facts it cannot find by itself (paths, sources, recorded decisions) and nothing else.

- Keep the author's reasoning out of reach, not only out of the brief. A reviewer will open design notes, drafts or PR discussion that sit beside the spec. Name such files in the brief as ones not to read, or give it a folder that holds only the spec.
- Do not point at areas you doubt. If you list areas to cover, list every part of the spec, so the list carries no hint.

Keep the review read-only, and keep Bazel builds to one at a time across all agents on this machine (threads are limited). The brief says both.

## 3. Check every finding

A reviewer can be confidently wrong, and an RFC quoted from memory is often slightly off. For each finding:

- open the cited source section and the spec line yourself;
- if it claims an input is accepted or rejected, evaluate the definition on that input (an example proved by `refl` is the surest way);
- mark it **confirmed**, **refuted** (with the reason), or **judgement** (correct facts, but whether to change is a choice).

Drop refuted findings from the report to the user, or list them briefly as refuted so the user sees they were considered.

## 4. Report

Lead with the verdict in one sentence: whether the spec can be built on as is. Then list confirmed and judgement findings, most severe first:

| Level | Meaning |
|---|---|
| P0 | The spec contradicts a MUST of its source or a requirement, or lets two conforming parties read the same input differently (smuggling, desync). |
| P1 | A contract is too weak (a lazy or wrong implementation proves it) or cannot be met; a requirement is not stated at all. |
| P2 | A SHOULD is not followed without a recorded reason; a deviation that is safe but undocumented; a missing limit. |
| P3 | Names, imports, examples, readability. |

For each: what is wrong, the source with a short quote, a concrete input, and a proposed fix. Say which fixes would change `docs/requirements.md`: those are the user's decision, so ask before making them. If nothing survives checking, say "No findings" and what was covered; do not pad the report.

## 5. After fixing

Pin every confirmed finding with an example in `proofs/` that fails on the old spec and passes on the new one, so the rule cannot drift back. Break one on purpose to see the build refuse it. If the fixes were large, review again with a new subagent, which has not seen the first review.

## Why each check exists

The brief asks the reviewer for six things. When you adapt it to an unusual spec, keep the reason in mind rather than the wording:

- **Fidelity**: the spec is a translation of a source. Every ABNF rule and every MUST of the cited sections should be accepted, rejected or deliberately departed from, and the reviewer must read the source itself, because memory of RFCs is unreliable on exactly the details that matter.
- **Coverage**: a requirement that no spec states is never proved. A MUST that no requirement mentions is a gap in the requirements.
- **Strength**: the most common failure. A contract that only constrains the happy path lets an implementation that always rejects, always waits, or always reports the same error prove it. Asking "what is the laziest implementation that passes?" finds these.
- **Consistency**: a contract that cannot be met makes the implementation impossible, and one that is vacuous makes it trivial. Uniqueness of encodings and agreement of bounds are where this hides.
- **Meaning**: AnTT can read differently than it looks. [references/reading-antt.md](references/reading-antt.md) lists the traps, from Rattle's threat model.
- **Security**: for protocols, the question is not "does it follow the RFC" but "can two conforming parties disagree".
