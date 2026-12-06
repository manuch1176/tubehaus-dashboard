#!/usr/bin/env bash
# Updates TubeHaus and then this dashboard, in an order that works with a VPN container (Gluetun) and
# the helper containers that join TubeHaus's network.
#
#   ./update.sh
#
# TubeHaus's folder is looked for next to this one. Another place:  TUBEHAUS_DIR=/path ./update.sh
#
# Steps: pull the code and images; start the VPN container first and wait until it is healthy (a container
# linked to it cannot start before); start the rest; recreate caddy (its link points at the VPN container
# as it was when caddy was created); update this dashboard; recreate the helpers that share TubeHaus's network.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TUBEHAUS_DIR="${TUBEHAUS_DIR:-$HERE/../tubehaus}"
WAIT="${WAIT_SECONDS:-180}"

say() { printf '\n==> %s\n' "$*"; }
warn() { printf '!! %s\n' "$*" >&2; }
has_service() { docker compose config --services 2>/dev/null | grep -qx "$1"; }

# waits until the container of a service is healthy (or running, if it has no health check)
wait_ready() {
    local service="$1" id state end=$((SECONDS + WAIT))
    id="$(docker compose ps -q "$service" 2>/dev/null | head -n1)"
    [ -n "$id" ] || { warn "$service has no container"; return 1; }
    while [ "$SECONDS" -lt "$end" ]; do
        state="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null)"
        case "$state" in healthy | running) echo "$service: $state"; return 0 ;; esac
        sleep 3
    done
    warn "$service is not ready after ${WAIT}s (last state: ${state:-unknown})"
    return 1
}

update_tubehaus() {
    cd "$TUBEHAUS_DIR" || { warn "TubeHaus folder not found: $TUBEHAUS_DIR"; return 1; }
    say "TubeHaus: $(pwd)"
    if [ -d .git ]; then
        git pull --ff-only || warn "git pull did not work; going on with the files as they are"
    fi
    docker compose pull || warn "pulling the images failed; going on"

    # the VPN container first: whatever is attached to it needs it running
    if has_service gluetun; then
        docker compose up -d --remove-orphans gluetun || warn "gluetun did not start"
        wait_ready gluetun
    fi
    docker compose up -d --remove-orphans || warn "some containers did not start; trying caddy again below"
    if has_service caddy; then
        docker compose up -d --force-recreate caddy || warn "caddy did not start"
    fi
    has_service tubehaus && wait_ready tubehaus
    docker compose ps
}

update_dashboard() {
    cd "$HERE" || return 1
    say "Dashboard: $(pwd)"
    git pull --ff-only || warn "git pull did not work; going on with the files as they are"
    docker compose up -d --build --remove-orphans || { warn "the dashboard did not start"; return 1; }

    # the helpers join TubeHaus's network: after it was recreated they must be recreated too
    local helpers=() s
    for s in ipcheck doctor; do
        has_service "$s" && helpers+=("$s")
    done
    if [ "${#helpers[@]}" -gt 0 ]; then
        docker compose up -d --force-recreate "${helpers[@]}" || warn "the helpers did not start"
    fi
    docker compose ps
}

main() {
    command -v docker > /dev/null || { warn "docker is not installed"; return 1; }
    update_tubehaus
    update_dashboard
    say "Done"
}

# the whole script is read before it runs, so the git pull above may replace this very file safely
{ main "$@"; exit $?; }
