#!/usr/bin/env bash
# Build the Docker image and check that what it starts is a working RunRail.
#
#   scripts/check_image.sh            # builds runrail:check, runs it, removes it
#
# CI runs this on every pull request. It is the only thing that builds the
# image before a release, and it checks what a person following the guide
# relies on: the interface is in the image, RunRail runs as an ordinary user,
# nothing answers before sign-in, `runrail token` gets you in, a task runs
# without RunRail's own credentials, and Docker's health check agrees.
#
# Needs docker and curl. Uses port 8787 on this machine.
set -euo pipefail

image=runrail:check
name=runrail-check-$$
port=8787
base="http://127.0.0.1:$port"

say() { printf '== %s\n' "$*"; }
fail() { printf 'FAILED: %s\n' "$*" >&2; docker logs "$name" 2>&1 | tail -40 >&2 || true; exit 1; }
cleanup() { docker rm -f "$name" > /dev/null 2>&1 || true; docker volume rm "$name" > /dev/null 2>&1 || true; }
trap cleanup EXIT

cd "$(dirname "$0")/.."

say "build"
docker build --quiet --tag "$image" . > /dev/null

say "start"
docker run --detach --name "$name" --publish "127.0.0.1:$port:8080" --volume "$name:/data" "$image" > /dev/null
for _ in $(seq 60); do
  curl -fs "$base/api/health" > /dev/null && break
  sleep 1
done
curl -fs "$base/api/health" > /dev/null || fail "RunRail did not answer on $base"

say "runs as an ordinary user"
uid=$(docker exec "$name" id -u)
[ "$uid" != 0 ] || fail "the container runs as root"

say "the interface is in the image"
curl -fsS "$base/" | grep -q 'id="root"' || fail "the page at / is not the built interface"

say "nothing answers before sign-in"
code=$(curl -s -o /dev/null -w '%{http_code}' "$base/api/workflows")
[ "$code" = 401 ] || fail "GET /api/workflows without a token answered $code, expected 401"

say "the sign-in link is not in the logs"
if docker logs "$name" 2>&1 | grep -q 'token=rr_'; then fail "the container's log holds the sign-in token"; fi

say "runrail token signs in"
token=$(docker exec "$name" runrail token --plain | tr -d '\r\n')
auth="Authorization: Bearer $token"
curl -fsS "$base/api/workflows" -H "$auth" > /dev/null || fail "the owner's token was refused"

say "a task runs, without RunRail's own credentials"
docker exec -i "$name" sh -c 'cat > /tmp/check.yml' <<'YAML'
workflows:
  - name: image-check
    tasks:
      - name: whoami
        task_type: shell
        command: echo "uid=$(id -u) token=${RUNRAIL_TOKEN:-none} home=${RUNRAIL_HOME:-none}"
YAML
docker exec "$name" runrail apply /tmp/check.yml > /dev/null
workflow=$(curl -fsS "$base/api/workflows" -H "$auth" | python3 -c "import sys,json;print(next(w['id'] for w in json.load(sys.stdin) if w['name']=='image-check'))")
run=$(curl -fsS -X POST "$base/api/workflows/$workflow/run" -H "$auth" -H 'Content-Type: application/json' -d '{"parameters": {}}' | python3 -c "import sys,json;print(json.load(sys.stdin)['id'])")
status=queued
for _ in $(seq 60); do
  status=$(curl -fsS "$base/api/runs/$run" -H "$auth" | python3 -c "import sys,json;print(json.load(sys.stdin)['status'])")
  case "$status" in success|failed|cancelled) break ;; esac
  sleep 1
done
[ "$status" = success ] || fail "the run ended $status"
task_run=$(curl -fsS "$base/api/runs/$run" -H "$auth" | python3 -c "import sys,json;print(json.load(sys.stdin)['task_runs'][0]['id'])")
output=$(curl -fsS "$base/api/task-runs/$task_run/stdout" -H "$auth")
[ "$output" = "uid=$uid token=none home=none" ] || fail "the task printed: $output"

say "Docker's health check agrees"
health=starting
for _ in $(seq 45); do
  health=$(docker inspect --format '{{.State.Health.Status}}' "$name")
  [ "$health" = healthy ] && break
  sleep 1
done
[ "$health" = healthy ] || fail "health status is $health"

say "ok"
