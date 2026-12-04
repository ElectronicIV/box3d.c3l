"""Reading Box3D through clang: the JSON AST, macros, Doxygen groups and doc comments."""

import json
import re
import subprocess
from pathlib import Path

from .names import ident
from .tables import SKIP_MACROS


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
