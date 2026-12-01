# SPDX-License-Identifier: AGPL-3.0-only
"""Schema-level check of a tool call's arguments (SPEC §180.5, §180.9).

The subset of JSON Schema the server tools use: an object with `properties`,
`required`, per-property `type` (a name or a list of names), `enum` and
array `items`. Unknown keys are an error. Strings that the XML tool-call
parser already coerces count as valid: `"5"` for an integer or number,
`"true"`/`"false"` for a boolean.

P0 uses it to measure the argument validity of every call in the eval;
P1's `use_tool` reuses it to validate (and `coerce`) a pack tool's arguments. Pure
functions, no imports from the rest of the package.
"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List

_INT = re.compile(r"[-+]?\d+")
_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def _is(value: Any, typ: str) -> bool:
    if typ == "string":
        return isinstance(value, str)
    if typ == "boolean":
        return isinstance(value, bool) or (isinstance(value, str) and value.strip().lower() in ("true", "false"))
    if typ == "integer":
        if isinstance(value, bool):
            return False
        if isinstance(value, int) or (isinstance(value, float) and value.is_integer()):
            return True
        return isinstance(value, str) and bool(_INT.fullmatch(value.strip()))
    if typ == "number":
        if isinstance(value, bool):
            return False
        return isinstance(value, (int, float)) or (isinstance(value, str) and bool(_NUM.fullmatch(value.strip())))
    if typ == "array":
        return isinstance(value, list)
    if typ == "object":
        return isinstance(value, dict)
    if typ == "null":
        return value is None
    return True                     # a type this checker does not know: not its call


def _check(value: Any, schema: Dict[str, Any], path: str, out: List[str]) -> None:
    types = schema.get("type")
    types = [types] if isinstance(types, str) else list(types or [])
    if types and not any(_is(value, t) for t in types):
        out.append(f'{path}: expected {"|".join(types)}, got {type(value).__name__}')
        return
    enum = schema.get("enum")
    if enum is not None and value not in enum and str(value) not in [str(e) for e in enum]:
        out.append(f"{path}: {value!r} is not one of {', '.join(map(str, enum))}")
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        for i, v in enumerate(value[:50]):
            _check(v, schema["items"], f"{path}[{i}]", out)
    if isinstance(value, dict) and isinstance(schema.get("properties"), dict):
        _object(value, schema, path, out)


def _object(args: Dict[str, Any], schema: Dict[str, Any], path: str, out: List[str]) -> None:
    props = schema.get("properties") or {}
    for k in schema.get("required") or []:
        if k not in args or args[k] is None or args[k] == "":
            out.append(f'{path + "." if path else ""}{k}: missing required')
    for k, v in args.items():
        sub = props.get(k)
        name = f'{path + "." if path else ""}{k}'
        if sub is None:
            if schema.get("additionalProperties", False) is False and props:
                out.append(f"{name}: unknown parameter")
            continue
        if v is None and k not in (schema.get("required") or []):
            continue                # an optional parameter left empty
        _check(v, sub, name, out)


def errors(schema: Dict[str, Any] | None, args: Any) -> List[str]:
    """The problems of `args` (a dict or its JSON string) against a tool's
    parameter schema; [] = valid. A missing schema accepts any object."""
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except ValueError:
            return ["arguments: not valid JSON"]
    if not isinstance(args, dict):
        return ["arguments: not an object"]
    if not isinstance(schema, dict):
        return []
    out: List[str] = []
    _object(args, schema, "", out)
    return out


def _coerced(value: Any, schema: Dict[str, Any]) -> Any:
    types = schema.get("type")
    types = [types] if isinstance(types, str) else list(types or [])
    if not isinstance(value, str) or "string" in types:
        return value
    s = value.strip()
    if "boolean" in types and s.lower() in ("true", "false"):
        return s.lower() == "true"
    if "integer" in types and _INT.fullmatch(s):
        return int(s)
    if "number" in types and _NUM.fullmatch(s):
        f = float(s)
        return int(f) if f.is_integer() and "integer" in types else f
    return value


def coerce(schema: Dict[str, Any] | None, args: Dict[str, Any]) -> Dict[str, Any]:
    """`args` with the top-level strings that `errors` accepts for a number or
    a boolean turned into that type (`"5"` → 5, `"true"` → True): what the
    XML tool-call parser does for a native call (SPEC §180.5, `use_tool`)."""
    props = (schema or {}).get("properties") or {}
    return {k: (_coerced(v, props[k]) if isinstance(props.get(k), dict) else v) for k, v in args.items()}
