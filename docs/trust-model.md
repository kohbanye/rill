# Trust model

What you have to trust to believe a Rill theorem, what Rill assumes, and what it does not claim.

## What is proved, reviewed and trusted

| | Contents |
|---|---|
| **Proved by Rill** | The contracts of every Rill package and of the application, down to the executable through Rattle's verified backend. |
| **Reviewed by people** | Rill's and the application's `specs/` and `lemmas/`, `main`'s contract, route declarations, and the list of axioms in each verdict (empty by policy). |
| **Trusted from Rattle** | AnTT's kernel, elaborator and cache; Rattle's front end; the semantics of MIR and the program logic; the standard library's contracts; the `rattle` executable; Bazel and its rules. See Rattle's [threat model](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md). |
| **Assumed about the environment** | The premises below. |

## Premises

None of these is an axiom. Each one appears as a hypothesis of the theorems it affects.

| ID | Premise | Affects |
|---|---|---|
| E1 | The kernel behaves as Rattle's Linux model says. | Everything |
| E2 | Bytes read from a socket are what the peer sent. | Authenticity without TLS; this is why the proxy link must be trusted |
| E3 | The monotonic clock never goes back. | What the deadlines of REQ-HTTP-023 mean; they are proved of the clock's readings, whatever those are |
| E4 | PostgreSQL honours the declared isolation level and constraints. | Transaction properties |
| E5 | The TLS-terminating proxy is correct and its link to Rill is trusted. | Confidentiality, integrity, peer identity |
| E6 | A supervisor restarts the process after an abort. | Availability |
| E7 | The kernel gives out no descriptor number that is still open (`GivesNew`). | That the server and the application's database connections never use each other's descriptors (REQ-APP-002), and that a new client is no other's (REQ-HTTP-025) |

Readiness from epoll is not a premise. Rill stays safe whatever epoll reports, and wrong readiness can only delay work.

## Not claimed

| Property | Why | Covered by |
|---|---|---|
| Liveness: requests are answered, nothing deadlocks | Rattle cannot state liveness for code that does I/O | Load and soak tests, timeouts, watchdogs |
| Latency and throughput | No notion of time in the logic | Benchmarks under recorded conditions |
| No stack overflow | Rattle's theorem allows one at any call | No recursion by convention, configured stack sizes, tests. Code that walks a JSON value does recurse; `encode` takes, and `decode` gives, only values nested no deeper than a constant. A value that a program itself nests deeper can still overflow the stack when it is dropped. |
| No heap exhaustion | Only partly expressible | Connection and size limits, container memory limits |
| What becomes of a transaction that a handler left open, or whose `COMMIT` got no answer | Rill proves that it closes the connection and commits nothing itself after the reply. PostgreSQL then rolls back what it has not committed yet, but it may have committed before its answer was lost | PostgreSQL, and reading the data again |
| Timing side channels | Not expressible | Constant-time code by review |
| Correctness across processes or with the database | Rattle verifies a single process | Premise E4 and idempotency |

## TLS

| Option | Verification boundary | Status |
|---|---|---|
| Terminate at a reverse proxy or sidecar | Theorems hold behind the proxy (E5) | v1 |
| Call rustls or OpenSSL through FFI | Contracts become axioms; verification stops at MIR | Rejected |
| TLS 1.3 in Rattle | Fully verified | Long-term research |

## Guarding against weak proofs

- Library crates default to `#![never_panics]` or `#![total]`. A panicking stub would otherwise satisfy any `ensures`.
- Preconditions come with satisfiability lemmas.
- Negative tests check that deliberately wrong implementations fail verification.
- Releases fail on any axiom outside the allowlist and on any skipped proof.
- Contracts are linted for the misleading forms listed in Rattle's threat model.
- Changes to specifications need code-owner approval.

## Releases and deployment

- Releases are built without caches, because Rattle lists stale caches as a known hole.
- Each release publishes the executables, their SHA-256, their verdicts and axioms, the commits that built them, and a build provenance attestation.
- A deployment checks its executable against that evidence.
- Caches are written only by trusted builds on `main`.
- Rattle is pinned in `third_party/rattle`, and its known issues are tracked against REQ-REL-001.
