"""Physical tables. These never change when admins add objects or fields.

Record data for custom fields lives in mpe_record.data (JSONB). Indexes for
fields marked unique or indexed are created at runtime as partial expression
indexes on mpe_record (see MetadataService).
"""

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB

metadata = MetaData()

users = Table(
    "mpe_user",
    metadata,
    Column("id", String(18), primary_key=True),
    Column("username", String(80), nullable=False, unique=True),
    Column("is_active", Boolean, nullable=False, server_default=text("true")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

objects = Table(
    "mpe_object",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("api_name", String(40), nullable=False),
    Column("label", String(80), nullable=False),
    Column("plural_label", String(80), nullable=False),
    Column("key_prefix", String(3), nullable=False, unique=True),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("uq_object_api_name_ci", func.lower(objects.c.api_name), unique=True)

fields = Table(
    "mpe_field",
    metadata,
    Column("id", Integer, primary_key=True),
    Column("object_id", Integer, ForeignKey("mpe_object.id", ondelete="CASCADE"), nullable=False),
    Column("api_name", String(40), nullable=False),
    Column("label", String(80), nullable=False),
    Column("type", String(20), nullable=False),
    Column("required", Boolean, nullable=False, server_default=text("false")),
    Column("is_unique", Boolean, nullable=False, server_default=text("false")),
    Column("indexed", Boolean, nullable=False, server_default=text("false")),
    Column("options", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)
Index("uq_field_api_name_ci", fields.c.object_id, func.lower(fields.c.api_name), unique=True)

records = Table(
    "mpe_record",
    metadata,
    Column("id", String(18), primary_key=True),
    Column("object_id", Integer, ForeignKey("mpe_object.id", ondelete="CASCADE"), nullable=False),
    Column("name", String(255), nullable=False),
    Column("owner_id", String(18), ForeignKey("mpe_user.id"), nullable=False),
    Column("data", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("created_by", String(18), ForeignKey("mpe_user.id"), nullable=False),
    Column("last_modified_at", DateTime(timezone=True), nullable=False),
    Column("last_modified_by", String(18), ForeignKey("mpe_user.id"), nullable=False),
)
Index("ix_record_object", records.c.object_id)
Index("ix_record_owner", records.c.object_id, records.c.owner_id)
