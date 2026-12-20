#!/usr/bin/env bash
# Build Box3D in both precisions and run test/binding_test.c3 against each.
#
#   scripts/test.sh [TARGET]
#
# TARGET is this machine (the default) or emscripten, whose test runs with node. Needs c3c and
# what scripts/build-box3d.sh needs. It ends with the single precision library in linked-libs/.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ "$(basename "$root")" != box3d.c3l ]]; then
	echo "the repository folder must be named box3d.c3l for c3c to find the library" >&2
	exit 1
fi
target="${1:-}"
out="$(mktemp -d)"
trap 'rm -rf "$out"' EXIT
cd "$root"

for precision in double single; do
	if [[ $precision == double ]]; then
		export BOX3D_DOUBLE=1
		feature=(-D BOX3D_DOUBLE_PRECISION)
	else
		export BOX3D_DOUBLE=0
		feature=()
	fi
	scripts/build-box3d.sh "$target"
	args=(test/binding_test.c3 --libdir "$(dirname "$root")" --lib box3d ${feature[@]+"${feature[@]}"})
	if [[ "$target" == emscripten ]]; then
		c3c compile --target emscripten "${args[@]}" -o "$out/binding_test"
		node "$out/binding_test.js"
	else
		c3c compile "${args[@]}" -o "$out/binding_test"
		"$out/binding_test"
	fi
done
