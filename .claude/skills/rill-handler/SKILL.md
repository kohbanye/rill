---
name: rill-handler
description: Write or change a web handler of a Rill application, with its specification and proof. Use when asked to add an endpoint, a route, a JSON type, a path or query argument, or a refusal to a program that uses rill_web, or to start a new Rill service.
---

# Writing a Rill handler

`docs/handlers.md` explains each part, with a program to copy in `templates/service`. Read it first. This page is the order to work in, what to copy for which kind of handler, and what goes wrong. For the languages, use the `rattle` and `antt` skills.

## First, what it should do

Say in one sentence for each endpoint what it answers, with which status, and what it refuses. If the request leaves that open, such as the status of a refusal or the largest number, ask or say what you chose. The build proves what the specification says, and can't tell that it says the wrong thing.

## Find the form

| The handler | Copy from | How the specification reads the request |
|---|---|---|
| Reads JSON, gives JSON or a refusal | `templates/service`: `Price`, `prices` | `on_reading (ReadsJson default_limits order_of request)` |
| Reads a part of the path as a number | The same, with `Input = Number` and `Route::get(b"/doubles/{number}", …)` | `on_reading (exactly (number_at (take 1 captures)))` |
| Reads a part of the path as bytes, which need not be UTF-8 | `examples/users`: `User`, `user_at`, with `Input = Text` | `on_reading (exactly (text_at (take 1 captures)))` |
| Reads a part of the path as text, and refuses what isn't UTF-8 with 400 | The same, with `Input = Path<String>` | `on_reading (exactly (path_argument text_in (take 1 captures)))` |
| Reads arguments from the query, such as `?page=2` | The reply as above, with `Input = Query<T>` and `T` deriving `FromForm`; `reads_a_typed_query` in `packages/web/src/lib.rt` | `on_reading (exactly (query_argument page_of request.head))`, with no capture |
| Reads nothing and gives a status | `Health` of `rill_web`; `is_alive` in `examples/notes` | `on_reading (exactly (Ok tt))` |
| Changes state that requests share | `examples/counter`: `Add` in `Tracking` | `answered_keeping`, with the state before and after |
| Asks the database | `examples/notes`: the `async fn`s `list` and `add` with their policies `List` and `Add`, in `Asking(Async::new(..))` | `async_moves` in `table` |
| Lets only some clients in | `examples/notice`: `Editor`, which reads the token with `Bearer::of`, `Change` in `Secured`, in a group that is `Behind` the `Editor` | `behind`, with one `SecuredEntry` for each route |
| Lets only some clients in, and asks the database for them | `tests/letters`: `Read` in `Secured` of `rill_web::asking` | `asking_behind`, with one `SecuredEntry` for each route |
| Changes something once, however often a client sends the request | `tests/orders_server`: `order`, with `Header<IdempotencyKey>` and rill-db's `repeat::claim` | `async_protected_moves` in `orders_once`, with `claimed` and `finished`; that a repeated request gets the first one's result: `ordering`, and `keeps-order` in `lemmas/Once.antt` |

For every kind, the specification comes first, then its review and a person's approval, then the code: steps 1 to 4. The names in steps 2 and 5 to 7 are those of the first six kinds, which are an `Answer` in `With`. For these:

- The table gives only how the request is read. How the output becomes the reply is a separate choice: JSON or a refusal as in `prices`, bytes as in `user_at`, a status as in `is_alive`.
- From `examples/users`, take the handler only. Its `table`, `app` and proofs have another, longer form: keep those of the template.
- `User` also takes a label from `main`, as `State`. If yours takes nothing from `main`, leave `State` out of its `Input`, `answer` and `outputs`, and route it in `With` without `Sharing`. If it does, such as a setting, copy `App` with its `Holds` and the `With(Sharing(&app, User))` too, and state in `outputs` what it does with the value. The proof of `main` then also needs the facts of the calls that make the value. If one is `Arc::new`, that is `known.new`, and `Router::new` is `known.new-2`, as in `examples/users/proofs/Lib.antt`.
- `Named` around `With` puts the statuses of the output into the OpenAPI document. For it a failure needs `NamesStatuses`, as `Refused` in the template has, with each status that `status_of` gives. An output that is a `Status` can't be named: leave `Named` out, or give an output type of its own, as `Done` in `docs/handlers.md`.
- A part of the path is percent-decoded first, and gets 400 if it has an encoded `/`, whatever it is read as.
- `rill_web` has the types `Path`, `Query`, `Number` and `Text`. In the specification, `exactly`, `capture`, `get`, `number_at`, `text_at`, `path_argument` and `query_argument` come from `Rattle.rill_web.specs`, and `text_in` from `Rattle.rill_codec.specs`.

For the last five, take the contracts, the code and the proofs from the example as a whole, since more belongs to them:

- Shared state: the handler is a `Track`, and `main` needs more proof than that of the template.
- The database: the handler is an `async fn` from a `Start<P>` to a `Replied<P>`. It may not panic, and neither may what it calls: mark such a function `#[never_panics]`, unless its own `panics_only_if` or a mark on the crate says so already. Its `Policy`, `P`, says which question it `asks` and which output it `gives`, for its input and after what it was told. Pass it in a closure, `Async::new(|start| add(start))`, as the bare name has no contract there. If its input has a `State`, route it as `Asking(Sharing(&app, Async::new(|start| add(start))))`; `keeps_within_limit` in `tests/asynchronous` is an example. Each such route needs a proof of its own, `serve-new-requires-clause-steady` and so on, which is one line with `calmly`. Each handler also adds an argument such as `⦃the-add-future : add-future-Hidden {𝓁}⦄` to the type of every proof of `serve`, those that exist too, with an import from the crate's `contracts`; the error lists them. The calls of `Async::new` and `Router::new` are numbered together in the order of the code, so one more handler turns `known.new-3` of the router into `known.new-4` in each proof, and may renumber the `steady` proofs. `main` promises nothing of what the handler keeps while it waits: `unsaid` in `notes`, `without_kept` in the proofs. The specification lets it answer 500 at any time, which it does if it waits for something else than the answer to its `talk.ask(..)`, or ends without a reply through its own `Talk`. A route that asks nothing stands in `AtOnce`. The facts of the routes are in the proofs of `serve`. An `async fn` can't use the journal: a handler that reads or changes it is an `Ask` or a `Protected` instead, with `begin`, `resume` and what it keeps. Other requests may change the journal in the meantime. So `resume` decides on the journal that it gets. If the journal said what to ask for, such as a selected record, keep that in `Waiting` too, and compare it before you store the answer: it may no longer be the one that is selected. `Double` in the tests of `packages/web/src/lib.rt` shows the form of an `Ask` that leaves its journal alone. No example shows one that changes its journal, or a `main` that says what is kept, as `notes` has `unsaid` there. The contracts to meet are those of `Ask`, `Protected` and `Router` in `packages/web/src/asking.rt`. Behind an access, an `async fn` goes into `AsyncProtected::new(operation, |start| read(start))`, as in `tests/letters_server`: its policy has the input `Admitted<Principal, Input>`, and `gives` has to say whose the reply may be. A handler made of parts that ask for themselves runs them with `beside` or `all` of `rill_web::scope`, as `read_two` does there: see "Tasks beside each other" in `docs/architecture.md`. The parts ask in turn, so this doesn't make a handler faster. They share one transaction: begin and end it in the handler, around the scope, and never in a part.
- Access: the handler is a `Protected`, and its `Access` has a contract of its own. Routes with one access value go into a group: `Behind::new(access, group, others)`, where `group` is made of `Secured` routes. A single one can also stand in a `Guard` on a `Route`, whose specification is `guarded_keeping`. `permits` gets the captures still percent-encoded, and `/%61` and `/a` name the same resource. A policy that compares one has to read it as the handler does, such as by `Text::from_head`, which takes a slice of exactly one capture. `permits` gets all captures that the handler reads, in order, but its contract doesn't say how many: check for the number that the handler `reads`, take the one to compare, and deny if the number is wrong or the capture can't be read. The predicate has to do the same. Try both spellings with `curl`.
- A server has several connections to the database, so PostgreSQL may refuse a serializable transaction because of another request's. Decide what the client gets then, and state it: `examples/notes` answers 503. See "Several connections to the database" in `docs/handlers.md`.
- Access and the database together: `rill_web::asking` has its own `Protected`, `Guard`, `Secured` and `Behind`, with `guarded_moves` and `guarded_waits` in the specification. `Read` in `tests/letters` gives a letter to its reader only. It asks by the code and the reader (`select_where`), so that the database sends no letter of somebody else, whose size could tell that it is there. That holds if the database's encoding is UTF-8, which the `CHECK` of its table makes sure of, and the column has a deterministic collation, as it has by default: otherwise two names can count as equal. It is a library, and shows only the handler and its proof. `tests/letters_server` shows an `async fn` for the same in a table, with a `main` that states it. No example shows that of a `Protected` in steps: the contracts to meet are those of `Behind` and `Secured` in `packages/web/src/asking_group.rt`, and of `Router`. Its refusals are the handler's own, such as `Status::bad_request()`: those of the arguments, such as `Path`, may lack the `no-store` that a protected handler promises. What a later step needs, `begin` puts into `Waiting`: there it is the principal and the code from the path, elsewhere it may also be what was read from the body, something of the access value, or an earlier answer. `waits` says of each what it is, as `reading_waits` does for both. Without that, the proof of `resume` stays open. Keep the fields of `Waiting` private, so that only the handler makes one. That doesn't bind it to its request: code that calls `resume` by itself needs some admitted request that `waits` allows, not the one that the handler began with, and can pass another access value. So whatever the next steps or the policy depend on has to be in `Waiting` and in `waits`: the captures, what the access reads of the request, and what tells its value from another. `Read` does with less, since all that is left to do is to compare the letter with the principal and the code. See the comment on `Protected` in `packages/web/src/asking.rt`.
- Once for each key: the handler first claims the key, then acts in the transaction that `claim` has opened, and then finishes, with the answer to store. Take the key's `holder` from the access control and never from the request, or a client could get the answer of another. If the handler can't act, it asks for `hold.abandon()`, so that the client can try again. Only `Finished::Ended(Ending::Committed)` allows an answer that says it is done. `claim` and `finish` each take a loop, and each loop an invariant in `proofs/Invariants.antt`: whatever the handler is told from here on, the specification leads from its first question and all answers so far to the same as from where the loop stands. The table that keeps the keys is in `docs/architecture.md`, under rill-db.

## The steps

1. **Specification of the rule**, in `specs/Lib.antt`: a function without HTTP, from the input to the output, or to a `Result` of output and refusal. Numbers are compared with `eqb` and `ltb`, texts with `list_eq eqb` from `Rattle.core.specs.Traits.Cmp`, which in the code is `text.as_bytes() == b"…"`.
2. **Specification of the handler**, there too:
   - the names of the JSON fields in the order of the struct, and the reader or writer of each type;
   - a `Handler` that ties reading, rule and reply together;
   - one entry in `table`, `λ captures. leaving_journal (HANDLER (take N captures))`, where N is the number of captures that it reads. A handler that reads from the path has `take` twice, here and in its own line. `is_alive` of `examples/notes` has `leaving_journal` in it: leave that out in one of the two places.
   - `-- @req` with the requirement that it states, if the application has some.
3. **`specs/Impls.antt`**: the definitions for each type that derives `FromJson`, `ToJson` or `FromForm`. For `FromForm` it is `impl-crate-FromForm-for-TYPE-read`, from the list of names and values to an `Option`, as in `packages/codec/tests/derived/specs`. For JSON, the names are `impl-crate-FromJson-for-TYPE-within` and `-read`, and `impl-crate-ToJson-for-TYPE-written`, `-nesting` and `-exists`.
4. **Review.** The types that the specification names are those of `src/main.rt`, so write these too, but no function bodies yet. This is a review by reading: don't count on `dev` before the code is there. Review the specification with the `spec-review` skill, and show the rule and the table to the person who asked, in words too: a specification needs a person's approval.
5. **Code.** A function for the rule, with `ensures { result ≡ specs.rule … }`. A struct for the handler, whose `answer` calls that function, and whose `outputs` says the same of its result. The proof of `answer` sees only the `ensures` of what it calls.
6. **Route.** One line in `main`, at the same place as in `table`. Each `Route::…` line takes the routes above it, so the line written last is the first entry of `table`. If the template's `/prices` goes, `Order`, its lines in `specs/Impls.antt` and the imports that only it needs go too.
7. **Proof of `main`.** In both proofs, one fact for each route, that of the last line first:

   ```antt
   rw (known.new.ensures.value, known.post-routes.ensures.value, known.get-routes-2.ensures.value, known.get-routes.ensures.value) at …
   ```

   This is for `let routes = Route::get(…, End); let routes = Route::get(…, routes); let routes = Route::post(…, routes);`. The method and the variable give the name. The first `Route::get` with this variable has no number, the second has `-2`. If a name isn't found, take the proof out for a moment: the error then lists all that is known.
8. **Check.** `bazel run //PACKAGE:NAME.dev` until it finds no error, then `bazel build //PACKAGE`. Only the second is a verdict.
9. **Run it.** Start the program, and send with `curl` one request that it takes and one for each refusal. The proof says that a reply is right, and not that one comes.

## What goes wrong

| What you see | Usually |
|---|---|
| The goal of `answer` stays open though the code is right | The function that it calls has no `ensures`, or `outputs` says something else |
| The goals of `main` stay open | A fact for a route is missing or in another order, the entries of `table` are in another order, or a `take` is missing or has another number than the handler reads. `Route::get` and its like want the handler to read all captures of the pattern. A handler that reads from the path has `take` twice: in the table, since the router hands on that many, and in its own line, since `With` takes its input from these |
| A goal of an `impl-crate-…` | The fields are in another order than in the struct, a name is misspelled, or the reader is for another type |
| `Named` is refused, since `NamesStatuses` or `NamesReplies` is missing | The failure or the output doesn't name its statuses: copy the `NamesStatuses` of the template's `Refused`, or leave `Named` out |
| The goal of `statuses` stays open | The list leaves out a status that a failure has, or has one that is no failure's, or `exists` doesn't say which failures there are |
| The goal of `named_replies` stays open | A reply is covered by no name, because of its status or because its only `Content-Type` is another. Or a name can't be told: its status isn't final, its media type isn't one, or it has a media type with 204, 205 or 304. Or `exists` doesn't say which values there are |
| A goal on an overflow | The rule counts without a bound, and the code doesn't: widen the type, or use `checked_…` and refuse |

- Don't weaken the specification, take out a precondition or skip a proof to get a build through. If a goal is false, the code or the rule is wrong: say which.
- A name in the specification is written as `ascii "price"`, with `ascii` from `Rattle.rill_spec.specs`. Compare each with the string in the code: a misspelled name is a wrong promise that still can be proved if both have it.
- If the specification has to change after its review, have it reviewed again.

## Your answer

Say what the program now promises, in words, and what it doesn't, such as that a reply comes in time. Name each choice that the request left open, and each goal that is still open.
