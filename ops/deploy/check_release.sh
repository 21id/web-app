#!/usr/bin/env bash
# Stop a release when the new image needs a Mongo action its database user lacks. Read-only.
#
#   ./ops/deploy/check_release.sh web|bot NEW_IMAGE RUNNING_CONTAINER
#
# The new image must already be on the Docker host, and the running container gives it the
# Mongo settings and the network. From another machine, set REMOTE to a command that runs its
# argument in a root shell on the host and passes stdin through.
set -euo pipefail

[[ $# == 3 ]] || { echo "usage: $0 web|bot NEW_IMAGE RUNNING_CONTAINER" >&2; exit 2; }
service=$1
case $service in
  web) python=.venv/bin/python source=web21 ;;
  bot) python=python3 source=app ;;
  *) echo "unknown service: $service" >&2; exit 2 ;;
esac
image=$(printf %q "$2") container=$(printf %q "$3")

# The Mongo URI stays on the host: it is passed by environment name, never as an argument.
command="set -euo pipefail
settings=\$(docker inspect -f '{{range .Config.Env}}{{println .}}{{end}}' $container)
while IFS= read -r line; do
  [[ \$line =~ ^MONGO_(URI|DB|DB_NAME)= ]] && export \"\$line\"
done <<<\"\$settings\"
docker run --rm -i --network container:$container -e MONGO_URI -e MONGO_DB -e MONGO_DB_NAME \\
  $image $python - $service $source"

script="$(dirname "$0")/check_mongo_role.py"
if [[ -n ${REMOTE-} ]]; then
  "$REMOTE" "$command" <"$script"
else
  bash -c "$command" <"$script"
fi
