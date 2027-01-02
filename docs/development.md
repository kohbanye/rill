# Development

## Workflow

Rill is built specification first.

| Step | Written by | What | Gate |
|---|---|---|---|
| 1. Requirement | A person | A row in [requirements.md](requirements.md) | The maintainer's approval |
| 2. Specification | A person or AI, approved by a person | `specs/*.antt` and public contracts, citing requirements with `@req REQ-AREA-NNN` | The maintainer's approval, traceability check |
| 3. Implementation and proof | A person or AI | `src/` bodies and `proofs/` | Local builds may skip proofs |
| 4. Verification | CI | — | `bazel build //...` checks every proof but those of `tests/outside`, which CI checks by itself, and `tests/unfinished`, which has to fail; `bazel test //...` |
| 5. Release | A person, then CI, then a person | — | The checklist in [releasing.md](releasing.md), then an uncached rebuild, `trace.py --strict`, evidence and attestation |

```antt
-- @req REQ-HTTP-004
abbrev pub Smuggles : RequestHead → Type
```

## Setup

```sh
git clone --recurse-submodules https://github.com/kohbanye/rill
cd rill/third_party/rattle/rattle && ./bootstrap.sh
```

`bootstrap.sh` builds the Rattle compiler into `third_party/rattle/rattle/build/rattle`. It takes four to six hours on 12 cores and needs 32 GiB of memory; see Rattle's README for its other requirements. Then, from the repository root:

```sh
bazel build //examples/hello
```

Machine-specific Bazel options, such as `--output_user_root` or `--jobs`, go in `user.bazelrc`, which is not checked in.

## Applications

`tools/rill` makes and verifies applications in `apps/` (REQ-DX-003). `tools/rill new NAME` copies `templates/service`. `tools/rill verify NAME`, or without a name for all in `apps/`,

1. looks for what `policy.py` refuses in our own code, such as `proved = False`, an axiom, `unconfined` or a `#[test]` that nothing runs, in the packages of the application and those of this checkout that it is built from
2. builds everything in its folder with its proofs, also if `user.bazelrc` turns these off, and runs the tests that have their rule there. Each `#[test]` in its sources has to pass
3. checks in Bazel's report on this build that it made the program `NAME`, which is the one that the proofs are of, and that it lists no axioms

`verify` names what it finds, and ends with status 0 only if all this holds and no file changed meanwhile. It is made to find mistakes, and not to withstand someone who sets out to deceive it. It can't tell whether the contract of `main` says what you want.

While you work on the code, `tools/rill run NAME` builds the application in seconds without any proof, as the next section says, and runs it until Ctrl-C. It removes the program then, and only what Bazel built of the libraries stays.

`tools/rill release NAME FOLDER` verifies an application for others to use, and leaves its executable in a new folder, with the evidence that `release.yml` collects for our examples (REQ-VER-010): the hashes, the log of the build, the axioms, and the commits of this checkout and of Rattle. It publishes nothing. It builds a fresh clone of the commit that is checked out, with the pinned Rattle and without your settings or anything built before, so it downloads the toolchain again and takes some minutes. `--jobs` limits how much runs at once. It refuses a checkout with changes that aren't committed. The log names folders of your machine: read it before you publish it. To try all this, use `--rehearsal`, which builds in this checkout, with your settings and what is built already, and marks the result as no release.

### In a repository of its own

`tools/rill new NAME --repository FOLDER` makes a Git repository in a new folder, with the application in `apps/`, and Rill as the submodule `rill`, at the commit that is checked out here. Commit its files yourself, after the first `verify`. There, `rill/tools/rill` works on the `apps/` of that repository, with the same commands:

- `verify` checks the application, and what it uses of Rill, by the same rules. `packages/` of that repository may hold libraries of its own, for which only the rule on layers doesn't hold, since `tools/ci/policy.json` lists those of Rill.
- `release` clones that repository and its Rill, and records the commits of both.

`verify` runs only the tests that have their `rattle_test` in `apps/`, and names the other packages of that repository that have some.

`.github/workflows/verify.yml` of the new repository runs `verify` on GitHub, for each pull request and each push to its first branch. It installs the compiler that its Rill pins, so nothing is bootstrapped there. It also fails, and says what to do, if the commit lacks what Bazel makes or changes. That is `MODULE.bazel.lock`, after a change of the dependencies: `verify` in your checkout brings it up to date. Its token can only read. Only pushes write its cache, which a run without one, such as the first, has to do without: that one checks the proofs of what the application uses of Rill, too. Its actions are pinned to commits, and nobody but you updates them. `tools/rill` writes the file only once, so compare it with `templates/repository` when you take a newer Rill.

**GitHub's standard runner for a private repository is too small for this.** The first `verify` checks the proofs of Rattle's own library, two of which take up to 9 GB of memory each. With 4 processors and 16 GB it takes at most 10.2 GB with Bazel, and up to 21 GB of disk with the cache. The private runner has 8 GB, and had 13 GB free on 2026-12-28, where a run without the check below ended after 68 minutes without a log. So the workflow first looks for 12 GB of memory and 25 GB of free disk, and otherwise stops within a minute. What helps:

- A public repository. Its standard runners have 4 processors and 16 GB. GitHub [promises only 14 GB of disk](https://docs.github.com/en/actions/reference/runners/github-hosted-runners) for them, too, but the one of Rill's own CI had 85 GiB free on 2026-12-28.
- A [larger runner](https://docs.github.com/en/actions/concepts/runners/larger-runners), which needs a plan for organizations, or a runner of your own that starts afresh for each job: pull requests run their code on it, and the next job would use what they leave in `/mnt/bazel`. Name it as `runs-on` in the workflow. The check doesn't see the limits of a container.
- The variable `VERIFY_ANYWAY` of the repository, set to `true`, if the check is wrong about your runner.

The first `verify` of the application that `new` makes took 12 minutes on 4 processors of a server, and [15 minutes on GitHub](https://github.com/kohbanye/rill/actions/runs/52270767378) on 2026-12-28. The workflow stops after 120 minutes: raise `timeout-minutes` if your applications need more.

`.github/workflows/new-application.yml`, which somebody starts by hand, tries this workflow on GitHub (`tools/ci/new_application.py`). It makes an application with `tools/rill new` on a runner of Rill, clones its repository with all submodules, and runs the commands that it reads from the `verify.yml` there. **It leaves these untested:** the steps that use an action, so GitHub's own checkout, and the cache between two runs, which it restores and saves in none; what starts the workflow, pull requests among others; and the settings of a repository of its own, such as `VERIFY_ANYWAY`.

Standard runners are free for public repositories. A private one [pays for each minute](https://docs.github.com/en/billing/concepts/product-billing/github-actions), rounded up for each job. In December 2026, GitHub Free included $12 a month, which is 2,000 minutes of the standard Linux runner at $0.006. A larger one with 4 processors cost $0.012, for public repositories too. GitHub also drops caches that weren't used for a week, and the next run then checks everything again.

The new repository gets a copy of your `user.bazelrc`, which Git ignores. If the compiler is built in this checkout, that file names it, so keep this checkout. To do without it, run `git submodule update --init --recursive`, build the compiler in `rill/third_party/rattle/rattle` as in [Setup](#setup), and add the line `common --override_module=rattle=` at the end of `user.bazelrc`, which takes back what is named before. Whoever clones the repository gets Rill from GitHub, which has to have the commit. To take a newer Rill, check it out in `rill/`, and compare its `MODULE.bazel`, `.bazelrc` and `.bazelversion` with yours, which started as copies.

## Building without proofs

While you work on the code of a program that isn't in `apps/`, `tools/build-unproved.sh` builds it in seconds, without checking any proof (REQ-DX-005):

```sh
directory=$(mktemp -d)
tools/build-unproved.sh examples/users "$directory/users" && "$directory/users"
```

It still checks types and ownership. Nothing else is guaranteed of the result, not even memory safety, so don't deploy it. A change is merged only with a verified build, which `bazel build //...` runs.

While you work on proofs, `bazel run //packages/web:rill_web.dev` checks what your edits reach and prints the goals that are open. It gives no verdict either.

## CI

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml`, job `policy` | Pull requests and `main` | `tools/ci/trace.py`, `tools/ci/policy.py`, the tests of the scripts in `tools/ci`, and `tests/tool/rill_test.py` |
| `ci.yml`, job `build` | Pull requests and `main` | Verified `bazel build //...` and `bazel test //...` with the pinned compiler, a build without proofs, `tests/tool/verify_test.py`, and `tests/outside` |
| `ci.yml`, jobs `live`, `soak` and `load` | Pull requests and `main` | `tests/live` and `tests/load`, with the servers that `build` made |
| `ci.yml`, jobs `wrong-1` to `wrong-3` | Pull requests and `main` | A third each of `tools/ci/wrong_versions.py` |
| `ci.yml`, job `verify` | Pull requests and `main` | Fails unless all others succeeded. Its name, `Verify (bazel build and test)`, is the one that the settings require |
| `speed.yml` | `main`; by hand | Compares the speed of the servers with that of earlier commits, and only reports it; see [below](#throughput-and-latency) |
| `new-application.yml` | By hand | The commands of the workflow of a new repository; see [above](#in-a-repository-of-its-own) |
| `release.yml` | `v*` tags; by hand for a rehearsal | Uncached verified build and `tools/ci/evidence.py`. For a tag also an attestation and a draft of the release; see [releasing.md](releasing.md) |

Only a run on `main` writes the Bazel cache. GitHub's server sometimes fails to deliver it, so each job that restores it and gets nothing tries once more. `tools/ci/trim-cache.sh` first removes what that run did not use, since the cache would otherwise grow up to the 10 GB that GitHub keeps for a repository.

`tests/live` starts `tests/live/echo_server` and talks to it over TCP. `server_test.py` tests what the proofs leave out, such as that slow clients don't hold up others. `full_test.py` takes all places of a server, and then all its descriptors, and tests what becomes of further clients. `accept_test.py` lets many clients connect at once while others have requests in line; its server always takes port 8080. `unproved_test.py` tests `tools/build-unproved.sh`, also with `tests/unfinished`, whose proof fails on purpose and which `bazel build //...` therefore leaves out. `stop_test.py` sends SIGTERM and SIGINT: under load, while requests wait for the database, a second time, and at moments all over the start. `log_test.py` reads the lines that a server writes about itself, also when nobody reads them, when the reader goes and comes back, and when standard error is closed. `fuzz.py` sends random and damaged requests, and compares the answers with a parser of its own in Python. CI gives it another seed in each run; a failure prints the seed and the bytes. `notice_test.py` tests `examples/notice`, and compares its whole OpenAPI document with one that was checked against the schema of OpenAPI 3.2. If that document changes, check the new one too. With the counts of `examples/notice`, it also sees that the server gives the application no further request of a client that has reset its connection or whose time is up (REQ-HTTP-026), which no proof says of calls that leave no trace. `notes_test.py` tests `examples/notes` with a PostgreSQL server that it starts for itself in a temporary directory, on a free port of 127.0.0.1 and with new passwords. It looks for `initdb` on the path and in `/usr/lib/postgresql`, or in the directory that `POSTGRES_BIN` names. `note_table_test.py` runs `examples/note_table` against tables that do and don't agree with its schema, with a PostgreSQL server of the same kind. `sleep_test.py` tests `tests/sleeping_server`, whose handlers sleep, with and without a PostgreSQL server of its own. `pieces_test.py` tests `tests/pieces_server`, whose replies go in pieces: with clients that read slowly, leave or send the next request early, when the server is told to stop, and with a PostgreSQL server of its own that is slow, stops or is not there. `upload_test.py` sends bodies in pieces to `examples/upload` and to `tests/uploads_server`: whole ones, and ones that are too large, malformed, late or broken off. `import_test.py` tests `tests/imports_server`, whose handlers ask a PostgreSQL server of its own, or reply early, while a body comes in pieces. `deployment_test.py` runs `examples/configured` behind nginx and under systemd, with the settings that [deployment.md](deployment.md) shows. It leaves nginx out if there is none. The part for systemd installs a program and starts it as a service, so it runs only with `--as-root`, which is for a machine that is thrown away, as in CI. Elsewhere `--as-root` is refused unless `--on-a-throwaway-machine` is given too. To run them:

```sh
bazel build //tests/live/echo_server //tests/letters_server //tests/orders_server //tests/timed_server //tests/pieces_server //tests/uploads_server //tests/imports_server //tests/sleeping_server //tests/reader //tests/writer //examples/notes //examples/notice //examples/configured //examples/counter //examples/note_table //examples/upload
python3 tests/live/server_test.py
python3 tests/live/full_test.py
python3 tests/live/unproved_test.py
python3 tests/live/notice_test.py
python3 tests/live/notes_test.py
python3 tests/live/note_table_test.py
python3 tests/live/read_alone_test.py
python3 tests/live/isolation_test.py
python3 tests/live/letters_test.py
python3 tests/live/orders_test.py
python3 tests/live/timed_test.py
python3 tests/live/sleep_test.py
python3 tests/live/accept_test.py
python3 tests/live/pieces_test.py
python3 tests/live/upload_test.py
python3 tests/live/import_test.py
python3 tests/live/stop_test.py
python3 tests/live/log_test.py
python3 tests/live/deployment_test.py
python3 tests/live/fuzz.py --seed 1 --streams 5000
python3 tests/live/soak.py --minutes 3
```

`tests/outside` is a Bazel module of its own, with a program for each library of `packages/` that names no other one, so that Bazel brings only those below it (REQ-NFR-010). `tools/ci/outside.py` builds, checks and runs them, and fails unless each library has exactly one. `bazel build //...` in the root folder leaves it out.

`soak.py` keeps a server busy with 16 clients that stay and others that come, leave early, stall or send what is malformed or too large. It fails if a reply is missing, wrong or out of order, if a client, old or new, waits longer than 1 s in each of three rounds of 10 s in a row, if the `Date` of a reply is more than 3 s before or after the time in which it was made, if descriptors stay open once all clients have left, or if the most memory that it held after a round of the last quarter is 4 MiB above that of the first quarter. It compares a reply's status, its body and whether it closes the connection, but no other field, such as `Content-Type`. With `--notes` the server has 8 connections to the database. Then an insert may be refused with 503 if others ran at the same time, but its note must be in no list and not in the table, and the test fails if fewer than a tenth of the inserts succeed while the server has the database. It prints how many were refused. With `--connections 1` as well, none may be. Once a minute the database ends all connections of the server, and in the middle of the run it restarts, each time while notes wait to be added. From then until the server lists and adds notes again, for which it has 10 s from when the database is back, each request may be refused with 503. A note refused then may be in the table even so, and if it is, later lists must have it. `soak_test.py` tests these rules without a server. CI runs it for 3 minutes for each server, and for 2 with one connection. Before a release, run it for 8 hours, once for each server:

```sh
python3 tests/live/soak.py --minutes 480
python3 tests/live/soak.py --minutes 480 --notes
```

The 8 hours should go past midnight UTC, where the date changes: the last line has the first and the last `Date`. It also prints how long replies took, but sets no targets for latency or throughput. The client is one process on the same machine, so the test says nothing of thousands of clients, of a network, or of how fast the server can be. A leak shows only once it is that large, so a slow one needs a long run.

`trace.py` fails on malformed or duplicate requirement IDs and on `@req` tags that cite malformed or unknown ones. It reports v0.1 proof requirements that no `.rt` or `.antt` file cites yet, whether in a specification, a proof or a test, and those that `tools/ci/partial.json` lists as stated only in part, with what is missing. With `--strict` it fails on both. It also fails if a v0.1 proof requirement that a `.rt` or `.antt` file cites, or any requirement that has a wrong version, has no wrong version in `tools/ci/wrong_versions.json` that counts, unless `without_wrong_version` in `tools/ci/policy.json` gives a reason, and on a reason that isn't needed (REQ-VER-009).

`policy.py` fails on:

| Finding | Requirement |
|---|---|
| A `pub` function in `packages/*/src`, or one of a `pub` trait, without an `ensures`, `always` or `spec` clause, unless `without_contract` in `tools/ci/policy.json` lists it with a reason; or an entry of that list that isn't needed | REQ-VER-001 |
| A public function of `packages/` with a `requires` for which `tools/ci/preconditions.json` names neither a lemma that it can be met nor a reason why there is none; or a clause that isn't the one written there. After a change of a `requires`, see whether the lemma is still about it, and then change the text there. `tools/rill verify` doesn't look for this, so an application needs no such list | REQ-VER-008 |
| A program in `examples/`, `templates/` or `apps/` without an `always` clause on its one `main`, or with `unconfined` in its sources: it would be proved and could still do anything | REQ-APP-002, REQ-APP-003 |
| `proved = False`, `proves_on_build = False`, `unproved` or `unproved_tests` in a `BUILD.bazel`, unless excepted in `tools/ci/policy.json` | REQ-VER-003 |
| `tags` in a `BUILD.bazel`, since `manual` leaves a target out of `bazel build //...`, unless excepted in `tools/ci/policy.json` | REQ-VER-003 |
| An axiom outside the allowlist in `tools/ci/policy.json` | REQ-VER-004 |
| The root of a library in `packages/` without `#![never_panics]` or `#![total]` | REQ-VER-006 |
| `todo!` or `unimplemented!` in such a library | REQ-VER-007 |
| `extern`, but for `extern "Rattle"`, in Rattle code, or foreign code in a `BUILD.bazel` | REQ-VER-012 |
| An `impl` of `Query` with type or const parameters, which would have a text for each instance. It reads the source, so it finds the mistake and not an impl that a macro, a renamed import or the path of another module hides. An `impl` with parameters of another trait of this name needs the trait's module before it, as in `search::Query` | REQ-DB-002 |
| A package that depends on one in its own layer or above, by `layers` in `tools/ci/policy.json` | REQ-NFR-010 |
| Anything in a `BUILD.bazel` but the rules and arguments that `policy.py` lists, written as literals, since it can't be checked for the above | |
| A workflow that uses an action by a tag instead of a commit, an action that isn't one of [GitHub's own](https://github.com/actions), or a runner such as `ubuntu-latest` | REQ-NFR-008 |
| A `ci.yml` without one of the commands that `must_run` of `tools/ci/policy.json` lists, with a condition on one of them, or without the job that fails unless all others succeeded. To add a check, add it to both files | |
| A workflow whose token can do more than read, but for the jobs, permissions and conditions in `may_write` of `tools/ci/policy.json`; or one written in more of YAML than `policy.py` can read | REQ-VER-010 |

`wrong_versions.py` tries the proofs on each wrong version of `tools/ci/wrong_versions.json` (REQ-VER-009). It changes a copy, not the source. It fails if a wrong version is accepted, or if the errors that refuse it are not those of `tools/ci/refusals.txt`. That file holds them whole, but for the facts known at an open goal, and with lines counted from the start of their declaration. Arguments pick versions, as in `tools/ci/wrong_versions.py packages/db`. After a change to a version, or to the code or proofs it meets, `--record` writes the errors found to the file: read them before committing, as each has to follow from what the version does wrong. Choose a version that changes what the code does and keeps its steps: a proof that names a step which is gone fails for that reason alone.

An open goal of a contract counts as evidence that the contract refuses the version. An error in a hand-written proof, which can be in `proofs/`, `lemmas/` or `specs/`, can also mean that only the proof would have to be written anew. So can an open goal of a `prove!`, or of a loop's invariant or measure, which are parts of such a proof. And an error of the compiler in a Rattle source, such as a type that lacks a trait, may have nothing to do with the requirement. If there is nothing but these, the entry says one of the following:

- `case`: one sentence with what the wrong program does and the requirement forbids, or with what the wrong specification says that is false. It needs one of these to show it:
  - `lemma`, the name of a proof that rules it out, such as `packages/server/proofs/Undated.antt, refuses-an-undated-reply`. `policy.py` checks that a build proves it. Prefer this.
  - Values that the error prints, with which a goal fails. Someone has to have read that the program can really come to them, as a tactic also prints impossible ones if it misses a fact.
  - An error of the compiler that is about what the sentence says.
- `uncounted`: that nothing shows it so far. The version is tried all the same, but `trace.py` doesn't count it for its requirement, and lists it. Say it too where a goal of a contract is open, if the program does the same as before, such as one that leaves out a step for ghost state, or if the goal is about something else than the entry says.

Leaving out the hand-written proof as well shows nothing by itself: the goal can stay open for the right version too.

### The pinned compiler

GitHub's runners cannot bootstrap Rattle, so CI uses a compiler built once on a trusted machine:

1. Build it with `bootstrap.sh` at the commit of `third_party/rattle`.
2. Upload `build/rattle` as the asset `rattle` of a release named `rattle-<first 12 digits of the commit>`.
3. Put the commit, the name of the release and the SHA-256 in `tools/ci/rattle-toolchain.env`, in a reviewed pull request.

`tools/ci/install-rattle.sh` checks the submodule's commit and the hash before installing it. Without a pinned hash it installs none, and CI fails, since nothing can be built. It needs no token, since repositories made by `tools/rill new --repository` run it too. **Never delete such a release, or its tag or asset, once a published commit names it**: that commit, and every repository that has it as its submodule, could no longer be built in CI. That compiler is part of the trusted base, so moving the submodule means rebuilding and re-pinning it; [updating-rattle.md](updating-rattle.md) has all the steps.

### Caches

Rattle's threat model forbids sharing AnTT or Bazel caches with untrusted jobs. Only pushes to `main` write the Bazel cache; pull requests only read it, and releases use none.

### Repository settings

`main` takes only squash merges of pull requests that are up to date and pass `Requirements and policy`, `Verify (bazel build and test)` and CodeQL. The maintainer approves changes to requirements and specifications before they are merged; the settings don't require that approval. `.github/CODEOWNERS` covers requirements, `specs/` and `lemmas/`, but not the public contracts in `src/`, so a pull request has to say if it changes one. A contract can cite a constant of the code, as those of `rill-codec` cite `types.json-MAX_DEPTH`. A change to such a constant changes what the contract claims, so it needs the same approval.

## Throughput and latency

`tests/load/measure.py` measures `tests/live/echo_server` and `examples/notes`, the latter with the PostgreSQL server of `tests/live/postgres.py`. It needs a C compiler. To measure this checkout, or to compare a change with the commit that it starts from:

```sh
bazel build //tests/live/echo_server //examples/notes
python3 tests/load/measure.py --output after.json

git worktree add ../rill-before origin/main
git -C ../rill-before submodule update --init
(cd ../rill-before && bazel build //tests/live/echo_server //examples/notes)
python3 tests/load/measure.py ../rill-before . --output both.json
```

The second checkout also needs the compiler, `third_party/rattle/rattle/build/rattle`. `--only "100 rows"` picks cases by their names, and `--cores 2 4 8-11` the processors of the server, of the generator and of the database. The script pins only what it starts itself. It records the commits, the hashes of the programs, the machine, the settings and every run. The commit is that of the checkout, so build the programs right before.

Each case first has every connection ask again as soon as it has its reply, which shows the most that the server does. Then requests come at half and at four fifths of that rate, whatever the server does. With two checkouts, both get the same rates, which are those shares of what the slower one does. Only these runs have latencies, which count from when a request was due: if the server stands still, the requests that it holds up count too. If some requests could not be sent even 5 s after the end, the script says that the server does not keep up, and gives no latencies. If all were answered, but fewer than 98% before the end, it says how many: the server was too slow, or stood still near the end, or its latency is long beside the run. A wrong or missing reply ends the script with an error.

To read the results:

- Figures hold only for the machine and the conditions that are printed with them. Server and client are on one machine, so they say nothing of a network.
- The first figure is the median of the runs, and those in brackets are the lowest and the highest.
- `reference.c` answers as the echo server does, but trusts its client and proves nothing. What it does is about the most that the generator can measure. A server that comes close to it may be faster than the figure.
- `busy` is the share of the time that the server's thread was on a processor. Well below 100% at the most, the server waited for something else, such as the generator or the database.
- The script measures the reference before and after. If that changed by more than 5%, it fails: the machine was not steady, so measure again.
- With two or three checkouts, their runs take turns, and the last one is compared with each other one. `differs` means that all runs of one were above all of the other, which also happens now and then by chance, or because the same code lies elsewhere in memory. Compare a checkout with itself (`measure.py . .`) to see how large such differences are, and take only larger ones for the effect of a change.

These are the targets of REQ-NFR-001, for one core of an AMD EPYC 9654 for the server and another one of it for the generator:

| Case | Requests in a second, at least | 99th percentile at four fifths of the most, at most |
|---|---|---|
| Echo server, short reply, 128 connections | 100,000 | 0.1 ms |
| Echo server, 64 KiB there and back, 16 connections | 15,000 | |
| `examples/notes`, 10 rows of the database, 16 connections | 18,000 | 0.1 ms |

`python3 tests/load/measure.py --targets` measures these cases alone, for one checkout, and fails if a median misses its target. Find out why before you merge a change that does. On another machine the targets say nothing. They are measured before each release ([releasing.md](releasing.md)).

`tests/load/processes.py` measures how the throughput grows with the number of processes that serve one port (REQ-NFR-002, REQ-RT-002): one, two and four of them, each on a core of its own, for the echo server and for `examples/notes` with 10 rows. It needs nine cores that nothing else uses:

```sh
python3 tests/load/processes.py
```

Four generators ask at once, each on a core of its own over 64 connections. The figures are the medians of five runs, with the lowest and the highest in brackets, and how many times that of one process each median is. The kernel deals the connections out by their addresses and ports, so some processes get more of them than others, and four processes may give less than four times as much. The script measures the reference before and after on each of the four cores, and fails if one of these figures changed by more than 5%.

Measure from a local disk: put the programs, and PostgreSQL with its data, on one. Linux may drop parts of a running program from memory and read them again, and a server whose program is on a network file system then stands still until that answers.

CI runs `load_test.py`, which tests the generator: among others, that the latencies show it when the server is stopped for a tenth of a second now and then. It also runs `measure.py` briefly on the echo server. It fails on wrong and missing replies, but never on how fast the server was, since the machines of CI differ.

GitHub's runners can't check the targets, but they can show that a change made a server slower, if they measure both versions in turns on the same runner. Go measures [only against a baseline](https://go.dev/wiki/PerformanceMonitoring), and hyper measures [each push on GitHub's runners](https://github.com/hyperium/hyper/blob/master/.github/workflows/bench.yml). `.github/workflows/speed.yml` does it here for each push to `main`, on 5 runners, in the cases that have targets. It compares the new commit with the one before it, and with the one that `tests/load/baseline` names, since small losses add up. Its summary (`tests/load/speed.py`) shows the median of the changes. It warns if a server answers over 5% fewer requests in a second, but doesn't fail, and no pull request waits for it.

All servers are verified builds. The workflow keeps those of each push in GitHub's cache, which drops what isn't used for a week. A baseline that is no longer there is built again, unless its proofs take over 30 minutes; then the comparison goes on without it and says so.

Started by hand, the workflow compares a commit with itself on 20 runners, which shows how large differences without a cause are. On [2026-12-28](https://github.com/kohbanye/rill/actions/runs/52262913321), with 6 models of processor among the runners:

| Case | Requests in a second | Largest change on a runner | 99th percentile: largest change on a runner |
|---|---|---|---|
| Echo server, short reply, 128 connections | 90,135 to 170,886 | 3.4% | 92% |
| Echo server, 64 KiB there and back, 16 connections | 15,178 to 22,203 | 3.1% | 399% |
| `examples/notes`, 10 rows of the database, 16 connections | 16,616 to 39,766 | 4.0% | 63% |

So the figures of two runners can't be compared, and the 99th percentile there says little of a change. It is shown, but only the machine named above judges it. One day sets no limit either, so nothing fails by these figures yet.
