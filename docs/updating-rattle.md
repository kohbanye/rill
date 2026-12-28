# Taking in Rattle's fixes

A mistake in Rattle can make a proof of Rill worthless, or a right program into a wrong executable. This page says how a fix gets from Rattle to the servers that are built with Rill (REQ-REL-002). Rattle is pinned: the submodule `third_party/rattle` names one commit, and `tools/ci/rattle-toolchain.env` the compiler built from it, by its hash. Nothing changes either but a pull request.

## Finding out

At the pinned commit, Rattle has no page on security, and its repository has no releases, tags or advisories. So a fix may come as an ordinary commit that nobody announces, and a maintainer has to look:

- once a month,
- before each release of Rill, and
- at once when they hear of a mistake in Rattle, from whatever source.

```sh
git -C third_party/rattle fetch https://github.com/anthropics/rattle.git main
git -C third_party/rattle diff --stat HEAD FETCH_HEAD
git -C third_party/rattle diff HEAD FETCH_HEAD -- rattle/docs antt/docs
```

The submodule is a shallow clone, so this compares two states and not the commits between them, whose messages are on GitHub. Read what changed in the pages that [rattle-issues.md](rattle-issues.md) names as its sources. A fix can be missing there, so look through the changes of these folders too:

| Folder | A mistake there can mean |
|---|---|
| `antt/` | A false statement was accepted as proved |
| `rattle/compiler/`, `rattle/logic/` | A contract says something else than it reads, or the executable does something else than the source |
| `rattle/library/` | A contract that Rill relies on is wrong or says less than it seems to |
| `rattle/bazel/` | A build was reported as verified without all of its proofs |
| `x86-model/` | The machine or the kernel does something that the model leaves out |

## Judging it

For each fix, answer in the pull request, or in an issue if there is none yet:

1. Can the mistake affect Rill? Look for what it needs, such as a feature of the language, in `packages/`, and in `examples/` and `templates/`, which people copy.
2. If so, is a statement of Rill false, or only its proof in doubt? Try to write a program that shows the mistake with the pinned compiler.
3. Can a client of a server make use of it?

| The mistake | What to do |
|---|---|
| A client can make use of it, or a statement about a released version is false | Start at once. Until the fix is in, say in the notes of each release that has it what is wrong and how to avoid it. If we found it ourselves, ask Rattle's authors first how they want to be told, without the details in public. |
| It can affect Rill, but nothing false is known | Take the fix in before the next release. |
| It can't affect Rill | Take it in with the next update. |

If in doubt between two rows, take the upper one. If the fix can't be taken in soon, such as because a proof no longer goes through, change Rill so that it doesn't need what is broken, or withdraw the claim in [trust-model.md](trust-model.md). Don't patch the submodule: its commit has to be one that Rattle published.

## Taking it in

One pull request does all of this, and nothing else:

1. Move `third_party/rattle` to the new commit, and compare `MODULE.bazel` with Rattle's: it repeats the version of `rules_rust` and the Rust toolchain.
2. Build and pin the compiler as in [development.md](development.md#the-pinned-compiler). `bootstrap.sh` ends with an error unless its last two stages gave the same bytes. Keep the earlier release of the compiler, since earlier commits name it.
3. Run `bazel build //...` and `bazel test //...`. If a proof fails, find out why before you repair it: the fix may have shown that the statement was false. A specification or a public contract that has to change is reviewed like any other change of one.
4. Run `python3 tools/ci/wrong_versions.py`. It tells whether proofs still refuse what they should. If only the wording of the errors changed, record them again with `--record`, and read them.
5. Go through [rattle-issues.md](rattle-issues.md) again, and name the new commit there. A risk that was accepted for the earlier commit stays accepted only if its text still holds.
6. Read the changes of Rattle's skills, which `.claude/skills` links to.
7. Let CI pass. It builds without the caches of the earlier compiler, since their key has the hash of `rattle-toolchain.env`.

Plan a day for it: the bootstrap alone takes four to six hours on 12 cores.

## Passing it on

A fix reaches a server only when its executable is built again. So if a released version is affected, make a new release of Rill as in [releasing.md](releasing.md), whose notes say what was wrong, which versions have it, and that applications have to be built again.

A repository made by `tools/rill new --repository` has Rill as a submodule, and gets Rattle and the hash of its compiler from there. Its owner moves that submodule to the new release, runs `tools/rill verify`, and deploys what it builds. Nothing tells them to, so they have to watch Rill's releases.
