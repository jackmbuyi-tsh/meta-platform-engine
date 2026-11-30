"""Record create / read / update / delete for any runtime-defined object.

All record access goes through this one class. Today it checks types, required
fields, lookups and uniqueness. Sharing, formula fields, validation rules and
triggers will plug in here, so nothing can bypass them.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import Connection, delete, insert, select, update
from sqlalchemy.exc import IntegrityError

from mpe.errors import ErrorDetail, NotFoundError, RecordError
from mpe.field_types import FieldType, FieldValueError, coerce_value, present_value
from mpe.ids import is_valid_id, new_id
from mpe.metadata import MetadataService, ObjectDef
from mpe.schema import objects as objects_t
from mpe.schema import records as records_t
from mpe.schema import users as users_t
from mpe.users import require_active_user

READ_ONLY_STANDARD = {"id", "createddate", "createdbyid", "lastmodifieddate", "lastmodifiedbyid"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class RecordService:
    def __init__(self, conn: Connection, user_id: str) -> None:
        self.conn = conn
        self.user_id = user_id
        self.meta = MetadataService(conn)
        require_active_user(conn, user_id)

    # ------------------------------------------------------------ input handling

    def _prepare(self, obj: ObjectDef, values: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any], list[ErrorDetail]]:
        """Split input into standard columns and custom data, coercing every value. Collects all errors."""
        standard: dict[str, Any] = {}
        data: dict[str, Any] = {}
        errors: list[ErrorDetail] = []
        seen: set[str] = set()

        for key, value in values.items():
            lk = key.lower()
            if lk in seen:
                errors.append(ErrorDetail("DUPLICATE_FIELD", f"field '{key}' given more than once (names are case-insensitive)", (key,)))
                continue
            seen.add(lk)

            if lk in READ_ONLY_STANDARD:
                errors.append(ErrorDetail("INVALID_FIELD_FOR_INSERT_UPDATE", f"'{key}' is read-only", (key,)))
            elif lk == "name":
                if not isinstance(value, str) or not value.strip():
                    errors.append(ErrorDetail("REQUIRED_FIELD_MISSING", "Name is required", ("Name",)))
                elif len(value) > 255:
                    errors.append(ErrorDetail("STRING_TOO_LONG", "Name: max length is 255", ("Name",)))
                else:
                    standard["name"] = value
            elif lk == "ownerid":
                if not is_valid_id(value) or not self.conn.scalar(
                    select(users_t.c.is_active).where(users_t.c.id == value)
                ):
                    errors.append(ErrorDetail("INVALID_CROSS_REFERENCE_KEY", "OwnerId must be an active user", ("OwnerId",)))
                else:
                    standard["owner_id"] = value
            else:
                f = obj.field(key)
                if f is None:
                    errors.append(ErrorDetail("INVALID_FIELD", f"no field '{key}' on {obj.api_name}", (key,)))
                    continue
                try:
                    data[f.api_name] = coerce_value(f, value)
                except FieldValueError as exc:
                    errors.append(ErrorDetail(exc.code, f"{f.api_name}: {exc.message}", (f.api_name,)))
        return standard, data, errors

    def _check_required(self, obj: ObjectDef, name: str | None, data: dict[str, Any]) -> list[ErrorDetail]:
        errors = []
        if not name:
            errors.append(ErrorDetail("REQUIRED_FIELD_MISSING", "Name is required", ("Name",)))
        for f in obj.fields.values():
            if f.required and data.get(f.api_name) is None:
                errors.append(ErrorDetail("REQUIRED_FIELD_MISSING", f"{f.api_name} is required", (f.api_name,)))
        return errors

    def _check_lookups(self, obj: ObjectDef, changed: dict[str, Any]) -> list[ErrorDetail]:
        errors = []
        for api_name, value in changed.items():
            f = obj.field(api_name)
            if f is None or f.type != FieldType.LOOKUP or value is None:
                continue
            target = self.meta.get_object(f.options["reference_to"])
            found = self.conn.scalar(
                select(records_t.c.id).where(records_t.c.id == value, records_t.c.object_id == target.id)
            )
            if not found:
                errors.append(ErrorDetail(
                    "INVALID_CROSS_REFERENCE_KEY",
                    f"{f.api_name}: no {target.api_name} record with id '{value}'",
                    (f.api_name,),
                ))
        return errors

    def _write(self, stmt, obj: ObjectDef) -> None:
        """Run an insert/update inside a savepoint so a unique violation does not poison the transaction."""
        try:
            with self.conn.begin_nested():
                self.conn.execute(stmt)
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.orig, "diag", None), "constraint_name", "") or ""
            for f in obj.fields.values():
                if f.is_unique and constraint.startswith(f"mpe_rec_{obj.id}_{f.id}_"):
                    raise RecordError.one("DUPLICATE_VALUE", f"{f.api_name}: duplicate value found", f.api_name) from None
            raise

    # ------------------------------------------------------------ output

    def _present(self, obj: ObjectDef, row: Any) -> dict[str, Any]:
        out: dict[str, Any] = {
            "attributes": {"type": obj.api_name},
            "Id": row.id,
            "Name": row.name,
            "OwnerId": row.owner_id,
            "CreatedDate": row.created_at,
            "CreatedById": row.created_by,
            "LastModifiedDate": row.last_modified_at,
            "LastModifiedById": row.last_modified_by,
        }
        for f in obj.fields.values():
            out[f.api_name] = present_value(f, row.data.get(f.api_name))
        return out

    def _load_row(self, obj: ObjectDef, record_id: str) -> Any:
        if not is_valid_id(record_id) or record_id[:3] != obj.key_prefix:
            raise NotFoundError.one("NOT_FOUND", f"no {obj.api_name} record with id '{record_id}'")
        row = self.conn.execute(
            select(records_t).where(records_t.c.id == record_id, records_t.c.object_id == obj.id)
        ).first()
        if row is None:
            raise NotFoundError.one("NOT_FOUND", f"no {obj.api_name} record with id '{record_id}'")
        return row

    # ------------------------------------------------------------ public API

    def create(self, object_api_name: str, values: dict[str, Any]) -> dict[str, Any]:
        obj = self.meta.get_object(object_api_name)
        standard, data, errors = self._prepare(obj, values)
        for f in obj.fields.values():
            if f.type == FieldType.CHECKBOX:
                data.setdefault(f.api_name, False)
        errors += self._check_required(obj, standard.get("name"), data)
        errors += self._check_lookups(obj, data)
        if errors:
            raise RecordError(errors)

        now = _now()
        record_id = new_id(obj.key_prefix)
        self._write(
            insert(records_t).values(
                id=record_id,
                object_id=obj.id,
                name=standard["name"],
                owner_id=standard.get("owner_id", self.user_id),
                data={k: v for k, v in data.items() if v is not None},
                created_at=now,
                created_by=self.user_id,
                last_modified_at=now,
                last_modified_by=self.user_id,
            ),
            obj,
        )
        return self.get(obj.api_name, record_id)

    def get(self, object_api_name: str, record_id: str) -> dict[str, Any]:
        obj = self.meta.get_object(object_api_name)
        return self._present(obj, self._load_row(obj, record_id))

    def update(self, object_api_name: str, record_id: str, values: dict[str, Any]) -> dict[str, Any]:
        obj = self.meta.get_object(object_api_name)
        row = self._load_row(obj, record_id)
        standard, changes, errors = self._prepare(obj, values)

        merged = {**row.data, **changes}
        name = standard.get("name", row.name)
        errors += self._check_required(obj, name, merged)
        errors += self._check_lookups(obj, changes)
        if errors:
            raise RecordError(errors)

        self._write(
            update(records_t)
            .where(records_t.c.id == record_id)
            .values(
                name=name,
                owner_id=standard.get("owner_id", row.owner_id),
                data={k: v for k, v in merged.items() if v is not None},
                last_modified_at=_now(),
                last_modified_by=self.user_id,
            ),
            obj,
        )
        return self.get(obj.api_name, record_id)

    def delete(self, object_api_name: str, record_id: str) -> None:
        obj = self.meta.get_object(object_api_name)
        self._load_row(obj, record_id)
        # Restrict delete while other records still point at this one through a lookup.
        for ref_object_id, ref_object, ref_field in self.meta._lookups_to(obj):
            referenced = self.conn.scalar(
                select(records_t.c.id)
                .where(records_t.c.object_id == ref_object_id, records_t.c.data[ref_field].astext == record_id)
                .limit(1)
            )
            if referenced:
                raise RecordError.one(
                    "DELETE_FAILED",
                    f"record is referenced by {ref_object}.{ref_field} on record {referenced}",
                )
        self.conn.execute(delete(records_t).where(records_t.c.id == record_id))
