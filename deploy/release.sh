#!/usr/bin/env bash
# Runs on the server: builds one version and switches to it. If it does not become healthy, the previous one returns.
#   release.sh <version> <host name>
set -euo pipefail
version=$1
site=$2
root=/opt/fuelroute
new="$root/releases/$version"
cd "$root"

# Secrets are made here once and never leave the server.
if [ ! -f .env ]; then
  (
    umask 077
    {
      echo "DJANGO_SECRET_KEY=$(openssl rand -hex 48)"
      echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
    } > .env
  )
fi

# A name made from an address may belong to someone else one day, so browsers must not insist on HTTPS for a year.
case $site in
  *.sslip.io) export SECURE_HSTS_SECONDS=86400 ;;
esac

compose() { # <release folder> <arguments...>
  local folder=$1
  shift
  APP_VERSION=$(basename "$folder") SITE_ADDRESS=$site \
    docker compose --env-file "$root/.env" -f "$folder/deploy/docker-compose.prod.yml" "$@"
}

docker build --quiet --target runtime --tag "fuelroute-api:$version" "$new"

previous=$(readlink current || true)
if ! compose "$new" up -d --quiet-pull --wait --wait-timeout 180 --remove-orphans; then
  compose "$new" logs --tail 40 migrate api caddy || true
  if [ -n "$previous" ] && [ "$previous" != "$new" ]; then
    echo "Version $version did not become healthy. Going back to $(basename "$previous")." >&2
    compose "$previous" up -d --quiet-pull --wait --wait-timeout 180 --remove-orphans
  fi
  exit 1
fi
ln -sfn "$new" current

# Keep this version and the previous one.
for folder in releases/*/; do
  name=$(basename "$folder")
  if [ "$name" != "$version" ] && [ "$name" != "$(basename "${previous:-none}")" ]; then
    rm -rf "releases/$name"
    docker image rm "fuelroute-api:$name" > /dev/null 2>&1 || true
  fi
done
docker image prune --force > /dev/null
docker builder prune --force --max-used-space 3GB > /dev/null 2>&1 || true
echo "Version $version is running."
