#!/usr/bin/env bash
# Gets a new VPN address by itself when YouTube keeps refusing TubeHaus ("Sign in to confirm you're not a
# bot"). It reads TubeHaus's log; when many different videos were refused lately and hardly any played, it
# runs ./new-vpn-ip.sh. Run it from cron on the Docker host, every 5 minutes:
#
#   */5 * * * * /opt/docker/tubehaus-dashboard/vpn-watch.sh >> /var/log/vpn-watch.log 2>&1
#
#   ./vpn-watch.sh --status    what it sees right now, and what it would do (changes nothing)
#   ./vpn-watch.sh --dry-run   the same, as the real run would say it
#
# Why this exists: TubeHaus gets a new WARP address by itself when its player is refused, but not when the
# refusal comes through the SABR route, and a new WARP address in the same range often stays flagged. A new
# VPN address usually lands in another range. A change takes the streams offline for about a minute.
#
# Settings (environment variables):
#   WATCH_WINDOW_MIN=15     minutes of log to read
#   WATCH_MIN_VIDEOS=5      different videos refused in that time before it acts
#   WATCH_COOLDOWN_MIN=60   minutes to wait after a change (a new address needs a while to show its worth)
#   WATCH_MAX_PER_DAY=4     changes in 24 hours at most; after that it only reports
#   TUBEHAUS_DIR            TubeHaus's folder (default: next to this one)
# It does nothing while Gluetun is unhealthy: that is a VPN problem, not a bot problem.
set -uo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TUBEHAUS_DIR="${TUBEHAUS_DIR:-$HERE/../tubehaus}"
WINDOW="${WATCH_WINDOW_MIN:-15}"
MIN_VIDEOS="${WATCH_MIN_VIDEOS:-5}"
COOLDOWN="${WATCH_COOLDOWN_MIN:-60}"
MAX_DAY="${WATCH_MAX_PER_DAY:-4}"
STATE="${WATCH_STATE:-$HERE/.vpn-watch}"
LOCK="${WATCH_LOCK:-$HERE/.vpn-watch.lock}"

MODE=run
case "${1:-}" in
    --status) MODE=status ;;
    --dry-run) MODE=dry ;;
    "") ;;
    *) echo "usage: $0 [--status | --dry-run]" >&2; exit 2 ;;
esac

say() { printf '%s  %s\n' "$(date '+%F %T')" "$*"; }

# how many different videos in a log text match a pattern: lines look like "[engine] video <11 characters> ..."
videos_matching() {
    grep -E "$1" | sed -n 's/.*\[engine\] video \([A-Za-z0-9_-]\{11\}\) .*/\1/p' | sort -u | wc -l | tr -d ' '
}

main() {
    command -v docker > /dev/null || { say "docker is not installed"; return 1; }
    cd "$TUBEHAUS_DIR" 2> /dev/null || { say "TubeHaus folder not found: $TUBEHAUS_DIR"; return 1; }
    local gid tid health text refused played now recent count last reason=""
    gid="$(docker compose ps -q gluetun 2> /dev/null | head -n1)"
    tid="$(docker compose ps -q tubehaus 2> /dev/null | head -n1)"
    if [ -z "$gid" ] || [ -z "$tid" ]; then
        say "gluetun or tubehaus has no container: nothing to watch"
        return 0
    fi
    health="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$gid" 2> /dev/null)"
    if [ "$health" != "healthy" ] && [ "$health" != "running" ]; then
        [ "$MODE" = run ] && [ -z "${VERBOSE:-}" ] || say "Gluetun is $health: a VPN problem, not a bot problem; nothing to do"
        return 0
    fi

    text="$(docker logs --since "${WINDOW}m" "$tid" 2>&1)"
    refused="$(printf '%s\n' "$text" | videos_matching 'not a bot')"
    played="$(printf '%s\n' "$text" | videos_matching '\[engine\] video [A-Za-z0-9_-]{11} via ')"

    now="$(date +%s)"
    recent="$(awk -v n="$now" 'n - $1 < 86400 { print $1 }' "$STATE" 2> /dev/null)"
    count="$(printf '%s\n' "$recent" | grep -c . || true)"
    last="$(printf '%s\n' "$recent" | tail -n1)"

    if [ "$refused" -lt "$MIN_VIDEOS" ] || [ "$refused" -le "$played" ]; then
        reason="fine"
    elif [ -n "$last" ] && [ $((now - last)) -lt $((COOLDOWN * 60)) ]; then
        reason="wait: changed $(((now - last) / 60)) min ago (cooldown ${COOLDOWN} min)"
    elif [ "$count" -ge "$MAX_DAY" ]; then
        reason="limit: $count changes in 24 h already (WATCH_MAX_PER_DAY=$MAX_DAY)"
    else
        reason="change"
    fi

    # quiet when nothing is going on
    if [ "$MODE" != run ] || [ "$refused" -gt 0 ] || [ "$reason" = change ]; then
        say "last ${WINDOW} min: $refused videos refused (bot check), $played played; $count changes in 24 h -> $reason"
    fi
    [ "$reason" = change ] || return 0
    [ "$MODE" = run ] || { say "would run ./new-vpn-ip.sh now"; return 0; }

    # one at a time, also when another run of this script is still busy
    if command -v flock > /dev/null; then
        exec 9> "$LOCK"
        flock -n 9 || { say "another run is busy"; return 0; }
    fi
    { printf '%s\n' "$recent" | grep .; echo "$now"; } > "$STATE"     # noted first: a crash must not make it loop
    say "running ./new-vpn-ip.sh"
    "$HERE/new-vpn-ip.sh"
    say "finished with status $?"
}

main
