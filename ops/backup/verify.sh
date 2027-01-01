#!/usr/bin/env bash
# Restores a backup into throwaway containers without network and checks what came back.
#   verify.sh FILE.tar.age IDENTITY_FILE
# Needs Docker and the images named in the backup (or MONGO_IMAGE, POSTGRES_IMAGE, HOSTING_IMAGE).
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
[[ $# == 2 ]] || die "usage: $0 FILE.tar.age IDENTITY_FILE"
dir=$(mktemp -d "$(dirname "$(readlink -f "$1")")/verify.XXXXXX")
containers=() loaded=''
finish() {
  local code=$?
  trap - EXIT
  docker rm -fv $loaded "${containers[@]}" >/dev/null 2>&1 || true
  rm -rf "$dir"
  exit "$code"
}
trap finish EXIT

age -d -i "$2" "$1" | tar -C "$dir" -xf -
(cd "$dir" && sha256sum --quiet -c SHA256SUMS) || die 'a file differs from its checksum'
image() { sed -n "s/^$1=//p" "$dir/images"; }

mongo_load "${MONGO_IMAGE:-$(image mongo)}" "$dir"
docker rm -fv "$loaded" >/dev/null

while read -r name table rows; do
  pg=$(docker run -d --network none --memory 384m -e POSTGRES_HOST_AUTH_METHOD=trust -v "$dir:/backup:ro" \
    "${POSTGRES_IMAGE:-$(image "postgres-$name")}")
  containers+=("$pg")
  # Over TCP: the server that runs during initialisation listens on the socket only.
  wait_for "$pg" pg_isready -h 127.0.0.1 -U postgres
  docker exec "$pg" createdb -U postgres restored
  docker exec "$pg" pg_restore --exit-on-error --no-owner --no-acl -U postgres -d restored "/backup/$name.pgdump"
  tables=$(docker exec "$pg" psql -XAtq -U postgres -d restored -c \
    "select count(*) from pg_tables where schemaname not in ('pg_catalog', 'information_schema')")
  ((tables > 0)) || die "$name has no tables"
  if [[ -n $table ]]; then
    found=$(docker exec "$pg" psql -XAtq -U postgres -d restored -c "select count(*) from $table")
    [[ $found == "$rows" ]] || die "$name.$table: $found rows restored, $rows expected"
  fi
  log "Postgres $name: $tables tables${table:+, $rows rows in $table}"
  docker rm -fv "$pg" >/dev/null
done <"$dir/postgres"

mkdir "$dir/releases"
zstd -dc "$dir/sqlite.tar.zst" | tar -C "$dir" -xf -
zstd -dc "$dir/volume-$(cat "$dir/hosting-volume").tar.zst" | tar -C "$dir/releases" -xf -
chown -R 1000:1000 "$dir/sqlite" "$dir/releases"
MOUNTS=(-v "$dir/sqlite:/db" -v "$dir/releases:/releases:ro")
result=$(hosting_js "${HOSTING_IMAGE:-$(image hosting)}" check /db /releases)
log "hosting: $result"
for archive in "$dir"/*.tar.zst; do
  files=$(zstd -dc "$archive" | tar -tf - | wc -l)
  ((files > 0)) || die "$(basename "$archive") is empty"
done
[[ ! -e $dir/ledger.json ]] || grep -q '"deletions"' "$dir/ledger.json" || die 'the deletion ledger is empty'
log 'restore test passed'
