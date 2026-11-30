from decimal import Decimal

import pytest

from mpe.errors import NotFoundError, RecordError
from mpe.metadata import MetadataService
from mpe.records import RecordService
from mpe.users import create_user


@pytest.fixture
def app_schema(conn):
    meta = MetadataService(conn)
    meta.create_object("Customer", "Customer")
    meta.create_field("Customer", "Email", "Email", "email", unique=True)
    meta.create_object("Invoice", "Invoice")
    meta.create_field("Invoice", "Amount", "Amount", "currency", required=True)
    meta.create_field("Invoice", "Status", "Status", "picklist", options={"values": ["Draft", "Sent", "Paid"]})
    meta.create_field("Invoice", "Paid", "Paid", "checkbox")
    meta.create_field("Invoice", "DueDate", "Due date", "date")
    meta.create_field("Invoice", "Customer", "Customer", "lookup", options={"reference_to": "Customer"})
    return meta


def codes(exc_info):
    return sorted(e.code for e in exc_info.value.errors)


def test_create_and_get(conn, user, app_schema):
    rs = RecordService(conn, user)
    cust = rs.create("Customer", {"Name": "Acme", "Email": "ap@acme.example"})
    inv = rs.create("Invoice", {"Name": "INV-1", "Amount": "1250.5", "Status": "Draft", "Customer": cust["Id"]})

    assert inv["Id"].startswith(app_schema.get_object("Invoice").key_prefix) and len(inv["Id"]) == 18
    assert inv["Amount"] == Decimal("1250.50")
    assert inv["Paid"] is False and inv["DueDate"] is None
    assert inv["OwnerId"] == inv["CreatedById"] == user
    assert rs.get("invoice", inv["Id"]) == inv


def test_field_names_are_case_insensitive_on_input(conn, user, app_schema):
    inv = RecordService(conn, user).create("Invoice", {"name": "INV-1", "amount": 10, "STATUS": "Sent"})
    assert inv["Status"] == "Sent" and inv["Name"] == "INV-1"


def test_all_errors_are_reported_together(conn, user, app_schema):
    with pytest.raises(RecordError) as exc:
        RecordService(conn, user).create(
            "Invoice",
            {"Status": "Unknown", "DueDate": "31/12/2026", "Nope": 1, "CreatedDate": "x"},
        )
    assert codes(exc) == [
        "INVALID_FIELD",
        "INVALID_FIELD_FOR_INSERT_UPDATE",
        "INVALID_OR_NULL_FOR_RESTRICTED_PICKLIST",
        "INVALID_TYPE",
        "REQUIRED_FIELD_MISSING",  # Amount
        "REQUIRED_FIELD_MISSING",  # Name
    ]


def test_lookup_must_point_to_existing_record_of_right_object(conn, user, app_schema):
    rs = RecordService(conn, user)
    other = rs.create("Invoice", {"Name": "INV-0", "Amount": 1})
    with pytest.raises(RecordError) as exc:
        rs.create("Invoice", {"Name": "INV-1", "Amount": 1, "Customer": other["Id"]})
    assert codes(exc) == ["INVALID_CROSS_REFERENCE_KEY"]


def test_unique_field_rejects_duplicates_and_transaction_survives(conn, user, app_schema):
    rs = RecordService(conn, user)
    rs.create("Customer", {"Name": "A", "Email": "x@y.example"})
    with pytest.raises(RecordError) as exc:
        rs.create("Customer", {"Name": "B", "Email": "x@y.example"})
    assert codes(exc) == ["DUPLICATE_VALUE"]
    # The savepoint kept the outer transaction usable.
    assert rs.create("Customer", {"Name": "C", "Email": "z@y.example"})["Name"] == "C"


def test_update_merges_and_rechecks_required(conn, user, app_schema):
    rs = RecordService(conn, user)
    inv = rs.create("Invoice", {"Name": "INV-1", "Amount": 10, "Status": "Draft"})
    updated = rs.update("Invoice", inv["Id"], {"Status": "Paid", "Paid": True})
    assert updated["Amount"] == Decimal("10.00") and updated["Status"] == "Paid" and updated["Paid"] is True
    assert updated["LastModifiedDate"] >= inv["LastModifiedDate"]

    with pytest.raises(RecordError) as exc:
        rs.update("Invoice", inv["Id"], {"Amount": None})
    assert codes(exc) == ["REQUIRED_FIELD_MISSING"]


def test_owner_can_be_reassigned_to_active_user_only(conn, user, app_schema):
    rs = RecordService(conn, user)
    other = create_user(conn, "rep@example.com")
    inv = rs.create("Invoice", {"Name": "INV-1", "Amount": 1, "OwnerId": other})
    assert inv["OwnerId"] == other
    with pytest.raises(RecordError) as exc:
        rs.update("Invoice", inv["Id"], {"OwnerId": "005000000000000XYZ"})
    assert codes(exc) == ["INVALID_CROSS_REFERENCE_KEY"]


def test_get_with_wrong_object_or_bad_id_is_not_found(conn, user, app_schema):
    rs = RecordService(conn, user)
    cust = rs.create("Customer", {"Name": "Acme"})
    with pytest.raises(NotFoundError):
        rs.get("Invoice", cust["Id"])
    with pytest.raises(NotFoundError):
        rs.get("Customer", "bad")


def test_delete_is_restricted_while_referenced(conn, user, app_schema):
    rs = RecordService(conn, user)
    cust = rs.create("Customer", {"Name": "Acme"})
    inv = rs.create("Invoice", {"Name": "INV-1", "Amount": 1, "Customer": cust["Id"]})
    with pytest.raises(RecordError) as exc:
        rs.delete("Customer", cust["Id"])
    assert codes(exc) == ["DELETE_FAILED"]
    rs.delete("Invoice", inv["Id"])
    rs.delete("Customer", cust["Id"])
    with pytest.raises(NotFoundError):
        rs.get("Customer", cust["Id"])


def test_inactive_or_unknown_user_cannot_act(conn, app_schema):
    with pytest.raises(NotFoundError):
        RecordService(conn, "005000000000000XYZ")
