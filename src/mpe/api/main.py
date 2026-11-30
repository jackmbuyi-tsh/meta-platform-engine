"""HTTP API.

Authentication is a placeholder: the caller passes X-User-Id. Real auth,
profiles and permissions come with the sharing model.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import asdict
from typing import Any

from fastapi import Depends, FastAPI, Header, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import Connection

from mpe.db import get_engine
from mpe.errors import PlatformError
from mpe.metadata import MetadataService, ObjectDef
from mpe.records import RecordService
from mpe.users import create_user

app = FastAPI(title="meta-platform-engine", version="0.1.0")


@app.exception_handler(PlatformError)
async def platform_error_handler(_: Request, exc: PlatformError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content=[e.as_dict() for e in exc.errors])


def get_conn() -> Iterator[Connection]:
    with get_engine().begin() as conn:
        yield conn


def current_user(x_user_id: str = Header(...)) -> str:
    return x_user_id


class UserIn(BaseModel):
    username: str


class ObjectIn(BaseModel):
    api_name: str
    label: str
    plural_label: str | None = None


class FieldIn(BaseModel):
    api_name: str
    label: str
    type: str
    required: bool = False
    unique: bool = False
    indexed: bool = False
    options: dict[str, Any] = Field(default_factory=dict)


def _describe(obj: ObjectDef) -> dict[str, Any]:
    return {
        "api_name": obj.api_name,
        "label": obj.label,
        "plural_label": obj.plural_label,
        "key_prefix": obj.key_prefix,
        "fields": [
            {**asdict(f), "type": f.type.value} for f in obj.fields.values()
        ],
    }


@app.post("/users", status_code=201)
def post_user(body: UserIn, conn: Connection = Depends(get_conn)) -> dict[str, str]:
    return {"id": create_user(conn, body.username)}


@app.post("/metadata/objects", status_code=201)
def post_object(body: ObjectIn, conn: Connection = Depends(get_conn)) -> dict[str, Any]:
    return _describe(MetadataService(conn).create_object(body.api_name, body.label, body.plural_label))


@app.get("/metadata/objects")
def list_objects(conn: Connection = Depends(get_conn)) -> list[dict[str, Any]]:
    return [_describe(o) for o in MetadataService(conn).list_objects()]


@app.get("/metadata/objects/{object_name}")
def get_object(object_name: str, conn: Connection = Depends(get_conn)) -> dict[str, Any]:
    return _describe(MetadataService(conn).get_object(object_name))


@app.delete("/metadata/objects/{object_name}", status_code=204)
def delete_object(object_name: str, conn: Connection = Depends(get_conn)) -> Response:
    MetadataService(conn).delete_object(object_name)
    return Response(status_code=204)


@app.post("/metadata/objects/{object_name}/fields", status_code=201)
def post_field(object_name: str, body: FieldIn, conn: Connection = Depends(get_conn)) -> dict[str, Any]:
    f = MetadataService(conn).create_field(
        object_name, body.api_name, body.label, body.type,
        required=body.required, unique=body.unique, indexed=body.indexed, options=body.options,
    )
    return {**asdict(f), "type": f.type.value}


@app.delete("/metadata/objects/{object_name}/fields/{field_name}", status_code=204)
def delete_field(object_name: str, field_name: str, conn: Connection = Depends(get_conn)) -> Response:
    MetadataService(conn).delete_field(object_name, field_name)
    return Response(status_code=204)


@app.post("/data/{object_name}", status_code=201)
def create_record(
    object_name: str, body: dict[str, Any], conn: Connection = Depends(get_conn), user: str = Depends(current_user)
) -> dict[str, Any]:
    return RecordService(conn, user).create(object_name, body)


@app.get("/data/{object_name}/{record_id}")
def get_record(
    object_name: str, record_id: str, conn: Connection = Depends(get_conn), user: str = Depends(current_user)
) -> dict[str, Any]:
    return RecordService(conn, user).get(object_name, record_id)


@app.patch("/data/{object_name}/{record_id}")
def update_record(
    object_name: str, record_id: str, body: dict[str, Any],
    conn: Connection = Depends(get_conn), user: str = Depends(current_user),
) -> dict[str, Any]:
    return RecordService(conn, user).update(object_name, record_id, body)


@app.delete("/data/{object_name}/{record_id}", status_code=204)
def delete_record(
    object_name: str, record_id: str, conn: Connection = Depends(get_conn), user: str = Depends(current_user)
) -> Response:
    RecordService(conn, user).delete(object_name, record_id)
    return Response(status_code=204)
