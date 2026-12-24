# Development

## Workflow

Rill is built specification first.

| Step | Written by | What | Gate |
|---|---|---|---|
| 1. Requirement | A person | A row in [requirements.md](requirements.md) | Code owner review |
| 2. Specification | A person or AI, approved by a person | `specs/*.antt` and public contracts, citing requirements with `@req REQ-AREA-NNN` | Code owner review, traceability check |
| 3. Implementation and proof | A person or AI | `src/` bodies and `proofs/` | Local builds may skip proofs |
| 4. Verification | CI | — | `bazel build //...` checks every proof; `bazel test //...` |
| 5. Release | CI | — | Uncached rebuild, `trace.py --strict`, evidence and attestation |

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

## CI

| Workflow | Runs on | Does |
|---|---|---|
| `ci.yml`, job `policy` | Pull requests and `main` | `tools/ci/trace.py` and `tools/ci/policy.py` |
| `ci.yml`, job `verify` | Pull requests and `main` | Verified `bazel build //...` and `bazel test //...` with the pinned compiler |
| `release.yml` | `v*` tags | Uncached verified build, `tools/ci/evidence.sh`, build provenance attestation |

`trace.py` fails on malformed or duplicate requirement IDs, on `@req` tags that cite unknown ones, and on malformed tags in `.antt` and `.rt` files. A tag is a comment line of its own, with nothing after its IDs. It reports v1 proof requirements that no specification or contract cites yet, and those that a `@req-part REQ-AREA-NNN` tag marks as stated only in part. With `--strict` it fails on both.

`policy.py` fails on:

| Finding | Requirement |
|---|---|
| `proved = False` or `unproved` in a `BUILD.bazel`, unless excepted in `tools/ci/policy.json` | REQ-VER-003 |
| An axiom outside the allowlist in `tools/ci/policy.json` | REQ-VER-004 |
| A library root without `#![never_panics]` or `#![total]` | REQ-VER-006 |
| `todo!` or `unimplemented!` in a library | REQ-VER-007 |

### The pinned compiler

GitHub's runners cannot bootstrap Rattle, so CI uses a compiler built once on a trusted machine:

1. Build it with `bootstrap.sh` at the commit of `third_party/rattle`.
2. Upload `build/rattle` as the asset `rattle` of a release named `rattle-<first 12 digits of the commit>`.
3. Put its SHA-256 in `tools/ci/rattle-toolchain.env`, in a reviewed pull request.

`tools/ci/install-rattle.sh` checks the submodule's commit and the hash before installing it. Until a hash is pinned, the `verify` job skips verification with a notice. That compiler is part of the trusted base, so moving the submodule means rebuilding and re-pinning it.

### Caches

Rattle's threat model forbids sharing AnTT or Bazel caches with untrusted jobs. Only pushes to `main` write the Bazel cache; pull requests only read it, and releases use none.

### Repository settings

Protect `main` by requiring the `Requirements and policy` and `Verify (bazel build and test)` checks, and by requiring review from code owners.
