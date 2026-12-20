"""Run against the disposable Compose benchmark stack (creates real orders)."""
import csv
import json
import math
import os
import statistics
import urllib.request
from pathlib import Path
from time import perf_counter

import sys

N = int(os.getenv("N", "300"))
REPS = int(os.getenv("REPS", "3"))
F = os.getenv("FRONTEND", "http://frontend:5000")
C = os.getenv("CATALOG1", "http://catalog:5001")
DOCS = Path(__file__).resolve().parents[1] / "docs"
INFO = F + "/info/1"
UPDATE = C + "/update/1"
STATS = F + "/cache/stats"


def api(url, method="GET", data=None):
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, body, {"Content-Type": "application/json"}, method=method)
    with urllib.request.urlopen(req, timeout=70) as response:
        return json.load(response)


def configure(enabled):
    api(F + "/cache/config", "POST", {"enabled": enabled})
    api(F + "/cache/clear", "POST")


def measure(case, enabled, price):
    configure(enabled)
    if case == "Purchase":
        api(UPDATE, "PUT", {"quantity": N})
    url = F + "/search/Distributed%20Systems" if case == "Search" else INFO
    if case in ("Info", "Search", "Mixed", "After update"):
        api(url)
    before = api(STATS)
    samples = []
    for i in range(N):
        update = (UPDATE, "PUT", {"price": price + 1 + i % 2})
        if case == "After update":
            api(*update)
        elif case == "Cold info":
            api(F + "/cache/clear", "POST")
        elif case == "Invalidate":
            api(INFO)

        args = (url,)
        if case == "Update" or (case == "Mixed" and i % 10 == 9):
            args = update
        elif case == "Purchase":
            args = (F + "/purchase/1", "POST")
        elif case == "Invalidate":
            args = (F + "/cache/invalidate/1", "POST")

        start = perf_counter()
        api(*args)
        samples.append((perf_counter() - start) * 1000)

    after = api(STATS)
    hits = after["hits"] - before["hits"]
    misses = after["misses"] - before["misses"]
    if enabled and case == "After update" and misses != N:
        raise RuntimeError("Expected a miss after every update")
    if enabled and case in ("Info", "Search") and hits != N:
        raise RuntimeError("Expected warm hits")
    return samples, hits, misses


def chart(labels, groups, filename):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(9, 4.8), layout="constrained")
    for j, (name, values) in enumerate(groups):
        positions = [i + (j - (len(groups)-1)/2)*0.38 for i in range(len(labels))]
        bars = ax.bar(positions, values, 0.36, label=name, color=["#244568", "#008575"][j])
        ax.bar_label(bars, fmt="%.2f", padding=3)
    ax.set_xticks(range(len(labels)), labels)
    ax.set_ylabel("Mean latency (ms)")
    ax.margins(y=0.2)
    ax.spines[["right", "top"]].set_visible(False)
    if len(groups) > 1:
        ax.legend()
    fig.savefig(DOCS / filename, dpi=160)
    plt.close(fig)


def main():
    original = api(C + "/info/1")
    previous = api(STATS)["enabled"]
    cases = ["Info", "Search", "Purchase", "Update", "Mixed",
             "Cold info", "After update", "Invalidate"]
    means = {}
    rates = {}
    with (DOCS / "results.csv").open("w", newline="") as output:
        writer = csv.writer(output)
        writer.writerow(["operation", "enabled", "run", "n", "mean_ms", "median_ms",
                         "p95_ms", "hits", "misses", "hit_percent"])
        for case in cases:
            samples = {False: [], True: []}
            counts = {False: [0, 0], True: [0, 0]}
            for run in range(1, REPS + 1):
                modes = (False, True) if run % 2 else (True, False)
                for enabled in modes:
                    try:
                        values, h, m = measure(case, enabled, original["price"])
                    finally:
                        try:
                            api(UPDATE, "PUT", {"price": original["price"],
                                               "quantity": original["quantity"]})
                        finally:
                            configure(previous)
                    samples[enabled].extend(values)
                    counts[enabled][0] += h
                    counts[enabled][1] += m
                    record(writer, case, enabled, run, values, h, m)
                    output.flush()
                    print(case, enabled, run, round(statistics.mean(values), 3), "ms")
            for enabled, pooled in samples.items():
                hits, misses = counts[enabled]
                record(writer, case, enabled, "all", pooled, hits, misses)
                means[case, enabled] = statistics.mean(pooled)
                rates[case, enabled] = 100 * hits / max(1, hits + misses)

    lines = ["# Cache measurements", "",
             f"{REPS} runs of {N} sequential requests per case and mode. Means in ms.",
             "See [CSV](results.csv) for run and pooled medians and nearest-rank p95.", "",
             "| Operation | No cache (ms) | With cache (ms) | Improvement % |",
             "|---|---:|---:|---:|"]
    for case in cases:
        off, on = means[case, False], means[case, True]
        lines.append(f"| {case} | {off:.3f} | {on:.3f} | {100*(1-on/off):.2f} |")
    lines.extend(["", f"Mixed read hit rate was {rates['Mixed', True]:.2f}% with caching. "
                  "Disabled reads bypass lookup. Every tenth mixed request updates price.",
                  "", "Info and search are warm. Cold info clears before each request. "
                  "After update times only the next read. Invalidate measures one direct POST "
                  "from the runner after an info read. Both write modes include two callbacks. "
                  "Negative improvement means slower with caching.", "",
                  "![Mean latency](latency.png)", "", "![Cache costs](cache-costs.png)"])
    (DOCS / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    if "--collect-only" not in sys.argv:
        plot_results()


def plot_results():
    with (DOCS / "results.csv").open() as source:
        means = {(r["operation"], r["enabled"] == "True"): float(r["mean_ms"])
                 for r in csv.DictReader(source) if r["run"] == "all"}
    cases = ["Info", "Search", "Purchase", "Update", "Mixed"]
    chart(cases, [(label, [means[c, mode] for c in cases])
                      for mode, label in enumerate(["Off", "On"])], "latency.png")
    chart(["Hit", "Cold miss", "Post-write miss", "One invalidation"],
          [("On", [means[c, True] for c in ["Info", "Cold info", "After update", "Invalidate"]])],
          "cache-costs.png")


def record(writer, case, enabled, run, values, hits, misses):
    # Cold clears reset the counters. Each enabled cold read is a miss.
    if enabled and case == "Cold info":
        misses = len(values)
    rate = round(100 * hits / (hits + misses), 2) if hits + misses else ""
    writer.writerow([case, enabled, run, len(values), statistics.mean(values),
                     statistics.median(values), sorted(values)[math.ceil(.95 * len(values))-1],
                     hits, misses, rate])


if __name__ == "__main__":
    if '--plot-only' in sys.argv:
        plot_results()
    else:
        main()
