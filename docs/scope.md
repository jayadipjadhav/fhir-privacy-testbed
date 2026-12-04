# Experimental Scope v5 (Final, for experimental runs)

**Evaluating the Performance and Privacy Trade-offs of Architectural Approaches to HL7 FHIR-Based Healthcare Data Interoperability**

Jayadip Jadhav (X00231201), MSc Software Solutions Architecture, TU Dublin

## 1. Changes since v4

- **Experiment 2 variants:** at the supervisor's suggestion, Experiment 2 now covers all six variants. V2, V3, V4 and V5 are run across the full size × complexity grid. V0 and V1 enforce no policy, so they are included as reference lines, reusing the matching Experiment 1 cells (1,000 patients, Observation search, 10 users) rather than re-running identical configurations. Experiment 2 grows from 27 to 36 configurations.
- **Resource efficiency** is promoted from an optional to a secondary perspective.
- **Prior work** is expanded, with DOIs, closeness ratings and what each study did or did not do.
- **Host:** runs are on a MacBook Pro (M4 Pro, 48 GB) instead of a Linux machine, with the platform limitations stated in §4.

**Implementation status (18 Nov 2026):**

- **Running:** V0 and V1 on the pinned stack (HAPI FHIR 8.12.0, PostgreSQL 16.15, Keycloak 26.8.1, FHIR Info Gateway 0.5.0 built from source for arm64), with the §4 benchmark hygiene applied and checked. All three datasets are generated (Synthea v4.0.0, seeded, reproducible byte for byte) and loaded, with counts cross-checked against the database: 100 / 1,000 / 5,000 patients, 20,038 / 220,585 / 1,278,008 Observations, 0.5 / 5.4 / 30 GB. Loading 5,000 patients takes 22 minutes. Keycloak issues tokens with IHE IUA claims for five test users, covering the allow, redact and deny paths. A smoke test (1 user, 30 s, 100 patients) passes for both workloads, and V0 and V1 return identical data (40 requests and 400 Observations compared, no differences).
- **Not yet built:** V2–V5, the rule generator, the labelling script, the correctness oracle and the automated run harness. The k6 script currently sends one clinician's requests for one workload at a time, so the 70/20/10 request mix and the per-request expected outcomes still need to be added. The pilot has not been run.
- **Decided (19 Nov):** how patients map to organisations, needed for R7/R8. Synthea never sets `Patient.managingOrganization`, and its providers are too fragmented to use directly: in the 1,000-patient dataset, 316 providers are each the main provider for a median of only 2 patients. Providers are therefore grouped into five synthetic health systems, and each patient belongs to the system of the provider where most of their care took place. Five is the most that fits the smallest policy size, 10 rules = 5 organisations × 2 purposes. A single preprocessing pass will write these organisations and the sensitivity labels into the data before one reload of all three datasets. Keyword matching flags 7–8% of Observations as candidates for sensitivity labels. Details: testbed `docs/DECISIONS.md` (D-DATA-6, D-DATA-7, D-POL-1, D-POL-2).

## 2. Research question and contribution

**Research question:** *How do alternative privacy-enforcement architectures, and the size and complexity of the policies they enforce, affect the performance, scalability and privacy effectiveness of HL7 FHIR-based healthcare data exchange?*

**Contribution:** a controlled comparison of six enforcement variants in front of (or inside) an HL7 FHIR R4 server, with semantically equivalent policies, under concurrent load, measuring both performance overhead and enforcement effectiveness, including field-level redaction.

**Novelty statement (to be confirmed by a final manual IEEE Xplore and Google Scholar search):** prior work has placed Open Policy Agent in front of FHIR-style data (Szabó and Bilicki, 2021) and compared a standalone OPA server with an in-browser WebAssembly runtime for offline use (Pollack Periodica, 2022). No study identified compares in-server, inline-gateway and external-engine enforcement with equivalent policies in front of a real FHIR R4 server, under controlled concurrent load, while varying policy size and complexity and jointly measuring overhead and enforcement effectiveness.

## 3. Technology stack (frozen)

| Role                       | Choice (pinned version)                                               | Rationale                                                                                                        |
|----------------------------|-----------------------------------------------------------------------|------------------------------------------------------------------------------------------------------------------|
| Healthcare standard        | HL7 FHIR R4                                                           | Most widely used FHIR release and the direction of future healthcare data interoperability                       |
| FHIR server                | HAPI FHIR JPA Server                                                  | Most widely used open-source FHIR implementation; provides in-server interceptors for V5                         |
| Database                   | PostgreSQL, fixed configuration                                       | Standard production backend for HAPI FHIR                                                                        |
| Gateway (V1–V4)            | FHIR Info Gateway (pinned commit)                                     | Existing open-source FHIR access-control proxy with pluggable access checkers and response post-processing       |
| Identity provider          | Keycloak; tokens fetched before each run                              | Supported by FHIR Info Gateway; token issuance is not measured                                                   |
| Policy engine (V3, V4)     | Open Policy Agent sidecar, called via the official OPA Java SDK       | CNCF graduated policy-as-code engine; REST call makes it a genuinely external decision point                     |
| In-server enforcement (V5) | HAPI AuthorizationInterceptor and ConsentInterceptor                  | HAPI's built-in mechanisms for access decisions and filtering of returned resources                              |
| Synthetic data             | Synthea (pinned release, fixed seed, population and years of history) | Reproducible FHIR R4 data                                                                                        |
| Load generation            | k6, seeded request sequence                                           | Scriptable; identical workload across variants                                                                   |
| Measured-path language     | Java (all components in the request path)                             | The FHIR server, gateway, interceptors and OPA SDK are all Java; avoids language effects confounding comparisons |
| Tooling language           | Python (rule generator, labelling script, oracle, analysis)           | Not in the measured path                                                                                         |

## 4. Other frozen factors and benchmark hygiene

| Element            | Fixed value                                                                           | Rationale                                                                                   |
|--------------------|---------------------------------------------------------------------------------------|---------------------------------------------------------------------------------------------|
| Host               | Single machine: MacBook Pro, Apple M4 Pro (10 performance + 4 efficiency cores), 48 GB RAM, macOS. Docker Desktop Linux VM with 24 GB; each container pinned to fixed VM vCPUs (--cpuset-cpus) with fixed CPU and memory limits; on AC power, with other containers stopped | One machine for every run, so all variants share the same platform; pinning prevents components competing for vCPUs. Platform limitations are stated below |
| JVM settings       | -Xms = -Xmx, -XX:+AlwaysPreTouch, GC logging enabled                                  | Removes heap-resizing noise; GC logs explain latency outliers                               |
| Network            | Local Docker network                                                                  | Isolates architectural overhead from network variability                                    |
| FHIR resources     | Patient and Observation                                                               | Identifiable demographics and high-volume clinical data                                     |
| Exchange format    | FHIR JSON                                                                             | Default for FHIR REST APIs                                                                  |
| Request population | Fixed mix: 70% clinician/treatment, 20% researcher/research, 10% unauthorised         | Every run exercises allow, redact and deny paths                                            |
| Test duration      | 120 s warm-up + 60 s measured load; containers restarted between runs (the pilot showed 30 s was too short at 50 users; testbed D-RUN-3) | Validated in the pilot                                                                      |
| Run order          | Randomised within complete blocks: each repetition of every configuration in shuffled order, then the next (testbed D-RUN-1) | Prevents time or thermal drift favouring any variant; an interrupted schedule leaves complete repetitions |

**Platform limitations (stated in the threats-to-validity section):**

- CPU frequency cannot be fixed on Apple Silicon, so frequency and thermal variation stays in the error term. Mitigated by randomised run order, AC power, recorded thermal notes and repetitions.
- CPU pinning is partial: containers are pinned to VM vCPUs, but macOS schedules those onto performance or efficiency cores freely.
- The hypervisor adds overhead and virtualised timers. This is identical for all variants, so only relative comparisons between variants are claimed; absolute latencies are not expected to transfer to bare-metal Linux.

Host and VM state is recorded before every run (`host_check.sh`); full evidence is in the testbed's `docs/VALIDITY.md`.

## 5. Architecture variants

| ID     | Variant                                                                                                       | What the comparison isolates                                                  |
|--------|---------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------|
| V0     | Direct HAPI FHIR access (no enforcement)                                                                      | Baseline                                                                      |
| V1     | FHIR Info Gateway with its permissive checker (validates token, allows everything)                            | V1 − V0: cost of a gateway hop plus token validation                          |
| V2     | Gateway with a custom inline Java access checker                                                              | V2 − V1: cost of enforcing access control in the gateway                      |
| V3     | Gateway as enforcement point; decision by external OPA (same rules in Rego)                                   | V3 − V2: cost of externalising the policy decision (modifiability vs latency) |
| V4     | V3 + redaction obligations returned by OPA and applied in the gateway's post-processing                       | V4 − V3: cost of explicit disclosure restriction                              |
| V5     | No gateway; HAPI interceptors enforce the same rules inside the FHIR server, with equivalent token validation | V5 vs V2: in-server versus gateway placement of the same inline rules         |

V2, V3, V4 and V5 implement identical rule semantics, generated from one source and verified by a shared allow/deny/redact test suite before any experiment runs.

## 6. Policy model

### 6.1 Terminology

- Purpose of use uses HL7 v3-ActReason codes: TREAT for treatment and HRESCH for research (to be verified against the HL7 terminology pages).
- Purpose of use is carried as a claim in the access token, following the IHE IUA profile; roles map onto SMART App Launch v2 scopes.
- Redaction follows the HL7 REDACT obligation (remove information); redacted resources are tagged in meta.security.

### 6.2 Base rule set (used in Experiment 1)

| Rule     | Definition                                                                                                                                |
|----------|-------------------------------------------------------------------------------------------------------------------------------------------|
| R1       | Deny requests without a valid signed token                                                                                                |
| R2       | Deny if the role is not clinician or researcher                                                                                           |
| R3       | Deny if the purpose of use is not TREAT or HRESCH                                                                                         |
| R4       | Deny if the purpose does not match the role (clinician → TREAT; researcher → HRESCH)                                                      |
| R5       | Deny resource types other than Patient and Observation                                                                                    |
| R6       | Deny Observation searches without a patient parameter                                                                                     |
| R7       | Clinician: allow Patient and Observation only for patients of the clinician's own organisation                                            |
| R8       | Clinician: deny access to patients of other organisations                                                                                 |
| R9       | Researcher: allow Patient and Observation, with redaction obligations                                                                     |
| R10      | Redaction obligation (applied in V4): remove Patient.name, identifier, telecom, address and birthDate, and Observation.performer, note, encounter and issued (encounter and issued added 2026-11-24: Synthea Observations carry no performer or note, D-POL-8) |

### 6.3 Policy complexity levels (Experiment 2)

The levels follow the sources of access-decision information described in the FHIR R4 Security page: attributes of the client, then attributes of the resource, then security labels on the data itself (HL7 DS4P).

| Level     | What each rule checks                                                                                                         | Grounding                           |
|-----------|-------------------------------------------------------------------------------------------------------------------------------|-------------------------------------|
| Low       | Token attributes only: role, purpose of use, scope                                                                            | Client attributes (FHIR Security)   |
| Medium    | Low + resource type, patient parameter and the patient's managing organisation                                                | Resource attributes (FHIR Security) |
| High      | Medium + security labels on each returned Observation (restricted labels filtered for researchers) and a patient opt-out list | HL7 DS4P security labels            |

Synthea does not produce security labels, so a labelling script tags sensitive Observation codes (e.g., mental-health screenings) as restricted before loading. The tagged proportion is recorded.

### 6.4 Policy size levels (Experiment 2)

A Python generator expands one rule template (one data-sharing rule per partner organisation and purpose) into 10, 100 or 1,000 rules, and writes the same rules as Rego (V3, V4) and as one JSON rule file, read by both the inline Java checker (V2) and the HAPI interceptors (V5), which turn each JSON rule into a HAPI authorisation rule at start-up (D-POL-5, D-V5-1; corrected 2026-12-02).

**Evaluation-order control:** HAPI's authorisation rules and a simple inline checker stop at the first matching rule, so the generator places the rule that matches each test request after all non-matching rules, making every rule evaluated. OPA may skip non-matching rules through rule indexing; this is a property of the engine and is reported as a finding, using OPA's own evaluation metrics to show how many rules it actually evaluated.

## 7. Experiment 1: enforcement architecture

| Factor           | Values                                                                             | Count     |
|------------------|------------------------------------------------------------------------------------|-----------|
| Variant          | V0, V1, V2, V3, V4, V5                                                             | 6         |
| Dataset size     | 100; 1,000; 5,000 patients (Patient/Observation counts and database size recorded) | 3         |
| Concurrent users | 1; 10; 50                                                                          | 3         |
| Workload type    | Patient read; Observation search by patient                                        | 2         |

Policy fixed at the base rule set (size 10, medium complexity). Concurrency uses three levels rather than the four in v3 of this scope, to make room for Experiment 2.

**Experiment 1: 6 × 3 × 3 × 2 = 108 configurations.**

## 8. Experiment 2: policy size and complexity

| Factor            | Values                                                                        | Count     |
|-------------------|-------------------------------------------------------------------------------|-----------|
| Variant (run)     | V2 (inline gateway), V3 (external OPA), V4 (OPA + redaction), V5 (in-server)  | 4         |
| Policy size       | 10; 100; 1,000 rules                                                          | 3         |
| Policy complexity | Low; medium; high                                                             | 3         |

Frozen: 1,000 patients, Observation search, 10 concurrent users.

**Reference lines (V0, V1):** these variants enforce no policy, so policy size and complexity cannot affect them. Their results at the frozen settings are taken from the matching Experiment 1 cells and plotted as flat reference lines, so all six variants appear in the Experiment 2 results at no extra run cost.

**Consistency check:** the size-10, medium-complexity cells deliberately repeat Experiment 1 settings, so results can be compared between the two experiments.

**Experiment 2: 4 × 3 × 3 = 36 configurations.**

## 9. Totals, repetitions and machine time

|                                                                          | Configurations     | Runs     |
|--------------------------------------------------------------------------|--------------------|----------|
| Experiment 1 (3 repetitions)                                             | 108                | 324      |
| Experiment 2 (3 repetitions)                                             | 36                 | 108      |
| Headline subset: 7 extra repetitions (10 in total) for 16 configurations | —                  | 112      |
| Total                                                                    | 144                | 544      |

The headline subset covers V0–V5 at 1,000 patients, Observation search, 1 and 50 users (12 configurations), plus V2 and V3 at the smallest and largest policy sizes, at high complexity (4 configurations). Ten repetitions are used because, with only 3 per group, an exact Mann–Whitney test cannot reach a p-value below 0.10.

At about 3.5 minutes per run (120 s warm-up, 60 s measured load, about 30 s restart; measured in the pilot), 544 runs need about 32 hours per host. The two hosts run in parallel, each in about four unattended overnight batches.

## 10. Hypotheses

| ID     | Hypothesis                                                                                                                     | Tested by                        |
|--------|--------------------------------------------------------------------------------------------------------------------------------|----------------------------------|
| H1     | Adding the gateway (V1) increases p95 latency relative to direct access (V0)                                                   | Exp. 1: V1 vs V0                 |
| H2     | Inline access control (V2) adds little latency over pass-through (V1)                                                          | Exp. 1: V2 vs V1                 |
| H3     | An external decision point (V3) adds latency over inline rules (V2), and the gap widens with concurrency                       | Exp. 1: V3 vs V2 by concurrency  |
| H4     | Redaction (V4) adds latency over V3 that is larger for Observation search than for Patient read                                | Exp. 1: V4 vs V3 by workload     |
| H5     | In-server enforcement (V5) has lower latency than gateway enforcement of the same rules (V2)                                   | Exp. 1: V5 vs V2                 |
| H6     | V2–V5 reject 100% of unauthorised requests and V4 exposes 0% of redacted elements at every load level                          | Correctness oracle               |
| H7     | Decision time grows with policy size for V2 and V5, but stays nearly flat for V3 and V4                                        | Exp. 2: size × variant           |
| H8     | High complexity increases decision time in all enforcing variants (V2–V5), more than policy size does                          | Exp. 2: complexity × variant     |
| H9     | Enforcement overhead is independent of dataset size, while query latency itself grows with dataset size                        | Exp. 1: overhead vs dataset size |

## 11. Analysis perspectives, metrics and instrumentation

| Perspective                     | Metrics                                                                                                                   | Rationale                                                                                                                                 |
|---------------------------------|---------------------------------------------------------------------------------------------------------------------------|-------------------------------------------------------------------------------------------------------------------------------------------|
| Performance (primary)           | p95 latency per run (unit of analysis); mean and p99 reported descriptively; throughput; error rate                       | Quantifies the cost of each enforcement element (H1–H5, H7–H9)                                                                            |
| Component timing (primary)      | Token validation, policy decision, redaction and upstream FHIR time per request                                           | Policy decisions take milliseconds while FHIR responses take far longer, so end-to-end latency alone may hide the differences under study |
| Privacy effectiveness (primary) | Unauthorised-request rejection rate; authorised-request success rate; sensitive-field exposure rate; decision correctness | Shows that controls actually work, so overhead is compared only between variants that enforce correctly (H6)                              |
| Scalability (secondary)         | Throughput vs concurrency; latency degradation ratio (p95 at 50 users ÷ p95 at 1 user); CPU and memory per container      | Shows whether variants diverge as load and data volume grow                                                                               |
| Resource efficiency (secondary) | CPU-seconds per 1,000 requests; memory footprint (including OPA memory vs policy size)                                    | Proxy for computational cost; not presented as an energy measurement                                                                      |

**Instrumentation:** the gateway (and the HAPI interceptors in V5) time token validation, policy decision, redaction and the upstream FHIR call separately.

**Correctness oracle:** the k6 script tags each request with its expected outcome (allow, deny or redact), so correctness and exposure rates are computed per run.

Cost and availability are excluded, as a single-machine deployment cannot support them. Per-request output is not written during measured runs, because on a single load-generator vCPU it cut throughput by about 22% and doubled p95 (testbed D-K6-7). Instead each run keeps exact percentiles (p1 to p99.9) of every latency and component-timing distribution, per-10-second windows, and per-container CPU and memory samples, so the metrics above can be recomputed without re-running experiments.

## 12. Statistical analysis

- Unit of analysis: one run (e.g., its p95 latency). Pooling individual requests across runs is avoided, because it inflates false positives.
- Full factorial: aligned-rank-transform (ART) ANOVA to detect main effects and interactions, such as variant × concurrency and size × variant.
- Headline comparisons (10-repetition subset): exact Mann–Whitney U with Holm correction, reporting both raw and adjusted p-values.
- Effect sizes: Vargha–Delaney A12 or Cliff's delta, with bootstrap confidence intervals.

## 13. Prior work positioning

| Work | DOI / ID | Closeness | What it did / didn't do |
| --- | --- | --- | --- |
| Szabó & Bilicki 2021, "Access Control of EHR Records in a Heterogeneous Cloud Infrastructure", *Acta Cybernetica* 25:485–516 | [10.14232/actacyb.290283](https://doi.org/10.14232/actacyb.290283) | **High: must cite** | OPA/Rego behind a proxy filtering FHIR Observations: field removal plus hashed IDs; measured delay, CPU, memory. No FHIR server (MongoDB), no concurrent load, no embedded baseline, no correctness or exposure metrics. |
| Mukherjee et al. 2017, "ABAC for Healthcare Resources", ABAC'17 pp. 29–40 | [10.1145/3041048.3041055](https://doi.org/10.1145/3041048.3041055) | High (architecture) | ABAC middle layer between user and FHIR server. No load study visible. |
| Lee et al. 2026, "Assessing the Effectiveness and Scalability of FHIR-Based Granular Data Segmentation…", *Appl Clin Inform* 17:423–433 | [10.1055/a-2863-4129](https://doi.org/10.1055/a-2863-4129) | High (effectiveness) | Redaction accuracy plus throughput on Synthea, but batch processing, not an inline gateway. |
| Pollack Periodica 17(1) 2022, offline telemedicine (authors to confirm) | To confirm | Med | Standalone OPA vs in-browser WebAssembly runtime for offline use; no FHIR server or load study. |
| Rivera Sánchez, Demurjian & Baihan 2019, *Digit Commun Netw* 5:214–225 | [10.1016/j.dcan.2019.10.004](https://doi.org/10.1016/j.dcan.2019.10.004) | Med | RBAC/MAC enforced inside HAPI. |
| Raso et al. 2024, FHIR anonymisation, *IEEE Access* 12:44929–44939 | [10.1109/access.2024.3381034](https://doi.org/10.1109/access.2024.3381034) | Med | FHIR de-identification engine. |
| Ungurean et al. 2026, *Int J Med Inform* 216:106477 | [10.1016/j.ijmedinf.2026.106477](https://doi.org/10.1016/j.ijmedinf.2026.106477) | Med | Privacy-centric FHIR microservice framework, with latency measurements. |
| de Oliveira et al. 2023, AC-ABAC, *Expert Syst Appl* 213:119271 | [10.1016/j.eswa.2022.119271](https://doi.org/10.1016/j.eswa.2022.119271) | Med | ABAC for EMRs (ASCLEPIOS project). |
| Cutler et al. 2024, Cedar, *PACMPL* 8(OOPSLA1):670–697 | [10.1145/3649835](https://doi.org/10.1145/3649835) | Med | Engine-only latency: Cedar vs Rego vs OpenFGA. |
| Cardoso & Nobre 2026, auth patterns for microservices, WGRS 2026 | [10.5753/wgrs.2026.23895](https://doi.org/10.5753/wgrs.2026.23895) | Med | Edge vs centralised vs decentralised authorisation performance. |
| Yelisetty & Sural 2026, ARACDE (external ABAC engines for databases) | [arXiv:2610.18660](https://arxiv.org/abs/2610.18660) | Med | External PDP overhead (non-FHIR). |
| Millstone & Akidau 2026, out-of-band policy enforcement | [arXiv:2608.27646](https://arxiv.org/abs/2608.27646) | Med | Proxy that masks fields, with leak-rate metric (non-FHIR). |
| Nimushakavi 2026, AgentGuard-ZT dataset (Zenodo, created 17 Oct 2026) | [10.5281/zenodo.23290549](https://doi.org/10.5281/zenodo.23290549) | Med–High (method) | Spring Boot vs JWT vs JWT+OPA. Grey literature. Same stack as V3, so addressed explicitly. |
| Turkmen & Crispo 2008; Liu et al. 2008 | To add | Med (policy size) | Policy size effects on XACML engines; not FHIR, not deployment placement. Supports the Experiment 2 design. |
| NIST SP 800-204B (2021) | To add | Grey (design rationale) | Names in-sidecar vs external policy decision as a design choice; no measurements. |
| HAPI ConsentInterceptor docs | [hapifhir.io](https://hapifhir.io/hapi-fhir/docs/security/consent_interceptor.html) | Grey | Says the filtered path "is slower than the normal path"; no numbers. |
| Health Samurai, "Performance at Scale: Baseline" (vendor) | [health-samurai.io](https://www.health-samurai.io/articles/performance-at-scale-baseline) | Grey, method precedent | k6 + HAPI + PostgreSQL + Synthea + Docker Compose (agent-reported p99 read ~225 ms at 300 VUs). |

## 14. Out of scope (Future Work)

Contract-based data sharing and contract topologies, multi-organisation federation, privacy-preserving record linkage, tokenisation and format-preserving encryption, comparison of policy engines (e.g., OPA vs Cedar), non-FHIR formats, AI agents as data consumers, and regulatory compliance mapping. Optional robustness checks (open-model load at fixed arrival rates, artificial network delay on OPA) are listed as stretch work only.

## 15. Deadline protection

\[Checkpoint date to update.\] If V3 is not working end-to-end, the following cuts are applied in order:

1. Drop high complexity from Experiment 2: 4 × 3 × 2 = 24 configurations, total 132.
2. Drop V5: Experiment 1 becomes 90 configurations and Experiment 2 becomes 18, total 108.
3. Drop Experiment 2 entirely: total 90.
4. Drop the 100-patient dataset: total 60, still above the minimum of 50.

The V2 vs V3 comparison is kept in every case, because it is central to the novelty.

## 16. Schedule

\[Dates below are from v4 and need updating to the current plan.\]

| Dates          | Work                                                                                                        |
|----------------|-------------------------------------------------------------------------------------------------------------|
| 21–27 Oct      | HAPI FHIR, PostgreSQL, Synthea data loaded; Keycloak; FHIR Info Gateway running as V1; V0 and V1 k6 scripts |
| 28 Oct – 3 Nov | V2 inline checker; V3 OPA checker; rule generator; correctness oracle; checkpoint on 1 Nov                  |
| 4–15 Nov       | V4 redaction; V5 interceptors; labelling script; Experiment 2 policies; automation harness; pilot runs      |
| 16–29 Nov      | Full experimental runs (overnight batches) and re-runs                                                      |
| 30 Nov – 2 Dec | Analysis, figures and tables                                                                                |
| 3–16 Dec       | Thesis writing and submission (literature and methodology chapters drafted in parallel)                     |

## 17. Items to verify

- HL7 terminology: the REDACT and MASK definitions, and the HRESCH code.
- FHIR Info Gateway: recent maintenance activity, and whether its post-processing hook supports field-level redaction as planned.
- Authors and DOI of the 2022 Pollack Periodica paper (via the TU Dublin library); full references for Turkmen & Crispo 2008, Liu et al. 2008 and NIST SP 800-204B.
- Synthea release, and the time needed to load 5,000 patients into HAPI FHIR (measure first).
- A final manual IEEE Xplore and Google Scholar search to confirm the novelty statement.
