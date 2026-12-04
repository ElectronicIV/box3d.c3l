#!/usr/bin/env bash
# Build Box3D statically (single precision) and copy libbox3d.a into linked-libs/linux-x64.
# BOX3D_REV picks the upstream commit; the binding is written against the default one.
set -euo pipefail

BOX3D_REV="${BOX3D_REV:-c49bcc63b0a4adabab43042cdcafd6cf9d5cedf3}"
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="${BOX3D_WORK:-$root/box3d-build}"
plat="linux-x64"

if [[ ! -d "$work/src/.git" ]]; then
	mkdir -p "$work"
	git clone --quiet https://github.com/erincatto/box3d.git "$work/src"
fi
git -C "$work/src" fetch --quiet origin "$BOX3D_REV" 2>/dev/null || true
git -C "$work/src" -c advice.detachedHead=false checkout --quiet "$BOX3D_REV"

cmake -S "$work/src" -B "$work/build" -G Ninja \
	-DCMAKE_BUILD_TYPE=Release \
	-DBUILD_SHARED_LIBS=OFF \
	-DBOX3D_SAMPLES=OFF -DBOX3D_UNIT_TESTS=OFF -DBOX3D_BENCHMARKS=OFF \
	-DBOX3D_VALIDATE=OFF -DBOX3D_DOUBLE_PRECISION=OFF
cmake --build "$work/build" --parallel

mkdir -p "$root/linked-libs/$plat"
cp "$(find "$work/build" -name libbox3d.a | head -1)" "$root/linked-libs/$plat/libbox3d.a"
ls -l "$root/linked-libs/$plat/libbox3d.a"
