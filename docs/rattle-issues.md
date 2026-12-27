# Rattle's known issues

REQ-REL-001 asks that every known issue in Rattle's threat model is resolved, or has a risk that was accepted. This page groups those issues, says what each means for Rill, and proposes an answer. It holds for the pinned commit `3237c1496bb7`, and has to be read again whenever that moves.

**No risk on this page has been accepted yet.** That is the maintainer's decision, and it belongs in the last column.

The sources are in `third_party/rattle`: `rattle/docs/THREAT_MODEL.md` (T), `rattle/docs/THREAT_MODEL_DETAILS.md` (D, with its section), `rattle/docs/REFERENCE.md` (R), `antt/docs/overview.md` (O) and `antt/docs/soundness-record.md` (S). Rattle's authors say that every search has found something, and that some open issues aren't listed (D, "How it has been tested"). So this page can't be complete.

## The proof checker

| ID | Issue | For Rill | Proposed answer | Decision |
|---|---|---|---|---|
| P1 | AnTT's kernel and elaborator were written in December 2026. No outside person has audited AnTT, and no person has read the kernel line by line. At least four proofs of false have got past the kernel, all since fixed (T; O; D, "How it has been tested"). | Every theorem rests on them. | Accept for v1, and name it in the release notes. A second check with AnTT's proved kernel exists, but not for Rill's programs yet; see below. | Open |
| P2 | Stale caches have made AnTT accept false statements, and 21 kinds of stale or differing answers are open (T, "Known holes"; O). | Rattle's Bazel rules start each step with an empty cache folder (D, "How it has been tested"; `rattle/bazel/proofs.bzl`). CI also takes whole results of earlier steps from the Bazel cache that `main` wrote. `.dev` keeps its cache, so what it says is no verdict. | `release.yml` builds without a Bazel cache. Accept the rest. | Open |
| P3 | A statement can mean something else than it reads, by a hidden operator or a name that is looked up otherwise. No second program checks this (S, section 2; D, "How it has been tested"). | It can affect any file in `specs/`. | Accept, with the review of each specification and the examples in `proofs/` that compute its definitions. | Open |
| P4 | An axiom that a build allows can be read in two ways (T, "Known holes"; S, E280 and C116). | Rill allows no axiom, and `policy.py` refuses one that isn't in `policy.json`. | Doesn't apply while that list is empty. | Open |

A second check for P1: `rattle/bootstrap/recheck/recheck.sh` checks a verdict again with AnTT alone, and with `KERNEL=both` also with AnTT's proved kernel. It has not been run for a program of Rill. For `examples/hello` this is missing:

- The claim. The script takes one from its folder `claims/`, which has those of `cat` and `verified` only. Each is three files written by hand: `main`'s contract as a statement in AnTT, the crates that it cites, and a proof that this statement is the one that was proved.
- The specifications of Rill's packages. `claim.sh` looks for each crate's `specs/` and `lemmas/` below Rattle's own folder, and for its types in `types/`, which has a few of Rattle's crates.
- `antt-core`, which `bootstrap.sh` doesn't build. The script would build it with Cargo in Rattle's folder.
- The memory and time. For `verified`, a much larger program, Rattle's README names about 35 minutes on 16 cores and 41 GB with both kernels. Part of that is the backend's own proof, which each run checks again.

It also works only for a claim at the lowest levels, and for a program without `async` code, `asm fn`s or foreign functions. Whether the claim of a server is at those levels is not known.

## The front end

| ID | Issue | For Rill | Proposed answer | Decision |
|---|---|---|---|---|
| F1 | Some programs run other code than their source seems to say, with no error. Dozens of cases are listed (D, "Known bugs in the front end"). | The proof is about the code that runs, so a contract still holds of it. The cases with a `dyn`, function pointers, `async`, named impls, `.rs` files, raw pointers and writable statics need what Rill's code doesn't use. Those with derives, macros, coercions, comparisons and array patterns can arise. | Accept: what an endpoint may do is stated in contracts, which hold of the code that runs. Code without a contract, such as a test, has only its tests. | Open |
| F2 | Safe code can corrupt memory in a build without proofs (D, "Safe code can corrupt memory in an unproved build"). | `tools/build-unproved.sh` makes such builds, for development only. | Never deploy one. `policy.py` refuses `proved = False`, and `evidence.sh` takes only verified executables. | Open |
| F3 | Unsafe code can use freed memory where one wouldn't expect it (D, "Unsafe code can use freed memory"). | Rill's `unsafe` blocks only close descriptors, and its two `unsafe impl`s are of `Algebra`. None handles a raw pointer. | Doesn't apply while that is so. | Open |

## Contracts and libraries

| ID | Issue | For Rill | Proposed answer | Decision |
|---|---|---|---|---|
| C1 | A contract can say less than it appears to, with no warning (D, "Contracts that mislead"). For example, a constant's name in a pattern matches anything. | It can affect every contract. Contracts of `rill-codec` cite `types.json-MAX_DEPTH`, so an edit of that constant in `src/` changes what they claim. | Review with the `spec-review` skill, which names the most common forms, and wrong versions that CI expects to fail. A change to a constant that a contract cites needs the same approval as the contract ([development.md](development.md)). | Open |
| C2 | A library that builds may still have a false contract. Only a program's verdict counts (T, "Known holes"; D, "Known holes"). | Rill's libraries are such libraries. CI also builds verified programs that use them, the examples and tests, but these don't call every public function. | Say in the release notes that a user's own verified build is what counts. | Open |
| C3 | Twelve modules of Rattle's libraries are built as `unproved`; see below (`BUILD.bazel` of `core`, `alloc` and `std`). | A program that needs one at run time gets no verdict (R, "`unproved`"), so none is in a verified executable of Rill. A constant that is computed while compiling may still call one. `policy.py` doesn't look at Rattle's rules. | Accept as an exception to REQ-VER-003, which allows no dependency that skips proofs, or change that requirement. | Open |
| C4 | A program that always runs out of memory or stack meets any contract (D, "What a proved build guarantees"). | No theorem says that a server gets anywhere. | Covered by tests of running programs: `tests/live`, with fuzzing and the soak test. | Open |

The modules of C3:

| Library | Modules |
|---|---|
| `core` | `any-outline-unproved`, `mem-unproved`, `object-unproved`, `slice-disjoint-unproved` |
| `alloc` | `alloc-unproved`, `object-unproved`, `vec-unproved` |
| `std` | `error-unproved`, `object-unproved`, `rc-object-counts-unproved`, `string-unproved`, `sync-arc-object-counts-unproved` |

## The machine and the build

| ID | Issue | For Rill | Proposed answer | Decision |
|---|---|---|---|---|
| M1 | The theorems assume an x86-64-v3 processor that the model covers, and a kernel that acts as Linux 6.18 intends. Nothing checks this at run time, and the model misses some rare runs (T, "The machine"; D, "The machine"). | A server on another kernel is outside what is proved. | Accept. [deployment.md](deployment.md) names the kernel and the processor. | Open |
| M2 | Descriptors 0, 1 and 2 have to be open at the start, and no seccomp filter may refuse a call that the program needs (D, "The machine"). | If one is closed, a socket can take its number, and a message for standard error would go to that client. | [deployment.md](deployment.md) names it, with what its systemd settings do. | Open |
| M3 | The `rattle` executable itself isn't verified, only its backend's source (T, "What is trusted"). | CI uses one that was built by hand and pinned by its hash. | Accept, with the steps in [development.md](development.md). | Open |
| M4 | A build is trusted with its rules and caches, and a file that is saved during a build can leave a result that describes its earlier text (T, "What is trusted" and "Known holes"). | CI builds a fresh checkout that nothing edits. | Accept for CI and releases. A local build is no evidence. | Open |
| M5 | An optimized build's bytes can vary between runs if two types share a hash (D, "Known holes"). | Two builds of one commit may differ (REQ-NFR-008). | Compare two rehearsals, as [releasing.md](releasing.md) says. | Open |
| M6 | Nothing is claimed about timing, about old bytes that stay in memory, or about hardening: executables have no RELRO (D, "What isn't claimed"). | A secret such as a password may stay in memory. | Accept, and give it to the security audit (REQ-REL-004). | Open |

## Foreign code

Each foreign function's contract is an axiom (T, "With foreign code"). Rill calls none, and `policy.py` refuses it (REQ-VER-012).
