#!/usr/bin/env bash
# The test itself; run.sh starts it in the runner container.
set -euo pipefail
base=$STATE N=$NAME
S=$base/scripts
cp -R /src "$S"
ok() { printf 'ok    %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; exit 1; }
refused() { if "$@" >"$base/out" 2>&1; then fail "was not refused: $*"; fi; }

echo '== made-up data'
mongo() { docker exec -i "$1" mongosh --quiet --nodb --eval '
  const mongo = new Mongo("mongodb://root:" + encodeURIComponent(process.env.MONGO_INITDB_ROOT_PASSWORD) + "@127.0.0.1/admin?directConnection=true");
  const live = mongo.getDB("live");'"$2"; }
start_set() {
  local copy=$1
  for _ in {1..60}; do mongo "$N-$copy" 'mongo.getDB("admin").runCommand({ping: 1})' >/dev/null 2>&1 && break; sleep 1; done
  # The image starts a first server for its own setup; this waits for the real one.
  for _ in {1..30}; do
    mongo "$N-$copy" 'try { rs.status() } catch { mongo.getDB("admin").adminCommand({replSetInitiate: {_id: "rs0", members: [{_id: 0, host: "127.0.0.1:27017"}]}}) }' >/dev/null 2>&1 || true
    mongo "$N-$copy" 'if (!mongo.getDB("admin").hello().isWritablePrimary) quit(1)' >/dev/null 2>&1 && return
    sleep 1
  done
  fail "$copy did not start"
}
start_set mongo
mongo "$N-mongo" '
  live.user.insertMany(Array.from({length: 500}, (_, i) => ({nickname: "made" + i})));
  live.user.createIndex({nickname: 1}, {unique: true});
  live.web_apps.insertMany([{_id: "a"}, {_id: "b"}]);
  live.sessions.insertOne({at: new Date()}); live.sessions.createIndex({at: 1}, {expireAfterSeconds: 60});
  mongo.getDB("admin").createUser({user: "portal", pwd: "made-up", roles: [{role: "readWrite", db: "live"}]});' >/dev/null
for copy in mongo mongo2; do
  for _ in {1..60}; do docker exec "$N-pg-$copy" psql -h 127.0.0.1 -U hydra -c 'select 1' >/dev/null 2>&1 && break; sleep 1; done
done
docker exec "$N-pg-mongo" psql -q -U hydra -c "create table hydra_client as select generate_series(1, 11) as id"
app=11111111-1111-4111-8111-111111111111
docker run --rm --user 0 -v "$N-db:/db" -v "$N-data:/data" "$NODE" sh -c "
  mkdir -p /db/$app /data/$app/versions/1 /data/_erased
  echo '{}' > /data/$app/versions/1/manifest.json; echo 'a student wrote' > /data/$app/logs.jsonl
  echo '{\"active\":1,\"last\":1,\"versions\":[{\"version\":1}]}' > /data/$app/state.json
  chown -R 1000:1000 /db /data; chmod 700 /db /data"
# An open writer: its newest rows are only in the write-ahead log.
docker exec -d "$N-sql" node -e "
  const db = new (require('node:sqlite').DatabaseSync)('/db/$app/db.sqlite');
  db.exec('PRAGMA journal_mode=WAL; PRAGMA wal_autocheckpoint=0; CREATE TABLE t (x); INSERT INTO t VALUES (1), (2), (3)');
  setInterval(() => {}, 1000)"
mkdir -p "$base/s3" /etc/21id-backup /opt/conf
echo 'SECRET=made-up' >/opt/conf/.env
python3 "$S/test/stub.py" "$base/s3" &
trap 'kill %1' EXIT
age-keygen -pq=false -o "$base/user.key" 2>/dev/null

sed -e "s#^AGE_RECIPIENT=.*#AGE_RECIPIENT='$(age-keygen -y "$base/user.key")'#" \
  -e "s#^S3_ENDPOINT=.*#S3_ENDPOINT='http://127.0.0.1:9000'#" -e "s#^S3_BUCKET=.*#S3_BUCKET='backups'#" \
  -e "s#^S3_KEY_ID=.*#S3_KEY_ID='test-key'#" -e "s#^S3_SECRET=.*#S3_SECRET='test\"secret+/='#" \
  -e "s#^MONGO_CONTAINER=.*#MONGO_CONTAINER='$N-mongo\$'#" \
  -e "s#^POSTGRES=.*#POSTGRES='hydra=$N-pg-mongo\$:hydra_client'#" -e "s#^LEDGER_CONTAINER=.*#LEDGER_CONTAINER=''#" \
  -e "s#^HOSTING_SQL_CONTAINER=.*#HOSTING_SQL_CONTAINER='$N-sql'#" -e "s#^HOSTING_DB_VOLUME=.*#HOSTING_DB_VOLUME='$N-db'#" \
  -e "s#^HOSTING_DATA_VOLUME=.*#HOSTING_DATA_VOLUME='$N-data'#" -e "s#^EXTRA_VOLUMES=.*#EXTRA_VOLUMES=''#" \
  -e "s#^CONFIG_PATHS=.*#CONFIG_PATHS='opt/conf'#" -e "s#^ALERT_CONTAINER=.*#ALERT_CONTAINER='$N-bot'#" \
  -e "s#^STATE_DIR=.*#STATE_DIR='$base/state'#" -e "s#^MIN_FREE_GB=.*#MIN_FREE_GB=1#" \
  "$S/backup.env.example" >/etc/21id-backup/backup.env
chmod 600 /etc/21id-backup/backup.env
export TELEGRAM_API=http://127.0.0.1:9000
alerts() { cat "$base/s3/alerts" 2>/dev/null || true; }
stored() { ls "$base/s3/backups/21id/$1" 2>/dev/null | wc -l; }

echo '== backup'
refused "$S/check.sh"
grep -q 'no complete backup' <<<"$(alerts)" || fail 'no alert without a backup'
ok 'a missing backup is reported'
"$S/backup.sh"
[[ $(stored daily) == 1 && $(stored weekly) == 1 && $(stored monthly) == 1 ]] || fail 'not in all three places'
ok 'uploaded with a valid signature: daily, weekly, monthly'
"$S/check.sh"
[[ -z $(ls -d "$base"/state/run.* /dev/shm/21id-backup.* 2>/dev/null) ]] || fail 'plain data was left behind'
[[ -z $(docker ps -aq -f 'network=none') ]] || fail 'a test container was left behind'
ok 'nothing readable is left behind'
file=$(ls "$base"/s3/backups/21id/daily/*)
! grep -aq made "$file" || fail 'the file is readable'
age-keygen -pq=false -o "$base/other.key" 2>/dev/null
refused "$S/verify.sh" "$file" "$base/other.key"
ok 'another key does not open it'
"$S/verify.sh" "$file" "$base/user.key"
ok "the user's own key does"

echo '== retention'
for day in 01 02 03 04 05 06 07 08 09; do cp "$file" "$base/s3/backups/21id/daily/21id-202501${day}T000000Z.tar.age"; done
echo keep >"$base/s3/backups/21id/daily/somebody-elses-file"
sleep 1
"$S/backup.sh" 2>/dev/null
[[ $(stored daily) == 8 && $(stored weekly) == 1 && $(stored monthly) == 1 ]] || fail "retention: $(stored daily) $(stored weekly) $(stored monthly)"
[[ -e $base/s3/backups/21id/daily/somebody-elses-file ]] || fail 'removed a file that is not ours'
ok 'seven daily files stay, no second weekly or monthly one, other files untouched'

echo '== failures'
echo "1000 1" >"$base/state/last-success"
refused "$S/check.sh"
grep -q 'hours old' <<<"$(alerts | tail -n 1)" || fail 'no alert for an old backup'
ok 'an old backup is reported'
before=$(stored daily)
touch "$base/s3/broken"
refused "$S/backup.sh"
rm "$base/s3/broken"
grep -q 'FAILED at "upload"' <<<"$(alerts | tail -n 1)" || fail 'no alert for a failed upload'
[[ $(stored daily) == "$before" && $(cat "$base/state/last-success") == '1000 1' ]] || fail 'a failed run counted as a success'
ok 'a failed upload is reported and removes nothing'
"$S/restore.sh" open "$file" "$base/user.key" "$base/open"
# A dump that lost its data must not pass: rebuild the file with other counts.
mkdir "$base/bad" && cp -R "$base/open/." "$base/bad" && sed -i 's/"web_apps":2/"web_apps":9/' "$base/bad/mongo-counts.json"
(cd "$base/bad" && rm SHA256SUMS && sha256sum -- * >SHA256SUMS && tar -cf - . | age -r "$(age-keygen -y "$base/user.key")" -o "$base/bad.age")
refused "$S/verify.sh" "$base/bad.age" "$base/user.key"
grep -q 'web_apps: 2 rows restored, 9 expected' "$base/out" || fail 'the wrong reason'
ok 'a dump with missing rows fails the restore test'

mkdir "$base/torn" && zstd -dc "$base/open/sqlite.tar.zst" | tar -C "$base/torn" -xf -
printf 'garbage garbage garbage' | dd of="$base/torn/sqlite/$app/db.sqlite" bs=1 seek=4096 conv=notrunc 2>/dev/null
rm -r "$base/bad" && cp -R "$base/open" "$base/bad" && rm "$base/bad/sqlite.tar.zst" "$base/bad/SHA256SUMS"
tar -C "$base/torn" -cf - sqlite | zstd -q -o "$base/bad/sqlite.tar.zst"
(cd "$base/bad" && sha256sum -- * >SHA256SUMS && tar -cf - . | age -r "$(age-keygen -y "$base/user.key")" -o "$base/torn.age")
refused "$S/verify.sh" "$base/torn.age" "$base/user.key"
grep -q 'is damaged\|malformed' "$base/out" || fail 'the wrong reason'
ok 'a damaged app database fails the restore test'

echo '== restore into empty services'
refused "$S/restore.sh" mongo "$base/open" "$(docker inspect -f '{{(index .Mounts 0).Name}}' "$N-mongo")"
"$S/restore.sh" mongo "$base/open" "$N-mongo2"
docker start "$N-mongo2" >/dev/null
start_set mongo2
mongo "$N-mongo2" 'if (live.user.countDocuments() !== 500 || live.user.getIndexes().length !== 2 || !mongo.getDB("admin").getUser("portal")) quit(1)' || fail 'Mongo'
docker stop "$N-mongo2" >/dev/null
refused "$S/restore.sh" mongo "$base/open" "$N-mongo2"
REPLACE=yes "$S/restore.sh" mongo "$base/open" "$N-mongo2"
ok 'MongoDB with indexes, users and passwords; volumes in use or with data are refused'
"$S/restore.sh" postgres "$base/open" hydra "$N-pg-mongo2"
[[ $(docker exec "$N-pg-mongo2" psql -XAtq -U hydra -c 'select count(*) from hydra_client') == 11 ]] || fail 'Postgres'
refused "$S/restore.sh" postgres "$base/open" hydra "$N-pg-mongo2"
ok 'Postgres; a second time is refused'
refused "$S/restore.sh" hosting "$base/open" "$N-db" "$N-data"
echo "$app" >"$base/erased"
"$S/restore.sh" hosting "$base/open" "$N-db2" "$N-data2" "$base/erased"
docker run --rm --user 1000:1000 -v "$N-db2:/db" -v "$N-data2:/data" "$NODE" sh -c "
  node -e \"const r = new (require('node:sqlite').DatabaseSync)('/db/$app/db.sqlite').prepare('select count(*) n from t').get(); process.exit(r.n === 3 ? 0 : 1)\" &&
  [ -e /data/_erased/$app.pending ] && [ ! -e /data/$app/logs.jsonl ] && [ -w /data ]" || fail 'hosting'
ok 'app databases with rows that were only in the log file; erased apps are marked; volumes in use are refused'
"$S/restore.sh" config "$base/open" "$base/config"
grep -q SECRET "$base/config/opt/conf/.env" || fail 'configuration'
ok 'configuration'
echo 'all passed'
