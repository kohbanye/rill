#!/bin/sh
# Measures requests per second of two servers in turn. Each server gets the first core that this shell may
# use, and the load generator six others. Usage: run.sh RILL_SERVER AXUM_SERVER [ROUNDS]
set -eu
rill=$1
axum=$2
rounds=${3:-3}
set -- $(python3 -c 'import os; c = sorted(os.sched_getaffinity(0)); print(c[0], ",".join(map(str, c[2:8])))')
server_core=$1
load_cores=$2

measure() {
    taskset -c "$server_core" "$1" &
    server=$!
    sleep 1
    rate=$(taskset -c "$load_cores" oha --no-tui --worker-threads 6 -z "${SECONDS_EACH:-10}s" -c 64 \
        "http://127.0.0.1:$2/" | awk '/Requests\/sec/ { print $2 }')
    kill "$server"
    wait "$server" 2>/dev/null || true
    echo "$3 $rate"
}

for round in $(seq "$rounds"); do
    measure "$rill" 8080 rill
    measure "$axum" 8081 axum
done
