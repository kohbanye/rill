---
name: spec-review
description: Have a fresh subagent review formal specifications (`specs/`, public contracts) against their sources (RFCs, standards, docs/requirements.md) before any implementation or proof is written. Use after writing or changing a spec, when asked to review a spec, or before a spec PR is merged.
---

# Reviewing a specification against its sources

A proof only shows that code meets its spec. If the spec drifts from the RFC or the requirement it claims to state, the proof still passes. So every spec is reviewed when it is written, before code depends on it, by a reviewer that has not seen how it was written.

## When

- After writing or changing anything under `specs/`, or a public contract in `src/`.
- Before asking a person to approve a spec PR (REQ-PROC-003): the review informs that approval, it does not replace it.

## Steps

1. **Collect the scope.** List the spec files, the requirement IDs they cite (`@req`), and every external source those requirements or the spec name: RFC numbers and sections, other standards, earlier specs that this one builds on.
2. **Launch one fresh subagent** (`general-purpose`, in the background), never a fork. Fill in [brief.md](brief.md) and send it as the whole prompt. Do not add your own reasoning, the design choices you made, or what you think is wrong: an anchored reviewer confirms what it is told. State only facts it cannot find by itself, such as which choices are deliberate requirements in `docs/requirements.md`.
3. **Check each finding before you pass it on.** Open the cited RFC section and the spec line. Mark each finding as confirmed, wrong (with why), or a matter of judgement. A reviewer can be confidently wrong.
4. **Report to the user**, most severe first, grouped as:
   - errors: the spec contradicts its source or its requirement;
   - gaps: the source requires something that no spec states;
   - deviations: deliberate strictness or looseness, with whether it is safe;
   - weak or unsatisfiable contracts: a trivial implementation would pass, or no implementation could;
   - nits.
   For each, propose a fix, and say which fixes change `docs/requirements.md`. Those need the user's decision.
5. **After fixing**, add an example to `proofs/` for each confirmed finding where one can be stated, so the rule stays pinned. If the fixes were large, run the review again with a fresh subagent.

## What a good review covers

The brief lists these; keep them when you adapt it.

- **Fidelity**: every ABNF rule, MUST and MUST NOT of the cited source sections is accepted, rejected or deliberately deviated from, with the rule cited. Read the source itself, never recall it.
- **Coverage**: every cited requirement is fully stated, and every MUST in the sections the spec covers belongs to some requirement.
- **Strength**: for each contract, try to write the laziest implementation that meets it (always reject, always wait, always pick one error). If it passes, the contract is too weak.
- **Consistency**: no contract is unsatisfiable; encodings that must be unique are; limits use the same bounds everywhere.
- **Meaning**: names say what definitions do; byte ranges, off-by-one bounds, partial functions used outside their domain.
- **Security**: for protocols, any input two conforming parties could read differently (smuggling, desync, canonicalisation).
