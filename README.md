# Rill

A specification-first web backend ecosystem built on [Rattle](https://github.com/anthropics/rattle).

Rill aims at what Axum, Tokio, Hyper and their neighbours provide (an async runtime, HTTP, a web framework, serialization and database access), with each layer's contracts checked by Rattle's prover. An application states what its endpoints may do, and a verified build proves that the executable does nothing else.

Rill is under development and not ready for production, and Rattle itself is a research preview. These parts work:

- an HTTP/1.1 server that serves many connections from one thread, with limits and timeouts
- a router with typed arguments, access control, CORS, body limits, metrics, a log in memory and an OpenAPI document
- JSON in both directions, and forms and query strings as input, with derived conversions
- a PostgreSQL client with queries, transactions and a connection pool. A server asks its handlers' questions on up to a configured number of connections, one for each request that asks. Handlers can't use the client's own pool yet

[`examples/`](examples) has small servers, and [`templates/service`](templates/service) one to start from. `examples/notice` uses access control, CORS, metrics and the OpenAPI document. The server can write [lines about itself](docs/deployment.md#the-servers-lines) to standard error.

One process uses one core, and several can [serve one port](docs/deployment.md#on-several-cores). These are missing: a general async runtime, streamed bodies, TLS (use a reverse proxy), and a log of the requests that is written out. All clients wait while a handler runs. The [roadmap](docs/roadmap.md) says what each phase has so far. `python3 tools/ci/trace.py` lists the proof requirements of the first version that no specification or contract cites yet, or only in part.

## Documents

| | |
|---|---|
| [Requirements](docs/requirements.md) | What Rill must do, how each requirement is verified, and what it does not guarantee |
| [Architecture](docs/architecture.md) | The theorem a Rill server carries, the layers, and the main design decisions |
| [Trust model](docs/trust-model.md) | What is proved, reviewed, trusted and assumed |
| [Rattle's known issues](docs/rattle-issues.md) | What each means for Rill, and which risks are still to be accepted |
| [Taking in Rattle's fixes](docs/updating-rattle.md) | How a fix gets from Rattle to the servers built with Rill |
| [Roadmap](docs/roadmap.md) | Phases, what each has so far, and the open questions of Phase 0 |
| [Development](docs/development.md) | The specification-first workflow, setup and CI |
| [Releasing](docs/releasing.md) | The rehearsal, the checklist and the evidence of a release |
| [Writing a handler](docs/handlers.md) | From a template to a verified server with a handler of your own |
| [Versions](docs/versions.md) | The two version numbers, and what a compatible change of a specification is |
| [Running a server](docs/deployment.md) | Settings, a reverse proxy for TLS, and a supervisor |

## License

[Apache License 2.0](LICENSE), as Rattle.
