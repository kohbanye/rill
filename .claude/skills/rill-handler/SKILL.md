---
name: rill-handler
description: Write or change a web handler of a Rill application, with its specification and proof. Use when asked to add an endpoint, a route, a JSON type, a path or query argument, or a refusal to a program that uses rill_web, or to start a new Rill service.
---

# Writing a Rill handler

`docs/handlers.md` explains each part, with a program to copy in `templates/service`. Read it first. This page is the order to work in, what to copy for which kind of handler, and what goes wrong. For the languages, use the `rattle` and `antt` skills.

## Before any code

1. Say in one sentence for each endpoint what it answers, with which status, and what it refuses. If the request leaves that open, such as the status of a refusal or the largest number, ask or say what you chose. The build proves what the specification says, and can't tell that it says the wrong thing.
2. Write the rule in `specs/Lib.antt` as a function without HTTP: input → `Result` of output and refusal.
3. Cite the requirement that it states with `-- @req`, if the application has some.

A specification that you write or change needs a person's approval. Show the rule and the table in your answer, in words too.

## Find the form

| The handler | Copy from | Its line in the specification |
|---|---|---|
| Reads JSON, gives JSON or a refusal | `templates/service`: `Price`, `prices` | `on_reading (ReadsJson default_limits order_of request)` |
| Reads a part of the path as a number | `Input = Number`, with `Route::get(b"/doubles/{number}", …)` | `on_reading (exactly (number_at (take 1 captures)))`, and `take 1 captures` in the table too |
| Reads a part of the path as text | `examples/users`: `User`, `user_at` | `on_reading (exactly (text_at (take 1 captures)))`, and `take 1 captures` in the table too |
| Reads nothing and gives a status | `Health` of `rill_web`; `is_alive` in `examples/notes` | `on_reading (exactly (Ok tt))` |
| Changes state that requests share | `examples/counter`: `Add` in `Tracking`, `add` | `answered_keeping`, with the state before and after |
| Asks the database | `examples/notes` | `asking_moves`, in a table of another type |
| Lets only some clients in | `examples/notice`: `Guard::new` | `guarded_keeping`, around the handler's own line |

The first four go together in one table, each as `leaving_journal (… (take N captures))`, where N is the number of captures that the handler reads. `examples/counter` and `examples/notice` need more proof than `main` of the template: copy theirs as well. Handlers that ask the database need the router of `rill_web::asking`, and each other handler there stands in `AtOnce`.

## The steps

1. **Code.** A function for the rule, with `ensures { result ≡ specs.rule … }`. A struct for the handler, whose `answer` calls that function, and whose `outputs` says the same of its result. The proof of `answer` sees only the `ensures` of what it calls.
2. **Specification.** The rule, the names of the JSON fields in the order of the struct, the reader or writer of each type, and a `Handler` that ties them together.
3. **`specs/Impls.antt`.** The definitions for each type that derives `FromJson` or `ToJson`. Names are `impl-crate-FromJson-for-TYPE-within` and `-read`, and `impl-crate-ToJson-for-TYPE-written`, `-nesting` and `-exists`.
4. **Route.** One line in `main`, and one entry in `table` at the same place. Each `Route::…` line takes the routes above it, so the line written last is the first entry of `table`.
5. **Proof of `main`.** In both proofs, one fact for each route, that of the last line first:

   ```antt
   rw (known.new.ensures.value, known.post-routes.ensures.value, known.get-routes-2.ensures.value, known.get-routes.ensures.value) at …
   ```

   This is for `let routes = Route::get(…, End); let routes = Route::get(…, routes); let routes = Route::post(…, routes);`. The method and the variable give the name. The first `Route::get` with this variable has no number, the second has `-2`. If a name isn't found, take the proof out for a moment: the error then lists all that is known.
6. **Check.** `bazel run //PACKAGE:NAME.dev` until it finds no error, then `bazel build //PACKAGE`. Only the second is a verdict.
7. **Run it.** Start the program, and send with `curl` one request that it takes and one for each refusal. The proof says that a reply is right, and not that one comes.

## What goes wrong

| What you see | Usually |
|---|---|
| The goal of `answer` stays open though the code is right | The function that it calls has no `ensures`, or `outputs` says something else |
| The goals of `main` stay open | A fact for a route is missing or in another order, the entries of `table` are in another order, or a `take` is missing or has another number than the pattern has captures. A handler that reads from the path has `take` twice: in the table, since the router hands on that many, and in its own line, since `With` takes its input from these |
| A goal of an `impl-crate-…` | The fields are in another order than in the struct, a name is misspelled, or the reader is for another type |
| A goal on an overflow | The rule counts without a bound, and the code doesn't: widen the type, or use `checked_…` and refuse |

- Don't weaken the specification, take out a precondition or skip a proof to get a build through. If a goal is false, the code or the rule is wrong: say which.
- A name in AnTT text is the list of its bytes, such as `[ b'p', b'r' ]`. Compare each with the string in the code, since a wrong byte is a wrong promise that still can be proved if both have it.
- After a change of the specification, have it reviewed with the `spec-review` skill.

## Your answer

Say what the program now promises, in words, and what it doesn't, such as that a reply comes in time. Name each choice that the request left open, and each goal that is still open.
