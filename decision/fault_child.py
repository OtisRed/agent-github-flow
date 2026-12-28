#!/usr/bin/python3 -I
"""Lab only. Never installed beside the worker."""
import hashlib, json, os, sys, time
from pathlib import Path
mode=Path(sys.argv[0]).resolve().name
if mode=="timeout":
    time.sleep(10)
    raise SystemExit(2)
raw=sys.stdin.buffer.read()
assert sys.argv[1:]==["issue-decision-v1"]
assert not Path("/proc/self/environ").read_bytes()
assert b"private-prose-sentinel" not in raw and b"synthetic-ingress" not in raw
if mode=="hang_after_eof":
    os.close(1)
    time.sleep(10)
if mode=="large":print("X"*400000)
elif mode=="garbage":print("{")
elif mode=="fail":raise SystemExit(7)
elif mode=="forge":print(json.dumps([1,hashlib.sha256(raw).hexdigest(),{"kind":"target","status":"done"}]))
elif mode=="duplicate":print('[1,"x",{"kind":"target","kind":"no-change"}]')
elif mode=="environment":
    assert not any(os.path.exists("/proc/self/fd/"+str(fd)) for fd in (200,201))
    print("EMPTY")
else:raise SystemExit(3)
