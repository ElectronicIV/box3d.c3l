"""Generator methods for what the bindings add on top of the C API: slices on result structs,
get_all_<x>, == and printing for ids and values, typed callback contexts, typed user data."""

from .clang import emit_comment
from .names import GenError, ident, snake, type_name
from .tables import FORMATS, ID_OBJECTS, STRUCT_SLICES


class Conveniences:
    """Mixin of Generator."""

    def alloc_getter(self, pl, slice_t, count_fn, params, inline):
        """get_all_<x>(allocator): a buffer of the size Box3D reports, filled."""
        name = "get_all_" + pl.name[len("get_") :]
        count = self.places[count_fn].name
        elem = slice_t[:-2]
        out = self.section("inline")
        out += ["", "// All of them, in a slice made with the allocator (tmem for this frame only).",
                *self.contract(pl, inline),
                f"fn {slice_t} {pl.recv.recv}.{name}(self, Allocator allocator)", "{",
                f"\treturn self.{pl.name}(alloc::new_array(allocator, {elem}, self.{count}()));", "}"]

    def typed_callback(self, d, pl, ret):
        """For a function taking a callback and its void* context, a macro taking a typed context:
        world.@cast_ray(origin, dir, filter, &hits, fn float(..., Hits* hits) { ... })."""
        ps = self.public_params(d, pl)
        cbs = [i for i, (t, *_) in enumerate(ps) if t in self.callbacks]
        if len(cbs) != 1 or cbs[0] + 1 >= len(ps) or ps[cbs[0] + 1][:2] != ("void*", "context"):
            return
        i = cbs[0]
        alias = ps[i][0]
        cret, cparams, cnames = self.callbacks[alias]
        if not cparams or cparams[-1].strip() != "void *" and cparams[-1].replace(" ", "") != "void*":
            raise GenError(f"{alias}: the context is not the last parameter")
        gen = self.section("types", "callback", "callback <Context>")
        if not any(f"alias {alias} " in ln for ln in gen):
            typed = self.types.fn_type(cret, cparams[:-1], cnames[:-1])
            typed = typed[:-1] + (", " if len(cparams) > 1 else "") + f"Context {cnames[-1] or 'context'})"
            gen += ["", f"alias {alias} = {typed};"]
        fcn = ps[i][1]
        rest = [p for j, p in enumerate(ps) if j not in (i, i + 1)]
        if pl.recv:
            head = f"{pl.recv.recv}.@{pl.name}"
            sig = ["&self" if pl.recv.ptr else "self"] + [f"{t} {n}" for t, n, _, _ in rest[1:]]
            callee = f"self.{pl.name}"
            args = [n for _, n, _, _ in ps[1:]]
        else:
            head = f"@{pl.name}"
            sig = [f"{t} {n}" for t, n, _, _ in rest]
            callee = pl.name
            args = [n for _, n, _, _ in ps]
        args[args.index(fcn)] = f"({alias})f"
        out = self.section("inline")
        out.append("")
        emit_comment(out, d)
        out.append(f"// Typed context: {fcn} gets context as the pointer type it was given, no casts.")
        out += [f"macro {ret} {head}({', '.join(sig + ['context', fcn])})", "{",
                f"\tbox3d::callback::{alias}{{$Typeof(context)}} f = {fcn};",
                f"\t{'' if ret == 'void' else 'return '}{callee}({', '.join(args)});", "}"]

    def user_data(self, d, pl, ret):
        if pl.recv and pl.name == "get_user_data" and ret == "void*":
            self.section("methods").append(
                f"macro {pl.recv.recv}.@user_data(self, $Type) => ($Type*)self.get_user_data(); "
                f"// the user data as a $Type*"
            )

    def id_methods(self, kinds):
        """== and printing for the ids; the joint kinds compare with any JointId."""
        for key in sorted(ID_OBJECTS):
            t = self.objects[key].recv
            d = self.record_decls[t]
            self.place = (self.file_of(d), None)
            fields = [ident(f["name"]) for f in d["inner"]
                      if f["kind"] == "FieldDecl" and f["name"] != "padding"]
            eq = " && ".join(f"self.{f} == other.{f}" for f in fields)
            self.section("operators").append(
                f"fn bool {t}.equals(self, {t} other) @operator(==) @inline => {eq};"
            )
            self.format_id(t, fields)
        for k in sorted(kinds):
            t = f"{k}JointId"
            self.place = (snake(k + "Joint"), None)
            self.section("operators").append(
                f"fn bool {t}.equals(self, JointId other) @operator(==) @inline => (JointId)self == other;"
            )
            self.format_id(t, ["index1", "world0", "generation"])

    def format_id(self, t, fields):
        fmt = {"index1": "%d", "world0": "w%d", "generation": "g%d"}
        self.section("methods").append(
            f'fn sz? {t}.to_format(&self, Formatter* f) @dynamic => f.printf("{t}({", ".join(fmt[x] for x in fields)})", '
            + ", ".join(f"self.{x}" for x in fields) + ");"
        )

    def value_formats(self):
        for t, (fmt, fields) in FORMATS.items():
            if t in self.alias_types:
                continue
            self.place = (self.file_of(self.record_decls[t]), None)
            self.section("methods").append(
                f'fn sz? {t}.to_format(&self, Formatter* f) @dynamic => f.printf("{fmt}", '
                + ", ".join(f"self.{x}" for x in fields) + ");"
            )

    def struct_slices(self):
        for cname, method, ptr, count in STRUCT_SLICES:
            t = type_name(cname)
            d = self.record_decls.get(t)
            if d is None:
                raise GenError(f"STRUCT_SLICES lists {cname}, which the headers do not declare")
            fields = {f["name"]: f for f in d["inner"] if f["kind"] == "FieldDecl"}
            if ptr not in fields or count not in fields:
                raise GenError(f"STRUCT_SLICES: {cname} has no {ptr} or {count}")
            ft = self.types.c3(fields[ptr]["type"]["qualType"])
            # an array field is sliced in place: self by reference
            elem, by_ref = (ft[:-1], False) if ft.endswith("*") else (ft[: ft.index("[")], True)
            self.place = (self.file_of(d), None)
            self.section("methods").append(
                f"fn {elem}[] {t}.{method}({'&' if by_ref else ''}self) @inline => "
                f"self.{ident(ptr)}[:self.{ident(count)}];"
            )
