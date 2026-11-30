"""Prepare the scratch folder of one Guma video: fresh copy of the guma base DB + off-camera set-up. usage: guma_prep.py <g1..g4>"""
import importlib.util
import subprocess
import sys
from pathlib import Path

here = Path(__file__).parent
sys.path.insert(0, str(here))
spec = importlib.util.spec_from_file_location("v19lib", here / "v19lib.py")
v = importlib.util.module_from_spec(spec)
spec.loader.exec_module(v)
v.SCRATCH = Path(r"C:\Users\Admin\AppData\Local\Temp\claude\b209c825a13a9dad\130a96c5-5f7f-49ca-af04-e5fdcfcc1dbd\scratchpad\guma_v193")
v.BASE = v.SCRATCH / "base"
PORTS = {"g1": 8051, "g2": 8052, "g3": 8053, "g4": 8054}
key = sys.argv[1]
w = v.Work(key, PORTS[key])
w.fresh_copy()
r = subprocess.run([str(v.PY), str(here / "guma_setup.py"), key, str(PORTS[key] + 50), str(w.dir)],
                   cwd=v.ROOT, env=w.env(), capture_output=True, text=True)
print(r.stdout[-1800:], r.stderr[-2500:])
sys.exit(r.returncode)
