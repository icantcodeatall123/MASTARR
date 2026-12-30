"""Extract NUnit [TestCase(...)] data from the arr apps' C# fixtures into JSON.

Development-time only: reads ./reference, writes backend/tests/**/data/*.json. The pytest
modules hold the translated assertions; the JSON holds every case verbatim so ports stay
complete and can be regenerated when the reference is updated.

Usage:
    python backend/tools/port_testcases.py <fixture.cs> [...] --out <dir>

Values: strings/numbers/bools/null as JSON, arrays as lists, enum/constant references
(e.g. Language.English, Quality.Bluray1080p) as {"$ref": "Language.English"}, and anything
the parser doesn't understand as {"$raw": "<source text>"}.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass
class Tok:
    kind: str  # str, char, num, ident, punct
    value: Any
    pos: int


PUNCT = set("()[]{},=;:<>.-+?!*/&|%^~")


def _read_regular_string(src: str, i: int) -> tuple[str, int]:
    # i points after the opening quote
    out = []
    while True:
        c = src[i]
        if c == '"':
            return "".join(out), i + 1
        if c == "\\":
            n = src[i + 1]
            i += 2
            simple = {"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"', "'": "'", "0": "\0", "a": "\a", "b": "\b", "f": "\f", "v": "\v"}
            if n in simple:
                out.append(simple[n])
            elif n == "u":
                out.append(chr(int(src[i : i + 4], 16)))
                i += 4
            elif n == "U":
                out.append(chr(int(src[i : i + 8], 16)))
                i += 8
            elif n == "x":
                j = i
                while j < i + 4 and src[j] in "0123456789abcdefABCDEF":
                    j += 1
                out.append(chr(int(src[i:j], 16)))
                i = j
            else:
                raise ValueError(f"Unknown escape \\{n}")
            continue
        out.append(c)
        i += 1


def _read_verbatim_string(src: str, i: int) -> tuple[str, int]:
    out = []
    while True:
        c = src[i]
        if c == '"':
            if src[i + 1 : i + 2] == '"':
                out.append('"')
                i += 2
                continue
            return "".join(out), i + 1
        out.append(c)
        i += 1


def tokenize(src: str) -> list[Tok]:
    toks: list[Tok] = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        if c.isspace():
            i += 1
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j == -1 else j
            continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        if src.startswith('"""', i):
            j = src.find('"""', i + 3)
            raw = src[i + 3 : j]
            # Raw string literal: strip common indentation like the C# compiler does.
            lines = raw.split("\n")
            if lines and not lines[0].strip():
                lines = lines[1:]
            if lines and not lines[-1].strip():
                indent = lines[-1]
                lines = [ln[len(indent) :] if ln.startswith(indent) else ln for ln in lines[:-1]]
            toks.append(Tok("str", "\n".join(lines), i))
            i = j + 3
            continue
        if c == "@" and src[i + 1 : i + 2] == '"':
            s, i2 = _read_verbatim_string(src, i + 2)
            toks.append(Tok("str", s, i))
            i = i2
            continue
        if c == "$" and src[i + 1 : i + 2] == '"':
            s, i2 = _read_regular_string(src, i + 2)
            toks.append(Tok("str", s, i))
            i = i2
            continue
        if c == '"':
            s, i2 = _read_regular_string(src, i + 1)
            toks.append(Tok("str", s, i))
            i = i2
            continue
        if c == "'":
            if src[i + 1] == "\\":
                esc_len = 6 if src[i + 2] == "u" else 2
                s, _ = _read_regular_string(src[i + 1 : i + 1 + esc_len] + '"', 0)
                toks.append(Tok("char", s, i))
                i = i + 1 + esc_len + 1
            else:
                toks.append(Tok("char", src[i + 1], i))
                i += 3
            continue
        if c.isdigit():
            j = i
            while j < n and (src[j].isalnum() or src[j] in "._"):
                if src[j] == "." and not src[j + 1 : j + 2].isdigit():
                    break
                j += 1
            toks.append(Tok("num", src[i:j], i))
            i = j
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            toks.append(Tok("ident", src[i:j], i))
            i = j
            continue
        toks.append(Tok("punct", c, i))
        i += 1
    return toks


def _num(text: str) -> int | float:
    t = text.rstrip("LlUuFfDdMm").replace("_", "")
    if t.lower().startswith("0x"):
        return int(t, 16)
    if any(ch in t for ch in ".eE"):
        return float(t)
    return int(t)


class Parser:
    def __init__(self, toks: list[Tok], src: str) -> None:
        self.t = toks
        self.i = 0
        self.src = src

    def peek(self, k: int = 0) -> Tok | None:
        j = self.i + k
        return self.t[j] if j < len(self.t) else None

    def is_p(self, ch: str, k: int = 0) -> bool:
        tok = self.peek(k)
        return tok is not None and tok.kind == "punct" and tok.value == ch

    def expect_p(self, ch: str) -> None:
        if not self.is_p(ch):
            raise ValueError(f"expected {ch!r} at {self.peek()}")
        self.i += 1

    def dotted_ident(self) -> str:
        parts = [self.t[self.i].value]
        self.i += 1
        while self.is_p(".") and self.peek(1) and self.peek(1).kind == "ident":
            parts.append(self.t[self.i + 1].value)
            self.i += 2
        return ".".join(parts)

    def skip_balanced(self, open_ch: str, close_ch: str) -> str:
        start = self.t[self.i].pos
        depth = 0
        while True:
            tok = self.t[self.i]
            if tok.kind == "punct" and tok.value == open_ch:
                depth += 1
            elif tok.kind == "punct" and tok.value == close_ch:
                depth -= 1
                if depth == 0:
                    self.i += 1
                    return self.src[start : tok.pos + 1]
            self.i += 1

    def expr(self) -> Any:
        tok = self.peek()
        assert tok is not None
        start = tok.pos
        value = self._primary()
        # Binary ops (e.g. "a" + "b", flags | flags) are kept as raw text unless simple string concat.
        while self.is_p("+") or self.is_p("|"):
            op = self.t[self.i].value
            self.i += 1
            right = self._primary()
            if op == "+" and isinstance(value, str) and isinstance(right, str):
                value = value + right
            else:
                end = self.t[self.i - 1].pos + 1
                value = {"$raw": self.src[start:end]}
        return value

    def _primary(self) -> Any:
        tok = self.peek()
        assert tok is not None
        if tok.kind == "str" or tok.kind == "char":
            self.i += 1
            return tok.value
        if tok.kind == "num":
            self.i += 1
            return _num(tok.value)
        if tok.kind == "punct" and tok.value == "-":
            self.i += 1
            v = self._primary()
            return -v if isinstance(v, (int, float)) else {"$raw": "-" + json.dumps(v)}
        if tok.kind == "punct" and tok.value == "(":
            # cast like (int)Foo.Bar or parenthesised expr
            if self.peek(1) and self.peek(1).kind == "ident" and self.is_p(")", 2):
                cast = self.peek(1).value
                self.i += 3
                inner = self._primary()
                return {"$cast": cast, "value": inner}
            self.i += 1
            v = self.expr()
            self.expect_p(")")
            return v
        if tok.kind == "ident":
            if tok.value in ("true", "false"):
                self.i += 1
                return tok.value == "true"
            if tok.value == "null":
                self.i += 1
                return None
            if tok.value == "new":
                return self._new()
            if tok.value == "typeof" or tok.value == "nameof":
                self.i += 1
                return {"$raw": tok.value + self.skip_balanced("(", ")")}
            name = self.dotted_ident()
            if self.is_p("("):
                return {"$raw": name + self.skip_balanced("(", ")")}
            return {"$ref": name}
        if tok.kind == "punct" and tok.value == "[":
            # collection expression [a, b]
            self.i += 1
            items = []
            while not self.is_p("]"):
                items.append(self.expr())
                if self.is_p(","):
                    self.i += 1
            self.i += 1
            return items
        raise ValueError(f"unexpected token {tok}")

    def _new(self) -> Any:
        self.i += 1  # new
        type_name = None
        if self.peek() and self.peek().kind == "ident":
            type_name = self.dotted_ident()
            if self.is_p("<"):
                self.skip_balanced("<", ">")
        if self.is_p("["):
            # new[] or new T[] or new T[n]
            self.skip_balanced("[", "]")
            if self.is_p("{"):
                return self._initializer()
            return []
        if self.is_p("("):
            args_raw = self.skip_balanced("(", ")")
            if self.is_p("{"):
                init = self._initializer(allow_assign=True)
                return {"$new": type_name, "args": args_raw, "init": init}
            return {"$new": type_name, "args": args_raw}
        if self.is_p("{"):
            return self._initializer(allow_assign=True)
        raise ValueError("bad new expression")

    def _initializer(self, allow_assign: bool = False) -> Any:
        self.expect_p("{")
        items: list[Any] = []
        named: dict[str, Any] = {}
        while not self.is_p("}"):
            if allow_assign and self.peek().kind == "ident" and self.is_p("=", 1):
                key = self.peek().value
                self.i += 2
                named[key] = self.expr()
            else:
                items.append(self.expr())
            if self.is_p(","):
                self.i += 1
        self.i += 1
        if named:
            return {"$init": named, "items": items}
        return items

    def attribute_args(self) -> tuple[list[Any], dict[str, Any]]:
        self.expect_p("(")
        args: list[Any] = []
        named: dict[str, Any] = {}
        while not self.is_p(")"):
            if self.peek().kind == "ident" and self.is_p("=", 1) and not self.is_p("=", 2):
                key = self.peek().value
                self.i += 2
                named[key] = self.expr()
            else:
                args.append(self.expr())
            if self.is_p(","):
                self.i += 1
        self.i += 1
        return args, named


def parse_params(sig: str) -> list[dict[str, Any]]:
    inner = sig.strip()[1:-1].strip()
    if not inner:
        return []
    params, depth, cur = [], 0, ""
    for ch in inner:
        if ch in "<([{":
            depth += 1
        elif ch in ">)]}":
            depth -= 1
        if ch == "," and depth == 0:
            params.append(cur)
            cur = ""
        else:
            cur += ch
    params.append(cur)
    out = []
    for p in params:
        p = p.strip()
        default = None
        has_default = False
        if "=" in p:
            p, d = p.split("=", 1)
            p = p.strip()
            has_default = True
            dtoks = tokenize(d.strip())
            default = Parser(dtoks, d.strip()).expr() if dtoks else None
        for mod in ("params ", "ref ", "out ", "in "):
            if p.startswith(mod):
                p = p[len(mod) :]
        type_name, name = p.rsplit(None, 1)
        entry: dict[str, Any] = {"name": name, "type": type_name}
        if has_default:
            entry["default"] = default
        out.append(entry)
    return out


def extract(path: Path) -> dict[str, Any]:
    src = path.read_text(encoding="utf-8-sig")
    toks = tokenize(src)
    p = Parser(toks, src)
    methods: dict[str, Any] = {}
    pending: list[dict[str, Any]] = []
    pending_attrs: list[str] = []
    while p.i < len(toks):
        tok = toks[p.i]
        if tok.kind == "punct" and tok.value == "[":
            # attribute list
            p.i += 1
            while True:
                if p.peek().kind != "ident":
                    # not an attribute (e.g. array indexer); bail out
                    break
                name = p.dotted_ident()
                if name == "TestCase":
                    args, named = p.attribute_args()
                    pending.append({"args": args, **({"named": named} if named else {})})
                else:
                    if p.is_p("("):
                        raw = p.skip_balanced("(", ")")
                        pending_attrs.append(name + raw)
                    else:
                        pending_attrs.append(name)
                if p.is_p(","):
                    p.i += 1
                    continue
                break
            if p.is_p("]"):
                p.i += 1
            continue
        if tok.kind == "ident" and tok.value in ("public", "private", "protected", "internal"):
            # method declaration?
            j = p.i + 1
            while j < len(toks) and toks[j].kind == "ident" and toks[j].value in ("static", "async", "virtual", "override"):
                j += 1
            # return type (ident possibly generic / array) then name then '('
            k = j
            if k < len(toks) and toks[k].kind == "ident":
                k += 1
                while k < len(toks) and toks[k].kind == "punct" and toks[k].value in "<>[],.?":
                    k += 1
                    if k < len(toks) and toks[k].kind == "ident" and toks[k - 1].value in "<,.":
                        k += 1
                if k < len(toks) and toks[k].kind == "ident" and k + 1 < len(toks) and toks[k + 1].kind == "punct" and toks[k + 1].value == "(":
                    name = toks[k].value
                    p.i = k + 1
                    sig = p.skip_balanced("(", ")")
                    if pending or pending_attrs:
                        entry = methods.setdefault(name, {"params": parse_params(sig), "cases": []})
                        entry["cases"].extend(pending)
                        if pending_attrs:
                            entry.setdefault("attributes", []).extend(pending_attrs)
                    pending, pending_attrs = [], []
                    continue
        if tok.kind == "punct" and tok.value in ";{}":
            # attributes only attach to the next member
            if tok.value != "{":
                pending_attrs = [] if not pending else pending_attrs
        p.i += 1
    return {"source": path.as_posix().split("/reference/")[-1], "methods": methods}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    total = 0
    for f in args.files:
        data = extract(f)
        n = sum(len(m["cases"]) for m in data["methods"].values())
        total += n
        (args.out / f"{f.stem}.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"{f.name}: {len(data['methods'])} methods, {n} cases")
    print(f"total cases: {total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
