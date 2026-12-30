"""Load NUnit [TestCase] data extracted by backend/tools/port_testcases.py as pytest params.

Each test module passes a resolver for C# enum/constant references ("Language.English" ->
the ported object). Cases marked Ignore/Explicit in the reference are skipped with the
reference's own reason.
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path
from typing import Any

import pytest

DATA = Path(__file__).parent / "data"


@cache
def _load(app: str, fixture: str) -> dict[str, Any]:
    return json.loads((DATA / app / f"{fixture}.json").read_text(encoding="utf-8"))


def _resolve(value: Any, refs: dict[str, Any]) -> Any:
    if isinstance(value, list):
        return [_resolve(v, refs) for v in value]
    if isinstance(value, dict):
        if "$ref" in value:
            name = value["$ref"]
            head, _, attr = name.partition(".")
            if name in refs:
                return refs[name]
            if head in refs:
                return getattr(refs[head], attr) if attr else refs[head]
            raise KeyError(f"Unresolved reference {name}")
        if "$cast" in value:
            inner = _resolve(value["value"], refs)
            return int(inner) if value["$cast"] == "int" else inner
        raise ValueError(f"Unsupported value {value}")
    return value


def cases(app: str, fixture: str, method: str, refs: dict[str, Any] | None = None) -> list[Any]:
    data = _load(app, fixture)["methods"][method]
    params = data["params"]
    refs = refs or {}
    out = []
    for i, case in enumerate(data["cases"]):
        args = [_resolve(a, refs) for a in case["args"]]
        # Fill omitted optional parameters with their declared defaults.
        for p in params[len(args) :]:
            args.append(_resolve(p.get("default"), refs))
        named = case.get("named", {})
        marks = []
        if "Ignore" in named or "IgnoreReason" in named:
            marks.append(pytest.mark.skip(reason=f"Ignored in reference: {named.get('Ignore') or named.get('IgnoreReason')}"))
        if named.get("Explicit"):
            marks.append(pytest.mark.skip(reason="Explicit-only in reference"))
        first = args[0] if args else i
        case_id = f"{i}-{str(first)[:60]}"
        out.append(pytest.param(*args, id=case_id, marks=marks))
    return out


def method_names(app: str, fixture: str) -> list[str]:
    return list(_load(app, fixture)["methods"])
