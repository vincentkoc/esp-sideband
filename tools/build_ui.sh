#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
clang=${CLANG:-clang} ld=${WASM_LD:-wasm-ld} out=${OUT:-esp_sideband/web/sideband.wasm}
mkdir -p build/ui "$(dirname "$out")"
src=$(tools/fetch_halfpane.sh)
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
