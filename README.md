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

Requirements: Docker Desktop (VM set to 24 GB or more), Python 3, `jq`.

```bash
scripts/stack.sh volumes                 # one external volume per dataset
scripts/generate_synthea.sh p100         # place data/tools/synthea-with-dependencies-v4.0.0.jar first
scripts/stack.sh up v0 p100
python3 scripts/load_dataset.py p100     # timed load: results/load/
scripts/run_smoke.sh p100                # V0 and V1 smoke tests plus data-equivalence check
```

## Layout

```
compose/   compose.yaml, pinned .env, variant env files, HAPI/Postgres/Keycloak/Synthea config, gateway Dockerfile
scripts/   stack control, data generation/loading, tokens, smoke test, analysis
k6/        load scripts (seeded request sequence)
data/      generated data, tokens, backups (gitignored)
results/   load timings, smoke results, host-state records
docs/      DECISIONS.md, VALIDITY.md, DEMO.md
```
