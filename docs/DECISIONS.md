# Decision log

Every pinned version and configuration choice, with its reason. IDs are stable, so you can cite them in the
methodology chapter. **Status**: `final`, `provisional` (to be revisited, with the trigger noted) or `open`.
Source facts were checked on the date shown, against the cited release, code or doc; nothing is from memory.

## 1. Pinned versions (resolved 2026-10-22)

| ID | Component | Pin | Index digest | Reason | Status |
|---|---|---|---|---|---|
| D-VER-1 | HAPI FHIR JPA Server (starter image) | `hapiproject/hapi:v8.12.0-2` (HAPI FHIR 8.12.0; release 2026-10-02) | `sha256:0ff86aac4c7b…a04e` | Latest starter image release. Native arm64 (`sha256:4d59628d…`). Runtime is `gcr.io/distroless/java21-debian13:nonroot` (Java 21, no shell) | final |
| D-VER-2 | PostgreSQL | `postgres:16.15` | `sha256:9e2cf628…0a97` | HAPI's database-support page lists no versions, and the starter's own tests and compose use PG 16 (`postgres:16-alpine`), so we use the latest 16.x patch. 17.11 and 18.6 exist but aren't what HAPI tests against | final |
| D-VER-3 | Keycloak | `quay.io/keycloak/keycloak:26.8.1` (2026-10-13) | `sha256:79c623a2…d244` | Latest release. Not in the measured path | final |
| D-VER-4 | FHIR Info Gateway | Source at release `0.5.0`, commit `54721bcd57b9c9af7f2e1c794db16d48cae306b8` (ohs-foundation/fhir-gateway, formerly google/fhir-gateway) | built image `sha256:4fad3220…96e4`; jar `sha256:cfb1273b…90f6` | Latest release. `main` is 28 commits ahead, but only with dependency bumps, docs, CI and #575 (a null-JWT fix in audit logging, which V1 does not use). Releases are citable | final |
| D-VER-5 | Gateway build JDK | `maven:3.9.16-eclipse-temurin-17` | `sha256:1a352420…8584` | Same JDK major (17) as the upstream Dockerfile build stage | final |
| D-VER-6 | Gateway runtime and Synthea JRE | `eclipse-temurin:21.0.12.1_1-jre` | `sha256:22711876…ea99` | Same Java major as the HAPI runtime (21), so JVM version doesn't confound gateway vs in-server (V2 vs V5) comparisons. Upstream runs on 17-jdk. Verified: the gateway starts and serves on Temurin 21.0.12.1 | final |
| D-VER-7 | Synthea | `v4.0.0` `synthea-with-dependencies.jar` | file `sha256:ed43c20a…6ecc1`, which matches GitHub's published asset digest | Latest release (2026-03-05). Needs JDK ≥ 17 | final |
| D-VER-8 | k6 | `grafana/k6:2.3.0` | `sha256:9c2dee7f…eb34` | v2 is the current major; v1.x is in support mode with fixes only. None of the v2.0.0 breaking changes touch `k6/http`, `SharedArray`, `open()`, `--out json` or the executors we use | final |
| D-VER-9 | Utility image | `alpine:3.22` | `sha256:d406446b…a654` | VM checks only | final |

Full digests are in `compose/.env`.

## 2. Host and benchmark hygiene

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-HYG-1 | Pin each container to fixed VM vCPUs and set an equal CPU quota: system and Keycloak `0`, k6 `1-2`, Postgres `3-5`, HAPI `6-9`, gateway `10-11`, OPA `12-13` (reserved) | Stops components competing for the same vCPU. Checked inside the VM: `nproc`=4, `cpuset.cpus.effective`=6-9, `cpu.max`=400000/100000 | final |
| D-HYG-2 | Fixed memory limits with swap disabled (`memswap_limit = mem_limit`): HAPI 6 GB, Postgres 4 GB, gateway 2 GB, Keycloak 1.5 GB, k6 1 GB | Prevents swapping noise. Checked: `memory.swap.max`=0 | final |
| D-HYG-3 | JVMs use `-Xms = -Xmx` (HAPI 4 GB, gateway 1 GB), `-XX:+AlwaysPreTouch`, explicit `-XX:+UseG1GC` and `-Xlog:gc*,safepoint` to `results/gc/<svc>-gc-<timestamp>.log`. Flags go in through `JAVA_TOOL_OPTIONS`, because neither entrypoint reads `JAVA_OPTS` | Removes heap-resizing noise. GC logs explain latency outliers (scope.md §4) | final |
| D-HYG-4 | No Docker healthchecks on measured containers. `scripts/stack.sh` polls readiness from the host instead | HAPI's built-in healthcheck forks `java -cp /app HealthCheck`, which would inherit `JAVA_TOOL_OPTIONS` (4 GB pre-touched heap) on every interval inside HAPI's cpuset | final |
| D-HYG-5 | Measured services start fresh for every `stack.sh up`. Keycloak stays up across runs | scope.md §4 (restart between runs). Keycloak is not in the measured path | final |
| D-HYG-6 | k6 runs as a container on the Compose network, not on the host | Avoids Docker Desktop's host port-forwarding path in the measurement | final |
| D-HYG-7 | Database files live in named volumes inside the VM, not bind mounts | virtiofs bind mounts on macOS are much slower and noisier | final |
| D-HYG-8 | `scripts/host_check.sh` records host and VM state (power, thermal notes, VM size, other containers) before each load or run | Evidence for the validity-threats section | final |

## 3. PostgreSQL (`compose/postgres/postgresql.conf`)

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-PG-1 | The complete config file replaces the image default. `shared_buffers` 1 GB, `effective_cache_size` 3 GB, `work_mem` 16 MB, `maintenance_work_mem` 256 MB | Sized for the 4 GB / 3 vCPU container. Checked with `SHOW` (Step 2) | final |
| D-PG-2 | `max_wal_size` 4 GB, `checkpoint_completion_target` 0.9, `synchronous_commit` on | Fewer forced checkpoints during bulk loads, with durability unchanged | final |
| D-PG-3 | `jit` off, `random_page_cost` 1.1, parallel workers capped at 3 (1 per gather) | Avoids JIT compile spikes on short OLTP queries; reflects the SSD; matches the cpuset | final |
| D-PG-4 | `huge_pages` off, `shm_size` **1 GB** | Huge pages aren't available in the VM. 256 MB was too small: on p5000, parallel `VACUUM` failed with `could not resize shared memory segment … to 268472576 bytes: No space left on device`, because the DSM segment is sized by `maintenance_work_mem`. 1 GB fixed it | final |

## 4. HAPI FHIR (`compose/hapi/application.yaml`; diff against `application.upstream.yaml`)

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-HAPI-1 | Use the full vendored upstream `application.yaml` from tag `image/v8.12.0-2`, loaded with `--spring.config.location` (documented in the starter README). Every change is marked `FHIRBENCH` | The whole configuration is visible and diffable | final |
| D-HAPI-2 | PostgreSQL datasource with dialect `ca.uhn.fhir.jpa.model.dialect.HapiFhirPostgresDialect` | As recommended in the starter's yaml comment and README | final |
| D-HAPI-3 | `reuse_cached_search_results_millis: 0`, so search results are never reused (upstream default: 60000 ms) | The k6 workload repeats queries for the same patients, and cached reuse would measure the cache rather than the database. It must be server-side because the gateway does not forward `Cache-Control` (D-GW-5). The starter passes the value straight to `JpaStorageSettings.setReuseCachedSearchResultsForMillis`. Verified 2026-10-22: two identical `Observation?patient=` searches returned different `Bundle.id` values (no reuse). Note: HAPI logs "cache search results for null milliseconds"; `null` disables reuse per `JpaStorageSettings` | final |
| D-HAPI-4 | Turned off: tester web UI (it is enabled whenever any `hapi.fhir.tester*` key exists, so the block is commented out), OpenAPI/Swagger, and the Spring AI MCP endpoint (on by default in 8.12) | Not part of the system under test, and they reduce background work | final |
| D-HAPI-5 | Kept at upstream defaults: Hibernate Search off (no local index, so HAPI has no state outside Postgres), validation off, narratives off, subscriptions, MDM, CR and bulk export off, Hikari pool 10, page size 20 | We avoid tuning that would bias any one variant. The pool size is to be reviewed in the pilot at 50 VUs | provisional (pilot) |

## 5. FHIR Info Gateway

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-GW-1 | Build from source at D-VER-4 for arm64 (`compose/gateway/Dockerfile`, BuildKit git `ADD` of the exact commit). Upstream build steps without the node/npm install, spotless/license checks or tests | The published image `us-docker.pkg.dev/fhir-proxy-build/stable/fhir-gateway` is linux/amd64 only and would run emulated on Apple Silicon | final |
| D-GW-2 | V1 sets `ACCESS_CHECKER=permissive` **and** `RUN_MODE=DEV` | Upstream enables `PermissiveAccessChecker` only when both are set (`FhirProxyServer.chooseAccessCheckerFactory`). In DEV mode the token's `iss` is not compared to `TOKEN_ISSUER`, but the RS256 signature and expiry are still verified (`TokenVerifier`). V2+ will run in PROD; see the Phase 2 risk in the status notes | final |
| D-GW-3 | `TOKEN_ISSUER=http://keycloak:8080/realms/fhirbench`. The gateway reads `public_key` from that realm endpoint once, at lazy initialisation (on the first request) | Per the upstream README and `TokenVerifier` | final |
| D-GW-4 | Audit logging off (`AUDIT_EVENT_ACTIONS_CONFIG` empty), `ALLOWED_QUERIES_FILE` empty | Audit would write AuditEvent resources into HAPI (changing the database and adding upstream calls) | final |
| D-GW-5 | Upstream behaviour kept and recorded as part of what V1 − V0 measures: (a) a new `HttpClients.createDefault()` per proxied request, with no connection reuse (upstream `// TODO reuse`); (b) a char-by-char rewrite of the HAPI base URL in every response body; (c) a request-header whitelist, under which `Accept` and `Cache-Control` are **not** forwarded | We are evaluating the existing open-source gateway as shipped | final |
| D-GW-7 | The gateway FHIR base is `http://gateway:8080/fhir` | In 0.5.0 `FhirProxyServer` is `@WebServlet("/fhir/*")`. The README examples use the root path, which is outdated and returns a Spring 404 | final |
| D-GW-6 | Gateway log level is WARN (`-Dlogging.level.com.google.fhir.gateway=WARN`). Upstream logs several INFO lines per request | Synchronous console logging adds latency unrelated to the architecture. Verified: 20 requests produced 0 per-request lines; only one-time lazy-initialisation lines appear on the first request | final |

## 6. Identity provider and tokens

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-KC-1 | `start-dev --import-realm` with Keycloak's embedded dev database. The realm is generated by `scripts/gen_realm.py` | Not in the measured path, and re-imported identically on every container recreation | final |
| D-KC-2 | Tokens are fetched before each run (`scripts/fetch_tokens.py`) and read by k6 from `data/tokens/tokens.json` | Login and token-issuance time are never measured (scope.md §3) | final |
| D-KC-3 | One public client `fhirbench-k6` with the password grant. Test-only password `fhirbench-test` | RFC 9700 says the password grant "MUST NOT be used"; it is acceptable here only because these are synthetic test users and login is outside the measured path | final |
| D-KC-4 | `accessTokenLifespan` 3600 s. The script refuses tokens valid for less than 15 min | No token expires inside a run (30 s warm-up + 60 s measured) | final |
| D-KC-5 | Claims follow **IHE IUA rev 2.5** (Trial Implementation, 2026-06-18), nested under `extensions.ihe_iua`: `subject_role` and `purpose_of_use` are arrays of FHIR Coding, and `subject_organization_id` is a URI string. Purpose of use uses `http://terminology.hl7.org/CodeSystem/v3-ActReason` (TREAT, HRESCH and HMARKT confirmed in THO v7.4.0). Roles use a local code system `urn:fhirbench:role`. Realm roles also appear in `realm_access.roles` | scope.md §6.1 grounding. Keycloak `oidc-usermodel-attribute-mapper` with `jsonType` JSON and dotted claim names produces the nested structure (checked in Step 6) | final |
| D-KC-6 | No custom claim is named `organization`, and `organizationsEnabled` is false | Keycloak's built-in Organizations scope writes an `organization` claim and would collide | final |
| D-KC-7 | `KC_HOSTNAME=http://keycloak:8080` | Fixes `iss` whether a token is requested from the host (localhost:18180) or from inside the network. Checked: tokens fetched via localhost carry `iss=http://keycloak:8080/realms/fhirbench` | final |
| D-KC-8 | Test users: `clinician1` (TREAT), `researcher1` (HRESCH), `clinician-hresch` (R4 mismatch), `clinician-hmarkt` (R3 invalid purpose), `receptionist1` (R2 unknown role) | Covers the allow, redact and deny paths of the request mix | final |
| D-KC-9 | `subject_organization_id` values are placeholders (`urn:fhirbench:org:provisional-*`). They will be replaced by one clinician and one researcher per organisation from D-DATA-6 (5 + 5 users), alongside the deny-path users from D-KC-8 | The org model is now decided (D-DATA-6). The realm stays small because the number of organisations is fixed at 5 | **provisional**: realm update pending |

## 7. Synthetic data

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-DATA-1 | Synthea `-s 42 -cs 42 -r 20260101`, default geography (Massachusetts) | A fixed seed, clinician seed and reference date are needed for reproducibility. Without `-r`, Synthea uses today's date | provisional (geography: see D-DATA-6) |
| D-DATA-2 | `exporter.years_of_history = 5` (default 10) | Bounds the load size. p100 has 51,782 resources and 20,038 Observations (about 200 per patient). Confirmed by the measured loads: p5000 takes 21.6 min (well under the 3 h gate) | final |
| D-DATA-3 | `-p N -o false` | `-o false` makes the Patient count exactly N, deceased patients included. Checked: 100 patient bundles | final |
| D-DATA-4 | One external named volume per dataset (`fhirbench_pg_p100/_p1000/_p5000`), selected by `DATASET`; `pg_dump` backup after each load | Switch datasets without reloading. `docker compose down -v` can't delete external volumes | final |
| D-DATA-5 | `generate.thread_pool_size = 1` | With the default multi-threading, two runs with identical seeds were **not** byte-identical: 1 of 100 patient bundles differed in `AllergyIntolerance.reaction.severity`. Two single-threaded runs gave identical output (set sha256 `f1a78baf…`). Cost: 15 s vs 9 s for p100 | final |
| D-DATA-6 | **Patient–organisation model (R7/R8).** Five synthetic organisations ("health systems" A–E), added as `Organization` resources. Each Synthea provider organisation is assigned to one system by a deterministic hash of its id. A patient's organisation is the system of their dominant provider: the `Encounter.serviceProvider` with the most encounters, ties broken by lowest provider id. The preprocessing script (D-DATA-7) writes it into `Patient.managingOrganization` and records the patients per system | Synthea v4 never sets `Patient.managingOrganization`; the only organisation link is `Encounter.serviceProvider`. FHIR R4 defines `managingOrganization` as 0..1 "custodian of the patient record", and US Core does not require it. Real providers are too fragmented to use directly: 316 (p1000) and 497 (p5000) providers are dominant for some patient, with a median of 2 and 5 patients each. §6.4 builds policies as one rule per partner organisation and purpose, and the smallest size is 10 rules, so at most 5 organisations × 2 purposes (TREAT, HRESCH) can all have rules. Grouping providers into systems mirrors health systems that own several hospitals (`Organization.partOf`) and keeps each patient linked to where most of their care happened. The dominant provider's median share of encounters is 0.60 in every dataset, and no patient has zero encounters. Fallback if needed: hash patient ids directly into 5 organisations | final (2026-11-19): analysis in `results/analysis/p{100,1000,5000}-orgs.json` |
| D-DATA-7 | **One preprocessing pass before loading** writes the organisations (D-DATA-6), the sensitivity labels (D-DATA-8) and the opt-out `Consent` resources (D-DATA-9), All three datasets are then reloaded once, with new backups and count checks. Implemented by `scripts/prepare_dataset.py` (input must match the recorded generation checksum; originals are never modified; output in `data/prepared/<ds>/`, manifest in `results/prepare/<ds>-prepare.json`). The policy data (D-POL-1, D-POL-3) is exported **after loading** by `scripts/export_policy_data.py`, which checks every patient's organisation, the opt-out set and the restricted-Observation count against the preprocessing output. The health systems are `Organization`s with identifier system `urn:ietf:rfc:3986` and value `urn:fhirbench:org:system-a`…`-e`; the same string is the token claim `subject_organization_id`, so enforcers compare it directly | Labels must exist in the loaded data, so a reload is needed anyway. Doing it in one pass means V0–V5 all run on the same data. HAPI assigns Patient ids at load time, so lookup data keyed by those ids can only be built after loading; reading it back from the server also verifies the load. Two runs on p100 gave byte-identical output | final (2026-11-19); labelling rules in D-DATA-8 |
| D-DATA-8 | **Sensitivity labels (high complexity).** An Observation is restricted if its LOINC code is in one of these groups. It gets two `meta.security` codings: the sensitivity code (system `http://terminology.hl7.org/CodeSystem/v3-ActCode`) and confidentiality `R` (`http://terminology.hl7.org/CodeSystem/v3-Confidentiality`). **MH** (mental health): PHQ-2 55758-7, PHQ-9 44261-6, PHQ-9 teen 89204-2, GAD-7 70274-6. **SUD** (substance use disorder): DAST-10 82667-7, AUDIT-C 75626-2, drugs-of-abuse panel 65750-2, opioid use disorder criteria 99999-0. **HIV**: 20447-9, 55277-8, 7917-8. **SEX**: sexual orientation 76690-7. **SDV**: abuse status 28245-9. **Not labelled:** tobacco smoking status 72166-2 and pregnancy status 82810-3. Labelled share: **p100 4.66% (934), p1000 4.18% (9,229), p5000 3.96% (50,671)** | These are the categories commonly given extra legal protection (e.g. US 42 CFR Part 2 for substance-use records, state HIV and mental-health laws). Codes checked 2026-11-19 against the THO JSON downloads: v3-ActCode 11.0.0 has MH, SUD, HIV, SEX and SDV all `active` and under `_InformationSensitivityPolicy` (the InformationSensitivityPolicy value set 3.0.0 is defined as is-a that concept); v3-Confidentiality 5.0.0 has `R` "restricted" `active`. SUD is used instead of the older ETH, and MH instead of PSY, as the closer match for screening scores. Candidates come from a keyword search over every Observation display (`scripts/analyse_orgs.py`); all three datasets produce the same 15 candidate codes. Tobacco status is routine social history recorded at most visits and is not a specially protected category; it would also double the labelled share by itself (2.8% of p1000). Pregnancy status is excluded as a routine status check (decided 2026-11-19). Note: HL7's SEX code covers "sexuality and reproductive health", so a reviewer may ask why pregnancy is excluded while sexual orientation is labelled | final (2026-11-19) |
| D-DATA-9 | **Research opt-out (high complexity).** 5% of patients opt out of research use: patients are sorted by a seeded hash of their id and the first round(0.05 × N) are chosen (5 / 50 / 250). Each gets one FHIR `Consent` resource denying research use (purpose `HRESCH`). Treatment access is unaffected. The selection doesn't depend on organisation or labels, and the exact count is recorded | Real opt-out schemes (e.g. England's National Data Opt-out) cover research but not individual care. `Consent` is the FHIR resource for recording it, and writing it into the data keeps data and policy consistent, as with D-DATA-6. 5% is an experimental choice, not an estimate of real opt-out rates; any real-world figure must be checked before it is cited. Because opt-out denials are generated on purpose (D-K6-5), the 5% sets only the size of the lookup set, not the denial rate | final (2026-11-19) |

## 8. Loading

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-LOAD-1 | `scripts/load_dataset.py` (Python stdlib only). Hospital, then practitioner BATCH bundles sequentially, then patient TRANSACTION bundles with 4 parallel workers. Every entry status is checked. No retries. Loads `data/prepared/<ds>/fhir` by default (D-DATA-7). Refuses to load into a non-empty database or the wrong volume | Load order per the Synthea wiki. Retrying a transaction could duplicate resources | provisional (workers tuned at the Step 5 gate) |
| D-LOAD-2 | Benchmark HAPI config is used for loading too (no `mass_ingestion_mode`) | One configuration only. The p5000 load took 21.6 min, so no ingestion shortcuts are needed | final |
| D-LOAD-3 | After load: counts via FHIR `_summary=count`, cross-checked against SQL `hfj_resource`; `VACUUM ANALYZE`; `pg_database_size` | Dataset descriptors for the thesis, and planner statistics fixed before benchmarking | final |

## 9. Workload (k6)

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-K6-1 | V0 and V1 receive byte-identical client requests: same headers, including `Authorization` (HAPI ignores it), and explicit `Accept: application/fhir+json` | The only difference between variants is the architecture. The gateway doesn't forward `Accept`; HAPI's default encoding is JSON | final |
| D-K6-3 | Observation search is `Observation?patient={id}&_count=20` (first page only) | 20 = the HAPI default page size. The page size is fixed so the response size is identical across variants | final |
| D-K6-4 | The patient sequence comes from a seeded PRNG (mulberry32, seed 42) over the exported Patient ids | Identical request sequences across variants and runs. k6's `Math.random` can't be seeded | final |
| D-K6-2 | No `Accept-Encoding` header, so responses are uncompressed in both variants | k6 does not request gzip by default (`DisableCompression: true`). We keep that and record it | final |
| D-K6-5 | **The token follows the patient.** The seeded patient sequence (D-K6-4) still covers the whole dataset. An allowed clinician request uses the clinician of that patient's organisation; an R8 denial uses a clinician of a different organisation, chosen by the seeded PRNG. All 70% clinician/treatment requests are allowed; R8 denials come out of the 10% unauthorised share, together with R2, R3 and R4. **Opt-out (amended 2026-11-19):** ordinary researcher requests skip opted-out patients (D-DATA-9), taking the next patient in the seeded sequence instead. Opt-out requests are a further sub-category of the 10% that targets opted-out patients on purpose. The request stream is identical in every Experiment 2 cell; only the expected outcome changes (allowed at low and medium complexity, denied at high) | Each request still targets a random patient from the whole dataset, so dataset size is a real factor (H9) and a few hot patients can't skew results through caching. V0 and V1 still receive identical requests. Keeping R8 and opt-out denials out of the allowed shares stops denials, which skip the HAPI call and are therefore cheap, from hiding in the allowed path and lowering the measured cost of enforcement. Identical traffic in every cell means complexity is the only thing that varies between cells | provisional: exact split of the 10% to be fixed with the oracle |

## 10. Measured datasets (2026-10-22)

| Dataset | Generate | Load (total) | Patient phase | Patients | Observations | All resources | DB size | Backup |
|---|---|---|---|---|---|---|---|---|
| p100 | 15 s | 22.2 s | 19.6 s | 100 | 20,038 | 51,782 | 492 MB | — |
| p1000 | 87 s | 205.0 s (3.4 min) | 196.7 s | 1,000 | 220,585 | 575,970 | 5.4 GB | 257 MB |
| p5000 | 418 s | 1,297.2 s (21.6 min) | 1,289.5 s | 5,000 | 1,278,008 | 3,275,046 | 30 GB | 1.4 GB |

- **Count checks:** for every dataset, generated counts equal FHIR `_summary=count` and SQL `hfj_resource` counts.
- **Load settings:** 4 workers, benchmark HAPI configuration.
- **p5000 timings were recovered from the load log.** The load completed with 0 failed bundles, but the post-load
  `VACUUM ANALYZE` failed (D-PG-4). Post-load steps were re-run with `load_dataset.py --post-only`, and the phase
  timings were taken from the log. The per-bundle CSV for p5000 was not written.
- **Observations per patient** are heavily skewed. Medians: 74 (p100), 80 (p1000), 85 (p5000). Means: 200, 221, 256.
  Maxima: 5,116, 7,809, 9,315. Per-patient volume is broadly stable across dataset sizes, but the long tail matters
  for Observation-search latency (relevant to H9 and to the paging of `_count=20`).

## 11. Policy

| ID | Decision | Reason | Status |
|---|---|---|---|
| D-POL-1 | **The patient→organisation map is policy data**, produced by the preprocessing pass (D-DATA-7) and loaded at startup by every enforcing variant: a JSON file for V2, an OPA data document for V3/V4, an in-memory map in the V5 interceptor. No variant looks up the patient's organisation from HAPI at request time | Looking it up from HAPI would cost the gateway variants an extra upstream call that V5 avoids, which would bias V5 vs V2. HAPI's AuthorizationInterceptor already works from lists of patient ids. Limitation to state: medium complexity reads the organisation from a preloaded index, not from the resource at request time. The map has 100 / 1,000 / 5,000 entries, so OPA memory is reported against dataset size | final (2026-11-19) |
| D-POL-2 | **Policy size counts data-sharing rules**, one per (organisation, purpose): size 10 = 5 organisations × 2 purposes. At sizes 100 and 1,000, the other 90 and 990 rules are padding rules naming organisations that never send a request. They are placed before the 10 real rules (scope.md §6.4 evaluation-order control) | Follows from D-DATA-6. A request matches one of the last 10 rules, so every padding rule is evaluated first, the same way in every variant | provisional: rule semantics per purpose to be fixed in the rule generator |
| D-POL-3 | **The opt-out set is policy data** (patient ids from D-DATA-9), loaded at startup by V2–V5 in the same way as D-POL-1. It is enforced at **high complexity only**: a researcher (HRESCH) request for an opted-out patient gets **403** for both Patient read and Observation search, the same response as R8. The `Consent` resources are never queried at request time | Same reasoning as D-POL-1: querying `Consent` from HAPI per request would add an upstream call to the gateway variants but not V5. A single denial response (403) for every deny path keeps the oracle simple; an empty search Bundle would also be defensible but would add a second denial shape. Set size is 5 / 50 / 250, so OPA memory can be reported against it together with the organisation map | final (2026-11-19) |
