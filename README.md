# FHIR privacy-enforcement testbed

The experimental testbed for the MSc thesis *"Evaluating Privacy Enforcement Architectures for HL7 FHIR: Performance,
Scalability and Correctness Under Load"* (Jayadip Jadhav, MSc in Software Solutions Architecture, TU Dublin, December
2026).

The testbed compares six ways to enforce a privacy policy in front of, or inside, an HL7 FHIR R4 server. All variants
run the same workload on the same pinned stack, and every response is checked against its expected outcome. All
patient data is synthetic (Synthea).

## Architecture

```
  ┌───────────┐   V0, V5: straight to the server                ┌─────────────────┐      ┌──────────────────┐
  │ k6 2.3.0  │ ──────────────────────────────────────────────► │ HAPI FHIR       │ ◄──► │ PostgreSQL 16.15 │
  │ (load)    │                                                 │ 8.12.0 (R4)     │      │ one volume per   │
  └─────┬─────┘   V1–V4: through the gateway                    │ V5: rules here  │      │ dataset          │
        │         ┌──────────────────────────┐   if allowed     └─────────────────┘      └──────────────────┘
        └───────► │ FHIR Info Gateway 0.5.0  │ ────────────────────────▲
                  │ V2: rules here           │
                  └────────────▲─────────────┘
                               │ V3, V4: one decision call per request
                  ┌────────────▼─────────────┐
                  │ OPA 1.22.4 (Rego rules)  │
                  └──────────────────────────┘

  Keycloak 26.8.1 issues the tokens before each run; it is never measured.
```

| Variant | Policy enforced in | Decision made in | What it isolates |
|---|---|---|---|
| V0 | nowhere | nowhere | Baseline |
| V1 | Gateway (token check only) | nowhere | V1 − V0: the gateway hop and token validation |
| V2 | Gateway | Gateway, inline Java | V2 − V1: the access decision |
| V3 | Gateway | External OPA | V3 − V2: moving the decision out |
| V4 | Gateway, with redaction | External OPA | V4 − V3: redaction |
| V5 | HAPI server | HAPI interceptors | V5 vs V2: in the server vs in the gateway |

## Results

The full campaign is 544 runs on each of two hosts (a MacBook Pro and a Mac mini), 1,088 in total. Each host is
analysed on its own, and runs are never pooled across hosts.

| Path | Contents |
|---|---|
| [`results/macbook/analysis/hypotheses.md`](results/macbook/analysis/hypotheses.md), [`results/mini/analysis/hypotheses.md`](results/mini/analysis/hypotheses.md) | Verdict and evidence for each hypothesis, H1–H9 |
| `results/<host>/analysis/` | Summary tables (`cells.tsv`, `runs.tsv`), statistics and figures |
| `results/<host>/campaigns/full/` | Raw results of every run |
| [`results/compare/mini-vs-macbook/crosshost.md`](results/compare/mini-vs-macbook/crosshost.md) | Comparison of the two hosts |
| [`results/macbook/analysis/noflush.md`](results/macbook/analysis/noflush.md) | Side experiment: HAPI without its per-value flush (80 runs) |

The side experiment reported in the thesis is the MacBook one. `results/mini/analysis/noflush.md` is an earlier trial on
a machine that was busy with other work, so its numbers are noisy; see D-HAPI-7 in
[`docs/DECISIONS.md`](docs/DECISIONS.md).

## Reproducibility

- **Every image is pinned by tag and digest**, in [`compose/.env`](compose/.env). The gateway is built from a pinned
  commit, because the published image is amd64-only.
- **Every version and configuration choice has a recorded reason** in [`docs/DECISIONS.md`](docs/DECISIONS.md).
  The HAPI configuration is a vendored copy of upstream, diffable against
  [`application.upstream.yaml`](compose/hapi/application.upstream.yaml).
- **Synthetic data is deterministic.** Synthea v4.0.0 runs with a fixed seed, clinician seed, reference date and end
  date, single-threaded. Checksums are recorded per dataset and checked on every host.
- **One source for every policy.** A Python reference ([`scripts/policy_ref.py`](scripts/policy_ref.py)) is the master
  copy. The policies for V2–V5, the tests and the expected outcome of each request all derive from it.
- **Benchmark hygiene:**
  - Each container is pinned to its own vCPUs, with fixed memory limits and no swap.
  - JVMs run with `-Xms = -Xmx`, `AlwaysPreTouch` and GC logging.
  - Measured containers are restarted between runs and have no healthchecks.
  - Runs are in randomised complete blocks, with a 120 s warm-up and 60 s measured.
  - Host state is recorded before each run.
- Threats from the platform (macOS / Docker Desktop) are listed in [`docs/VALIDITY.md`](docs/VALIDITY.md).

## Quick start

Requirements: Docker (Docker Desktop on macOS, Docker Engine on Linux), Python 3.9+, `jq`, `git`, `curl`.
The testbed runs on several machines, each with its own host profile; see [`docs/HOSTS.md`](docs/HOSTS.md).

```bash
echo macbook > .host                     # this machine's profile: compose/hosts/<name>.env (once per machine)
scripts/setup_host.sh                    # Synthea jar, volumes, pinned images, gateway build; readiness report
scripts/build_dataset.sh p100            # generate -> prepare -> load -> verify -> back up (also p1000, p5000)
scripts/run_smoke.sh p100                # V0 and V1 smoke tests plus data-equivalence check
```

Then one measured run, or the whole campaign (about 32 hours per host, run offline):

```bash
scripts/run_load.sh v3 p1000 obs-search 10 10-medium   # variant, dataset, workload, users, policy
python3 -I scripts/harness.py plan full                # the 544-run plan (once)
python3 -I scripts/harness.py run full                 # resumable
scripts/analysis/analyse.sh macbook                    # statistics, verdicts and figures
python3 -I scripts/analysis/crosshost.py mini macbook  # compare two hosts
```

The passwords in this repository are local test defaults. The services listen on 127.0.0.1 only, so don't expose them.

## Layout

```
compose/   container definitions, pinned .env, host profiles (hosts/), variant settings (variants/), generated
           policies (policies/), gateway and HAPI extensions, Postgres/Keycloak/Synthea config
cloud/     bootstrap for a bare-metal Linux cloud host (prepared, not yet run)
scripts/   stack control, dataset preparation, policy and workload generation, run harness
scripts/analysis/   statistics, hypothesis verdicts and figures
k6/        load test and correctness oracle
tests/     offline and live policy checks, tests of the statistics code
data/      generated data, tokens, backups (gitignored)
results/   one folder per host (results/<host>/), plus compare/ and host-independent dataset analyses (analysis/)
docs/      DECISIONS.md, VALIDITY.md, HOSTS.md, DEMO.md, scope.md
```

## Licence

Apache License 2.0; see [`LICENSE`](LICENSE). Parts of `compose/` are patches to, or copies from, two Apache 2.0
projects: [FHIR Information Gateway](https://github.com/ohs-foundation/fhir-gateway) (`compose/gateway/patches/`) and
[HAPI FHIR JPA Server Starter](https://github.com/hapifhir/hapi-fhir-jpaserver-starter)
(`compose/hapi/application.upstream.yaml`, `application.yaml`).
