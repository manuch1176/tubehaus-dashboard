"""The health check: request and result handling, output parsing, and the helper's runner."""
import atexit, json, os, shutil, sys, tempfile, time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
d = tempfile.mkdtemp()
atexit.register(shutil.rmtree, d, ignore_errors=True)
os.environ["DB_PATH"] = d + "/stats.db"
sys.path.insert(0, ROOT)
sys.dont_write_bytecode = True
import app
import doctor

assert app.doctor_state() == {"available": False, "running": False, "result": None}
assert app.doctor_request()[0] == 503
open(d + "/doctor.alive", "w").close()
assert app.doctor_request()[0] == 202 and os.path.exists(d + "/doctor.request")
assert app.doctor_state()["running"]
os.remove(d + "/doctor.request")

def result(output, code):
    json.dump({"finished": int(time.time()), "code": code, "output": output}, open(d + "/doctor.json", "w"))
    return app.doctor_state()["result"]

out = "\n".join("[%s] %-22s %s" % x for x in [
    ("ok  ", "WARP proxy", "disabled (HT_YT_PROXY empty): direct"), ("FAIL", "YouTube reachable", "URLError: x"),
    ("ok  ", "Video lookup", "'A (b) c' -> 3 streams"), ("ok  ", "yt-dlp (live streams)", "/opt/yt-dlp"),
    ("warn", "whisper (live captions)", "not configured (HT_WHISPER_BIN / HT_WHISPER_MODEL)"),
    ("ok  ", "State directory", "/tmp/state")])
r = result("[engine] noise\n" + out, 1)
assert [c["name"] for c in r["checks"]] == ["WARP proxy", "YouTube reachable", "Video lookup", "yt-dlp (live streams)", "whisper (live captions)"], r
assert r["checks"][0]["detail"].startswith("disabled (") and r["checks"][4]["state"] == "warn"
assert r["failed"] == 1 and r["complete"] and r["output"] == ""
assert app.doctor_request()[0] == 429
r = result("Traceback: boom", 1)
assert not r["complete"] and "boom" in r["output"]
r = result(out, None)                                   # timed out
assert not r["complete"]

# the helper's runner: exit code, output, time limit
fake = d + "/server.py"
doctor.SHARED, doctor.ALIVE, doctor.SERVER = d, d + "/doctor.alive", fake
open(fake, "w").write("import sys; print('hello'); sys.exit(2)")
assert doctor.run() == (2, "hello\n")
doctor.LIMIT = 1
open(fake, "w").write("import time; print('slow'); time.sleep(30)")
assert doctor.run() == (None, "slow\n")
print("doctor checks passed")
