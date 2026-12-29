#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=0.1.0 sum=02d6beb9070cbb16db28e9f3b1555fd2b716a3985dad0a4d63e22b01fa9010a2
kit=build/halfpane-$version zip=build/halfpane-v$version-c.zip
mkdir -p build
[ -f "$zip" ] || curl -fsSL -o "$zip" "https://github.com/vincentkoc/halfpane/releases/download/v$version/halfpane-v$version-c.zip"
echo "$sum  $zip" | shasum -a 256 -c - >/dev/null
unzip -qo "$zip" -d "$kit"
dirname "$(find "$kit" -name halfpane.c)"
