# Taking in Rattle's fixes

A mistake in Rattle can make a proof of Rill worthless, or a right program into a wrong executable. This page says how a fix gets from Rattle to the servers that are built with Rill (REQ-REL-002). Rattle is pinned: the submodule `third_party/rattle` names one commit, and `tools/ci/rattle-toolchain.env` the compiler built from it, by its hash. Nothing changes either but a pull request.

## Finding out

At the pinned commit, Rattle has no page on security, and its repository has no releases, tags or advisories. So a fix may come as an ordinary commit that nobody announces, and a maintainer has to look:

- once a month,
- before each release of Rill, and
- at once when they hear of a mistake in Rattle, from whatever source.

```sh
(
set -e
git submodule update --init third_party/rattle
pinned=$(git rev-parse HEAD:third_party/rattle)
git -C third_party/rattle fetch https://github.com/anthropics/rattle.git main
git -C third_party/rattle diff --name-status "$pinned" FETCH_HEAD
git -C third_party/rattle diff "$pinned" FETCH_HEAD -- rattle/docs antt/docs
)
```

This compares with what the commit of Rill that is checked out pins, whatever the submodule has at the moment. Before a release, that is the commit to be released. The submodule is a shallow clone, so the commits between the two and their messages are on GitHub.

Read what changed in the pages that [rattle-issues.md](rattle-issues.md) names as its sources. A fix can be missing there, so look at every changed path of the first list, too. Leave one out only if neither Rill nor an application can build with it or rely on it. An application may use libraries of Rattle that Rill doesn't, such as those in `rattle/examples/`. A mistake in these can mean:

| Path in Rattle | What a mistake can mean |
|---|---|
| `antt/` | A false statement was accepted as proved |
| `rattle/compiler/`, `rattle/logic/` | A contract says something else than it reads, or the executable does something else than the source |
| `rattle/bootstrap.sh`, `rattle/bootstrap/`, `rattle/reference/` | The compiler that we built isn't the one that its source describes |
| `rattle/library/` | A contract that Rill relies on is wrong or says less than it seems to |
| `rattle/bazel/`, `MODULE.bazel` | A build was reported as verified without all of its proofs, or used other tools |
| `x86-model/` | The machine or the kernel does something that the model leaves out |
| `rattle/third_party/`, `antt/third_party/` | Any of the above: files of the other folders are symbolic links into these, so a change here doesn't show there |

## Judging it

If the mistake isn't public yet, whoever found it, judge it in private: write nothing of it in an issue, a pull request, a commit or a release until those who reported it and Rattle's authors agree. Ask the authors first how they want to be told. Otherwise write the answers in the pull request, or in an issue if there is none yet. For each fix, ask:

1. Can the mistake affect Rill or an application? Look for what it needs, such as a feature of the language, in `packages/`, `examples/` and `templates/`. If it isn't there, ask whether an application could have it: applications are built and checked with the same compiler, may use all of the language that `tools/rill verify` lets through, and we don't see their code. Look in Rattle's own library, compiler and build rules, too: Rill's programs contain or come from these, and they may use what `policy.py` forbids in Rill, such as code without a proof.
2. If so, is a statement of Rill or of an application false, or only its proof in doubt? Try to write a program that shows the mistake with the pinned compiler.
3. Can a client of a server make use of it?

| The mistake | What to do |
|---|---|
| A client can make use of it, or a statement about a released version is false | Start at once. Until the fix is in, say in the notes of each release that has it what is wrong and how to avoid it. |
| It can affect Rill, but nothing false is known | Take the fix in before the next release. |
| It can affect applications only | Do the same, and say in the notes of that release what in an application's code is affected. Start at once if such code would be proved although it is wrong. |
| It can affect neither | Take it in with the next update. |

If in doubt between two rows, take the upper one. If the fix can't be taken in soon, such as because a proof no longer goes through, change Rill so that it doesn't need what is broken, or withdraw the claim in [trust-model.md](trust-model.md). Don't patch the submodule: its commit has to be one that Rattle published.

## Taking it in

One pull request does all of this, and nothing else:

1. Move `third_party/rattle` to the new commit, and compare `MODULE.bazel` with Rattle's: it repeats the version of `rules_rust` and the Rust toolchain.
2. Build and pin the compiler as in [development.md](development.md#the-pinned-compiler). `bootstrap.sh` ends with an error unless its last two stages gave the same bytes. Set all three values in `tools/ci/rattle-toolchain.env` anew: `RATTLE_COMMIT`, `RATTLE_RELEASE` and `RATTLE_SHA256`. The hash is that of the executable that you built, which can be the same as before. Keep the earlier release of the compiler, since earlier commits name it. Then run `tools/ci/install-rattle.sh` in a fresh clone with its submodules, which tries the three together.
3. If there is a program that shows the mistake, try it with the new Rattle: the rest of these steps may never meet the mistake. Then run `bazel build //...` and `bazel test //...`. If a proof fails, find out why before you repair it: the fix may have shown that the statement was false. A specification or a public contract that has to change is reviewed like any other change of one.
4. Run `python3 tools/ci/wrong_versions.py`. It tells whether proofs still refuse what they should. If only the wording of the errors changed, record them again with `--record`, and read them.
5. Go through [rattle-issues.md](rattle-issues.md) again, and name the new commit there. A risk that was accepted for the earlier commit stays accepted only if its text still holds.
6. Read the changes of Rattle's skills, which `.claude/skills` links to.
7. Let CI pass. It builds without the caches of the earlier compiler, since their key has the hash of `rattle-toolchain.env`.

Plan a day for it: the bootstrap alone takes four to six hours on 12 cores.

## Passing it on

A fix reaches a server only when its executable is built again. So if a released version, or an application that was built with one, can be affected, make a new release of Rill as in [releasing.md](releasing.md), whose notes say what was wrong, which versions have it, and that applications have to be built again.

A repository made by `tools/rill new --repository` has Rill as a submodule, and gets Rattle and the hash of its compiler from there. Nothing tells its owner of a fix, so they have to watch Rill's releases. To take one in, they work in the root of their repository:

1. Check the new release out in `rill/`, and then its Rattle with `git -C rill submodule update --init --recursive`. The first doesn't do the second.
2. Install the compiler that it pins, with `rill/tools/ci/install-rattle.sh`.
3. Add the line `common --override_module=rattle=` at the end of `user.bazelrc`. It takes back a line that `tools/rill new` may have put there, which names the Rattle of another checkout, with the mistake.
4. Compare the files that started as copies of Rill's, as [development.md](development.md#in-a-repository-of-its-own) says.
5. Run `rill/tools/rill verify`, and commit.
6. Run `rill/tools/rill release NAME FOLDER`, and deploy the executable from that folder. It is built afresh, and comes with the evidence of what built it, which the one of `verify` doesn't.
