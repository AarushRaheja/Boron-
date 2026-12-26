"""Turns request values into Python values using the field rules in src/schema.py. Anything wrong is a 422."""

import datetime
import math

from src.errors import Fail


def value(name, spec, raw):
    kind = spec["type"]
    if raw is None:
        if spec.get("required"):
            raise Fail(422, f"{name} is required")
        return None
    if isinstance(raw, str) and kind in ("int", "number", "bool", "ref") and spec.get("_query"):
        try:
            raw = {"true": True, "false": False}[raw] if kind == "bool" else float(raw) if kind == "number" else int(raw)
        except (KeyError, ValueError):
            raise Fail(422, f"{name} must be a {kind}") from None
    ok = {"text": str, "enum": str, "date": str, "bool": bool, "int": int, "ref": int, "number": (int, float)}[kind]
    if not isinstance(raw, ok) or (isinstance(raw, bool) and kind != "bool"):
        raise Fail(422, f"{name} must be a {kind}")
    if kind == "date":
        try:
            raw = datetime.date.fromisoformat(raw)
        except ValueError:
            raise Fail(422, f"{name} must be a date like 2026-01-31") from None
    if kind == "number":
        raw = float(raw)
        if not math.isfinite(raw):
            raise Fail(422, f"{name} must be a finite number")
    if kind in ("int", "ref") and abs(raw) >= 2**63:
        raise Fail(422, f"{name} is too large")
    if kind == "text" and (("\x00" in raw) or (spec.get("required") and not raw.strip())):
        raise Fail(422, f"{name} must not be empty")
    if "values" in spec and raw not in spec["values"]:
        raise Fail(422, f"{name} must be one of {', '.join(spec['values'])}")
    if "min" in spec and raw < spec["min"]:
        raise Fail(422, f"{name} must be at least {spec['min']}")
    if "max" in spec and raw > spec["max"]:
        raise Fail(422, f"{name} must be at most {spec['max']}")
    return raw


def body(fields, raw, *, partial=False, query=False):
    if not isinstance(raw, dict):
        raise Fail(422, "send a JSON object")
    unknown = [k for k in raw if k not in fields]
    if unknown:
        raise Fail(422, f"unknown field {unknown[0]}")
    out = {}
    for name, spec in fields.items():
        if name in raw:
            if spec.get("readonly"):
                raise Fail(422, f"{name} is set by the system")
            out[name] = value(name, {**spec, "_query": query}, raw[name])
        elif not partial:
            if spec.get("required"):
                raise Fail(422, f"{name} is required")
            out[name] = spec.get("default")
    return out
