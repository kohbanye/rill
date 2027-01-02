# Running a server

Rill is not ready for production; see [README.md](../README.md). This page says how a Rill program expects to be run. It uses `examples/configured`, which reads its settings from the environment. CI runs that program with the settings below for nginx and systemd (`tests/live/deployment_test.py`).

| | |
|---|---|
| Address | 127.0.0.1 only. Others reach it through a proxy in the same network namespace: on the same machine, or for a container, in one that shares its network. Publishing a container's port is not enough. |
| Settings | Environment variables such as `RILL_PORT` and `RILL_MAX_BODY`, listed at `Settings` in [`packages/server/src/settings.rt`](../packages/server/src/settings.rt). An unknown name that starts with `RILL_` is an error, unless it starts with `RILL_DB_`. |
| Settings of the database | `RILL_DB_ADDRESS`, `RILL_DB_PASSWORD` and the others, listed at `Settings` in [`packages/db/src/settings.rt`](../packages/db/src/settings.rt). `RILL_DB_ISOLATION=serializable` asks PostgreSQL to run single statements at SERIALIZABLE too; see [below](#single-statements-at-serializable). It is off if it is left out, and no other value is accepted. |
| Database | `RILL_DB_CONNECTIONS` says how many connections the server may have, 8 if it is left out. With more than one, PostgreSQL may refuse transactions that get in each other's way, and `examples/notes` then answers 503. See [handlers.md](handlers.md#8-several-connections-to-the-database) for how often, and for when one connection is better. While all are in use, a request waits in line, for `RILL_LINE_SECONDS` at most, 30 by default. Then the client gets what the handler answers, which is 503 in the examples. While a query runs or waits for a lock, PostgreSQL doesn't look whether its connection was closed, unless `client_connection_check_interval` is set. Set it, or a `statement_timeout`: otherwise a transaction whose connection the server closed can hold its locks for as long as the query takes. |
| Exit status | 0 if it was told to stop, and did. 1 if it can't listen on its port, or can't go on. 2 if a setting is wrong, with a line on standard error. 3 if it could not ask for the signals because the program had started a thread. No Rill example starts one. |
| Signals | SIGTERM and SIGINT stop it in order; see [below](#stopping). |
| Log | With `RILL_LOG=events`, a line of JSON on standard error for each event of the server, such as that it listens or was told to stop. Without it there are none. See [below](#the-servers-lines). |

The exit statuses are those of `examples/configured`, and other programs may choose their own.

For a client the two times add up: first the time of its request in line, then the time of the answers to its handler's questions. `RILL_LINE_SECONDS` limits the first only and doesn't bound the second.

## The machine

What is proved holds on a machine that acts as Rattle's model says (E1 in [trust-model.md](trust-model.md)). Nothing checks this when the program starts. These conditions are the ones that a server is most likely to miss:

- **Processor:** x86-64-v3 with AVX turned on by Linux, and covered by the model: Intel's from Haswell on, or from Gracemont on for small cores, and AMD's from Zen on. One that reports a feature or a CPUID leaf newer than the model is not covered.
- **Virtual machine:** none with a memory key of its own (SEV, TDX), and none that is a copy of a running one.
- **Kernel:** one that acts as the model says, which follows what Linux 6.18 intends, without FRED, precise sampling or processor tracing. No release is claimed to match it. Rattle says that other releases differ from 6.18, as in loading, signals and how threads end.
- **Tracing:** no debugger, other tracer or uprobe is attached, and `RDTSC` isn't turned off, since the server reads a clock.
- **Descriptors 0, 1 and 2** are open at the start. If one is closed, what the program opens next takes its number. If all three are, that can be a client's socket, and that client would get what the program writes to standard error. In a shell, `2>/dev/null` is safe and `2>&-` is not.
- **Seccomp:** no filter refuses a call that the program needs, some of which its source doesn't show.

The other conditions are in two documents of `third_party/rattle`: under "The machine" in `rattle/docs/THREAT_MODEL_DETAILS.md`, and in `x86-model/x86-user/docs/CLAIM.md`, which also says how the kernel has to be built and started.

## Checking an executable

There has been no release yet. Each one will have the file `evidence.tar.gz`, with the executables of `examples/` in `bin/`, as samples. Before you run one of them, check that `release.yml` built it from that release's tag (REQ-VER-011). As a script, this stops at the first check that fails:

```sh
set -e
cd "$(mktemp -d)"
tag=v0.1.0
installed=/usr/local/bin/configured
commit=$(gh api "repos/kohbanye/rill/commits/tags/$tag" --jq .sha)
status=$(gh api "repos/kohbanye/rill/compare/$commit...main" --jq .status)
[ "$status" = ahead ] || [ "$status" = identical ]
gh release download "$tag" --repo kohbanye/rill --pattern evidence.tar.gz
gh attestation verify evidence.tar.gz --repo kohbanye/rill --deny-self-hosted-runners \
    --signer-workflow kohbanye/rill/.github/workflows/release.yml --source-ref "refs/tags/$tag" --source-digest "$commit"
tar -xzf evidence.tar.gz
(cd evidence && sha256sum --check --strict SHA256SUMS)
cmp "$installed" evidence/bin/configured
cat evidence/build-info.txt
```

A tag can name any commit, also one with another `release.yml`, so the first check is that `main` has the commit. The attestation says which workflow and commit made the archive, which is checked before it is unpacked. The installed file then has to be the same as the one in it. `build-info.txt` says which compiler did, and `verdicts/` has the build's log and the axioms of each executable, of which there should be none.

This is for Rill's own executables. For a program of yours, compare the installed file with the one that your own verified build made.

## Behind a reverse proxy

Rill has no TLS, so a reverse proxy has to terminate it (REQ-HTTP-015). What the theorems say then holds behind the proxy, and the proxy and its link to Rill are trusted (E5 in [trust-model.md](trust-model.md)). For nginx:

```nginx
upstream rill {
    zone rill 64k;
    server 127.0.0.1:8080 max_conns=200;
    keepalive 16;
    keepalive_timeout 30s;
}

server {
    listen 443 ssl;
    server_name example.com;
    ssl_certificate /etc/ssl/example.com.pem;
    ssl_certificate_key /etc/ssl/private/example.com.key;
    client_max_body_size 2m;

    location / {
        proxy_pass http://rill;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header Connection "";
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
```

- Rill closes a connection that sends no request for `RILL_MAX_WAIT_SECONDS` or `RILL_HEAD_SECONDS`, whichever is shorter. Both are 60 by default. The proxy's `keepalive_timeout` has to be shorter than both, or it may send a request on a connection that Rill is closing.
- `max_conns` limits the connections, and `zone` makes all workers of nginx count together. Rill keeps a request in memory until it has all of it, unless its handler [takes the body in pieces](handlers.md#the-body-of-a-request-in-pieces), so 200 bodies of 2 MiB take 400 MiB, and what the application makes of them comes on top. When all are taken, nginx answers 502.
- `keepalive` is for each worker, and idle connections may come on top of `max_conns`. All together have to stay well below the 1000 places that Rill has by default.
- When Rill closes a connection, it ends its own side first and reads on until the client ends the other, for up to `RILL_LINGER_SECONDS`, which are 5 by default. nginx does the same for up to 30 seconds in all and 5 without input, as `lingering_time` and `lingering_timeout`. Rill has fewer places than nginx, so its time is shorter. An application that takes large uploads over slow connections may need more, or a client may lose the answer that refuses one.
- Rill also closes a connection whose client falls behind `RILL_MIN_RATE`, 240 bytes a second by default, as Kestrel does; 0 turns this off. The rate is that of the whole connection: each byte that Rill offers to the kernel adds its time to what is left for the bytes before it, also across responses, so after a response of 1 MiB the client has over an hour for all that waits by then. Once something has to wait, the client has at least `RILL_GRACE_SECONDS`, 5 by default, before the rate closes the connection. So a small rest, of less than the rate times the grace, only has to be taken within the grace. The client gets the grace anew only once the kernel has taken all that Rill offered, even if Rill has more to send: while some of it always waits, only the bytes that are offered for the first time add to the client's time. The time without any bytes, `RILL_MAX_WAIT_SECONDS`, counts besides, and may be over sooner. Bytes from the client start it again too, but a client that only takes a response sends none. Then it goes by the bytes that the kernel accepts from Rill, as nginx's `send_timeout` does, and a full kernel buffer accepts more only after the client has taken a good part of it. So with the default settings a steady client that has more to take than the kernel holds may be closed though it takes more than 240 bytes a second. In a trial on one machine over loopback, with responses of 1 MB, clients at 1.2 KB/s and below were closed after two to three minutes, those at 1.5 KB/s in part, and those at 2 KB/s not within 400 seconds. This is an observation and no guarantee: the figure depends on the kernel's buffer. A higher `RILL_MAX_WAIT_SECONDS` lowers it. Behind nginx, the client that Rill sees is nginx. With the settings above it buffers responses, in memory and then in temporary files, so a slow client of nginx shows only when these are full (`proxy_buffers`, `proxy_max_temp_file_size`).
- `client_max_body_size` is Rill's default limit, `RILL_MAX_BODY`. A larger body gets 413 from either.
- Rill refuses some targets that a proxy may let through, such as a path with `..` or `%2F`, with 400.
- Rill writes a `Date` field from the system's real-time clock, so keep that clock right. nginx replaces the field with its own.
- Rill gives an application the `X-Forwarded-*` fields as the client or proxy sent them, and does nothing with them itself. An application may trust only fields that the proxy sets or removes, and only if no untrusted process can connect to Rill's port itself: Rill doesn't tell where a connection comes from. The `proxy_set_header` lines of a `location` replace all those of the blocks around it, so repeat here any that you set there.

## Under a supervisor

A Rill program ends when it runs out of memory or when it can't go on, so something has to start it again (REQ-NFR-003, E6). For systemd:

```ini
[Unit]
Description=A Rill server
After=network.target
StartLimitIntervalSec=0

[Service]
ExecStart=/usr/local/bin/configured
Environment=RILL_PORT=8080 RILL_LOG=events
DynamicUser=yes
Restart=always
RestartSec=1
RestartPreventExitStatus=2 3
TimeoutStopSec=30
LimitNOFILE=4096
MemoryMax=1G

[Install]
WantedBy=multi-user.target
```

- These settings leave descriptors 0, 1 and 2 as systemd has them by default, which systemd.exec(5) gives as `/dev/null`, the journal, and the same as 1. So all three are open.
- `RestartPreventExitStatus` leaves a program with a wrong setting stopped, and one that could not ask for the signals, since starting it again would not help.
- `TimeoutStopSec` has to be longer than `RILL_STOP_SECONDS`, which are 20 by default, and a second more for the last lines of a log. Otherwise systemd kills the program while it still answers.
- The server has places for 1000 descriptors, its own few included (one more if it writes lines), and closes a connection at once if there is no place for it. `LimitNOFILE` has to be more than that. If descriptors do run out, the server goes on and new clients wait.
- A connection that Rill closes keeps its place until the client has ended its side, and for `RILL_LINGER_SECONDS` if the client never does. A server that takes many short connections from such clients needs more places: 200 of them a second fill 1000 places in 5 seconds. `Config::places` sets the number, or set `RILL_LINGER_SECONDS` to less. Closing in stages also costs time: on one core at full load, a server that answers one request per connection serves about a tenth fewer connections than one that closes at once. Clients that keep their connections don't pay for it.
- Nothing limits the memory of all connections together, so set `MemoryMax`.

## The server's lines

`RILL_LOG` is `events` or `off`, and `off` if it is left out. A program that doesn't read its settings from the environment sets `log` in its `Config`: `Config::defaults()` has `Log::Off`, and an application that `rill new` made serves with `Config::defaults().with_log(Log::Events)`. The lines look like this:

```json
{"time":"2026-12-29T03:42:40Z","level":"INFO","msg":"listening","port":8080}
```

| `msg` | `level` | When | What else is in it |
|---|---|---|---|
| `listening` | `INFO` | Clients can connect | `port` |
| `can't accept` | `WARN` | The kernel gives no new client, for lack of descriptors for example. Once, until accepting works again | `errno` |
| `stopping` | `INFO` | The first SIGTERM or SIGINT came | `open`: the connections that are open |
| `stopped` | `INFO`, `WARN` or `ERROR` | The server ends | `why`: `all done`, `time is up`, `second signal` or `can't go on`; for the second and third also `open`, the connections that were still open when it last woke |
| `lines lost` | `WARN` | Lines had no room | `count` |

There is no line for a request yet; the proxy's access log has those. `Logged` in `rill-web` is for an application that wants the lines of its replies in its own journal, where they stay in memory until it takes them. An operator wants the server's.

The server has one thread, so it asks with `poll` whether standard error has room before it writes, and writes at most 4096 bytes at once. Up to 64 KiB of lines wait in memory. What has no room there is lost and counted. If a write fails, the server serves on and tries again with the next line. When it ends, whoever reads the lines has one second to take the rest. So standard error can hold up the server, and with it all clients, only in these cases:

- **A pipe or a journal's socket with other writers:** one of them may take the room between the question and the write. Give the server one of its own. In systemd, processes of one unit share the socket, so let each server have a unit, as with a template unit.
- **A pipe whose reader makes it smaller** (`F_SETPIPE_SZ`).
- **A file:** `poll` always says that a regular file has room, and the write then takes as long as the disk does. On a local disk that is seldom noticed, since Linux takes the bytes into memory first, but a disk that can't keep up, or `O_SYNC`, still holds up all clients. So lead standard error to the journal or a pipe if you can, to a file only on a local disk, and never to one on a network disk. On a network disk (Lustre), a trial build that wrote a line for each of 67,500 replies a second once kept its clients waiting for about 4 seconds. `RILL_LOG=events` writes far fewer lines, but each can wait as long. A local disk was not measured.
- **A terminal** whose output is stopped, as with Ctrl-S, or that is slow.

None of this holds for the journal of systemd with one server in the unit, as above, nor for a pipe that only the server writes to. If standard error is a file and the process has a limit for the size of files (`LimitFSIZE`), reaching it ends the process.

With the lines on, the server's first call is `fcntl` with `F_DUPFD_CLOEXEC`: it gets a number of its own for standard error, from 3 on, and closes it in the end. So nothing that the program does with descriptor 2 later can send the lines to somebody else, and closing descriptor 2 at the start leads them nowhere else either. If the call fails, because descriptor 2 is closed or the process has no descriptor left, the server serves without lines, and nothing says so. So if you turned the lines on and the one for `listening` is missing, look at where standard error leads.

## Time limits

When a time limit is up while the database works on a question (that of a `Timed`, or the `seconds` of the question itself), Rill closes the connection to the database and opens another one for a later request. It does the same if a `Timed` ends a handler that has a transaction open. A handler that asks with `seconds` that have passed already is only told so: it keeps its connection, and a transaction that is open there stays open. Rill doesn't ask PostgreSQL to cancel a statement. This has two costs:

- A request that finds no other connection free waits until the new one is open.
- PostgreSQL goes on with the statement until it ends, or until it notices that the connection is closed, which without `client_connection_check_interval` is only when it writes the answer. What a statement outside of a transaction block changes may stay, so a client that got the limit's status may find it done. The same goes for a `COMMIT`: if the time was up while it was under way, nobody can tell from the reply whether the transaction was kept.

Set `statement_timeout` for the role that Rill uses, a little longer than the longest limit, so that such statements don't pile up: `ALTER ROLE app SET statement_timeout = '10s'`. `client_connection_check_interval` lets PostgreSQL look for a closed connection while a statement runs. It is off by default, and needs a system that can tell, such as Linux.

## Single statements at SERIALIZABLE

A statement that a handler asks outside of a transaction runs at the default level of the session, which PostgreSQL ships as READ COMMITTED. Two requests that each send one `INSERT … SELECT count(*) …` at the same time can then both commit, although neither would have if they had run one after the other. With `RILL_DB_ISOLATION=serializable`, Rill sends `default_transaction_isolation=serializable` when it opens a connection (REQ-DB-006). That counts more than a default set for the role or the database. Each single SELECT, INSERT, UPDATE or DELETE then takes its place in one order with the SERIALIZABLE transactions. Transactions that name their level, as those of `rill-db` do, keep it.

**Some things have to be so that Rill doesn't check.** If one of them isn't, nothing fails, and the promise is gone:

- **Every program that writes to these tables does so at SERIALIZABLE,** also migrations, scheduled jobs and `psql`. PostgreSQL doesn't look for conflicts with a transaction at a lower level. `ALTER ROLE other SET default_transaction_isolation = 'serializable'` helps for a program that sets no level itself. `TRUNCATE`, `REPACK (CONCURRENTLY)` and an `ALTER TABLE` that writes the table anew aren't safe beside running requests at any level (PostgreSQL 19, §13.6): stop the server for them.
- **A statement reads and writes only through its own transaction, in tables of this one database server.** PostgreSQL finds no order for what goes through another connection, as with `postgres_fdw` or `dblink`, even if that leads back to the same database.
- **No pooler in between drops or mixes up the setting.** Rill has a pool of its own, so it can do without one. Behind PgBouncer, don't rely on what Rill sends:

| PgBouncer | What happens |
|---|---|
| As it is shipped | It refuses the connection with `unsupported startup parameter`, so you notice |
| `default_transaction_isolation` in `track_extra_parameters` | It means to set the level for each client. Up to 1.26.2, the newest version when this was written, clients of one pool that ask for different levels can get each other's in transaction pooling, without an error ([issue 1634](https://github.com/pgbouncer/pgbouncer/issues/1634)) |
| `default_transaction_isolation` in `ignore_startup_parameters` | It drops the setting without a word, and statements run at whatever level the pooler's own connection has |

So give the level to the role that PgBouncer logs in as, and let only programs that never change it use that role:

1. `ALTER ROLE app IN DATABASE shop SET default_transaction_isolation = 'serializable'`. Without `IN DATABASE`, an older setting for the role in that database would win.
2. Take the parameter out of `track_extra_parameters`, put it into `ignore_startup_parameters`, and restart PgBouncer. This applies to all that it serves, so other programs that ask for a level by this parameter lose it too. If there are any, give Rill a PgBouncer of its own.

Nothing else may change the setting either: no event trigger at the login, no `SET`, and no function that calls `set_config`.

**What it costs:**

- **40001 on single statements.** PostgreSQL may refuse any of them, a SELECT included, with SQLSTATE 40001 (`serialization_failure`). The handler then asks again, or answers 503. Rill doesn't repeat a statement by itself.
- **Repeating is safe after 40001, and not after a lost answer.** After 40001 the statement was rolled back, with all that it wrote to tables of this server. If a function that it calls also writes through a connection of its own, as with `dblink`, that may stay, and repeating isn't safe. A number taken from a sequence is used up. If no answer came, because the connection broke or a time limit was up, or if the error is 40003 or 08007, the statement may have been carried out, and repeating it may do it twice.
- **Throughput.** Measured with PostgreSQL 19.0 and `pgbench -n -M prepared -T 6 -c 8 -j 2` at scale 10 over a Unix socket on one machine, in two short rounds each: single SELECTs by key (`-S`) fell by 19%, from about 302,000 to 243,000 a second. Transactions of an UPDATE, a SELECT and an INSERT (`-N`) fell by 2%, from about 46,500 to 45,500 a second, with 2 refused in each round. This is PostgreSQL alone, without Rill, and no guarantee. Requests that write what others read are refused more often.
- **Not on a hot standby.** Every statement fails there with `cannot use serializable mode in a hot standby`. Leave the setting out for a server that reads from a standby.

**What it doesn't cover:**

- Transactions that name a lower level. They have no place in the order, and nothing is proved of any requests among which there is one.
- Two single statements as one step. Each is a transaction of its own, and those of other requests can stand between them. What belongs together goes into one transaction.
- The order of time. A request may be shown a state from before a change that was already confirmed to another client.

HikariCP (`transactionIsolation`) and SQLAlchemy (`isolation_level` of an engine) have such a setting for a whole pool, and pgx and sqlx let a program set the same parameter for each connection.

## A slow client in a transaction

A handler that gives its reply [in pieces](handlers.md#a-reply-in-pieces-and-the-database) while a transaction is open keeps its connection to the database as long as it waits for the client. `RILL_ROOM_SECONDS`, or `room_time` in `Config`, limits each such wait (REQ-HTTP-028). It is 10 by default, and 0 turns it off. nginx's `send_timeout` also limits each wait for a client, and not the whole response. A reply outside a transaction holds no connection while it waits, and has no limit here.

- **A client that stops reading** holds the connection for these 10 seconds once the kernel's buffers are full, and then loses the rest of the reply: the last chunk is missing, or the content is shorter than its stated length. An HTTP/1.0 client can't tell this from a whole reply unless the handler stated the length. Requests that it had sent after this one on the same connection get no response.
- **A client that takes just enough** can hold it for much longer, since each piece has the 10 seconds anew. For a reply of 100 MiB in pieces of 64 KiB, one piece every 10 seconds makes 4.4 hours. In a trial on one machine over loopback, the slowest clients that got through took 14 KB/s with pieces of 64 KiB and 4 KB/s with pieces of 1 KiB, which makes 2 and 7 hours for 100 MiB. This is an observation and no guarantee: the kernel's buffer decides when there is room.
- **To bound the whole transaction,** set `transaction_timeout` in PostgreSQL 17 or later, which is off by default. PostgreSQL then ends the session, and the next question of the handler fails. What the handler does then is up to it; if it asks nothing more, it doesn't notice. The setting counts the time of the handler and the database too. `idle_in_transaction_session_timeout` limits each pause between two questions.
- **If the reply should go on however slow its client is,** set 0. A slow client can then keep a connection for hours, as above, and one that takes nothing until `RILL_MAX_WAIT_SECONDS` or the minimum rate closes its connection.
- **A handler that takes the body of its request [in pieces](handlers.md#the-body-of-a-request-in-pieces)** has the same limit for each wait for its client while it has a transaction open. Once the time is up, the server looks for more once. If nothing has come, the handler is told that the client is late. It goes on, unlike one that replies, and can roll back and answer 408.

## Clients that end their input

A client can end its side of the connection and still read the reply (RFC 9112 §9.6), and to the server a client that has closed the connection looks the same. Rill serves both on (REQ-HTTP-010). With `RILL_HALF_CLOSE=0`, or `half_close: false` in `Config`, such a client counts as gone once the server has nothing to read from it or to write to it. The server then closes the connection, as it always does after a reset. hyper has a setting of the same name, off unless it is set; Go, Kestrel and nginx also take the end of the input for the end of the client by default.

The server learns of the end only between two rounds of its work, and not before the kernel has room for what the client sent ahead of it. Until then a handler may go on, and also commit. From then on:

- **The handler waits for an answer of the database:** it goes on with the answer and may ask more, also for a `COMMIT`, until it replies or next opens a reply, gives a piece or sleeps. If it replies, nobody gets that. If it opens, gives or sleeps, it is let go there, and a transaction that is open is rolled back. So a handler that is yet to open its reply or to sleep before its `COMMIT` doesn't reach the `COMMIT`.
- **It sleeps:** it is let go, also before it has opened its reply, and a transaction that is open is rolled back. What it committed stays.
- **It still stands in line for a connection:** its question fails without having been asked.
- **It has opened its reply and waits to give more:** it is let go, and a transaction that is open is rolled back. What it committed stays.

So with 0, a client that ends its input right after its request may get no reply if the handler has to wait, and one that sends two requests and then ends its input may get neither if the first has to wait. Leave it at 1 if you don't know all clients: some, such as `nc -N`, end their input as soon as they have sent it.

## Stopping

When it gets SIGTERM or SIGINT, the server closes its listener and the connections on which no request has begun. On each other connection it answers the first request that has no reply yet, with `Connection: close`, and does nothing for what the client sent after that one. It ends with status 0 once all connections are closed and nothing waits for the database. For that it has `RILL_STOP_SECONDS`, 20 by default. An application that `rill new` made has 20 as well, as `STOP_SECONDS` in its `src/main.rt`, until it reads its settings from the environment. When they are up, it writes once more to each client for which it has something, closes all connections, and ends with status 0 too (REQ-RT-013).

- Whatever runs the server has to give it longer than `RILL_STOP_SECONDS` before it kills it, and with `RILL_LOG=events` longer than a second more: `TimeoutStopSec` of systemd, or `terminationGracePeriodSeconds` of Kubernetes, which is 30 by default.
- That second is for the last lines, if whoever reads them is slow. It begins once all connections are closed, so no client waits for it.
- A second SIGTERM or SIGINT ends it at once, as if the time were up. Two of the same kind that come before the server has read the first count as one, since Linux doesn't queue them (signal(7)). uvicorn does that only for a second SIGINT, so take care that nothing sends SIGTERM twice.
- SIGTERM lets requests finish, as with uvicorn. nginx uses SIGQUIT for that, and stops at once on SIGTERM.
- Go's `Shutdown`, uvicorn and nginx have no limit until one is set. Rill has one from the start.
- A client that has sent a part of a request may send the rest, as with Go. uvicorn closes that connection.
- A handler that computes for long can delay the end beyond the limit, since the server has one thread and doesn't interrupt it.
- The status is 0, where uvicorn ends by the signal that it got.
- Replies made before the signal are still sent, without `Connection: close`. What a client sent after the request whose reply says `Connection: close` was not acted on, so it can send that again to another server (RFC 9112 §9.6). A request that got no reply for another reason, such as that the time was up, may have been carried out or not. Only one that is safe to repeat should be sent again (RFC 9110 §9.2.2).
- A request that has reached the machine, but that the server has not read, gets no answer: its connection is closed. A client or proxy has to be ready for that, as when any idle connection is closed.
- Status 0 doesn't say that every request was answered, nor that a client got its last reply. That the server comes to an end at all is not proved; see [trust-model.md](trust-model.md).
- A signal that comes before the program has asked for the signals ends it as it ends any program. It has served nobody then.

This is so for programs that call `serve_with` or `serve_until_stopped`, such as `examples/configured`, `examples/notes` and a new application. One that calls `run`, `run_with` or `run_asking` handles no signal: SIGTERM ends it at once, and requests that are being answered are lost.

## On several cores

A Rill program uses one core. To use more, run several processes of it on one port, such as one for each core, each with `RILL_REUSE_PORT=1` (REQ-RT-002). The kernel then deals new connections out to them. nginx calls this `reuseport`, gunicorn `reuse_port` and Node.js `reusePort`. It is off by default: a second server on a taken port ends with status 1, and so does one that sets it if the first doesn't.

For systemd, install the unit above as the template `/etc/systemd/system/configured@.service`, with this in `/etc/systemd/system/configured@.service.d/port.conf`:

```systemd
[Service]
User=rill
Environment=RILL_REUSE_PORT=1
```

Then `systemctl enable --now configured@1 configured@2` runs two processes.

- The program has to read its settings from the environment, as `examples/configured` does with `Settings::from_environment`, or set `reuse_port` in its `Config`. A new application serves with `Config::defaults()`, which leaves it out: the first process then serves alone, and systemd starts the others again and again.
- All processes on the port have to run as the same user, or Linux refuses the port to the later ones (`SO_REUSEPORT` in socket(7)). `User` names it here, so that it doesn't depend on the name that `DynamicUser` alone derives from that of the unit. That name is the same for all units of one template, so services that have to be kept apart need different users.
- While the option is on, any program of that user can listen on the port too and take a part of the clients. So the user has to be the service's own.
- systemd starts each process again if it ends. The processes know nothing of each other, and there is no parent process, as nginx and gunicorn have.
- The processes share no memory. What an application keeps in its journal, such as a count, a session or a limit on requests, is that of one process, and the next request of a client may reach another. Keep what all have to know in the database.
- Logs and metrics are those of one process. A request for `/metrics` reaches any of them, so its numbers are not those of the whole service.
- Every limit is for each process, so what the machine and the database have to bear is that times the number of processes: the places for connections, `MemoryMax`, and `RILL_DB_CONNECTIONS`. PostgreSQL has to allow the connections of all processes together, and its `max_connections` is typically 100.
- The kernel chooses a process by the addresses and ports of the connection, and not by how busy the process is. With few connections, such as those that a proxy keeps open, one process may get most of the work.
- Clients that a process has not accepted yet when it ends are cut off, even if others still serve the port. With `net.ipv4.tcp_migrate_req` at 1, which is not the default, Linux tries to give them to another process. A client that a process has accepted always ends with that process.
