"""Daily Kite login (the access token expires every morning around 6 AM).
1) python3 kite_login.py            -> prints the login URL; open it, log in, copy request_token from the redirect URL
2) python3 kite_login.py <token>    -> exchanges it and saves data/kite_token.txt (DATA ONLY: no order calls anywhere)
Needs KITE_API_KEY and KITE_API_SECRET in /opt/vt_engine/.env"""
import os
import sys
from pathlib import Path

from kiteconnect import KiteConnect

DATA = Path(os.environ.get("VT_DATA", Path(__file__).parent / "data"))
kite = KiteConnect(api_key=os.environ["KITE_API_KEY"])
if len(sys.argv) < 2:
    print("Open and log in:", kite.login_url())
else:
    s = kite.generate_session(sys.argv[1], api_secret=os.environ["KITE_API_SECRET"])
    (DATA / "kite_token.txt").write_text(s["access_token"])
    print("Saved. Kite data is active until tomorrow morning.")
