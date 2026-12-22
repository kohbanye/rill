# Rill

A specification-first web backend ecosystem built on [Rattle](https://github.com/anthropics/rattle).

Rill aims at what Axum, Tokio, Hyper and their neighbours provide (an async runtime, HTTP, a web framework, serialization and database access), with each layer's contracts checked by Rattle's prover. An application states what its endpoints may do, and a verified build proves that the executable does nothing else.

Rill is in Phase 0: requirements, architecture and CI. There is no usable library yet, and Rattle itself is a research preview that is not meant for production.

## Documents

| | |
|---|---|
| [Requirements](docs/requirements.md) | What Rill must do, how each requirement is verified, and what it does not guarantee |
| [Architecture](docs/architecture.md) | The theorem a Rill server carries, the layers, and the main design decisions |
| [Trust model](docs/trust-model.md) | What is proved, reviewed, trusted and assumed |
| [Roadmap](docs/roadmap.md) | Phases and the open questions of Phase 0 |
| [Development](docs/development.md) | The specification-first workflow, setup and CI |
