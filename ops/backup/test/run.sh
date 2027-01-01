#!/usr/bin/env bash
# The whole way with made-up data: backup, restore test, alerts, retention, real restore.
#   ops/backup/test/run.sh
# Needs Docker only. Everything it makes is named 21idbktest-* and removed at the end.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
name=21idbktest
MONGO=${MONGO_IMAGE:-mongo:7} POSTGRES=${POSTGRES_IMAGE:-postgres:17-alpine} NODE=${NODE_IMAGE:-node:24.24.0-alpine}
clean() {
  docker ps -aq -f "name=^/?$name-" | xargs docker rm -fv >/dev/null 2>&1 || true
  docker volume ls -q -f "name=^$name-" | xargs docker volume rm >/dev/null 2>&1 || true
}
clean
trap clean EXIT
for volume in work db data db2 data2 mongo2; do docker volume create "$name-$volume" >/dev/null; done

# A key file makes Mongo ask for passwords, as in production. The second starts after its restore.
for copy in mongo mongo2; do
  docker create --name "$name-$copy" $([[ $copy == mongo ]] || echo "-v $name-mongo2:/data/db") -e MONGO_INITDB_ROOT_USERNAME=root -e 'MONGO_INITDB_ROOT_PASSWORD=p"a\s'"'"'s: #1' \
    --entrypoint bash "$MONGO" -c 'echo 21idbackuptestkeyfile > /tmp/key; chmod 400 /tmp/key; chown 999 /tmp/key
      exec docker-entrypoint.sh mongod --replSet rs0 --keyFile /tmp/key --bind_ip_all' >/dev/null
  docker run -d --name "$name-pg-$copy" -e POSTGRES_USER=hydra -e POSTGRES_PASSWORD=made-up -e POSTGRES_DB=hydra "$POSTGRES" >/dev/null
done
docker start "$name-mongo" >/dev/null
docker run -d --name "$name-bot" -e BOTAPI_TOKEN=1:made-up -e ADMIN_ID=1 --entrypoint sleep "$NODE" infinity >/dev/null
docker run -d --name "$name-sql" --user 1000:1000 -v "$name-db:/db" --entrypoint sleep "$NODE" infinity >/dev/null
# The path of a volume is the same inside and outside, so the scripts' own mounts work.
state=$(docker volume inspect -f '{{.Mountpoint}}' "$name-work")
docker run -d --name "$name-runner" -v /var/run/docker.sock:/var/run/docker.sock -v "$name-work:$state" \
  -v "$here:/src:ro" --entrypoint sleep "$NODE" infinity >/dev/null
docker exec "$name-runner" apk add -q --no-cache bash docker-cli curl zstd age util-linux coreutils tar openssl python3
docker exec "$name-runner" env STATE="$state" NAME="$name" NODE="$NODE" MONGO="$MONGO" bash /src/test/inside.sh
