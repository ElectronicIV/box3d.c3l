"""The generator: reads the headers of one precision and fills the sections of the output files."""

import re
import subprocess
from pathlib import Path

from .clang import (
    doxygen_groups,
    fill_files,
    header_macros,
    macro_compiles,
    param_names_from_source,
    run_clang_ast,
    source_range,
    split_params,
)
from .conveniences import Conveniences
from .declarations import Declarations
from .functions import Functions
from .names import (
    GenError,
    Obj,
    Place,
    camel_words,
    ctype_key,
    fn_name,
    ident,
    snake,
    strip_b3,
    type_name,
)
from .tables import (
    ALLOC_GETTERS,
    DEFAULTS,
    EXTRA_MACROS,
    FAULTS,
    FEATURES,
    LAYOUT_TARGETS,
    MATH_CONST_PREFIXES,
    MATH_FILES,
    MATH_METHODS,
    MATH_TYPES,
    OBJECTS,
    OPTIONAL,
    RENAMES,
    SINGLE_ALIASES,
    SLICE_PARAMS,
    TOPIC_HEADERS,
    VALUE_OBJECTS,
)
from .translate import Translator
from .typemap import Types


def typedef_targets(d):
    """Ids of the declarations a typedef's type refers to. Clang 22 gives the RecordType
    directly; earlier versions wrap it in an ElaboratedType."""
    ids = set()
    for c in d.get("inner", []):
        ids.add(c.get("decl", {}).get("id"))
        ids.add(c.get("ownedTagDecl", {}).get("id"))
        ids |= typedef_targets(c)
    return ids - {None}


class Generator(Declarations, Functions, Conveniences):
    def __init__(self, include, tmp, defines=()):
        self.cflags = ["-std=c17", "-DNDEBUG", *defines, f"-I{include}"]
        self.tmp = tmp
        self.types = Types()
        self.records = set()  # C3 names of structs/unions/bitstructs
        self.enum_consts = {}  # C enumerator -> C3 expression
        self.size_checks = []  # (c3 name, C type expression)
        self.alias_names = set()  # aliases made up for function pointer fields
        self.module_fns = {}  # module (None = box3d) -> C3 names of its functions
        self.sections = {}  # (file, module, kind) -> list of lines (dict for "libc")
        self.place = (None, None)  # (file, module) of the declaration being emitted
        self.optional = {}  # C name -> fault, for the functions wrapped as Optionals
        self.places = {}  # C function name -> Place
        self.self_name = None  # C name of the parameter that is self in the current function
        self.alias_types = set()  # C3 types that are aliases of another type
        self.pre_aliases = []  # aliases the record being emitted needs
        self.wrapped = set()  # C names of the functions behind a C3 wrapper (Optional or slices)
        self.callbacks = {}  # C3 fn alias -> (C return, C parameters, names), for typed contexts
        self.record_decls = {}  # C3 record name -> its declaration

    def load(self):
        wrapper = Path(self.tmp) / "box3d_wrapper.c"
        wrapper.write_text('#include "box3d/box3d.h"\n')
        self.macro_header, self.renames = header_macros(str(wrapper), self.cflags)
        self.macros = [
            m for m in self.macro_header if macro_compiles(m, self.cflags, self.tmp)
        ]
        probes = "".join(
            f"void b3probe_{m}(void) {{ __auto_type v = ( {m} ); (void)v; }}\n"
            for m in self.macros
        )
        wrapper.write_text('#include "box3d/box3d.h"\n' + probes)
        ast = run_clang_ast(str(wrapper), self.cflags)
        fill_files(ast)
        inner = ast["inner"]
        for n, nx in zip(inner, inner[1:]):  # typedef struct { ... } b3Name;
            if (
                n["kind"] in ("RecordDecl", "EnumDecl")
                and not n.get("name")
                and nx["kind"] == "TypedefDecl"
                and n["id"] in typedef_targets(nx)
            ):
                n["name"] = nx["name"]
                if not any(c["kind"] == "FullComment" for c in n.get("inner", [])):
                    n.setdefault("inner", []).extend(
                        c for c in nx["inner"] if c["kind"] == "FullComment"
                    )
        self.decls = [
            d
            for d in ast["inner"]
            if d.get("name", "").startswith("b3") and not d.get("isImplicit")
        ]

    def place_fn(self, d):
        orig = self.renames.get(d["name"], d["name"])
        ps = [c for c in d.get("inner", []) if c["kind"] == "ParmVarDecl"]
        first = ctype_key(ps[0]["type"]["qualType"]) if ps else None
        if orig in MATH_METHODS:
            if first not in self.math_objects:
                raise GenError(f"MATH_METHODS: the first parameter of {orig} is not a math type")
            return Place(None, MATH_METHODS[orig], self.math_objects[first])
        ret = ctype_key(re.match(r"(.*?)\s*\(", d["type"]["qualType"]).group(1))
        m = re.fullmatch(r"b3([A-Za-z0-9]+)_(\w+)", orig)
        if m:
            obj = self.objects.get(m.group(1))
            if obj is None:
                raise GenError(f"no OBJECTS entry for the prefix of {orig}")
            name = ident(m.group(2))
            return Place(None, name, obj) if first == obj.ctype else Place(obj.module, name)
        words = camel_words(orig[2:])

        def strip(obj):
            at = obj.found(words)
            if not at:
                return fn_name(orig)
            i, n = at
            return ident("".join(words[:i] + words[i + n :]))

        def best(objs):
            named = [o for o in objs if o.found(words)]
            if named:
                return max(named, key=lambda o: o.found(words)[1])
            return objs[0] if len(objs) == 1 else None

        objs = self.objects.values()
        recv = best([o for o in objs if o.ctype == first and o.found(words)])
        if recv:
            return Place(None, strip(recv), recv)
        owner = best([o for o in objs if o.ctype == ret and o.key not in VALUE_OBJECTS])
        if owner:
            # a joint kind's create returns its own id type
            return Place(owner.module, strip(owner), ret=owner.recv if owner.typed else None)
        m = re.fullmatch(r"Default(\w+)Def", orig[2:])
        if m:
            for o in objs:
                if camel_words(m.group(1)) in o.words:
                    return Place(o.module, "default_def")
        return Place(None, fn_name(orig))

    def qualify(self, module, name):
        """How code in the current module refers to name in module."""
        if module == self.place[1]:
            return name
        return f"{module or 'box3d'}::{name}"

    def fn_ref(self, cname):
        pl = self.places[cname]
        orig = self.renames.get(cname, cname)
        if orig in self.wrapped:
            return self.qualify(None if pl.recv else pl.module, self.raw_name(orig, pl))
        if pl.recv:
            return f"{pl.recv.recv}.{pl.name}"
        return self.qualify(pl.module, pl.name)

    def raw_name(self, orig, pl):
        """The private extern behind an Optional wrapper: in box3d for a method, else beside
        the wrapper in its module."""
        return "c_" + (fn_name(orig) if pl.recv else pl.name)

    def topic_of(self, cname):
        """The group whose words appear in a name, longest first: b3HullData -> hull,
        b3HeightFieldDef -> height_field. None if no group matches."""
        words = camel_words(strip_b3(cname)[0].upper() + strip_b3(cname)[1:])
        best = None
        for topic, tw in self.topics.items():
            for i in range(len(words) - len(tw) + 1):
                if words[i : i + len(tw)] == tw:
                    key = (len(tw), -i)
                    if best is None or key > best[0]:
                        best = (key, topic)
        return best[1] if best else None

    def file_of(self, d):
        """Output file of a declaration: its Doxygen group (@ingroup, or the @{ @} block around
        it), else for types.h a group named in it (b3HullData -> hull), else its header. The math
        group is split by type (math_file)."""
        rng = d.get("range", {}).get("begin", {})
        begin = rng.get("expansionLoc", rng).get("offset")
        file = self.file_at(self.decl_file(d), begin, d["name"])
        return self.math_file(d) if file == "math" else file

    def math_file(self, d):
        """vec3, quat, matrix3, transform, aabb, or math for the rest: a method by its type, a
        constructor (b3Make*, b3Compute*) by what it returns, another function by its first math
        parameter, a type by its name, a constant by its prefix (b3Vec3_zero)."""
        name = d["name"]
        if d["kind"] == "FunctionDecl":
            pl = self.places[name]
            if pl.recv:
                return MATH_FILES.get(pl.recv.recv, "math")
            if pl.module == "aabb":
                return "aabb"
            ret = self.ret(d).rstrip("*")
            ps = [self.types.c3(c["type"]["qualType"]).rstrip("*")
                  for c in d.get("inner", []) if c["kind"] == "ParmVarDecl"]
            if re.match(r"b3(Make|Compute)", self.renames.get(name, name)):
                ps = []
            for t in ps + [ret]:
                if t in MATH_FILES:
                    return MATH_FILES[t]
            return "math"
        if d["kind"] in ("RecordDecl", "TypedefDecl", "EnumDecl"):
            return MATH_FILES.get(type_name(name), "math")
        prefix = strip_b3(name).split("_")[0]
        prefix = prefix[0].upper() + prefix[1:] if prefix else prefix
        return MATH_CONST_PREFIXES.get(prefix, "math")

    def macro_file(self, name):
        path = self.macro_header[name]
        m = re.search(rb"#\s*define\s+" + name.encode() + rb"\b", Path(path).read_bytes())
        # B3_HULL_VERSION -> HullVersion, to match group names like a type name
        camel = "b3" + "".join(w.capitalize() for w in name[len("B3_") :].split("_"))
        return self.file_at(path, m.start() if m else None, camel)

    def file_at(self, path, begin, name):
        ranges, tags = doxygen_groups(path)
        if begin is not None:
            text = Path(path).read_bytes()
            line_start = text.rfind(b"\n", 0, begin) + 1
            if line_start in tags:
                return tags[line_start]
            inner = [r for r in ranges if r[0] <= begin < r[1]]
            if inner:
                return max(inner, key=lambda r: r[0])[2]
        header = Path(path).stem
        if header in TOPIC_HEADERS:
            return self.topic_of(self.renames.get(name, name)) or header
        return header

    def section(self, kind, file=None, module=None):
        if file is None:
            file, module = self.place
        default = {} if kind == "libc" else []
        return self.sections.setdefault((file, module, kind), default)

    def local(self, name):
        """A parameter or local variable name; C3 does not let it shadow a function."""
        if name == self.self_name:
            return "self"
        s = ident(name)
        return s + "_" if s in self.module_fns.get(self.place[1], ()) else s

    def decl_file(self, d):
        loc = d.get("loc", {})
        return loc.get("expansionLoc", loc).get("file", "")

    def generate(self):
        tr = self.translator = Translator(self)
        header_decls = [d for d in self.decls if "/box3d/" in self.decl_file(d)]

        # Function typedefs first: type strings refer to them.
        for d in header_decls:
            if (
                d["kind"] == "TypedefDecl"
                and "(" in d["type"]["qualType"]
                and "(*)" not in d["type"]["qualType"]
            ):
                self.types.fn_aliases.add(d["name"])
                m = re.fullmatch(r"(.*?)\s*\((.*)\)", d["type"]["qualType"])
                self.callbacks[type_name(d["name"])] = (
                    m.group(1), split_params(m.group(2)),
                    param_names_from_source(source_range(d["range"])),
                )
        self.record_decls = {
            type_name(d["name"]): d
            for d in header_decls
            if d["kind"] == "RecordDecl" and d.get("completeDefinition")
        }

        self.topics = {}
        for path in {self.decl_file(d) for d in header_decls}:
            ranges, tags = doxygen_groups(path)
            for g in [r[2] for r in ranges] + list(tags.values()):
                self.topics[g] = [w.capitalize() for w in g.split("_")]
        fns = [d for d in header_decls if d["kind"] == "FunctionDecl"]
        self.objects = {k: Obj(k, *v) for k, v in OBJECTS.items()}
        self.math_objects = {c: Obj(strip_b3(c), c, None) for c in MATH_TYPES}
        kinds = set()
        for d in fns:
            orig = self.renames.get(d["name"], d["name"])
            m = re.fullmatch(r"b3(\w+)Joint_\w+", orig) or re.fullmatch(r"b3Create(\w+)Joint", orig)
            if m:
                kinds.add(m.group(1))
        for k in sorted(kinds):
            self.objects[k + "Joint"] = Obj(
                k + "Joint", "b3JointId", f"joint::{snake(k)}", f"{k}JointId"
            )
            self.section("joint_ids", snake(k + "Joint"), None).append(
                f"\n// The id of a {snake(k).replace('_', ' ')} joint: has its methods, and converts to JointId\n"
                f"// implicitly. A JointId converts to it only with an explicit cast.\n"
                f"typedef {k}JointId = inline JointId;"
            )

        externs = {
            self.renames.get(d["name"], d["name"]): d
            for d in fns
            if not any(c["kind"] == "CompoundStmt" for c in d.get("inner", []))
        }
        for cname, d in externs.items():
            if re.match(r"b3Create", cname) and self.ret(d).endswith("Id"):
                self.optional[cname] = "INVALID_INPUT"
        for cname, fault in OPTIONAL.items():
            if cname not in externs:
                raise GenError(f"OPTIONAL lists {cname}, which the headers do not declare")
            self.optional[cname] = fault

        self.wrapped = set(self.optional) | set(SLICE_PARAMS)
        all_fns = {self.renames.get(d["name"], d["name"]) for d in fns}
        for table, what in [(SLICE_PARAMS, "SLICE_PARAMS"), (DEFAULTS, "DEFAULTS"), (MATH_METHODS, "MATH_METHODS"),
                            (RENAMES, "RENAMES"), (ALLOC_GETTERS, "ALLOC_GETTERS")]:
            for cname in table:
                if cname not in all_fns:
                    raise GenError(f"{what} lists {cname}, which the headers do not declare")
        seen = {}
        for d in fns:
            pl = self.places[d["name"]] = self.place_fn(d)
            if self.renames.get(d["name"], d["name"]) in RENAMES:
                pl.name = RENAMES[self.renames.get(d["name"], d["name"])]
            recv = pl.recv and SINGLE_ALIASES.get(pl.recv.recv, pl.recv.recv)
            key = (recv or None, pl.module, pl.name)
            if key in seen:
                raise GenError(f"{d['name']} and {seen[key]} both map to {pl.decl()}")
            seen[key] = d["name"]
            if not pl.recv:
                self.module_fns.setdefault(pl.module, set()).add(pl.name)
            orig = self.renames.get(d["name"], d["name"])
            if orig in self.wrapped:
                self.module_fns.setdefault(None if pl.recv else pl.module, set()).add(
                    self.raw_name(orig, pl)
                )
        joint_methods = {k[2] for k in seen if k[0] == "JointId"}
        for (recv, _, name), cname in seen.items():
            if recv and recv.endswith("JointId") and recv != "JointId" and name in joint_methods:
                raise GenError(f"{cname}: {recv}.{name} would hide JointId.{name}")
        complete = {
            d["name"]
            for d in header_decls
            if d["kind"] == "RecordDecl" and d.get("completeDefinition")
        }
        self.records = {type_name(n) for n in complete}

        seen_records = set()
        for d in header_decls:
            k = d["kind"]
            if k == "FunctionDecl":
                self.place = (self.file_of(d), self.places[d["name"]].module)
                if any(c["kind"] == "CompoundStmt" for c in d.get("inner", [])):
                    self.inline_fn(d, tr, self.section("inline"))
                else:
                    self.extern_fn(d, self.section("fns"))
                continue
            self.place = (self.file_of(d), None)
            if k == "RecordDecl":
                if d.get("completeDefinition") and d["name"] not in seen_records:
                    seen_records.add(d["name"])
                    self.record(d, self.section("types"))
            elif k == "EnumDecl":
                self.enum(d, self.section("types"))
            elif k == "TypedefDecl":
                self.typedef(d, self.section("types"))
            elif k == "VarDecl":
                self.static_const(d, tr, self.section("consts"))

        for d in self.decls:
            if d["kind"] == "FunctionDecl" and d["name"].startswith("b3probe_"):
                mname = d["name"][len("b3probe_") :]
                self.place = (self.macro_file(mname), None)
                self.macro(d, tr, self.section("macros"))
        self.section("extra_macros", "id", None).append(EXTRA_MACROS.rstrip())
        self.section("features", "base", None).append(FEATURES.rstrip())
        self.section("faults", "base", None).append(FAULTS.rstrip())
        self.operators({d["name"]: d for d in fns})
        self.id_methods(kinds)
        self.value_formats()
        self.struct_slices()

        for name, layouts, place in self.measure_sizes():
            (s64, a64), (s32, a32) = layouts[8], layouts[4]
            size = s64 if s64 == s32 else f"(usz::size == 8 ? {s64} : {s32})"
            align = a64 if a64 == a32 else f"(usz::size == 8 ? {a64} : {a32})"
            self.section("asserts", *place).append(
                f"$assert {name}::size == {size} && {name}::alignment == {align};"
            )
        return self.sections

    def measure_sizes(self):
        """[(C3 name, {pointer size: (size, alignment)}, place)] for every struct, laid out by
        clang for each of LAYOUT_TARGETS. Nothing runs on the target: the sizes are read from the
        LLVM IR of a constant array. The headers need only <math.h> and <assert.h> beyond the
        compiler's own, and the declarations, not the bodies, matter here: both are stubbed."""
        tmp = Path(self.tmp)
        stub = tmp / "layout_stub"
        stub.mkdir(exist_ok=True)
        (stub / "math.h").write_text("#pragma once\n")
        (stub / "assert.h").write_text("#pragma once\n#define assert(x) ((void)0)\n")
        probe = tmp / "layout_probe.c"
        values = ", ".join(f"sizeof({ct}), _Alignof({ct})" for _, ct, _ in self.size_checks)
        probe.write_text(
            '#include "box3d/box3d.h"\n'
            f"const unsigned long long b3probe_layout[] = {{ {values} }};\n"
        )
        resource = subprocess.run(
            ["clang", "-print-resource-dir"], check=True, capture_output=True, text=True
        ).stdout.strip()
        layouts = {}  # pointer size -> (target, [numbers])
        for target, ptr in LAYOUT_TARGETS:
            ir = subprocess.run(
                ["clang", f"--target={target}", *self.cflags, "-ffreestanding", "-nostdinc",
                 "-isystem", f"{resource}/include", "-isystem", str(stub),
                 "-Wno-implicit-function-declaration", "-S", "-emit-llvm", "-o", "-", str(probe)],
                check=True, capture_output=True, text=True,
            ).stdout
            m = re.search(r"@b3probe_layout = .*?\[(.*)\]", ir)
            nums = [int(x) for x in re.findall(r"i64 (\d+)", m.group(1))]
            if len(nums) != 2 * len(self.size_checks):
                raise GenError(f"layout probe for {target}: {len(nums)} values")
            if ptr in layouts and layouts[ptr][1] != nums:
                diff = next(c for i, (c, _, _) in enumerate(self.size_checks)
                            if nums[2 * i : 2 * i + 2] != layouts[ptr][1][2 * i : 2 * i + 2])
                raise GenError(f"{diff} has a different layout on {target} and {layouts[ptr][0]}")
            layouts.setdefault(ptr, (target, nums))
        return [
            (c3, {p: tuple(n[2 * i : 2 * i + 2]) for p, (_, n) in layouts.items()}, place)
            for i, (c3, _, place) in enumerate(self.size_checks)
        ]
