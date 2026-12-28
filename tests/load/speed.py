#!/usr/bin/env python3
"""Compares the last version with each other one, from what `measure.py --output FILE` wrote for the same versions on several machines.
It warns if the last one serves fewer requests in a second, and never fails for it. The p99 is only shown.

@req REQ-NFR-001
"""

import json
import statistics
import sys
from pathlib import Path

MOST_LOSS = 0.05
ENOUGH_MACHINES = 3
ROUNDING = 1e-9


def versions(measured):
    return list(dict.fromkeys(run["server"] for run in measured["runs"] if run["server"] != "reference"))


def changes(measured, key, old):
    """By case and connections, how much more the last version had than the old one, as a share, and what the old one had. Both are None if
    one of them didn't keep up in a run, which then has no latency."""
    groups, new = {}, versions(measured)[-1]
    for run in measured["runs"]:
        groups.setdefault((run["case"], run["connections"]), {}).setdefault(run["rate"], {}).setdefault(run["server"], []).append(run[key])
    for case, rates in groups.items():
        of_rate = rates[0 if key == "per_second" else max(rates)]
        if new not in of_rate:
            continue
        before, after = of_rate[old], of_rate[new]
        if None in before + after:
            yield case, None, None
        else:
            yield case, statistics.median(after) / max(statistics.median(before), 0.1) - 1, statistics.median(before)


def by_case(measurements, key, old):
    found = {}
    for measured in measurements:
        for case, change, value in changes(measured, key, old):
            found.setdefault(case, []).append((change, value))
    return found


def table(found, title):
    yield "| {} | Machines | Of these, didn't keep up | Before, lowest to highest | Change: median | Middle half | Largest |".format(title)
    yield "|---|---|---|---|---|---|---|"
    for (case, connections), every in found.items():
        pairs = [pair for pair in every if None not in pair]
        start = "| {}, {} connections | {} | {} | ".format(case, connections, len(every), len(every) - len(pairs))
        if not pairs:
            yield start + "| | | |"
            continue
        apart, values = sorted(change for change, _ in pairs), [value for _, value in pairs]
        low, _, high = statistics.quantiles(apart, n=4, method="inclusive") if len(apart) > 1 else apart * 3
        yield start + "{:,.0f} to {:,.0f} | {:+.1%} | {:+.1%} to {:+.1%} | {:+.1%} |".format(
            min(values), max(values), statistics.median(apart), low, high, max(apart, key=abs)
        )


def losses(found):
    """The cases in which the median of the machines lost more than `MOST_LOSS`, if there are enough machines."""
    for (case, connections), every in found.items():
        change = statistics.median(change for change, _ in every)
        if len(every) >= ENOUGH_MACHINES and change < -MOST_LOSS - ROUNDING:
            yield "{}, {} connections: {:+.1%} requests in a second".format(case, connections, change)


def main(files):
    if not files:
        raise SystemExit("usage: speed.py FILE...")
    measurements = [json.loads(Path(file).read_text(encoding="utf-8")) for file in files]
    steady = [measured for measured in measurements if measured["steady"]]
    *others, new = versions(measurements[0])
    for old in others:
        print("## {} against {}\n".format(new, old))
        print("\n".join(table(by_case(measurements, "per_second", old), "Requests in a second")), end="\n\n")
        print("\n".join(table(by_case(measurements, "p99", old), "p99 in us, at the highest rate")), end="\n\n")
        for loss in losses(by_case(steady, "per_second", old)):
            print("**Slower:** {}\n".format(loss))
            print("::warning title=Slower than {}::{}".format(old, loss), file=sys.stderr)
    if len(steady) < len(measurements):
        print("{} of the machines changed while they measured, and don't count for what is called slower.\n".format(len(measurements) - len(steady)))
    if len(steady) < ENOUGH_MACHINES:
        print("Too few steady machines to call anything slower.\n")
    print("The C reference changed by up to {:.1%} during a measurement.\n".format(max(abs(measured["drift"]) for measured in measurements)))
    processors = [measured["processor"] for measured in measurements]
    for name in sorted(set(processors)):
        print("- {} on {}".format(processors.count(name), name))


if __name__ == "__main__":
    main(sys.argv[1:])
