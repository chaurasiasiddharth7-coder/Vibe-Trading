"""Reads the Kite API key and secret from stdin (two lines) and writes them into /opt/vt_engine/.env."""
import pathlib
import re
import sys

key, secret = (sys.stdin.read().splitlines() + ["", ""])[:2]
if not key.strip() or not secret.strip():
    sys.exit("Key or secret empty, nothing changed.")
p = pathlib.Path("/opt/vt_engine/.env")
t = p.read_text()
for name, val in (("KITE_API_KEY", key.strip()), ("KITE_API_SECRET", secret.strip())):
    t, n = re.subn(rf"^#?\s*{name}=.*$", f"{name}={val}", t, flags=re.M)
    if n == 0:
        t += f"\n{name}={val}\n"
p.write_text(t)
p.chmod(0o600)
print("Saved key and secret on the VPS.")
