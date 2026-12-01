"""The dashboard with made-up data, without Docker or TubeHaus. Used for the README screenshots.

    python3 tests/demo.py              http://127.0.0.1:8199, no sign-in; Ctrl+C stops
    python3 tests/demo.py --compact    the same without the tables under the charts

Nothing here is real: the users and channels are invented, and the addresses come from the ranges
reserved for documentation."""
import atexit, json, os, random, shutil, sys, tempfile, threading, time, datetime as dt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = tempfile.mkdtemp()
atexit.register(shutil.rmtree, S, ignore_errors=True)
os.environ.update(USERS_DIR=S + "/users", DB_PATH=S + "/stats.db", NPM_LOG_DIR=S + "/logs",
                  HEALTH_URL="", LOG_HOST="tubehaus.example.com")
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
import app

PORT = 8199
CHANNELS = ["Kitchen Experiments", "Orbit Explained", "The Slow Workshop", "Pixel Archaeology", "Trail Notes",
            "Synth Garage", "Maps and Machines", "Tiny Gardens", "Night Sky Weekly", "Retro Repair Bench",
            "Paper Engineering", "Ocean Floor"]
# more invented names, so that large subscription lists have no duplicates
CHANNELS += ["%s %s" % (a, b) for a in ("Quiet", "Northern", "Copper", "Little", "Open", "Second", "Bright", "Wandering")
             for b in ("Workbench", "Atlas", "Signal", "Orchard", "Lab", "Archive", "Harbour")]
# name: (subscriptions, in history, likes, watch later, playlists, minutes since last activity, how much they watch)
USERS = {"alex": (64, 412, 87, 12, 6, 4, 1.0), "sam": (38, 255, 41, 3, 2, 95, 0.7),
         "robin": (21, 133, 9, 18, 1, 60 * 26, 0.45), "kim": (12, 58, 4, 0, 0, 60 * 24 * 3, 0.25)}


def make_data():
    random.seed(11)
    now = int(time.time())
    os.makedirs(S + "/logs")
    for i, (name, (subs, history, likes, later, lists, ago, _)) in enumerate(USERS.items()):
        os.makedirs(f"{S}/users/{name}")
        at = now - ago * 60
        picked = set(random.sample(CHANNELS[:12], min(subs, 4 + 2 * (len(USERS) - i))))
        picked.update(random.sample([c for c in CHANNELS if c not in picked], subs - len(picked)))
        lib = {"subs": {f"UC{CHANNELS.index(c):04d}": {"name": c} for c in sorted(picked)},
               "hist": [{"id": f"{name}{n:07d}", "at": at - n * 3600, "author": "x"} for n in range(history)],
               "likes": [0] * likes, "wl": [0] * later, "playlists": {str(n): {} for n in range(lists)}, "pos": {}}
        with open(f"{S}/users/{name}/ytlib.json", "w") as fh:
            json.dump(lib, fh)
    app.poll(now)

    con = app.db()
    with con:
        app.meta_set(con, "installed", now - 29 * 86400)
        con.execute("DELETE FROM views")
        for back in range(30):
            date = dt.date.today() - dt.timedelta(days=back)
            day, weekend = date.isoformat(), 1.5 if date.weekday() >= 5 else 1.0
            for name, user in USERS.items():
                much = user[6] * weekend
                videos = int(random.uniform(1, 11) * much)
                for n in range(videos):
                    channel = random.choices(CHANNELS[:12], weights=range(12, 0, -1))[0]
                    con.execute("INSERT INTO views VALUES (?, ?, ?, ?)", (name, f"{name}{back}-{n}", day, channel))
                con.execute("INSERT INTO watch VALUES (?, ?, ?)", (name, day, int(videos * random.uniform(240, 640))))
                con.execute("INSERT INTO music VALUES (?, ?, ?)", (name, day, int(random.uniform(0, 2600) * much)))
            for n in range(int(random.uniform(0, 70) * weekend)):
                con.execute("INSERT INTO live VALUES (?, ?, ?)", ("demo", back * 10000 + n, day))
            for n in range(int(random.uniform(6, 20) * weekend)):
                con.execute("INSERT INTO playbacks VALUES (?, ?, ?, ?)",
                            (day, "demo", f"{back}-{n}", int(random.random() < 0.34)))
    con.close()
    app.log_state = "ok"

    # the server, its addresses and a health check: all invented, nothing is contacted
    app.server_status = lambda: {"ok": True, "version": "2.2.0", "accounts": True, "warp_rotations_30min": 0}
    app.own_ip.update(at=now + 10 ** 6, ip="198.51.100.23")
    with open(app.IP_FILE, "w") as fh:
        json.dump({"checked": now, "every": 10 ** 6, "direct": {"ip": "203.0.113.45", "loc": "NL", "warp": "off"},
                   "warp": {"ip": "192.0.2.118", "loc": "NL", "warp": "on"}}, fh)
    checks = [("WARP proxy", "127.0.0.1:40000 -> warp=on ip=192.0.2.118"), ("YouTube reachable", "via WARP"),
              ("Search", "20 results"), ("Video lookup", "'Me at the zoo' -> 11 streams via VISIONOS"),
              ("Stream download", "10000 of 10000 bytes"), ("yt-dlp (live streams)", "/opt/venv/bin/yt-dlp"),
              ("ffmpeg (HD downloads)", "/usr/bin/ffmpeg")]
    with open(app.DOCTOR + "json", "w") as fh:
        json.dump({"finished": now - 120, "code": 0,
                   "output": "\n".join("[ok  ] %-22s %s" % c for c in checks)}, fh)


def keep_helper_alive():
    while True:
        with open(app.DOCTOR + "alive", "w"):
            pass
        time.sleep(5)


def main():
    make_data()
    if "--compact" in sys.argv:
        with open(app.PAGE, encoding="utf-8") as fh:
            page = fh.read().replace("</style>", "details { display: none; }\n</style>")
        app.PAGE = S + "/index.html"
        with open(app.PAGE, "w", encoding="utf-8") as fh:
            fh.write(page)
    app.Handler.authorised = lambda self: True
    threading.Thread(target=keep_helper_alive, daemon=True).start()
    print("http://127.0.0.1:%d" % PORT, flush=True)
    app.ThreadingHTTPServer(("127.0.0.1", PORT), app.Handler).serve_forever()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
