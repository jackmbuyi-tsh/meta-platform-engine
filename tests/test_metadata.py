import pytest
from sqlalchemy import text

from mpe.errors import MetadataError, NotFoundError
from mpe.metadata import MetadataService
from mpe.records import RecordService


def codes(exc_info):
    return [e.code for e in exc_info.value.errors]


def test_create_object_assigns_unique_key_prefixes(conn):
    meta = MetadataService(conn)
    a = meta.create_object("Invoice", "Invoice")
    b = meta.create_object("Payment", "Payment")
    assert a.key_prefix == "a00" and b.key_prefix == "a01"
    assert meta.get_object("invoice").api_name == "Invoice"  # case-insensitive lookup


@pytest.mark.parametrize("name", ["1Bad", "has space", "double__underscore", "trailing_", "x" * 41, ""])
def test_invalid_object_names(conn, name):
    with pytest.raises(MetadataError) as exc:
        MetadataService(conn).create_object(name, "Label")
    assert codes(exc) == ["INVALID_API_NAME"]


def test_duplicate_object_name_is_case_insensitive(conn):
    meta = MetadataService(conn)
    meta.create_object("Invoice", "Invoice")
    with pytest.raises(MetadataError) as exc:
        meta.create_object("INVOICE", "Invoice")
    assert codes(exc) == ["DUPLICATE_DEVELOPER_NAME"]


def test_create_fields_and_describe(conn):
    meta = MetadataService(conn)
    meta.create_object("Invoice", "Invoice")
    meta.create_field("Invoice", "Amount", "Amount", "currency", required=True)
    meta.create_field("Invoice", "Status", "Status", "picklist", options={"values": ["Draft", "Sent", "Paid"]})
    obj = meta.get_object("Invoice")
    assert [f.api_name for f in obj.fields.values()] == ["Amount", "Status"]
    assert obj.field("amount").options == {"precision": 18, "scale": 2}


def test_reserved_and_duplicate_field_names(conn):
    meta = MetadataService(conn)
    meta.create_object("Invoice", "Invoice")
    with pytest.raises(MetadataError) as exc:
        meta.create_field("Invoice", "ownerid", "Owner", "text")
    assert codes(exc) == ["INVALID_API_NAME"]
    meta.create_field("Invoice", "Code", "Code", "text")
    with pytest.raises(MetadataError) as exc:
        meta.create_field("Invoice", "CODE", "Code", "text")
    assert codes(exc) == ["DUPLICATE_DEVELOPER_NAME"]


def test_lookup_requires_existing_target(conn):
    meta = MetadataService(conn)
    meta.create_object("Invoice", "Invoice")
    with pytest.raises(MetadataError) as exc:
        meta.create_field("Invoice", "Customer", "Customer", "lookup", options={"reference_to": "Nope"})
    assert codes(exc) == ["INVALID_OPTION"]
    meta.create_object("Customer", "Customer")
    f = meta.create_field("Invoice", "Customer", "Customer", "lookup", options={"reference_to": "customer"})
    assert f.options["reference_to"] == "Customer" and f.indexed is True


def test_unique_and_indexed_fields_create_partial_indexes(conn):
    meta = MetadataService(conn)
    obj = meta.create_object("Invoice", "Invoice")
    meta.create_field("Invoice", "Number", "Number", "text", unique=True)
    meta.create_field("Invoice", "Ref", "Ref", "text", indexed=True)
    names = set(conn.scalars(text("SELECT indexname FROM pg_indexes WHERE tablename = 'mpe_record'")))
    assert any(n.startswith(f"mpe_rec_{obj.id}_") and n.endswith("_uq") for n in names)
    assert any(n.startswith(f"mpe_rec_{obj.id}_") and n.endswith("_ix") for n in names)


def test_required_field_cannot_be_added_once_records_exist(conn, user):
    meta = MetadataService(conn)
    meta.create_object("Invoice", "Invoice")
    RecordService(conn, user).create("Invoice", {"Name": "INV-1"})
    with pytest.raises(MetadataError) as exc:
        meta.create_field("Invoice", "Amount", "Amount", "currency", required=True)
    assert codes(exc) == ["INVALID_OPTION"]


def test_delete_field_removes_data_and_index(conn, user):
    meta = MetadataService(conn)
    meta.create_object("Invoice", "Invoice")
    meta.create_field("Invoice", "Number", "Number", "text", unique=True)
    rec = RecordService(conn, user).create("Invoice", {"Name": "INV-1", "Number": "001"})
    meta.delete_field("Invoice", "number")
    assert "Number" not in RecordService(conn, user).get("Invoice", rec["Id"])
    raw = conn.scalar(text("SELECT data FROM mpe_record WHERE id = :id"), {"id": rec["Id"]})
    assert raw == {}


def test_object_referenced_by_lookup_cannot_be_deleted(conn):
    meta = MetadataService(conn)
    meta.create_object("Customer", "Customer")
    meta.create_object("Invoice", "Invoice")
    meta.create_field("Invoice", "Customer", "Customer", "lookup", options={"reference_to": "Customer"})
    with pytest.raises(MetadataError) as exc:
        meta.delete_object("Customer")
    assert codes(exc) == ["DELETE_FAILED"]
    meta.delete_object("Invoice")
    meta.delete_object("Customer")
    with pytest.raises(NotFoundError):
        meta.get_object("Customer")
