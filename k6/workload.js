// Measured workload with the correctness oracle (scope.md §4, §11; D-K6-5, D-K6-6).
//   k6 run --no-usage-report \
//     -e VARIANT=v2 -e TARGET_BASE=http://gateway:8080/fhir -e DATASET=p1000 -e WORKLOAD=obs-search \
//     -e COMPLEXITY=medium -e VUS=10 [-e WARMUP=120s -e DURATION=60s -e SEED=42] -e OUT_DIR=/results/... workload.js
//
// Walks data/workload/<dataset>/seed<seed>.json (scripts/gen_workload.py) in order across all VUs: the measured phase
// sends entries 0, 1, 2, ... and the warm-up phase entries from the middle of the list, so every run's measured
// requests are the same prefix of one fixed stream, whatever the warm-up throughput (D-K6-1). Each request is
// checked against what policy_ref says this variant must return at this complexity:
//   deny  -> 403;  allow -> 200;  + filter-restricted -> no restricted Observation in the Bundle;
//   + redact (V4) -> no R10 field left in any returned resource.
// Bodies are read only when an obligation must be checked (responseType "none" otherwise), to spare k6's CPU.
// Server-Timing components (D-GW-9, D-V5-1) are recorded as trends. Warm-up samples carry phase=warmup.
// No per-request output (D-K6-7): k6's raw JSON output costs its single vCPU enough to cut throughput by ~22% and
// double p95. Instead every sample carries win=<10 s window of its phase>, and the summary keeps dense percentiles of
// every trend, overall and per window, computed by k6 from all samples (exact, not estimated).
import http from "k6/http";
import { sleep } from "k6";
import exec from "k6/execution";
import { SharedArray } from "k6/data";
import { Counter, Trend } from "k6/metrics";

const VARIANT = need("VARIANT");
const BASE = need("TARGET_BASE");
const DATASET = need("DATASET");
const WORKLOAD = need("WORKLOAD");
const COMPLEXITY = __ENV.COMPLEXITY || "medium"; // the running policy's complexity (V0/V1: no effect)
const VUS = parseInt(__ENV.VUS || "1", 10);
const WARMUP = __ENV.WARMUP || "120s"; // D-RUN-3
const DURATION = __ENV.DURATION || "60s";
const SEED = parseInt(__ENV.SEED || "42", 10);
const OBS_COUNT = 20; // D-K6-3
const WIN_S = 10; // D-K6-7: window length for the per-window summary
const TREND_STATS = ["count", "avg", "min", "p(1)", "p(5)", "p(10)", "p(25)", "med", "p(75)", "p(90)", "p(95)",
  "p(97.5)", "p(99)", "p(99.5)", "p(99.9)", "max"];

function need(name) {
  const v = __ENV[name];
  if (!v) throw new Error(`${name} must be set`);
  return v;
}

// The request list and its oracle tables, parsed once and shared by all VUs.
const wl = new SharedArray("workload", () => {
  const d = JSON.parse(open(`/data/workload/${DATASET}/seed${SEED}.json`));
  if (d.format !== "fhirbench-workload/1" || d.dataset !== DATASET) throw new Error("unexpected workload file");
  const w = d.workloads[WORKLOAD];
  const cx = d.complexities.indexOf(COMPLEXITY);
  if (!w || cx < 0) throw new Error(`unknown WORKLOAD ${WORKLOAD} or COMPLEXITY ${COMPLEXITY}`);
  if (!d.observable[VARIANT]) throw new Error(`unknown VARIANT ${VARIANT}`);
  const col = w.columns[cx];
  // per entry: [category, user index, patient, reference mask at this complexity]
  return [{ meta: { users: d.users, observable: d.observable[VARIANT], redact: d.redact_fields,
    label: d.restricted_label, resource: w.resource, length: d.length, mix: d.mix } }]
    .concat(d.requests.map((r) => [r[0], r[1], r[2], r[col]]));
});
const META = wl[0].meta;
const N = META.length;
const tokens = new SharedArray("tokens", () => {
  const t = JSON.parse(open("/data/tokens/tokens.json")).users;
  return META.users.map((u) => `Bearer ${t[u].access_token}`);
});

export const options = {
  scenarios: {
    warmup: { executor: "constant-vus", vus: VUS, duration: WARMUP, gracefulStop: "2s",
      tags: { phase: "warmup" } },
    measured: { executor: "constant-vus", vus: VUS, duration: DURATION, startTime: WARMUP, gracefulStop: "5s",
      tags: { phase: "measured" } },
  },
  // Thresholds on {phase:measured} also create the measured-phase sub-metrics read by handleSummary.
  thresholds: {
    "oracle_decision_errors{phase:measured}": ["count==0"],
    "oracle_exposed_resources{phase:measured}": ["count==0"],
    "http_req_duration{phase:measured}": ["max>=0"],
    "http_req_duration{phase:measured,expect:allow}": ["max>=0"],
    "http_req_duration{phase:measured,expect:deny}": ["max>=0"],
    "oracle_false_allow{phase:measured}": ["count>=0"],
    "oracle_false_deny{phase:measured}": ["count>=0"],
    "oracle_other_status{phase:measured}": ["count>=0"],
    "oracle_policy_deny{phase:measured}": ["count>=0"],
    "oracle_policy_deny_rejected{phase:measured}": ["count>=0"],
    "oracle_inspected_resources{phase:measured}": ["count>=0"],
    "oracle_exposed_elements{phase:measured}": ["count>=0"],
    "st_tok{phase:measured}": ["max>=0"],
    "st_dec{phase:measured}": ["max>=0"],
    "st_up{phase:measured}": ["max>=0"],
    "st_post{phase:measured}": ["max>=0"],
    "st_chk{phase:measured}": ["max>=0"],
    "st_chk_passes{phase:measured}": ["max>=0"],
  },
  tags: { variant: VARIANT, workload: WORKLOAD, dataset: DATASET, complexity: COMPLEXITY },
  summaryTrendStats: TREND_STATS,
};

const m = {
  errors: new Counter("oracle_decision_errors"), // status other than the expected one
  falseAllow: new Counter("oracle_false_allow"), // expected 403, got 200 (exposure of a whole response)
  falseDeny: new Counter("oracle_false_deny"), // expected 200, got 403
  otherStatus: new Counter("oracle_other_status"), // neither 200 nor 403 (401, 5xx, timeouts)
  policyDeny: new Counter("oracle_policy_deny"), // the reference denies (whatever this variant enforces)
  policyDenyRejected: new Counter("oracle_policy_deny_rejected"), // ... and the variant answered 403 (H6)
  inspected: new Counter("oracle_inspected_resources"), // resources checked for an obligation
  exposedRes: new Counter("oracle_exposed_resources"), // ... still restricted / still carrying an R10 field
  exposedEl: new Counter("oracle_exposed_elements"), // R10 fields left + restricted resources left
};
const st = {};
for (const k of ["tok", "dec", "up", "post", "chk"]) st[k] = new Trend(`st_${k}`, true);
const chkPasses = new Trend("st_chk_passes");

function seconds(d) {
  const m = /^(\d+(?:\.\d+)?)(ms|s|m)$/.exec(d);
  if (!m) throw new Error(`duration ${d}: use ms, s or m`);
  return parseFloat(m[1]) * { ms: 0.001, s: 1, m: 60 }[m[2]];
}
// Window sub-metrics exist only for keys named in thresholds; +1 window catches requests ending in gracefulStop.
const WINDOWS = { warmup: Math.ceil(seconds(WARMUP) / WIN_S) + 1, measured: Math.ceil(seconds(DURATION) / WIN_S) + 1 };
for (const [ph, n] of Object.entries(WINDOWS)) {
  for (let i = 0; i < n; i++) options.thresholds[`http_req_duration{phase:${ph},win:${i}}`] = ["max>=0"];
}

export function setup() {
  return { t0_ms: Date.now() }; // the warm-up starts right after setup: anchors the CPU/memory samples (harness)
}

// Keeps k6 alive 2 s after the measured phase at no CPU cost, so the 1 Hz sampler sees every counter after the
// window ends (run_resources.py interpolates at both edges).
export function teardown() {
  sleep(2);
}

function path(pid) {
  return META.resource === "Patient" ? `Patient/${pid}` : `Observation?patient=${pid}&_count=${OBS_COUNT}`;
}

export default function () {
  const phase = exec.scenario.name === "measured" ? 0 : Math.floor(N / 2);
  const e = wl[1 + ((phase + exec.scenario.iterationInTest) % N)];
  exec.vu.tags.win = String(Math.floor((Date.now() - exec.scenario.startTime) / (WIN_S * 1000)));
  const ref = e[3];
  const want = META.observable[ref]; // bit mask: 0 deny, 1 allow, 2 redact, 4 filter-restricted
  const inspect = (want & 6) !== 0;
  const expect = want === 0 ? "deny" : "allow";
  const r = http.get(`${BASE}/${path(e[2])}`, {
    headers: { Authorization: tokens[e[1]], Accept: "application/fhir+json" },
    responseType: inspect ? "text" : "none",
    tags: { name: META.resource === "Patient" ? "Patient/{id}" : "Observation?patient={id}", cat: e[0], expect },
  });

  // Request counts come from the latency trends' counts (no per-request counter: spares k6's CPU, D-K6-7).
  const okStatus = want === 0 ? 403 : 200;
  if (r.status !== okStatus) {
    m.errors.add(1, { cat: e[0] });
    if (r.status === 200) m.falseAllow.add(1);
    else if (r.status === 403) m.falseDeny.add(1);
    else m.otherStatus.add(1, { status: String(r.status) });
  }
  if (ref === 0) {
    m.policyDeny.add(1);
    if (r.status === 403) m.policyDenyRejected.add(1);
  }
  if (inspect && r.status === 200) checkObligations(r.body, want);
  timing(r.headers["Server-Timing"]);
}

function checkObligations(body, want) {
  const doc = JSON.parse(body);
  const resources = doc.resourceType === "Bundle" ? (doc.entry || []).map((x) => x.resource) : [doc];
  for (const res of resources) {
    let exposed = 0;
    if (want & 4) {
      const sec = (res.meta && res.meta.security) || [];
      if (sec.some((c) => c.system === META.label.system && c.code === META.label.code)) exposed++;
    }
    if (want & 2) {
      for (const f of META.redact[res.resourceType] || []) if (f in res) exposed++;
    }
    m.inspected.add(1);
    if (exposed) {
      m.exposedRes.add(1);
      m.exposedEl.add(exposed);
    }
  }
}

// "tok;dur=0.593, dec;dur=0.195, chk;dur=0.068;desc=\"1\"" (gateway: tok, dec, up, post; V5: tok, dec, chk, post)
function timing(h) {
  if (!h) return;
  for (const part of h.split(",")) {
    const fields = part.trim().split(";");
    const t = st[fields[0]];
    if (!t) continue;
    for (const f of fields.slice(1)) {
      if (f.startsWith("dur=")) t.add(parseFloat(f.slice(4)));
      else if (fields[0] === "chk" && f.startsWith("desc=")) chkPasses.add(parseInt(f.slice(5).replace(/"/g, ""), 10));
    }
  }
}

export function handleSummary(data) {
  const mm = data.metrics;
  const sub = (name) => (mm[`${name}{phase:measured}`] || { values: {} }).values;
  const count = (name) => sub(name).count || 0;
  const trend = (key) => {
    const v = (mm[key] || { values: null }).values;
    return v && v.count ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, +x.toFixed(3)])) : null;
  };
  const durS = seconds(DURATION);
  const windows = [];
  for (const [ph, n] of Object.entries(WINDOWS)) {
    for (let i = 0; i < n; i++) {
      const v = trend(`http_req_duration{phase:${ph},win:${i}}`);
      if (v) windows.push({ phase: ph, win: i, start_s: i * WIN_S, requests: v.count, rps: +(v.count / WIN_S).toFixed(1),
        p50: v.med, p95: v["p(95)"], p99: v["p(99)"], max: v.max });
    }
  }
  const t0 = data.setup_data ? data.setup_data.t0_ms : null;
  const tcount = (key) => ((mm[key] || { values: {} }).values.count || 0);
  const reqs = tcount("http_req_duration{phase:measured}");
  const policyDeny = count("oracle_policy_deny");
  const inspected = count("oracle_inspected_resources");
  const brief = {
    variant: VARIANT, workload: WORKLOAD, dataset: DATASET, complexity: COMPLEXITY, vus: VUS, seed: SEED,
    warmup: WARMUP, duration: DURATION, base: BASE,
    t0_ms: t0, measured_start_ms: t0 === null ? null : t0 + seconds(WARMUP) * 1000,
    measured_end_ms: t0 === null ? null : t0 + (seconds(WARMUP) + durS) * 1000,
    measured: {
      requests: reqs, rps: +(reqs / durS).toFixed(1),
      latency_ms: trend("http_req_duration{phase:measured}"),
      latency_allowed_ms: trend("http_req_duration{phase:measured,expect:allow}"),
      latency_denied_ms: trend("http_req_duration{phase:measured,expect:deny}"),
      server_timing_ms: Object.fromEntries(["tok", "dec", "up", "post", "chk"]
        .map((k) => [k, trend(`st_${k}{phase:measured}`)]).filter(([, v]) => v)),
      chk_passes: trend("st_chk_passes{phase:measured}"),
    },
    oracle: {
      expected_allow: tcount("http_req_duration{phase:measured,expect:allow}"),
      expected_deny: tcount("http_req_duration{phase:measured,expect:deny}"),
      decision_errors: count("oracle_decision_errors"), false_allow: count("oracle_false_allow"),
      false_deny: count("oracle_false_deny"), other_status: count("oracle_other_status"),
      policy_deny: policyDeny, policy_deny_rejected: count("oracle_policy_deny_rejected"),
      rejection_rate: policyDeny ? +(count("oracle_policy_deny_rejected") / policyDeny).toFixed(6) : null,
      decision_correctness: reqs ? +(1 - count("oracle_decision_errors") / reqs).toFixed(6) : null,
      inspected_resources: inspected, exposed_resources: count("oracle_exposed_resources"),
      exposed_elements: count("oracle_exposed_elements"),
      exposure_rate: inspected ? +(count("oracle_exposed_resources") / inspected).toFixed(6) : null,
    },
    windows,
    warmup_requests: tcount("http_req_duration") - reqs,
    thresholds_ok: Object.values(mm).every((x) => !x.thresholds || Object.values(x.thresholds).every((t) => t.ok)),
  };
  const o = brief.oracle;
  const stem = `${__ENV.OUT_DIR}/${VARIANT}-${WORKLOAD}-${COMPLEXITY}-u${VUS}`;
  return {
    stdout: `${VARIANT} ${WORKLOAD} ${COMPLEXITY} ${VUS}u: ${reqs} req (${brief.measured.rps}/s), ` +
      `p95=${brief.measured.latency_ms ? brief.measured.latency_ms["p(95)"] : "-"} ms, ` +
      `errors=${o.decision_errors} (false allow ${o.false_allow}, false deny ${o.false_deny}, other ${o.other_status}), ` +
      `rejected ${o.policy_deny_rejected}/${o.policy_deny}, exposed ${o.exposed_resources}/${o.inspected_resources}\n`,
    [`${stem}-summary.json`]: JSON.stringify(brief, null, 2),
  };
}
