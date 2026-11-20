#!/usr/bin/env bash
# Provision a BARE-METAL Ubuntu 24.04 server (arm64 preferred, amd64 works) as a testbed host (D-HOST-4).
# Provider-neutral. The repo is private, so copy this file over instead of downloading it:
#
#   scp cloud/bootstrap-ubuntu.sh <server>:              # from your Mac
#   ssh <server> 'sudo bash bootstrap-ubuntu.sh <run-user>'   # e.g. ubuntu
#
# Re-runnable. Stage 1 (every run): packages, pinned Docker Engine, benchmark tuning, deploy key.
# Stage 2 (once GitHub accepts the deploy key): clone the repo as <run-user>. Then follow docs/HOSTS.md
# ("Cloud") to create the host profile and run scripts/setup_host.sh.
#
# Options (environment variables):
#   ISOLATE_CPUS=2-15   add isolcpus/nohz_full/rcu_nocbs for these cores to the kernel command line (reboot needed);
#                       must match the cores used in the host profile. Not set = no change.
#   NO_SMT=1            turn SMT (hyper-threading) off now and at every boot (default 1)
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
RUN_USER=${1:?usage: sudo bash bootstrap-ubuntu.sh <run-user>}
id "$RUN_USER" >/dev/null
REPO_SSH=git@github-fhirbench:jayadipjadhav/fhir-privacy-testbed.git
DOCKER_ENGINE_VERSION=${DOCKER_ENGINE_VERSION:-29.9.3}   # keep equal to compose/.env (D-HOST-6)
NO_SMT=${NO_SMT:-1}
HOME_DIR=$(getent passwd "$RUN_USER" | cut -d: -f6)
. /etc/os-release
[[ "$ID" == ubuntu ]] || echo "WARNING: written for Ubuntu 24.04, found $PRETTY_NAME"
echo "== virtualisation: $(systemd-detect-virt || true)   (want 'none' = bare metal)"

echo "== packages"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq ca-certificates curl git jq python3 tmux linux-tools-common >/dev/null

echo "== Docker Engine $DOCKER_ENGINE_VERSION from Docker's apt repository"
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $VERSION_CODENAME stable" \
  > /etc/apt/sources.list.d/docker.list
apt-get update -qq
ver=$(apt-cache madison docker-ce | awk '{print $3}' | grep -E "^5:${DOCKER_ENGINE_VERSION//./\\.}-" | head -1 || true)
if [[ -z "$ver" ]]; then
  echo "Docker Engine $DOCKER_ENGINE_VERSION is not in the repository. Available:" >&2
  apt-cache madison docker-ce | awk '{print "  "$3}' | head -10 >&2
  echo "Re-run with DOCKER_ENGINE_VERSION=<x.y.z> and record the difference in docs/HOSTS.md." >&2
  exit 1
fi
apt-get install -y -qq --allow-downgrades "docker-ce=$ver" "docker-ce-cli=$ver" containerd.io docker-compose-plugin >/dev/null
apt-mark hold docker-ce docker-ce-cli >/dev/null            # no upgrades mid-experiment
usermod -aG docker "$RUN_USER"
systemctl enable --now docker >/dev/null

echo "== benchmark tuning (docs/HOSTS.md explains each item)"
# 1. No background package activity during runs
systemctl disable --now unattended-upgrades apt-daily.timer apt-daily-upgrade.timer 2>/dev/null || true
# 2. Fixed CPU frequency policy: 'performance' governor on every core, now and at boot
cat > /etc/systemd/system/fhirbench-tuning.service <<UNIT
[Unit]
Description=FHIRBENCH benchmark tuning (governor, SMT)
After=multi-user.target
[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for g in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do [ -w "\$g" ] && echo performance > "\$g"; done; true'
ExecStart=/bin/sh -c '[ "$NO_SMT" = 1 ] && [ -w /sys/devices/system/cpu/smt/control ] && echo off > /sys/devices/system/cpu/smt/control; true'
[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now fhirbench-tuning.service >/dev/null
# 3. Optional core isolation (kernel command line; takes effect after reboot)
if [[ -n "${ISOLATE_CPUS:-}" ]]; then
  if ! grep -q "isolcpus=$ISOLATE_CPUS" /etc/default/grub; then
    sed -i -E "s/^GRUB_CMDLINE_LINUX_DEFAULT=\"([^\"]*)\"/GRUB_CMDLINE_LINUX_DEFAULT=\"\1 isolcpus=$ISOLATE_CPUS nohz_full=$ISOLATE_CPUS rcu_nocbs=$ISOLATE_CPUS\"/" /etc/default/grub
    update-grub >/dev/null 2>&1 && echo "   isolcpus=$ISOLATE_CPUS set: REBOOT before running anything"
  fi
fi
echo "   governors: $(cat /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>/dev/null | sort | uniq -c | tr -s ' ' | tr '\n' ';' || echo 'not exposed by this machine')"
echo "   SMT: $(cat /sys/devices/system/cpu/smt/control 2>/dev/null || echo 'not exposed')"

echo "== GitHub deploy key (repo-scoped; delete it from the repo when this server is destroyed)"
sudo -u "$RUN_USER" mkdir -p "$HOME_DIR/.ssh"
key="$HOME_DIR/.ssh/fhirbench_deploy"
[[ -f "$key" ]] || sudo -u "$RUN_USER" ssh-keygen -q -t ed25519 -N "" -C "fhirbench-deploy@$(hostname)" -f "$key"
if ! grep -q "Host github-fhirbench" "$HOME_DIR/.ssh/config" 2>/dev/null; then
  printf 'Host github-fhirbench\n  HostName github.com\n  User git\n  IdentityFile %s\n  IdentitiesOnly yes\n' "$key" \
    | sudo -u "$RUN_USER" tee -a "$HOME_DIR/.ssh/config" >/dev/null
  chmod 600 "$HOME_DIR/.ssh/config"
fi
if ! sudo -u "$RUN_USER" ssh -T -o StrictHostKeyChecking=accept-new github-fhirbench 2>&1 | grep -q "successfully authenticated"; then
  echo
  echo "Add this public key on GitHub: repo Settings > Deploy keys > Add deploy key, tick 'Allow write access':"
  echo
  cat "$key.pub"
  echo
  echo "Then re-run this script to clone the repository."
  exit 0
fi

echo "== repository"
if [[ ! -d "$HOME_DIR/fhir-privacy-testbed/.git" ]]; then
  sudo -u "$RUN_USER" git clone -q "$REPO_SSH" "$HOME_DIR/fhir-privacy-testbed"
fi
echo "   cloned at $HOME_DIR/fhir-privacy-testbed"
echo
echo "Next (as $RUN_USER, after logging out and in again for the docker group): docs/HOSTS.md, section 'Cloud'."
