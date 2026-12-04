"""Generator methods for functions: externs, wrappers (Optionals, slices), translated inline
functions, contracts and operators."""

import re

from .clang import emit_comment
from .names import GenError, snake, type_name
from .tables import ALLOC_GETTERS, DEFAULTS, ID_OBJECTS, OPERATORS, SLICE_PARAMS


class Functions:
    """Mixin of Generator."""

    def param_list(self, d, pl=None):
        """[(C3 type, C3 name, C name)]; the first parameter is self in a method (pl.recv)."""
        ps = []
        self.self_name = None
        for i, p in enumerate(c for c in d.get("inner", []) if c["kind"] == "ParmVarDecl"):
            if i == 0 and pl and pl.recv:
                self.self_name = p.get("name")
                ps.append((f"{pl.recv.recv}{'*' if pl.recv.ptr else ''}", "self", p.get("name")))
                continue
            name = p.get("name") or f"arg{i}"
            ps.append((self.types.c3(p["type"]["qualType"]), self.local(name), name))
        return ps

    def params(self, d, pl=None):
        return ", ".join(f"{t} {n}" for t, n, _ in self.param_list(d, pl))

    def public_params(self, d, pl):
        """The parameters of the C3 function users call: pointer + count pairs as one slice, with
        the documented defaults. Returns [(C3 type, C3 name, C name, default or None)]."""
        orig = self.renames.get(d["name"], d["name"])
        ptr, count = SLICE_PARAMS.get(orig, (None, None))
        defaults = DEFAULTS.get(orig, {})
        out = []
        for t, n, cn in self.param_list(d, pl):
            if cn == count:
                continue
            if cn == ptr:
                t = self.slice_of(t)
            out.append((t, n, cn, defaults.get(cn)))
        return out

    @staticmethod
    def slice_of(t):
        """The slice type for a C3 pointer type: bytes for void* and char strings."""
        if t in ("void*", "ZString"):
            return "char[]"
        if not t.endswith("*"):
            raise GenError(f"slice parameter of type {t}")
        return t[:-1] + "[]"

    @staticmethod
    def join_params(ps):
        return ", ".join(f"{t} {n}" + (f" = {dv}" if dv else "") for t, n, _, dv in ps)

    def contract(self, pl, inline=False):
        """Preconditions of a C function that is a method on an id: a live id, and for a joint
        kind the right kind. A translated inline function only computes on the id (store_id
        works on a null id): it gets none."""
        if not pl.recv or pl.name == "is_valid" or inline:
            return []
        obj = pl.recv
        if obj.key not in ID_OBJECTS and not obj.typed:
            return []
        what = obj.recv
        req = [f'@require self.is_valid() : "invalid {what}: null, destroyed or stale"']
        if obj.typed:
            kind = snake(obj.key[: -len("Joint")])
            req.append(
                f'@require self.get_type() == JointType.{kind.upper()} : "not a {kind.replace("_", " ")} joint"'
            )
        return ["<*"] + [f" {r}" for r in req] + ["*>"]

    def ret(self, d):
        return self.types.c3(re.match(r"(.*?)\s*\(", d["type"]["qualType"]).group(1))

    def extern_fn(self, d, out):
        if d["name"].startswith("b3probe_"):
            return
        if d.get("variadic"):
            raise GenError(f"variadic function {d['name']}")
        pl = self.places[d["name"]]
        orig = self.renames.get(d["name"], d["name"])
        ret = pl.ret or self.ret(d)
        out.append("")
        if orig in self.wrapped:
            out.append(f"// {orig}; wrapped by {pl.decl()}.")
            out.append(
                f'extern fn {ret} {self.raw_name(orig, pl)}({self.params(d)}) @cname("{d["name"]}") @private;'
            )
            self.wrapper(d, pl, ret)
        else:
            emit_comment(out, d)
            out.extend(self.contract(pl))
            ps = self.public_params(d, pl)
            out.append(f'extern fn {ret} {pl.decl()}({self.join_params(ps)}) @cname("{d["name"]}");')
        self.typed_callback(d, pl, ret)
        self.user_data(d, pl, ret)

    def wrapper(self, d, pl, ret, inline=False):
        """The C3 function in front of a raw one: slices for pointer + count pairs, an Optional
        for a function reporting failure, a sub-slice for one filling a buffer."""
        orig = self.renames.get(d["name"], d["name"])
        raw = self.raw_name(orig, pl)
        fault = self.optional.get(orig)
        ptr, count = SLICE_PARAMS.get(orig, (None, None))
        ps = self.public_params(d, pl)
        pnames = {cn: n for _, n, cn, _ in ps}
        args = []
        for _, n, cn in self.param_list(d, pl):
            if cn == ptr:
                args.append(f"{n}.ptr")
            elif cn == count:
                args.append(f"(int){pnames[ptr]}.len")
            else:
                args.append(n)
        call = f"{raw}({', '.join(args)})"
        fills = count is not None and count.lower().endswith("capacity") and self.ret(d) == "int"
        out = self.section("inline")
        out.append("")
        emit_comment(out, d)
        params = self.join_params(ps)
        if fills:
            slice_t = next(t for t, _, cn, _ in ps if cn == ptr)
            while out and "@return" in out[-1]:  # the C count; this returns the slice
                out.pop()
            out.append(f"// Returns the part of {pnames[ptr]} that was filled.")
            out.extend(self.contract(pl, inline))
            out.append(f"fn {slice_t} {pl.decl()}({params}) @inline => {pnames[ptr]}[:{call}];")
            if orig in ALLOC_GETTERS:
                self.alloc_getter(pl, slice_t, ALLOC_GETTERS[orig], params, inline)
        elif fault:
            fault_ref = self.qualify(None, fault)
            out.append(f"// Fails with box3d::{fault}.")
            out.extend(self.contract(pl, inline))
            if self.ret(d) == "bool":
                out += [f"fn void? {pl.decl()}({params}) @inline", "{",
                        f"\tif (!{call}) return {fault_ref}~;", "}"]
            else:
                test = "result.index1 == 0" if ret.endswith("Id") else "!result"
                out += [f"fn {ret}? {pl.decl()}({params}) @inline", "{",
                        f"\t{ret} result = {call};",
                        f"\tif ({test}) return {fault_ref}~;",
                        "\treturn result;", "}"]
        else:
            out.extend(self.contract(pl, inline))
            out.append(f"fn {ret} {pl.decl()}({params}) @inline => {call};")

    def inline_fn(self, d, tr, out):
        pl = self.places[d["name"]]
        body = next(c for c in d["inner"] if c["kind"] == "CompoundStmt")
        attrs = (
            " @inline"
            if any(c["kind"] == "AlwaysInlineAttr" for c in d["inner"])
            else ""
        )
        orig = self.renames.get(d["name"], d["name"])
        ret = pl.ret or self.ret(d)
        out.append("")
        if orig in self.wrapped:
            out.append(f"// {orig}; wrapped by {pl.decl()}.")
            out.append(f"fn {ret} {self.raw_name(orig, pl)}({self.params(d)}){attrs} @private")
        else:
            # no contract: a translated function only computes on the id (store_id works on null)
            emit_comment(out, d)
            params = self.join_params(self.public_params(d, pl))
            out.append(f"fn {ret} {pl.decl()}({params}){attrs}")
        out.append("{")
        tr.stmt(body, "\t", out)
        out.append("}")
        self.self_name = None
        if orig in self.wrapped:
            self.wrapper(d, pl, ret, inline=True)

    def operators(self, decls):
        for cname, op in OPERATORS:
            d = decls.get(cname)
            if d is None:
                raise GenError(f"OPERATORS lists {cname}, which the headers do not declare")
            ps = [self.types.c3(c["type"]["qualType"]) for c in d["inner"] if c["kind"] == "ParmVarDecl"]
            ret = self.ret(d)
            if any(t in self.alias_types for t in ps + [ret]):
                continue
            self.place = (self.file_of(d), None)
            pl = self.places[cname]
            if pl.recv and type_name(pl.recv.ctype) == ps[0]:
                # the function is already a method of its first operand: mark it
                lines = self.section("inline")
                at = [i for i, ln in enumerate(lines) if ln.startswith("fn ") and f" {pl.decl()}(" in ln]
                if len(at) != 1:
                    raise GenError(f"OPERATORS: no single definition of {pl.decl()} for {cname}")
                lines[at[0]] += f" @operator({op})"
                continue
            name, ref = pl.name, self.fn_ref(cname)
            out = self.section("operators")
            if len(ps) == 1:
                out.append(f"fn {ret} {ps[0]}.{name}(self) @operator({op}) @inline => {ref}(self);")
            elif ps[0] == "float":
                out.append(f"fn {ret} {ps[1]}.{name}(self, float s) @operator_s({op}) @inline => {ref}(s, self);")
            else:
                out.append(f"fn {ret} {ps[0]}.{name}(self, {ps[1]} b) @operator({op}) @inline => {ref}(self, b);")
