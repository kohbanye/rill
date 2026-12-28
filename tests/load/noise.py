#!/usr/bin/env python3
"""Says how far apart two measurements of the same programs were, from what `measure.py . . --output FILE` wrote on several machines.
It describes these machines and sets no limit from which a difference between two versions counts.

@req REQ-NFR-001
"""

import json
import statistics
import sys
from pathlib import Path


def changes(measured, key):
    """By case and connections, how much more the second server had than the first, as a share, and what the first had. Both are None if
    a server didn't keep up in one of the runs, which then has no latency."""
    groups = {}
    for run in measured["runs"]:
        if run["server"] != "reference":
            groups.setdefault((run["case"], run["connections"]), {}).setdefault(run["rate"], {}).setdefault(run["server"], []).append(run[key])
    for case, rates in groups.items():
        first, second = rates[0 if key == "per_second" else max(rates)].values()
        if None in first + second:
            yield case, None, None
        else:
            yield case, statistics.median(second) / max(statistics.median(first), 0.1) - 1, statistics.median(first)


def table(measurements, key, title):
    found = {}
    for measured in measurements:
        for case, change, value in changes(measured, key):
            found.setdefault(case, []).append((change, value))
    yield "| {} | Machines | Of these, didn't keep up | Lowest to highest | Second against first: middle half | Furthest apart |".format(title)
    yield "|---|---|---|---|---|---|"
    for (case, connections), every in found.items():
        pairs = [pair for pair in every if None not in pair]
        start = "| {}, {} connections | {} | {} | ".format(case, connections, len(every), len(every) - len(pairs))
        if not pairs:
            yield start + "| | |"
            continue
        apart, values = sorted(change for change, _ in pairs), [value for _, value in pairs]
        low, _, high = statistics.quantiles(apart, n=4, method="inclusive") if len(apart) > 1 else apart * 3
        yield start + "{:,.0f} to {:,.0f} | {:+.1%} to {:+.1%} | {:+.1%} |".format(min(values), max(values), low, high, max(apart, key=abs))


def main(files):
    if not files:
        raise SystemExit("usage: noise.py FILE...")
    measurements = [json.loads(Path(file).read_text(encoding="utf-8")) for file in files]
    processors = [measured["processor"] for measured in measurements]
    print("\n".join(table(measurements, "per_second", "Requests in a second")), end="\n\n")
    print("\n".join(table(measurements, "p99", "p99 in us, at the highest rate")), end="\n\n")
    print("The C reference changed by up to {:.1%} during a measurement.".format(max(abs(measured["drift"]) for measured in measurements)), end="\n\n")
    for name in sorted(set(processors)):
        print("- {} on {}".format(processors.count(name), name))


if __name__ == "__main__":
    main(sys.argv[1:])
