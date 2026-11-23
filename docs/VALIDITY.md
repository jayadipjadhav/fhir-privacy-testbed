# Threats to validity from the execution platform

Platform: MacBook Pro 16" (Mac16,7), Apple M4 Pro with 10 performance and 4 efficiency cores, 48 GB RAM,
macOS 27.0.1. Docker Desktop 4.95.0 (Engine 29.8.2) runs a linuxkit VM (kernel 7.0.14, cgroup v2) on Apple's
Virtualization.framework. Every check below was run on 2026-10-22; raw evidence is in
`results/macbook/env/*.json`.

| # | Threat | Evidence | Mitigation | Residual |
|---|---|---|---|---|
| T1 | **CPU frequency can't be fixed.** macOS has no user-facing governor or turbo control, and Apple Silicon DVFS is managed by firmware. The Linux guest can't see frequency either | `/sys/devices/system/cpu/cpu0/cpufreq` is absent in the VM | Randomised run order (scope.md §4), AC power checked before each run, thermal notes recorded by `host_check.sh`, repetitions | Frequency and thermal variation stays in the error term. This is a laptop, so sustained runs can throttle |
| T2 | **CPU pinning is only partial.** `--cpuset-cpus` pins containers to VM vCPUs, not to physical cores. macOS schedules the vCPU threads onto P- or E-cores freely, and Apple Silicon has no thread-affinity API | The guest sees 14 identical vCPUs (`CPU part 0x000`), so P- and E-cores can't be told apart. The cpuset itself is enforced (`cpuset.cpus.effective`) | Pinning still stops containers sharing vCPUs inside the VM | Two pinned components may share or migrate between physical cores, or land on E-cores |
| T3 | Hypervisor overhead and virtualised timers | Platform property | Identical for all variants | Absolute latencies don't transfer to bare-metal Linux. Only relative comparisons are claimed |
| T4 | Host background noise: other apps, Spotlight, Time Machine, and other containers in the same VM | The baseline check found 9 non-testbed containers running | Those containers are stopped before loads and runs; `host_check.sh` warns if any are running | Residual macOS background activity |
| T5 | VM memory left at default (7.75 GiB) would force undersized heaps | `docker info` | VM raised to 24 GB before loads and runs | none once applied |
| T6 | **Conflict with scope.md §4**, which freezes the host as "Linux, single machine" | — | Resolved 2026-11-12: runs stay on this MacBook. **Updated 2026-11-20:** the full experiment runs on this MacBook and on a Mac mini; a bare-metal Linux server may be added (D-HOST-1). Per-host evidence: `docs/HOSTS.md` and `results/<host>/env/` | T1–T3 apply to both Macs; T2 is stronger on the mini (6 of its 10 cores are efficiency cores). Bare-metal Linux would remove T1–T3 |
| T7 | Synthea's multi-threaded generation isn't byte-reproducible | 1 of 100 bundles differed between identical-seed runs | Single-threaded generation (D-DATA-5); set checksum recorded per dataset | none |
| T8 | Synthea output depended on the day it was generated (simulation ran to wall-clock time) | Mac mini 2026-11-22 could not reproduce the MacBook's 2026-10-22 checksums | Fixed end date `-e 20260101` (D-DATA-1); all datasets regenerated; reference checksums re-recorded and checked on a second host (D-HOST-5) | none: both Macs reproduce the checksums (2026-11-23) |
