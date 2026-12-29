# Trust model

What you have to trust to believe a Rill theorem, what Rill assumes, and what it does not claim.

## What is proved, reviewed and trusted

| | Contents |
|---|---|
| **Proved by Rill** | `main`'s contract, of the executable that a verified build makes, through Rattle's verified backend. The contracts of Rill's packages and of the application's other functions are proved of Rattle's intermediate code (MIR), and count once a verified program uses them. `tools/ci/trace.py` lists the v1 proof requirements that no `.rt` or `.antt` file cites, and the gaps that `tools/ci/partial.json` records by hand. There may be gaps that neither shows. |
| **Reviewed by people** | Rill's and the application's `specs/` and `lemmas/`, `main`'s contract, route declarations, and the list of axioms in each verdict (empty by policy). |
| **Trusted from Rattle** | AnTT's kernel, elaborator and cache; Rattle's front end; the semantics of MIR and the program logic; the standard library's contracts; the `rattle` executable; Bazel and its rules. See Rattle's [threat model](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL.md). |
| **Assumed about the environment** | The premises below. |

Each verdict also says that the executable has no undefined behaviour, for any input (REQ-APP-001). No contract of Rill states it, since Rattle proves it of every program that it verifies. It is about the behaviour that Rattle's MIR leaves undefined. That no access leaves its heap allocation, and that nothing is used after it was freed or freed twice, comes from the contracts of Rattle's libraries `core`, `alloc`, `heap`, `global` and `std`, which `unsafe` code has to meet too. A program may still abort if it runs out of stack or memory; see [below](#not-claimed) and Rattle's [threat model in detail](https://github.com/anthropics/rattle/blob/main/rattle/docs/THREAT_MODEL_DETAILS.md). A build without proofs has none of these guarantees.

## Premises

None of these is an axiom. E7, and E4 for idempotency keys, are written in Rill's theorems as hypotheses. The others say how a theorem's words relate to the world. Nothing checks at run time that any of them holds.

| ID | Premise | Affects | Where it stands |
|---|---|---|---|
| E1 | The kernel behaves as Rattle's Linux model says. | Everything | In Rattle's model, which every verdict rests on |
| E2 | Bytes read from a socket are what the peer sent. | Authenticity without TLS; this is why the proxy link must be trusted | Here only. The theorems are about the bytes that the system calls gave |
| E3 | The monotonic clock never goes back. | What the deadlines of REQ-HTTP-022 and REQ-HTTP-023 mean | Here only. They are proved of the clock's readings, whatever those are: a reading before the start of a wait counts as time that is up, and a clock that goes back less far makes the wait longer |
| E4 | PostgreSQL honours the declared isolation level and constraints. | What a committed transaction means | For the requests with one key (REQ-DB-007), hypotheses in `specs/Once.antt` and `specs/Repeat.antt` of `rill-db`: such transactions take turns, the server tells of the row that is there, a commit keeps it, also through a crash, and what was never committed is not there. For the steps of `repeat`, an answer is stored only by the transaction that inserted the key, since the server gives no two transactions one number. After a crash it may give out again the number of one that was never committed, but the crash ends its connection, and the application must not finish on another one. While it claims a key or finishes, it asks nothing else on that connection. Besides PostgreSQL, this rests on the application and whoever runs the database: all sessions see the same table, only `rill-db` writes to it, and no key is deleted while its request may come again. For an application whose transactions are all SERIALIZABLE, a hypothesis in `specs/Transitions.antt` of `rill-db`: the committed ones have the effect of running one at a time in some order (PostgreSQL 19, §13.2.3), one that rolled back has none, the constraints of the tables hold after each, a `COMMIT` does nothing more to the rows, as a deferred trigger would, and a crash undoes none, which `synchronous_commit = off` would allow. Nothing is assumed of when a transaction stands in that order: PostgreSQL promises no order of time, and nothing is assumed of what a transaction read that did not commit. This rests on the application too: it says what each of its queries does when it runs alone, and leaves open what depends on more than the rows of its tables, such as on the locks of others (`SKIP LOCKED`), a sequence, the clock, or an error that a function of the database catches, and nothing else writes to its tables. For the other levels, here only |
| E5 | The TLS-terminating proxy is correct and its link to Rill is trusted. | Confidentiality, integrity, peer identity | Here and in [deployment.md](deployment.md) |
| E6 | A supervisor restarts the process after an abort. | Availability | Here and in [deployment.md](deployment.md) |
| E7 | In the log of system calls, no call gives out a descriptor number that is still open, unless it asks to replace it (`GivesNew`). Linux keeps to this if the calls that hand out, replace or close descriptors don't overlap, as in a program with one thread. | That the server and the application's database connections never use each other's descriptors (REQ-APP-002), that a new client is no other's (REQ-HTTP-025), and with a log also that its lines go to its own descriptor for standard error, which lines it writes there, and that while it serves it asks for room before each write of them, without waiting (REQ-NFR-004) | A hypothesis in `Asides` and in the lemmas `Separate` of `rill-server` and `Apart` of `rill-db` |
| E8 | The system's real-time clock is right. | That a `Date` from the server is the time at which the response was generated (REQ-HTTP-020) | Here only. What is proved is that such a date is the clock's reading, whatever that is. For a `Date` that the application gives, the application answers |
| E9 | Once `poll` has reported room at standard error, a write of at most 4096 bytes there doesn't wait, and no signal ends the process for it. | That the server's lines (REQ-NFR-004) hold up no client, and that its last ones delay its end by no more than the second for which it asks | Here only. Linux keeps to this for a pipe, or a socket of systemd's journal with a send buffer of the default size, that nobody else writes to. systemd gives each unit a socket of its own, but the processes of one unit share it. A write to a file takes as long as its disk does, which matters if the disk hangs or the file is opened with `O_SYNC`. Linux doesn't have to keep to it for a pipe or a socket with several writers, a pipe whose reader makes it smaller, a socket with a send buffer much smaller than the default, or a terminal whose output is stopped. A file that has reached the process's `RLIMIT_FSIZE` ends it with `SIGXFSZ`. nginx, Go's `log` and uvicorn write to standard error without asking at all |

Readiness from epoll is not a premise. Rill stays safe whatever epoll reports, and wrong readiness can only delay work.

## Not claimed

| Property | Why | Covered by |
|---|---|---|
| Liveness: requests are answered, nothing deadlocks | Rattle cannot state liveness for code that does I/O | Load and soak tests, and the server's timeouts |
| That a server which is told to stop comes to an end (REQ-RT-013) | The same reason. What is proved is that it waits no longer than its time, and takes up nothing new. Within its time, nothing proves that it goes on from one step to the next. A handler that computes for long delays the end too, and a client that left while its request waits for the database may not be noticed, so the server stays until that request is done or its time is up. An exit status of 0 doesn't say that every request was answered. Nor is it proved that the last write to a client, once the time is up, has a refusal or a `100 Continue` that the server had made behind a reply and not tried to write before; the code writes all that it has. | A test that sends SIGTERM under load, and the limit of whoever runs the server, which has to be longer than the server's own |
| That a program which ends at once with status 3 had started a thread before it subscribed to its signals (REQ-IO-006) | The standard library then refuses without a system call, and its contract doesn't say whether there was a thread. So the program's contract allows this one status without any call, or with the log on without any but those for its lines. Status 1 always comes with a call that failed. | The tests, which start the server and stop it by a signal |
| That a future ends, and so that a scope of tasks (`beside` and `all` of `rill_web::scope`, `beside_with` of `rill_web::between`) ends or polls each of its tasks | No contract in Rattle can say that a future becomes ready. What is proved is what holds once the scope is over, or when it is dropped | `tests/live/letters_test.py`, where a request gets its reply only if both of two tasks were answered |
| What a system call does that never returns, as when the process is killed during it | `always io` is about system calls that have returned. Rattle also proves that an unfinished call keeps to it with some reply, which may be an error. That limits which call is made, but not the bytes that it sends | Nothing |
| The moment at which a handler returned that makes no system call, or at which the server refused a request | The log has only system calls. What is proved is that the `Date` of its reply is the last reading before some moment after the request was read whole and before its reply was sent. In the same way, the `Date` of a refusal is a reading between the server's last read from the client and its first try to write the refusal, and that try settles it | Nothing |
| How often an application is called that keeps no note of its calls, or none that tells them apart | A call by itself leaves no trace in the log. The lemmas `Called` are about applications whose journal notes each call. Those of `rill-server` say that such an application gets each request, and each answer to its questions, just once. They count the calls by the request and what was asked and answered, so for one that asks questions they don't say in which order the calls came. If two requests were read as the same, had the same questions and answers so far, and wait for an answer to the same question, they don't say either which of the two an answer went on with, even if the two answers differ. Those of `rill-web` say that the journal gets the notes of the route that matches, once for each step, and no others, and that a handler with typed arguments that notes each call is called just once with what `extract` gave, and not at all if that was a rejection. No theorem joins the two. Code that hands the journal on can't know what an application notes, so it treats all alike, but that is an argument and not a theorem | Nothing |
| That a handler which is given no journal, under `With` or as an `async fn`, is called once, and not when its arguments can't be read | Its contract tells only of its reply, so a call whose result is dropped would not show | Reading each place in `packages/web/src` that extracts arguments, or that calls, starts, goes on with or polls what it was given to serve |
| The calls of an application, while the server runs | What is proved of a server that hasn't returned says that some journal fits its account and what it has sent. So it shows the calls only as far as the replies depend on the journal. While the server clears a request's connection to the database, the account doesn't have the call yet that gave the reply | Nothing |
| Latency and throughput | No notion of time in the logic | `tests/live` fails if a small load gets no answer within a generous bound. `tests/load` measures both under recorded conditions and compares them with targets, when someone runs it. Measuring them continuously is planned (REQ-NFR-001) |
| No stack overflow | Rattle's theorem allows one at any call | No recursion by convention, and tests. Code that walks a JSON value does recurse; `encode` takes, and `decode` gives, only values nested no deeper than a constant. A value that a program itself nests deeper can still overflow the stack when it is dropped. |
| No heap exhaustion | Only partly expressible | Connection and size limits, and a memory limit set by whoever runs the server |
| What becomes of a transaction that a handler left open, or whose `COMMIT` got no answer | Rill proves that it closes the connection and commits nothing itself after the reply. PostgreSQL then rolls back what it has not committed yet, but it may have committed before its answer was lost | PostgreSQL, and reading the data again |
| Timing side channels | Not expressible | Little. In `rill-db`, the login compares the server's signature, and `base64` picks digits, without a branch on the secret. Nothing checks how long the compiled code takes |
| Correctness across processes or with the database | Rattle verifies a single process | Premise E4 and idempotency |

## TLS

| Option | Verification boundary | Status |
|---|---|---|
| Terminate at a reverse proxy or sidecar | Theorems hold behind the proxy (E5) | v1 |
| Call rustls or OpenSSL through FFI | Contracts become axioms; verification stops at MIR | Rejected |
| TLS 1.3 in Rattle | Fully verified | Long-term research |

## Guarding against weak proofs

- Library crates default to `#![never_panics]` or `#![total]`. A panicking stub would otherwise satisfy any `ensures`.
- `tools/ci/wrong_versions.py` checks that deliberately wrong implementations fail verification. Some requirements have none that counts yet: `without_wrong_version` in `tools/ci/policy.json` lists them, and `trace.py` the versions that only a hand-written proof refuses, which shows little.
- `tools/ci/policy.py` fails if a `BUILD.bazel` of this repository lists an axiom or skips a proof that `tools/ci/policy.json` doesn't allow. It reads declarations, not verdicts, and doesn't look at Rattle's own libraries.
- The maintainer approves each change to a requirement or a specification before it is merged. No setting of the repository enforces it.
- Specifications and contracts are reviewed for forms that mislead, with the `spec-review` skill. Rattle refuses a few of them, and Rill has no tool of its own for the rest.
- Some files in `proofs/` show by an example that a premise can hold. Nothing checks that every precondition can be met.

## Releases and deployment

There has been no release yet.

- `release.yml` is written to build without caches, because Rattle lists stale caches as a known hole. For a pushed tag it attests how the executables of `examples/` were built, and drafts a release with them, their SHA-256, the build's log, their axioms and the commits that built them. A person publishes the draft. See [releasing.md](releasing.md).
- [deployment.md](deployment.md) says how to check an executable against that evidence. This can't be tried before the first release.
- CI's cache is written only by builds on `main`.
- Rattle is pinned in `third_party/rattle`. [rattle-issues.md](rattle-issues.md) lists its known issues with what each means for Rill. None of those risks has been accepted yet (REQ-REL-001). [updating-rattle.md](updating-rattle.md) says how its fixes are taken in (REQ-REL-002).
