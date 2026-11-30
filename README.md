# meta-platform-engine

A metadata-driven application platform: a small version of the engine under
platforms like Salesforce. Admins create objects, fields and relationships at
runtime, with no code and no database migrations, and every read and write
goes through the same rules.

## Goals

- **Runtime metadata.** Objects, typed fields, lookups, unique and indexed fields, created through the API.
- **Formula language.** Own lexer, parser, type checker and evaluator, used for formula fields and validation rules.
- **Sharing model.** Org-wide defaults, role hierarchy and sharing rules, enforced on every access path.
- **Query language.** A SOQL-like language compiled to parameterized SQL, with sharing applied and no injection.
- **Triggers.** Before/after triggers in a fixed order of execution, with governor limits.

## Status

This is the starting scaffold.

| Area | State |
|---|---|
| Objects: create, describe, delete (blocked while referenced), 3-char key prefixes, 18-char ids | done |
| Fields: text, long_text, number, currency, percent, checkbox, date, datetime, email, url, picklist, lookup | done |
| Field options validated per type; reserved standard field names; case-insensitive api names | done |
| Unique / indexed fields as runtime partial indexes on `mpe_record` | done |
| Records: create, get, update, delete with type coercion, required fields, lookup checks, uniqueness | done |
| Errors reported all at once, Salesforce-style (`errorCode`, `message`, `fields`) | done |
| HTTP API (FastAPI) | done |
| Formula language and formula fields | planned |
| Validation rules | planned |
| Users, roles, role hierarchy, org-wide defaults, sharing rules | planned |
| Query language and compiler with sharing | planned |
| Triggers, order of execution, governor limits | planned |
| Property-based tests (query compiler vs. reference evaluator) | planned |

Authentication is a placeholder: the caller passes `X-User-Id`.

## Design

- Five fixed tables: `mpe_user`, `mpe_object`, `mpe_field`, `mpe_record`. Custom field values live in
  `mpe_record.data` (JSONB). Adding an object or field never runs a migration.
- Fields marked unique or indexed get a partial expression index
  (`(data->>'Field') WHERE object_id = N`) created at runtime. PostgreSQL DDL is
  transactional, so a failed metadata change leaves nothing behind.
- Numbers are stored as exact decimal strings and rounded half-up to the field scale.
- `RecordService` is the only way to touch records. Formulas, validation rules,
  sharing and triggers will plug in there so nothing can go around them.

## Layout

```
src/mpe/
  schema.py        physical tables
  metadata.py      MetadataService: objects, fields, runtime indexes
  field_types.py   field types, option validation, value coercion
  records.py       RecordService: create / get / update / delete
  users.py         minimal users
  ids.py           record ids and key prefixes
  errors.py        error model
  api/main.py      HTTP API
tests/
```

## Run

Requires PostgreSQL 14+.

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# tests (use a disposable database; tables are dropped and recreated)
MPE_TEST_DATABASE_URL="postgresql+psycopg://mpe:mpe@localhost:5432/mpe_test" pytest -q

# API
MPE_DATABASE_URL="postgresql+psycopg://mpe:mpe@localhost:5432/mpe" \
  python -c "from mpe.db import get_engine, create_schema; create_schema(get_engine())"
uvicorn mpe.api.main:app --reload
```

Example:

```bash
curl -X POST localhost:8000/users -H 'content-type: application/json' -d '{"username":"admin@example.com"}'
curl -X POST localhost:8000/metadata/objects -H 'content-type: application/json' \
  -d '{"api_name":"Invoice","label":"Invoice"}'
curl -X POST localhost:8000/metadata/objects/Invoice/fields -H 'content-type: application/json' \
  -d '{"api_name":"Amount","label":"Amount","type":"currency","required":true}'
curl -X POST localhost:8000/data/Invoice -H 'content-type: application/json' -H 'X-User-Id: <id>' \
  -d '{"Name":"INV-1","Amount":1250.5}'
```

## License

MIT, see [LICENSE](LICENSE).
