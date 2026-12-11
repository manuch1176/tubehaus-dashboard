#!/usr/bin/env bash
# Gets a new VPN address (for example when YouTube has blocked the current one): restarts the VPN
# container (Gluetun) and then everything that shares its network. Nothing is pulled or rebuilt.
#
#   ./new-vpn-ip.sh
#
# TubeHaus's folder is looked for next to this one. Another place:  TUBEHAUS_DIR=/path ./new-vpn-ip.sh
#
# Why the rest must follow: tubehaus and bgutil run inside Gluetun's network, which is made again when
# it restarts (they keep the old, dead one), and caddy's link to it is fixed when caddy starts. Without
# this the site answers 502. The dashboard's helpers (ipcheck, doctor) share that network too.
# Gluetun picks a server of your region at random, so the new address can be the same as the old one.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TUBEHAUS_DIR="${TUBEHAUS_DIR:-$HERE/../tubehaus}"
WAIT="${WAIT_SECONDS:-180}"

say() { printf '\n==> %s\n' "$*"; }
warn() { printf '!! %s\n' "$*" >&2; }
has_service() { docker compose config --services 2>/dev/null | grep -qx "$1"; }
container_of() { docker compose ps -q "$1" 2>/dev/null | head -n1; }

# the address Gluetun logged last, with its place; the log is read from $2 on, when given
vpn_address() {
    local id="$1" since="${2:-}"
    if [ -n "$since" ]; then
        docker logs --since "$since" "$id" 2>&1
    else
        docker logs --tail 300 "$id" 2>&1
    fi | sed -n 's/.*Public IP address is \([^ ]*\) (\(.*\) - source.*/\1 (\2)/p' | tail -n1
}

# waits until the container of a service is healthy (or running, if it has no health check)
wait_ready() {
    local service="$1" id state end=$((SECONDS + WAIT))
    id="$(container_of "$service")"
    [ -n "$id" ] || { warn "$service has no container"; return 1; }
    while [ "$SECONDS" -lt "$end" ]; do
        state="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null)"
        case "$state" in healthy | running) echo "$service: $state"; return 0 ;; esac
        sleep 3
    done
    warn "$service is not ready after ${WAIT}s (last state: ${state:-unknown})"
    return 1
}

new_address() {
    cd "$TUBEHAUS_DIR" || { warn "TubeHaus folder not found: $TUBEHAUS_DIR"; return 1; }
    has_service gluetun || { warn "no gluetun service in $(pwd): nothing to restart"; return 1; }
    say "TubeHaus: $(pwd)"
    local id old new since end
    id="$(container_of gluetun)"
    [ -n "$id" ] || { warn "gluetun is not created yet: run ./update.sh first"; return 1; }
    old="$(vpn_address "$id")"
    echo "address now: ${old:-unknown}"

    since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    docker compose restart gluetun || { warn "gluetun did not restart"; return 1; }
    say "Waiting for the new VPN connection"
    end=$((SECONDS + WAIT))
    new=""
    while [ "$SECONDS" -lt "$end" ] && [ -z "$new" ]; do
        sleep 3
        new="$(vpn_address "$id" "$since")"
    done
    [ -n "$new" ] || warn "Gluetun has not logged a new address yet (docker logs $id)"
    wait_ready gluetun

    say "Restarting what shares its network"
    local follow=() s
    for s in tubehaus bgutil caddy; do
        has_service "$s" && follow+=("$s")
    done
    docker compose up -d --force-recreate "${follow[@]}" || warn "some containers did not start"
    has_service tubehaus && wait_ready tubehaus
    NEW_ADDRESS="${new:-unknown}"
    OLD_ADDRESS="${old:-unknown}"
}

restart_helpers() {
    cd "$HERE" || return 1
    say "Dashboard: $(pwd)"
    local helpers=() s
    for s in ipcheck doctor; do
        has_service "$s" && helpers+=("$s")
    done
    if [ "${#helpers[@]}" -eq 0 ]; then
        echo "no helper containers are enabled"
        return 0
    fi
    docker compose up -d --force-recreate "${helpers[@]}" || warn "the helpers did not start"
}

main() {
    command -v docker > /dev/null || { warn "docker is not installed"; return 1; }
    new_address || return 1
    restart_helpers
    say "Done"
    echo "before: $OLD_ADDRESS"
    echo "now:    $NEW_ADDRESS"
    [ "$OLD_ADDRESS" = "$NEW_ADDRESS" ] && echo "Same address again: run it once more for another server."
    return 0
}

main "$@"
