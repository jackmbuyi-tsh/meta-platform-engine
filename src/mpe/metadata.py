"""Runtime metadata: objects and fields, created by admins without code or migrations."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import Connection, delete, func, insert, select, text, update

from mpe.errors import ErrorDetail, MetadataError, NotFoundError
from mpe.field_types import UNIQUE_CAPABLE, FieldDef, FieldType, normalize_options
from mpe.ids import key_prefix_for
from mpe.schema import fields as fields_t
from mpe.schema import objects as objects_t
from mpe.schema import records as records_t

# Letters, digits and single underscores; must start with a letter, no trailing underscore.
API_NAME_RE = re.compile(r"^[A-Za-z](?:[A-Za-z0-9]|_(?!_))*(?<!_)$")
MAX_API_NAME = 40

STANDARD_FIELDS = ("Id", "Name", "OwnerId", "CreatedDate", "CreatedById", "LastModifiedDate", "LastModifiedById")
_RESERVED = {f.lower() for f in STANDARD_FIELDS}


@dataclass
class ObjectDef:
    id: int
    api_name: str
    label: str
    plural_label: str
    key_prefix: str
    fields: dict[str, FieldDef] = field(default_factory=dict)  # keyed by lower-case api name

    def field(self, name: str) -> FieldDef | None:
        return self.fields.get(name.lower())


def _check_api_name(name: str, kind: str) -> None:
    if not isinstance(name, str) or not API_NAME_RE.match(name) or len(name) > MAX_API_NAME:
        raise MetadataError.one(
            "INVALID_API_NAME",
            f"{kind} api name must start with a letter, use letters, digits and single underscores, "
            f"not end with an underscore, and be at most {MAX_API_NAME} characters",
        )


def _index_name(object_id: int, field_id: int, unique: bool) -> str:
    return f"mpe_rec_{object_id}_{field_id}_{'uq' if unique else 'ix'}"


class MetadataService:
    def __init__(self, conn: Connection) -> None:
        self.conn = conn

    # ------------------------------------------------------------ objects

    def create_object(self, api_name: str, label: str, plural_label: str | None = None) -> ObjectDef:
        _check_api_name(api_name, "object")
        if not label or len(label) > 80:
            raise MetadataError.one("INVALID_LABEL", "label is required (max 80 characters)")
        exists = self.conn.scalar(select(objects_t.c.id).where(func.lower(objects_t.c.api_name) == api_name.lower()))
        if exists is not None:
            raise MetadataError.one("DUPLICATE_DEVELOPER_NAME", f"an object named '{api_name}' already exists")

        # Serialize prefix allocation so two concurrent creates cannot take the same prefix.
        self.conn.execute(text("SELECT pg_advisory_xact_lock(hashtext('mpe_object_prefix'))"))
        count = self.conn.scalar(select(func.count()).select_from(objects_t)) or 0
        prefix = key_prefix_for(count)
        object_id = self.conn.scalar(
            insert(objects_t)
            .values(api_name=api_name, label=label, plural_label=plural_label or f"{label}s", key_prefix=prefix)
            .returning(objects_t.c.id)
        )
        return self.get_object_by_id(object_id)

    def _load(self, row: Any) -> ObjectDef:
        obj = ObjectDef(row.id, row.api_name, row.label, row.plural_label, row.key_prefix)
        for f in self.conn.execute(select(fields_t).where(fields_t.c.object_id == row.id).order_by(fields_t.c.id)):
            obj.fields[f.api_name.lower()] = FieldDef(
                id=f.id,
                api_name=f.api_name,
                label=f.label,
                type=FieldType(f.type),
                required=f.required,
                is_unique=f.is_unique,
                indexed=f.indexed,
                options=dict(f.options),
            )
        return obj

    def get_object(self, api_name: str) -> ObjectDef:
        row = self.conn.execute(select(objects_t).where(func.lower(objects_t.c.api_name) == api_name.lower())).first()
        if row is None:
            raise NotFoundError.one("INVALID_TYPE", f"object '{api_name}' does not exist")
        return self._load(row)

    def get_object_by_id(self, object_id: int) -> ObjectDef:
        row = self.conn.execute(select(objects_t).where(objects_t.c.id == object_id)).first()
        if row is None:
            raise NotFoundError.one("INVALID_TYPE", f"object id {object_id} does not exist")
        return self._load(row)

    def list_objects(self) -> list[ObjectDef]:
        rows = self.conn.execute(select(objects_t).order_by(objects_t.c.api_name)).all()
        return [self._load(r) for r in rows]

    def _lookups_to(self, obj: ObjectDef) -> list[tuple[int, str, str]]:
        """(object_id, object api name, field api name) of every lookup field pointing at `obj`."""
        rows = self.conn.execute(
            select(fields_t.c.object_id, objects_t.c.api_name, fields_t.c.api_name.label("field"))
            .join(objects_t, objects_t.c.id == fields_t.c.object_id)
            .where(
                fields_t.c.type == FieldType.LOOKUP.value,
                func.lower(fields_t.c.options["reference_to"].astext) == obj.api_name.lower(),
            )
        ).all()
        return [(r.object_id, r.api_name, r.field) for r in rows]

    def delete_object(self, api_name: str) -> None:
        obj = self.get_object(api_name)
        refs = [(o, f) for oid, o, f in self._lookups_to(obj) if oid != obj.id]
        if refs:
            names = ", ".join(f"{o}.{f}" for o, f in refs)
            raise MetadataError.one("DELETE_FAILED", f"'{obj.api_name}' is referenced by lookup field(s): {names}")
        for f in obj.fields.values():
            self._drop_index(obj, f)
        self.conn.execute(delete(objects_t).where(objects_t.c.id == obj.id))  # cascades to fields and records

    # ------------------------------------------------------------ fields

    def create_field(
        self,
        object_api_name: str,
        api_name: str,
        label: str,
        type: str,
        *,
        required: bool = False,
        unique: bool = False,
        indexed: bool = False,
        options: dict[str, Any] | None = None,
    ) -> FieldDef:
        obj = self.get_object(object_api_name)
        _check_api_name(api_name, "field")
        if api_name.lower() in _RESERVED:
            raise MetadataError.one("INVALID_API_NAME", f"'{api_name}' is a standard field name")
        if obj.field(api_name):
            raise MetadataError.one("DUPLICATE_DEVELOPER_NAME", f"field '{api_name}' already exists on {obj.api_name}")
        if not label or len(label) > 80:
            raise MetadataError.one("INVALID_LABEL", "label is required (max 80 characters)")
        try:
            ftype = FieldType(type)
        except ValueError:
            raise MetadataError.one("INVALID_FIELD_TYPE", f"unknown field type '{type}'") from None

        opts = normalize_options(ftype, options, api_name)
        errors: list[ErrorDetail] = []
        if ftype == FieldType.LOOKUP:
            target = self.conn.scalar(
                select(objects_t.c.api_name).where(func.lower(objects_t.c.api_name) == opts["reference_to"].lower())
            )
            if target is None:
                errors.append(ErrorDetail("INVALID_OPTION", f"reference_to object '{opts['reference_to']}' does not exist", (api_name,)))
            else:
                opts["reference_to"] = target  # canonical casing
        if unique and ftype not in UNIQUE_CAPABLE:
            errors.append(ErrorDetail("INVALID_OPTION", f"{ftype.value} fields cannot be unique", (api_name,)))
        if required and ftype == FieldType.CHECKBOX:
            errors.append(ErrorDetail("INVALID_OPTION", "checkbox fields are always true or false and cannot be required", (api_name,)))
        if required:
            has_records = self.conn.scalar(select(records_t.c.id).where(records_t.c.object_id == obj.id).limit(1))
            if has_records:
                errors.append(ErrorDetail("INVALID_OPTION", "cannot add a required field to an object that already has records", (api_name,)))
        if errors:
            raise MetadataError(errors)

        field_id = self.conn.scalar(
            insert(fields_t)
            .values(
                object_id=obj.id,
                api_name=api_name,
                label=label,
                type=ftype.value,
                required=required,
                is_unique=unique,
                indexed=indexed or unique or ftype == FieldType.LOOKUP,
                options=opts,
            )
            .returning(fields_t.c.id)
        )
        fdef = self.get_object_by_id(obj.id).fields[api_name.lower()]
        self._create_index(obj, fdef)
        return fdef

    def delete_field(self, object_api_name: str, field_api_name: str) -> None:
        obj = self.get_object(object_api_name)
        f = obj.field(field_api_name)
        if f is None:
            raise NotFoundError.one("INVALID_FIELD", f"no field '{field_api_name}' on {obj.api_name}")
        self._drop_index(obj, f)
        self.conn.execute(
            update(records_t).where(records_t.c.object_id == obj.id).values(data=records_t.c.data.op("-")(f.api_name))
        )
        self.conn.execute(delete(fields_t).where(fields_t.c.id == f.id))

    # ------------------------------------------------------------ physical indexes

    def _create_index(self, obj: ObjectDef, f: FieldDef) -> None:
        if not (f.indexed or f.is_unique):
            return
        # Safe to interpolate: api_name matched API_NAME_RE, ids are integers.
        unique = "UNIQUE " if f.is_unique else ""
        self.conn.execute(
            text(
                f"CREATE {unique}INDEX {_index_name(obj.id, f.id, f.is_unique)} "
                f"ON mpe_record ((data->>'{f.api_name}')) WHERE object_id = {int(obj.id)}"
            )
        )

    def _drop_index(self, obj: ObjectDef, f: FieldDef) -> None:
        if f.indexed or f.is_unique:
            self.conn.execute(text(f"DROP INDEX IF EXISTS {_index_name(obj.id, f.id, f.is_unique)}"))
