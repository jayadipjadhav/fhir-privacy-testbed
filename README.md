# FHIR privacy-enforcement testbed

The experimental testbed for the MSc thesis *"Evaluating the Performance and Privacy Trade-offs of Architectural
Approaches to HL7 FHIR-Based Healthcare Data Interoperability"* (J. Jadhav, TU Dublin, MSc Software Solutions
Architecture).

The testbed compares where a privacy policy is enforced in front of, or inside, an HL7 FHIR R4 server. All
variants run the same workload on the same pinned stack.

## Architecture

```
                    tokens fetched BEFORE each run (never measured)
   ┌──────────┐  ─────────────────────────────────────────────►  ┌────────────┐
   │ Keycloak │  RS256 JWT, IHE IUA claims:                       │  k6 (load) │
   │  26.8.1  │  subject_role, purpose_of_use, organisation       │   2.3.0    │
   └────┬─────┘                                                   └──┬──────┬──┘
        │ realm public key (read once at gateway start)              │      │
        │                                                     V1     │      │ V0
        ▼                                                            ▼      │
   ┌─────────────────────────────┐   HTTP (Docker network)  ┌─────────────┐ │
   │ FHIR Info Gateway 0.5.0     │ ───────────────────────► │ HAPI FHIR   │◄┘
   │ (permissive checker = V1)   │                          │ JPA 8.12.0  │
   └─────────────────────────────┘                          │ FHIR R4     │
                                                            └──────┬──────┘
                                                                   ▼
                                                     ┌──────────────────────────┐
                                                     │ PostgreSQL 16.15         │
                                                     │ one volume per dataset:  │
                                                     │ p100 / p1000 / p5000     │
                                                     └──────────────────────────┘
```

| Variant | Request path | Isolates | Status |
|---|---|---|---|
| V0 | k6 → HAPI | Baseline | **running** |
| V1 | k6 → Info Gateway (permissive: validates the token, allows everything) → HAPI | Cost of the gateway hop plus token validation | **running** |
| V2 | Gateway with an inline Java access checker | Cost of in-gateway access control | planned |
| V3 | Gateway as PEP, with OPA as an external PDP | Cost of externalising the decision | planned |
| V4 | V3 plus redaction obligations applied in the gateway | Cost of field-level redaction | planned |
| V5 | HAPI interceptors enforce the same rules in-server | In-server vs gateway placement | planned |

## Reproducibility

- **Every image is pinned by tag and digest**, in [`compose/.env`](compose/.env). The gateway is built from a pinned
  commit, because the published image is amd64-only.
- **Every version and configuration choice has a recorded reason** in [`docs/DECISIONS.md`](docs/DECISIONS.md).
  The HAPI configuration is a vendored copy of upstream, diffable against
  [`application.upstream.yaml`](compose/hapi/application.upstream.yaml).
- **Synthetic data is deterministic.** Synthea v4.0.0 runs with a fixed seed, clinician seed and reference date,
  single-threaded. Two generations give byte-identical output, and the checksum is recorded per dataset.
- **Benchmark hygiene:**
  - Each container is pinned to its own vCPUs, with fixed memory limits and no swap.
  - JVMs run with `-Xms = -Xmx`, `AlwaysPreTouch` and GC logging.
  - Measured containers are restarted between runs and have no healthchecks.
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

## Layout

```
compose/   compose.yaml, pinned .env, host profiles (hosts/), variant env files, HAPI/Postgres/Keycloak/Synthea config,
           reference dataset checksums, gateway Dockerfile
cloud/     bootstrap for a bare-metal Linux cloud host
scripts/   stack control, data generation/loading, tokens, smoke test, analysis
k6/        load scripts (seeded request sequence)
data/      generated data, tokens, backups (gitignored)
results/   one folder per host (results/<host>/): host-state records, load timings, preprocessing, smoke results;
           results/analysis/ holds host-independent dataset analyses
docs/      DECISIONS.md, VALIDITY.md, HOSTS.md, DEMO.md
```
