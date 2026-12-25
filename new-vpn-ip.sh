#!/usr/bin/env bash
# Gets a new VPN address (for example when YouTube has blocked the current one): makes the VPN
# container (Gluetun) again and then everything that shares its network. Nothing is pulled or rebuilt.
#
#   ./new-vpn-ip.sh
#
# TubeHaus's folder is looked for next to this one. Another place:  TUBEHAUS_DIR=/path ./new-vpn-ip.sh
#
# Why the rest must follow: tubehaus and bgutil run inside Gluetun's network, which is made again when
# it restarts (they keep the old, dead one), and caddy's link to it is fixed when caddy starts. Without
# this the site answers 502. The dashboard's helpers (ipcheck, doctor) share that network too.
# Gluetun picks a server of your region at random, so the new address can be the same as the old one.
# Gluetun is created again, not just restarted: a changed country or region (SERVER_REGIONS,
# SERVER_COUNTRIES, ...) in .env or the override file only counts for a container made after the change.
# If Gluetun picks the address it had before, it is made again, up to NEW_IP_TRIES (3) times.
# The last lines show the address Cloudflare sees from inside TubeHaus, which is the one that is used.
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

# the address Cloudflare sees from inside a container, with its country; $2 is a proxy URL, or empty
# for the container's own connection. Prints nothing when there is no answer.
seen_by_cloudflare() {
    docker exec "$1" python3 -c "import sys, urllib.request as u
p = sys.argv[1]
o = u.build_opener(u.ProxyHandler({'https': p} if p else {}))
d = dict(l.split('=', 1) for l in o.open('https://www.cloudflare.com/cdn-cgi/trace', timeout=8).read().decode().split() if '=' in l)
print(d['ip'], '(' + d.get('loc', '?') + ')')" "${2:-}" 2> /dev/null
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
    local id old new since end try=1 tries="${NEW_IP_TRIES:-3}"
    id="$(container_of gluetun)"
    [ -n "$id" ] || { warn "gluetun is not created yet: run ./update.sh first"; return 1; }
    old="$(vpn_address "$id")"
    echo "address now: ${old:-unknown}"

    # Gluetun picks a server of the region at random, and may pick the same one again: if the address is
    # the same, it is made again (up to NEW_IP_TRIES times, 3 by default) before anything else is restarted
    while :; do
        since="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
        docker compose up -d --force-recreate gluetun || { warn "gluetun did not start"; return 1; }
        id="$(container_of gluetun)"
        say "Waiting for the new VPN connection"
        end=$((SECONDS + WAIT))
        new=""
        while [ "$SECONDS" -lt "$end" ] && [ -z "$new" ]; do
            sleep 3
            new="$(vpn_address "$id" "$since")"
        done
        [ -n "$new" ] || warn "Gluetun has not logged a new address yet (docker logs $id)"
        # only the address counts, not the place after it
        [ -z "$new" ] || [ "${new%% *}" != "${old%% *}" ] && break
        [ "$try" -lt "$tries" ] || break
        say "Same address again (try $try of $tries): another server"
        try=$((try + 1))
    done
    wait_ready gluetun

    say "Restarting what shares its network"
    local follow=() s
    for s in tubehaus bgutil caddy; do
        has_service "$s" && follow+=("$s")
    done
    docker compose up -d --force-recreate "${follow[@]}" || warn "some containers did not start"
    has_service tubehaus && wait_ready tubehaus
    NEW_ADDRESS="${new:-unknown}"
    NEW_IP_TRIES_USED="$try"
    OLD_ADDRESS="${old:-unknown}"
    SEEN_DIRECT="" SEEN_WARP=""
    local tid
    tid="$(container_of tubehaus)"
    if [ -n "$tid" ]; then
        say "Checking what Cloudflare sees from inside TubeHaus"
        end=$((SECONDS + 60))
        while [ "$SECONDS" -lt "$end" ]; do
            [ -n "$SEEN_DIRECT" ] || SEEN_DIRECT="$(seen_by_cloudflare "$tid")"
            [ -n "$SEEN_WARP" ] || SEEN_WARP="$(seen_by_cloudflare "$tid" http://127.0.0.1:40000)"
            [ -n "$SEEN_DIRECT" ] && [ -n "$SEEN_WARP" ] && break
            sleep 5
        done
    fi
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
    echo "before:             $OLD_ADDRESS"
    echo "VPN now (Gluetun):  $NEW_ADDRESS"
    echo "seen by Cloudflare: direct ${SEEN_DIRECT:-no answer} / through WARP ${SEEN_WARP:-no answer}"
    [ -n "$SEEN_WARP" ] || warn "WARP did not answer yet: the dashboard's address line shows it once it is up"
    [ "${OLD_ADDRESS%% *}" = "${NEW_ADDRESS%% *}" ] && echo "Same address after $NEW_IP_TRIES_USED tries: the region may have few servers (see VPN_REGION)."
    return 0
}

main "$@"
