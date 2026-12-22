# Architecture

Status: draft. Phase 0 experiments (see [roadmap.md](roadmap.md)) may change it. Code below is a sketch and has not been compiled.

## The theorem

A Rill application is a verified executable whose `main` carries one contract over the system calls it makes:

```rattle
#[never_panics]
fn main() -> ExitCode
    always io { rill_spec.Own (rill_spec.Serves app_spec.App) io.log }
{
    rill::serve(CONFIG, app())
}
```

`Serves App log` holds after every system call, so it covers a server that never stops. It says:

1. **Containment**: the process writes only to accepted connections, its log output and the runtime's own descriptors (REQ-APP-002).
2. **Conformance**: on each connection, the bytes written are a prefix of `Conversation App (bytes read)`, the correct responses to the requests read, in order (REQ-HTTP-007).
3. **Limits**: configured size and connection limits are never exceeded (REQ-HTTP-005, REQ-RT-012).

Memory safety and the absence of panics come with every verified build. Liveness and performance are outside the theorem; see [trust-model.md](trust-model.md).

```antt
data Conversation (app : AppSpec) : Bytes → Bytes → Type where
  done    : Conversation app input []
  respond : Parses input request rest
          → app.Responds request response
          → Conversation app rest output
          → Conversation app input (serialize response ++ output)
  reject  : Malformed input
          → Conversation app input (serialize (error_response input))
```

## Layers

```
application        handlers, their contracts, the application specification
rill-web           router, handlers, extractors, responses, authentication, authorization
rill-service       Service trait with a specification member, middleware
rill-codec         JSON, forms, query strings
rill-protocol      HTTP/1.1 state machine and connection driver
rill-http          HTTP types and the RFC 9110 / 9112 models
rill-db            PostgreSQL protocol, pool, transactions
rill-runtime       per-core executor, timers, synchronization, scopes, shutdown
rill-io            epoll reactor, non-blocking sockets, eventfd, signals
rill-spec          shared AnTT vocabulary: bytes, ABNF, system call log views, Conversation
Rattle             pinned in third_party/rattle
```

Dependencies only point down (REQ-NFR-010). An upper layer depends on a lower one's `specs/` and `lemmas/`, never on its proofs, so implementations can change without breaking proofs above them.

## Decisions

| Decision | Why |
|---|---|
| **Pure state machines, thin drivers.** Parsers, serializers, routing and protocol state machines are `#[total]` code with no I/O. Only `rill-io` and the protocol driver make system calls. | Most proofs then need no reasoning about I/O. |
| **Readiness is a hint.** The reactor is correct whatever `epoll_wait` returns; spurious readiness ends in `EAGAIN`. | Rattle does not model what epoll means, and the theorem should not depend on the kernel being right about readiness. |
| **System calls stay outside futures.** The per-core driver is synchronous code that makes every system call under its `always io` contract. A future never makes one: a handler that needs I/O awaits a future that the driver completes. | Rattle refuses IO clauses on an `async fn` and on a trait's method, such as `Future::poll`, so a future that made system calls would be unconfined and `main` could promise nothing. |
| **epoll, not io_uring.** | With readiness, each system call completes within one step of the driver, so cancelling a future loses no data. Rattle also has no io_uring or mmap. |
| **Thread-per-core runtime.** Each core runs its own event loop, run queue and timers, with its own `SO_REUSEPORT` listener. | Task state needs no atomics, so its invariants are sequential proofs. Work stealing is left for later (REQ-RT-015). |
| **Linear handles.** Sockets, join handles, responders and transactions are linear (no `Drop`). | The compiler rejects a leaked socket, a dropped task, a request answered twice or not at all, and an unfinished transaction. |
| **Cancellation in contracts.** Every async operation has a `canceled` clause. | Cancellation safety becomes a checked property rather than documentation. |
| **Static routing.** A `router!` macro generates a route table (data) and a `match` that calls each handler by name. | Rattle's `dyn` carries no contracts, so type-erased handlers would lose their specifications. Route conflicts become a proof obligation on a constant table, so they fail the build. |
| **No `poll_ready`.** `Service::call` returns a future with a ghost `serves` relation; backpressure lives in the connection layer. | Simpler contracts, and no deeply nested service types (Rattle limits type depth at run time). |
| **Panics are proof failures.** Libraries and applications default to `#![never_panics]`. | Rattle aborts on panic without unwinding, so a panic would take down the whole server. |
| **TLS at a reverse proxy** in v1. | Foreign code turns contracts into axioms and loses the executable-level theorem. |
| **PostgreSQL only**, implemented in Rattle. | Its wire protocol needs no foreign code; SQLite would. |
| **Environment as premises.** Kernel, network, clock and database behaviour are hypotheses of the theorem, never axioms. | Rattle crates cannot declare axioms anyway, and premises keep the trust boundary visible. |

## Packages

### rill-io

Owned descriptors (`TcpListener`, `TcpStream`, `EventFd`, `SignalFd`) built directly on Rattle's `os::linux` wrappers, with contracts over the system call log. `std::net` is not used because its sockets can only be used from unconfined code.

```rattle
impl TcpStream {
    pub fn try_read(&mut self, buffer: &mut [u8]) -> ReadOutcome
        ensures io { rill_spec.io.ReadStep self.now.fd io.old io.new buffer.new result }

    pub fn close(self) -> Result<(), Errno>
        ensures io { rill_spec.io.Closed self.fd io.new }
}
```

### rill-runtime

A per-core loop that waits on the `Poller`, makes each ready connection's system calls itself, and polls the futures that those calls complete. Its executor has the task states `idle`, `scheduled`, `running`, `running_notified` and `done`. Its invariants are REQ-RT-003 to REQ-RT-005. A cross-core inbox is a mutex-protected queue plus an eventfd, and tasks are woken only after the lock is released, as Rattle's leveled locks require. Timers are a binary heap whose earliest deadline becomes the `epoll_wait` timeout. Shutdown starts from a signalfd, closes listeners, finishes in-flight requests with `Connection: close`, and closes what remains at the deadline.

### rill-http and rill-protocol

`rill-http` has the types and, in `specs/`, the ABNF of RFC 9112 as inductive relations. `rill-protocol` has a sans-I/O HTTP/1.1 machine:

```rattle
pub fn feed(&mut self, input: &[u8]) -> Feed
    ensures { specs.h1.FeedStep self.old input.now self.new result }
```

and a driver, `serve_connection`, that moves bytes between the machine and `rill-io` while keeping `Conversation`. Each request is handed to the service with a linear `Responder`.

### rill-service and rill-web

```rattle
pub trait Service<Request> {
    type Response;
    type Future: Future<Output = Self::Response>;

    ghost serves: { Self → Request → Self-Response → Type } = { λ _ _ _. ⊤ };

    fn call(&self, request: Request) -> Self::Future
        ensures { (response : Self-Response)
                  → result-Future.reaches result result (Poll.Ready response)
                  → serves self.now request response };
}
```

Applications declare routes with `router!` and write handlers as `async fn`s with contracts. Rattle cannot yet name an `async fn`'s future, so a contract does not pass through `Service` for such a handler. The `match` that `router!` generates calls each handler by name, and the caller's proof reads the handler's contract from there:

```rattle
rill::router! {
    pub AppRouter<AppState> {
        GET  "/users/{id}" => users::get_user,
        POST "/users"      => users::create_user,
    }
}

pub async fn get_user(
    State(state): State<AppState>,
    Path(id): Path<UserId>,
    session: Authenticated<Session>,
) -> Result<Json<User>, AppError>
    ensures { specs.users.GetUser state.model session.principal id result }
```

- **Authentication**: `Authenticated<P>` has private fields and a ghost proof that credentials were verified, so only `rill-web::auth` can create one.
- **Authorization**: the application states its policy as one AnTT relation, `Allowed principal action resource`. Protected operations require a `Permit` that carries that evidence.
- **Shared state**: updates run under a leveled mutex, where only total code is allowed. Transitions are specified as `Step state command state' output`, and a ghost log proves that concurrent updates linearize.

### rill-codec

`Encode` and `Decode` traits whose models are an AnTT `JsonValue`. Implementations for structs and enums are derived by `macro_rules!`, together with their round-trip lemmas. Decoders have explicit limits on size and depth.

### rill-db

A PostgreSQL v3 protocol machine and driver, using only the extended query protocol with bound parameters. The pool is a fixed set of connections behind a semaphore. `Tx` is linear and must be committed or rolled back. The schema is an AnTT specification, and typed rows and queries are generated from it. The generator is untrusted, because its output is verified.

### rill-spec, rill-verify, rill-cli

`rill-spec` holds the shared vocabulary: bytes, ABNF combinators, per-descriptor views of the system call log, `Serves` and `Conversation`. `rill-verify` and `rill-cli` are tools outside the trusted base: release gates, evidence, scaffolding, code generation and OpenAPI output.

## Repository layout

```
MODULE.bazel           depends on third_party/rattle/rattle
third_party/rattle/    Rattle, pinned as a submodule
packages/<name>/       one Rattle crate each: BUILD.bazel, src/, specs/, proofs/, lemmas/
examples/              verified example programs
tools/ci/              CI checks
docs/                  requirements, architecture, trust model, roadmap, development
```
