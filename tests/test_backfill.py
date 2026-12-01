"""backfill.py on a made-up proxy log, in a temporary folder."""
import atexit, datetime as dt, json, os, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
S = tempfile.mkdtemp()
atexit.register(shutil.rmtree, S, ignore_errors=True)
os.makedirs(S + "/logs")
env = dict(os.environ, USERS_DIR=S + "/users", DB_PATH=S + "/stats.db", NPM_LOG_DIR=S + "/logs",
           LOG_HOST="tube.example.test", PYTHONDONTWRITEBYTECODE="1")
os.environ.update(env)
sys.dont_write_bytecode = True
sys.path.insert(0, ROOT)
import app

A, B, C = "a" * 11, "b" * 11, "c" * 11
for user, vids in (("alice", [A, C]), ("bob", [B, C])):
    os.makedirs(f"{S}/users/{user}")
    json.dump({"hist": [{"id": v, "at": 1, "author": "Chan"} for v in vids], "pos": {}}, open(f"{S}/users/{user}/ytlib.json", "w"))
app.poll()
base = dt.datetime.now(dt.timezone.utc).replace(hour=12, minute=0, second=0) - dt.timedelta(days=1)
def line(sec, vid, ip):
    t = (base + dt.timedelta(seconds=sec)).strftime("%d/%b/%Y:%H:%M:%S +0000")
    return f'[{t}] - 200 200 - POST https tube.example.test "/api/p/yt/pos" [Client {ip}] [Length 5] [Gzip -] [Sent-to 192.0.2.1] "Mozilla/5.0 (X)" "https://tube.example.test/watch?v={vid}"\n'
text = "".join(line(i * 9, A, "203.0.113.1") for i in range(21))          # alice, 180 s
text += "".join(line(1000 + i * 9, C, "203.0.113.1") for i in range(11))  # shared video, same device: alice, 90 s
text += line(5000, A, "203.0.113.1")                                       # a long gap adds nothing
text += "".join(line(i * 9, B, "203.0.113.2") for i in range(11))         # bob, 90 s
text += "".join(line(i * 9, C, "203.0.113.3") for i in range(11))         # shared, unknown device: left out
open(S + "/logs/proxy-host-3_access.log", "w").write(text)
run = lambda *a: subprocess.run([sys.executable, os.path.join(ROOT, "backfill.py"), "--since", (base - dt.timedelta(days=1)).strftime("%Y-%m-%d"), *a], env=env, capture_output=True, text=True)
total = lambda: {u["name"]: sum(u["watch_by_day"]) for u in app.data()["users"]}
r = run(); print(r.stdout + r.stderr); assert total() == {"alice": 0, "bob": 0}
assert run("--apply").returncode == 0; assert total() == {"alice": 270, "bob": 90}, total()
r = run("--apply"); assert r.returncode == 1 and "Already" in r.stderr; assert total() == {"alice": 270, "bob": 90}
print("backfill checks passed")
