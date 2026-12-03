"""How soon the address check is repeated after a failure, on made-up results."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.dont_write_bytecode = True
import ipcheck

ok, down = {"ip": "192.0.2.1"}, None
every = ipcheck.EVERY
assert ipcheck.wait_after({"direct": ok, "warp": ok}, 0) == every
waits = [ipcheck.wait_after({"direct": down, "warp": down}, n) for n in range(10)]
assert waits[:4] == [15, 30, 60, 120] and max(waits) <= every and waits == sorted(waits), waits
assert ipcheck.wait_after({"direct": ok, "warp": down}, 0) == 15, "one of the two missing is a failure too"
print("ipcheck checks passed")
