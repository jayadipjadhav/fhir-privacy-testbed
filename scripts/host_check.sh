#!/usr/bin/env bash
# Record host + Docker state before a load or benchmark run (validity evidence, docs/VALIDITY.md, docs/HOSTS.md).
# Usage: host_check.sh [label]   -> writes results/<host>/env/<UTC timestamp>[-label].json and prints warnings.
# Works on macOS (Docker Desktop VM) and Linux (native Docker Engine, e.g. a bare-metal cloud server) (D-HOST-2).
# Always exits 0; the warnings are for the operator (and the run harness decides what is fatal).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, HOST_ID, RESULTS, profile vars
label=${1:-}
ts=$(date -u +%Y%m%dT%H%M%SZ)
out="$RESULTS/env/${ts}${label:+-$label}.json"
mkdir -p "$RESULTS/env"

os=$(uname -s)
others=$(docker ps --format '{{.Names}}' | grep -v '^fhirbench-' || true)
commit=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || echo unknown)
dirty=$( [[ -n "$(git -C "$ROOT" status --porcelain --untracked-files=no 2>/dev/null)" ]] && echo true || echo false )
# macOS `route get` can exit 0 with "not in table", so look for an interface in its output instead
if [[ $os == Darwin ]]; then online=$(route -n get default 2>/dev/null | grep -q 'interface:' && echo true || echo false)
else online=$(ip route show default 2>/dev/null | grep -q . && echo true || echo false); fi

common=$(jq -n \
  --arg ts "$ts" --arg label "$label" --arg host_id "$HOST_ID" --arg kind "${HOST_KIND:-}" \
  --arg commit "$commit" --argjson dirty "$dirty" --argjson online "$online" \
  --arg engine "$(docker version --format '{{.Server.Version}}')" \
  --arg platform "$(docker version --format '{{.Server.Platform.Name}}')" \
  --arg ncpu "$(docker info --format '{{.NCPU}}')" --arg mem "$(docker info --format '{{.MemTotal}}')" \
  --arg kernel "$(docker info --format '{{.KernelVersion}}')" --arg others "$others" \
  '{timestamp:$ts,label:$label,host_profile:$host_id,host_kind:$kind,git:{commit:$commit,dirty:$dirty},online:$online,
    docker:{platform:$platform,engine:$engine,cpus:($ncpu|tonumber),mem_bytes:($mem|tonumber),kernel:$kernel},
    other_containers:($others|split("\n")|map(select(length>0)))}')

if [[ $os == Darwin ]]; then
  power=$(pmset -g batt | head -1 | sed "s/Now drawing from //; s/'//g")
  powermode=$(pmset -g | awk '/lowpowermode|powermode/{print $2; exit}')
  therm=$(pmset -g therm 2>/dev/null | tr '\n' ' ' | sed 's/  */ /g')
  hostinfo=$(jq -n \
    --arg macos "$(sw_vers -productVersion) ($(sw_vers -buildVersion))" \
    --arg model "$(sysctl -n hw.model)" --arg cpu "$(sysctl -n machdep.cpu.brand_string)" \
    --arg pcores "$(sysctl -n hw.perflevel0.physicalcpu)" --arg ecores "$(sysctl -n hw.perflevel1.physicalcpu 2>/dev/null || echo 0)" \
    --arg ram "$(sysctl -n hw.memsize)" --arg power "$power" --arg powermode "${powermode:-unknown}" \
    --arg therm "$therm" --arg load "$(sysctl -n vm.loadavg)" \
    '{os:"macOS",macos:$macos,model:$model,cpu:$cpu,p_cores:($pcores|tonumber),e_cores:($ecores|tonumber),
      ram_bytes:($ram|tonumber),power_source:$power,powermode:$powermode,thermal:$therm,loadavg:$load}')
else
  cpufreq=/sys/devices/system/cpu/cpu0/cpufreq
  governors=$(cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>/dev/null | sort | uniq -c | awk '{print $2"x"$1}' | tr '\n' ' ')
  if [[ -f /sys/devices/system/cpu/intel_pstate/no_turbo ]]; then turbo="intel no_turbo=$(cat /sys/devices/system/cpu/intel_pstate/no_turbo)"
  elif [[ -f /sys/devices/system/cpu/cpufreq/boost ]]; then turbo="boost=$(cat /sys/devices/system/cpu/cpufreq/boost)"
  else turbo="not exposed"; fi
  hostinfo=$(jq -n \
    --arg distro "$( . /etc/os-release 2>/dev/null; echo "${PRETTY_NAME:-unknown}")" --arg kernel "$(uname -r)" \
    --arg arch "$(uname -m)" --arg cpu "$(lscpu 2>/dev/null | awk -F: '/Model name/{gsub(/^ +/,"",$2); print $2; exit}')" \
    --arg online_cpus "$(nproc --all)" --arg ram "$(awk '/MemTotal/{print $2*1024}' /proc/meminfo)" \
    --arg governors "${governors:-not exposed}" --arg turbo "$turbo" \
    --arg cur_khz "$(cat $cpufreq/scaling_cur_freq 2>/dev/null || echo)" \
    --arg smt "$(cat /sys/devices/system/cpu/smt/control 2>/dev/null || echo 'not exposed')" \
    --arg cmdline "$(cat /proc/cmdline)" --arg load "$(cut -d' ' -f1-3 /proc/loadavg)" \
    --arg virt "$(systemd-detect-virt 2>/dev/null || echo unknown)" \
    '{os:"Linux",distro:$distro,kernel:$kernel,arch:$arch,cpu:$cpu,online_cpus:($online_cpus|tonumber),
      ram_bytes:($ram|tonumber),virtualisation:$virt,cpufreq_governors:$governors,turbo:$turbo,cpu0_cur_khz:$cur_khz,
      smt:$smt,kernel_cmdline:$cmdline,loadavg:$load}')
fi
jq -n --argjson c "$common" --argjson h "$hostinfo" '$c + {host:$h}' > "$out"

echo "host state -> ${out#$ROOT/}  (profile $HOST_ID, commit ${commit:0:7}$( [[ $dirty == true ]] && echo ' +uncommitted changes'), online=$online)"
warn=0
ncpu=$(docker info --format '{{.NCPU}}'); mem_gib=$(( $(docker info --format '{{.MemTotal}}') / 1024 / 1024 / 1024 ))
if (( ${HOST_EXPECT_CPUS:-0} > 0 && ncpu != HOST_EXPECT_CPUS )); then
  echo "WARN: Docker sees $ncpu CPUs, profile $HOST_ID expects $HOST_EXPECT_CPUS"; warn=1; fi
if (( mem_gib < ${HOST_EXPECT_MEM_GIB_MIN:-0} )); then
  echo "WARN: Docker has ${mem_gib} GiB memory, profile $HOST_ID expects >= $HOST_EXPECT_MEM_GIB_MIN GiB"; warn=1; fi
engine=$(docker version --format '{{.Server.Version}}')
[[ "$engine" == "$DOCKER_ENGINE_VERSION" ]] || { echo "WARN: Docker Engine $engine, expected $DOCKER_ENGINE_VERSION (compose/.env)"; warn=1; }
if [[ $os == Darwin ]]; then
  desktop=$(docker version --format '{{.Server.Platform.Name}}' | sed -E 's/.*Desktop ([0-9.]+).*/\1/')
  [[ "$desktop" == "$DOCKER_DESKTOP_VERSION" ]] || { echo "WARN: Docker Desktop $desktop, expected $DOCKER_DESKTOP_VERSION"; warn=1; }
fi
[[ -n "$others" ]] && { echo "WARN: non-testbed containers running:"; echo "$others" | sed 's/^/  - /'; warn=1; }
if [[ $os == Darwin ]]; then
  [[ "$power" != *"AC Power"* ]] && { echo "WARN: not on AC power ($power)"; warn=1; }
else
  # $governors looks like "performancex16 " or "performancex8 schedutilx8 "; every entry must be performance
  if [[ -n "$governors" ]] && tr ' ' '\n' <<<"$governors" | grep -v '^$' | grep -qv '^performancex'; then
    echo "WARN: CPU frequency governors are '$governors' (want performance on all cores)"; warn=1; fi
  [[ "$(cat /sys/devices/system/cpu/smt/control 2>/dev/null || echo off)" == on ]] && \
    { echo "WARN: SMT is on (pin to one hardware thread per core, or disable SMT; docs/HOSTS.md)"; warn=1; }
fi
(( warn == 0 )) && echo "OK: no hygiene warnings"
exit 0
