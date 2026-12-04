#!/usr/bin/env bash
# Build Box3D as a static library for a C3 target and copy it into linked-libs/<target>/.
#
#   scripts/build-box3d.sh [TARGET]
#
# TARGET is the C3 target: linux-x64, linux-aarch64, macos-x64, macos-aarch64 or emscripten.
# It defaults to this machine. Each target builds on its own platform with the system compiler;
# the exceptions are emscripten (Emscripten's emcmake in PATH), and on a Mac, the other Mac target.
#
# BOX3D_REV picks the upstream commit; the binding is written against the default one.
# BOX3D_DOUBLE=1 builds the double precision (large world) library: the project using it must
# enable the BOX3D_DOUBLE_PRECISION feature.
set -euo pipefail

BOX3D_REV="${BOX3D_REV:-c49bcc63b0a4adabab43042cdcafd6cf9d5cedf3}"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="${BOX3D_WORK:-$root/box3d-build}"

case "$(uname -s)-$(uname -m)" in
	Linux-x86_64) host=linux-x64 ;;
	Linux-aarch64 | Linux-arm64) host=linux-aarch64 ;;
	Darwin-x86_64) host=macos-x64 ;;
	Darwin-arm64) host=macos-aarch64 ;;
	*) host=unknown ;;
esac
target="${1:-$host}"
case "$target" in
	linux-x64 | linux-aarch64 | emscripten) ;;
	macos-x64) mac_arch=x86_64 ;;
	macos-aarch64) mac_arch=arm64 ;;
	*)
		echo "usage: $0 [linux-x64|linux-aarch64|macos-x64|macos-aarch64|emscripten]" >&2
		[[ "$host" == unknown ]] && echo "(no default: $(uname -s) $(uname -m) is not a supported host)" >&2
		exit 2
		;;
esac
if [[ "${BOX3D_DOUBLE:-0}" == 1 ]]; then double=ON precision=double; else double=OFF precision=single; fi
build="$work/build-$target-$precision"

if [[ ! -d "$work/src/.git" ]]; then
	mkdir -p "$work"
	git clone --quiet https://github.com/erincatto/box3d.git "$work/src"
fi
git -C "$work/src" fetch --quiet origin "$BOX3D_REV" 2>/dev/null || true
git -C "$work/src" -c advice.detachedHead=false checkout --quiet "$BOX3D_REV"

# Box3D is built as a subproject, the way a CMake consumer gets it: its samples and tests stay
# off, and on Emscripten it doesn't turn on pthreads, which would force shared memory (and
# cross-origin isolation headers) on every program linking it.
wrapper="$work/wrapper"
mkdir -p "$wrapper"
cat >"$wrapper/CMakeLists.txt" <<'EOF'
cmake_minimum_required(VERSION 3.22)
project(box3d_c3 C CXX)
add_subdirectory("${BOX3D_SOURCE}" box3d)
EOF

# A build directory configured from another source (an older layout) can't be reused.
if [[ -f "$build/CMakeCache.txt" ]] && ! grep -q "^CMAKE_HOME_DIRECTORY:INTERNAL=$wrapper\$" "$build/CMakeCache.txt"; then
	rm -rf "$build"
fi

args=(
	-S "$wrapper" -B "$build"
	-DBOX3D_SOURCE="$work/src"
	-DCMAKE_BUILD_TYPE=Release
	-DBUILD_SHARED_LIBS=OFF
	-DBOX3D_DOUBLE_PRECISION="$double"
)
if command -v ninja >/dev/null; then args+=(-G Ninja); fi
cmake=(cmake)

if [[ "$target" == emscripten ]]; then
	command -v emcmake >/dev/null || { echo "building for emscripten needs Emscripten (emcmake) in PATH" >&2; exit 1; }
	cmake=(emcmake cmake)
elif [[ "$target" == "$host" ]]; then
	:
elif [[ "$target" == macos-* && "$host" == macos-* ]]; then
	args+=(-DCMAKE_OSX_ARCHITECTURES="$mac_arch")
else
	echo "build $target on a $target machine (this one is ${host/unknown/$(uname -s) $(uname -m)})" >&2
	exit 1
fi

"${cmake[@]}" "${args[@]}" >/dev/null
cmake --build "$build" --parallel

mkdir -p "$root/linked-libs/$target"
cp "$(find "$build" -name libbox3d.a | head -1)" "$root/linked-libs/$target/libbox3d.a"
echo "$target, $precision precision: $(ls -l "$root/linked-libs/$target/libbox3d.a")"
