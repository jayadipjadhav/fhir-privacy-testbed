# Hosts: running the testbed on several machines

The full experiment (all 544 runs) runs on **two hosts, the MacBook Pro and the Mac mini**. A **bare-metal Linux
cloud server** can be added later with the same code (D-HOST-1). GitHub is the hub: every host runs the same tagged
commit, writes its results to its own folder `results/<host>/`, and pushes them back.

Hosts differ in hardware and in their CPU and memory settings, so **comparisons between hosts are about patterns**
(variant ranking, overhead ratios, which hypotheses hold), never raw milliseconds. Each host's own results are a
complete experiment.

## What is the same everywhere, and what differs

| Same on every host (checked) | Differs per host (recorded) |
|---|---|
| Code: one git commit, recorded in every run | CPU pinning, CPU quotas, memory limits, JVM heaps, Postgres sizing: `compose/hosts/<host>.env` |
| Images, pinned by digest; gateway built from the same commit (jar checksum shown by `setup_host.sh`) | Hardware, OS, Docker platform: recorded by `host_check.sh` before every load and run |
| Datasets: generated and prepared data must match `compose/synthea/reference-checksums.json`, or the scripts stop | Load times and database sizes (measured on each host) |
| Workload, request sequence, policies, run order seed | |
| Docker Engine version (`compose/.env`; `host_check.sh` warns on a mismatch) | |

## Host profiles

| Profile | Machine | Docker | Containers get |
|---|---|---|---|
| `macbook` | MacBook Pro, M4 Pro 10P+4E, 48 GB | Docker Desktop VM, 14 vCPUs, 24 GB | HAPI 4 vCPU/6 GB, Postgres 3/4 GB, gateway 2/2 GB, k6 2, OPA 2 |
| `mini` | Mac mini, M4 4P+6E, 24 GB | Docker Desktop VM, 10 vCPUs, 16 GB | HAPI 3/5 GB, Postgres 2/3 GB, gateway 2/1.5 GB, k6 1, OPA 1 (provisional until its pilot) |
| `cloud-template` | bare-metal Linux, to copy | native Docker Engine | same amounts as `macbook`, on isolated physical cores |

## Every host: common steps

```bash
git clone <repo> && cd fhir-privacy-testbed
echo <profile> > .host                      # macbook | mini | your cloud profile; untracked, once per machine
scripts/setup_host.sh                        # online: Synthea jar, volumes, images, gateway build; then a readiness report
scripts/build_dataset.sh p100                # repeat for p1000 and p5000 (~35 min total); each must end "OK"
scripts/setup_host.sh --check                # offline preflight before every batch: exit 0 = ready
```
Each dataset build verifies the generated data against the reference checksum (proof the host reproduces the same
data), loads it, checks every patient's organisation and opt-out in the server, and backs it up.

## MacBook Pro (`macbook`)

The original host; its October setup is the `macbook` profile, unchanged.
- **Docker Desktop: turn off automatic updates** (Settings > Software updates). It updated itself from 4.95.0 to
  4.99.0 between October and November. `compose/.env` now expects
  4.100.0 / Engine 29.9.3 (D-HOST-6): update the MacBook to 4.100.0, then turn updates off.
- Before a batch: on mains power, other containers stopped, other apps closed. `host_check.sh` warns about each.
  To stop every non-testbed container:
  `docker ps --format '{{.Names}}' | grep -v '^fhirbench-' | xargs -r docker stop`

**Regenerating after the end-date pin (2026-11-22, D-DATA-1).** The MacBook's October datasets were generated before
the end date was pinned and are superseded. On the MacBook, after updating Docker Desktop to 4.100.0:
```bash
git pull && scripts/stack.sh down
rm -rf data/synthea data/prepared data/backups        # old October data; all of it regenerates
for d in p100 p1000 p5000; do docker volume rm fhirbench_pg_$d; done
scripts/setup_host.sh                                 # recreates the volumes; expect READY
for d in p100 p1000 p5000; do scripts/build_dataset.sh $d || break; done
```
Every build must print `OK: <ds> matches the reference checksum` and end with a backup line.

## Mac mini (`mini`)

1. **Docker Desktop 4.100.0** (D-HOST-6; older versions are linked from Docker's release notes). Settings:
   - Resources: CPUs **10**, Memory **16 GB**, Swap minimum, Virtual disk limit **≥ 80 GB**.
   - Software updates: **automatic updates off**.
2. **macOS:** System Settings > Energy: prevent automatic sleep, wake for network access off. Spotlight > Search
   privacy: add the repo folder. Time Machine: exclude the repo folder (or turn it off during batches).
3. **GitHub access:** its own personal key, as on the MacBook: `ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_personal`,
   add the `github-personal` block to `~/.ssh/config`, add the public key to the personal GitHub account, clone with
   `git@github-personal:jayadipjadhav/fhir-privacy-testbed.git`, then in the clone:
   `git config user.name "Jayadip Jadhav"; git config user.email "jayadip.jadhav@gmail.com"`.
4. **Disk (the tight part):** the three loaded databases take ~36 GB inside Docker, plus ~5 GB of images, ~1.7 GB of
   backups and the run results. With 46 GB free this does not fit comfortably. **Free space to at least 70 GB first**
   (or keep `data/backups` on an external drive). Build with pruning, so intermediate copies are deleted once verified:
   ```bash
   PRUNE=1 scripts/build_dataset.sh p5000      # biggest first, while the disk is emptiest
   PRUNE=1 scripts/build_dataset.sh p1000
   PRUNE=1 scripts/build_dataset.sh p100
   ```
5. Pilot on the mini before its batches: k6 has a single vCPU here, so check it does not saturate at 50 users.

## Cloud: bare-metal Linux (later)

**Choosing a machine.** It must be **bare metal** (dedicated hardware, `systemd-detect-virt` prints `none`). A normal
cloud VM shares physical CPUs with other customers, which adds noise worse than the Macs'. Prefer **arm64** (same
architecture as both Macs). Needs ≥ 16 physical cores, ≥ 32 GB RAM, local NVMe SSD ≥ 150 GB, Ubuntu 24.04.
Candidates to price when the time comes (check current prices and availability then): AWS Graviton `.metal` instances,
dedicated ARM servers from cheaper providers such as Hetzner.

**What bare metal adds:** fixed frequency policy (`performance` governor), SMT off, containers pinned to physical
cores, optionally isolated from the kernel scheduler. That removes threats T1–T3 (docs/VALIDITY.md), which the Macs
cannot.

**Steps**
1. Provision the server with Ubuntu 24.04; note its core count (`nproc`, `lscpu`).
2. From your Mac: `scp cloud/bootstrap-ubuntu.sh <server>:` then
   `ssh <server> 'sudo ISOLATE_CPUS=2-15 bash bootstrap-ubuntu.sh ubuntu'`. It installs the pinned Docker Engine (and
   stops if that version is unavailable), sets the tuning, and prints a **deploy key**.
3. GitHub: repo Settings > Deploy keys > Add, paste the key, tick **Allow write access**. Re-run the bootstrap: it
   clones the repo. Reboot if `ISOLATE_CPUS` was set.
4. On the server, in the clone:
   ```bash
   cp compose/hosts/cloud-template.env compose/hosts/cloud-<provider>.env
   # edit: HOST_PROFILE_ID=cloud-<provider>, HOST_EXPECT_CPUS=<nproc>, and the core ids if not 2-15
   git config user.name "Jayadip Jadhav"; git config user.email "jayadip.jadhav@gmail.com"
   git add compose/hosts/cloud-<provider>.env && git commit -m "Add cloud host profile" && git push
   echo cloud-<provider> > .host
   scripts/setup_host.sh && scripts/host_check.sh tuning   # expect no governor/SMT warnings
   ```
5. Build the datasets (common steps), run the batches, push the results.
6. **Tear down:** delete the deploy key from the repo settings, then destroy the server. Billing runs until destroyed.

## Results and git workflow

- Code for measured runs comes from one git **tag** (e.g. `runs-v1`). The run harness will refuse to run with
  uncommitted changes or off the tag, and records the commit in every run.
- Results: `results/<host>/` (env, load, prepare, smoke, later runs). Hosts never write to the same folder, so pushes
  from different machines don't conflict. Pull before pushing.
- Raw per-request data is too large for git (GitHub rejects files over 100 MB). It will be compressed and published
  separately (Zenodo, with a DOI); summaries stay in git.

## Validity evidence per host

Fill in when each host is set up (raw evidence in `results/<host>/env/`).

| Check | macbook | mini | cloud |
|---|---|---|---|
| Datasets match reference checksums | old October data, superseded (D-DATA-1); regenerate | reference recorded here 2026-11-22 (pinned end date) | |
| Docker version as expected | 4.99.0 / 29.9.3 (auto-updated; to update to 4.100.0) | 4.100.0 / 29.9.3, kernel 7.0.14 (2026-11-22) | |
| CPU pinning enforced (`cpuset.cpus.effective`) | yes (Oct, VALIDITY.md) | | |
| Swap off in containers (`memory.swap.max`=0) | yes (Oct) | | |
| Frequency governor fixed | not possible (T1) | not possible (T1) | |
| Pinning to physical cores | no, vCPUs only (T2) | no, vCPUs only; 6 of 10 cores are E-cores (T2, worse) | |
