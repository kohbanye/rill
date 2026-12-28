# Working with Rill

Rill is written in Rattle, whose contracts and proofs are in AnTT. Neither is Rust, Lean or Agda.

| To write | Read first |
|---|---|
| Rattle code, contracts or proofs (`.rt`, `specs/`, `proofs/`) | `.claude/skills/rattle/SKILL.md` |
| AnTT definitions or proofs (`.antt`) | `.claude/skills/antt/SKILL.md` |
| A web handler of an application | `.claude/skills/rill-handler/SKILL.md` |
| Anything else | `docs/architecture.md`, `docs/development.md` |

- Rattle is the pinned submodule `third_party/rattle`; its Bazel module is the `rattle/` folder. The skills above link into it.
- The compiler is `third_party/rattle/rattle/build/rattle`. Building it takes hours, so check that it exists first.
- After writing or changing a specification, review it with `.claude/skills/spec-review/SKILL.md` before writing code against it.
- Requirements are in `docs/requirements.md`. Cite them with `@req REQ-AREA-NNN` in specifications, contracts and tests.
- Everything in the repository is in English. Write code that needs no comments; comment only what the code cannot say.

## Pull requests

- A pull request is reviewed by Codex (`codex review`, and an adversarial review for specifications and contracts) against its base branch. It is merged once that review finds nothing left to fix and CI passes.
- Fix what the review finds and review again. Record a finding that is left for later as an open item in the pull request.
- Squash and merge, one pull request at a time: `main` takes a branch only if it is up to date. When a stacked pull request's base is merged, rebase the next one onto `main`, without the commits of its base, and retarget it.
