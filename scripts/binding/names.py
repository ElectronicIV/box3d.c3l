"""Naming: C names to C3 names, and the objects functions are placed on."""

import re

from .tables import OBJECT_ALIASES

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


class GenError(Exception):
    pass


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
