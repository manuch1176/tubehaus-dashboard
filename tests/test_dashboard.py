"""Collector, proxy log, music, live and sign-in checks, on made-up data in a temporary folder.

    python3 tests/test_dashboard.py            run the checks
    python3 tests/test_dashboard.py --serve    then show the page with made-up history on
                                               http://127.0.0.1:8199 (no sign-in; Ctrl+C stops)
"""
import atexit, base64, datetime as dt, json, os, random, shutil, sys, tempfile, threading, time, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = tempfile.mkdtemp()
atexit.register(shutil.rmtree, S, ignore_errors=True)
os.makedirs(S + "/users")
os.environ.update(USERS_DIR=S + "/users", DB_PATH=S + "/stats.db", DASHBOARD_PASSWORD="test-only-pass",
                  POLL_SECONDS="30", NPM_LOG_DIR=S + "/logs", HEALTH_URL="", LOG_HOST="tube.example.test")
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
import app

def write(u, lib):
    os.makedirs(f"{app.USERS_DIR}/{u}", exist_ok=True)
    json.dump(lib, open(f"{app.USERS_DIR}/{u}/ytlib.json", "w"))

now = int(time.time())
lib = {"subs": {"UCa": {"name": "Chan <A>"}, "UCb": {"name": "Chan B"}}, "likes": [1], "wl": [], "playlists": {},
       "hist": [{"id": "old00000000", "at": now - 90000, "author": "Old"}], "pos": {"old00000000": [100, 600, now - 90000]}}
write("alice", lib); write("bob", {"subs": {"UCa": {"name": "Chan <A>"}}, "hist": [], "pos": {}})
app.poll(now)
d = app.data(now=now)
assert sum(sum(u["watch_by_day"]) for u in d["users"]) == 0, "baseline must not count"
assert sum(sum(u["views_by_day"]) for u in d["users"]) == 0
assert d["unique_subscriptions"] == 2 and d["top_subscribed"][0] == ["Chan <A>", 2]

def step(t, pos, vid="new00000000"):
    lib["pos"][vid] = [pos, 600, t]
    lib["hist"] = [{"id": vid, "at": t, "author": "Chan <A>"}] + [h for h in lib["hist"] if h["id"] != vid]
    write("alice", lib); app.poll(t)

def total(): return app.data(now=now + 300)["users"][0]["watch_7d"]
step(now + 30, 28);  assert total() == 28, total()          # new video, 28 s played
step(now + 60, 58);  assert total() == 58, total()          # steady playback
app.poll(now + 90);  assert total() == 58                    # unchanged
step(now + 120, 500); a = total(); assert 58 < a <= 58 + 130, a   # jump ahead is capped
step(now + 150, 10);  assert total() == a                    # rewind counts nothing
lib["pos"]["imp00000000"] = [500, 600, now - 5000]; write("alice", lib); app.poll(now + 210); assert total() == a, "imported position"
assert app.data(now=now + 300)["users"][0]["views_7d"] == 1
open(f"{app.USERS_DIR}/bob/ytlib.json", "w").write("{broken"); app.poll(now + 240)
assert len(app.data(now=now + 300)["users"]) == 2
print("collector checks passed")

# proxy log
L = S + "/logs"; os.makedirs(L)
assert app.read_logs(app.db()) == "off"
stamp = dt.datetime.now(dt.timezone.utc).strftime("%d/%b/%Y:%H:%M:%S +0000")
def line(method, vid, ip="203.0.113.5", status=206, host="tube.example.test"):
    return f'[{stamp}] - {status} {status} - GET https {host} "/companion/{method}?x=1" [Client {ip}] [Length 5] [Gzip -] [Sent-to 192.0.2.1] "Mozilla/5.0 (X)" "https://{host}/watch?v={vid}"\n'
f = L + "/proxy-host-3_access.log"
open(f, "w").write(line("videoplayback", "a"*11) * 3 + line("sabr", "b"*11) + line("videoplayback", "c"*11) + line("sabr", "c"*11)
                   + line("sabr", "d"*11, host="other.example.test") + line("sabr", "e"*11, status=403) + line("videoplayback", "f"*11)[:60])
def counts():
    app.poll(); p = app.data()["playbacks"]; return p["state"], sum(p["direct"]), sum(p["sabr"])
assert counts() == ("ok", 1, 2), counts()
assert counts() == ("ok", 1, 2), "re-reading must not double"
open(f, "a").write(line("videoplayback", "f"*11)[60:]); assert counts() == ("ok", 2, 2), "half-written line"
os.rename(f, f + ".1"); open(f, "w").write(line("sabr", "g"*11)); assert counts() == ("ok", 2, 3), "rotation"
open(f, "w").write(""); counts(); open(f, "a").write(line("videoplayback", "h"*11)); assert counts() == ("ok", 3, 3), "emptied"
con = app.db(); assert not any("203.0" in str(r) for r in con.execute("SELECT * FROM playbacks")); con.close()
print("log checks passed")

# music
song = lambda i, n=200: {"id": i * 11, "len": n}
def music(t, *songs):
    lib["music"] = {"recent": list(songs)}; write("alice", lib); app.poll(t)
    return app.data(now=now + 4000)["users"][0]["music_7d"]
T = now + 1000
con = app.db(); con.execute("DELETE FROM music_state"); con.commit(); con.close()   # as on a first install
assert music(T, song("a")) == 0, "songs already there are not counted"
assert music(T + 30, song("b"), song("a")) == 0
assert music(T + 90, song("c"), song("b"), song("a")) == 60, "skipped after 60 s"
assert music(T + 390, song("c"), song("b"), song("a")) == 260, "played to its length"
assert music(T + 420, song("c"), song("b"), song("a"), song("z")) == 260, "merged list is not a play"
assert music(T + 450, song("a"), song("c"), song("b"), song("z")) == 260
assert music(T + 700, song("a"), song("c"), song("b"), song("z")) == 460, "replayed older song"
print("music checks passed")
# live
open(L + "/proxy-host-3_access.log", "a").write("".join(
    f'[{stamp[:-8]}{sec:02d} +0000] - 200 200 - GET https tube.example.test "{u}" [Client 203.0.113.{ip}] [Length 5] [Gzip -] [Sent-to 192.0.2.1] "UA" "-"\n'
    for u, sec, ip in (("/api/p/live/abcdefghijk.m3u8", 1, 5), ("/api/p/live/s/aGVsbG8.ts", 9, 5), ("/api/p/live/sabr/seg.mp4?v=x", 9, 6), ("/api/p/live/abcdefghijk/cc.json?from=1", 9, 7))))
app.poll(); assert sum(app.data()["live_by_day"]) == 120, app.data()["live_by_day"]
before = app.data()["playbacks"]
con = app.db(); con.execute("DELETE FROM meta WHERE key='log_format'"); con.commit(); con.close()
app.poll(); assert sum(app.data()["live_by_day"]) == 120 and app.data()["playbacks"] == before, "full re-read must not double"
print("live checks passed")

# HTTP: authentication
srv = app.ThreadingHTTPServer(("127.0.0.1", 0), app.Handler); threading.Thread(target=srv.serve_forever, daemon=True).start()
def get(path, pw=None):
    h = {"Authorization": "Basic " + base64.b64encode(f"admin:{pw}".encode()).decode()} if pw else {}
    try: return urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d" % srv.server_port + path, headers=h)).status
    except urllib.error.HTTPError as e: return e.code
assert [get("/"), get("/api/data"), get("/api/data", "wrong"), get("/api/data", "test-only-pass"), get("/healthz"), get("/x", "test-only-pass")] == [401, 401, 401, 200, 200, 404]
print("auth checks passed"); srv.shutdown(); srv.server_close()

if "--serve" in sys.argv:   # made-up history for looking at the page, no sign-in, localhost only
    random.seed(4)
    for u in ("carol",): write(u, {"subs": {"UCb": {"name": "Chan B"}}, "hist": [], "pos": {}})
    app.poll()
    con = app.db()
    with con:
        for i in range(30):
            day = (dt.date.today() - dt.timedelta(days=i)).isoformat()
            for u in ("alice", "bob", "carol"):
                n = random.randint(0, 9)
                for k in range(n): con.execute("INSERT OR IGNORE INTO views VALUES (?,?,?,?)", (u, f"{u}{i}{k}", day, random.choice(["Chan <A>", "Chan B", "A much longer channel name for wrapping"])))
                con.execute("INSERT OR REPLACE INTO watch VALUES (?,?,?)", (u, day, n * random.randint(200, 700)))
        for i in range(30):
            day = (dt.date.today() - dt.timedelta(days=i)).isoformat()
            for u in ("alice", "bob"):
                con.execute("INSERT OR REPLACE INTO music VALUES (?,?,?)", (u, day, random.randint(0, 2400)))
            for k in range(random.randint(0, 60)):
                con.execute("INSERT OR IGNORE INTO live VALUES (?,?,?)", ("x", i * 10000 + k, day))
            for k in range(random.randint(2, 14)):
                con.execute("INSERT OR IGNORE INTO playbacks VALUES (?,?,?,?)", (day, "x", f"s{i}-{k}", int(random.random() < .37)))
    con.close()
    app.Handler.authorised = lambda self: True
    print("http://127.0.0.1:8199", flush=True)
    app.ThreadingHTTPServer(("127.0.0.1", 8199), app.Handler).serve_forever()
