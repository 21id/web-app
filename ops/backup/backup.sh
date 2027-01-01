#!/usr/bin/env bash
# One backup: collect, encrypt, upload, restore the encrypted file as a test, remove old ones.
# Changes nothing in the databases. Run by 21id-backup.timer; settings: backup.env.example.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
load_config
for tool in docker age age-keygen curl zstd openssl flock tar; do
  command -v "$tool" >/dev/null || die "$tool is not installed"
done
[[ ${AGE_RECIPIENT:-} =~ ^age1[0-9a-z]{58}$ ]] || die "AGE_RECIPIENT must be one public key made with: age-keygen -pq=false"

step='start' work='' secret=''
finish() {
  local code=$?
  trap - EXIT
  rm -rf "$work" "$secret"
  ((code == 0)) || alert "FAILED at \"$step\". Look at: journalctl -u 21id-backup"
  exit "$code"
}
trap finish EXIT
exec 9>"$STATE_DIR/lock"
flock -n 9 || die "another backup is still running"

step='free disk space'
rm -rf "$STATE_DIR"/run.*
free=$(df -Pk "$STATE_DIR" | awk 'NR==2 {print int($4 / 1048576)}')
((free >= MIN_FREE_GB)) || die "$free GB free, need $MIN_FREE_GB"

stamp=$(date -u +%Y%m%dT%H%M%SZ)
work=$(mktemp -d "$STATE_DIR/run.XXXXXX")
secret=$(mktemp -d /dev/shm/21id-backup.XXXXXX)
data=$work/data
mkdir -p "$data/sqlite"

step='MongoDB'
mongo=$(container "$MONGO_CONTAINER")
# The password goes through a file descriptor, not the process list. --oplog: one moment for all.
docker exec "$mongo" sh -c '
password=$(printf %s "$MONGO_INITDB_ROOT_PASSWORD" | sed "s/[\\\\\"]/\\\\&/g")
exec mongodump --quiet --oplog --gzip --archive --username "$MONGO_INITDB_ROOT_USERNAME" \
  --authenticationDatabase admin --config /dev/fd/3 3<<END
password: "$password"
END' >"$data/mongo.archive.gz"
docker exec -i -e COUNT=1 "$mongo" mongosh --quiet --nodb --file /dev/stdin \
  <"$HERE/mongo.js" >"$data/mongo-counts.json"
mongo_image=$(image_of "$mongo")
echo "mongo=$mongo_image" >"$data/images"

for entry in $POSTGRES; do
  name=${entry%%=*} rest=${entry#*=}
  step="Postgres $name"
  pg=$(container "${rest%%:*}") table=${rest#*:}
  docker exec "$pg" sh -c 'exec pg_dump -Fc -U "$POSTGRES_USER" -d "$POSTGRES_DB"' >"$data/$name.pgdump"
  rows=''
  [[ -z $table ]] || rows=$(docker exec "$pg" sh -c \
    'exec psql -XAtq -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select count(*) from $1"' sh "$table")
  echo "$name $table $rows" >>"$data/postgres"
  image=$(image_of "$pg")
  echo "postgres-$name=$image" >>"$data/images"
done

if [[ -n ${LEDGER_CONTAINER:-} ]]; then
  step='deletion ledger'
  docker exec "$(container "$LEDGER_CONTAINER")" .venv/bin/python -m web21.account_deletion ledger \
    >"$data/ledger.json"
fi

step='app databases'
sql_image=$(image_of "$(container "$HOSTING_SQL_CONTAINER")")
echo "hosting=$sql_image" >>"$data/images"
chown 1000:1000 "$data/sqlite"
MOUNTS=(-v "$HOSTING_DB_VOLUME:/db" -v "$data/sqlite:/out")
copied=$(hosting_js "$sql_image" copy /db /out)
log "$copied app databases"
tar -C "$data" -cf - sqlite | zstd -q -3 -o "$data/sqlite.tar.zst"
rm -rf "$data/sqlite"

# Exit 1 of tar: a file changed while it was read. Versions never change, logs are left out.
volume() {
  docker run --rm --network none --user 0 -v "$1:/volume:ro" --entrypoint tar "$mongo_image" \
    -C /volume --exclude='./*/logs*.jsonl' -cf - . || (($? == 1))
}
for name in "$HOSTING_DATA_VOLUME" ${EXTRA_VOLUMES:-}; do
  step="volume $name"
  docker volume inspect "$name" >/dev/null
  volume "$name" | zstd -q -3 -o "$data/volume-$name.tar.zst"
done
echo "$HOSTING_DATA_VOLUME" >"$data/hosting-volume"

step='configuration'
# shellcheck disable=SC2086
tar -C / --exclude=node_modules --exclude=.git -cf - $CONFIG_PATHS | zstd -q -3 -o "$data/config.tar.zst"

step='encryption'
(cd "$data" && sha256sum -- * >SHA256SUMS)
# The second key lives for this run only: the test below opens the very file that is uploaded.
# The kinds of keys cannot be mixed, and age before 1.3 knows only this one and not the option.
age-keygen -pq=false -o "$secret/key" 2>/dev/null || age-keygen -o "$secret/key" 2>/dev/null
file=$work/21id-$stamp.tar.age
tar -C "$data" -cf - . | age -r "$AGE_RECIPIENT" -r "$(age-keygen -y "$secret/key")" -o "$file"
rm -rf "$data"
size=$(stat -c %s "$file")

step='upload'
s3_put "$file" daily
week=$(s3_list weekly | tail -n 1) month=$(s3_list monthly | tail -n 1)
# A new week when the last weekly copy is six and a half days old; a new month by its name.
if [[ -z $week || $(date -u -d '-156 hours' +%Y%m%dT%H%M%SZ) > ${week:5:16} ]]; then s3_put "$file" weekly; fi
if [[ ${month:5:6} != "${stamp:0:6}" ]]; then s3_put "$file" monthly; fi
grep -qxF "$(basename "$file")" <<<"$(s3_list daily)" || die "the uploaded file is not listed"

step='restore test'
"$HERE/verify.sh" "$file" "$secret/key"

step='old backups'
if [[ ${PRUNE:-1} == 1 ]]; then
  for tier in "daily $KEEP_DAILY" "weekly $KEEP_WEEKLY" "monthly $KEEP_MONTHLY"; do
    read -r name keep <<<"$tier"
    ((keep >= 1)) || die "keep at least one $name backup"
    s3_list "$name" | head -n "-$keep" | while read -r old; do
      s3 "/$S3_PREFIX/$name/$old" -X DELETE -o /dev/null
      log "removed $name/$old"
    done
  done
fi

step='finish'
before=$(cut -d' ' -f2 "$STATE_DIR/last-success" 2>/dev/null || echo 0)
mv -f "$file" "$STATE_DIR/latest.tar.age"
echo "$(date +%s) $size" >"$STATE_DIR/last-success"
((size * 2 >= before)) || alert "finished, but the file is less than half of the last one: $size bytes, before $before"
[[ -z ${HEARTBEAT_URL:-} ]] || curl -fsS -o /dev/null --max-time 20 --retry 3 "$HEARTBEAT_URL" || log 'heartbeat failed'
log "done: $stamp, $size bytes"
