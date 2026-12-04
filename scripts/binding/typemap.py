"""C types to C3 types."""

import re

from .clang import split_params
from .names import GenError, type_name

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
