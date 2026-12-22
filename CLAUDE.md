# Working with Rill

Rill is written in Rattle, whose contracts and proofs are in AnTT. Neither is Rust, Lean or Agda.

| To write | Read first |
|---|---|
| Rattle code, contracts or proofs (`.rt`, `specs/`, `proofs/`) | `.claude/skills/rattle/SKILL.md` |
| AnTT definitions or proofs (`.antt`) | `.claude/skills/antt/SKILL.md` |
| Anything else | `docs/architecture.md`, `docs/development.md` |

- Rattle is the pinned submodule `third_party/rattle`; its Bazel module is the `rattle/` folder. The skills above link into it.
- The compiler is `third_party/rattle/rattle/build/rattle`. Building it takes hours, so check that it exists first.
- After writing or changing a specification, review it with `.claude/skills/spec-review/SKILL.md` before writing code against it.
- Requirements are in `docs/requirements.md`. Cite them with `@req REQ-AREA-NNN` in specifications, contracts and tests.
- Everything in the repository is in English. Write code that needs no comments; comment only what the code cannot say.
