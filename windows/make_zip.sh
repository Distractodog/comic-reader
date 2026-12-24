#!/bin/sh
# Builds the Windows installer zip: ./windows/make_zip.sh <where to put it> [folder with packages to bring along]
set -e
cd "$(dirname "$0")/.."
OUT="${1:-$HOME/Desktop}/Dokusha for Windows.zip"
T=$(mktemp -d); D="$T/Dokusha for Windows"; mkdir -p "$D/files/tools"
cp windows/Setup.bat windows/Uninstall.bat "$D/"
cp windows/setup.ps1 requirements.txt "$D/files/"
cp tools/library_mcp.py "$D/files/tools/"
rsync -a --exclude __pycache__ --exclude .DS_Store --exclude tests src helper "$D/files/"
if [ -n "$2" ]; then rsync -a "$2/" "$D/files/packages/"; fi
rm -f "$OUT"; (cd "$T" && zip -qrX "$OUT" "Dokusha for Windows"); rm -rf "$T"
echo "$OUT"
