# box3d.c3l

[![C3](https://img.shields.io/badge/C3-0.8.6+-blue)](https://c3-lang.org)
[![Box3D](https://img.shields.io/badge/Box3D-c49bcc6-orange)](https://github.com/erincatto/box3d/commit/c49bcc63b0a4adabab43042cdcafd6cf9d5cedf3)
[![License: Zlib](https://img.shields.io/badge/license-zlib-green)](LICENSE)

C3 bindings for [Box3D](https://github.com/erincatto/box3d), Erin Catto's 3D physics engine.

The whole public C API is bound: every exported function, type and constant, plus the header's
inline math and helper functions translated to C3. Single and double precision.

## Info

- Requires C3 0.8.6 or newer.
- Generated from `erincatto/box3d` @ `c49bcc6`. Every type's size and alignment is checked with
  `$assert`, so a header change that breaks layout fails at compile time.
- Layout:

  | Path                                | Contents                                                        |
  | ----------------------------------- | --------------------------------------------------------------- |
  | `src/<precision>/<group>.c3i`       | Types, constants and extern functions of one group              |
  | `src/<precision>/<group>_inline.c3` | Its inline functions (an interface file may not contain bodies) |
  | `scripts/gen-binding.py`            | Generator for everything under `src/<precision>/`               |
  | `scripts/build-box3d.*`             | Build Box3D into `linked-libs/<platform>/`                      |

  `<precision>` is `single` or `double`; see [Double precision](#double-precision). `<group>` is the
  Doxygen group Box3D documents the declaration under (`world`, `body`, `shape`, `hull`,
  `revolute_joint`, ...), or else its header (`id`, `constants`, `math`, ...).

## Naming

Module `box3d`, with a submodule per C function prefix: `b3Body_GetPosition` is
`box3d::body::get_position`, called as `body::get_position(...)` after `import box3d;`. Functions
without a prefix stay in `box3d`, as in C: `b3CreateBody` is `box3d::create_body`. `@cname` keeps the
exact C symbol.

| Kind                   | C                                              | C3                                            |
| ---------------------- | ---------------------------------------------- | --------------------------------------------- |
| Prefixed function      | `b3World_Step`, `b3Body_GetPosition`           | `world::step`, `body::get_position`           |
| Prefixed inline        | `b3AABB_Contains`, `b3DynamicTree_GetAABB`     | `aabb::contains`, `dynamic_tree::get_aabb`    |
| Free function          | `b3CreateWorld`, `b3MakeBoxHull`               | `box3d::create_world`, `box3d::make_box_hull` |
| Type                   | `b3WorldDef`, `b3Vec3`                         | `WorldDef`, `Vec3`                            |
| All-caps type          | `b3AABB`                                       | `Aabb`                                        |
| Enum member            | `b3_dynamicBody`, `b3_bodyTypeCount`           | `BodyType.DYNAMIC`, `BodyType.COUNT`          |
| Enum with values       | `b3_colorRed`                                  | `HexColor.RED` (`constdef`)                   |
| Constant               | `B3_MAX_WORKERS`                               | `MAX_WORKERS`                                 |
| Length-unit constant   | `B3_LINEAR_SLOP`                               | `linear_slop()`                               |
| Static constant        | `b3Vec3_zero`, `b3_nullBodyId`                 | `VEC3_ZERO`, `NULL_BODY_ID`                   |
| Function pointer field | `b3DebugDraw.DrawSegmentFcn`                   | `DrawSegmentFcn draw_segment_fcn`             |
| Id macro               | `B3_IS_NULL`, `B3_IS_NON_NULL`, `B3_ID_EQUALS` | `is_null`, `is_non_null`, `id_equals`         |
| Opaque type            | `b3Recording`, `b3RecPlayer`                   | `typedef X = void`, used through pointers     |

- Functions are `snake_case` with the `b3` prefix stripped; `Type_Method` becomes `type::method`.
- Types drop the prefix. All-caps names are capitalized because C3 requires it. Struct fields and
  parameters are `snake_case`.
- Enum members drop the words they all share, and a trailing count member becomes `COUNT`. Enums
  with explicit values (flags, colors) are `constdef`.
- Constants drop `B3_`. The ones that depend on the length unit are macros.
- Callbacks are `fn` aliases. Function pointer fields get a named alias.

## Error handling

The Box3D functions that report failure through their return value return a C3 Optional instead:

| Fault                    | Returned by                                                                                    | When                                                     |
| ------------------------ | ---------------------------------------------------------------------------------------------- | -------------------------------------------------------- |
| `box3d::INVALID_INPUT`   | every `create_*` returning an id: `create_world`, `create_body`, shapes, joints                | invalid def, locked world (in a callback), limit reached |
| `box3d::GEOMETRY_FAILED` | `create_hull`, `create_mesh`, `create_compound`, `clone_hull`, the procedural hulls and meshes | degenerate or too complex input                          |
| `box3d::IO_ERROR`        | `load_height_field`, `load_recording_from_file`, `save_recording_to_file`                      | missing file, unwritable path, wrong content             |
| `box3d::INVALID_DATA`    | `validate_compound`, `create_player`                                                           | serialized bytes fail validation                         |

```c3
// Adds a rock made from a point cloud. The shape references the hull: keep it alive.
fn HullData*? add_rock(WorldId world, Vec3[] points)
{
	BodyDef body_def = box3d::default_body_def();
	BodyId body = box3d::create_body(world, &body_def)!;      // ! passes the fault up
	HullData* hull = box3d::create_hull(points.ptr, points.len, 32)!;
	ShapeDef shape_def = box3d::default_shape_def();
	box3d::create_hull_shape(body, &shape_def, hull)!;
	return hull;
}

if (catch err = add_rock(world, points)) io::printfn("no rock: %s", err); // box3d::GEOMETRY_FAILED
```

Box3D gives no detail beyond failure, so there is one fault per kind of failure; for invalid input
it logs the reason through `box3d::set_log_fcn`. The raw C functions are kept as `c_<name>`, private
to the module. Everything else keeps its C signature: a stale or destroyed id is a programmer error
that Box3D only asserts on in debug builds.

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
> [double precision](#double-precision).

| Platform | Command                                                            | Output                              | Needs                                           |
| -------- | ------------------------------------------------------------------ | ----------------------------------- | ----------------------------------------------- |
| Linux    | `scripts/build-box3d.sh`                                           | `linked-libs/linux-x64/libbox3d.a`  | git, cmake, ninja, a C compiler                 |
| Windows  | `powershell -ExecutionPolicy Bypass -File scripts\build-box3d.ps1` | `linked-libs/windows-x64/box3d.lib` | git, cmake, Visual Studio with the C++ workload |

> [!TIP]
> On Windows the library is built with the static CRT (`/MT`), matching `"wincrt" : "static"` in the
> manifest.

## Example

```c3
import std::io;
import box3d;

fn void main() {
	  WorldDef world_def = box3d::default_world_def();
	  world_def.gravity  = { 0.0f, -10.0f, 0.0f };
	  WorldId  world     = box3d::create_world(&world_def)!!;
		defer box3d::destroy_world(world);

	  ShapeDef shape_def = box3d::default_shape_def();

	  BodyDef ground_def = box3d::default_body_def();
	  BodyId  ground     = box3d::create_body(world, &ground_def)!!;
	  BoxHull ground_box = box3d::make_box_hull(20.0f, 1.0f, 20.0f);
	  box3d::create_hull_shape(ground, &shape_def, &ground_box.base)!!;

	  BodyDef body_def  = box3d::default_body_def();
	  body_def.type     = DYNAMIC;
	  body_def.position = { 0.0f, 4.0f, 0.0f };
	  BodyId  body      = box3d::create_body(world, &body_def)!!;
	  BoxHull cube      = box3d::make_cube_hull(0.5f);
	  box3d::create_hull_shape(body, &shape_def, &cube.base)!!;

	  for (int i = 0; i < 120; i++) {
        world::step(world, 1.0f / 60.0f, 4);
	  }
	  io::printfn("y = %.3f", body::get_position(body).y); // 1.500, resting on the ground
}
```

## Double precision

Box3D has a large world mode: world positions (`Pos`, `WorldTransform`) become doubles, so
coordinates stay accurate far from the origin, while everything local (`Vec3`, `Quat`, shapes,
velocities) stays float. In single precision `Pos` is just an alias of `Vec3`.

1. Build the double precision library (it replaces the single one, same file name):

   ```sh
   BOX3D_DOUBLE=1 lib/box3d.c3l/scripts/build-box3d.sh
   ```

   ```powershell
   $env:BOX3D_DOUBLE = '1'; powershell -ExecutionPolicy Bypass -File lib\box3d.c3l\scripts\build-box3d.ps1
   ```

2. Enable the feature in `project.json`, which compiles `src/double/` instead of `src/single/`:

   ```json
   "features": [ "BOX3D_DOUBLE_PRECISION" ]
   ```

   or pass `-D BOX3D_DOUBLE_PRECISION` to `c3c`.

> [!WARNING]
> The feature and the library must match. If they don't, the link fails with an undefined
> `b3CreateWorld` or `b3CreateWorldDoublePrecision`: Box3D renames that function in double builds
> precisely so a mismatch can't link. `box3d::is_double_precision()` reports what the library was
> built with.

## Regenerating

After building (so `box3d-build/src` holds the Box3D checkout):

```sh
scripts/gen-binding.py
```

It rewrites `src/single/` and `src/double/` from clang's AST of the headers, read once per precision.
Needs python3 and clang. Pass `--include DIR` to use other Box3D headers.

<details>
<summary>Moving to a new Box3D commit</summary>

1. Change the default `BOX3D_REV` in both build scripts.
2. Rebuild Box3D.
3. Regenerate the bindings.
4. Compile: the `$assert`s catch any layout mismatch.

</details>

## License

zlib for the bindings.

> [!IMPORTANT]
> Box3D itself is MIT, © Erin Catto: a program that ships Box3D must include its copyright and license notice.
