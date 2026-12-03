"""Runs inside TubeHaus's network (not the dashboard's) and notes the public address TubeHaus uses,
directly and through its WARP proxy, in a file the dashboard reads."""
import json
import os
import time
import urllib.request

OUT = os.environ.get("IP_FILE", "/data/ip.json")
EVERY = max(60, int(os.environ.get("IP_CHECK_SECONDS") or 300))
WARP_PROXY = "http://127.0.0.1:40000"
TRACE = "https://www.cloudflare.com/cdn-cgi/trace"


def trace(proxy=None):
    """{ip, loc, warp} as Cloudflare sees this request, or None"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({"https": proxy} if proxy else {}))
    try:
        body = opener.open(TRACE, timeout=10).read(5000).decode()
        found = dict(line.split("=", 1) for line in body.splitlines() if "=" in line)
        return {"ip": found["ip"], "loc": found.get("loc"), "warp": found.get("warp")}
    except Exception:
        return None


def wait_after(result, misses):
    """Seconds until the next check. After a reboot the VPN and WARP need a minute or two, so a failed
    check is repeated soon (15 s, then twice as long each time), not only after the usual interval."""
    if result["direct"] and result["warp"]:
        return EVERY
    return min(EVERY, 15 * 2 ** min(misses, 6))


def main():
    misses = 0
    while True:
        result = {"checked": int(time.time()), "every": EVERY, "direct": trace(), "warp": trace(WARP_PROXY)}
        with open(OUT + ".tmp", "w", encoding="utf-8") as fh:
            json.dump(result, fh)
        os.replace(OUT + ".tmp", OUT)
        wait = wait_after(result, misses)
        misses = 0 if result["direct"] and result["warp"] else misses + 1
        time.sleep(wait)


if __name__ == "__main__":
    main()
