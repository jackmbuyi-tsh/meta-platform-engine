"""Pure value-coercion tests; no database needed."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from mpe.errors import MetadataError
from mpe.field_types import FieldDef, FieldType, FieldValueError, coerce_value, normalize_options, present_value


def fdef(t: FieldType, **options) -> FieldDef:
    return FieldDef(id=1, api_name="F", label="F", type=t, options=normalize_options(t, options, "F"))


def code_of(f, value):
    with pytest.raises(FieldValueError) as exc:
        coerce_value(f, value)
    return exc.value.code


def test_text_length_and_empty_string_is_null():
    f = fdef(FieldType.TEXT, length=5)
    assert coerce_value(f, "abcde") == "abcde"
    assert coerce_value(f, "") is None
    assert code_of(f, "abcdef") == "STRING_TOO_LONG"
    assert code_of(f, 12) == "INVALID_TYPE"


def test_currency_rounds_half_up_to_scale():
    f = fdef(FieldType.CURRENCY)
    assert coerce_value(f, "10.005") == "10.01"
    assert coerce_value(f, 3) == "3.00"
    assert coerce_value(f, 0.1) == "0.10"
    assert present_value(f, "3.00") == Decimal("3.00")


def test_number_precision_limits():
    f = fdef(FieldType.NUMBER, precision=5, scale=2)
    assert coerce_value(f, "999.99") == "999.99"
    assert code_of(f, "1000") == "NUMBER_OUTSIDE_VALID_RANGE"
    assert code_of(f, "abc") == "INVALID_TYPE"
    assert code_of(f, True) == "INVALID_TYPE"
    assert code_of(f, "NaN") == "INVALID_TYPE"


def test_checkbox_is_never_null():
    f = fdef(FieldType.CHECKBOX)
    assert coerce_value(f, None) is False
    assert coerce_value(f, True) is True
    assert code_of(f, "true") == "INVALID_TYPE"


def test_date_and_datetime():
    d = fdef(FieldType.DATE)
    assert coerce_value(d, "2026-02-28") == "2026-02-28"
    assert coerce_value(d, date(2026, 1, 2)) == "2026-01-02"
    assert code_of(d, "2026-02-30") == "INVALID_TYPE"
    assert code_of(d, "28/02/2026") == "INVALID_TYPE"

    dt = fdef(FieldType.DATETIME)
    assert coerce_value(dt, "2026-11-30T16:45:00-05:00") == "2026-11-30T21:45:00.000Z"
    assert coerce_value(dt, datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=1)))) == "2025-12-31T23:00:00.000Z"
    assert code_of(dt, "2026-11-30T16:45:00") == "INVALID_TYPE"  # no offset


def test_email_url_picklist_lookup():
    assert code_of(fdef(FieldType.EMAIL), "not-an-email") == "INVALID_EMAIL_ADDRESS"
    assert code_of(fdef(FieldType.URL), "ftp://x.y") == "INVALID_URL"
    p = fdef(FieldType.PICKLIST, values=["Open", "Closed"])
    assert coerce_value(p, "Open") == "Open"
    assert code_of(p, "open") == "INVALID_OR_NULL_FOR_RESTRICTED_PICKLIST"
    lk = fdef(FieldType.LOOKUP, reference_to="Account")
    assert code_of(lk, "short") == "MALFORMED_ID"


@pytest.mark.parametrize(
    "ftype, options",
    [
        (FieldType.TEXT, {"length": 0}),
        (FieldType.TEXT, {"length": 256}),
        (FieldType.NUMBER, {"precision": 5, "scale": 6}),
        (FieldType.PICKLIST, {"values": []}),
        (FieldType.PICKLIST, {"values": ["A", "a"]}),
        (FieldType.LOOKUP, {}),
        (FieldType.CHECKBOX, {"length": 3}),
    ],
)
def test_invalid_options_are_rejected(ftype, options):
    with pytest.raises(MetadataError):
        normalize_options(ftype, options, "F")
