# shellcheck shell=bash
# Shared by the backup scripts; sourced, never run.
set -Eeuo pipefail
umask 077
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }
die() { log "error: $*"; exit 1; }

load_config() {
  local file=${BACKUP_CONFIG:-/etc/21id-backup/backup.env}
  [[ -r $file ]] || die "no settings in $file"
  [[ $(stat -c '%u %a' "$file") == '0 600' ]] || die "$file must belong to root with mode 600"
  # shellcheck disable=SC1090
  source "$file"
  : "${STATE_DIR:?}"
  mkdir -p "$STATE_DIR"
}

# The running container whose name starts with $1.
container() {
  local id
  id=$(docker ps -q --no-trunc -f "name=^/?$1" | head -n 1)
  [[ -n $id ]] || die "container $1 is not running"
  printf '%s' "$id"
}

image_of() { docker inspect -f '{{.Image}}' "$1"; }

# One environment value of a container, also of a stopped one.
container_env() {
  docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$1" | sed -n "s/^$2=//p" | head -n 1
}

# Secrets reach curl on stdin, so they never show in the process list.
curl_quote() { printf '%s' "$1" | sed 's/[\\"]/\\&/g'; }

alert() {
  log "ALERT: $1"
  local id token chat
  id=$(docker ps -aq -f "name=^/?${ALERT_CONTAINER:-}" | head -n 1) || true
  [[ -n ${ALERT_CONTAINER:-} && -n $id ]] || { log "no bot container: the alert was not sent"; return 0; }
  token=$(container_env "$id" BOTAPI_TOKEN)
  chat=$(container_env "$id" ADMIN_ID)
  printf 'url = "%s/bot%s/sendMessage"\n' "${TELEGRAM_API:-https://api.telegram.org}" "$(curl_quote "$token")" |
    curl -sS -f -o /dev/null --max-time 20 --retry 3 -K - \
      --data-urlencode "chat_id=$chat" --data-urlencode "text=21ID backup: $1" ||
    log "the alert could not be sent"
}

# s3 PATH_AND_QUERY [curl options]
s3() {
  local path=$1
  shift
  printf 'user = "%s:%s"\n' "$(curl_quote "$S3_KEY_ID")" "$(curl_quote "$S3_SECRET")" |
    curl -sS -f --retry 3 --connect-timeout 20 --max-time 3600 -K - \
      --aws-sigv4 "aws:amz:$S3_REGION:s3" "$@" "${S3_ENDPOINT%/}/$S3_BUCKET$path"
}

# Names in a tier, oldest first. Only our own names count.
s3_list() {
  s3 "?list-type=2&prefix=${S3_PREFIX//\//%2F}%2F$1%2F" |
    grep -oE "<Key>$S3_PREFIX/$1/21id-[0-9]{8}T[0-9]{6}Z\.tar\.age</Key>" |
    sed -E 's#.*/([^/]+)</Key>#\1#' | sort || true
}

s3_put() {
  s3 "/$S3_PREFIX/$2/$(basename "$1")" -T "$1" -o /dev/null \
    -H "Content-MD5: $(openssl md5 -binary "$1" | base64)" -H 'Content-Type: application/octet-stream'
}

# The same interpreter check for the host's image (bun) and a test image (node).
hosting_js() {
  local image=$1
  shift
  docker run --rm --network none --cap-drop ALL --security-opt no-new-privileges --memory 384m \
    --user 1000:1000 -v "$HERE/hosting.mjs:/hosting.mjs:ro" "${MOUNTS[@]}" --entrypoint sh "$image" \
    -c 'exec "$(command -v bun || command -v node)" /hosting.mjs "$@"' sh "$@"
}

# wait_for CONTAINER COMMAND...
wait_for() {
  local id=$1
  shift
  for _ in {1..60}; do
    if docker exec "$id" "$@" >/dev/null 2>&1; then return; fi
    sleep 1
  done
  die 'the database did not start'
}

# mongo_load IMAGE DIR [docker options]: a MongoDB without passwords and network, filled from the
# backup in DIR and compared with it. Sets `loaded`. A server that asks for passwords cannot be
# filled this way: restoring its users ends the session that replays the last changes.
mongo_load() {
  local image=$1 dir=$2 result
  shift 2
  loaded=$(docker run -d --network none --memory 768m -v "$dir:/backup:ro" -v "$HERE/mongo.js:/mongo.js:ro" \
    "$@" "$image" mongod --bind_ip 127.0.0.1 --wiredTigerCacheSizeGB 0.25)
  wait_for "$loaded" mongosh --quiet --eval 'db.runCommand({ping: 1})'
  docker exec "$loaded" mongorestore --quiet --stopOnError --gzip --oplogReplay --archive=/backup/mongo.archive.gz
  # A substitution inside an argument would hide the failure, so the result is kept first.
  result=$(docker exec "$loaded" mongosh --quiet --nodb --file /mongo.js) || die "MongoDB: $result"
  log "MongoDB: $result"
}
