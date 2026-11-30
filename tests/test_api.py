import pytest
from fastapi.testclient import TestClient

from mpe.api.main import app, get_conn


@pytest.fixture
def client(conn):
    app.dependency_overrides[get_conn] = lambda: conn
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_end_to_end_define_object_and_save_records(client):
    user = client.post("/users", json={"username": "admin@example.com"}).json()["id"]
    h = {"X-User-Id": user}

    assert client.post("/metadata/objects", json={"api_name": "Invoice", "label": "Invoice"}).status_code == 201
    r = client.post(
        "/metadata/objects/Invoice/fields",
        json={"api_name": "Amount", "label": "Amount", "type": "currency", "required": True},
    )
    assert r.status_code == 201

    described = client.get("/metadata/objects/invoice").json()
    assert [f["api_name"] for f in described["fields"]] == ["Amount"]

    created = client.post("/data/Invoice", json={"Name": "INV-1", "Amount": 99.5}, headers=h)
    assert created.status_code == 201
    rid = created.json()["Id"]

    patched = client.patch(f"/data/Invoice/{rid}", json={"Amount": "120"}, headers=h).json()
    assert float(patched["Amount"]) == 120.0

    assert client.delete(f"/data/Invoice/{rid}", headers=h).status_code == 204
    assert client.get(f"/data/Invoice/{rid}", headers=h).status_code == 404


def test_errors_use_salesforce_style_list(client):
    user = client.post("/users", json={"username": "admin@example.com"}).json()["id"]
    client.post("/metadata/objects", json={"api_name": "Invoice", "label": "Invoice"})
    r = client.post("/data/Invoice", json={"Amount": 1}, headers={"X-User-Id": user})
    assert r.status_code == 400
    body = r.json()
    assert isinstance(body, list) and {e["errorCode"] for e in body} == {"INVALID_FIELD", "REQUIRED_FIELD_MISSING"}


def test_unknown_object_is_404(client):
    assert client.get("/metadata/objects/Nope").status_code == 404
