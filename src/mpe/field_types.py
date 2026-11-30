"""Field types: option validation (at metadata time) and value coercion (at save time).

Storage format in mpe_record.data (JSONB):
  text, long_text, email, url, picklist, lookup  -> string
  number, currency, percent                      -> canonical decimal string, e.g. "1250.50"
                                                    (exact; cast with ::numeric when querying)
  checkbox                                       -> true / false (never null)
  date                                           -> "YYYY-MM-DD"
  datetime                                       -> UTC ISO-8601, e.g. "2026-11-30T21:45:00.000Z"
Empty strings are stored as null, as on Salesforce.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from mpe.errors import ErrorDetail, MetadataError
from mpe.ids import is_valid_id


class FieldType(StrEnum):
    TEXT = "text"
    LONG_TEXT = "long_text"
    NUMBER = "number"
    CURRENCY = "currency"
    PERCENT = "percent"
    CHECKBOX = "checkbox"
    DATE = "date"
    DATETIME = "datetime"
    EMAIL = "email"
    URL = "url"
    PICKLIST = "picklist"
    LOOKUP = "lookup"


NUMERIC_TYPES = {FieldType.NUMBER, FieldType.CURRENCY, FieldType.PERCENT}
STRING_TYPES = {FieldType.TEXT, FieldType.LONG_TEXT, FieldType.EMAIL, FieldType.URL}
UNIQUE_CAPABLE = {FieldType.TEXT, FieldType.EMAIL, FieldType.NUMBER}

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_URL_RE = re.compile(r"^https?://[^\s]+$", re.IGNORECASE)
_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class FieldDef:
    id: int
    api_name: str
    label: str
    type: FieldType
    required: bool = False
    is_unique: bool = False
    indexed: bool = False
    options: dict[str, Any] = field(default_factory=dict)


class FieldValueError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


# ---------------------------------------------------------------- options


def _int_option(options: dict, key: str, default: int, lo: int, hi: int, errors: list, fname: str) -> int:
    value = options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int) or not lo <= value <= hi:
        errors.append(ErrorDetail("INVALID_OPTION", f"'{key}' must be an integer between {lo} and {hi}", (fname,)))
        return default
    return value


def normalize_options(ftype: FieldType, options: dict[str, Any] | None, fname: str) -> dict[str, Any]:
    """Validate type-specific options and fill defaults. Raises MetadataError."""
    options = dict(options or {})
    errors: list[ErrorDetail] = []
    out: dict[str, Any] = {}
    allowed: set[str]

    if ftype == FieldType.TEXT:
        allowed = {"length"}
        out["length"] = _int_option(options, "length", 255, 1, 255, errors, fname)
    elif ftype == FieldType.LONG_TEXT:
        allowed = {"length"}
        out["length"] = _int_option(options, "length", 32768, 256, 131072, errors, fname)
    elif ftype in NUMERIC_TYPES:
        allowed = {"precision", "scale"}
        default_scale = 2 if ftype == FieldType.CURRENCY else 0
        precision = _int_option(options, "precision", 18, 1, 18, errors, fname)
        scale = _int_option(options, "scale", default_scale, 0, 17, errors, fname)
        if scale > precision:
            errors.append(ErrorDetail("INVALID_OPTION", "'scale' cannot exceed 'precision'", (fname,)))
        out.update(precision=precision, scale=scale)
    elif ftype == FieldType.PICKLIST:
        allowed = {"values"}
        values = options.get("values")
        if (
            not isinstance(values, list)
            or not values
            or not all(isinstance(v, str) and v.strip() for v in values)
        ):
            errors.append(ErrorDetail("INVALID_OPTION", "'values' must be a non-empty list of non-empty strings", (fname,)))
        elif len({v.lower() for v in values}) != len(values):
            errors.append(ErrorDetail("INVALID_OPTION", "picklist values must be unique (case-insensitive)", (fname,)))
        else:
            out["values"] = list(values)
    elif ftype == FieldType.LOOKUP:
        allowed = {"reference_to"}
        ref = options.get("reference_to")
        if not isinstance(ref, str) or not ref:
            errors.append(ErrorDetail("INVALID_OPTION", "'reference_to' (target object api name) is required", (fname,)))
        else:
            out["reference_to"] = ref
    else:
        allowed = set()

    unknown = sorted(set(options) - allowed)
    if unknown:
        errors.append(ErrorDetail("INVALID_OPTION", f"unknown option(s) for {ftype.value}: {', '.join(unknown)}", (fname,)))
    if errors:
        raise MetadataError(errors)
    return out


# ---------------------------------------------------------------- values


def _decimal(value: Any) -> Decimal:
    if isinstance(value, bool):
        raise FieldValueError("INVALID_TYPE", "expected a number, got a boolean")
    if isinstance(value, (int, Decimal)):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    if isinstance(value, str):
        try:
            d = Decimal(value.strip())
        except InvalidOperation:
            raise FieldValueError("INVALID_TYPE", f"'{value}' is not a valid number") from None
        if not d.is_finite():
            raise FieldValueError("INVALID_TYPE", "number must be finite")
        return d
    raise FieldValueError("INVALID_TYPE", f"expected a number, got {type(value).__name__}")


def coerce_value(f: FieldDef, value: Any) -> Any:
    """Convert an input value to its stored form. Returns None for null. Raises FieldValueError."""
    t = f.type

    if t == FieldType.CHECKBOX:
        if value is None:
            return False
        if not isinstance(value, bool):
            raise FieldValueError("INVALID_TYPE", "expected true or false")
        return value

    if value is None or (isinstance(value, str) and value == ""):
        return None

    if t in STRING_TYPES or t == FieldType.PICKLIST:
        if not isinstance(value, str):
            raise FieldValueError("INVALID_TYPE", f"expected a string, got {type(value).__name__}")

    if t in (FieldType.TEXT, FieldType.LONG_TEXT):
        if len(value) > f.options["length"]:
            raise FieldValueError("STRING_TOO_LONG", f"max length is {f.options['length']}")
        return value

    if t == FieldType.EMAIL:
        if len(value) > 80 or not _EMAIL_RE.match(value):
            raise FieldValueError("INVALID_EMAIL_ADDRESS", f"'{value}' is not a valid email address")
        return value

    if t == FieldType.URL:
        if len(value) > 255 or not _URL_RE.match(value):
            raise FieldValueError("INVALID_URL", f"'{value}' is not a valid http(s) URL")
        return value

    if t == FieldType.PICKLIST:
        if value not in f.options["values"]:
            raise FieldValueError("INVALID_OR_NULL_FOR_RESTRICTED_PICKLIST", f"bad value for restricted picklist: '{value}'")
        return value

    if t in NUMERIC_TYPES:
        precision, scale = f.options["precision"], f.options["scale"]
        d = _decimal(value).quantize(Decimal(1).scaleb(-scale), rounding=ROUND_HALF_UP)
        integer_digits = len(str(abs(d)).split(".")[0].lstrip("0"))
        if integer_digits > precision - scale:
            raise FieldValueError("NUMBER_OUTSIDE_VALID_RANGE", f"value exceeds precision {precision}, scale {scale}")
        return format(d, "f")

    if t == FieldType.DATE:
        if isinstance(value, datetime):
            raise FieldValueError("INVALID_TYPE", "expected a date, got a datetime")
        if isinstance(value, date):
            return value.isoformat()
        if isinstance(value, str) and _DATE_RE.match(value):
            try:
                return date.fromisoformat(value).isoformat()
            except ValueError:
                pass
        raise FieldValueError("INVALID_TYPE", f"'{value}' is not a valid date (YYYY-MM-DD)")

    if t == FieldType.DATETIME:
        dt: datetime | None = None
        if isinstance(value, datetime):
            dt = value
        elif isinstance(value, str):
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                dt = None
        if dt is None:
            raise FieldValueError("INVALID_TYPE", f"'{value}' is not a valid ISO-8601 datetime")
        if dt.tzinfo is None:
            raise FieldValueError("INVALID_TYPE", "datetime must include a timezone offset")
        return dt.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")

    if t == FieldType.LOOKUP:
        if not is_valid_id(value):
            raise FieldValueError("MALFORMED_ID", f"'{value}' is not a valid record id")
        return value

    raise FieldValueError("INVALID_TYPE", f"unsupported field type {t}")


def present_value(f: FieldDef, stored: Any) -> Any:
    """Stored form -> API form."""
    if f.type == FieldType.CHECKBOX:
        return bool(stored) if stored is not None else False
    if stored is None:
        return None
    if f.type in NUMERIC_TYPES:
        return Decimal(stored)
    return stored
