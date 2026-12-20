# box3d.c3l

[![CI](https://github.com/ElectronicIV/box3d.c3l/actions/workflows/ci.yml/badge.svg)](https://github.com/ElectronicIV/box3d.c3l/actions/workflows/ci.yml)
[![C3](https://img.shields.io/badge/C3-0.8.7+-blue)](https://c3-lang.org)
[![Box3D](https://img.shields.io/badge/Box3D-c49bcc6-orange)](https://github.com/erincatto/box3d/commit/c49bcc63b0a4adabab43042cdcafd6cf9d5cedf3)
[![License: Zlib](https://img.shields.io/badge/license-zlib-green)](LICENSE)

C3 bindings for [Box3D](https://github.com/erincatto/box3d), Erin Catto's 3D physics engine.

The whole public C API is bound: every exported function, type and constant, plus the header's
inline math and helper functions translated to C3. Single and double precision.

## Info

- Requires C3 0.8.7 or newer.
- Generated from `erincatto/box3d` @ `c49bcc6`. Every type's size and alignment is checked with
  `$assert`, so a header change that breaks layout fails at compile time.
- Layout:

  | Path                        | Contents                                                           |
  | --------------------------- | ------------------------------------------------------------------ |
  | `src/<group>.c3i`           | Types, constants and extern functions of one group                 |
  | `src/<group>.c3`            | Its function bodies: translated inline functions, wrappers         |
  | `scripts/gen-binding.py`    | Generator for everything under `src/`, code in `scripts/binding/`  |
  | `scripts/binding/tables.py` | What gets generated: objects, Optionals, method names, slices, ... |
  | `scripts/build-box3d.*`     | Build Box3D into `linked-libs/<platform>/`                         |
  | `scripts/test.sh`           | Build both precisions and run `test/binding_test.c3` against each  |

  `<group>` is the Doxygen group Box3D documents a declaration under (`world`, `body`, `hull`,
  ...), else its header. Joints, shape geometries and math have their own directory, like their modules:
  `joint/revolute.c3i` is `box3d::joint::revolute`, `geometry/hull.c3i` is
  `box3d::geometry::hull`, and `math/vec3.c3i` holds the `Vec3` methods.

## Use (git submodule)

```sh
git submodule add https://github.com/ElectronicIV/box3d.c3l lib/box3d.c3l
lib/box3d.c3l/scripts/build-box3d.sh
```

Then in `project.json`:

```json
"dependency-search-paths": [ "lib" ],
"dependencies": [ "box3d" ]
```

> [!NOTE]
> The repository holds the bindings only. The build script clones Box3D at the pinned commit, builds
> a static library and puts it in `linked-libs/<platform>/`. Set `BOX3D_WORK` to choose where it
> builds (default `box3d-build/`); set `BOX3D_REV` to build another commit; set `BOX3D_DOUBLE=1` for
> [double precision](USAGE.md#double-precision).

| Platform                   | C3 target                    | Build with                                                         | Needs                                            |
| -------------------------- | ---------------------------- | ------------------------------------------------------------------ | ------------------------------------------------ |
| Linux x64, ARM64           | `linux-x64`, `linux-aarch64` | `scripts/build-box3d.sh`                                           | git, cmake, a C/C++ compiler                     |
| macOS Intel, Apple silicon | `macos-x64`, `macos-aarch64` | `scripts/build-box3d.sh`                                           | git, cmake, Xcode command line tools             |
| Windows x64                | `windows-x64`                | `powershell -ExecutionPolicy Bypass -File scripts\build-box3d.ps1` | git, cmake, Visual Studio with the C++ workload  |
| Web (WebAssembly)          | `emscripten`                 | `scripts/build-box3d.sh emscripten`                                | git, cmake, [Emscripten](https://emscripten.org) |

The library lands in `linked-libs/<target>/`.

> [!TIP]
> `scripts/build-box3d.sh` builds for the machine it runs on. A Mac can also build the other Mac
> target (`scripts/build-box3d.sh macos-x64` on Apple silicon).

> [!NOTE]
> **Web.** `c3c compile --target emscripten` writes a `.js` and a `.wasm`: run it with node, or load
> the `.js` from a page. Box3D is built without pthreads, so the simulation runs on one thread and a
> page needs no cross-origin isolation.
>
> **Windows.** The library is built with the static CRT (`/MT`), matching `"wincrt" : "static"` in
> the manifest.

## Example

```c3
import std::io;
import box3d;

fn void main() {
    WorldDef world_def = world::default_def();
    world_def.gravity  = { 0.0f, -10.0f, 0.0f };
    WorldId  world     = world::create(&world_def)!!;
    defer world.destroy();

    ShapeDef shape_def = shape::default_def();

    BodyDef ground_def = body::default_def();
    BodyId  ground     = body::create(world, &ground_def)!!;
    BoxHull ground_box = box3d::make_box_hull(20.0f, 1.0f, 20.0f);
    shape::create_hull(ground, &shape_def, &ground_box.base)!!;

    BodyDef body_def  = body::default_def();
    body_def.type     = DYNAMIC;
    body_def.position = { 0.0f, 4.0f, 0.0f };
    BodyId  body      = body::create(world, &body_def)!!;
    BoxHull cube      = box3d::make_cube_hull(0.5f);
    shape::create_hull(body, &shape_def, &cube.base)!!;

    for (int i = 0; i < 120; i++)
        world.step(1.0f / 60.0f, 4);
    io::printfn("y = %.3f", body.get_position().y); // 1.500, resting on the ground
}
```

## Documentation

[USAGE.md](USAGE.md) covers how the C API maps to C3:

- [Naming](USAGE.md#naming): `b3Body_GetPosition(body)` is `body.get_position()`, `b3CreateBody` is `body::create`
- [Conveniences](USAGE.md#conveniences): slices, `==` on ids, printing, checked ids, typed callbacks
- [Error handling](USAGE.md#error-handling): failing functions return Optionals
- [Double precision](USAGE.md#double-precision): building and enabling large world mode

## Regenerating

After building (so `box3d-build/src` holds the Box3D checkout):

```sh
scripts/gen-binding.py
```

It rewrites `src/` from clang's AST of the headers, read once per precision. What differs between
the two precisions (`Pos`, `WorldTransform` and the structs holding them) is written twice, in
sections gated on the `BOX3D_DOUBLE_PRECISION` feature at the end of the file. Needs python3 and
clang 19 or newer. Pass `--include DIR` to use other Box3D headers.

### Testing

```sh
scripts/test.sh             # this machine
scripts/test.sh emscripten  # the web, run with node
```

It builds Box3D in both precisions and runs `test/binding_test.c3` against each. CI runs it on Linux x64
and checks that `src/` matches the generator.

### Box3D updates

The [Update Box3D](.github/workflows/update-box3d.yml) workflow checks Box3D every day. When there
are new commits, it moves the pin, regenerates `src/`, runs CI and opens a pull request that says
whether the tests passed and lists the upstream commits. Before merging, look at the `src/` diff:
new API may want an entry in `scripts/binding/tables.py` (an Optional, a slice, a rename).

To move to a commit by hand, change the default `BOX3D_REV` in both build scripts and the README
badge, then rebuild, regenerate and run `scripts/test.sh`.

## License

zlib for the bindings.

> [!IMPORTANT]
> Box3D itself is MIT, © Erin Catto: a program that ships Box3D must include its copyright and license notice.
