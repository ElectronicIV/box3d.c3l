#!/usr/bin/env python3
"""Generate the C3 binding for Box3D from its C headers.

Reads clang's JSON AST of box3d/box3d.h, once per precision, and writes src/single/ and
src/double/ (both entirely generated):
  <group>.c3i   types, constants and extern functions
  <group>.c3    function bodies: the headers' static inline functions translated to C3, the
                Optional wrappers (see FAULTS, OPTIONAL) and the math operators (OPERATORS)
<group> is the Doxygen group Box3D files a declaration under (body, world, hull, ...), else its
header; joint groups go in joint/ (revolute_joint -> joint/revolute). Functions become methods of an object's handle, functions of the object's module, or
stay in box3d (see OBJECTS): b3Body_GetPosition -> BodyId.get_position, b3CreateBody ->
box3d::body::create. Each joint kind gets its own id type (RevoluteJointId). Every module line is
gated on the BOX3D_DOUBLE_PRECISION feature, so a build compiles one precision.

Usage: scripts/gen-binding.py [--include DIR]
DIR is the Box3D include directory. It defaults to $BOX3D_WORK/src/include, i.e. the checkout
made by build-box3d.sh. Needs clang. Struct sizes and alignments are measured by compiling and
running a small C probe, so the generated $asserts describe the host (x86-64 / AArch64) ABI.
"""

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

C3_KEYWORDS = {
    "alias",
    "any",
    "asm",
    "assert",
    "attrdef",
    "bitstruct",
    "bool",
    "break",
    "case",
    "catch",
    "char",
    "const",
    "constdef",
    "continue",
    "default",
    "defer",
    "do",
    "double",
    "else",
    "enum",
    "extern",
    "false",
    "fault",
    "faultdef",
    "float",
    "fn",
    "for",
    "foreach",
    "foreach_r",
    "ichar",
    "if",
    "import",
    "inline",
    "int",
    "interface",
    "iptr",
    "isz",
    "lengthof",
    "long",
    "macro",
    "module",
    "nextcase",
    "null",
    "return",
    "short",
    "static",
    "struct",
    "switch",
    "tlocal",
    "true",
    "try",
    "typedef",
    "typeid",
    "uint",
    "ulong",
    "union",
    "uptr",
    "ushort",
    "usz",
    "var",
    "void",
    "while",
}

PRIMITIVES = {
    "void": "void",
    "_Bool": "bool",
    "bool": "bool",
    "char": "char",
    "signed char": "ichar",
    "unsigned char": "char",
    "short": "short",
    "unsigned short": "ushort",
    "int": "int",
    "unsigned int": "uint",
    "long long": "long",
    "unsigned long long": "ulong",
    "float": "float",
    "double": "double",
    "size_t": "usz",
    "ptrdiff_t": "isz",
    "intptr_t": "iptr",
    "uintptr_t": "uptr",
    "int8_t": "ichar",
    "uint8_t": "char",
    "int16_t": "short",
    "uint16_t": "ushort",
    "int32_t": "int",
    "uint32_t": "uint",
    "int64_t": "long",
    "uint64_t": "ulong",
}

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
    "Hull": ("b3HullData*", "hull"),
    "Mesh": ("b3MeshData*", "mesh"),
    "HeightField": ("b3HeightFieldData*", "height_field"),
    "Compound": ("b3CompoundData*", "compound"),
}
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


class Obj:
    def __init__(self, key, ctype, module, recv=None):
        self.key, self.ctype, self.module = key, ctype, module
        self.words = [camel_words(key)] + [
            camel_words(a) for a, k in OBJECT_ALIASES.items() if k == key
        ]
        self.ptr = ctype.endswith("*")
        self.typed = recv is not None  # has its own id type (joint kinds)
        self.recv = recv or type_name(ctype.rstrip("*"))  # C3 type of self

    def found(self, words):
        """(start, length) of this object's name in a list of words, or None."""
        for ws in self.words:
            for i in range(len(words) - len(ws) + 1):
                if words[i : i + len(ws)] == ws:
                    return i, len(ws)
        return None


class Place:
    """Where a function goes: a method of recv (an Obj), or a function of module (None = box3d)."""

    def __init__(self, module, name, recv=None, ret=None):
        self.module, self.name, self.recv, self.ret = module, name, recv, ret

    def decl(self):
        return f"{self.recv.recv}.{self.name}" if self.recv else self.name


def ctype_key(qt):
    return re.sub(r"\bconst\b|\s|\bstruct\b", "", qt)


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


class GenError(Exception):
    pass


# ---------------------------------------------------------------------------------------------
# Naming


def snake(name):
    name = re.sub(
        r"(?<=[A-Z])to(?=[A-Z])", "_to_", name
    )  # transformBtoA -> transform_b_to_a
    s = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", name)
    s = re.sub(r"([a-z])([A-Z])", r"\1_\2", s)
    s = re.sub(r"([0-9])([A-Z][a-z])", r"\1_\2", s)
    s = re.sub(r"_+", "_", s).strip("_").lower()
    return s


def ident(name):
    s = snake(name)
    return s + "_" if s in C3_KEYWORDS else s


def strip_b3(name):
    for p in ("b3_", "b3"):
        if name.startswith(p):
            return name[len(p) :]
    raise GenError(f"unexpected name without b3 prefix: {name}")


def type_name(cname):
    n = strip_b3(cname)
    if not re.search(
        r"[a-z]", n
    ):  # C3 type names may not be all upper case: AABB -> Aabb
        n = n[0] + n[1:].lower()
    return n


def fn_name(cname):
    return ident(strip_b3(cname))


def const_name(cname):
    return snake(strip_b3(cname)).upper()


def camel_words(s):
    return re.findall(
        r"[A-Z]+(?=[A-Z][a-z]|[0-9]|$)|[A-Z]?[a-z]+|[A-Z]+|[0-9]+[A-Z]?(?![a-z])", s
    )


# ---------------------------------------------------------------------------------------------
# Clang


def run_clang_ast(src, cflags):
    out = subprocess.run(
        [
            "clang",
            "-x",
            "c",
            *cflags,
            "-fsyntax-only",
            "-Xclang",
            "-ast-dump=json",
            src,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    return json.loads(out.stdout)


def fill_files(node):
    """Clang writes a location's file only when it changes; give every location its file."""
    cur = [None]

    def walk(o):
        if isinstance(o, dict):
            if "offset" in o and "col" in o:
                if "file" in o:
                    cur[0] = o["file"]
                else:
                    o["file"] = cur[0]
            for k, v in o.items():
                if k != "includedFrom":
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(node)


def header_macros(wrapper, cflags):
    """Object-like B3_ macros defined in the Box3D headers, in definition order, and the
    function renames (#define b3Name b3OtherName)."""
    out = subprocess.run(
        [
            "clang",
            "-x",
            "c",
            *cflags,
            "-E",
            "-dD",
            wrapper,
        ],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    names, renames, cur = {}, {}, ""
    for line in out.splitlines():
        m = re.match(r'# \d+ "([^"]*)"', line)
        if m:
            cur = m.group(1)
            continue
        m = re.match(r"#define (b3\w+) (b3\w+)$", line)
        if m and "/box3d/" in cur:
            renames[m.group(2)] = m.group(1)
            continue
        m = re.match(r"#define (B3_[A-Z0-9_]+)(?:\s+(.*))?$", line)
        if (
            m
            and "/box3d/" in cur
            and m.group(1) not in SKIP_MACROS
            and m.group(1) not in names
        ):
            names[m.group(1)] = cur
    return names, renames


def macro_compiles(name, cflags, tmp):
    probe = Path(tmp) / "macro_probe.c"
    probe.write_text(
        f'#include "box3d/box3d.h"\nvoid b3probe(void) {{ __auto_type v = ( {name} ); (void)v; }}\n'
    )
    r = subprocess.run(
        [
            "clang",
            "-x",
            "c",
            *cflags,
            "-fsyntax-only",
            "-Werror",
            str(probe),
        ],
        capture_output=True,
        text=True,
    )
    return r.returncode == 0


_source_cache = {}
_group_cache = {}


def doxygen_groups(path):
    """(group ranges, ingroup tags) of a header: ranges are (begin, end, name) byte offsets of
    @defgroup/@addtogroup ... @{ ... @} blocks; tags map the offset where a /// comment block
    ends to the group its @ingroup names."""
    if path in _group_cache:
        return _group_cache[path]
    text = Path(path).read_bytes().decode()
    ranges, stack, tags = [], [], {}
    for m in re.finditer(r"@(?:defgroup|addtogroup)\s+(\w+)|@\{|@\}", text):
        if m.group(1):
            stack.append([m.group(1), None])
        elif m.group(0) == "@{" and stack and stack[-1][1] is None:
            stack[-1][1] = m.end()
        elif m.group(0) == "@}" and stack:
            name, begin = stack.pop()
            ranges.append((begin or 0, m.start(), name))
    for m in re.finditer(r"(?:^[ \t]*///.*\n)+", text, re.M):
        t = re.search(r"@ingroup\s+(\w+)", m.group(0))
        if t:
            tags[m.end()] = t.group(1)
    _group_cache[path] = (ranges, tags)
    return ranges, tags


def source_text(loc):
    """The token text at a location, following macro spellings. None if not in a real file."""
    loc = loc.get("spellingLoc", loc)
    f = loc.get("file")
    if not f or f.startswith("<") or "offset" not in loc or "tokLen" not in loc:
        return None
    if f not in _source_cache:
        try:
            _source_cache[f] = Path(f).read_bytes()
        except OSError:
            _source_cache[f] = None
    data = _source_cache[f]
    if data is None:
        return None
    return data[loc["offset"] : loc["offset"] + loc["tokLen"]].decode()


def source_range(rng):
    """Source text of a declaration range (both ends in the same file)."""
    b, e = rng["begin"], rng["end"]
    b, e = b.get("spellingLoc", b), e.get("spellingLoc", e)
    f = b.get("file")
    data = Path(f).read_bytes()
    return data[b["offset"] : e["offset"] + e["tokLen"]].decode()


# ---------------------------------------------------------------------------------------------
# Comments


def comment_lines(node):
    full = next((c for c in node.get("inner", []) if c["kind"] == "FullComment"), None)
    if not full:
        return []

    def text_of(n):
        parts = []
        for c in n.get("inner", []):
            k = c["kind"]
            if k == "TextComment":
                parts.append(c["text"])
            elif k == "InlineCommandComment":
                parts.append(" ".join(a for a in c.get("args", [])))
            elif k == "ParagraphComment":
                parts.append(text_of(c))
        return "\n".join(p for p in parts)

    lines = []
    for c in full.get("inner", []):
        k = c["kind"]
        if k == "ParagraphComment":
            t = text_of(c)
        elif k == "BlockCommandComment":
            t = "@" + c["name"] + " " + text_of(c).strip()
        elif k == "ParamCommandComment":
            t = "@param " + c.get("param", "") + " " + text_of(c).strip()
        elif k in ("VerbatimBlockComment", "VerbatimLineComment"):
            t = "\n".join(x.get("text", "") for x in c.get("inner", []))
        else:
            continue
        for ln in t.split("\n"):
            ln = ln.rstrip()
            if ln.strip():
                lines.append(ln.strip())
    return lines


def emit_comment(out, node, indent=""):
    for ln in comment_lines(node):
        out.append(f"{indent}// {ln}")


# ---------------------------------------------------------------------------------------------
# Types


class Types:
    def __init__(self):
        self.fn_aliases = set()  # C names of typedefs to function types

    def base(self, t):
        t = re.sub(r"\b(const|volatile|struct|union|enum)\b", "", t).strip()
        t = re.sub(r"\s+", " ", t)
        if t in PRIMITIVES:
            return PRIMITIVES[t]
        if t.startswith("b3"):
            return type_name(t)
        raise GenError(f"unknown C type: {t!r}")

    def fn_type(self, ret, params, names=None):
        ps = []
        for i, p in enumerate(params):
            c3 = self.c3(p)
            ps.append(f"{c3} {names[i]}" if names and names[i] else c3)
        return f"fn {self.c3(ret)}({', '.join(ps)})"

    def c3(self, qt, names=None):
        t = qt.strip()
        if t == "void":
            return "void"
        m = re.fullmatch(r"(.*?)\s*\(\*\)\s*\((.*)\)", t)  # function pointer
        if m:
            return self.fn_type(m.group(1), split_params(m.group(2)), names)
        m = re.fullmatch(r"(.*?)\s*\[(\d+)\]", t)  # fixed array
        if m:
            return f"{self.c3(m.group(1))}[{m.group(2)}]"
        stars = t[len(t.rstrip("* ")) :].count("*")
        inner = t.rstrip("* ").strip()
        if stars:
            bare = re.sub(r"\b(const|volatile)\b", "", inner).strip()
            if bare == "char" and re.search(r"\bconst\b", inner) and stars == 1:
                return "ZString"
            if bare in self.fn_aliases and stars == 1:
                return type_name(bare)  # C3 fn aliases are already pointers
            return self.base(inner) + "*" * stars
        return self.base(t)


def split_params(s):
    s = s.strip()
    if s in ("", "void"):
        return []
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    out.append(cur.strip())
    return out


def param_names_from_source(text):
    """Parameter names of a function type declaration, read from its source text."""
    text = re.sub(r"//[^\n]*|/\*.*?\*/", "", text, flags=re.S)
    depth, end = 0, None
    for i in range(
        len(text) - 1, -1, -1
    ):  # last balanced (...) group is the parameter list
        if text[i] == ")":
            if depth == 0:
                end = i
            depth += 1
        elif text[i] == "(":
            depth -= 1
            if depth == 0:
                params = text[i + 1 : end]
                break
    else:
        return None
    names = []
    for p in split_params(params):
        m = re.search(r"[*\s]([A-Za-z_][A-Za-z0-9_]*)\s*(\[\d*\])?$", p)
        names.append(ident(m.group(1)) if m else None)
    return names


# ---------------------------------------------------------------------------------------------
# Expressions and statements (inline function bodies, macro values, constant initializers)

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


# ---------------------------------------------------------------------------------------------
# Generator


class Generator:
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
                and any(
                    c.get("decl", {}).get("id") == n["id"] for c in nx.get("inner", [])
                )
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
        if orig in self.optional:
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
        it), else for types.h a group named in it (b3HullData -> hull), else its header."""
        rng = d.get("range", {}).get("begin", {})
        begin = rng.get("expansionLoc", rng).get("offset")
        return self.file_at(self.decl_file(d), begin, d["name"])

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

        self.topics = {}
        for path in {self.decl_file(d) for d in header_decls}:
            ranges, tags = doxygen_groups(path)
            for g in [r[2] for r in ranges] + list(tags.values()):
                self.topics[g] = [w.capitalize() for w in g.split("_")]
        fns = [d for d in header_decls if d["kind"] == "FunctionDecl"]
        self.objects = {k: Obj(k, *v) for k, v in OBJECTS.items()}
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

        seen = {}
        for d in fns:
            pl = self.places[d["name"]] = self.place_fn(d)
            key = (pl.recv.recv if pl.recv else None, pl.module, pl.name)
            if key in seen:
                raise GenError(f"{d['name']} and {seen[key]} both map to {pl.decl()}")
            seen[key] = d["name"]
            if not pl.recv:
                self.module_fns.setdefault(pl.module, set()).add(pl.name)
            orig = self.renames.get(d["name"], d["name"])
            if orig in self.optional:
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
        self.section("faults", "base", None).append(FAULTS.rstrip())
        self.operators({d["name"]: d for d in fns})

        for name, s, a, place in self.measure_sizes():
            self.section("asserts", *place).append(
                f"$assert {name}::size == {s} && {name}::alignment == {a};"
            )
        return self.sections

    # -- records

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

    # -- enums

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

    # -- typedefs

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

    # -- functions

    def params(self, d, pl=None):
        """Parameter list; the first parameter is self in a method (pl.recv)."""
        ps = []
        self.self_name = None
        for i, p in enumerate(c for c in d.get("inner", []) if c["kind"] == "ParmVarDecl"):
            if i == 0 and pl and pl.recv:
                self.self_name = p.get("name")
                ps.append(f"{pl.recv.recv}{'*' if pl.recv.ptr else ''} self")
                continue
            ps.append(f"{self.types.c3(p['type']['qualType'])} {self.local(p.get('name') or f'arg{i}')}")
        return ", ".join(ps)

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
        if orig in self.optional:
            out.append(f"// {orig}; wrapped by {pl.decl()}, which returns an Optional.")
            out.append(
                f'extern fn {ret} {self.raw_name(orig, pl)}({self.params(d)}) @cname("{d["name"]}") @private;'
            )
            self.wrapper(d, pl, ret, self.optional[orig])
            return
        emit_comment(out, d)
        out.append(f'extern fn {ret} {pl.decl()}({self.params(d, pl)}) @cname("{d["name"]}");')

    def wrapper(self, d, pl, ret, fault):
        orig = self.renames.get(d["name"], d["name"])
        raw = self.raw_name(orig, pl)
        params = self.params(d, pl)
        args = ", ".join(p.rsplit(" ", 1)[1] for p in params.split(", ")) if params else ""
        fault_ref = self.qualify(None, fault)
        out = self.section("inline")
        out.append("")
        emit_comment(out, d)
        out.append(f"// Fails with box3d::{fault}.")
        if self.ret(d) == "bool":
            out += [f"fn void? {pl.decl()}({params}) @inline", "{",
                    f"\tif (!{raw}({args})) return {fault_ref}~;", "}"]
        else:
            test = "result.index1 == 0" if ret.endswith("Id") else "!result"
            out += [f"fn {ret}? {pl.decl()}({params}) @inline", "{",
                    f"\t{ret} result = {raw}({args});",
                    f"\tif ({test}) return {fault_ref}~;",
                    "\treturn result;", "}"]

    def inline_fn(self, d, tr, out):
        pl = self.places[d["name"]]
        body = next(c for c in d["inner"] if c["kind"] == "CompoundStmt")
        attrs = (
            " @inline"
            if any(c["kind"] == "AlwaysInlineAttr" for c in d["inner"])
            else ""
        )
        out.append("")
        emit_comment(out, d)
        params = self.params(d, pl)
        out.append(f"fn {pl.ret or self.ret(d)} {pl.decl()}({params}){attrs}")
        out.append("{")
        tr.stmt(body, "\t", out)
        out.append("}")
        self.self_name = None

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
            name, ref = self.places[cname].name, self.fn_ref(cname)
            out = self.section("operators")
            if len(ps) == 1:
                out.append(f"fn {ret} {ps[0]}.{name}(self) @operator({op}) @inline => {ref}(self);")
            elif ps[0] == "float":
                out.append(f"fn {ret} {ps[1]}.{name}(self, float s) @operator_s({op}) @inline => {ref}(s, self);")
            else:
                out.append(f"fn {ret} {ps[0]}.{name}(self, {ps[1]} b) @operator({op}) @inline => {ref}(self, b);")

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

    # -- sizes

    def measure_sizes(self):
        probe = Path(self.tmp) / "size_probe.c"
        lines = ["#include <stdio.h>", '#include "box3d/box3d.h"', "int main(void) {"]
        for c3, ct, _ in self.size_checks:
            lines.append(
                f'\tprintf("%s %zu %zu\\n", "{c3}", sizeof({ct}), _Alignof({ct}));'
            )
        lines.append("\treturn 0;\n}")
        probe.write_text("\n".join(lines) + "\n")
        exe = Path(self.tmp) / "size_probe"
        subprocess.run(
            [
                "clang",
                *self.cflags,
                str(probe),
                "-o",
                str(exe),
            ],
            check=True,
        )
        res = []
        lines = subprocess.run(
            [str(exe)], check=True, capture_output=True, text=True
        ).stdout.splitlines()
        for ln, (_, _, place) in zip(lines, self.size_checks):
            n, s, a = ln.split()
            res.append((n, int(s), int(a), place))
        return res


def enum_member_names(names):
    """C3 enum member names: drop the words every member shares, a trailing ...Count becomes COUNT."""
    words = [camel_words(n[0].upper() + n[1:]) for n in names]
    count_idx = len(names) - 1 if len(names) > 1 and words[-1][-1] == "Count" else None
    body = [w for i, w in enumerate(words) if i != count_idx]

    def common_prefix(ws):
        n = 0
        while (
            all(len(w) > n + 1 for w in ws)
            and len({tuple(w[: n + 1]) for w in ws}) == 1
        ):
            n += 1
        return n

    pre = common_prefix(body) if len(body) > 1 else 0
    suf = common_prefix([w[pre:][::-1] for w in body]) if len(body) > 1 else 0
    out = []
    for i, w in enumerate(words):
        if i == count_idx:
            out.append("COUNT")
            continue
        core = w[pre : len(w) - suf]
        if not core or core[0][0].isdigit():
            core = w
        out.append("_".join(x.upper() for x in core))
    if len(set(out)) != len(out):
        raise GenError(f"enum member names collide: {names}")
    return out


# ---------------------------------------------------------------------------------------------


class Variant:
    def __init__(self, name, defines, feat, feature_state):
        self.name, self.defines, self.feat, self.feature_state = name, defines, feat, feature_state


# Box3D's precision is a compile-time switch that changes types and layouts (b3Pos, b3WorldTransform,
# b3WorldCastOutput, ...). Both bindings are generated; the BOX3D_DOUBLE_PRECISION feature picks one.
VARIANTS = [
    Variant("single", [], "!BOX3D_DOUBLE_PRECISION", "off (the default)"),
    Variant("double", ["-DBOX3D_DOUBLE_PRECISION"], "BOX3D_DOUBLE_PRECISION", "on"),
]


# Sections of an interface file, in order, with their heading.
SECTIONS = [
    ("faults", "Faults"),
    ("macros", "Constants (from #define)"),
    ("extra_macros", "Macros"),
    ("types", "Types"),
    ("joint_ids", "Joint id type"),
    ("consts", "Constants (static const)"),
    ("fns", "Functions"),
    ("asserts", "Layout checks: sizes and alignments measured from the C headers on this host"),
]


def write_variant(include, out, rev, v):
    with tempfile.TemporaryDirectory() as tmp:
        g = Generator(str(include), tmp, v.defines)
        g.load()
        sections = g.generate()

    head = [
        f"// Generated by scripts/gen-binding.py from erincatto/box3d @ {rev} ({v.name} precision). Do not edit.",
        f"// Compiled when the BOX3D_DOUBLE_PRECISION feature is {v.feature_state}.",
    ]

    def modules(file, kinds):
        mods = {m for (f, m, k), lines in sections.items() if f == file and k in kinds and lines}
        return sorted(mods, key=lambda m: (m is not None, m or ""))

    def module_line(mod):
        return f"module box3d{'::' + mod if mod else ''} @feat({v.feat});"

    out.mkdir(parents=True, exist_ok=True)
    for old in [*out.rglob("*.c3i"), *out.rglob("*.c3")]:  # the directory is all generated
        old.unlink()
    def out_path(file, ext):
        """Joint groups go in joint/, like their modules: revolute_joint -> joint/revolute."""
        if file == "joint" or file.endswith("_joint"):
            path = out / "joint" / (file[: -len("_joint")] or "joint")
        else:
            path = out / file
        path.parent.mkdir(parents=True, exist_ok=True)
        return path.with_suffix(ext)

    n_extern = n_inline = n_types = 0
    written = []
    for file in sorted({f for f, _, _ in sections}):
        iface = []
        for mod in modules(file, {k for k, _ in SECTIONS}):
            iface += ["", module_line(mod)]
            for kind, title in SECTIONS:
                lines = sections.get((file, mod, kind))
                if lines:
                    iface += ["", f"// ---- {title}"] + ([""] if lines[0] else []) + lines
        if iface:
            out_path(file, ".c3i").write_text("\n".join(head + iface) + "\n")
            written.append(f"{file}.c3i")
        inl = []
        for mod in modules(file, {"inline", "operators"}):
            body = sections.get((file, mod, "inline"), [])
            ops = sections.get((file, mod, "operators"))
            if ops:
                body = body + ["", "// ---- Operators"] + ops
            uses_math = any("math::" in ln for ln in body)
            # Only where needed: std::math declares its own Vec3/Matrix3, which clash with
            # box3d's inside a submodule.
            inl += ["", module_line(mod)] + (["import std::math;"] if uses_math else [])
            libc = sections.get((file, mod, "libc"))
            if libc:
                inl.append("")
                for name, qt in sorted(libc.items()):
                    m = re.fullmatch(r"(.*?)\s*\((.*)\)", qt)
                    ps = ", ".join(
                        f"{g.types.c3(p)} x{i}" for i, p in enumerate(split_params(m.group(2)))
                    )
                    inl.append(f"extern fn {g.types.c3(m.group(1))} {name}({ps}) @private;")
            inl += body
        if inl:
            code_head = head + [
                "// Function bodies: the headers' static inline functions translated to C3, and the",
                "// Optional wrappers of the functions that report failure through their return value.",
            ]
            out_path(file, ".c3").write_text("\n".join(code_head + inl) + "\n")
            written.append(f"{file}.c3")
        for (f, _, k), lines in sections.items():
            if f == file:
                n_extern += k == "fns" and sum(1 for ln in lines if ln.startswith("extern fn"))
                n_inline += k == "inline" and sum(1 for ln in lines if ln.startswith("fn "))
                n_types += k == "asserts" and len(lines)
    print(
        f"{v.name}/: {len(written)} files, {n_extern} extern functions, {n_inline} functions with bodies, {n_types} types"
    )


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    work = Path(os.environ.get("BOX3D_WORK", ROOT / "box3d-build"))
    ap.add_argument("--include", default=str(work / "src" / "include"))
    ap.add_argument("--out", default=str(ROOT / "src"))
    args = ap.parse_args()

    include = Path(args.include)
    if not (include / "box3d" / "box3d.h").exists():
        sys.exit(
            f"box3d/box3d.h not found under {include}: run scripts/build-box3d.sh first or pass --include"
        )
    rev = (
        subprocess.run(
            ["git", "-C", str(include), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        or "unknown"
    )

    for variant in VARIANTS:
        write_variant(include, Path(args.out) / variant.name, rev, variant)


if __name__ == "__main__":
    try:
        main()
    except GenError as e:
        sys.exit(f"gen-binding: {e}")
