# Supervisor demo (about 15 minutes)

Every step is one short command. Open a terminal and go to the repo first:

```bash
cd ~/Documents/msc/fhir-privacy-testbed
```

## Before the meeting (2 min)

1. Open **Docker Desktop** and wait until it says it is running.
2. Run:
   ```bash
   scripts/demo.sh start
   ```
   It is ready when it prints `== up: v1 / p100` and `Ready`. Tokens last 60 minutes, so if the meeting starts later,
   run it again.
3. Open `README.md` in the editor, because the diagram is the first thing you show.

## In the meeting

| # | Say | Run / show |
|---|---|---|
| 1 | "Six enforcement placements on one pinned stack. V0 and V1 run today; V2 to V5 plug into the same setup." | Show the diagram and the variant table in `README.md` |
| 2 | "Every image is pinned by version and digest, and every choice has a recorded reason." | Show `compose/.env`, then `docs/DECISIONS.md` |
| 3 | "Each component has its own CPUs and fixed memory, so they don't compete." | `scripts/demo.sh stack` |
| 4 | "V0 goes straight to the FHIR server. V1 goes through the gateway: no token is rejected, a valid token gets the same data." | `scripts/demo.sh access` |
| 5 | "Tokens come from Keycloak before each run, so login is never measured. They carry role, purpose of use and organisation in IHE IUA format." | `scripts/demo.sh token` |
| 6 | "A live 30-second load test through the gateway." | `scripts/demo.sh k6` (takes about 35 s) |
| 7 | "Earlier smoke results: the gateway hop is already visible, and both variants return identical data. Loading 5,000 patients takes 22 minutes, so my biggest schedule risk is measured." | `scripts/demo.sh results` |
| 8 | "Limitations: on macOS I can't fix the CPU frequency, and pinning is to virtual CPUs only. That conflicts with the Linux host in my scope." | Show `docs/VALIDITY.md` |
| 9 | "Next, by 1 November: V2 (inline Java checker) and V3 (OPA). Two questions for you: should the final runs be on Linux, and how should patients map to organisations?" | — |

## After the meeting

```bash
scripts/demo.sh stop
```

This stops everything. The three datasets stay in their volumes and don't need reloading.

## If something goes wrong

| Problem | Fix |
|---|---|
| `Docker is not running` | Open Docker Desktop, wait, and run `scripts/demo.sh start` again |
| `access` shows `HTTP 401` even with a token | The token expired; run `scripts/demo.sh start` again |
| Anything else | `scripts/demo.sh start` restarts the whole stack in about a minute |
