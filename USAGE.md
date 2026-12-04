# Using box3d.c3l

> [!TIP]
> `import box3d;` gives you everything. If you know the Box3D C API, the [naming rules](#naming) tell
> you where each function went.

- [Naming](#naming): where each C function ends up, [joints](#joints), [math](#math)
- [Conveniences](#conveniences): what the bindings add on top of C
- [Error handling](#error-handling): functions that can fail return Optionals
- [Double precision](#double-precision): large worlds

## Naming

Three rules decide where a C function goes:

```mermaid
flowchart LR
  A["b3Body_GetPosition"] -- "takes an object first" --> B["body.get_position()<br/><i>a method</i>"]
  C["b3CreateBody"] -- "makes an object" --> D["body::create()<br/><i>in the object's module</i>"]
  E["b3MinFloat"] -- "anything else" --> F["box3d::min_float()<br/><i>in box3d</i>"]
```

| C                                     | C3                                     |
| ------------------------------------- | -------------------------------------- |
| `b3World_Step(world, dt, 4)`          | `world.step(dt)`                       |
| `b3DestroyBody(body)`                 | `body.destroy()`                       |
| `b3DefaultBodyDef()`                  | `body::default_def()`                  |
| `b3CreateHullShape(body, &def, hull)` | `shape::create_hull(body, &def, hull)` |
| `b3CreateRevoluteJoint(world, &def)`  | `joint::revolute::create(world, &def)` |
| `b3Add(a, b)`, `b3MulSV(s, v)`        | `a + b`, `s * v`                       |

Types drop the `b3` (`b3Vec3` → `Vec3`), and names are `snake_case`.

> [!TIP]
> A module can be named by its last part: `hull::create` is `box3d::geometry::hull::create`, and
> `revolute::create` is `box3d::joint::revolute::create`.

<details>
<summary>More examples</summary>

| C                                                         | C3                                                |
| --------------------------------------------------------- | ------------------------------------------------- |
| `b3Shape_GetAABB(shape)`, `b3AABB_Area(aabb)`             | `shape.get_aabb().area()`                         |
| `b3CloneHull(hull)`, `b3GetHullVertices(hull)`            | `hull.clone()`, `hull.get_vertices()`             |
| `b3CreateCylinder(...)`, `b3CreateHull(...)`              | `hull::create_cylinder(...)`, `hull::create(...)` |
| `b3ComputeSphereMass(&s, d)`, `b3RayCastCapsule(&c, &in)` | `s.compute_mass(d)`, `c.ray_cast(&in)`            |
| `b3MakeBoxHull(...)`                                      | `box3d::make_box_hull(...)`                       |
| `b3RotateVector(q, v)`, `b3MulMM(a, b)`                   | `q * v`, `a * b`                                  |
| `B3_ID_EQUALS(a, b)`, `b3AABB_Union(a, b)`                | `a == b`, `a.merge(b)`                            |
| `b3AABB`                                                  | `Aabb`                                            |
| `b3_dynamicBody`, `b3_bodyTypeCount`                      | `BodyType.DYNAMIC`, `BodyType.COUNT`              |
| `b3_colorRed`                                             | `HexColor.RED`                                    |
| `B3_MAX_WORKERS`, `B3_LINEAR_SLOP`                        | `MAX_WORKERS`, `linear_slop()`                    |
| `b3Vec3_zero`, `b3_nullBodyId`                            | `VEC3_ZERO`, `NULL_BODY_ID`                       |
| `b3Recording*`                                            | `Recording*` (`typedef Recording = void`)         |

The objects that get methods: world, body, shape, joint, contact, sphere, capsule, hull, mesh,
height field, compound, dynamic tree, recording, recording player, AABB, and the [math](#math) types.

</details>

### Joints

Each joint kind has its own id type, so calling the wrong kind's method doesn't compile:

```mermaid
flowchart LR
  R[RevoluteJointId] -- "converts by itself" --> J[JointId]
  W[WeldJointId] -- "converts by itself" --> J
  J -. "explicit cast" .-> R
```

```c3
RevoluteJointId door = joint::revolute::create(world, &def)!!;
door.set_motor_speed(1);   // a revolute method
door.get_body_a();         // and every JointId method
door.set_linear_hertz(1);  // a weld method: does not compile
```

### Math

`Vec3`, `Quat`, `Matrix3` and `Transform` have methods and operators:

| C                                  | C3                                          |
| ---------------------------------- | ------------------------------------------- |
| `b3Dot(a, b)`, `b3Cross(a, b)`     | `a.dot(b)`, `a.cross(b)`                    |
| `b3Length(v)`, `b3Normalize(v)`    | `v.length()`, `v.normalize()`               |
| `b3RotateVector(q, v)`             | `q.rotate(v)` or `q * v`                    |
| `b3MulMV(m, v)`, `b3Transpose(m)`  | `m.mul_vec(v)` or `m * v`, `m.transpose()`  |
| `b3TransformPoint(xf, p)`          | `xf.transform_point(p)` or `xf * p`         |
| `b3MakeQuatFromAxisAngle(axis, a)` | `box3d::make_quat_from_axis_angle(axis, a)` |

Functions that build a value (`make_*`) and the scalar helpers (`min_float`, `clamp_int`, ...)
stay in `box3d`.

> [!NOTE]
> `Pos` and `WorldTransform` methods keep their full name, like `p.offset_pos(v)`: in single
> precision they are `Vec3` and `Transform`, so a short name would clash.

## Conveniences

What the bindings add on top of the C API:

| Feature                             | C3                                       | Instead of                                 |
| ----------------------------------- | ---------------------------------------- | ------------------------------------------ |
| [Slices](#slices)                   | `body.get_shapes(&buf)`                  | `b3Body_GetShapes(body, buf, 8)`           |
| [Checked ids](#checked-ids)         | a stale id stops the program             | reading freed memory                       |
| [Typed callbacks](#typed-callbacks) | `world.@cast_ray(..., &hits, fn ...)`    | casting a `void*` context                  |
| Comparing ids                       | `a == b`                                 | `B3_ID_EQUALS(a, b)`                       |
| Printing                            | `io::printfn("%s", body.get_position())` | printing `x`, `y`, `z` by hand             |
| Typed user data                     | `body.@user_data(Entity)`                | `(Entity*)body.get_user_data()`            |
| Defaults                            | `world.step(dt)`, `shape.destroy()`      | `world.step(dt, 4)`, `shape.destroy(true)` |

### Slices

Wherever C takes a pointer and a count, C3 takes a slice. Functions that fill your buffer give back
the part they filled:

```c3
ShapeId[8] buf;
foreach (shape : body.get_shapes(&buf)) { ... }

HullData* rock = hull::create(points, 32)!;  // points is a Vec3[]
```

Events come as slices too:

```c3
world.step(1.0f / 60.0f);
foreach (e : world.get_contact_events().begin_touches()) {
  if (e.shape_id_a == player || e.shape_id_b == player) io::printn("player landed");
}
```

> [!TIP]
> No buffer at hand? `body.get_all_shapes(tmem)` allocates one of the right size. The same goes for
> `get_all_joints`, `get_all_contact_data` and `get_all_sensor_data`.

### Checked ids

Using a destroyed body, or a joint as the wrong kind, stops the program at that line:

```c3
body.destroy();
body.get_position();  // ERROR: invalid BodyId: null, destroyed or stale
```

> [!NOTE]
> The checks run in debug and safe builds. `-O3` removes them, so they cost nothing in release.

### Typed callbacks

Box3D queries call a function of yours for each hit. The `@` versions let that function receive your
data with its real type, and they reject a callback with the wrong signature at compile time:

```c3
struct Hits { int count; }

Hits hits;
world.@cast_ray(origin, translation, box3d::default_query_filter(), &hits,
  fn float(ShapeId s, Pos p, Vec3 n, float fraction, ulong mat, int tri, int child, Hits* h) {
    h.count++;
    return 1;  // keep going
  });
```

Every function taking a callback has one: `@overlap_aabb`, `@overlap_shape`, `@cast_shape`,
`@set_pre_solve_callback`, the tree and mesh queries...

## Error handling

Box3D functions that can fail return a C3 Optional:

| Fault             | When                                                  | For example                             |
| ----------------- | ----------------------------------------------------- | --------------------------------------- |
| `INVALID_INPUT`   | a `create` got a bad definition, or the world is busy | `body::create`, `joint::<kind>::create` |
| `GEOMETRY_FAILED` | the points make no valid shape                        | `hull::create`, `mesh::create`          |
| `IO_ERROR`        | a file is missing or can't be written                 | `recording::load_from_file`             |
| `INVALID_DATA`    | saved bytes are corrupt                               | `rec_player::create`                    |

```c3
fn HullData*? add_rock(WorldId world, Vec3[] points) {
  BodyDef body_def = body::default_def();
  BodyId rock = body::create(world, &body_def)!;  // ! passes the fault up
  HullData* hull = hull::create(points, 32)!;
  ShapeDef shape_def = shape::default_def();
  shape::create_hull(rock, &shape_def, hull)!;
  return hull;  // the shape uses the hull: keep it alive
}

if (catch err = add_rock(world, points)) {
  io::printfn("no rock: %s", err);  // box3d::GEOMETRY_FAILED
}
```

| Write                  | To                            |
| ---------------------- | ----------------------------- |
| `f()!`                 | pass the fault to your caller |
| `f()!!`                | stop the program on a fault   |
| `f() ?? fallback`      | use a fallback value          |
| `if (catch err = f())` | handle the fault yourself     |

> [!NOTE]
> Box3D logs why an input was invalid through `box3d::set_log_fcn`.

## Double precision

Far from the origin, floats lose precision. In double precision, world positions (`Pos`,
`WorldTransform`) become doubles. Everything else stays float.

1. Build the library in double precision:

   ```sh
   BOX3D_DOUBLE=1 lib/box3d.c3l/scripts/build-box3d.sh
   ```

   ```powershell
   $env:BOX3D_DOUBLE = '1'; powershell -ExecutionPolicy Bypass -File lib\box3d.c3l\scripts\build-box3d.ps1
   ```

2. Turn the feature on in `project.json` (or pass `-D BOX3D_DOUBLE_PRECISION` to `c3c`):

   ```json
   "features": [ "BOX3D_DOUBLE_PRECISION" ]
   ```

> [!WARNING]
> The library and the feature must match, or linking fails on `b3CreateWorld`.
> `box3d::is_double_precision()` tells you how the library was built.
