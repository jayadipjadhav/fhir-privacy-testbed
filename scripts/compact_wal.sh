#!/usr/bin/env bash
# Shrink pg_wal in the running Postgres container to min_wal_size after a bulk load (D-PG-5).
#   compact_wal.sh            (run by build_dataset.sh while the stack is up on the dataset being built)
# A load fills pg_wal up to max_wal_size (4 GB, D-PG-2), and Postgres keeps those segments pre-allocated for future
# use: a CHECKPOINT only deletes segments older than the redo point, never pre-allocated ones. So: lower
# max_wal_size to min_wal_size, use up every pre-allocated segment with a tiny WAL record + segment switch, checkpoint
# (old segments beyond max_wal_size are then deleted instead of recycled), and reset max_wal_size. Table data is not
# touched; postgresql.auto.conf must be byte-identical afterwards, or the script fails.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"
c=fhirbench-postgres-1
q()   { docker exec "$c" psql -U hapi -d hapi -Atqc "$1" >/dev/null; }
val() { docker exec "$c" psql -U hapi -d hapi -Atc "$1"; }
wal_mb()   { docker exec "$c" sh -c 'du -sm "$PGDATA/pg_wal" | cut -f1'; }
segments() { docker exec "$c" sh -c 'ls "$PGDATA/pg_wal" | grep -c "^[0-9A-F]\{24\}$"'; }
auto_sha() { docker exec "$c" sh -c 'sha256sum "$PGDATA/postgresql.auto.conf" | cut -d" " -f1'; }

before_sha=$(auto_sha); before=$(wal_mb); target=$(val "SHOW min_wal_size"); max=$(val "SHOW max_wal_size")
q "ALTER SYSTEM SET max_wal_size = '$target'"; q "SELECT pg_reload_conf()"; sleep 1
n=$(segments)
q "DO \$\$ BEGIN FOR i IN 1..$n LOOP PERFORM pg_logical_emit_message(false, 'compact_wal', 'x'); PERFORM pg_switch_wal(); END LOOP; END \$\$"
q "CHECKPOINT"; q "SELECT pg_logical_emit_message(false, 'compact_wal', 'x')"; q "SELECT pg_switch_wal()"; q "CHECKPOINT"
after=$(wal_mb)
q "ALTER SYSTEM RESET max_wal_size"; q "SELECT pg_reload_conf()"; sleep 1
[[ "$(auto_sha)" == "$before_sha" ]] || { echo "FAIL: postgresql.auto.conf changed" >&2; exit 1; }
[[ "$(val "SHOW max_wal_size")" == "$max" ]] || { echo "FAIL: max_wal_size not restored" >&2; exit 1; }
echo "pg_wal ${before} MB -> ${after} MB (min_wal_size $target; max_wal_size $max restored, auto.conf unchanged)"
