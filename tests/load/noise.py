#!/usr/bin/env python3
"""Says how far apart two measurements of the same programs were, from what `measure.py . . --output FILE` wrote on several machines.
A difference between two versions that isn't larger shows nothing.

@req REQ-NFR-001
"""

import json
import statistics
import sys
from pathlib import Path


def changes(measured, key):
    """By case and connections, how much more the second server had than the first, as a share, and what the first had."""
    groups = {}
    for run in measured["runs"]:
        if run["server"] != "reference":
            groups.setdefault((run["case"], run["connections"]), {}).setdefault(run["rate"], {}).setdefault(run["server"], []).append(run[key])
    for case, rates in groups.items():
        first, second = rates[0 if key == "per_second" else max(rates)].values()
        if None not in first + second:
            yield case, statistics.median(second) / max(statistics.median(first), 0.1) - 1, statistics.median(first)


def table(measurements, key, title):
    found = {}
    for measured in measurements:
        for case, change, value in changes(measured, key):
            found.setdefault(case, []).append((change, value))
    yield "| {} | Machines | Lowest to highest | Second against first: middle half | Furthest apart |".format(title)
    yield "|---|---|---|---|---|"
    for (case, connections), pairs in found.items():
        apart, values = sorted(change for change, _ in pairs), [value for _, value in pairs]
        low, _, high = statistics.quantiles(apart, n=4, method="inclusive") if len(apart) > 1 else apart * 3
        yield "| {}, {} connections | {} | {:,.0f} to {:,.0f} | {:+.1%} to {:+.1%} | {:+.1%} |".format(
            case, connections, len(pairs), min(values), max(values), low, high, max(apart, key=abs),
        )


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
