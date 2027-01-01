#!/usr/bin/env bash
# Restores parts of a backup. Each part is a separate, deliberate command; see docs/backup.md.
#
#   restore.sh open FILE.tar.age IDENTITY_FILE DIR   decrypt into an empty DIR and check it
#   restore.sh mongo DIR VOLUME                      into the empty volume of a stopped MongoDB
#   restore.sh postgres DIR NAME CONTAINER           NAME: hydra or dokploy; an empty database
#   restore.sh hosting DIR DB_VOLUME DATA_VOLUME [ERASED_LIST]   into empty volumes
#   restore.sh config DIR TARGET                     unpack for reading; never over the live files
#
# REPLACE=yes allows a target that already holds data; its data is then lost.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
trap 'log "failed at line $LINENO"' ERR
usage() { sed -n '4,10s/^# *//p' "${BASH_SOURCE[0]}" >&2; exit 2; }
empty() { [[ $1 == 0 ]] || [[ ${REPLACE:-} == yes ]] || die "$2 already holds data. Set REPLACE=yes to lose it."; }
unused() {
  [[ -z $(docker ps -q -f "volume=$1") ]] || die "stop the containers that use $1 first"
}
mongo_image() {
  local image
  image=$(sed -n 's/^mongo=//p' "$dir/images")
  printf '%s' "${MONGO_IMAGE:-$image}"
}
empty_dir() {
  mkdir -p "$1"
  [[ -z $(ls -A "$1") ]] || die "$1 is not empty"
}

command=${1:-} dir=${2:-}
case "$command $#" in
  'open 4')
    empty_dir "$4"
    age -d -i "$3" "$2" | tar -C "$4" -xf -
    (cd "$4" && sha256sum --quiet -c SHA256SUMS) || die 'a file differs from its checksum'
    log "opened in $4; delete it when you are done: it holds student data and secrets"
    ;;
  'mongo 3')
    volume=$3 loaded='' image=$(mongo_image)
    unused "$volume"
    in_volume() { docker run --rm --network none --user 0 -v "$volume:/db" --entrypoint sh "$image" -c "$1"; }
    empty "$(in_volume 'ls -A /db | wc -l')" "$volume"
    in_volume 'find /db -mindepth 1 -delete'
    trap 'docker rm -f $loaded >/dev/null 2>&1' EXIT
    mongo_load "$image" "$(readlink -f "$dir")" -v "$volume:/data/db"
    docker stop -t 120 "$loaded" >/dev/null
    log 'MongoDB restored with its users. Start it, run rs.initiate() once, then replay the newest deletion ledger.'
    ;;
  'postgres 4')
    sql() { docker exec "$4" sh -c 'exec psql -XAtq -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "$1"' sh "$5"; }
    empty "$(sql "$@" "select count(*) from pg_tables where schemaname not in ('pg_catalog', 'information_schema')")" "$4"
    docker exec -i "$4" sh -c \
      'exec pg_restore --exit-on-error --single-transaction --clean --if-exists --no-owner -U "$POSTGRES_USER" -d "$POSTGRES_DB"' \
      <"$dir/$3.pgdump"
    log "Postgres $3 restored"
    ;;
  'hosting 4' | 'hosting 5')
    db=$3 data=$4 image=$(mongo_image)
    # Not under /data: a new volume there would be filled from the image.
    in_volumes() { docker run --rm -i --network none --user 0 -v "$db:/to/db" -v "$data:/to/data" --entrypoint sh "$image" -c "$1"; }
    unused "$db"
    unused "$data"
    empty "$(in_volumes 'find /to/db /to/data -mindepth 1 | wc -l' </dev/null)" "$db or $data"
    in_volumes 'find /to/db /to/data -mindepth 1 -delete' </dev/null
    zstd -dc "$dir/sqlite.tar.zst" | in_volumes 'tar -C /to/db --strip-components=1 -xf - && chown -R 1000:1000 /to/db && chmod 700 /to/db'
    zstd -dc "$dir/volume-$(cat "$dir/hosting-volume").tar.zst" |
      in_volumes 'tar -C /to/data -xf - && chown -R 1000:1000 /to/data && chmod 700 /to/data'
    # Apps erased since the backup: the host finishes erasing them when it starts.
    if [[ -n ${5:-} ]]; then
      in_volumes 'mkdir -p /to/data/_erased && while read -r name; do
        id=${name%.pending}
        case $id in *[!0-9a-f-]* | "") continue ;; esac
        rm -f "/to/data/_erased/$id"
        printf "{\"id\":\"%s\"}" "$id" > "/to/data/_erased/$id.pending"
      done; chown -R 1000:1000 /to/data/_erased' <"$5"
    fi
    log 'app hosting restored; start sql, then host'
    ;;
  'config 3')
    empty_dir "$3"
    zstd -dc "$dir/config.tar.zst" | tar -C "$3" -xf -
    log "configuration unpacked in $3"
    ;;
  *) usage ;;
esac
