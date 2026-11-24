#!/usr/bin/env python3
"""CPU and memory per container over a run's measured window (scope.md §11 resource efficiency; D-RUN-2).

    python3 -I scripts/run_resources.py <run folder>

Reads samples.tsv.gz (1 Hz cgroup v2 counters written by run_load.sh's sampler: epoch ms, container id, cumulative
CPU usage µs, cumulative CPU-throttled µs, memory.current bytes), containers.txt (id -> name) and the k6 summary
(measured window in the same VM clock, and the request count). Writes resources.json with, per container:
cpu_s (CPU-seconds in the window; cumulative counters interpolated linearly at both window edges), cores (cpu_s /
window), cpu_s_per_1k_requests, throttled_s, mem_mib_mean and mem_mib_max (samples inside the window).
For k6, `k6_utilisation` = cores / its CPU limit: near 1.0 means the load generator, not the system, is the limit.
Stdlib only.
"""
import gzip
import json
import pathlib
import sys


def interp(points, t):
    """Linear interpolation of a cumulative counter at time t; None if t is outside the sampled range."""
    for (t0, v0), (t1, v1) in zip(points, points[1:]):
        if t0 <= t <= t1:
            return v0 if t1 == t0 else v0 + (v1 - v0) * (t - t0) / (t1 - t0)
    return None


def main():
    run = pathlib.Path(sys.argv[1])
    summaries = list(run.glob("*-summary.json"))
    if len(summaries) != 1:
        sys.exit(f"{run}: expected one k6 summary, found {len(summaries)}")
    summ = json.loads(summaries[0].read_text())
    meta = json.loads((run / "run.json").read_text())
    t_start, t_end = summ.get("measured_start_ms"), summ.get("measured_end_ms")
    if t_start is None:
        sys.exit(f"{run}: summary has no measured window (k6 script older than D-K6-7)")
    names = dict(line.split() for line in (run / "containers.txt").read_text().splitlines() if line.strip())
    series = {}
    with gzip.open(run / "samples.tsv.gz", "rt") as f:
        for line in f:
            parts = line.split()
            if len(parts) != 5 or parts[1] not in names or not parts[2].isdigit():
                continue
            t, cid, usage, thr, mem = int(parts[0]), parts[1], int(parts[2]), int(parts[3]), parts[4]
            series.setdefault(names[cid], []).append((t, usage, thr, int(mem) if mem.isdigit() else None))

    window_s = (t_end - t_start) / 1000
    requests = summ["measured"]["requests"]
    out = {"window_s": window_s, "measured_start_ms": t_start, "measured_end_ms": t_end, "requests": requests,
           "sample_interval": "1 s", "containers": {}}
    for name, pts in sorted(series.items()):
        pts.sort()
        cpu = [(t, u) for t, u, _, _ in pts]
        thr = [(t, x) for t, _, x, _ in pts]
        u0, u1, h0, h1 = interp(cpu, t_start), interp(cpu, t_end), interp(thr, t_start), interp(thr, t_end)
        mem = [m for t, _, _, m in pts if t_start <= t <= t_end and m is not None]
        row = {"samples_in_window": sum(1 for t, *_ in pts if t_start <= t <= t_end)}
        if u0 is not None and u1 is not None:
            cpu_s = (u1 - u0) / 1e6
            row.update(cpu_s=round(cpu_s, 3), cores=round(cpu_s / window_s, 3),
                       cpu_s_per_1k_requests=round(cpu_s / (requests / 1000), 4) if requests else None,
                       throttled_s=round((h1 - h0) / 1e6, 3))
        else:
            row["cpu_s"] = None   # container not sampled across the whole window
        if mem:
            row.update(mem_mib_mean=round(sum(mem) / len(mem) / 2**20, 1), mem_mib_max=round(max(mem) / 2**20, 1))
        out["containers"][name] = row
    k6 = out["containers"].get("fhirbench-k6-run", {})
    out["k6_utilisation"] = round(k6["cores"] / meta["cpus_k6"], 3) if k6.get("cores") is not None else None
    (run / "resources.json").write_text(json.dumps(out, indent=2) + "\n")
    cores = {n.replace("fhirbench-", "").replace("-1", "").replace("-run", ""): r.get("cores")
             for n, r in out["containers"].items() if r.get("cores")}
    print(f"cores in window: {cores}; k6 utilisation {out['k6_utilisation']}")


if __name__ == "__main__":
    main()
