import sys

from studio_v2 import Studio

s = Studio()
s.migrate()
bindings = s.bindings if len(sys.argv) == 1 else {k: sys.argv[1] for k in s.bindings}
print("deploy", bindings, flush=True)
r = s.deploy(bindings)
print(list(r), len(r["spine_replacements"]), len(r["native_patches"]), str(r.get("deployment_warnings"))[:450])
