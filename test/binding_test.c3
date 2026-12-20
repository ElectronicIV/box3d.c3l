// Test of the binding against the Box3D library in linked-libs/<target>/: a short
// simulation, then one check per binding feature (methods, slices, events, typed callbacks,
// Optionals, operators, ==, user data). Prints each failed check; exits with 1 if any failed.
//
//   c3c compile-run test/binding_test.c3 --libdir .. --lib box3d    (from the repository root)
//   c3c compile-run test/binding_test.c3 --libdir .. --lib box3d -D BOX3D_DOUBLE_PRECISION
module binding_test;
import std::io;
import std::math @norecurse;
import box3d;

int failed;
int passed;

macro check(bool ok, String what)
{
	if (ok)
	{
		passed++;
	}
	else
	{
		failed++;
		io::printfn("FAIL %s", what);
	}
}

macro bool near(a, b, tolerance = 1e-4) => math::abs(a - b) <= tolerance;

fn bool same(Vec3 a, Vec3 b) => near(a.x, b.x) && near(a.y, b.y) && near(a.z, b.z);

struct Hits
{
	int count;
	ShapeId closest;
	float fraction;
}

struct Entity
{
	String name;
}

int log_count;

fn void count_log(ZString message)
{
	log_count++;
}

fn int main()
{
	box3d::set_log_fcn(&count_log);
	$if $feat(BOX3D_DOUBLE_PRECISION):
		check(box3d::is_double_precision(), "library built in double precision");
	$else
		check(!box3d::is_double_precision(), "library built in single precision");
	$endif

	WorldDef world_def = world::default_def();
	world_def.gravity = { 0, -10, 0 };
	WorldId world = world::create(&world_def)!!;
	defer world.destroy();
	ShapeDef shape_def = shape::default_def();
	shape_def.enable_contact_events = true;

	BodyDef ground_def = body::default_def();
	BodyId ground = body::create(world, &ground_def)!!;
	BoxHull ground_box = box3d::make_box_hull(20, 1, 20);
	ShapeId ground_shape = shape::create_hull(ground, &shape_def, &ground_box.base)!!;

	Entity player = { "player" };
	BodyDef body_def = body::default_def();
	body_def.type = DYNAMIC;
	body_def.position = { 0, 4, 0 };
	body_def.user_data = &player;
	BodyId cube = body::create(world, &body_def)!!;
	BoxHull cube_hull = box3d::make_cube_hull(0.5f);
	ShapeId cube_shape = shape::create_hull(cube, &shape_def, &cube_hull.base)!!;

	// Simulation: the cube falls and rests on the ground (top at y = 1, half size 0.5).
	int touches;
	for (int i = 0; i < 120; i++)
	{
		world.step(1.0f / 60.0f);
		foreach (e : world.get_contact_events().begin_touches())
		{
			if (e.shape_id_a == cube_shape || e.shape_id_b == cube_shape) touches++;
		}
	}
	check(near(cube.get_position().y, 1.5, 1e-2), "the cube rests on the ground");
	check(touches == 1, "one begin touch event");

	// Methods, slices, ==, user data
	ShapeId[4] buf;
	ShapeId[] shapes = cube.get_shapes(&buf);
	check(shapes.len == 1 && shapes[0] == cube_shape, "get_shapes fills a slice");
	check(cube.get_all_shapes(tmem).len == 1, "get_all_shapes allocates");
	check(cube != ground, "ids compare with ==");
	check(cube.@user_data(Entity).name == "player", "typed user data");
	check(cube_shape.get_body() == cube, "shape.get_body()");

	// Typed callback: a ray down through the cube and the ground hits both.
	Hits hits = { .fraction = 2 };
	world.@cast_ray({ 0, 5, 0 }, { 0, -10, 0 }, box3d::default_query_filter(), &hits,
		fn float(ShapeId s, Pos p, Vec3 n, float fraction, ulong material, int tri, int child, Hits* h) {
			h.count++;
			if (fraction < h.fraction)
			{
				h.fraction = fraction;
				h.closest = s;
			}
			return 1;
		});
	check(hits.count == 2, "ray hits the cube and the ground");
	check(hits.closest == cube_shape, "the cube is the closest hit");
	check(world.cast_ray_closest({ 0, 5, 0 }, { 0, -10, 0 }, box3d::default_query_filter()).shape_id == cube_shape,
		"cast_ray_closest");

	// Math: operators and methods
	Vec3 a = { 1, 2, 3 };
	Vec3 b = { 4, 5, 6 };
	check(same(a + b, { 5, 7, 9 }), "Vec3 +");
	check(a.dot(b) == 32, "Vec3.dot");
	check(same(a.cross(b), { -3, 6, -3 }), "Vec3.cross");
	Quat q = box3d::make_quat_from_axis_angle({ 0, 0, 1 }, (float)math::PI / 2);
	check(same(q * (Vec3){ 1, 0, 0 }, { 0, 1, 0 }), "Quat * Vec3 rotates");
	Aabb box = { { 0, 0, 0 }, { 1, 1, 1 } };
	Aabb merged = box.merge({ { -1, -1, -1 }, { 0, 0, 0 } });
	check(same(merged.lower_bound, { -1, -1, -1 }) && same(merged.upper_bound, { 1, 1, 1 }), "Aabb.merge");

	// Geometry
	Sphere sphere = { .center = { 0, 0, 0 }, .radius = 1 };
	check(near(sphere.compute_mass(1).mass, 4.18879, 1e-3), "sphere mass");
	Vec3[8] corners;
	for (int i = 0; i < 8; i++) corners[i] = { i & 1 ? 1 : -1, i & 2 ? 1 : -1, i & 4 ? 1 : -1 };
	HullData* hull = hull::create(&corners, 16)!!;
	check(hull.vertex_count == 8, "hull of a cube has 8 vertices");
	hull.destroy();

	// Optionals: degenerate points make no hull.
	Vec3[3] line = { { 0, 0, 0 }, { 1, 0, 0 }, { 2, 0, 0 } };
	if (catch err = hull::create(&line, 16))
	{
		check(err == box3d::GEOMETRY_FAILED, "a degenerate hull fails with GEOMETRY_FAILED");
	}
	else
	{
		check(false, "a degenerate hull fails");
	}

	// Destroying
	cube.destroy();
	check(!cube.is_valid(), "a destroyed body is invalid");
	check(ground.get_all_shapes(tmem).len == 1 && ground_shape.is_valid(), "the ground is untouched");

	io::printfn("%s precision: %d passed, %d failed", box3d::is_double_precision() ? "double" : "single", passed, failed);
	return failed ? 1 : 0;
}
