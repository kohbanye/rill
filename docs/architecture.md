# Architecture

Status: draft. It describes the packages that exist, and the plan for the async runtime. What is marked as planned does not exist yet, and its code is a sketch that has not been compiled.

## The theorem

A Rill application is a verified executable whose `main` carries one contract over the system calls it makes. This is an outline, whose names are not those of the code. `examples/users` has a real one.

```rattle
#[never_panics]
fn main() -> ExitCode
    always io { rill_spec.Own (rill_spec.Serves app_spec.App) io.log }
{
    rill::serve(CONFIG, app())
}
```

`Serves App log` holds after every system call, so it covers a server that never stops. It says:

1. **Containment**: the process writes only to accepted connections, its log output, the runtime's own descriptors and its connections to the configured database (REQ-APP-002).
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

| Layer | Package | Contents |
|---|---|---|
| 4 | application | Handlers, their contracts, the application specification |
| 3 | rill-web | Router, handlers, extractors, responses, middleware, authentication, authorization |
| 3 | rill-server | The event loop: sockets, `epoll`, deadlines, settings, and questions to the database |
| 2 | rill-http | HTTP types, the RFC 9110 and 9112 models, the HTTP/1.1 state machine, and `Respond`, which a service implements |
| 2 | rill-codec | JSON, forms, query strings |
| 2 | rill-db | PostgreSQL protocol, pool, transactions |
| 1 | rill-spec | Shared AnTT vocabulary: bytes, comma-separated lists, and which descriptors the system calls left open |
| 0 | Rattle | Pinned in `third_party/rattle` |

Planned: rill-runtime, a per-core executor with timers, synchronization, scopes and shutdown, on rill-io, a reactor with non-blocking sockets, eventfd and signals.

Dependencies only point down (REQ-NFR-010). An upper layer depends on a lower one's `specs/` and `lemmas/`, never on its proofs, so implementations can change without breaking proofs above them.

## Decisions

The rows on the thread-per-core runtime, cancellation, `router!` and `Service::call` are plans, and so are linear sockets, join handles and responders. Of the linear handles only those for the database exist, in `rill-db` and as `rill_server::Link`. Today the server has one thread, routes are values that `Route::get` and its like put together, and a handler that waits for the database is written as its steps.

| Decision | Why |
|---|---|
| **Pure state machines, thin drivers.** Parsers, serializers, routing and protocol state machines are `#[total]` code with no I/O. Of the packages, only `rill-server` and `rill-db` make system calls. A program may make more, such as writing an error, and its `main` states them. | Most proofs then need no reasoning about I/O. |
| **Readiness is a hint.** The reactor is correct whatever `epoll_wait` returns; spurious readiness ends in `EAGAIN`. | Rattle does not model what epoll means, and the theorem should not depend on the kernel being right about readiness. |
| **epoll, not io_uring.** | With readiness, a system call completes inside `poll`, so cancelling a future loses no data. Rattle also has no io_uring or mmap. |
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

### rill-io (planned)

Owned descriptors (`TcpListener`, `TcpStream`, `EventFd`, `SignalFd`) built directly on Rattle's `os::linux` wrappers, with contracts over the system call log. `std::net` is not used because its sockets can only be used from unconfined code.

```rattle
impl TcpStream {
    pub fn try_read(&mut self, buffer: &mut [u8]) -> ReadOutcome
        ensures io { rill_spec.io.ReadStep self.now.fd io.old io.new buffer.new result }

    pub fn close(self) -> Result<(), Errno>
        ensures io { rill_spec.io.Closed self.fd io.new }
}
```

### rill-runtime (planned)

Per-core executor with the task states `idle`, `scheduled`, `running`, `running_notified` and `done`. Its invariants are REQ-RT-003 to REQ-RT-005. A cross-core inbox is a mutex-protected queue plus an eventfd, and tasks are woken only after the lock is released, as Rattle's leveled locks require. Timers are a binary heap whose earliest deadline becomes the `epoll_wait` timeout. Shutdown starts from a signalfd, closes listeners, finishes in-flight requests with `Connection: close`, and closes what remains at the deadline.

### rill-http

It has the types and, in `specs/`, what RFC 9112 asks of them. A `Field`, a `RequestHead` and a `ResponseHead` hold only values in the ranges that the RFCs give them, as an invariant: code that makes a response with a status of 600, a line end in a field's value or a `Content-Length` of its own doesn't build. A 426 is refused too, since it needs an `Upgrade` field, which only the server could send. What else a status asks for, such as the challenge of a 401, is not part of this: `rill-web` asks its handlers for that one, and leaves others, such as the `Content-Range` of a 206, to the application. A head is specified by the texts that stand for it, a chunked body by a function that reads it byte by byte, and what a connection may send by an inductive relation, `ConversesFrom`. The state machine for a connection, in `connection.rt`, takes the bytes that arrived and gives those to send. It does no I/O, and hands each request to a service:

```rattle
pub trait Respond<J> {
    ghost acts: { Self → specs.Acts J };

    fn respond(&self, journal: &mut J, request: &Request) -> Reply
        ensures { Self-Respond.acts self.now journal.old request.now result journal.new }
        ensures framed { specs.is_framed result ≡ true };
}
```

### rill-web

An application puts its routes together from handlers, each with its contract. This is from `examples/users`:

```rattle
let routes = Route::get(b"/", Greeting, Route::get(b"/users/{id}", With(User), End));
rill_server::run(&Router::new(routes), &mut (), PORT)
```

Planned: handlers that are `async fn`s, behind a `Service` whose `call` returns a future with a ghost `serves` relation, and a `router!` macro.

- **Authentication**: an application's `Access` authenticates a principal from the request head. A `Protected` handler names its access, and `handle` requires a proof that this access value authenticated the principal from the request.
- **Authorization**: the same `Access` states the policy as one predicate over the principal, the handler's operation, its captures and the request. `handle` also requires a proof that the policy permits them. `Guard` checks both and otherwise answers 401 with a challenge or 403. No cache is to keep any of these replies: the contract of `handle` asks for `no-store`, and refuses the fields that some caches obey before `Cache-Control`, which are `Surrogate-Control`, `X-Accel-Expires` and every field whose name ends with `-Cache-Control`.
- **Middleware**: a middleware is a service that wraps another, and its `acts` is the inner one's, transformed by a spec. `Limited` refuses content longer than its limit with 413. `Cors` answers preflights from allowed origins and writes every `Access-Control-*` field and `Vary` itself. Its replies are framed whenever the inner service's are. A 413 and an answered preflight leave the journal as it is.
- **Arguments**: a handler's argument is an `Extract`, whose contract says which results it may give for a request. `Json<T>` reads the body as a `T`, for any `T` that is a `FromJson` of rill-codec, under the limits that `T` sets. As a handler's result it is a 200 with a `T` written as JSON, for any `T` that is a `ToJson`. `Form<T>` reads an `application/x-www-form-urlencoded` body, and `Query<T>` the query, for any `T` that is a `FromForm`. `Query<Pairs>` gives the names and values as they are. `Path<T>` reads what a `{name}` or `{*name}` of the pattern captured, percent-decoded, for any `T` that is a `FromText`. A PUT with `Content-Range` sends only a part of a resource, and the arguments that read the content, `Json`, `Form` and `Body`, give 400 for it. A handler that reads `request.body` itself has to look for the field itself. `Header<T>` reads the values of one field of the head, for any `T` that is a `FromHeader`. `Precondition` reads `If-Match` and `If-None-Match`. The handler gives its `check` what the resource has now, and gets a 412 to answer with if a condition is false. Its contract is about what it was given: that the resource doesn't change between the check and the change, as others may do in a database, is for the application to make sure of and to state. A handler that doesn't take `Precondition` ignores both fields.
- **Journal**: a service's contract, `acts`, relates a request and its reply to a journal before and after. The server hands one journal from each call of the service to the next, over all connections, and its contract gives one account of the calls in their order. The replies that clients get are those of the account. A router hands the journal to the handler of the route it finds, and leaves it as it is when it answers by itself. `With` wraps a handler that needs no journal, and `Tracking` one that does. A `Protected` handler gets it as well, and a request that its `Guard` refuses leaves the journal as it is. Every request in the account is one that the server read, at its place, on a connection that it had accepted. An account may still miss a call whose reply was not sent.
- **Questions**: a handler that needs answers from elsewhere, such as from a database, is a `Consult`. It is not to wait for them, which no contract enforces: it returns its next question, with what it keeps meanwhile, or its reply. While its question is open, other requests may change what they share with it, so it can rely only on what it keeps. Its contract, `moves`, says what it may do next, given its questions so far and what it was told. `consult` runs one with a `Source` that answers at once, as in a test, and `rill_server::run_asking` runs one whose questions go to a database. `rill_web::asking::Router` is a router of such handlers. An `Asking` handler gets its arguments as a `Tracking` one does, and asks nothing if they can't be read. `AtOnce` puts a handler without questions into the same table. `asking::Guard` checks the access of a handler that asks, before its first question. `Limited`, `Cors` and `Metered` wrap this router too, and answer what they answer themselves before any question. Extractors have no questions.
- **OpenAPI**: `Router::openapi` returns an OpenAPI 3.2 document of the routes, with an operation for each route that says what the handler reads: the types of `Path`, `Query` and `Header` arguments, and the body of `Json`, `Form` and `Body`. A contract fixes the paths, the methods and their order, and says that each operation is a JSON object. What an operation says comes from the argument types, by `Extract::describe` and by `schema` and `properties` of rill-codec's traits, which the derives write. It is proved that each schema has only JSON's numbers and texts and how deep it may be nested, but not that it is true of the type: tests check that, and a type with its own `from_json` is described as anything until it has its own `schema`. The replies aren't described, nor are the names that `Query<Pairs>` reads, which can be any, and a field that OpenAPI doesn't take as a parameter, such as `Authorization`. Captures are named by position, and routes that end in `{*rest}` are left out, as a path parameter holds one segment.
- **Routes as text**: `Route::get(b"/users/{id}", handler, next)`, and likewise for the other common methods, takes its pattern as text. The build refuses text that is no pattern, and a handler that does not take just what the pattern captures.
- **Metrics**: `Metered` wraps a service and answers `/metrics` in the text format that Prometheus reads, with one counter for each first digit of a status from 2 to 5. The numbers live in its journal, `Metrics`, beside the journal of the inner service, and the server keeps one journal for all connections. A lemma says that after any requests each counter is the number of replies of its class since the start, up to `u64::MAX`, where it stays. Requests for `/metrics` are not counted, and neither are those that the server refuses itself. Whoever reaches the server can read the numbers.
- **Log**: `Logged` wraps a service and notes one line of JSON for each reply, with the method, the path, the status and the length of the content. The line never has the query, a field or content of the request, since these may hold secrets, but it has the path as it was sent. Bytes that could end a text or a line are written as `%` and two digits, and a lemma says that a line is a JSON object on a single line for any request. The lines live in the journal, `Logs`, up to a limit in bytes. A line without room is counted, and `Log::take` tells how many are missing. The server doesn't write the lines out yet.
- **Probes**: `probes(check, next)` adds `GET /health` and `GET /ready` to the routes of `next`. `/health` gives 200 whenever the server answers at all, and `/ready` gives 200 or 503 as the application's `Check` says.
- **Shared state**: an application's state is a `Machine`, whose `apply` takes it from one state to the next as its `step` says. `Shared` keeps it behind a mutex, together with the history of all its commands and their outputs, which exists only in proofs. A client holds a `History`: the first part of the shared history that it has seen, and which entries are its own. `Shared::apply` proves that the command took effect after all that the client had seen, and that the whole is a legal sequential history from the state given to `new`. Any two `History` values of one `Shared` agree on the order, and own no entry twice. The contracts leave three parts of linearizability open. An entry that a client does not own is not promised to be a command that anyone issued, so clients can prove that the commands they own count, but not that nothing else does. Ownership ends with the `History` that holds it: once a client drops that one and keeps only a shared copy, nothing tells its command from an equal one of another client. Real-time order is stated only along a `History` that is passed on. `Client` keeps a `Shared` together with a `History`: as the journal of a server it makes each command take effect after those of all earlier requests, so the counter example proves that no reply misses an addition that an earlier one answered. `apply` is partial: Rattle refuses generic calls under a leveled lock, and Rill promises safety, not liveness.

### rill-codec

`Json` is a JSON value. A number is kept as the text it is written in, so none loses precision, and an object is a list of its members. The grammar of RFC 8259 is a relation between values and texts. `encode` writes a value without white space, and its contract gives the exact bytes and says that they are a text of that value. It takes no value nested deeper than `MAX_DEPTH`. `decode` reads a value under `Limits` on the size of the input, the depth and the number of values. Its contract says that it gives the value of the text whenever there is one within the limits, and otherwise an error that is true of the input. So decoding inverts encoding for every value within the limits.

`FromJson` is a type that JSON values stand for, with its limits on the text, and `ToJson` one whose values are written as JSON. `bool`, `u64`, `u32`, `i64`, `i32`, `String`, and a `Vec` or an `Option` of such a type are both, and lemmas say that reading what was written gives the value back. `ToJson` also declares how many arrays and objects its values may have inside each other. Whatever `to_json` returns keeps to that number, and a handler compiles only if its result type declares at most `MAX_DEPTH`. A `Json` that a program puts together may hold a number such as `01`, which is no JSON, so it is no `ToJson` itself: `Document::new` checks one and gives a `Document`, which is. `#[derive(FromJson, ToJson)]` writes the code of both for a struct with named fields, with up to four values without names or with nothing, and for an enum whose variants hold nothing, up to four values or named fields. `struct Name;` is `null`, empty parentheses are `[]`, and an enum without variants is read from nothing. The other macros that rill-codec exports are there for the derives alone, and change with them. The type may have type parameters, which have to be `FromJson` or `ToJson` themselves. A parameter may have a default, and a trait's name as its bound. Members that no field has the name of are ignored, and a field's name may not be there twice. A field of type `Option` may be left out or be `null`, and is written as `null` if it has no value. So an `Option` of a type that can itself be written as `null`, such as another `Option`, loses that value. A single value without a name is written as it is, and several as an array, which has to have just as many items to be read. A variant is written as `"Name"`, as `{"Name": value}`, as `{"Name": [value, value]}` or as `{"Name": {"field": value}}`, and the fields of a variant follow the rules of a struct's fields. The derive of `FromJson` also writes the type's JSON Schema. The contract of `schema` says that its numbers are JSON numbers, its texts are UTF-8, and it is nested at most 8 deep for each level and 8 more, which `SCHEMA_LEVELS` keeps below `MAX_DEPTH`. It doesn't say that the schema is true of the type. No derive needs a proof of that from the application, nor do the functions that rill-codec has for a schema of one's own. It describes `SCHEMA_LEVELS` types inside each other, and what is deeper as anything, so it ends for a type that holds itself too. A macro can't write a contract in another crate, so the application says in its `specs/Impls.antt` which JSON values the type stands for, and its build proves the derived code against that. `packages/codec/tests/derived` is an example. A type that holds itself, as in a tree, has no largest number of levels, so it can't be derived. Names that start with `rill_` are the macros' own: a constant with one can keep a derive from compiling. `ToJson` can't be derived for a variant with a field that is named like a constant, a unit struct or a constructor in scope, which `Ok`, `Err`, `Some` and `None` always are.

`FromForm` is a struct that the name and value pairs of a form stand for, and `FromText` a type that the text of one field stands for: `String`, the same integer types, `bool` (`true` or `false`) and an `Option` of such a type, whose field may be left out. For what a browser sends, `Checkbox` reads `on` or a missing field, and `OrBlank<T>` a `T` or an empty text. `#[derive(FromForm)]` writes the code, under the same rules as for JSON: a field's name may be given only once, and other names are ignored. The pairs are bytes that are already percent-decoded, and text that is not UTF-8 is refused.

### rill-db

A PostgreSQL v3 protocol machine and driver, using only the extended query protocol with bound parameters. A pool belongs to one thread. It lends at most a fixed number of connections and never waits for one to come back: a borrower that finds none is told so. Opening a connection holds up the thread, within the time limit of each call. `rill-server` doesn't use the pool yet, and keeps one connection for all questions. `Transaction` is linear and must be committed or rolled back. The schema is an AnTT specification. The struct of a row is written by hand and proved to have the schema's columns. Planned: it is generated from the schema, by a generator that need not be trusted, because its output is verified.

`Session::pose` asks a query without waiting for the server. It gives an `Inquiry`, which holds the session until the answer is there, so nothing else can be asked on it meanwhile. `Inquiry::listen` reads once and `Inquiry::send` writes once. While `Inquiry::is_sending` holds, the program waits for both, since a server that is itself sending may take nothing more until it is heard. The contracts tell where an inquiry stands from the bytes that came and went on its own socket, in the order in which they were read and written, whatever the program did elsewhere in between. Only the inquiry may use that socket. An answer that is read before its question is sent ends the session, and so does any part of its last message, `ReadyForQuery`, that is read before the whole question is sent. A faulty server isn't found out if it sends an answer too early that is read later, or if it is early only with the messages in the middle of an answer. For this the socket must not wait (`Session::stop_waiting`), and the program keeps the time limit itself and gives up with `Inquiry::abandon`. `rill-server` asks all its questions this way.

`Value` is a type that a column's values stand for: `i64`, `String`, `bool`, and an `Option` of such a type for a column that may be NULL. An application's own type can be a `Value` too, and has an `Option` if it is also a `Plain`, which has the law that both mean the same. Every value that is written is read back as the same value, so an `Option` of an `Option` is refused: there is only one NULL. It is also written just as the server itself writes it, since the server gives back `t` for `true`. The other way round, whatever is read is written back as it was, so putting back a row that was read changes nothing. A text that no column of the kind gives, such as `007` for an integer, is refused. Whether a number fits a narrower column, such as a `smallint`, is left to the server. "The same" is what contracts can see: a type whose state they can't see, such as a `Cell`, can lose it. It also takes the same impl for reading and writing, where a type has several named ones. `Row` is a struct for the rows of a table: its ghost member `columns` lists each column's name, whether it holds integers, texts or booleans, and whether it may be NULL. `#[derive(Row)]` writes the code, which gives the columns, reads a row and writes one as the arguments of a query. Whoever writes the code, its contract asks for one value for each column, and no NULL where the schema has none. The struct itself is written by hand: the application says in its `specs/Impls.antt` what the schema's columns are and what the values mean, and its build proves the derived code against that; `packages/db/tests/rows` is an example. `typed` takes a result only if its columns have the fields' names, in the same order, and types of their kinds. A value that its field's type has no place for, such as a NULL, refuses the whole result. All this is about what is sent and received: a database whose own encoding isn't UTF-8 may change a character that it stores. A result doesn't tell which columns may be NULL, so nothing compares that with the database.

`Table` gives a `Row` the name of its table. `insert`, `select`, `select_by`, `update_by` and `delete_by` write the query for it as a `Statement`, a text and its arguments, which nothing else can make or change. Only names from the schema are in the text, in double quotes, and every value is an argument. Rows are looked for with the server's own equality, whatever `=` the database defines. The build refuses a schema whose names contain a double quote, aren't ones that the server keeps as they are, or stand for something of the server's own, and a query by a column that the table doesn't have or that holds something else. Every column is written, so none may be `GENERATED ALWAYS`.

`Transaction::claim` takes an idempotency key in the transaction in which its request acts, and `Claim::finish` commits the answer with it. So what a request does in transactions is committed once, however often it comes, and one that comes again is told the first one's answer. If both come at once, the second waits. At `REPEATABLE READ` and `SERIALIZABLE` the server then refuses it, and it gets the answer when its whole transaction is tried again. What a rollback doesn't undo, such as the next number of a sequence, and what is done outside the database, such as sending a mail, is not covered. The key is a primary key in the table `rill_once`, which the application makes. Its columns are `bytea`, so neither the encoding nor a collation of the database changes them, and `finish` commits only when the server has shown the row that it stored. Lemmas say what follows for all requests with one key. They take the contracts of `claim` and `finish`, and assume that these transactions take turns, that the server tells what is in the table, and that no crash loses a commit, no key is deleted and nothing else writes to the table.

`Settings::from_environment` reads where the database is, who logs in and how many connections a pool may have, from variables such as `RILL_DB_ADDRESS` and `RILL_DB_PASSWORD`, and `Settings::pool` makes the pool. It follows the same rules as the settings of `rill-server`: its contract gives the result as a function of the environment, and a wrong value, a repeated name and an unknown one that starts with `RILL_DB_` are errors. An error holds the name of the variable and never its value. It also cuts an unknown name short after `RILL_DB_PASSWORD`, since the rest may be a password whose `=` was forgotten.

### rill-server

`Settings::from_environment` reads a server's limits, times and port from the environment that its program starts with, such as `RILL_PORT` and `RILL_MAX_BODY`. It opens no file. Its contract gives the result as a function of the environment. A variable that is left out keeps its default. A value that is no number or out of its range is an error that names the variable, and so are one that is there twice and any other name that starts with `RILL_`, except `RILL_DB_`, which is for `rill-db`. The settings it returns are ones that `run_with` takes. `Fault::message` is a line for the operator. In `examples/configured`, the contract of `main` says that the program serves with just the settings that its environment gives, or tells of the fault on standard error and opens no socket.

`run_with` serves all connections in one thread. It waits with `epoll_wait` until a client has sent something, a client can take more, or the first deadline is reached. Then it turns to each connection that was reported, once, and to those whose time is up; and it accepts at most one new connection. If it can't accept one, for lack of descriptors or memory, `epoll_wait` would report the listener again at once. So the server stops watching the listener for one wait, for which it asks for at most 100 ms, and in which it still serves the others. No read or write waits for a client, but the application is called in the same thread, so a handler that computes for long delays every client. One that waits for the database does not. `Steps` in `specs/Loop.antt` says which system call may follow which. The deadlines and the table of connections are a function of the calls made so far, so a contract that holds after every call covers them too. A call is allowed only if it makes progress for its connection: the server doesn't wait again before it has turned to all that was reported, nor for a client's input while a complete request of that client is unanswered. A request that waits for the database is not in the way of that: its client is not watched for input until the reply.

A client may send many requests at once and read none of the answers. The server stops asking the application for more just before 64 KiB of answers to that client are unsent, so that a `100 Continue` for the next request still fits. It then reads nothing more from the client, writes when the client has room, and goes on with the requests that it has read once all of that is sent. One answer may be longer than that, since the application makes it whole. The contract says this of the requests in an account of the run, so a call of the application that changes nothing is not covered.

`run_asking` serves the same way, with a handler that may ask a PostgreSQL database before it replies. A `Question` is one `Statement`. All questions for one request go to one connection, so a handler can ask `transaction::begin`, read, decide, write and ask `transaction::commit`. If that connection fails or can't be opened, the other questions for the request fail too, and are not asked on a new one. A `BEGIN` in a transaction, and a `COMMIT` or `ROLLBACK` outside of one, are refused without asking, since the server of the database would answer them as if they had done something. If the answer to a question leaves the connection anywhere else than it should be, in the transaction or outside of it, or a `ROLLBACK` can't be sent, the connection is given up, as with a `Transaction`. After the reply the server closes a connection that is still in a transaction or has failed, so no transaction reaches the next request, and nothing asks to commit one that a handler left open. PostgreSQL rolls such a transaction back when its connection ends, but that is not part of the proof. If the answer to a `COMMIT` was lost, the transaction may be committed or not. The type system doesn't make a handler end its transaction, as the linear `Transaction` does. The program gives the server a `Link`, which is this one connection, opened for the first question and again for a request after one that lost it, and gets it back when the server stops. Its journal in the account then has the link beside the application's own, and a handler is only told what the database sent on that connection. While a question is open, the server watches the database's socket with the others, reads from it and writes to it at most once between two waits, and goes on with other requests. Those that ask nothing are answered meanwhile. There is one connection for now, so another request that asks waits in line, and gets the connection after the reply to the one before it. A begun request is finished even if its client leaves, and the reply is then dropped. If the server has seen that the client of a request in line has left, its handler is told `ClientLeft` without asking. It may not see it, since it reads nothing from a client whose request waits, and then asks: a client that left doesn't know whether its request was done. If the server itself can't go on and stops, the requests that wait get no reply, and their handlers are not told anything. The time limit is for the silence of the database, not for a whole answer, and nothing limits how many questions a handler asks for a request, so one that asks for ever, or a database that never stops sending, keeps the others in line for ever. Opening a connection, with its login, still blocks every client, and while the database can't be reached it does so for each request in line. A connection that can't be told not to wait is asked nothing. After the database has restarted, the questions of the first request fail, and the next request connects again. All questions share the connection, so what one changes for the session, such as `search_path`, holds for the next, also for another client's. `Config::database` is the only address that the application may connect to. The contract, which holds after every call, lets it send just what the question, a login and taking leave need, on the link's own connection. A socket counts as that only if it was connected to nothing but `Config::database` since it was made, so a number that was closed and given out again does not. The link has to be one that has not connected yet, since the contract can't tell what the program did with a connection before, such as putting another in its place with `dup2`. That the server and the application never have the same number open rests on a premise about the kernel: it gives out no number that is still open (E7 in the trust model). `examples/notes` gives the rows of a table as JSON, and adds one in a serializable transaction if there is room.

### rill-spec, and the planned rill-verify and rill-cli

`rill-spec` holds the shared vocabulary: bytes, texts in ASCII as bytes, comma-separated lists, and which descriptors the system calls left open. `rill-verify` and `rill-cli` are to be tools outside the trusted base: release gates, evidence, scaffolding, code generation and OpenAPI output.

## Repository layout

```
MODULE.bazel           depends on third_party/rattle/rattle
third_party/rattle/    Rattle, pinned as a submodule
packages/<name>/       one Rattle crate each: BUILD.bazel, src/, specs/, proofs/, lemmas/
examples/              verified example programs
templates/             a verified program to copy and change, which docs/handlers.md explains
tools/ci/              CI checks
docs/                  requirements, architecture, trust model, roadmap, development
```
