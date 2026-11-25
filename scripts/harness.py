#!/usr/bin/env python3
"""Run harness: the seeded run list of a campaign and a resumable runner for it (scope.md §4, §7-§9; D-RUN-1).

    python3 -I scripts/harness.py plan <campaign> [--design full] [--seed 20261124] [--only key=v1,v2 ...]
                                                  [--reps N] [--warmup 120s] [--duration 60s]
    python3 -I scripts/harness.py run <campaign> [--until HH:MM] [--max-runs N] [--allow-online] [--allow-dirty]
    python3 -I scripts/harness.py status <campaign>

A campaign lives in results/<host>/campaigns/<campaign>/: plan.json (the ordered run list, written once),
ledger.jsonl (one line per attempt, appended) and runs/<seq>-<config>[-a<attempt>]/ (one folder per attempt, made by
scripts/run_load.sh). `run` executes the runs that have no completed attempt, in plan order, so a batch can stop at
any point (Ctrl-C, --until, --max-runs, a STOP file in the campaign folder, a host check failure) and the next
`run` resumes where it ended. A run that fails is retried once, at the end of the plan.

Design "full" (scope.md §7-§9): Experiment 1 (6 variants x 3 datasets x 3 user levels x 2 workloads, policy
10-medium) and Experiment 2 (V2-V5 x 3 sizes x 3 complexities, p1000, obs-search, 10 users), 3 repetitions each,
plus 7 more for the 16 headline configurations: 544 runs. Order (D-RUN-1): blocks 1-3 each hold all 144
configurations once, shuffled; blocks 4-10 each hold the 16 headline configurations once, shuffled. Every block
is complete, so a deadline cut leaves whole repetitions. The order depends only on the seed, so every host runs
the same list. `--only` keeps a subset (e.g. for the pilot) and `--reps` sets the repetition count of a subset.

Campaign runs are strict: run_load.sh refuses to start when host_check warns or the host is online (exit 3), and
`run` refuses a dirty working tree or a commit other than the plan's. Stdlib only.
"""
import argparse
import datetime as dt
import itertools
import json
import os
import pathlib
import random
import signal
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent.parent
VARIANTS = ["v0", "v1", "v2", "v3", "v4", "v5"]
ENFORCING = ["v2", "v3", "v4", "v5"]
DATASETS = ["p100", "p1000", "p5000"]
USERS = [1, 10, 50]
WORKLOADS = ["patient-read", "obs-search"]
SIZES = [10, 100, 1000]
COMPLEXITIES = ["low", "medium", "high"]
BASE_REPS, HEADLINE_REPS = 3, 10          # scope.md §9
SECONDS_PER_RUN = 210                     # pilot (D-RUN-3): 120 s + 60 s + ~30 s restart; replaced by the campaign mean


def host_id():
    h = os.environ.get("FHIRBENCH_HOST") or (ROOT / ".host").read_text().strip()
    if not (ROOT / "compose/hosts" / f"{h}.env").is_file():
        sys.exit(f"no host profile for {h!r}")
    return h


def cfg_id(c):
    return f"{c['exp']}-{c['variant']}-{c['dataset']}-{c['workload']}-u{c['vus']}-{c['policy']}"


def design_full():
    """The 144 configurations, and which 16 are headline (scope.md §7-§9)."""
    e1 = [dict(exp="e1", variant=v, dataset=d, workload=w, vus=u, policy="10-medium")
          for v, d, u, w in itertools.product(VARIANTS, DATASETS, USERS, WORKLOADS)]
    e2 = [dict(exp="e2", variant=v, dataset="p1000", workload="obs-search", vus=10, policy=f"{s}-{cx}")
          for v, s, cx in itertools.product(ENFORCING, SIZES, COMPLEXITIES)]
    for c in e1:
        c["headline"] = c["dataset"] == "p1000" and c["workload"] == "obs-search" and c["vus"] in (1, 50)
    for c in e2:
        c["headline"] = c["variant"] in ("v2", "v3") and c["policy"] in ("10-high", "1000-high")
    configs = e1 + e2
    assert len(e1) == 108 and len(e2) == 36 and sum(c["headline"] for c in configs) == 16
    return configs


def blocks(configs, reps, headline_reps, rnd):
    """Randomised complete blocks: every block holds each of its configurations once, in shuffled order."""
    out = []
    for b in range(1, max(reps, headline_reps) + 1):
        members = [c for c in configs if b <= (headline_reps if c.get("headline") else reps)]
        if members:
            members = members[:]
            rnd.shuffle(members)
            out.append((b, members))
    return out


def git(*args):
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True, check=True).stdout.strip()


def tree_dirty():
    return bool(git("status", "--porcelain", "--untracked-files=no"))


class Campaign:
    def __init__(self, name):
        self.host = host_id()
        self.dir = ROOT / "results" / self.host / "campaigns" / name
        self.plan_file, self.ledger_file = self.dir / "plan.json", self.dir / "ledger.jsonl"

    def plan(self):
        if not self.plan_file.is_file():
            sys.exit(f"no plan: python3 -I scripts/harness.py plan {self.dir.name}")
        return json.loads(self.plan_file.read_text())

    def ledger(self):
        if not self.ledger_file.is_file():
            return []
        return [json.loads(x) for x in self.ledger_file.read_text().splitlines() if x.strip()]

    def append(self, entry):
        with self.ledger_file.open("a") as f:
            f.write(json.dumps(entry) + "\n")


def cmd_plan(a):
    camp = Campaign(a.campaign)
    if camp.plan_file.exists():
        sys.exit(f"{camp.plan_file.relative_to(ROOT)} exists; a plan is written once (delete the campaign to redo it)")
    configs = design_full()
    for spec in a.only or []:
        key, _, vals = spec.partition("=")
        if key not in ("exp", "variant", "dataset", "workload", "vus", "policy"):
            sys.exit(f"--only: unknown key {key}")
        keep = vals.split(",")
        configs = [c for c in configs if str(c[key]) in keep]
    if not configs:
        sys.exit("--only left no configurations")
    reps, hreps = (a.reps, a.reps) if a.reps else (BASE_REPS, HEADLINE_REPS)
    rnd = random.Random(a.seed)
    runs, seq = [], 0
    for b, members in blocks(configs, reps, hreps, rnd):
        for c in members:
            seq += 1
            runs.append(dict(seq=seq, block=b, config=cfg_id(c), **{k: c[k] for k in
                        ("exp", "variant", "dataset", "workload", "vus", "policy", "headline")}))
    plan = {"format": "fhirbench-campaign/1", "campaign": a.campaign, "host": camp.host, "design": a.design,
            "seed": a.seed, "only": a.only or [], "reps": reps, "headline_reps": hreps,
            "warmup": a.warmup, "duration": a.duration,
            "commit": git("rev-parse", "HEAD"), "created": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "about": "Generated by scripts/harness.py plan (D-RUN-1). Do not edit; the ledger refers to seq numbers.",
            "runs": runs}
    camp.dir.mkdir(parents=True, exist_ok=True)
    camp.plan_file.write_text(json.dumps(plan, indent=1) + "\n")
    nconf = len({r["config"] for r in runs})
    print(f"wrote {camp.plan_file.relative_to(ROOT)}: {len(runs)} runs over {nconf} configurations in "
          f"{runs[-1]['block']} blocks, about {len(runs) * SECONDS_PER_RUN / 3600:.1f} h")


def state(plan, ledger):
    """Per seq: completed attempt (or None) and number of attempts so far."""
    done, attempts = {}, {}
    for e in ledger:
        attempts[e["seq"]] = attempts.get(e["seq"], 0) + 1
        if e["status"] in ("ok", "anomaly"):
            done[e["seq"]] = e
    return done, attempts


def mean_run_seconds(ledger):
    t = [e["seconds"] for e in ledger if e["status"] in ("ok", "anomaly")]
    return sum(t) / len(t) if t else SECONDS_PER_RUN


def judge(run_dir, rc):
    """ok, anomaly (complete, but the oracle or the logs flag something to look at) or failed, with reasons."""
    summ = list(run_dir.glob("*-summary.json"))
    if not summ:
        return "failed", [f"run_load.sh exit {rc}, no k6 summary"]
    s = json.loads(summ[0].read_text())
    notes, o = [], s["oracle"]
    if rc not in (0, 99):
        notes.append(f"run_load.sh exit {rc}")
    if o["other_status"]:
        notes.append(f"{o['other_status']} responses neither 200 nor 403")
    if o["decision_errors"] - o["other_status"]:
        notes.append(f"{o['decision_errors'] - o['other_status']} decision errors")
    if o["exposed_resources"]:
        notes.append(f"{o['exposed_resources']} exposed resources")
    logs = run_dir / "logs.jsonl"
    if logs.is_file():
        for line in logs.read_text().splitlines():
            for svc, c in json.loads(line).items():
                if c.get("bind_exception"):
                    notes.append(f"{svc}: {c['bind_exception']} BindException")
    res = run_dir / "resources.json"
    if res.is_file():
        u = json.loads(res.read_text()).get("k6_utilisation")
        if u is not None and u >= 0.9:
            notes.append(f"k6 at {u:.0%} of its CPU (load generator may be the limit)")
    if rc not in (0, 99) and not s["measured"]["requests"]:
        return "failed", notes
    return ("anomaly" if notes else "ok"), notes


STOP = {"flag": False}


def cmd_run(a):
    camp = Campaign(a.campaign)
    plan = camp.plan()
    if plan["host"] != camp.host:
        sys.exit(f"plan was made for host {plan['host']}, this is {camp.host}")
    head = git("rev-parse", "HEAD")
    if not a.allow_dirty:
        if tree_dirty():
            sys.exit("working tree has uncommitted changes: commit first (or --allow-dirty for a test campaign)")
        if head != plan["commit"]:
            sys.exit(f"HEAD {head[:7]} is not the plan's commit {plan['commit'][:7]}: a campaign runs on one commit")
    pre = subprocess.run([str(ROOT / "scripts/setup_host.sh"), "--check"], capture_output=True, text=True,
                         stdin=subprocess.DEVNULL)
    if pre.returncode:
        sys.exit("setup_host.sh --check failed:\n" + pre.stdout[-2000:] + pre.stderr[-2000:])

    def on_sigint(*_):
        if STOP["flag"]:
            raise KeyboardInterrupt
        STOP["flag"] = True
        print("\n== stopping after the current run (Ctrl-C again to abort it)", flush=True)
    signal.signal(signal.SIGINT, on_sigint)
    until = None
    if a.until:
        hh, mm = map(int, a.until.split(":"))
        now = dt.datetime.now()
        until = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if until <= now:
            until += dt.timedelta(days=1)

    started, n = time.time(), 0
    for retry_pass in (False, True):
        while True:
            done, attempts = state(plan, camp.ledger())
            todo = [r for r in plan["runs"] if r["seq"] not in done and attempts.get(r["seq"], 0) == (1 if retry_pass else 0)]
            if not todo:
                break
            r = todo[0]
            stop = None
            if STOP["flag"]:
                stop = "Ctrl-C"
            elif (camp.dir / "STOP").exists():
                stop = "STOP file"
            elif a.max_runs is not None and n >= a.max_runs:
                stop = f"--max-runs {a.max_runs}"
            elif until and dt.datetime.now() + dt.timedelta(seconds=mean_run_seconds(camp.ledger()) * 1.2) > until:
                stop = f"--until {a.until}"
            if stop:
                print(f"== stopped ({stop}); {len(done)}/{len(plan['runs'])} runs complete")
                return finish()
            attempt = attempts.get(r["seq"], 0) + 1
            rel = f"campaigns/{a.campaign}/runs/{r['seq']:03d}-{r['config']}" + (f"-a{attempt}" if attempt > 1 else "")
            print(f"== [{r['seq']}/{len(plan['runs'])}] block {r['block']} {r['config']}"
                  + (f" (attempt {attempt})" if attempt > 1 else ""), flush=True)
            stale = ROOT / "results" / camp.host / rel
            if stale.exists():   # an attempt that never reached the ledger (aborted or crashed): keep it aside
                stale.rename(stale.with_name(stale.name + "-aborted-" + dt.datetime.now().strftime("%Y%m%dT%H%M%S")))
            env = dict(os.environ, OUT=rel, STRICT="1", ALLOW_ONLINE="1" if a.allow_online else "0")
            t0 = time.time()
            p = subprocess.run([str(ROOT / "scripts/run_load.sh"), r["variant"], r["dataset"], r["workload"],
                                str(r["vus"]), r["policy"], plan["warmup"], plan["duration"]], env=env,
                               start_new_session=True,   # Ctrl-C reaches the harness only; the run finishes
                               stdin=subprocess.DEVNULL)   # a closed terminal must not break the run's Python steps
            secs = round(time.time() - t0, 1)
            run_dir = ROOT / "results" / camp.host / rel
            if p.returncode == 3:
                print("== host check failed (see above); nothing was started. Fix the host and run again.")
                import shutil
                shutil.rmtree(run_dir, ignore_errors=True)
                finish()
                return 3
            status, notes = judge(run_dir, p.returncode)
            camp.append(dict(seq=r["seq"], config=r["config"], block=r["block"], attempt=attempt, status=status,
                             notes=notes, dir=rel, seconds=secs, rc=p.returncode, commit=head + ("+dirty" if tree_dirty() else ""),
                             finished=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")))
            print(f"   -> {status} in {secs:.0f} s" + (": " + "; ".join(notes) if notes else ""), flush=True)
            n += 1
    done, _ = state(plan, camp.ledger())
    print(f"== plan finished: {len(done)}/{len(plan['runs'])} runs complete in {(time.time() - started) / 3600:.1f} h")
    return finish()


def finish():
    subprocess.run([str(ROOT / "scripts/stack.sh"), "down"], capture_output=True, stdin=subprocess.DEVNULL)
    return 0


def cmd_status(a):
    camp = Campaign(a.campaign)
    plan, ledger = camp.plan(), camp.ledger()
    done, attempts = state(plan, ledger)
    total = len(plan["runs"])
    failed = [e for e in ledger if e["status"] == "failed"]
    anomalies = [e for e in done.values() if e["status"] == "anomaly"]
    left = total - len(done)
    print(f"{camp.dir.relative_to(ROOT)}: {len(done)}/{total} complete, {left} left "
          f"(about {left * mean_run_seconds(ledger) / 3600:.1f} h at {mean_run_seconds(ledger):.0f} s per run)")
    for b in sorted({r["block"] for r in plan["runs"]}):
        runs = [r for r in plan["runs"] if r["block"] == b]
        print(f"  block {b:2d}: {sum(r['seq'] in done for r in runs)}/{len(runs)}")
    gave_up = [s for s, n in attempts.items() if n >= 2 and s not in done]
    if failed:
        print(f"failed attempts: {len(failed)} (" + ", ".join(f"{e['seq']}" for e in failed[-10:]) + ")"
              + (f"; given up after 2 attempts: {gave_up}" if gave_up else ""))
    for e in anomalies[-10:]:
        print(f"  anomaly {e['seq']} {e['config']}: {'; '.join(e['notes'])}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("campaign")
    p.add_argument("--design", default="full", choices=["full"])
    p.add_argument("--seed", type=int, default=20261124)
    p.add_argument("--only", action="append", metavar="KEY=V1,V2")
    p.add_argument("--reps", type=int)
    p.add_argument("--warmup", default="120s")   # D-RUN-3
    p.add_argument("--duration", default="60s")
    p = sub.add_parser("run")
    p.add_argument("campaign")
    p.add_argument("--until", metavar="HH:MM", help="start no run that would not finish by then (local time)")
    p.add_argument("--max-runs", type=int)
    p.add_argument("--allow-online", action="store_true")
    p.add_argument("--allow-dirty", action="store_true", help="test campaigns only")
    p = sub.add_parser("status")
    p.add_argument("campaign")
    a = ap.parse_args()
    if a.cmd == "plan" and not a.campaign.replace("-", "").isalnum():
        sys.exit("campaign names: letters, digits and dashes")
    return {"plan": cmd_plan, "run": cmd_run, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main() or 0)
