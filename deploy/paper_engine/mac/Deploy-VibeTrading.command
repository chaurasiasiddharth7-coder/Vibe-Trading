#!/bin/bash
# Double-click in Finder to install the Vibe-Trading paper engine on your VPS.
cd "$(dirname "$0")"
bash ../deploy.sh
echo
read -n 1 -s -r -p "Done. Press any key to close this window."
