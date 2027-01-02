# Roadmap

Each phase delivers specifications, implementations, proofs and tests together, aimed at production quality.

| Phase | Scope | So far |
|---|---|---|
| 0 | Requirements, architecture, trust model, CI, and the experiments below | All but some of the experiments |
| 1 | `rill-io`, `rill-runtime` | Neither. `rill-server` has an event loop in one thread instead |
| 2 | `rill-http` and the HTTP/1.1 protocol, then WebSocket | HTTP/1.1, with bodies that are read whole or in pieces |
| 3 | `rill-web`; HTTP/2 | `rill-web`. Its `async` handlers can ask questions and stand behind an access control. They can't use the journal: such a handler is written in steps |
| 4 | `rill-codec`, `rill-db` | Both |
| 5 | Application specifications and proof generation support | Specifications of the examples |
| 6 | Performance, security audit, production trials | Nothing |
| 7 | Stable APIs and independent library releases | Nothing |

## Phase 0

### Setup

- [x] Pin Rattle as a submodule and depend on it from Bazel
- [x] Requirements with IDs, and CI that traces them
- [x] Build the Rattle compiler, publish it as a release asset, and pin its hash for CI
- [x] Verify `examples/hello` in CI

### Experiments

These settle the open questions in [architecture.md](architecture.md) before Phase 1.

| ID | Question | Done when |
|---|---|---|
| S1 | Can a socket server prove an `always io` invariant using `os::linux` directly? | An echo server proves that each connection's output is a prefix of its input |
| S2 | Can an epoll loop that treats readiness as a hint keep that proof? | S1 holds with non-blocking sockets and epoll |
| S3 | Can a single-core executor prove its task invariants? | Two tasks waking each other verify, including "never polled after completion" |
| S4 | Do `Waker`'s bounds and leveled locks allow the cross-core inbox design? | Cross-core spawn through an eventfd verifies (after the first release) |
| S5 | Does a handler's `async fn` contract survive a generic `Handler` trait? | A caller's proof uses the handler's `ensures` through the trait |
| S6 | Can AnTT decide route conflicts for a constant table, and how large can it be? | A 50-route table proves `NoConflict` automatically in acceptable time |
| S7 | What does a sound and complete HTTP/1.1 head parser cost to prove? | A verified parser, with code and proof sizes recorded |
| S8 | What is the baseline performance? | Requests per second of a minimal server at O3, next to Axum on the same machine |

### Results

| ID | Result |
|---|---|
| S1 | Yes. [`experiments/echo`](../experiments/echo) proves it with 80 lines of code, 60 of specification and 430 of proof. Blocking calls only; S2 adds epoll. |

### Decisions

| ID | Question | Proposal |
|---|---|---|
| D1 | License | Decided: [Apache-2.0](../LICENSE), as Rattle |
| D2 | Databases | PostgreSQL only, in Rattle |
| D3 | TLS | Reverse proxy in v0.1 |
| D4 | Application specification language | AnTT with templates; design a DSL in Phase 5 from real examples |
| D5 | AI proof generation | Rattle's agent skills plus Rill-specific ones |
| D6 | Rattle maintenance | Pinned submodule; move to a fork when Rill needs changes to Rattle |
| D7 | Language for `rill-cli` and `rill-verify` | Any; they are outside the trusted base |
| D8 | Performance targets | Set after S8 |
