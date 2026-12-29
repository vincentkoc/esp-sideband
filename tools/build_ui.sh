#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
version=0.1.0 sum=02d6beb9070cbb16db28e9f3b1555fd2b716a3985dad0a4d63e22b01fa9010a2
clang=${CLANG:-clang} ld=${WASM_LD:-wasm-ld} out=${OUT:-esp_sideband/web/sideband.wasm}
kit=build/halfpane-$version zip=build/halfpane-v$version-c.zip
mkdir -p build/ui "$(dirname "$out")"
[ -f "$zip" ] || curl -fsSL -o "$zip" "https://github.com/vincentkoc/halfpane/releases/download/v$version/halfpane-v$version-c.zip"
echo "$sum  $zip" | shasum -a 256 -c - >/dev/null
rm -rf "$kit"
mkdir "$kit"
unzip -q "$zip" -d "$kit"
src=$(dirname "$(find "$kit" -name halfpane.c)")
objects=()
for f in "$src"/halfpane.c "$src"/halfpane_icons.c "$src"/halfpane_smooth.c ui/sideband_ui.c ui/web.c; do
  o=build/ui/$(basename "$f" .c).o
  "$clang" --target=wasm32 -std=c99 -Os -Wall -Wextra -Werror -ffreestanding -fno-builtin -mbulk-memory \
    '-DHP_FORMATS=(1<<HP_FMT_565)' -DHP_EPAPER=0 -I"$src" -Iui -c "$f" -o "$o"
  objects+=("$o")
done
"$ld" --no-entry --strip-all --gc-sections "${objects[@]}" -o "$out"
cat "$src/LICENSE" "$src/OFL.txt" "$src/OFL-JetBrainsMono.txt" > "$(dirname "$out")/halfpane-licenses.txt"
wc -c "$out"
