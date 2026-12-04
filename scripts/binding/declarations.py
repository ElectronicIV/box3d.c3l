"""Generator methods for types and constants: structs, unions, enums, typedefs, constants, macros."""

import re

from .clang import (
    comment_lines,
    emit_comment,
    param_names_from_source,
    source_range,
    source_text,
    split_params,
)
from .names import GenError, const_name, enum_member_names, ident, strip_b3, type_name
from .translate import contains_call, init_expr, strip_parens


class Declarations:
    """Mixin of Generator."""

    def record(self, d, out):
        name = type_name(d["name"])
        self.size_checks.append((name, d["name"], self.place))
        comment = [f"// {ln}" for ln in comment_lines(d)]
        out.append("")
        fields = [f for f in d.get("inner", []) if f["kind"] == "FieldDecl"]
        if fields and all(f.get("isBitfield") for f in fields):
            out.extend(comment + self.bitstruct(d, name, "", "bitstruct " + name))
            return
        body, self.pre_aliases = [], []
        self.members(d, body, "\t", name)
        if self.pre_aliases:  # function pointer fields need named types in C3
            out.extend(self.pre_aliases + [""])
        out.extend(comment + [f"{d['tagUsed']} {name}", "{"] + body + ["}"])

    def members(self, d, out, ind, owner):
        pending = None
        first = True
        for f in d.get("inner", []):
            k = f["kind"]
            if k == "RecordDecl":
                pending = f
                continue
            if k != "FieldDecl":
                continue
            if not first and comment_lines(f):
                out.append("")
            first = False
            emit_comment(out, f, ind)
            qt = f["type"]["qualType"]
            if f.get("isBitfield"):
                raise GenError(
                    f"bitfield {owner}.{f['name']} outside an all-bitfield record"
                )
            if pending is not None and ("(anonymous" in qt or "(unnamed" in qt):
                sub = pending
                pending = None
                fname = (
                    ""
                    if f.get("isImplicit") or not f.get("name")
                    else " " + ident(f["name"])
                )
                subfields = [
                    x for x in sub.get("inner", []) if x["kind"] == "FieldDecl"
                ]
                if subfields and all(x.get("isBitfield") for x in subfields):
                    out.extend(self.bitstruct(sub, owner, ind, "bitstruct" + fname))
                    continue
                out.append(f"{ind}{sub['tagUsed']}{fname}")
                out.append(ind + "{")
                self.members(sub, out, ind + "\t", owner)
                out.append(ind + "}")
                continue
            if "(*)" in qt:
                names = param_names_from_source(source_range(f["range"]))
                alias = f["name"][0].upper() + f["name"][1:]
                if alias in self.records or alias in self.alias_names:
                    alias = owner + alias
                if alias in self.records or alias in self.alias_names:
                    raise GenError(f"no free alias name for {owner}.{f['name']}")
                self.alias_names.add(alias)
                self.pre_aliases.append(
                    f"alias {alias} = {self.types.c3(qt, names)}; // {owner}.{ident(f['name'])}"
                )
                out.append(f"{ind}{alias} {ident(f['name'])};")
            else:
                out.append(f"{ind}{self.types.c3(qt)} {ident(f['name'])};")

    def bitstruct(self, d, owner, ind, head):
        fields = [f for f in d.get("inner", []) if f["kind"] == "FieldDecl"]
        store = self.types.c3(fields[0]["type"]["qualType"])
        width = {"char": 8, "ushort": 16, "uint": 32, "ulong": 64}[store]
        lines = [f"{ind}{head} : {store}", ind + "{"]
        bit = 0
        for f in fields:
            w = int(next(c for c in f["inner"] if c["kind"] == "ConstantExpr")["value"])
            emit_comment(lines, f, ind + "\t")
            lines.append(
                f"{ind}\t{self.types.c3(f['type']['qualType'])} {ident(f['name'])} : {bit}..{bit + w - 1};"
            )
            bit += w
        if bit > width:
            raise GenError(f"bitfields of {owner} overflow {store}")
        lines.append(ind + "}")
        return lines

    def enum(self, d, out):
        cname = d.get("name")
        consts = [c for c in d.get("inner", []) if c["kind"] == "EnumConstantDecl"]
        values, nxt = [], 0
        for c in consts:
            ce = next(
                (x for x in c.get("inner", []) if x["kind"] == "ConstantExpr"), None
            )
            v = int(ce["value"]) if ce else nxt
            values.append(v)
            nxt = v + 1
        name = type_name(cname)
        members = enum_member_names([strip_b3(c["name"]) for c in consts])
        plain = values == list(range(len(values)))
        store = "int" if all(-(2**31) <= v < 2**31 for v in values) else "uint"
        out.append("")
        emit_comment(out, d)
        out.append(f"{'enum' if plain else 'constdef'} {name} : {store}")
        out.append("{")
        for c, m, v in zip(consts, members, values):
            emit_comment(out, c, "\t")
            if plain:
                out.append(f"\t{m},")
            else:
                txt = None
                ce = next(
                    (x for x in c.get("inner", []) if x["kind"] == "ConstantExpr"), None
                )
                if ce:
                    lit = strip_parens(ce["inner"][0])
                    if lit["kind"] == "IntegerLiteral":
                        txt = source_text(lit["range"]["begin"])
                        txt = re.sub(r"[uUlL]+$", "", txt) if txt else None
                    else:
                        txt = self.translator.expr(lit)[0]
                out.append(f"\t{m} = {txt or v},")
            self.enum_consts[c["name"]] = f"{name}.{m}"
        out.append("}")
        self.size_checks.append((name, f"enum {cname}", self.place))

    def typedef(self, d, out):
        cname, qt = d["name"], d["type"]["qualType"]
        if re.fullmatch(r"(struct|union|enum) " + re.escape(cname), qt):
            if type_name(cname) not in self.records and not qt.startswith("enum"):
                out.append("")
                emit_comment(out, d)
                out.append(
                    f"typedef {type_name(cname)} = void; // opaque, used through pointers"
                )
            return
        if cname in self.types.fn_aliases:
            m = re.fullmatch(r"(.*?)\s*\((.*)\)", qt)
            names = param_names_from_source(source_range(d["range"]))
            out.append("")
            emit_comment(out, d)
            out.append(
                f"alias {type_name(cname)} = {self.types.fn_type(m.group(1), split_params(m.group(2)), names)};"
            )
            return
        out.append("")
        emit_comment(out, d)
        out.append(f"alias {type_name(cname)} = {self.types.c3(qt)};")
        self.alias_types.add(type_name(cname))

    def static_const(self, d, tr, out):
        if not d.get("init"):
            raise GenError(f"global variable without initializer: {d['name']}")
        out.append("")
        emit_comment(out, d)
        t = self.types.c3(d["type"]["qualType"])
        out.append(f"const {t} {const_name(d['name'])} = {tr.expr(init_expr(d))[0]};")

    def macro(self, d, tr, out):
        mname = d["name"][len("b3probe_") :]
        var = next(c for c in d["inner"] if c["kind"] == "CompoundStmt")["inner"][0][
            "inner"
        ][0]
        init = init_expr(var)
        qt = var["type"]["qualType"]
        # __auto_type spells UINT64_MAX and ull literals as (unsigned) long on LP64 hosts.
        qt = {"unsigned long": "unsigned long long", "long": "long long"}.get(qt, qt)
        t = self.types.c3(qt)
        text = tr.expr(strip_parens(init))[0]
        short = mname[len("B3_") :]
        if contains_call(init):
            out.append(f"macro {t} {short.lower()}() => {text}; // {mname}")
        else:
            out.append(f"const {t} {short} = {text}; // {mname}")
