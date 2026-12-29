# Requirements

This is the authoritative list of Rill's requirements. Each one has a stable ID, `REQ-<AREA>-<NNN>`. IDs are never renumbered or reused. Specifications, proofs and tests cite a requirement with `@req REQ-AREA-NNN`.

**Method** says how a requirement is met:

| Method | Meaning | Enforced by |
|---|---|---|
| Proof | Checked by AnTT as part of a verified build | `bazel build` in CI |
| Test | Checked by tests, fuzzing or benchmarks, for properties that Rattle cannot state | `bazel test` in CI |
| Review | Approved by a person: specifications, trust assumptions, configuration | Code owner review |
| Operations | Met by how Rill is deployed and monitored | Release checklist |

**Target** is `v1` for the first stable release, or `later`.

## What Rill guarantees

Rill proves **safety**: nothing bad happens, and every response it sends is a correct one. It does not prove, and cannot state in Rattle:

- liveness: that a request is eventually answered, or that nothing deadlocks
- latency, throughput or memory bounds
- the absence of aborts from stack overflow or heap exhaustion
- timing side channels
- the correctness of the kernel, the network, a TLS terminator or a database server, which appear as explicit assumptions of every theorem

These are covered by tests and operations. See [trust-model.md](trust-model.md).

## Process (PROC)

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-PROC-001 | Requirements are written here, with IDs, and agreed before any formal specification. | Review | v1 |
| REQ-PROC-002 | Formal specifications (`specs/` and public contracts) are written before implementations and cite the requirements they meet. | Review | v1 |
| REQ-PROC-003 | No change to a requirement or a specification is merged without a person's approval, whoever wrote it. | Review | v1 |
| REQ-PROC-004 | Implementations and proofs may be written by people or by AI; a verified build decides whether they are correct. | Proof | v1 |
| REQ-PROC-005 | Merging to `main` requires a passing verified build and passing tests in CI. | Test | v1 |
| REQ-PROC-006 | A change to a specification re-verifies every proof that depends on it. | Test | v1 |
| REQ-PROC-007 | CI fails if an `@req` tag cites a requirement that does not exist. | Test | v1 |
| REQ-PROC-008 | CI lists the v1 proof requirements that no specification cites yet; the list must be empty for a release. | Test | v1 |

## Verification policy (VER)

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-VER-001 | Every public API has a machine-checked contract. | Proof | v1 |
| REQ-VER-002 | Specifications (`specs/`), implementations (`src/`) and proofs (`proofs/`) are kept apart. | Review | v1 |
| REQ-VER-003 | No released crate or dependency skips proofs (`proved = False`, `unproved`). | Test | v1 |
| REQ-VER-004 | Proofs use only allowlisted axioms; the allowlist starts empty. | Test | v1 |
| REQ-VER-005 | Assumptions about the environment are theorem premises, never axioms, and are documented. | Review | v1 |
| REQ-VER-006 | Library crates default to `#![never_panics]` or `#![total]`, so a panicking stub cannot satisfy a postcondition vacuously. | Test | v1 |
| REQ-VER-007 | Libraries contain no `todo!` or `unimplemented!`. | Test | v1 |
| REQ-VER-008 | Every precondition of a public function comes with a lemma that some input satisfies it. | Proof | v1 |
| REQ-VER-009 | Each major specification has deliberately wrong implementations whose verification CI expects to fail. | Test | v1 |
| REQ-VER-010 | A release is built without caches and produces evidence: each executable's SHA-256, its verdict, its axioms, and the Rattle and Rill commits. | Test | v1 |
| REQ-VER-011 | A deployed executable can be checked against the release evidence. | Operations | v1 |
| REQ-VER-012 | No foreign function calls. Any exception changes the verification boundary and needs its own approved requirement. | Review | v1 |

## I/O (IO) — `rill-io`

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-IO-001 | Non-blocking TCP listen, accept, read, write, shutdown and close. | Proof | v1 |
| REQ-IO-002 | Readiness through epoll, treated as a hint: spurious readiness never breaks safety. | Proof | v1 |
| REQ-IO-003 | File descriptors are owned values; leaking or closing one twice is a type error. | Proof | v1 |
| REQ-IO-004 | Reads and writes have contracts over the system call log: which descriptor, which bytes. | Proof | v1 |
| REQ-IO-005 | Another thread can wake an event loop (eventfd). | Proof | v1 |
| REQ-IO-006 | SIGTERM and SIGINT arrive as events. | Proof | v1 |
| REQ-IO-007 | UDP send and receive. | Proof | later |

## Runtime (RT) — `rill-runtime`

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-RT-001 | Spawning and running asynchronous tasks. | Proof | v1 |
| REQ-RT-002 | Uses every core: several processes of one program, such as one per core, can serve one port. Each has its own event loop, memory and connections, and the kernel deals new connections out to them. This is off unless it is configured, so that a second server on a taken port ends instead of taking a part of the clients. | Test | v1 |
| REQ-RT-003 | A finished task is never polled, and no task is queued twice. | Proof | v1 |
| REQ-RT-004 | A woken task that is neither finished nor running is in the run queue. | Proof | v1 |
| REQ-RT-005 | A task's output reaches its join handle exactly once. Here that is said of a scope of tasks that is over: if no task failed, it has given one output for each task, in the order of the tasks, and each is one that the task's policy allows after what that task asked and was told. If a task failed, the scope gives that failure and no output. That a task or a scope ends is not claimed, as [Rattle can't state it](trust-model.md). | Proof | v1 |
| REQ-RT-006 | Timers and timeouts; an expired operation is cancelled and its `canceled` clause holds. | Proof | v1 |
| REQ-RT-007 | Asynchronous semaphore, notify, oneshot and bounded channels. | Proof | v1 |
| REQ-RT-008 | Every asynchronous primitive states in its contract what cancelling it leaves behind. | Proof | v1 |
| REQ-RT-009 | A channel delivers a duplicate-free subsequence of what was sent, in order. | Proof | v1 |
| REQ-RT-010 | A task belongs to a scope, or is left for later explicitly. A scope that is dropped cancels its tasks. | Proof | v1 |
| REQ-RT-011 | Task scopes; cancelling a scope cancels its tasks. | Proof | v1 |
| REQ-RT-012 | Bounded queues and semaphores limit accepted work (backpressure). | Proof | v1 |
| REQ-RT-013 | On shutdown, no new work is accepted and in-flight work is given a deadline to finish. That it finishes in time is tested. The server has 20 seconds if nothing else is set, from its first reading of the monotonic clock after it read the signal. As in REQ-HTTP-023, whether they are up goes by a reading right after it has waited. A second SIGTERM or SIGINT has the same effect as if they were up, and the server looks for one after each time that it has waited. Linux doesn't queue equal signals (signal(7)), so two that come before the server has read the first count as one. The server doesn't read from a client whose request waits for the database, so it may not notice that this client has gone. Then it stays until the request is done, at worst until its time is up. That a run comes to an end is not proved. | Proof | v1 |
| REQ-RT-014 | A poll budget keeps one task from monopolising a core. | Test | v1 |
| REQ-RT-015 | A work-stealing scheduler. | Proof | later |

## HTTP (HTTP) — `rill-http`, `rill-protocol`

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-HTTP-001 | Types for methods, status codes, headers, URIs, requests and responses, each with the value range of RFC 9110 as an invariant. | Proof | v1 |
| REQ-HTTP-002 | The HTTP/1.1 request head parser is sound and complete with respect to the ABNF of RFC 9112. It checks the request-target only for visible ASCII; REQ-HTTP-017 checks its form. | Proof | v1 |
| REQ-HTTP-003 | Serialized responses match the ABNF of RFC 9112. | Proof | v1 |
| REQ-HTTP-004 | Requests with both `Content-Length` and `Transfer-Encoding`, conflicting `Content-Length` values, `chunked` not last, or `Transfer-Encoding` in HTTP/1.0 are rejected (no request smuggling). | Proof | v1 |
| REQ-HTTP-005 | Configurable limits, with safe defaults, on the request line, header count and size, and body size. | Proof | v1 |
| REQ-HTTP-006 | A malformed request gets a defined error response and the connection is closed, without panicking. | Proof | v1 |
| REQ-HTTP-007 | On every connection, the bytes written are a prefix of the correct responses to the requests read, in order. | Proof | v1 |
| REQ-HTTP-008 | Each request gets exactly one response, in request order (pipelining), up to the one whose response says that the connection closes. A server that stops may close a connection before that (REQ-RT-013). | Proof | v1 |
| REQ-HTTP-009 | Keep-alive; the connection closes after `Connection: close`, HTTP/1.0 or an error, and when the server stops (REQ-RT-013). | Proof | v1 |
| REQ-HTTP-010 | Streaming request and response bodies, including chunked encoding. | Proof | v1 |
| REQ-HTTP-011 | Separate timeouts for receiving headers and bodies. | Proof | v1 |
| REQ-HTTP-012 | The HTTP parser is fuzzed. | Test | v1 |
| REQ-HTTP-013 | WebSocket (RFC 6455). | Proof | later |
| REQ-HTTP-014 | HTTP/2 (RFC 9113, HPACK RFC 7541). | Proof | later |
| REQ-HTTP-015 | HTTPS. In v1, TLS is terminated by a reverse proxy in front of Rill. | Operations | v1 |
| REQ-HTTP-016 | HTTP/3 is out of scope for now. | Review | later |
| REQ-HTTP-017 | Before routing, the request-target has a form of RFC 9112 §3.2 that its method allows, and the `Host` value is `uri-host [ ":" port ]`. | Proof | v1 |
| REQ-HTTP-018 | Requests whose HTTP major version is not 1, HTTP/1.1 requests without `Host`, and requests with more than one `Host` are rejected (RFC 9112 §3.2). | Proof | v1 |
| REQ-HTTP-019 | An HTTP/1.1 or later request with `Expect: 100-continue` gets `100 Continue` before the server waits for its body, unless the server answers it without reading the body. The expectation is ignored in HTTP/1.0 requests (RFC 9110 §10.1.1). | Proof | v1 |
| REQ-HTTP-020 | Every final response carries exactly one `Date` field, in IMF-fixdate, with the time it was generated (RFC 9110 §6.6.1, §5.6.7); a `100 Continue` has none. The server reads the system's real-time clock each time it wakes, right after the monotonic one; if that one can't be read, it stops. The date of a reply is the last such reading before one moment. If the handler asked the database, this is the moment at which the server had the last answer, or gave up on it. Otherwise it lies after the server read the request whole and before it began to write the reply. That it is then the moment at which the application gave the reply is how the server is built, and not proved, since a handler's return leaves no trace in the system calls. The date of the 408 that the server itself gives (REQ-HTTP-024) is the last reading before the server began to write it. The date of any other refusal is one of the readings from the last one before the server read from that client for the last time to the last one before it first tried to write the refusal. A response goes without a `Date` from the server, as RFC 9110 §6.6.1 has it for a server without a clock, only if at the reading that would be its date the clock could not be read or said a time outside the years 1970 to 9999. Once the server has tried to write a response, its `Date`, or that it has none, stays. A `Date` that the application gives stands, and is the application's to answer for, if it is the IMF-fixdate of a second that Unix time counts in those years, so of no leap second. Otherwise the server treats it as if it were not there. The application can't give two. The clock can be set back, so a later response may have an earlier date. | Proof | v1 |
| REQ-HTTP-021 | When the server closes a connection, it first shuts down writing and then reads, with reads of at least 16 KiB, and discards input until the client has ended its side, but for no longer than a configured time, before it closes, as RFC 9112 §9.6 describes. It closes without that, and before it waits again, if it has no place for the connection (REQ-HTTP-025), the client has ended its side, a call on the connection has failed, which the shutdown may be too, a write has taken nothing, or the server can't go on because the clock, epoll or the listener failed, or the server's own time to stop is up (REQ-RT-013). A read or write that would have to wait, or that a signal interrupted, has not failed in this sense. The configured time is 5 seconds if nothing else is set. It runs from the server's first reading of the monotonic clock after the shutdown, and what comes does not start it again. The time of REQ-HTTP-022 no longer counts then. As in REQ-HTTP-023, whether it is up goes by a reading right after the server has waited for its connections, and the server then reads once more before it closes. What it discards is not part of a request, so what other requirements say of reading requests (REQ-HTTP-020, REQ-HTTP-023, REQ-HTTP-026) does not concern it. nginx reads on for up to 30 seconds in all, and closes after 5 without input. A closing connection keeps one of this server's places, whose number is fixed, so its time is shorter. An application that takes large uploads over slow connections may need more. This lets a client receive the last response before a reset, but that depends on the network and is not claimed. | Proof | v1 |
| REQ-HTTP-022 | No read or write of a connection waits for its client. When the server has waited a configured time for a client and no bytes moved on its connection, to or from it, the client's time is up and the server closes the connection. What the client sent by then still counts: the time that the server spends on other clients makes nobody late whose input has come, as far as one read of at least 16 KiB takes it. In the same way, the server makes one more write of a response that is left before it closes, and if some bytes go, the time starts again. After a write that sent only part of a response, the server does not close the connection until it has sent the rest, or that time is up, or a later read or write fails or a write takes nothing, or the kernel cannot watch the connection, or the server itself stops. A read or write that fails only because it would have to wait has not failed in this sense. Once the server is told to stop, it no longer reads what a client without an open request has sent, also if that came in time (REQ-RT-013). That the kernel keeps to the limit is not claimed. | Proof | v1 |
| REQ-HTTP-023 | A client has a configured time to send each head, and another to send each body, in total and however it splits the bytes. The time runs from the server's first reading of the monotonic clock after it began to wait for that head or body, or after it last sent something. Whether the time is up goes by a reading right after the server has waited for its connections, and it waits no longer than until the first of their deadlines, rounded up to a millisecond. Input that has come by that reading is read once more, with one read of at least 16 KiB, and so is input that comes until the server makes that read. A head or body that is complete with that read is in time, and the time for what follows it, such as the body after a head, begins as usual. Otherwise the server reads no more of the request and closes the connection, as REQ-HTTP-024 says. Input that REQ-HTTP-021 discards on closing is not part of a request. While the server stops, it waits for a head or body no longer than until its own time is up, and then closes the connection without a response. It answers no request that begins after the open one, even if its bytes came with the same read (REQ-RT-013). That the kernel keeps to the limit is not claimed. | Proof | v1 |
| REQ-HTTP-024 | A client's time is up when that of REQ-HTTP-023 is, or when the server has waited for its request as long as REQ-HTTP-022 allows and got nothing. A read that got some bytes leaves the time of REQ-HTTP-023 running. If part of a request has come by then, the server answers it with 408 and `Connection: close`, after the responses to the requests before it, and then closes the connection (RFC 9110 §15.5.9). The client has the time of REQ-HTTP-022 anew to take the 408, but while the server stops, no longer than until the server's time is up, and once that is up, it sends no 408 to a client that has none yet. If nothing has come, or only empty lines, or if a read has told it that the client ended its input, it closes the connection without a response. The server itself sends a 408 for no other reason. What status an application gives a complete request is not limited here. | Proof | v1 |
| REQ-HTTP-025 | The server, by which one process is meant if several serve the port (REQ-RT-002), serves many connections at once: while it waits for one client, it accepts, reads and answers others. Between two waits, it reads from each connection at most once and accepts at most one, so a client that keeps sending does not keep it from the others, and before it waits again it turns to every connection that the last wait reported to have input or room, up to 64 at once. The size of its table of connections is configured, and it closes a connection that has no place there at once. An error of one connection does not stop it, nor does a lack of descriptors or of memory in the kernel when it accepts one or begins to watch it. If it could not accept a client that may still be there, it tries again only after its next wait, for which it then asks for 100 ms at most. One handler runs at a time, and handlers take turns only where one asks the database a question: while its request waits for the answer, the server goes on with other requests, so a handler can't assume that shared memory is as it was before the question. A handler that asks nothing is not interrupted. Each request that asks has a database connection to itself until its reply, one of at most a configured number. If none is free, it waits in line, and before the server waits again it gives each that is free to the first in line. While a request asks on a connection, the server opens others for those in line, up to the configured number; otherwise it opens one at a time. The server also goes on with other requests while it makes a connection and logs in, which together have a configured time from the server's first reading of the clock after it began, whatever the database sends meanwhile, and once it finds after a wait that this is over, it tries at most once more to read and to write; between two waits it computes at most 1023 rounds of passwords' keys, for all connections together, besides the first round of each key. After it failed to make one, and while a request asks on a connection, the server opens no other for a second, and then one at a time until one that it began later succeeds; those in line keep waiting. A request waits in line for no longer than a configured time, 30 seconds if nothing else is set, which runs from the server's first reading of the clock after the request got in line, and doesn't end when a connection begins to be opened. As in REQ-HTTP-023, whether it is up goes by a reading right after the server has waited, and the server waits no longer than until the first such time is up, rounded up to a millisecond. It then first reads once wherever that wait reported something from the database, and gives each connection that is free. A request whose time is up and that is still in line is told that none came free, and nothing is asked for it. No connection is opened for it any more. If the server fails to make a connection while no request asks on a connection, none is free and none is being opened, every request in line whose client is still there is told so, and so is any that joins them before the server waits again; it tries again only for a later one. Before a request gets a connection that was unused while the server waited, the server looks at it, and replaces it if the database has closed it or anything came on it; until that look it counts as free. A request that a client sends once it has the response to another from the same server is given to the application later than that one. Once it is told to stop, it accepts nobody, closes the connections without an open request, and lets requests that wait for the database finish until its time is up, also those whose client has gone. Then it closes the remaining connections, and its connections to the database, whether a request still waits for them or not (REQ-RT-013). | Proof | v1 |
| REQ-HTTP-026 | While 64 KiB or more of a connection's responses are unsent, the server gives the application no further request of that connection, whatever the client has sent; nor does it once a call on the connection has failed or the client's time is up. It reads no more from the connection either, until it has answered all complete requests that it has read, up to one whose response says that the connection closes. Before it waits again, it has more responses to send, or has answered them all up to one that waits for the database, so no request waits for its client to send something else. A single response may be longer. | Proof | v1 |

## Web framework (WEB) — `rill-service`, `rill-web`

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-WEB-001 | A router from method and path to handler, with paths written as `/users/{id}` and `/{*rest}`. Two routers can be joined into one, which answers as one router with the routes of both, and a router can be put under a prefix of one name: under `/users`, its `/` is `/users`, not `/users/`, and its `/{id}` is `/users/{id}`. | Proof | v1 |
| REQ-WEB-002 | Conflicting routes fail the build, also where they come from routers that are joined, and so does putting two routers under the same prefix of one table of prefixes. Routers that are joined may share a prefix if none of their routes conflict. | Proof | v1 |
| REQ-WEB-003 | A matching route calls its handler; a matching path with another method gives 405 with `Allow`, except as REQ-WEB-017 says; anything else gives 404. | Proof | v1 |
| REQ-WEB-004 | Handlers are plain `async fn`s whose argument types say what to extract: path, query, JSON, state, headers. | Proof | v1 |
| REQ-WEB-005 | When extraction fails, the handler is not called and a defined 4xx is returned. | Proof | v1 |
| REQ-WEB-006 | Only the last handler argument may consume the request body. | Proof | v1 |
| REQ-WEB-007 | Handler results convert to responses type-safely; mapping an error type to a status is a total function. | Proof | v1 |
| REQ-WEB-008 | Each handler can state preconditions, postconditions, state transitions, effects and its authorization policy as a contract. | Proof | v1 |
| REQ-WEB-009 | The router's specification, which responses it may give to which requests, is built from its handlers' contracts. | Proof | v1 |
| REQ-WEB-010 | A value proving authentication can only be created by passing authentication. | Proof | v1 |
| REQ-WEB-011 | Authorization policy is one AnTT predicate, and protected operations require evidence of permission under it. | Proof | v1 |
| REQ-WEB-012 | Within one process, shared state changes follow a transition specification and are linearizable under concurrency. Processes share only what they keep elsewhere, as in the database. | Proof | v1 |
| REQ-WEB-013 | Middleware for logging, timeouts, size limits, CORS and authentication, each with a contract that transforms the inner service's specification. | Proof | v1 |
| REQ-WEB-014 | By default, responses do not reveal internal error details. | Proof | v1 |
| REQ-WEB-015 | OpenAPI descriptions are generated from route definitions. | Test | v1 |
| REQ-WEB-016 | User-facing documentation of guarantees is generated from formal specifications. | Test | later |
| REQ-WEB-017 | OPTIONS for a path that has routes, but none for OPTIONS, gives 204 with an `Allow` that lists the path's methods and OPTIONS. | Proof | v1 |
| REQ-WEB-018 | A JSON argument is read from a body whose single `Content-Type` is `application/json`, with any parameters, and that has no `Content-Encoding`; otherwise the reply is 415. A body that is not JSON gives 400, one past a limit 413, and JSON that is no value of the argument's type 422. The 415 comes before the others. After it, a body with too many bytes always gives 413, and one that is not JSON and is also past another limit gives 400 or 413. | Proof | v1 |
| REQ-WEB-019 | A handler's result written as JSON gives 200 with `Content-Type: application/json` and a text of the value. | Proof | v1 |
| REQ-WEB-020 | A form argument is read as in REQ-CODEC-010 from a body whose single `Content-Type` is `application/x-www-form-urlencoded`, with any parameters, and that has no `Content-Encoding`; otherwise the reply is 415. It is read as UTF-8 whatever a `charset` parameter says, as the URL Standard has it. One with more than 1000 pieces between its `&`s, empty ones included, gives 413. A form that is no value of the argument's type gives 422. A query argument is read in the same way from the request-target's query, and one that is no value of its type, or has more than 1000 pieces, gives 400. Either can also be taken as its names and values in their order, repeated ones included, as bytes that need not be UTF-8. | Proof | v1 |
| REQ-WEB-021 | A header argument is read from all the values that the request gives a field, in their order, by the argument's type, which also names the field and says what a request without it gives. Names are compared without case. Values that the type does not read give 400. A type may ask for a single value, and then two fields of that name are refused and not joined or picked from; one field whose value holds a comma is still one value, as it may be what a proxy made of two. Text is UTF-8, and a type that takes other bytes reads the values itself. No argument can be named `Host`, whose value a server has to ignore when the request-target names the host (RFC 9112 §3.2.2). | Proof | v1 |
| REQ-WEB-022 | A path argument may have any of the types that a form's field may have by REQ-CODEC-010, REQ-CODEC-011 and REQ-CODEC-012. It is read from the captured text after percent-decoding, where `+` stays a `+`. A capture that is no text of the type, or that encodes a `/`, gives 400. | Proof | v1 |
| REQ-WEB-023 | The OpenAPI description of an operation is never narrower than what its handler reads: a request from which every argument of the handler is read meets the parameters and the body that the operation describes, if whatever an application itself writes of a description, such as a schema or that a name is required, is true of what its own code reads, also where it is a part of another description. The description may be wider, since JSON Schema cannot say everything that a decoder checks. A text in a path, a query, a header or a form counts as the decimal number, `true` or `false` that it spells where the schema asks for a number or a boolean, and else as a string, a form counts as an object of its names, and a body that is left out counts as an empty one. This is said only of requests that a schema can describe: their text is UTF-8, and no JSON object in them, and no form, has a name twice. | Proof | later |
| REQ-WEB-024 | A PUT with a `Content-Range` field, whatever its value, asks to replace only a part of the resource (RFC 9110 §14.5), which Rill's arguments don't support. An argument that reads the content gives 400 for it, before what REQ-WEB-018 and REQ-WEB-020 say of the content and its type. With any other method such an argument ignores the field (§14.4). | Proof | v1 |
| REQ-WEB-025 | A handler can take a request's preconditions as an argument, which reads `If-Match` and `If-None-Match` as RFC 9110 §8.8.3, §13.1.1 and §13.1.2 define them. The handler tells it what the target resource has now: no representation, one without an entity tag, or one with an entity tag. It then says whether the method may be performed, and if not, gives a failure that the handler can answer with. `If-Match` is looked at first, and compares tags strongly; `If-None-Match` compares them weakly. A condition that is false gives 412. A field that is there but is neither `*` nor a list of entity tags gives 400, so that nothing is changed under a condition that was not understood. Both fields are ignored for CONNECT, OPTIONS and TRACE, and `If-None-Match` also for GET and HEAD, where a false one would need a 304. An entity tag can't be made with bytes that the RFC does not allow in one. A handler's arguments are read before it runs, so a body that one of them refuses is refused before any condition is looked at. The answer is about what the handler said the resource has. It does not promise that the resource is still so when the handler changes it: where others can change it in between, as in a database, the application has to make the check and the change one step. A handler that does not take the argument ignores both fields, and Rill refuses nothing on its behalf. RFC 9110 §13.1.1 and §13.1.2 ask the origin server to evaluate them, so the handler of a resource that has versions should take it. | Proof | v1 |
| REQ-WEB-026 | A handler can say of its 200 which version of the resource it holds, by an entity tag, and whether the client's own cache may keep it. The reply then has an `ETag`, and a `Cache-Control` that is `no-store`, or, only if the handler says so, `private, no-cache`: no shared cache may keep it, and the client has to ask before each use. Any other `Cache-Control` is taken out, and so are `Surrogate-Control`, `X-Accel-Expires` and every field whose name ends with `-Cache-Control`. The reply of a guarded handler has to be `no-store`. A service can be wrapped so that every 200 whose first `ETag` field holds an entity tag is compared with its request, if that is a GET or HEAD (RFC 9110 §13.2.2). If `If-Match` is false or can't be read, the client gets 412 or 400. Otherwise, if `If-None-Match` is `*` or names the tag, compared weakly, it gets a 304 in place of the 200, and only then. An `If-None-Match` that can't be read counts as true. The 304 has no content and every field of the 200, unchanged, except `Content-Type`, `Content-Encoding`, `Content-Language`, `Content-Disposition` and `Content-Digest`. Dates are not read: a 200 with a `Last-Modified` passes unchanged if the request has an `If-Unmodified-Since` and no `If-Match`. All other replies pass unchanged. The wrapping keeps no handler from changing something, so it does not protect a change that a GET makes. These are for the application to make sure of, and not promised: that the tag changes when the content, its media type or anything else that matters to a client does, such as the origins that a CORS policy allows, since a client with the version keeps the permissions that came with it; that a reply which depends on fields of the request says so in `Vary`; that users who see different content get different tags; that a resource with a modification date says it; that a tag may be sent with the reply to a write (RFC 9110 §9.3.4); who may keep a reply whose `ETag` a handler wrote itself; that a cache is not set up to obey some other field; and that a 304 which a handler gives by itself is right. | Proof | v1 |
| REQ-WEB-027 | No reply of a guard, whether it is the guard's own 401 or 403 or its handler's, is for a cache to keep: it has `Cache-Control: no-store`, and none of the fields that some caches obey before that one, which are `Surrogate-Control`, `X-Accel-Expires` and every field whose name ends with `-Cache-Control`. A handler that would send one is refused when the program is built. This holds for a handler that asks questions too. These are for the application to make sure of, and not promised: that a cache is not set up to obey some other field, or to keep replies whatever they say; and that what is put around a guard doesn't change its replies. | Proof | v1 |
| REQ-WEB-028 | A service can be wrapped so that its refusals say something. Then a reply with a status from 400 to 599, no content and no field that describes content gets content, and a `Content-Type`. By default this is a problem details object of RFC 9457, as `application/problem+json`, with the status as `status` and, as `title`, the phrase that RFC 9110 or RFC 6585 gives the status, if they have it. The application can give other content instead, or none, chosen by the status alone. So the content never depends on the request, on what the application holds, such as its data or settings, or on why it refused, and two refusals that were the same, content included, stay the same. The status and every other field stay as they were, `Allow`, `WWW-Authenticate`, `Retry-After`, `Set-Cookie` and `Cache-Control` among them, so a reply that no cache was to keep still says so. Every other reply passes unchanged. The fields that describe content are `Content-Type`, `Content-Encoding`, `Content-Language`, `Content-Disposition`, `Content-Digest`, `Content-Location` and `Repr-Digest`. The method doesn't matter: where an application gives HEAD the reply that it gives GET, both get the same `Content-Type`, and the server leaves out the content for HEAD. An application may also treat the two differently, such as in an access policy. One that leaves out the content of a refusal for HEAD has to say that content's `Content-Type`, or the wrapping takes the reply for one without content. Without the wrapping no reply is changed. What the server refuses by itself, before the application is asked, has no content in either case. | Proof | v1 |
| REQ-WEB-029 | If a handler's output type says which statuses it gives, the operation's description names each of them, and the handler's output has no other. A media type that is named with a status is that of every such output, and one of them is if several are named. If the status is also named without a media type, such an output may have any content or none, and the description names no media type for it. The build proves this of a type before a handler with it can be described so. A type may name more than it gives. An application that writes a description itself has to see to it that what it says there is true, also if it takes over the description of another handler. All of this is said of the handler's output only. A route also gives other replies: the refusal of an argument, that of an access control, one that the router or the server gives by itself, and one that a layer around the router gives in place of the output, such as the 304, 412 or 400 of REQ-WEB-026 for a 200. In the description such a reply comes under its status if that is named, and may have other content than is named there. For all statuses that aren't named every operation has `default`. A layer that passes on the output's status keeps a named media type too, and may give content to a refusal for which none is named (REQ-WEB-028). A reply to HEAD has no content, also where the operation names a media type. If a handler's output type isn't described so, the operation has only `default`, and nothing is promised of its replies. | Proof | v1 |
| REQ-WEB-030 | An access policy can take the token that a request sends in `Authorization` with the scheme `Bearer`, read as RFC 9110 §11.4 and RFC 6750 §2.1 write it. The scheme's name may be in any case, and one space or more follows it. The token is everything after those spaces, as it was sent, and it isn't empty. A request without the field, with more than one, with another scheme or with nothing after the scheme has no such token. That a token has the syntax of RFC 6750 (`b64token`) isn't checked. Such a token proves nothing by itself: the application compares it with one that it knows, or reads it by its own rules. | Proof | v1 |

## Serialization (CODEC) — `rill-codec`

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-CODEC-001 | JSON encoding and decoding. | Proof | v1 |
| REQ-CODEC-002 | Decoding inverts encoding: `decode (encode v) = v`. | Proof | v1 |
| REQ-CODEC-003 | Encoded output matches the grammar of RFC 8259. | Proof | v1 |
| REQ-CODEC-004 | Input size, nesting depth and element counts are bounded; larger input is rejected. | Proof | v1 |
| REQ-CODEC-005 | Invalid UTF-8 and unpaired surrogates are rejected. | Proof | v1 |
| REQ-CODEC-006 | Encoders and decoders for structs and enums are derived with `macro_rules!`. | Proof | v1 |
| REQ-CODEC-007 | `application/x-www-form-urlencoded` and query strings. | Proof | v1 |
| REQ-CODEC-008 | Decoding JSON loses nothing that the text says: a number keeps the text it was written in, and an object keeps all its members in their order, repeated names included. White space and the way a string is escaped are not kept. Encoding writes the members as they are given, so that names are unique (RFC 8259 §4) is up to the caller. | Proof | v1 |
| REQ-CODEC-009 | A type says what a derived decoder makes of a field that is left out of the object. Of the types that Rill provides, only `Option` allows it: left out and `null` both mean no value. An `Option` without a value is written as `null`, so a value inside one that is itself written as `null` is read back as no value. | Proof | v1 |
| REQ-CODEC-010 | A decoder from the name and value pairs of a form is derived for a struct whose fields are read from text: `String`, `u64`, `bool` and an `Option` of these. A name may be given at most once for a field, and pairs that no field has the name of are ignored. A `u64` is decimal digits below 2^64, where leading zeros are allowed and a sign is not, and a `bool` is `true` or `false`. A field that is left out is what its type says, as in REQ-CODEC-009. An empty text is there, so it is read as the type, and is no `u64`, not even in an `Option`. Text for a `String` that is not UTF-8 is refused, where the URL Standard would put U+FFFD in its place. | Proof | v1 |
| REQ-CODEC-011 | `u32`, `i32` and `i64` are read from JSON and from the text of a form's field, and written as JSON, like `u64`. A form's field may have one of these types, or an `Option` of one, besides those of REQ-CODEC-010, and an empty text is none of their numbers, not even in an `Option`. Each takes the numbers that it can hold and no others: one out of its range is refused, never wrapped, cut or rounded. For the signed types a `-` may stand before the digits, and `-0` is 0; a `+` is refused. Leading zeros are allowed in a form, after a `-` too. In JSON the decoder refuses them, as RFC 8259 §6 has it; the conversion from a number that a program made itself, with a text that is no JSON, does not check that again. A number with a fraction or an exponent, such as `1.0` or `1e2`, is refused even if its value is whole. | Proof | v1 |
| REQ-CODEC-012 | Two types are for the inputs of an HTML form. A `Checkbox` is checked if its field is `on`, which a browser sends for a checkbox without a `value`, and unchecked if the field is left out; any other text is refused. An `OrBlank` of a type that REQ-CODEC-010 or REQ-CODEC-011 reads has no value if its field is empty or left out, and else reads the text as that type. | Proof | v1 |
| REQ-CODEC-013 | A JSON value that a program puts together itself can be written once it has been checked. The check takes exactly the values whose numbers follow the grammar of RFC 8259 §6 and that have at most 128 arrays and objects inside each other. | Proof | v1 |
| REQ-CODEC-014 | The value of a header field that is defined as an Item of Structured Fields is read by the algorithms of RFC 9651 §4.2, with a value of any type of its §3.3 and with its parameters. A text on which they fail is refused. So is one with more than 256 parameters, the number that §3.1.2 asks for. | Proof | v1 |

## Persistence (DB) — `rill-db`

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-DB-001 | The PostgreSQL wire protocol (v3), implemented in Rattle without foreign code. | Proof | v1 |
| REQ-DB-002 | Queries always bind their parameters; there is no API that builds SQL by concatenating strings. | Proof | v1 |
| REQ-DB-003 | The schema is a formal specification, from which typed rows and query functions are generated. | Proof | v1 |
| REQ-DB-004 | A pool never lends one connection to two borrowers, and every returned connection is outside a transaction. | Proof | v1 |
| REQ-DB-005 | A transaction must end in commit or rollback. | Proof | v1 |
| REQ-DB-006 | Assuming the server honours the declared isolation level and constraints, the application's transition specification holds. | Proof | v1 |
| REQ-DB-007 | Idempotency keys: a repeated request returns the first one's result. | Proof | v1 |
| REQ-DB-008 | Databases other than PostgreSQL. | Proof | later |

## Applications (APP)

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-APP-001 | A Rill server has no undefined behaviour. | Proof | v1 |
| REQ-APP-002 | A Rill server only reads and writes its accepted connections, its log output, the runtime's own descriptors and its connections to the configured database. It opens no other files and starts no processes. | Proof | v1 |
| REQ-APP-003 | A Rill server's `main` has a contract stating REQ-HTTP-007 for the application's specification. | Proof | v1 |
| REQ-APP-004 | A Rill server's `main` never panics. | Proof | v1 |

## Developer experience (DX)

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-DX-001 | Routes and handlers read like Axum's: a list of routes and `async fn` handlers. API compatibility is not a goal. | Review | v1 |
| REQ-DX-002 | Templates and examples let developers specify handlers without learning AnTT's internals. | Review | v1 |
| REQ-DX-003 | One command-line tool scaffolds, verifies and releases a project. | Test | v1 |
| REQ-DX-004 | Agent skills guide AI in writing implementations and proofs against a specification. | Review | v1 |
| REQ-DX-005 | Fast builds without proofs are available during development; merging still requires REQ-PROC-005. | Test | v1 |

## Non-functional (NFR)

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-NFR-001 | Throughput and latency targets are set with their benchmark conditions and measured continuously. | Test | v1 |
| REQ-NFR-002 | Performance scales with the number of cores. | Test | v1 |
| REQ-NFR-003 | An aborted process is restarted by an external supervisor. | Operations | v1 |
| REQ-NFR-004 | Structured logs and a `/metrics` endpoint. | Proof | v1 |
| REQ-NFR-005 | Propagation of distributed trace IDs. | Test | later |
| REQ-NFR-006 | `/health` and `/ready` endpoints. | Proof | v1 |
| REQ-NFR-007 | A program that takes the server's or the database's settings from its environment gets them from the one that its process was started with, and no file is read for them. So for the same default port they are the same however often it reads them; that it reads them only once is not proved. Reading the server's settings fails if a name starts with `RILL_` and is unknown, but for one that starts with `RILL_DB_`; reading the database's settings fails if such a name is unknown. That a program reads its settings, ends if that fails, and serves with what it read is for the contract of its `main` to say. | Proof | v1 |
| REQ-NFR-008 | Builds and verification are reproducible: Rattle's commit, the toolchain and all dependencies are pinned. | Test | v1 |
| REQ-NFR-009 | Public APIs and specifications are versioned separately; a compatible specification change comes with a lemma that the new one implies the old. | Proof | v1 |
| REQ-NFR-010 | Each library can be used on its own, and depends only on layers below it. | Test | v1 |

## Release (REL)

| ID | Requirement | Method | Target |
|---|---|---|---|
| REQ-REL-001 | Every known issue in Rattle's threat model is resolved or has a documented, accepted risk. | Review | v1 |
| REQ-REL-002 | Rattle is pinned, with a process for taking in its security fixes. | Review | v1 |
| REQ-REL-003 | Properties outside the proofs (availability, resource exhaustion, latency) are checked by load and soak tests. | Test | v1 |
| REQ-REL-004 | A security audit. | Review | v1 |
