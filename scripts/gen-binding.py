#!/usr/bin/env python3
"""Generate the C3 binding for Box3D from its C headers.

Reads clang's JSON AST of box3d/box3d.h, once per precision, and writes src/ (entirely
generated):
  <group>.c3i   types, constants and extern functions
  <group>.c3    function bodies: the headers' static inline functions translated to C3, the
                wrappers (Optionals: FAULTS, OPTIONAL; slices: SLICE_PARAMS), conveniences
                (STRUCT_SLICES, ALLOC_GETTERS, FORMATS, typed callback macros, user data) and
                operators (OPERATORS, == on ids)
  callback.c3i  the generic box3d::callback <Context> module behind the typed callback macros
<group> is the Doxygen group Box3D files a declaration under (body, world, hull, ...), else its
header; joint groups go in joint/ (revolute_joint -> joint/revolute), the shape geometries in
geometry/ (GEOMETRY_GROUPS), and the math group, split by type, in math/ (MATH_FILES). Math
functions are methods of their first parameter (MATH_METHODS). Functions become methods of
an object's handle, functions of the object's module, or stay in box3d (see OBJECTS):
b3Body_GetPosition -> BodyId.get_position, b3CreateBody -> box3d::body::create. Each joint kind
gets its own id type (RevoluteJointId). Methods of an id require it to be valid (ID_OBJECTS), a
joint kind's the right kind. A declaration that comes out the same in both precisions is written
once; one that differs (Pos, WorldTransform, the structs holding them, their layout checks) is
written in each precision's own module section, gated on the BOX3D_DOUBLE_PRECISION feature.

The tables named above are in binding/tables.py, the place to change what is generated. The
rest of binding/:
  names.py          C names to C3 names; Obj and Place, where a function goes
  clang.py          running clang: the JSON AST, macros, Doxygen groups, doc comments
  typemap.py        C types to C3 types
  translate.py      C expressions and statements to C3 (inline function bodies)
  generator.py      Generator: reads one precision's headers, places functions, fills sections
  declarations.py   its methods for structs, enums, typedefs, constants, macros
  functions.py      its methods for externs, wrappers, inline functions, contracts, operators
  conveniences.py   its methods for struct slices, get_all_<x>, ==, printing, typed callbacks
  writer.py         merges the precisions and writes src/

Usage: scripts/gen-binding.py [--include DIR]
DIR is the Box3D include directory. It defaults to $BOX3D_WORK/src/include, i.e. the checkout
made by build-box3d.sh. Needs clang 20 or newer (older ones are untested). Struct sizes and
alignments are laid out by clang for each of LAYOUT_TARGETS (64-bit Linux, macOS and Windows, and
wasm32), so the generated $asserts hold on every supported target.
"""

import argparse
import os
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True  # no __pycache__ in the repository
sys.path.insert(0, str(Path(__file__).resolve().parent))

from binding.names import GenError  # noqa: E402
from binding.writer import write_binding  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    work = Path(os.environ.get("BOX3D_WORK", ROOT / "box3d-build"))
    ap.add_argument("--include", default=str(work / "src" / "include"))
    ap.add_argument("--out", default=str(ROOT / "src"))
    args = ap.parse_args()

    include = Path(args.include)
    if not (include / "box3d" / "box3d.h").exists():
        sys.exit(
            f"box3d/box3d.h not found under {include}: run scripts/build-box3d.sh first or pass --include"
        )
    rev = (
        subprocess.run(
            ["git", "-C", str(include), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        or "unknown"
    )
    write_binding(include, Path(args.out), rev)


if __name__ == "__main__":
    try:
        main()
    except GenError as e:
        sys.exit(f"gen-binding: {e}")
