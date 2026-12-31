#!/usr/bin/env bash
# Read-only pre-deploy checks. Changes nothing and never prints an env value.
#
#   ./preflight.sh --env auth-api=/path/auth.env --env web-app=/path/web.env \
#                  --env web-app=/path/.telegram.env --env bot=/path/bot.env
#
# Optional variables: DATA_DIR, MIN_DISK_GB, MIN_MEMORY_MB, DOCKER_NETWORK, TRAEFIK_NETWORK,
# APP_HOST, AUTH_HOST, STATUS_HOST, BOT_HOST, DOCS_HOST, ROOMS_HOST, HEALTH_URLS.
set -uo pipefail

DATA_DIR=${DATA_DIR:-/var/lib/docker}
MIN_DISK_GB=${MIN_DISK_GB:-10}
MIN_MEMORY_MB=${MIN_MEMORY_MB:-2048}
DOCKER_NETWORK=${DOCKER_NETWORK:-21id}
APP_HOST=${APP_HOST:-app.21id.uz}
AUTH_HOST=${AUTH_HOST:-auth.21id.uz}
STATUS_HOST=${STATUS_HOST:-status.21id.uz}

failed=0
ok() { printf 'ok    %s\n' "$1"; }
warn() { printf 'warn  %s\n' "$1"; }
fail() { printf 'FAIL  %s\n' "$1"; failed=1; }

# Required env names per service.
required() {
  case $1 in
    auth-api) echo "ENVIRONMENT MONGO_URI MONGO_DB_NAME REDIS_URL AUTH_CHANNEL_SECRET
      SESSION_SECRET HYDRA_ADMIN_URL HYDRA_PUBLIC_URL PORTAL_ORIGIN TRUSTED_PROXIES" ;;
    web-app) echo "MONGO_URI MONGO_DB MINI_KEY WIDGET_KEY BOT_USERNAME TELEGRAM_BOT_ID
      S3_ENDPOINT S3_REGION
      S3_BUCKET AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY REDIS_URL OTP_KEY SMTP_HOST SMTP_LOGIN
      SMTP_PASSWORD SMTP_SENDER" ;;
    bot) echo "BOTAPI_TOKEN ADMIN_ID MONGO_URI MONGO_DB_NAME REDIS_HOST REDIS_PASSWORD
      AUTH_CHANNEL_SECRET S21API_BASE_URL S21API_AUTH_URL S21API_AUTH_REALM S21API_LOGIN
      S21API_PASSWORD TEMPLATES_BASEDIR SMTP_HOST SMTP_PORT SMTP_LOGIN SMTP_PASSWORD
      SMTP_SENDER WEBHOOK_BASE_URL WEBHOOK_SECRET_TOKEN" ;;
    *) return 1 ;;
  esac
}

declare -a services=() files=()
while (($#)); do
  case $1 in
    --env)
      [[ ${2-} == *=* ]] || { echo "--env needs SERVICE=FILE" >&2; exit 2; }
      required "${2%%=*}" >/dev/null || { echo "unknown service: ${2%%=*}" >&2; exit 2; }
      services+=("${2%%=*}")
      files+=("${2#*=}")
      shift 2
      ;;
    *) echo "usage: $0 [--env auth-api|web-app|bot=FILE]..." >&2; exit 2 ;;
  esac
done

# Disk
dir=$DATA_DIR
[[ -d $dir ]] || dir=/
free_kb=$(df -Pk "$dir" | awk 'NR==2 {print $4}')
if ((free_kb / 1048576 >= MIN_DISK_GB)); then
  ok "disk: $((free_kb / 1048576)) GB free on $dir"
else
  fail "disk: $((free_kb / 1048576)) GB free on $dir, need $MIN_DISK_GB"
fi

# Memory
if [[ -r /proc/meminfo ]]; then
  free_mb=$(awk '/^MemAvailable:/ {print int($2 / 1024)}' /proc/meminfo)
  if ((free_mb >= MIN_MEMORY_MB)); then
    ok "memory: $free_mb MB available"
  else
    fail "memory: $free_mb MB available, need $MIN_MEMORY_MB"
  fi
else
  warn "memory: /proc/meminfo not readable, check by hand"
fi

# Docker and networks
if command -v docker >/dev/null && docker info >/dev/null 2>&1; then
  ok "docker: daemon reachable"
  for network in "$DOCKER_NETWORK" ${TRAEFIK_NETWORK:-}; do
    if docker network inspect "$network" >/dev/null 2>&1; then
      ok "network: $network exists"
    else
      fail "network: $network is missing"
    fi
  done
  [[ -n ${TRAEFIK_NETWORK:-} ]] || warn "network: set TRAEFIK_NETWORK to check the proxy network"
else
  fail "docker: daemon not reachable"
fi

# Env names: present with a non-empty value. Values are never read into output.
if ((${#services[@]} == 0)); then
  warn "env: no --env file given, names not checked"
fi
for service in auth-api web-app bot; do
  given=()
  for i in "${!services[@]}"; do
    [[ ${services[i]} == "$service" ]] && given+=("${files[i]}")
  done
  ((${#given[@]})) || continue
  for file in "${given[@]}"; do
    [[ -r $file ]] || fail "env: $service file is not readable: $file"
  done
  missing=()
  for name in $(required "$service"); do
    grep -Eqs "^[[:space:]]*(export[[:space:]]+)?${name}=[\"']?[^\"'[:space:]#]" "${given[@]}" ||
      missing+=("$name")
  done
  if ((${#missing[@]})); then
    fail "env: $service is missing ${missing[*]}"
  else
    ok "env: $service has all required names"
  fi
done

# DNS
for host in "$APP_HOST" "$AUTH_HOST" "$STATUS_HOST" ${BOT_HOST:-} ${DOCS_HOST:-} ${ROOMS_HOST:-}; do
  if getent hosts "$host" >/dev/null 2>&1; then
    ok "dns: $host resolves"
  else
    fail "dns: $host does not resolve"
  fi
done

# Health URLs (GET only). Override the list with HEALTH_URLS, space separated.
urls=${HEALTH_URLS:-"https://$APP_HOST/ https://$APP_HOST/api/config https://$AUTH_HOST/.well-known/openid-configuration"}
for url in $urls; do
  code=$(curl -sS -o /dev/null -m 10 -w '%{http_code}' "$url" 2>/dev/null)
  if [[ $code == 200 ]]; then
    ok "health: $url"
  else
    fail "health: $url returned ${code:-no response}"
  fi
done

exit "$failed"
