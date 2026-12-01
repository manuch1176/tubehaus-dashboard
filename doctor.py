"""Runs TubeHaus's own self-check when the dashboard asks for it.

This runs in a second container made from the TubeHaus image, inside TubeHaus's network, so the
dashboard needs no access to Docker. The two only share files: the dashboard creates doctor.request,
this answers with doctor.json. The command is fixed; the request carries nothing."""
import json
import os
import subprocess
import tempfile
import time

SHARED = os.environ.get("SHARED_DIR", "/shared")
SERVER = os.environ.get("TUBEHAUS_SERVER", "/app/server/tubehaus_server.py")
LIMIT = 180      # seconds
REQUEST, RESULT, ALIVE = (os.path.join(SHARED, "doctor." + n) for n in ("request", "json", "alive"))


def beat():
    with open(ALIVE, "w"):
        pass


def run():
    """(exit code or None, output) of the self-check"""
    with tempfile.TemporaryFile("w+", errors="replace") as out:
        proc = subprocess.Popen(["python3", "-u", SERVER, "--doctor"], stdout=out, stderr=subprocess.STDOUT)
        end = time.time() + LIMIT
        while proc.poll() is None and time.time() < end:
            beat()
            time.sleep(1)
        code = proc.poll()
        if code is None:
            proc.kill()
            proc.wait()
        out.seek(0)
        return code, out.read()[-20000:]


def main():
    while True:
        beat()
        if os.path.exists(REQUEST):
            try:
                code, output = run()
            except OSError as ex:
                code, output = None, "could not start the check: %s" % ex
            with open(RESULT + ".tmp", "w", encoding="utf-8") as fh:
                json.dump({"finished": int(time.time()), "code": code, "output": output}, fh)
            os.replace(RESULT + ".tmp", RESULT)
            os.remove(REQUEST)
        time.sleep(2)


if __name__ == "__main__":
    main()
