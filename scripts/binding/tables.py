"""The tables that decide what is generated and how: the knobs to edit."""


# C library functions the inline functions call, and their C3 replacement. Anything else is
# declared as a private extern with the C name.
LIBC_CALLS = {
    "sqrtf": "math::sqrt",
    "sqrt": "math::sqrt",
    "fabsf": "math::abs",
    "fabs": "math::abs",
}


# Object-like macros that are configuration switches, not API.
SKIP_MACROS = {"B3_ENABLE_VALIDATION"}


# Error handling. Box3D reports failure through its return value; these functions get a C3
# wrapper returning an Optional, and their extern becomes c_<name> @private. Every b3Create*
# returning an id is wrapped with INVALID_INPUT (Box3D returns a null id when it rejects the def,
# the world is locked or a limit is reached). The others are listed: C name -> fault. A NULL
# pointer or false return is the failure.
# Features the binding checks, declared so c3c knows them (checking an undeclared one is
# deprecated). Enabled with `-D NAME` or "features" in project.json.
FEATURES = """\
<* Double precision (large worlds): world positions (Pos, WorldTransform) become doubles. The
   Box3D library must be built in double precision too (BOX3D_DOUBLE=1). *>
$featdef BOX3D_DOUBLE_PRECISION;
"""

FAULTS = """\
// Box3D rejected the input: an invalid definition, a locked world (creating from inside a
// callback) or a limit reached. Box3D logs the reason through its log function.
faultdef INVALID_INPUT;
// The geometry could not be built: degenerate or too complex input.
faultdef GEOMETRY_FAILED;
// A file could not be read or written, or its content is not what Box3D expects.
faultdef IO_ERROR;
// Serialized data failed validation.
faultdef INVALID_DATA;
"""


OPTIONAL = {
    "b3CreateHull": "GEOMETRY_FAILED",
    "b3CreateCylinder": "GEOMETRY_FAILED",
    "b3CreateCone": "GEOMETRY_FAILED",
    "b3CreateRock": "GEOMETRY_FAILED",
    "b3CreateComplexHull": "GEOMETRY_FAILED",
    "b3CloneHull": "GEOMETRY_FAILED",
    "b3CloneAndTransformHull": "GEOMETRY_FAILED",
    "b3CreateMesh": "GEOMETRY_FAILED",
    "b3CreateGridMesh": "GEOMETRY_FAILED",
    "b3CreateWaveMesh": "GEOMETRY_FAILED",
    "b3CreateTorusMesh": "GEOMETRY_FAILED",
    "b3CreateBoxMesh": "GEOMETRY_FAILED",
    "b3CreateHollowBoxMesh": "GEOMETRY_FAILED",
    "b3CreatePlatformMesh": "GEOMETRY_FAILED",
    "b3CreateCompound": "GEOMETRY_FAILED",
    "b3LoadHeightField": "IO_ERROR",
    "b3LoadRecordingFromFile": "IO_ERROR",
    "b3SaveRecordingToFile": "IO_ERROR",
    "b3ValidateCompound": "INVALID_DATA",
    "b3CreatePlayer": "INVALID_DATA",
}


# The objects of the API: C name -> (C type of its handle, C3 module). A function becomes a
# method on the handle when its first parameter is the handle and its name mentions the object
# (b3Body_GetPosition, b3DestroyBody -> BodyId.destroy, b3CloneHull -> HullData.clone), and a
# function of the object's module when it returns the handle or is the object's Default...Def
# (b3CreateBody -> body::create, b3CreateCylinder -> hull::create_cylinder). Joint kinds
# (b3RevoluteJoint_*) are added automatically, each with its own id type and module
# joint::<kind>. Everything else stays in box3d.
OBJECTS = {
    "World": ("b3WorldId", "world"),
    "Body": ("b3BodyId", "body"),
    "Shape": ("b3ShapeId", "shape"),
    "Joint": ("b3JointId", "joint"),
    "Contact": ("b3ContactId", "contact"),
    "DynamicTree": ("b3DynamicTree*", "dynamic_tree"),
    "Recording": ("b3Recording*", "recording"),
    "RecPlayer": ("b3RecPlayer*", "rec_player"),
    "AABB": ("b3AABB", "aabb"),
    "Hull": ("b3HullData*", "geometry::hull"),
    "Mesh": ("b3MeshData*", "geometry::mesh"),
    "HeightField": ("b3HeightFieldData*", "geometry::height_field"),
    "Compound": ("b3CompoundData*", "geometry::compound"),
    "Sphere": ("b3Sphere*", "geometry::sphere"),
    "Capsule": ("b3Capsule*", "geometry::capsule"),
}


# The shape geometries: their groups go in geometry/, like their modules (box3d::geometry::hull).
GEOMETRY_GROUPS = {"geometry", "sphere", "capsule", "hull", "mesh", "height_field", "compound"}


# Math functions that are methods of their first parameter: C name -> method name. The rest of
# the math group stays in box3d: scalar helpers, constructors (b3Make*), and functions whose first
# vector is not "the object" (b3SegmentDistance(p1, q1, p2, q2)). Pos and WorldTransform methods
# keep their full name: in single precision they are Vec3 and Transform, so b3SubPos can't be sub.
MATH_METHODS = {
    # Vec3
    "b3Add": "add", "b3Sub": "sub", "b3Mul": "mul", "b3Neg": "neg", "b3Dot": "dot",
    "b3Cross": "cross", "b3Abs": "abs", "b3Min": "min", "b3Max": "max", "b3Sign": "sign",
    "b3Perp": "perp", "b3Lerp": "lerp", "b3Clamp": "clamp", "b3Length": "length",
    "b3LengthSquared": "length_squared", "b3Distance": "distance",
    "b3DistanceSquared": "distance_squared", "b3Normalize": "normalize",
    "b3IsNormalized": "is_normalized", "b3SafeScale": "safe_scale", "b3MulAdd": "mul_add",
    "b3MulSub": "mul_sub", "b3IsValidVec3": "is_valid", "b3ToPos": "to_pos",
    # Quat
    "b3MulQuat": "mul", "b3InvMulQuat": "inv_mul", "b3DotQuat": "dot", "b3NLerp": "nlerp",
    "b3Conjugate": "conjugate", "b3NegateQuat": "negate", "b3NormalizeQuat": "normalize",
    "b3IsNormalizedQuat": "is_normalized", "b3IsValidQuat": "is_valid",
    "b3RotateVector": "rotate", "b3InvRotateVector": "inv_rotate", "b3GetQuatAngle": "get_angle",
    "b3GetTwistAngle": "get_twist_angle", "b3GetSwingAngle": "get_swing_angle",
    # Matrix3
    "b3AddMM": "add", "b3SubMM": "sub", "b3MulMM": "mul", "b3MulMV": "mul_vec",
    "b3NegateMat3": "negate", "b3AbsMatrix3": "abs", "b3Det": "det", "b3Transpose": "transpose",
    "b3InvertMatrix": "invert", "b3InvertT": "invert_t", "b3Solve3": "solve",
    "b3IsValidMatrix3": "is_valid",
    # Transform
    "b3MulTransforms": "mul", "b3InvMulTransforms": "inv_mul", "b3InvertTransform": "invert",
    "b3TransformPoint": "transform_point", "b3InvTransformPoint": "inv_transform_point",
    "b3IsValidTransform": "is_valid",
    # Pos
    "b3ToVec3": "to_vec3", "b3SubPos": "sub_pos", "b3OffsetPos": "offset_pos",
    "b3LerpPosition": "lerp_position", "b3IsValidPosition": "is_valid_position",
    # WorldTransform
    "b3MulWorldTransforms": "mul_world_transforms",
    "b3InvMulWorldTransforms": "inv_mul_world_transforms",
    "b3TransformWorldPoint": "transform_world_point",
    "b3InvTransformWorldPoint": "inv_transform_world_point",
    "b3ToRelativeTransform": "to_relative_transform",
    "b3IsValidWorldTransform": "is_valid_world_transform",
}


MATH_TYPES = ["b3Vec3", "b3Quat", "b3Matrix3", "b3Transform", "b3Pos", "b3WorldTransform"]


# What Pos and WorldTransform are in single precision: their method names must not collide.
SINGLE_ALIASES = {"Pos": "Vec3", "WorldTransform": "Transform"}


# The math group, split by type into math/: C3 type -> file.
MATH_FILES = {"Vec3": "vec3", "Pos": "vec3", "Quat": "quat", "Matrix3": "matrix3",
              "Transform": "transform", "WorldTransform": "transform", "Aabb": "aabb"}


MATH_CONST_PREFIXES = {"Vec3": "vec3", "Quat": "quat", "Mat3": "matrix3", "Matrix3": "matrix3",
                       "Transform": "transform", "WorldTransform": "transform", "AABB": "aabb"}


# Other words that name an object in function names: b3CreatePlayer.
OBJECT_ALIASES = {"Player": "RecPlayer"}


# Value types: never placed by return type (b3MakeAABB stays box3d::make_aabb).
VALUE_OBJECTS = {"AABB"}


# Math functions that also get an operator, as a method of their first operand. A float first
# operand makes a symmetric operator on the second (s * v and v * s). Skipped where a type is
# an alias (Pos is Vec3 in single precision).
OPERATORS = [
    ("b3Add", "+"),
    ("b3Sub", "-"),
    ("b3Neg", "-"),
    ("b3MulSV", "*"),
    ("b3MulQuat", "*"),
    ("b3RotateVector", "*"),
    ("b3AddMM", "+"),
    ("b3SubMM", "-"),
    ("b3NegateMat3", "-"),
    ("b3MulMM", "*"),
    ("b3MulMV", "*"),
    ("b3MulSM", "*"),
    ("b3MulTransforms", "*"),
    ("b3TransformPoint", "*"),
    ("b3OffsetPos", "+"),
    ("b3SubPos", "-"),
    ("b3MulWorldTransforms", "*"),
    ("b3TransformWorldPoint", "*"),
]


# Names that read badly when derived: C name -> C3 name.
RENAMES = {"b3AABB_Union": "merge"}


# Defaults for parameters Box3D documents a usual value for: C function -> {C parameter: value}.
DEFAULTS = {
    "b3World_Step": {"subStepCount": "4"},
    "b3DestroyShape": {"updateBodyMass": "true"},
    "b3DestroyJoint": {"wakeAttached": "true"},
    "b3CreateMesh": {"degenerateTriangleIndices": "{}"},
    "b3ShapeDistance": {"simplexes": "{}"},
}


# Pointer + count parameters taken as one slice: C function -> (pointer, count). When the count
# is a capacity and the function returns how many elements it wrote, the C3 function returns the
# filled part of the slice instead. Listed rather than detected: b3CollideSpheres(manifold,
# capacity) looks the same but its capacity is the manifold's point count.
SLICE_PARAMS = {
    "b3Hash": ("data", "count"),
    "b3CreatePlayer": ("data", "size"),
    "b3ValidateReplay": ("data", "size"),
    "b3ValidateCompound": ("bytes", "byteCount"),
    "b3CreateHull": ("points", "pointCount"),
    "b3MakeAABB": ("points", "count"),
    "b3CreateMesh": ("degenerateTriangleIndices", "degenerateCapacity"),
    "b3ShapeDistance": ("simplexes", "simplexCapacity"),
    "b3SolvePlanes": ("planes", "count"),
    "b3ClipVector": ("planes", "count"),
    "b3Hull2D": ("pts", "count"),
    "b3SimplifyHull2D": ("hull", "count"),
    "b3Body_GetShapes": ("shapeArray", "capacity"),
    "b3Body_GetJoints": ("jointArray", "capacity"),
    "b3Body_GetContactData": ("contactData", "capacity"),
    "b3Shape_GetContactData": ("contactData", "capacity"),
    "b3Shape_GetSensorData": ("visitorIds", "capacity"),
    "b3Body_CollideMover": ("bodyPlanes", "planeCapacity"),
    "b3CollideMeshAndHull": ("manifolds", "capacity"),
    "b3CollideMeshAndSphere": ("manifolds", "capacity"),
}


# Arrays in result structs, exposed as slices: (struct, method, pointer or array field, count field).
STRUCT_SLICES = [
    ("b3ContactEvents", "begin_touches", "beginEvents", "beginCount"),
    ("b3ContactEvents", "end_touches", "endEvents", "endCount"),
    ("b3ContactEvents", "hits", "hitEvents", "hitCount"),
    ("b3SensorEvents", "begin_touches", "beginEvents", "beginCount"),
    ("b3SensorEvents", "end_touches", "endEvents", "endCount"),
    ("b3BodyEvents", "moves", "moveEvents", "moveCount"),
    ("b3JointEvents", "events", "jointEvents", "count"),
    ("b3ContactData", "get_manifolds", "manifolds", "manifoldCount"),
    ("b3Manifold", "get_points", "points", "pointCount"),
    ("b3LocalManifold", "get_points", "points", "pointCount"),
]


# Getters that fill a caller's buffer and the function giving the size it needs: these also get
# a get_all_<x>(Allocator) version.
ALLOC_GETTERS = {
    "b3Body_GetShapes": "b3Body_GetShapeCount",
    "b3Body_GetJoints": "b3Body_GetJointCount",
    "b3Body_GetContactData": "b3Body_GetContactCapacity",
    "b3Shape_GetContactData": "b3Shape_GetContactCapacity",
    "b3Shape_GetSensorData": "b3Shape_GetSensorCapacity",
}


# How values print with %s: C3 type -> (format, fields). Ids print all their fields.
FORMATS = {
    "Vec3": ("(%g, %g, %g)", ["x", "y", "z"]),
    "Pos": ("(%g, %g, %g)", ["x", "y", "z"]),
    "Quat": ("(%g, %g, %g, %g)", ["v.x", "v.y", "v.z", "s"]),
    "Matrix3": ("[%s, %s, %s]", ["cx", "cy", "cz"]),
    "Transform": ("{p: %s, q: %s}", ["p", "q"]),
    "WorldTransform": ("{p: %s, q: %s}", ["p", "q"]),
    "Aabb": ("[%s, %s]", ["lower_bound", "upper_bound"]),
}


# Objects whose handle is an id: methods on them require a valid id, ids compare with ==.
ID_OBJECTS = {"World", "Body", "Shape", "Joint", "Contact"}


# Headers whose declarations without a Doxygen group are filed by a group named in them.
TOPIC_HEADERS = {"types"}


# Function-like macros have no AST; these are their hand-written C3 equivalents.
EXTRA_MACROS = """\
// Is this id null? Works for any id type. (B3_IS_NULL)
macro bool is_null(id) => id.index1 == 0;

// Is this id non-null? Works for any id type. (B3_IS_NON_NULL)
macro bool is_non_null(id) => id.index1 != 0;

// Compare two ids for equality. Doesn't work for WorldId. Don't mix types. (B3_ID_EQUALS)
macro bool id_equals(id1, id2) => id1.index1 == id2.index1 && id1.world0 == id2.world0 && id1.generation == id2.generation;
"""


# Targets whose struct layouts are measured, with their pointer size. Each struct's size and
# alignment is checked with $assert; the 64-bit targets must agree with each other, and where
# wasm32 differs (4-byte pointers) the check picks the value by usz::size.
LAYOUT_TARGETS = [
    ("x86_64-linux-gnu", 8),
    ("aarch64-linux-gnu", 8),
    ("x86_64-apple-macos", 8),
    ("arm64-apple-macos", 8),
    ("x86_64-pc-windows-msvc", 8),
    ("wasm32-unknown-emscripten", 4),
]
