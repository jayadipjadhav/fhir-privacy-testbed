#!/usr/bin/env bash
# Record host + Docker VM state before a load or benchmark run (validity evidence, docs/VALIDITY.md).
# Usage: host_check.sh [label]   -> writes results/env/<UTC timestamp>[-label].json and prints warnings.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
label=${1:-}
ts=$(date -u +%Y%m%dT%H%M%SZ)
out="$ROOT/results/env/${ts}${label:+-$label}.json"
mkdir -p "$ROOT/results/env"

others=$(docker ps --format '{{.Names}}' | grep -v '^fhirbench-' || true)
power=$(pmset -g batt | head -1 | sed "s/Now drawing from //; s/'//g")
lowpower=$(pmset -g | awk '/lowpowermode|powermode/{print $2; exit}')
therm=$(pmset -g therm 2>/dev/null | tr '\n' ' ' | sed 's/  */ /g')

jq -n \
  --arg ts "$ts" --arg label "$label" \
  --arg macos "$(sw_vers -productVersion) ($(sw_vers -buildVersion))" \
  --arg model "$(sysctl -n hw.model)" --arg cpu "$(sysctl -n machdep.cpu.brand_string)" \
  --arg pcores "$(sysctl -n hw.perflevel0.physicalcpu)" --arg ecores "$(sysctl -n hw.perflevel1.physicalcpu)" \
  --arg ram_bytes "$(sysctl -n hw.memsize)" --arg power "$power" --arg powermode "${lowpower:-unknown}" \
  --arg therm "$therm" --arg load "$(sysctl -n vm.loadavg)" \
  --arg docker_desktop "$(docker version --format '{{.Server.Platform.Name}}')" \
  --arg engine "$(docker version --format '{{.Server.Version}}')" \
  --arg vm_cpus "$(docker info --format '{{.NCPU}}')" --arg vm_mem "$(docker info --format '{{.MemTotal}}')" \
  --arg kernel "$(docker info --format '{{.KernelVersion}}')" \
  --arg others "$others" \
  '{timestamp:$ts,label:$label,host:{macos:$macos,model:$model,cpu:$cpu,p_cores:($pcores|tonumber),
    e_cores:($ecores|tonumber),ram_bytes:($ram_bytes|tonumber),power_source:$power,powermode:$powermode,
    thermal:$therm,loadavg:$load},
    docker:{desktop:$docker_desktop,engine:$engine,vm_cpus:($vm_cpus|tonumber),vm_mem_bytes:($vm_mem|tonumber),
    kernel:$kernel},other_containers:($others|split("\n")|map(select(length>0)))}' > "$out"

echo "host state -> ${out#$ROOT/}"
warn=0
vm_gib=$(( $(docker info --format '{{.MemTotal}}') / 1024 / 1024 / 1024 ))
(( vm_gib < 20 )) && { echo "WARN: Docker VM memory is ${vm_gib} GiB (< 20 GiB planned)"; warn=1; }
[[ -n "$others" ]] && { echo "WARN: non-testbed containers running:"; echo "$others" | sed 's/^/  - /'; warn=1; }
[[ "$power" != *"AC Power"* ]] && { echo "WARN: not on AC power ($power)"; warn=1; }
(( warn == 0 )) && echo "OK: no hygiene warnings"
exit 0
