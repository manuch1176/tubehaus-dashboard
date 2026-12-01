"""One-off: fill video watch time and views from before the dashboard was installed, using the proxy log.

    python3 backfill.py --since YYYY-MM-DD            shows what would be added
    python3 backfill.py --since YYYY-MM-DD --apply    adds it (once)

While a video plays, TubeHaus saves the position about every 9 s (POST /api/p/yt/pos). The log keeps the
time of each save and the page it came from (the video), but not the user. A video is given to the user
whose library has it; if several have it, to the one the same device's other videos belong to."""
import argparse
import collections
import datetime as dt
import glob
import gzip
import os
import re
import sys

import app

SAVE_LINE = re.compile(
    r'^\[(?P<at>[^\]]+)\] \S+ \S+ 2\d\d - POST https? (?P<host>\S+) "/api/p/yt/pos(?:\?[^"]*)?" '
    r'\[Client (?P<client>[^\]]+)\].*\[Sent-to [^\]]*\] "(?P<agent>[^"]*)" '
    r'"[^"]*(?:watch\?v=|/shorts/)(?P<vid>[\w-]{11})')
GAP = 30        # saves further apart than this are not continuous playback


def saves(since, until):
    """(device, time, video) of every position save in the logs between the two times"""
    found = set()
    for path in glob.glob(os.path.join(app.LOG_DIR, "proxy-host-*_access.log*")):
        opener = gzip.open if path.endswith(".gz") else open
        with opener(path, "rt", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                m = SAVE_LINE.match(line)
                if not m or m["host"].lower() != app.LOG_HOST:
                    continue
                at = dt.datetime.strptime(m["at"], "%d/%b/%Y:%H:%M:%S %z").timestamp()
                if since <= at < until:
                    found.add(((m["client"], m["agent"]), at, m["vid"]))
    return sorted(found, key=lambda s: (s[0], s[1]))


def libraries():
    """video -> {user: channel} from every user's history and saved positions"""
    owners = collections.defaultdict(dict)
    for name in os.listdir(app.USERS_DIR):
        try:
            lib = app.read_json(os.path.join(app.USERS_DIR, name, "ytlib.json"))
        except (OSError, ValueError):
            continue
        for vid in lib.get("pos") or {}:
            owners[vid].setdefault(name, "")
        for h in lib.get("hist") or []:
            owners[h.get("id")][name] = str(h.get("author") or "")[:200]
    return owners


def estimate(rows, owners):
    """(watch seconds per (user, day), views, seconds nobody could be given)"""
    devices = collections.defaultdict(collections.Counter)
    for device, _, vid in rows:
        if len(owners.get(vid, ())) == 1:
            devices[device][next(iter(owners[vid]))] += 1

    def user_of(device, vid):
        who = owners.get(vid, {})
        if len(who) == 1:
            return next(iter(who))
        likely = [u for u, _ in devices[device].most_common() if u in who]
        return likely[0] if len(devices[device]) == 1 and likely else None

    watch, views, unknown = collections.Counter(), {}, 0
    previous = None
    for device, at, vid in rows:
        seconds = 0
        if previous and previous[0] == device and previous[2] == vid and at - previous[1] <= GAP:
            seconds = at - previous[1]
        previous = (device, at, vid)
        user = user_of(device, vid)
        if user is None:
            unknown += seconds
            continue
        day = app.day_of(at)
        watch[(user, day)] += int(seconds)
        views[(user, vid, day)] = owners[vid][user]
    return watch, views, unknown


def main():
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--since", required=True, help="first day to fill, YYYY-MM-DD")
    args.add_argument("--apply", action="store_true", help="write the result (otherwise only show it)")
    args = args.parse_args()
    since = dt.datetime.strptime(args.since, "%Y-%m-%d").timestamp()
    if not app.LOG_HOST:
        sys.exit("Set LOG_HOST or HEALTH_URL")
    con = app.db()
    installed = app.meta_get(con, "installed")
    if installed is None:
        sys.exit("Start the dashboard first")
    if app.meta_get(con, "backfilled") is not None:
        sys.exit("Already backfilled: running it again would count the time twice")

    rows = saves(since, installed)          # later saves are counted by the dashboard itself
    watch, views, unknown = estimate(rows, libraries())
    print("%d position saves found before %s" % (len(rows), dt.datetime.fromtimestamp(installed).strftime("%F %T")))
    for (user, day), seconds in sorted(watch.items(), key=lambda e: (e[0][1], e[0][0])):
        count = sum(1 for u, _, d in views if u == user and d == day)
        print("  %s  %-24s %5d min  %3d videos" % (day, user, round(seconds / 60), count))
    if unknown:
        print("  not assignable to one user: %d min (left out)" % round(unknown / 60))
    if not args.apply:
        print("Nothing written. Add --apply to add this to the dashboard.")
    elif not watch:
        print("Nothing to add.")
    else:
        with con:
            for (user, day), seconds in watch.items():
                con.execute("INSERT INTO watch VALUES (?, ?, ?) ON CONFLICT (user, day) "
                            "DO UPDATE SET seconds = seconds + excluded.seconds", (user, day, seconds))
            for (user, vid, day), channel in views.items():
                con.execute("INSERT OR IGNORE INTO views VALUES (?, ?, ?, ?)", (user, vid, day, channel))
            app.meta_set(con, "backfilled", dt.datetime.now().timestamp())
        print("Added. Reload the dashboard.")
    con.close()


if __name__ == "__main__":
    main()
