"""TubeHaus dashboard: reads TubeHaus's per-user library files (read-only), records what changes
into its own SQLite database, and serves one page of statistics. Standard library only."""
import base64
import datetime as dt
import glob
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ipcheck

USERS_DIR = os.environ.get("USERS_DIR", "/tubehaus-users")
DB_PATH = os.environ.get("DB_PATH", "/data/stats.db")
INTERVAL = max(10, int(os.environ.get("POLL_SECONDS") or 30))
HEALTH_URL = os.environ.get("HEALTH_URL", "").strip()
USER = os.environ.get("DASHBOARD_USER") or "admin"
PASSWORD = os.environ.get("DASHBOARD_PASSWORD", "")
PORT = int(os.environ.get("PORT") or 8080)
IP_FILE = os.path.join(os.path.dirname(DB_PATH) or ".", "ip.json")     # written by ipcheck.py
PAGE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
# shared with doctor.py, which runs TubeHaus's self-check on request
DOCTOR = os.path.join(os.path.dirname(DB_PATH) or ".", "doctor.")
# the name is padded to 22 characters, but "whisper (live captions)" is longer
CHECK_LINE = re.compile(r"^\[(ok  |warn|FAIL)\] ((?:[\w-]+ )+\([^)]*\)|.{22}) +(.*)$")
NAME_RE = re.compile(r"[a-z0-9_]{3,24}")     # TubeHaus account names
# optional: Nginx Proxy Manager's log folder, to tell SABR playbacks from direct ones
LOG_DIR = os.environ.get("NPM_LOG_DIR", "/npm-logs")
LOG_HOST = (os.environ.get("LOG_HOST") or urllib.parse.urlsplit(HEALTH_URL).hostname or "").strip().lower()
# a stream request in NPM's proxy log; the video id comes from the page it was requested by
LOG_LINE = re.compile(
    r'^\[(?P<at>[^\]]+)\] \S+ \S+ 2\d\d - \S+ https? (?P<host>\S+) '
    r'"/companion/(?P<method>videoplayback|sabr)\?[^"]*" \[Client (?P<client>[^\]]+)\]'
    r'.*(?:watch\?v=|/shorts/)(?P<vid>[\w-]{11})')
# a live stream's playlist or segment request; a player keeps asking every few seconds while it plays
LIVE_LINE = re.compile(
    r'^\[(?P<at>[^\]]+)\] \S+ \S+ 2\d\d - \S+ https? (?P<host>\S+) '
    r'"/api/p/live/[^"?]*(?:\.m3u8|\.ts|\.mp4)(?:\?[^"]*)?" \[Client (?P<client>[^\]]+)\]'
    r'(?:.*\[Sent-to [^\]]*\] "(?P<agent>[^"]*)")?')
# any line of NPM's proxy log, for the host it was meant for
ANY_LINE = re.compile(r'^\[(?P<at>[^\]]+)\] \S+ \S+ \d+ - \S+ https? (?P<host>\S+) ')
LOG_TAIL_LINES, LOG_TAIL_BYTES = 50, 1024 * 1024    # the bytes: room for the lines left out below
LOG_FORMAT = 2               # raise when more is taken from the log: it is then read again from the start

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value REAL);
CREATE TABLE IF NOT EXISTS users (name TEXT PRIMARY KEY, slot INTEGER);
CREATE TABLE IF NOT EXISTS positions (user TEXT, vid TEXT, t INTEGER, updated INTEGER, PRIMARY KEY (user, vid));
CREATE TABLE IF NOT EXISTS views (user TEXT, vid TEXT, day TEXT, channel TEXT, PRIMARY KEY (user, vid, day));
CREATE TABLE IF NOT EXISTS watch (user TEXT, day TEXT, seconds INTEGER, PRIMARY KEY (user, day));
CREATE TABLE IF NOT EXISTS playbacks (day TEXT, client TEXT, vid TEXT, sabr INTEGER, PRIMARY KEY (day, client, vid));
CREATE TABLE IF NOT EXISTS logfiles (inode INTEGER PRIMARY KEY, offset INTEGER);
CREATE TABLE IF NOT EXISTS music (user TEXT, day TEXT, seconds INTEGER, PRIMARY KEY (user, day));
CREATE TABLE IF NOT EXISTS music_state (user TEXT PRIMARY KEY, ids TEXT, len INTEGER, started INTEGER);
CREATE TABLE IF NOT EXISTS live (client TEXT, minute INTEGER, day TEXT, PRIMARY KEY (client, minute));
"""

lock = threading.Lock()
current = {}                 # user -> counts from the latest poll
fails = []                   # times of wrong passwords
log_state = "off"            # "off", "ok", or what is wrong with the proxy log


def db():
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.executescript(SCHEMA)
    return con


def day_of(ts):
    return dt.date.fromtimestamp(ts).isoformat()


def meta_get(con, key):
    row = con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def meta_set(con, key, value):
    con.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))


def read_json(path):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def credited(t, updated, previous, last_poll):
    """Seconds of watching to count for one saved position. TubeHaus saves about every 9 s while
    playing, so progress is limited to what could be played (at up to 2x) in the time that passed;
    that way a jump forward in the video is not counted as watching."""
    if previous is None:
        if updated < last_poll - 60:        # an old position that just appeared (an import)
            return 0
        progress, elapsed = t, updated - last_poll
    else:
        progress, elapsed = t - previous[0], updated - previous[1]
    elapsed = min(max(elapsed, 0), 2 * INTERVAL)
    return int(max(0, min(progress, 2 * elapsed + 10)))


def read_logs(con):
    """New lines of the proxy log. A playback is one video, per viewer address, per day; if any of it
    came over SABR it counts as SABR. Returns "off", "ok" or a short description of the problem."""
    files = [f for f in glob.glob(os.path.join(LOG_DIR, "proxy-host-*_access.log*")) if not f.endswith(".gz")]
    if not files:
        try:
            return "off" if not os.listdir(LOG_DIR) else "no proxy-host access logs in the folder"
        except FileNotFoundError:
            return "off"
        except OSError:
            return "the log folder cannot be read (permissions)"
    if not LOG_HOST:
        return "set LOG_HOST or HEALTH_URL"
    salt = meta_get(con, "salt")
    if salt is None:
        salt = secrets.randbits(48)
        meta_set(con, "salt", salt)
    if meta_get(con, "log_format") != LOG_FORMAT:
        con.execute("DELETE FROM logfiles")
        meta_set(con, "log_format", LOG_FORMAT)

    def seen(m):
        """(time, hashed viewer) of a matched line of our host, else None; the address itself is not kept"""
        if not m or m["host"].lower() != LOG_HOST:
            return None
        try:
            at = dt.datetime.strptime(m["at"], "%d/%b/%Y:%H:%M:%S %z").timestamp()
        except ValueError:
            return None
        who = "%d %s %s" % (salt, m["client"], m.groupdict().get("agent") or "")
        return at, hashlib.sha256(who.encode()).hexdigest()[:16]

    state = "ok"
    for path in sorted(files):
        try:
            with open(path, "rb") as fh:
                info = os.fstat(fh.fileno())
                row = con.execute("SELECT offset FROM logfiles WHERE inode=?", (info.st_ino,)).fetchone()
                offset = row[0] if row and row[0] <= info.st_size else 0     # smaller: the file was emptied
                fh.seek(offset)
                for raw in fh:
                    if not raw.endswith(b"\n"):      # still being written
                        break
                    offset += len(raw)
                    text = raw.decode("utf-8", "replace")
                    m = LOG_LINE.match(text)
                    found = seen(m)
                    if found:
                        at, client = found
                        con.execute("INSERT INTO playbacks VALUES (?, ?, ?, ?) ON CONFLICT (day, client, vid) "
                                    "DO UPDATE SET sabr = max(sabr, excluded.sabr)",
                                    (day_of(at), client, m["vid"], int(m["method"] == "sabr")))
                    found = seen(LIVE_LINE.match(text))
                    if found:
                        at, client = found
                        con.execute("INSERT OR IGNORE INTO live VALUES (?, ?, ?)", (client, int(at // 60), day_of(at)))
                con.execute("INSERT OR REPLACE INTO logfiles VALUES (?, ?)", (info.st_ino, offset))
        except OSError:
            state = "some log files cannot be read (permissions)"
    return state


def npm_tail():
    """The newest lines of the proxy log for LOG_HOST (all hosts when it is not set), oldest first, so the
    page can show what is happening right now. Nothing is kept: it is read when the page asks."""
    files = [f for f in glob.glob(os.path.join(LOG_DIR, "proxy-host-*_access.log")) if os.path.isfile(f)]
    if not files:
        return {"state": "off", "lines": []}
    found, unreadable = [], False
    for path in files:
        try:
            with open(path, "rb") as fh:
                size = os.fstat(fh.fileno()).st_size
                fh.seek(max(0, size - LOG_TAIL_BYTES))
                text = fh.read().decode("utf-8", "replace")
        except OSError:
            unreadable = True
            continue
        lines = text.splitlines()
        if size > LOG_TAIL_BYTES:
            lines = lines[1:]               # the first one is cut off
        for line in lines:
            m = ANY_LINE.match(line)
            if not m or (LOG_HOST and m["host"].lower() != LOG_HOST):
                continue
            if ' "/api/p/health' in line:     # status checks (this dashboard's too) would fill the area
                continue
            try:
                at = dt.datetime.strptime(m["at"], "%d/%b/%Y:%H:%M:%S %z").timestamp()
            except ValueError:
                at = 0
            found.append((at, line[:1000]))
    found.sort(key=lambda x: x[0])
    state = "the log files cannot be read (permissions)" if unreadable and not found else "ok"
    return {"state": state, "host": LOG_HOST, "lines": [l for _, l in found[-LOG_TAIL_LINES:]]}


def track_music(con, user, recent, now):
    """TubeHaus only lists the songs recently started, newest first, without times. A song that appears
    at the front has just started; it counts until the next one starts, at most for its length.
    (len and started describe the song now playing; started is NULL when there is none.)"""
    ids = [str(x.get("id")) for x in recent]
    row = con.execute("SELECT ids, len, started FROM music_state WHERE user=?", (user,)).fetchone()
    length, started = (row[1], row[2]) if row else (0, None)
    new = 0
    if row:
        before = json.loads(row[0])
        anchor = next((i for i in before if i in ids), None)
        new = ids.index(anchor) if anchor is not None else min(len(ids), 1)
    if started is not None and (new or now - started >= (length or 600)):
        seconds = int(min(now - started, length or 600))
        con.execute("INSERT INTO music VALUES (?, ?, ?) ON CONFLICT (user, day) "
                    "DO UPDATE SET seconds = seconds + excluded.seconds", (user, day_of(started), seconds))
        length, started = 0, None
    if new:
        length, started = int(recent[0].get("len") or 0), now
    con.execute("INSERT OR REPLACE INTO music_state VALUES (?, ?, ?, ?)", (user, json.dumps(ids), length, started))
    if new:         # TubeHaus saves no time for songs, so "last active" is when we first saw one start
        meta_set(con, "music_seen:" + user, now)


def poll(now=None):
    global log_state
    now = int(now or time.time())
    try:
        names = sorted(n for n in os.listdir(USERS_DIR)
                       if NAME_RE.fullmatch(n) and os.path.isdir(os.path.join(USERS_DIR, n)))
    except OSError as ex:
        print("cannot read %s: %s" % (USERS_DIR, ex), file=sys.stderr, flush=True)
        return
    con = db()
    try:
        with con:
            installed = meta_get(con, "installed")
            first_run = installed is None
            if first_run:
                installed = now
                meta_set(con, "installed", now)
            last_poll = meta_get(con, "last_poll") or now
            snapshot = {}
            for name in names:
                try:
                    lib = read_json(os.path.join(USERS_DIR, name, "ytlib.json"))
                except FileNotFoundError:
                    lib = {}
                except (OSError, ValueError) as ex:
                    print("skipped %s: %s" % (name, ex), file=sys.stderr, flush=True)
                    if name in current:
                        snapshot[name] = current[name]
                    continue
                if not con.execute("SELECT 1 FROM users WHERE name=?", (name,)).fetchone():
                    slot = con.execute("SELECT COUNT(*) FROM users").fetchone()[0]
                    con.execute("INSERT INTO users VALUES (?, ?)", (name, slot))
                hist = lib.get("hist") or []
                positions = lib.get("pos") or {}

                for h in hist:
                    at, vid = h.get("at") or 0, h.get("id")
                    if vid and at >= installed:
                        con.execute("INSERT OR IGNORE INTO views VALUES (?, ?, ?, ?)",
                                    (name, vid, day_of(at), str(h.get("author") or "")[:200]))

                known = {r[0]: (r[1], r[2]) for r in
                         con.execute("SELECT vid, t, updated FROM positions WHERE user=?", (name,))}
                for vid, value in positions.items():
                    t, updated = int(value[0]), int(value[2])
                    previous = known.get(vid)
                    if previous == (t, updated):
                        continue
                    if not first_run:
                        seconds = credited(t, updated, previous, last_poll)
                        if seconds:
                            con.execute("INSERT INTO watch VALUES (?, ?, ?) ON CONFLICT (user, day) "
                                        "DO UPDATE SET seconds = seconds + excluded.seconds",
                                        (name, day_of(updated), seconds))
                    con.execute("INSERT OR REPLACE INTO positions VALUES (?, ?, ?, ?)", (name, vid, t, updated))

                track_music(con, name, (lib.get("music") or {}).get("recent") or [], now)

                times = [h.get("at") or 0 for h in hist] + [int(v[2]) for v in positions.values()]
                times.append(meta_get(con, "music_seen:" + name) or 0)
                snapshot[name] = {
                    "subs": {cid: str((s or {}).get("name") or cid) for cid, s in (lib.get("subs") or {}).items()},
                    "history": len(hist),
                    "likes": len(lib.get("likes") or []),
                    "watch_later": len(lib.get("wl") or []),
                    "playlists": len(lib.get("playlists") or {}),
                    "last_active": max(times, default=0),
                }
            meta_set(con, "last_poll", now)
        with con:
            log_state = read_logs(con)
        with lock:
            current.clear()
            current.update(snapshot)
    finally:
        con.close()


def server_status():
    if not HEALTH_URL:
        return None
    try:
        req = urllib.request.Request(HEALTH_URL, headers={"User-Agent": "tubehaus-dashboard"})
        with urllib.request.urlopen(req, timeout=8) as r:
            h = json.loads(r.read(100_000))
        return {"ok": bool(h.get("ok")), "version": h.get("version"), "accounts": h.get("accounts"),
                "warp_rotations_30min": h.get("warp_rotations_30min")}
    except Exception as ex:
        return {"ok": False, "error": type(ex).__name__}


own_ip = {"at": 0, "ip": None}


def addresses(now):
    """What ipcheck.py last saw, or None when it never ran. The dashboard itself is outside TubeHaus's
    VPN, so its own address is the server's: TubeHaus using that one directly means no VPN is hiding it."""
    try:
        seen = read_json(IP_FILE)
    except (OSError, ValueError):
        return None
    if now - own_ip["at"] > 300:
        found = ipcheck.trace()
        own_ip.update(at=now, ip=found and found["ip"])
    direct = (seen.get("direct") or {}).get("ip")
    return {"checked": seen.get("checked"), "stale": now - (seen.get("checked") or 0) > 3 * (seen.get("every") or 300),
            "direct": seen.get("direct"), "warp": seen.get("warp"), "server_ip": own_ip["ip"],
            "exposed": bool(direct and direct == own_ip["ip"])}


def doctor_state(now=None):
    """Whether the self-check can run, is running, and what the last one said."""
    now = now or time.time()

    def age(name):
        try:
            return now - os.path.getmtime(DOCTOR + name)
        except OSError:
            return None

    alive = age("alive")
    state = {"available": alive is not None and alive < 20, "running": age("request") is not None, "result": None}
    try:
        last = read_json(DOCTOR + "json")
        checks, other = [], []
        for line in str(last.get("output") or "").splitlines():
            m = CHECK_LINE.match(line)
            if not m:
                other.append(line)
            elif m[2].strip() != "State directory":      # the helper's own scratch folder, not TubeHaus's
                checks.append({"state": m[1].strip().lower(), "name": m[2].strip(), "detail": m[3]})
        failed = sum(1 for c in checks if c["state"] == "fail")
        complete = last.get("code") is not None and any(c["name"] == "YouTube reachable" for c in checks)
        state["result"] = {"finished": last.get("finished"), "checks": checks, "failed": failed,
                           "complete": complete, "output": "" if complete else "\n".join(other)[-3000:]}
    except (OSError, ValueError, AttributeError):
        pass
    return state


def doctor_request(now=None):
    """Ask for a check, unless one is running or just ran (each one makes real YouTube requests)."""
    state = doctor_state(now)
    last = (state["result"] or {}).get("finished") or 0
    if not state["available"]:
        return 503, "the check helper is not running"
    if state["running"]:
        return 202, "already running"
    if (now or time.time()) - last < 30:
        return 429, "just checked, wait half a minute"
    with open(DOCTOR + "request", "w"):
        pass
    return 202, "started"


def data(days=30, now=None):
    now = now or time.time()
    today = dt.date.fromtimestamp(now)
    labels = [(today - dt.timedelta(days=i)).isoformat() for i in range(days - 1, -1, -1)]
    week = labels[-7]
    with lock:
        snap = dict(current)
    con = db()
    try:
        installed = meta_get(con, "installed")
        slots = dict(con.execute("SELECT name, slot FROM users"))
        views = {(u, d): n for u, d, n in con.execute(
            "SELECT user, day, COUNT(*) FROM views WHERE day>=? GROUP BY user, day", (labels[0],))}
        watch = {(u, d): s for u, d, s in con.execute(
            "SELECT user, day, seconds FROM watch WHERE day>=?", (labels[0],))}
        watched_channels = con.execute(
            "SELECT channel, COUNT(*) FROM views WHERE day>=? AND channel!='' GROUP BY channel "
            "ORDER BY COUNT(*) DESC, channel LIMIT 10", (labels[0],)).fetchall()
        music = {(u, d): s for u, d, s in con.execute(
            "SELECT user, day, seconds FROM music WHERE day>=?", (labels[0],))}
        live = dict(con.execute("SELECT day, COUNT(*) * 60 FROM live WHERE day>=? GROUP BY day", (labels[0],)))
        played = {(d, s): n for d, s, n in con.execute(
            "SELECT day, sabr, COUNT(*) FROM playbacks WHERE day>=? GROUP BY day, sabr", (labels[0],))}
    finally:
        con.close()

    users = []
    for name, s in sorted(snap.items()):
        users.append({
            "name": name, "slot": slots.get(name, 0), "subscriptions": len(s["subs"]),
            "history": s["history"], "likes": s["likes"], "watch_later": s["watch_later"],
            "playlists": s["playlists"], "last_active": s["last_active"],
            "views_7d": sum(views.get((name, d), 0) for d in labels if d >= week),
            "watch_7d": sum(watch.get((name, d), 0) for d in labels if d >= week),
            "views_by_day": [views.get((name, d), 0) for d in labels],
            "watch_by_day": [watch.get((name, d), 0) for d in labels],
            "music_7d": sum(music.get((name, d), 0) for d in labels if d >= week),
            "music_by_day": [music.get((name, d), 0) for d in labels],
        })
    subscribed = {}
    for s in snap.values():
        for cid, channel in s["subs"].items():
            entry = subscribed.setdefault(cid, [channel, 0])
            entry[1] += 1
    return {
        "ip": addresses(now), "days": labels, "users": users, "installed": installed, "status": server_status(),
        "unique_subscriptions": len(subscribed),
        "top_subscribed": sorted(subscribed.values(), key=lambda e: (-e[1], e[0].lower()))[:10],
        "top_watched": [list(r) for r in watched_channels],
        "live_by_day": [live.get(d, 0) for d in labels],
        "playbacks": {"state": log_state, "direct": [played.get((d, 0), 0) for d in labels],
                      "sabr": [played.get((d, 1), 0) for d in labels]},
    }


class Handler(BaseHTTPRequestHandler):
    server_version = "dashboard"
    sys_version = ""

    def log_message(self, *args):
        pass

    def reply(self, code, body=b"", ctype="text/plain; charset=utf-8", extra=()):
        self.send_response(code)
        for key, value in (("Content-Type", ctype), ("Content-Length", str(len(body))),
                           ("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff"),
                           ("X-Frame-Options", "DENY"), ("Referrer-Policy", "no-referrer")) + tuple(extra):
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(body)

    def authorised(self):
        now = time.time()
        fails[:] = [t for t in fails if now - t < 600]
        if len(fails) >= 20:
            self.reply(429, b"Too many wrong passwords. Try again in a few minutes.")
            return False
        header = self.headers.get("Authorization", "")
        expected = "Basic " + base64.b64encode(("%s:%s" % (USER, PASSWORD)).encode()).decode()
        if hmac.compare_digest(header.encode(), expected.encode()):
            return True
        if header:
            fails.append(now)
        self.reply(401, b"Sign in required", extra=(("WWW-Authenticate", 'Basic realm="TubeHaus dashboard"'),))
        return False

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/healthz":
            return self.reply(200, b"ok")
        if not self.authorised():
            return None
        if path == "/":
            with open(PAGE, "rb") as fh:
                return self.reply(200, fh.read(), "text/html; charset=utf-8")
        if path == "/api/data":
            return self.reply(200, json.dumps(data()).encode(), "application/json")
        if path == "/api/doctor":
            return self.reply(200, json.dumps(doctor_state()).encode(), "application/json")
        if path == "/api/npmlog":
            return self.reply(200, json.dumps(npm_tail()).encode(), "application/json")
        return self.reply(404, b"not found")

    def do_POST(self):
        if not self.authorised():
            return None
        if self.path != "/api/doctor":
            return self.reply(404, b"not found")
        # the browser sends the password by itself, so insist on a header other web sites cannot add
        if self.headers.get("X-Dashboard") != "1":
            return self.reply(403, b"not from the dashboard page")
        code, message = doctor_request()
        return self.reply(code, message.encode())


def poll_loop():
    while True:
        time.sleep(INTERVAL)
        try:
            poll()
        except Exception as ex:
            print("poll failed: %r" % ex, file=sys.stderr, flush=True)


def main():
    if len(PASSWORD) < 8:
        sys.exit("Set DASHBOARD_PASSWORD (at least 8 characters) in .env")
    poll()
    threading.Thread(target=poll_loop, daemon=True).start()
    print("dashboard on port %d, reading %s every %ds" % (PORT, USERS_DIR, INTERVAL), flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
