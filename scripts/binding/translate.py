"""Translation of C expressions and statements to C3: inline function bodies, macro values,
constant initializers."""

import re

from .clang import source_text
from .names import GenError, const_name, ident
from .tables import LIBC_CALLS

PREC = {
    "*": 13,
    "/": 13,
    "%": 13,
    "<<": 12,
    ">>": 12,
    "&": 11,
    "^": 11,
    "|": 11,
    "+": 10,
    "-": 10,
    "==": 9,
    "!=": 9,
    "<": 9,
    ">": 9,
    "<=": 9,
    ">=": 9,
    "&&": 8,
    "||": 7,
}


P_TERNARY, P_ASSIGN, P_UNARY, P_POSTFIX, P_ATOM = 6, 5, 14, 15, 16


TRANSPARENT_CASTS = {
    "LValueToRValue",
    "FunctionToPointerDecay",
    "ArrayToPointerDecay",
    "NoOp",
    "BuiltinFnToFnPtr",
}


INT_TYPES = {
    "ichar",
    "char",
    "short",
    "ushort",
    "int",
    "uint",
    "long",
    "ulong",
    "iptr",
    "uptr",
    "isz",
    "usz",
}


class Translator:
    def __init__(self, gen):
        self.gen = gen
        self.types = gen.types

    # -- expressions return (text, precedence)

    def expr(self, n):
        k = n["kind"]
        f = getattr(self, "e_" + k, None)
        if not f:
            raise GenError(f"unsupported expression {k}")
        return f(n)

    def wrap(self, n, min_prec):
        text, prec = self.expr(n)
        return f"({text})" if prec < min_prec else text

    def e_ParenExpr(self, n):
        return "(" + self.expr(n["inner"][0])[0] + ")", P_ATOM

    def e_ConstantExpr(self, n):
        return self.expr(n["inner"][0])

    def e_IntegerLiteral(self, n):
        txt = source_text(n["range"]["begin"])
        if txt and re.fullmatch(r"(0[xX][0-9a-fA-F]+|[0-9]+)[uUlL]*", txt):
            lit = re.sub(r"[uUlL]+$", "", txt)
            if (
                re.search(r"[uU]", txt[len(lit) :])
                and "long" not in n["type"]["qualType"]
            ):
                lit += "u"  # keep 0xFFu style; 64-bit literals get their type from the context
            return lit, P_ATOM
        return n["value"], P_ATOM

    def e_FloatingLiteral(self, n):
        is_float = n["type"]["qualType"] == "float"
        txt = source_text(n["range"]["begin"])
        if not txt or not re.fullmatch(r"[0-9.eE+-]+[fFlL]?", txt):
            txt = n["value"]
        txt = txt.rstrip("fFlL")
        if txt.startswith("."):
            txt = "0" + txt
        txt = re.sub(r"\.(?![0-9])", ".0", txt)
        if not re.search(r"[.eE]", txt):
            txt += ".0"
        return txt + ("f" if is_float else ""), P_ATOM

    def e_DeclRefExpr(self, n):
        d = n["referencedDecl"]
        k, name = d["kind"], d["name"]
        if k == "ParmVarDecl" or (k == "VarDecl" and not name.startswith("b3")):
            return self.gen.local(name), P_ATOM
        if k == "VarDecl":
            return self.gen.qualify(None, const_name(name)), P_ATOM
        if k == "EnumConstantDecl":
            return self.gen.enum_consts[name], P_POSTFIX
        if k == "FunctionDecl":
            if name.startswith("b3"):
                return self.gen.fn_ref(name), P_ATOM
            if name in LIBC_CALLS:
                return LIBC_CALLS[name], P_ATOM
            self.gen.section("libc")[name] = d["type"]["qualType"]
            return name, P_ATOM
        raise GenError(f"unsupported reference to {k} {name}")

    def e_ImplicitCastExpr(self, n):
        return self.cast(n, explicit=False)

    def e_CStyleCastExpr(self, n):
        return self.cast(n, explicit=True)

    def cast(self, n, explicit):
        ck, child = n["castKind"], n["inner"][0]
        qt = n["type"]["qualType"]
        if ck == "ToVoid":
            return "(void)" + self.wrap(child, P_UNARY), P_UNARY
        if ck in TRANSPARENT_CASTS and not explicit:
            return self.expr(child)
        if ck == "NullToPointer":
            return "null", P_ATOM
        if ck == "IntegralToBoolean":
            c = strip_casts(strip_parens(child))
            if c["kind"] == "IntegerLiteral":
                return (
                    "false" if int(c["value"]) == 0 else "true"
                ), P_ATOM  # stdbool false/true
            if (
                c["kind"] == "BinaryOperator" and PREC.get(c["opcode"], 0) in (7, 8, 9)
            ) or (c["kind"] == "UnaryOperator" and c["opcode"] == "!"):
                return self.expr(
                    child
                )  # a C comparison is an int; in C3 it is already a bool
            return self.wrap(child, 10) + " != 0", 9
        if ck == "PointerToBoolean":
            return self.wrap(child, 10) + " != null", 9
        lit = strip_parens(child)
        if lit["kind"] == "IntegerLiteral" and ck == "IntegralCast":
            return self.expr(lit)
        if lit["kind"] == "IntegerLiteral" and ck == "IntegralToFloating":
            return lit["value"] + (".0f" if qt == "float" else ".0"), P_ATOM
        if lit["kind"] == "FloatingLiteral" and ck == "FloatingCast":
            text = self.expr(lit)[0]
            return (
                text if text.endswith("f") else text + "f"
            ) if qt == "float" else text.rstrip("f"), P_ATOM
        return f"({self.types.c3(qt)})" + self.wrap(child, P_UNARY), P_UNARY

    def e_BinaryOperator(self, n):
        op = n["opcode"]
        lhs, rhs = n["inner"]
        if op == "=":
            return self.wrap(lhs, P_UNARY) + " = " + self.wrap(rhs, P_ASSIGN), P_ASSIGN
        if op == ",":
            raise GenError("comma operator")
        p = PREC[op]
        return self.operand(lhs, op, p, False) + f" {op} " + self.operand(
            rhs, op, p, True
        ), p

    def operand(self, child, op, p, right):
        text, cp = self.expr(child)
        need = cp < p or (right and cp == p)
        c = strip_casts(child)
        if c["kind"] == "BinaryOperator" and cp != P_ATOM:
            cop = c["opcode"]
            if PREC.get(cop) == 11 and p == 11 and cop != op:  # mixed bitwise operators
                need = True
            if {cop, op} == {"&&", "||"}:
                need = True
        return f"({text})" if need else text

    def e_CompoundAssignOperator(self, n):
        lhs, rhs = n["inner"]
        return self.wrap(lhs, P_UNARY) + f" {n['opcode']} " + self.wrap(
            rhs, P_ASSIGN
        ), P_ASSIGN

    def e_UnaryOperator(self, n):
        op, child = n["opcode"], n["inner"][0]
        if n.get("isPostfix"):
            return self.wrap(child, P_POSTFIX) + op, P_POSTFIX
        return op + self.wrap(child, P_UNARY), P_UNARY

    def e_ConditionalOperator(self, n):
        c, a, b = n["inner"]
        return (
            f"{self.wrap(c, P_TERNARY + 1)} ? {self.wrap(a, P_TERNARY + 1)} : {self.wrap(b, P_TERNARY)}",
            P_TERNARY,
        )

    def e_CallExpr(self, n):
        callee, *args = n["inner"]
        return self.wrap(callee, P_POSTFIX) + "(" + ", ".join(
            self.wrap(a, P_ASSIGN + 1) for a in args
        ) + ")", P_POSTFIX

    def e_MemberExpr(self, n):
        base = self.wrap(n["inner"][0], P_POSTFIX)
        if not n["name"]:  # anonymous union/struct member
            return base, P_POSTFIX
        return f"{base}.{ident(n['name'])}", P_POSTFIX

    def e_ArraySubscriptExpr(self, n):
        a, i = n["inner"]
        return f"{self.wrap(a, P_POSTFIX)}[{self.expr(i)[0]}]", P_POSTFIX

    def e_InitListExpr(self, n):
        items = list(n.get("inner", []))
        if any(it["kind"] == "ImplicitValueInitExpr" for it in items) and all(
            is_zero(it) for it in items
        ):
            return "{}", P_ATOM  # { 0 } style zero initialization
        parts = []  # C3 wants every element, so zero-filled ones are written out
        for it in items:
            if it["kind"] == "ImplicitValueInitExpr":
                parts.append("{}" if self.is_record(it["type"]["qualType"]) else "0")
            else:
                parts.append(self.expr(it)[0])
        return ("{ " + ", ".join(parts) + " }") if parts else "{}", P_ATOM

    def e_CompoundLiteralExpr(self, n):
        t = self.types.c3(n["type"]["qualType"])
        return f"({t})" + self.expr(n["inner"][0])[0], P_POSTFIX

    def is_record(self, qt):
        return self.types.c3(qt) in self.gen.records

    # -- statements

    def stmt(self, n, ind, out):
        k = n["kind"]
        if k == "CompoundStmt":
            for c in n.get("inner", []):
                self.stmt(c, ind, out)
        elif k == "DeclStmt":
            for v in n["inner"]:
                out.append(ind + self.var_decl(v) + ";")
        elif k == "ReturnStmt":
            if n.get("inner"):
                out.append(ind + "return " + self.expr(n["inner"][0])[0] + ";")
            else:
                out.append(ind + "return;")
        elif k == "IfStmt":
            cond, then, *rest = n["inner"]
            out.append(ind + "if (" + self.expr(cond)[0] + ")")
            self.block(then, ind, out)
            if rest:
                els = rest[0]
                if els["kind"] == "IfStmt":
                    sub = []
                    self.stmt(els, ind, sub)
                    out.append(ind + "else " + sub[0][len(ind) :])
                    out.extend(sub[1:])
                else:
                    out.append(ind + "else")
                    self.block(els, ind, out)
        elif k == "ForStmt":
            init, _, cond, inc, body = n["inner"]
            i = self.for_init(init)
            c = self.expr(cond)[0] if cond else ""
            s = self.expr(inc)[0] if inc else ""
            out.append(ind + f"for ({i}; {c}; {s})")
            self.block(body, ind, out)
        elif k == "WhileStmt":
            cond, body = n["inner"]
            out.append(ind + "while (" + self.expr(cond)[0] + ")")
            self.block(body, ind, out)
        elif k == "BreakStmt":
            out.append(ind + "break;")
        elif k == "ContinueStmt":
            out.append(ind + "continue;")
        elif k == "NullStmt":
            pass
        elif (
            strip_parens(n)["kind"] in ("CStyleCastExpr", "ImplicitCastExpr")
            and strip_parens(n)["castKind"] == "ToVoid"
        ):
            pass  # (void)0 from a disabled assert, or (void)x
        else:
            out.append(ind + self.expr(n)[0] + ";")

    def block(self, n, ind, out):
        out.append(ind + "{")
        self.stmt(n, ind + "\t", out)
        out.append(ind + "}")

    def for_init(self, n):
        if not n:
            return ""
        if n["kind"] == "DeclStmt":
            return ", ".join(self.var_decl(v) for v in n["inner"])
        return self.expr(n)[0]

    def var_decl(self, v):
        t = self.types.c3(v["type"]["qualType"])
        s = f"{t} {self.gen.local(v['name'])}"
        if v.get("init"):
            s += " = " + self.expr(init_expr(v))[0]
        return s


def init_expr(v):
    return next(
        c
        for c in v["inner"]
        if not c["kind"].endswith("Comment") and not c["kind"].endswith("Attr")
    )


def strip_parens(n):
    while n["kind"] == "ParenExpr":
        n = n["inner"][0]
    return n


def is_zero(n):
    n = strip_casts(strip_parens(n))
    if n["kind"] == "ImplicitValueInitExpr":
        return True
    if n["kind"] in ("IntegerLiteral", "FloatingLiteral"):
        return float(n["value"]) == 0
    if n["kind"] == "InitListExpr":
        return all(is_zero(c) for c in n.get("inner", []))
    if n["kind"] == "ImplicitCastExpr":
        return is_zero(n["inner"][0])
    return False


def strip_casts(n):
    while n["kind"] == "ImplicitCastExpr" and n["castKind"] in TRANSPARENT_CASTS:
        n = n["inner"][0]
    return n


def contains_call(n):
    if isinstance(n, dict):
        if n.get("kind") == "CallExpr":
            return True
        return any(contains_call(v) for v in n.values())
    if isinstance(n, list):
        return any(contains_call(v) for v in n)
    return False
