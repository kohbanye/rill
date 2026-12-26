# Development

## Workflow

Rill is built specification first.

| Step | Written by | What | Gate |
|---|---|---|---|
| 1. Requirement | A person | A row in [requirements.md](requirements.md) | The maintainer's approval |
| 2. Specification | A person or AI, approved by a person | `specs/*.antt` and public contracts, citing requirements with `@req REQ-AREA-NNN` | The maintainer's approval, traceability check |
| 3. Implementation and proof | A person or AI | `src/` bodies and `proofs/` | Local builds may skip proofs |
| 4. Verification | CI | — | `bazel build //...` checks every proof; `bazel test //...` |
| 5. Release | A person, then CI | — | `soak.py` for 8 hours by hand, then an uncached rebuild, `trace.py --strict`, evidence and attestation |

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

## Building without proofs

While you work on the code of a program, `tools/build-unproved.sh` builds it in seconds, without checking any proof (REQ-DX-005):

```sh
directory=$(mktemp -d)
tools/build-unproved.sh examples/users "$directory/users" && "$directory/users"
```

It still checks types and ownership. Nothing else is guaranteed of the result, not even memory safety, so don't deploy it. A change is merged only with a verified build, which `bazel build //...` runs.

While you work on proofs, `bazel run //packages/web:rill_web.dev` checks what your edits reach and prints the goals that are open. It gives no verdict either.

## CI

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml`, job `policy` | Pull requests and `main` | `tools/ci/trace.py`, `tools/ci/policy.py` and the tests of the scripts in `tools/ci` |
| `ci.yml`, job `verify` | Pull requests and `main` | Verified `bazel build //...` and `bazel test //...` with the pinned compiler, then `tests/live` and `tools/ci/wrong_versions.py` |
| `release.yml` | `v*` tags | Uncached verified build, `tools/ci/evidence.sh`, build provenance attestation |

`tests/live` starts `tests/live/echo_server` and talks to it over TCP. `server_test.py` tests what the proofs leave out, such as that slow clients don't hold up others. `fuzz.py` sends random and damaged requests, and compares the answers with a parser of its own in Python. CI gives it another seed in each run; a failure prints the seed and the bytes. `notice_test.py` tests `examples/notice`, and compares its whole OpenAPI document with one that was checked against the schema of OpenAPI 3.2. If that document changes, check the new one too. `notes_test.py` tests `examples/notes` with a PostgreSQL server that it starts for itself in a temporary directory, on a free port of 127.0.0.1 and with new passwords. It looks for `initdb` on the path and in `/usr/lib/postgresql`, or in the directory that `POSTGRES_BIN` names. To run them:

```sh
bazel build //tests/live/echo_server //examples/notes //examples/notice
python3 tests/live/server_test.py
python3 tests/live/notice_test.py
python3 tests/live/notes_test.py
python3 tests/live/fuzz.py --seed 1 --streams 5000
python3 tests/live/soak.py --minutes 3
```

`soak.py` keeps a server busy with 16 clients that stay and others that come, leave early, stall or send what is malformed or too large. It fails if a reply is missing, wrong or out of order, if a client, old or new, waits longer than 1 s in each of three rounds of 10 s in a row, if descriptors stay open once all clients have left, or if the most memory that it held after a round of the last quarter is 4 MiB above that of the first quarter. It compares a reply's status, its body and whether it closes the connection, but no other field, such as `Content-Type`. CI runs it for 3 minutes. Before a release, run it for 8 hours, once for each server:

```sh
python3 tests/live/soak.py --minutes 480
python3 tests/live/soak.py --minutes 480 --notes
```

It prints how long replies took, but sets no targets for latency or throughput. The client is one process on the same machine, so the test says nothing of thousands of clients, of a network, or of how fast the server can be. A leak shows only once it is that large, so a slow one needs a long run.

`trace.py` fails on malformed or duplicate requirement IDs and on `@req` tags that cite malformed or unknown ones. It reports v1 proof requirements that no `.rt` or `.antt` file cites yet, whether in a specification, a proof or a test, and those that `tools/ci/partial.json` lists as stated only in part, with what is missing. With `--strict` it fails on both.

`policy.py` fails on:

| Finding | Requirement |
|---|---|
| `proved = False`, `proves_on_build = False`, `unproved` or `unproved_tests` in a `BUILD.bazel`, unless excepted in `tools/ci/policy.json` | REQ-VER-003 |
| An axiom outside the allowlist in `tools/ci/policy.json` | REQ-VER-004 |
| The root of a library in `packages/` without `#![never_panics]` or `#![total]` | REQ-VER-006 |
| `todo!` or `unimplemented!` in such a library | REQ-VER-007 |
| `extern`, but for `extern "Rattle"`, in Rattle code, or foreign code in a `BUILD.bazel` | REQ-VER-012 |
| A package that depends on one in its own layer or above, by `layers` in `tools/ci/policy.json` | REQ-NFR-010 |
| Anything in a `BUILD.bazel` but the rules and arguments that `policy.py` lists, written as literals, since it can't be checked for the above | |
| A workflow that uses an action by a tag instead of a commit | REQ-NFR-008 |

`wrong_versions.py` tries the proofs on each wrong version of `tools/ci/wrong_versions.json` (REQ-VER-009). It changes a copy, not the source. It fails if a wrong version is accepted, or if the errors that refuse it are not those of `tools/ci/refusals.txt`. That file holds them whole, but for the facts known at an open goal, and with lines counted from the start of their declaration. Arguments pick versions, as in `tools/ci/wrong_versions.py packages/db`. After a change to a version, or to the code or proofs it meets, `--record` writes the errors found to the file: read them before committing, as each has to follow from what the version does wrong. Choose a version that changes what the code does and keeps its steps: a proof that names a step which is gone fails for that reason alone.

### The pinned compiler

GitHub's runners cannot bootstrap Rattle, so CI uses a compiler built once on a trusted machine:

1. Build it with `bootstrap.sh` at the commit of `third_party/rattle`.
2. Upload `build/rattle` as the asset `rattle` of a release named `rattle-<first 12 digits of the commit>`.
3. Put its SHA-256 in `tools/ci/rattle-toolchain.env`, in a reviewed pull request.

`tools/ci/install-rattle.sh` checks the submodule's commit and the hash before installing it. Until a hash is pinned, the `verify` job skips verification with a notice. That compiler is part of the trusted base, so moving the submodule means rebuilding and re-pinning it.

### Caches

Rattle's threat model forbids sharing AnTT or Bazel caches with untrusted jobs. Only pushes to `main` write the Bazel cache; pull requests only read it, and releases use none.

### Repository settings

`main` takes only squash merges of pull requests that are up to date and pass `Requirements and policy`, `Verify (bazel build and test)` and CodeQL. The maintainer approves changes to requirements and specifications before they are merged; the settings don't require that approval. `.github/CODEOWNERS` covers requirements, `specs/` and `lemmas/`, but not the public contracts in `src/`, so a pull request has to say if it changes one.
