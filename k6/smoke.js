// Phase 1 smoke test: one workload against one variant, 1 VU for 30 s.
//   k6 run -e VARIANT=v1 -e TARGET_BASE=http://gateway:8080/fhir -e DATASET=p100 \
//          -e WORKLOAD=patient-read|obs-search -e SEED=42 -e OUT_DIR=/results/smoke/<ts> smoke.js
// V0 and V1 receive byte-identical requests (D-K6-1): same headers, same seeded patient sequence.
import http from "k6/http";
import { check } from "k6";
import { SharedArray } from "k6/data";
import { mulberry32 } from "./lib/prng.js";

const VARIANT = __ENV.VARIANT;
const BASE = __ENV.TARGET_BASE;
const WORKLOAD = __ENV.WORKLOAD;
const DATASET = __ENV.DATASET || "p100";
const SEED = parseInt(__ENV.SEED || "42", 10);
const USER = __ENV.TOKEN_USER || "clinician-a";
const OBS_COUNT = 20; // = HAPI default page size

const ids = new SharedArray("ids", () => JSON.parse(open(`/data/ids/${DATASET}.json`)).patient_ids);
const token = new SharedArray("tok", () => [JSON.parse(open("/data/tokens/tokens.json")).users[USER].access_token])[0];

export const options = {
  scenarios: {
    smoke: { executor: "constant-vus", vus: 1, duration: "30s", gracefulStop: "5s" },
  },
  thresholds: {
    http_req_failed: ["rate==0"],
    checks: ["rate==1"],
  },
  tags: { variant: VARIANT, workload: WORKLOAD, dataset: DATASET },
  summaryTrendStats: ["avg", "min", "med", "p(90)", "p(95)", "p(99)", "max"],
};

const params = {
  headers: { Authorization: `Bearer ${token}`, Accept: "application/fhir+json" },
};
const rnd = mulberry32(SEED);

export default function () {
  const pid = ids[Math.floor(rnd() * ids.length)];
  if (WORKLOAD === "patient-read") {
    const r = http.get(`${BASE}/Patient/${pid}`, Object.assign({ tags: { name: "Patient/{id}" } }, params));
    check(r, {
      "status 200": (x) => x.status === 200,
      "is requested Patient": (x) => x.status === 200 && x.json("resourceType") === "Patient" && x.json("id") === pid,
    });
  } else if (WORKLOAD === "obs-search") {
    const r = http.get(`${BASE}/Observation?patient=${pid}&_count=${OBS_COUNT}`,
      Object.assign({ tags: { name: "Observation?patient={id}" } }, params));
    check(r, {
      "status 200": (x) => x.status === 200,
      "Bundle of this patient's Observations": (x) => {
        if (x.status !== 200 || x.json("resourceType") !== "Bundle") return false;
        const entries = x.json("entry") || [];
        return entries.length > 0 && entries.every((e) =>
          e.resource.resourceType === "Observation" && e.resource.subject.reference.endsWith(`Patient/${pid}`));
      },
    });
  } else {
    throw new Error(`unknown WORKLOAD ${WORKLOAD}`);
  }
}

export function handleSummary(data) {
  const m = data.metrics;
  const brief = {
    variant: VARIANT, workload: WORKLOAD, dataset: DATASET, seed: SEED, user: USER, base: BASE,
    requests: m.http_reqs.values.count, rps: +m.http_reqs.values.rate.toFixed(1),
    failed_rate: m.http_req_failed.values.rate, checks_rate: m.checks.values.rate,
    latency_ms: Object.fromEntries(Object.entries(m.http_req_duration.values).map(([k, v]) => [k, +v.toFixed(2)])),
    thresholds_ok: Object.values(m).every((x) => !x.thresholds || Object.values(x.thresholds).every((t) => t.ok)),
  };
  const stem = `${__ENV.OUT_DIR}/${VARIANT}-${WORKLOAD}`;
  return {
    stdout: `${VARIANT} ${WORKLOAD}: ${brief.requests} req, p95=${brief.latency_ms["p(95)"]} ms, ` +
      `failed=${brief.failed_rate}, checks=${brief.checks_rate}, thresholds_ok=${brief.thresholds_ok}\n`,
    [`${stem}-summary.json`]: JSON.stringify(brief, null, 2),
    [`${stem}-k6-full.json`]: JSON.stringify(data, null, 2),
  };
}
