# Writing a handler and its specification

This page is for someone who writes web handlers in Rust and is new to Rattle and its proof language, AnTT. It goes through [`templates/service`](../templates/service), a small server to copy and change. It takes orders as JSON and gives their total. [development.md](development.md) says how to get the compiler.

A verified build proves that the program does what its specification says. So the specification is what you have to get right, and to read again.

## 1. Copy it and run it

From the root of a checkout of Rill, choose a name of lower-case letters, here `shop`:

```sh
tools/rill new shop
tools/rill run shop
```

Then, from another terminal:

```sh
curl -i -H 'Content-Type: application/json' -d '{"price": 3, "quantity": 4}' http://127.0.0.1:8080/prices
```

It answers `{"total":12}`. Ctrl-C ends the server.

`run` builds in seconds and proves nothing. This one builds with the proofs, which takes longer:

```sh
tools/rill verify shop
```

It ends with the path of the program that it verified, usually `bazel-bin/apps/shop/shop`. Run that.

To have the application in a repository of its own instead, use `tools/rill new shop --repository ../shop`. Then work in that folder, where the tool is `rill/tools/rill`. [development.md](development.md) says more.

`tools/rill new` copies the template to `apps/shop` under the new name. The files are yours: Git shows them as new, and nothing ignores or commits them.

| File | Holds |
|---|---|
| `src/main.rt` | The program |
| `specs/Lib.antt` | What it promises |
| `specs/Impls.antt` | Which definitions of `specs/Lib.antt` describe the JSON types |
| `proofs/Lib.antt` | The proof that is left to write |

## 2. The rule

Start with what the handler decides, apart from HTTP. In `specs/Lib.antt` that is a function from an order to a quote or a reason to refuse it:

```antt
abbrev pub quote : Order → Result Quote Refused
quote order =
  cond (eqb order.quantity 0) (Err Empty)
    (cond (ltb most_total (order.price * order.quantity)) (Err TooLarge) (Ok (record { total = order.price * order.quantity })))
```

`cond a b c` is `if a { b } else { c }`, `eqb` is `==` and `ltb` is `<`. Numbers here have no upper bound, so nothing overflows. The types `Order`, `Quote` and `Refused` are those of `src/main.rt`.

The code says that it follows this rule, in one line after its signature:

```rattle
fn quote(order: Order) -> Result<Quote, Refused>
    ensures { result ≡ specs.quote order }
{
```

A caller knows of a function only what its `ensures` says, never what its body does. The handler has a contract too, `outputs`, which says that its output is that of the rule:

```rattle
    ghost outputs = { λ _ order _ output. output ≡ specs.quote order };
```

Its other two places, `_`, are the handler itself and the request.

To change the rule, change it in both files. If they disagree, the build fails.

## 3. JSON

The code of the conversions is derived, and the specification says which JSON they stand for. It lists the names of the fields in the order of the struct, each written as `ascii "price"`. That is a list of bytes, and a text with a character outside ASCII is refused there.

```antt
order_of value = elim (fields_of [ price_name, quantity_name ] value) [ None ↦ None | Some fields ↦ order_from fields ]
```

`order_from`, above it, reads each field. For a field of another type, use another reader:

| Type | Read by | Written by |
|---|---|---|
| `u32` | `short_natural_of` | `natural_written` |
| `u64` | `natural_of` | `natural_written` |
| `String` | `text_of` | `Text` |
| `Option<String>` | `option_of text_of` | `option_written (λ text. Text text)` |

The second argument of `field_of` says what a field that is left out gives. The derived code refuses the order then, which is `None`, except for an `Option`, which it reads as `None`: write `(Some None)` for that. So an `Option<String>` is read by `field_of (option_of text_of) (Some None) note`.

A wider number may also need a change in the rule's code. `quote` multiplies two `u32` as `u64`, which always fits. With a `u64` price the product might not, and the build refuses that. Multiply with `checked_mul` then, and answer `Err(Refused::TooLarge)` if it gives `None`; this needs no proof of yours.

Add the names that you use to the imports at the top of the file: `Text` comes from `Rattle.rill_codec.types`, all the others from `Rattle.rill_codec.specs`. `packages/codec/tests/derived/specs/Lib.antt` has a type with such fields, read and written.

A type that is written and has a `String` says in its `_exists` that this is text: `is_text` of the field, or `Held is_text` of an `Option<String>`. A new type gets its lines in `specs/Impls.antt`, named after the trait and the type.

A request whose body is no order gets an error from `Json`:

| Status | For |
|---|---|
| 415 | A `Content-Type` that is missing, given twice or not `application/json`, or any `Content-Encoding` |
| 400 | A body that is no JSON |
| 413 | A body past a limit on its size, its depth or its number of values. If it is no JSON either, 400 is possible too, unless it is too long |
| 422 | JSON that is no order |

The 415 comes before the others. `ReadsJson` in the contract says all this, for REQ-WEB-018 in [requirements.md](requirements.md). It is about the reply: that the handler isn't called then is how the code works, but not proved.

The server has a limit of its own, of 2 MiB where `Json` has 1 MiB. It answers 413 to a body past that, before the router sees the request.

None of these refusals has content. A layer around the router gives them some, such as `{"title":"Unprocessable Content","status":422}`, a problem details object of RFC 9457. It takes a change in two places:

- In `main`, serve `&Explained(Problems, Router::new(routes))`.
- In the specification, `app = explaining problem_of (routes_request table)`, with `explaining` and `problem_of` from `Rattle.rill_web.specs`.

[architecture.md](architecture.md) says under Refusals how an application writes something else. The server's own 413 has no content in any case.

## 4. The routes

The table in the specification has what the routes in `main` say, in the same order:

```rattle
    let routes = Route::post(b"/prices", Named(With(Price)), End);
```

```antt
table = [ (record { method = post; pattern = [ literal prices_path ] }, λ captures. leaving_journal (prices (take 0 captures))) ]
```

`prices` ties the parts together: the request is read by `ReadsJson`, the rule gives the output, and the output becomes the reply. For another handler of this form, copy it and change the names.

`main` promises that the whole program serves this table on 127.0.0.1:8080 until SIGTERM or SIGINT tells it to stop, writes [its own lines](deployment.md#the-servers-lines) to standard error, and does nothing else, whatever clients send. [deployment.md](deployment.md#stopping) says how it stops. It does not promise that an answer comes, or how fast, and it takes the compiler and the operating system at their word. [trust-model.md](trust-model.md) has the full list.

### Values that belong together

If a handler can only work with two values of the request that fit each other, such as one of the path and one of the query, give it one argument type that reads both and says so in a ghost field. This one is from `tests/books`:

```rattle
pub struct Reading {
    pages: u64,
    read: u64,
    ghost within: { read ≤ pages },
}
```

Its `extract` reads them as `(Path<u64>, Query<Progress>)`, which the library can, and compares them in its last line:

```rattle
        if read <= pages { Ok(Reading { pages, read }) } else { Err(Status::bad_request().into_reply()) }
```

So the handler can compute `reading.pages - reading.read` without a check. Without the comparison the build refuses `extract`, and with `pages` and `read` as two arguments it refuses the subtraction, which could panic.

## 5. The proof that is left

The build proves the rule, the conversions and the handler by itself. Only `main` has two goals: what it has done when it returns, and what it may have done at any time before. Their proofs name the contract of each step that built the router:

```antt
main-serve_with-always known = own_steps λ _ held. rw (known.with_log-config.ensures.value, known.defaults.ensures.value, known.new.ensures.value, known.post-routes.ensures.value) at held
```

`post-routes` is the call of `Route::post` whose result is `routes`. A further route takes three changes. To answer `POST /quotes` like `/prices`, for example:

- In `main`, add `let routes = Route::post(b"/quotes", Named(With(Price)), End);` before the line for `/prices`, and in that line write `routes` for `End`.
- In `table`, add a second entry after the one for `/prices`, with a path of its own. A route that `main` adds earlier comes later in the table.
- In both proofs, write `known.post-routes-2.ensures.value, known.post-routes.ensures.value` where there was only the second. The later call has the number, and comes first.

A handler of another form needs a contract of its own beside `prices`. For `GET /health` with the ready `Health` of `rill_web`, that is `is_alive` in `examples/notes/specs/Lib.antt`. The fact for a `Route::get` is `known.get-routes`.

If the names differ, take the proof out for a moment: the error then lists all that is known.

### Many routes

- **Where to build the router:** in `main` or another `#[partial]` function, with one `let routes = …` for each route, as above. `#[partial]` also gives up the promise that nothing panics, so write `#[never_panics]` beside it, as `main` does. Twenty routes with twelve layers around the router build that way without a proof, if their handlers ask no questions.
- **Routes to an `async fn`** build the same way. Each `Async::new` needs its short proof that the handler doesn't panic. `tests/many_routes` has nothing else to prove for `#[never_panics]`: a server with eight such routes in two sections, some in a `Timed`, without captures and with plain replies. If an `Extract`, `IntoReply` or `Access` of your own may panic, that goal stays open. What the application promises about its replies is still to be proved, as in `examples/notes/proofs/Lib.antt`. The time to check a server grows with its routes. In a trial with copies of the handler of `tests/many_routes`, 11 routes took 2 minutes and 21 took 5 to 7 minutes on 24 cores. Other handlers may take longer.
- **For more than about 20 routes**, make groups of about ten and give each a prefix: `let users = Router::new(routes);` for each group, then `Sections::new().nest(b"/users", users).nest(b"/orders", orders).router()`. The build checks each group by itself and then only that the prefixes differ, so no proof is needed for that. [`tests/routes`](../tests/routes/src/lib.rt) has a hundred routes in ten groups.
  - **Paths:** a prefix is `/` and one name. Under `/users`, the route `/` answers `/users`, and `/{id}` answers `/users/{id}`. `/users/` gets 404. For a longer prefix, nest a group in a group.
  - **The handler sees the whole target**, `/users/7` and not `/7`. In axum, `nest` takes the prefix off. The captures are those of the group's own pattern: `{id}` is still the first.
  - **Guards** stay with their group: nest a router that has `Behind` like any other.
  - **In the specification**, the table is `nested (ascii "users") users_table ++ nested (ascii "orders") orders_table`, with `nested` from `Rattle.rill_web.specs.Nesting`.
  - **In the proofs of `main`**, first put together what is known of each group, then of the router, and rewrite with that alone. For one group of two routes: `let group_0 = rw (known.get-routes-2.ensures.value, known.get-routes.ensures.value) at known.new-users.ensures.value in`, then `let router = rw (known.nest-sections.ensures.value, group_0) at known.router-router.ensures.value in`, then `rw (known.with_log-config.ensures.value, known.defaults.ensures.value, router) at …`. One list with the facts of a hundred routes is too much for `rw`. These names are for `let sections = sections.nest(…)` and `let router = sections.router()`.
- **To join routers without a prefix**, use `first.merge(second)`. The build compares every route of one with every route of the other, so this is for a few groups: with ten groups of ten, it no longer finds out by itself that none conflict.
- **An open goal `new-requires`** of the function that calls `Router::new`, which ends with `specs.accepted (specs.routes_of (T-Routes.table routes)) ≡ true`, means one of two things, if the routes come from `Route::get`, `post`, `put`, `patch` and `delete`, with each path written out there, and none of these calls has an open goal for its path:
  - **Two routes conflict**, and the build is right to refuse them. They have the same pattern and method, or their patterns differ and one path fits both, whatever their methods are: `/users/me` and `/users/{id}` conflict. Look for this first, and change a path. No proof helps.
  - **There are about 26 routes or more**, and the build no longer finds out by itself that none conflict. Use groups, as above. If the routes have to stay in one chain, prove it with the facts of all routes, the last call first, as [`tests/routes/proofs/Lib.antt`](../tests/routes/proofs/Lib.antt) does for forty. In `main`, that is `main-new-requires known = rw (known.get-routes-26.ensures.value, …, known.get-routes.ensures.value) refl`, with `main-new-requires-goal` as its type, and with `refl` from `RattleGenerated.Prelude`, as there. If this ends in `false ≡ true`, two routes do conflict.

  A path or a route that another function returns is known only as far as that function's `ensures` says, so there the goal can also mean that it says too little. `Route::new` takes any method and pattern, so there it can also mean that a pattern isn't valid, such as one with `Rest` before its end, or that the method is no token or is `CONNECT`.
- **The build takes longer** the more routes a function adds, with or without that proof. A trial with `dev` took 20 seconds of processor time for 30 routes, 46 for 40 and 166 for 60. One chain of 100 routes was stopped after 400 seconds, while 100 in ten groups took about 60, also with JSON and an error type.
- **In a `#[total]` function**, three routes to a handler with an error type of its own build. With four, goals such as `drop-value-ends` stay open. Build the router in a `#[partial]` function instead. What is proved of each handler stays as it is.
- **Don't write the type of the router in a signature**, such as `Route<(), With<Price>, Route<…>>`. With eight routes such a function doesn't build, not even a `#[partial]` one.

## 6. A wrong version

Refuse an order whose total is just at the limit, which the rule allows:

```diff
-    if total > MOST_TOTAL {
+    if total >= MOST_TOTAL {
```

`bazel run //apps/shop:shop.dev` checks only what changed, and shows more than `bazel build`. It refuses this:

```text
error: `quote` has goals that its tactic doesn't prove
    goal returns-then-total-ge1000000, line 53 : ⟦result ≡ specs.quote order⟧ where order = args.order, result = result-Result-make-Err Quote-Value Refused-Value Refused-make-TooLarge
```

The name of the goal is the way through the code: the return after `total` was at least 1000000. There the result is `TooLarge`, and the specification says something else. The lines above the goal, left out here, are what is known at that place.

## 7. An open goal

A goal that stays open means one of three things:

1. **It is false.** Take the facts above it as an example and work out both sides. Then the code is wrong, as in step 6, or the rule is. If the error shows values for which the goal fails, start there.
2. **A fact is missing.** A function that the code calls doesn't say enough. Without its `ensures`, `quote` could return anything, and the goal of the handler stays open though the code is right. Add the `ensures`. A loop needs an invariant for the same reason.
3. **It is true, but not found.** Then it needs a proof. The error prints the text to start from. [`.claude/skills/rattle/SKILL.md`](../.claude/skills/rattle/SKILL.md) goes on from here, for people as well as for AI.

Don't weaken the specification to close a goal, unless it was wrong. `dev` gives no verdict: only `bazel build` does.

## 8. Several connections to the database

`Link::several` gives the server as many connections as `RILL_DB_CONNECTIONS` says, 8 if it is left out. Each request that asks has one to itself until its reply, or until it gives a [part of it](#a-reply-in-pieces-and-the-database), so transactions of several requests are open at once. While none is free, a request waits in line, for `RILL_LINE_SECONDS` at most, 30 by default. Then the handler is told `AskFailure::NoneFree`, or `TimeUp` if a [limit of the question](#9-a-time-limit) is up as well, and says what the client gets: the examples answer 503. The limit doesn't count the time of the answers after the request's turn, so for a client the two times add up. In a serializable transaction, as in `examples/notes`, PostgreSQL may refuse one because of another. It keeps nothing of that one. The handler is told an error, and has to say what the client gets: `examples/notes` ends the transaction and answers 503. The server doesn't ask again by itself.

A service can check that the database has the tables of its schemas: with `Session::check` before it starts, as `examples/note_table` does, or with `asks_catalogue` and `verdict` in a handler, as `GET /ready` of `examples/notes` does. A column that is `NOT NULL` where the schema has an `Option` is no fault for either, though the database refuses a `None` there. The check holds for its moment, and only if no other table gets the name while it asks: a migration that puts one table in the place of another should be over before a service checks.

- **How often:** this depends on how often requests touch the same rows. It is often if many clients add to one table all the time. In a soak test in which clients added to the table of `examples/notes` and read it for 8 hours without a pause, 16.8 million of 31.7 million inserts got 503. A note that was added while no other was got none.
- **Sending again:** a request that PostgreSQL refused for this reason has changed nothing, so the client may send it again. But a 503 can also mean that the answer to the `COMMIT` was lost, and then it may have been done. If doing it twice is harmful, have the client send a key with each request and use `repeat::claim`, as rill-db in [architecture.md](architecture.md#rill-db) says.
- **One connection:** with `RILL_DB_CONNECTIONS=1` one transaction of the server follows the other, and they don't refuse each other. A request then waits until those before it have their replies, or give a [part of them](#a-reply-in-pieces-and-the-database) outside a transaction, or until its time in line is up. Another server or program on the same tables can still get in the way, and so can what the database still does for a connection that was given up.

### A reply in pieces and the database

A handler that opens its reply and gives the content [in pieces](#10-a-reply-in-pieces) shares the connections differently, so that a slow client doesn't keep one from the others:

- **Outside a transaction** the request gives its connection back when it opens the reply and with each piece. The next question gets in line again and may get another connection. That is so with a single connection too: another request may have used it in between. So don't count on what a session keeps, such as `SET`, temporary tables, advisory locks or `LISTEN`.
- **A later question may get no connection,** for the same reasons as a first one. The head is sent by then, so the handler can't answer 503 any more. It can still finish the reply with content that needs no database, if the length that it stated allows that, or it breaks off. Later questions of that request fail too, unless it was told `TimeUp` with `was_asked: false`: then the next one gets in line again. That is also what it is told if the time in line is up, or the server failed to open a connection, when the limit of the question is up too. The server doesn't try another connection for them, unlike `&Pool` in sqlx or `sql.DB` in Go, since the handler may believe that its transaction is still open.
- **What it committed stays,** also if it breaks off later. A write outside a transaction is committed at once; a transaction that is still open is rolled back. A client that finds the reply broken off may send the request again, and then the write is done twice, however early it was committed. If that is harmful, have the client send a key and use `repeat::claim`, as below. An HTTP/1.0 client can't tell that a reply without a stated length was broken off.
- **Inside a transaction,** also one that has failed, the request keeps its connection while it waits for room. A slow client then keeps it from the others, and those in line may get 503. So read the rows and commit before you open the reply, if you can. Each such wait is limited to `RILL_ROOM_SECONDS`, 10 by default: when it is up and one more write makes no room either, the server breaks the reply off, the handler doesn't go on and isn't told, and the transaction is rolled back. So a handler in a transaction may be let go although its client is still there, only slow. [deployment.md](deployment.md#a-slow-client-in-a-transaction) says what this bounds and what it doesn't. The connection also goes back once the handler has finished its reply or broken it off, or once the server finds, while the handler waits for room, that its client has left, and a transaction that is still open then is rolled back. The server may find that late, or not before the handler goes on. If it hasn't found it, or if the handler waits for the database, the handler goes on all the same and may still commit. The client may not have read everything by then: `Room` doesn't say what it has got. To bound the whole transaction, set `transaction_timeout` in PostgreSQL.
- **An empty piece writes nothing,** so it doesn't show the server that a client has closed its connection in the usual way: to the server this looks like a client that only ends its input and still reads, and it goes on for both. Only a client that resets the connection is found without a write, and its handler is let go. With `RILL_HALF_CLOSE=0`, a client that ends its input is taken for gone too ([deployment.md](deployment.md#clients-that-end-their-input)). So a handler that asks again and again until there is something to give, and gives empty pieces meanwhile, may go on for as long as it asks, with its transaction if it has one. Have it give some content now and then, and stop after a number of questions. For an event stream the HTML Standard suggests a comment, a line that begins with a colon, every 15 seconds or so.

### A request that is sent again

`repeat::claim` takes the key of a request, and `finish` keeps its answer. What clients get then is proved once, for every handler that keeps to the steps, in `Repeating` of rill-server. `tests/orders_server` is the example.

**What you write** is a `Walk`, the description of your handler. This is the one for orders:

| Field | Says | For orders |
|---|---|---|
| `key`, `request` | what the key is, and what is asked for with it | client and `Idempotency-Key`; the item |
| `asks` | what the handler may ask by itself in the transaction, also if it gives up | nothing, or one `INSERT` of this order |
| `does` | what it has done when it keeps an answer | that `INSERT`, which gave the number that is kept |
| `refuses` | which refusal it gives for which reason that there is no result, `out_of_time` too if it sets `seconds` on its questions | 400 for an empty key, 409 while another request is at work, 422 for another item or for one that can't be stored, 503 if no order was made, and another 503 if nobody knows |
| `result` | the output for a kept answer | the order with that number |

**What you prove** is `Keeps_to`: whatever the database answers, your handler asks and gives only what the `Walk` allows.

**What you get** is `Done_once`, for all requests with one key: at most one of them has acted so that it is committed, all results are equal and went to requests that ask for the same, and each is the result of the one that acted.

The theorem says only as much as your `Walk`. A `does`, `asks` or `refuses` that allows everything also allows a handler that does something else, or always gives up.

**With a time limit,** put the handler into a [`Timed`](#9-a-time-limit), as `tests/orders_server` does. You prove `Keeps_to` of the handler alone, and that it asks one question at a time (`Asks_one`), which is one line for an `async fn`. `Keeps_in_time` in `Repeating_in_time` then gives `Keeps_to`, and so `Done_once`, for the handler in its limit.

- **What a client can know:** if its time was up, not whether the work was done. The `COMMIT` may have been sent, and the database may still carry it out. So choose a status for `Timed` that says so, such as `Status::gateway_timeout()`, and that none of your refusals has which say that nothing was done. Tell clients to send the same request again with the same key. They get the kept answer, or the work is done then, but never twice. While the database is still at work on the first request, they get what you give for `StillRuns`.
- **If a question has `seconds` of its own,** pass `AskFailure::TimeUp` on to `tell` as `QueryFailure::Lost` if `was_asked` is true, and as `QueryFailure::Over` if it is false, as `heard` says. After `Over`, `finish` ends with `Unknown(Over)`: the `COMMIT` was not sent, and nothing is kept, as long as you don't send another.

**Only what was committed is kept.** The reply to a request that kept nothing isn't, where some services give a first 500 again. But a client can't tell from a 500 whether something was kept, since one can come after the `COMMIT` too. So after a 500, as after a 504, it should send the same request again with the same key, and not with a new one: it gets the kept answer, or the work is done then.

**Old keys** are yours to delete, since Rill doesn't know how long your clients send again. Delete a row of `rill_once` only once no client will repeat its request, and tell clients how long that is. A request that comes after the deletion is a new one: it acts again.

## 9. A time limit

`Timed` puts a limit in seconds around a handler that asks the database, and names the status that the client gets once it is up, as in `Asking(Timed::new(Async::new(|start| f(start)), 5, Status::service_unavailable()))`.

- **What is counted:** the time from the request's first question on, over all its questions, with the wait for a connection and for the answers. Then the handler is dropped, so the `canceled` clause of an `async fn` holds, and its connection to the database is closed if it had a question open on it. The same goes for a transaction that it began and didn't end: nobody sends a `ROLLBACK` for it, but PostgreSQL undoes it when the connection closes. What that costs is in [deployment.md](deployment.md#time-limits).
- **What isn't:** the time before the first question, and the time from which on the reply [has begun](#10-a-reply-in-pieces). A handler that asks nothing, or that computes, is not cut off. The same holds for a timeout in tower, which needs an `await` of the handler to come in between.
- **Limits in each other:** each is looked at when the server reads its clock after a wait, the outer one first. Take 3 seconds with 409 inside 5 seconds with 503. If the server looks after 3 or 4 seconds, the client gets 409. If it was busy and looks only after 5, both are up, and the client gets 503. An answer from the database that is whole by then still counts, though: the handler gets it and goes on. Two limits that are the same are up together, so the outer one replies.
- **A limit of a question's own:** a `Question` may have `seconds` too, counted from the first question as well. Once they have passed, the handler is told `AskFailure::TimeUp` and may go on without the answer. If its `was_asked` is false, nothing of this question was sent, because the request was still in line or the time was up already, so a write certainly wasn't done. If it is true, the question had a connection, and the database may still do what was asked. It is also true if not a byte had gone out yet. Later questions with a limit that has passed aren't sent, and get no answer either. If the handler has a transaction open and `was_asked` is false, the transaction stays open, and it can still commit with a question that has a longer limit or none. A `Timed` around the handler still ends it when its own time is up. Once a handler has [opened its reply](#10-a-reply-in-pieces), the `seconds` of each question count from that question, so the time that a slow client takes isn't charged to it.
- **One run for all its questions:** other requests may change the journal while this one waits, so its specification speaks of each step by itself. `goes-on-as-the-same-run` in `OneRun` of rill-web's lemmas joins the steps to one run of your handler, and `each-has-its-own-run` does so for many requests at once, also if the handler opens its reply. You have to show `Hides_no_question`: after the same answers, the handler never chooses between two questions that look the same in the limit. That holds if your questions have no `seconds` of their own, or if these follow from the request and the answers. It fails if the specification leaves open which of two longer limits is chosen, for example by the journal. For an `async fn` it is shown of the policy, by `async-hides-none`, which also needs that a request can be read in one way only. So a policy that allows every question doesn't do. If `Asking` is around the `Timed`, as above, give `asking-around-the-limit` to `each-has-its-own-run`. `tests/orders_server/lemmas/OneRun.antt` shows it for a route whose `Timed` is outside.
- **In line again:** a request that was told so while it waited in line may ask again. It then goes to the back of the line, and `Config::line_time` counts anew. So a handler that tries again and again can wait longer than `line_time` in all, and only an enclosing `Timed` bounds the sum.
- **Refused at once:** a handler that asks again after a question that was refused at once, such as a second `BEGIN` in a transaction, has to give up at some point, also inside `Timed`: until it waits for the database, nothing ends it and no other client is served. The same goes for a server without a database, which refuses every question at once.
- **Names in OpenAPI:** `Timed` goes around `Named`, as in `Timed::new(Named(Asking(f)), 5, status)`. The status is chosen when the program runs, so the document has it under `default`, unless the handler names it too.

### A handler that sleeps

An `async fn` handler can let time pass without holding up others, such as before it tries something again: `talk.ask(Wait::sleep(300)).await` goes on after 300 milliseconds. Its policy has `type Question = Wait` and `type Told = Waited`, and a question to the database is then `Wait::Database(question)`. The program starts the server with `serve_until_stopped`, as for a handler that only asks the database. That function takes questions of any type with `rill_http::Awaited`, whose laws say that none of them begins the reply.

- **Sleep before you ask the database,** or after your transaction has ended. A request keeps its connection to the database while it sleeps, and an open transaction keeps its locks.
- **If the client leaves,** the handler doesn't go on once the server finds that out: it is dropped, and a transaction that it left open is rolled back. The server finds a client that resets the connection during the sleep. One that closes it in the usual way looks like one that only ends its input and still reads, so the handler goes on, and may commit, unless `RILL_HALF_CLOSE=0` is set ([deployment.md](deployment.md#clients-that-end-their-input)). A handler that waits for the database goes on in any case, but only until it next sleeps, also for 0 milliseconds, opens its reply or gives a piece. It is dropped there, and an open transaction is rolled back, also if the handler would have gone on to `COMMIT`.
- **At least that long:** the time counts from when the server puts the request aside, and the server may be busy when it is over. So a sleep may take longer, but never less by the server's clock. A sleep of 0 milliseconds lasts until the server has looked for new work once. Before the handler goes on, others go on that slept before it and whose sleep is over. Between two such sleeps the server also turns to the other requests that it has found ready, of up to 1024 connections each time it looks.
- **In `Timed`** a sleep counts like a question: the time runs from the first question or sleep on. If it is up during a sleep, the handler is dropped at once, however long it still would sleep. If the server has no database and the time is up only when the handler asks a question, it is told `AskFailure::NoDatabase` and not dropped.
- **When the server stops,** it waits no longer than its `stop_time` for a handler that sleeps.

## 10. A reply in pieces

A handler that implements `Stream` can open its reply with a head and then give the content piece by piece. `tests/pieces` is a small one, and `tests/pieces_server` a whole server.

| The handler asks | The server | Then |
|---|---|---|
| `Open(head, Length::Known(n))` or `Open(head, Length::Unknown)` | sends the head | tells it `Room` |
| `Give(piece)` | sends the piece once the client has taken enough of the ones before | tells it `Room` |
| `Database(question)` | asks the database | tells it the answer |
| `Break` | closes the connection without an end of the content | lets it go |

It ends with a `Reply` that has the head it opened and the last piece. The build fails for a handler that doesn't keep to this order, or gives more or less than the length that it stated. The last byte of a stated length comes with the `Reply`, so content that is known to be empty goes in a whole reply.

**In a table** such a handler implements `rill_web::asking::Handle<J, Ask, Feedback>` instead, and `Orderly`, whose two members are proofs: that its contract keeps to the order above, and that it opens a reply only with a head that a handler may answer with, such as no 401 without a challenge. All handlers of one table ask in the same type, so one that gives its whole reply at once goes into `AsksOnly`, or into `AtOnce` if it asks nothing. The program then serves the router with `serve_streaming_until_stopped(config, stop_time, &Streaming::new(&router), …)`. `tests/pieces/src/table.rt` has a table with one handler of each kind. `merge`, `Sections` and `Behind` take such routes like any others. `Named` doesn't take a handler that gives pieces yet.

**In a layer** the head that opens the reply is treated like that of a whole one, and the last piece stays as it is. `tests/pieces/src/layered.rt` has a handler in all of them:

| Layer | When the handler opens its reply |
|---|---|
| `Cors` | adds its fields to the head |
| `Revalidated` | compares the version in the head with the request. If the client gets a 304, a 412 or a 400 instead, the handler is dropped there: what it has committed stays, and a transaction that is still open is rolled back |
| `Explained` | leaves a refusal as it is, also if no content follows. So give a refusal without content as a whole reply, which then gets its content |
| `Metered`, `Logged` | count it and note it there, as they do a whole one. That it broke off later isn't in the count, nor in the line |
| `Limited` | nothing: it refuses a request before the handler is asked |
| `Timed` | ends its limit there. After that only the server's own limits hold, and the `seconds` of each question |

A `Timed` around a handler that gives pieces isn't `OrderlyProtected` yet. So behind an access control, `Timed` goes around the `Guard`, and not inside it. A handler in a group can't have a `Timed` of its own if the questions of its table can open a reply.

**Behind an access control** the handler implements `rill_web::asking::Protected<J, Ask, Feedback>`, and `OrderlyProtected` in place of `Orderly`. The build fails if it opens a reply that a cache may keep: the head needs `Cache-Control: no-store`, as that of a whole reply does, whatever its status is. A handler that gives its whole reply at once goes into `AsksOnly` here too. `tests/pieces/src/guarded.rt` has both in one group.

- **`Room` is not a receipt.** It says that there is room for another piece, not that the client has got the last one, or that it was sent.
- **HEAD:** the client gets the head that GET would get, and the handler is let go after `Open`. So do what has to be done, such as a `COMMIT`, before you open the reply. State the length that GET would have, whatever the method is.
- **A reply can be cut** once it has begun: by `Break`, if the client falls behind `RILL_MIN_RATE` or the kernel accepts nothing more for it for `RILL_MAX_WAIT_SECONDS`, and when `RILL_STOP_SECONDS` are up. So a client that has more to take than the kernel holds may be cut though it is faster than `RILL_MIN_RATE`: [in a trial](deployment.md#behind-a-reverse-proxy) with the default settings, those at 2 KB/s were not. One that keeps up with a slow stream isn't concerned. A client sees that the last chunk is missing, or bytes of the stated length. An HTTP/1.0 client can't see it if no length was stated, since the end of the connection is the end of the content for it, whatever the reason was. State the length if you know it.
- **Between two steps** other requests are answered. A handler can't assume that memory which it shares with them is as it was before, neither after a question nor after a piece.
- **No database:** if the server has none, a question is told `AskFailure::NoDatabase` at once. Reply then, if the reply isn't open yet, or else finish it without the database or give `Break`. A handler that only asks again is [refused at once](#9-a-time-limit) each time, and keeps the whole server from going on.

### The body of a request in pieces

The server gives a handler the whole body, and answers 413 if that is larger than its limit. A handler for large uploads can take the body piece by piece instead, and then the server holds only a part of it at a time. `examples/upload` counts the bytes of an upload and keeps none of them.

1. **The policy** has `type Question = Ask` and `type Told = Feedback` of `rill_server`, and `ReadsOn`. Its one member says that the handler doesn't ask for a piece after it was told that no more comes. With `specs.Reads_on before ask` in `asks` it is `λ _ _ _ allowed. allowed`.
2. **The handler** asks for `Ask::Read` until the body is whole: `piece_in(talk.ask(Ask::Read).await)` is `Ok(Some(piece))`, `Ok(None)` at the end, or `Err(why)`. In `gives`, `content_so_far body before` is the content that it has.
3. **The program** says which requests come in pieces, and how large they may be: `InPieces::none().with(b"POST", b"/uploads", MOST)`. It starts the server with `serve_reading_until_stopped(config, stop_time, &Streaming::new(&router), &reader, …)`.

`NoPiece`, the `Err` above, is a reply too:

| What happened | `BodyCut` | The client gets |
|---|---|---|
| The body is malformed, such as a bad chunk | `Malformed` | 400 |
| There is more than the reader allows | `TooLarge` | 413 |
| The client was too slow | `Late` | 408 |
| The client has gone | `Gone` | nothing |

- **The route is named twice,** in the table and in the reader, by the same method and pattern. Nothing checks that they agree, so make the path one constant for both, as `UPLOADS` is in the example. Under `nest` the reader needs the whole path. A HEAD request that goes to a GET route comes whole, unless the reader names HEAD too.
- **If the reader lacks the route,** the body comes whole with the request, within the server's usual limit, and a larger one is answered with 413. The handler is told at once that the body has ended. So begin with the `Body` argument, as the example does, and the handler is right in both cases.
- **After the client has left:** until the server has closed the connection, the handler may still get what came before. After that it is told that the body is whole if it has read all of it, and otherwise that the client has gone, also if the rest had come.
- **What you did before the end** stays done. A handler that stores pieces has to undo it if the body isn't whole, such as by a transaction that it commits only after the last piece.
- **When the client is too slow:** if the handler has waited for the body for `RILL_BODY_SECONDS` in all, if nothing came for `RILL_MAX_WAIT_SECONDS`, or if one wait took `RILL_ROOM_SECONDS` while the handler keeps a connection to the database. The time in which the handler does something else doesn't count.
- **A `Timed`** begins anew with each answer about the body, and doesn't cut off the wait for a piece.
- **A `Limited`** measures only content that comes with the request. So it refuses no body in pieces, and the limit in the reader is the one that holds.
- **A reply before the end** is sent, and the connection closes after it. Once the handler has opened a reply, it can't read on.
- **Behind an access control** it is `Guard::new(access, AsyncProtected::reading(operation, |start| f(start)))`, where the policy's `Input` is `Admitted<A::Principal, X>`. A request that isn't admitted gets its 401 or 403 at once, without waiting for the body.

## 11. Where to go on

| For | See |
|---|---|
| Parts of the path, and what `main` sets up, as arguments | `examples/users` |
| State that requests share | `examples/counter` |
| An argument that relates a part of the path to one of the query | `tests/books` |
| An argument that checks two values of the query against each other, and a promise that needs an invariant | `tests/windows`, and rill-web in [architecture.md](architecture.md#rill-web) |
| A database, `async fn` handlers, and texts in JSON | `examples/notes` |
| Rows of a database that only one principal may see | `tests/letters` |
| An `async fn` handler behind an access control | `tests/letters_server`, and with the body in pieces `tests/uploads_server` |
| A request that a client may send again, with `Idempotency-Key` | `tests/orders_server` |
| A reply in pieces | `tests/pieces_server` |
| Settings from the environment | `examples/configured` |
| A router with many routes, and its proof | `tests/routes` |
| A query of your own, such as a join | `tests/queries`, and rill-db in [architecture.md](architecture.md#rill-db) |
| The order of the steps, and which example to copy for which handler | [`.claude/skills/rill-handler/SKILL.md`](../.claude/skills/rill-handler/SKILL.md), for people as well as for AI |
| The replies of a handler in the OpenAPI document | `Named(With(Price))` in `templates/service`, and rill-web in [architecture.md](architecture.md#rill-web) |
| Routes for some principals only, CORS and metrics | `examples/notice`, and rill-web in [architecture.md](architecture.md#rill-web) |

A handler that takes `State` should say in its contract what it does with the value, if it matters that two routes might get each other's: the router's table shows the value only as far as the contract does.

Routes that share one access control go into a group: `Behind::new(access, Secured::put(path, Handler, End), others)`. A protected handler outside a group still needs a `Guard` of its own. The build refuses it on a `Route` without one, and refuses a handler in a group that isn't protected.

`Router::openapi` describes what a handler reads without more. Its replies are described only for a handler in a `Named`, as `Named(With(Price))`. The output's type has to name them: `Json` and `Vec<u8>` do so already, a `Result` does if its failure has `NamesStatuses`, and a type with an `IntoReply` of its own needs a `NamesReplies`. The build refuses a list that leaves out a status which the failure can have. If it refuses a `Named` because the failure has no `NamesStatuses`, write that implementation, as `templates/service/src/main.rt` does for `Refused`.

An output that is a `Status` can't be named, since it can be any status that `Status` has. Give the handler an output type of its own instead, such as this one from `tests/replies` for a reply that is always 204, and `Result<Done, Refused>` if it can also refuse. If there are two statuses, make it an enum and name both:

```rattle
#[derive(Drop)]
struct Done;

impl IntoReply for Done {
    ghost reply_of = { λ _. specs.status_reply 204 };
    ghost exists = { λ _. ⊤ };
    ghost ready = { ⊤ };

    fn into_reply(self) -> Reply {
        Status::no_content().into_reply()
    }
}

impl NamesReplies for Done {
    ghost names = { [ specs.named 204 None ] };

    #[partial]
    fn named_replies() -> Vec<NamedReply> {
        vec![NamedReply { status: 204, media_type: None }]
    }
}
```

Its specification needs `named` and `status_reply`:

```antt
pub from Rattle.rill_web.specs use named, status_reply
```

If a status is named both with a media type and without one, as when a `Result` has a 400 with a body of its own and a failure with 400, its content can be any, and the document names none for it.

The names are about the handler's output. Other replies of the route come under their status if it is named, and else under `default`: an argument that can't be read, an access control that refuses, or a layer that replaces the reply. For a handler in `Asking`:

- If the database can't be reached, the handler is told so and replies with an output, so the status that it gives then is among the names, such as the 503 of `Refused` in `tests/letters_server`.
- If an `async fn` ends without a reply, or waits while it has no open question that an answer could come to, the reply is a 500. With an open question it waits for the database, whose time limit is for silence and not for a whole answer (see rill-server in [architecture.md](architecture.md#rill-server)). `Async` has a `Result` with `Stuck` as its output, so the 500 is named too.
- If the client has left, or the server's time to stop is up, nobody gets a reply, and the document says nothing of it.

A reply to HEAD has no content, but its `Content-Type` is that of the output, so the operation of a route for HEAD names the media type too. The server states the length of the content that the handler gave, and leaves the content out. A route for GET also takes HEAD, so both get the same head if there is content, unless something, such as an access policy, looks at the method, which is still `HEAD` in the request. Without content, GET gets `Content-Length: 0` and HEAD no length, and with status 204 or 304 neither gets one. Nothing checks this. Whoever answers HEAD in another way than GET has to give content of the length that GET would get, or none: then the server states no length. If only the length is known without the content, a handler that implements `Stream` can open its reply with it (section 10).

The token of `Authorization: Bearer` is not an argument of a handler, as `TypedHeader<Authorization<Bearer>>` is in axum. The `Access` takes it in `authenticate`, with `Bearer::of(head)`. Without credentials the answer has to be 401 with a challenge, and only the access control gives one. An argument of type `Header<T>` that can't be read gives 400. The token is only what the client says, and may hold any bytes that a field may: compare it with one that you know, in a time that doesn't tell how much of it is right, as `examples/notice` does.

REQ-DX-002 is met only in part: the shape of JSON is written by hand, though its code is derived.
