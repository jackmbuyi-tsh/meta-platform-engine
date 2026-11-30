"""Tests run against a real PostgreSQL (MPE_TEST_DATABASE_URL).

Each test runs inside one transaction that is rolled back at the end. PostgreSQL
DDL is transactional, so runtime-created indexes disappear with it too.
"""

import os

import pytest

from mpe.db import create_schema, make_engine
from mpe.schema import metadata
from mpe.users import create_user

TEST_URL = os.environ.get("MPE_TEST_DATABASE_URL")


@pytest.fixture(scope="session")
def engine():
    if not TEST_URL:
        pytest.skip("set MPE_TEST_DATABASE_URL to a disposable PostgreSQL database")
    eng = make_engine(TEST_URL)
    metadata.drop_all(eng)
    create_schema(eng)
    yield eng
    eng.dispose()


@pytest.fixture
def conn(engine):
    with engine.connect() as c:
        tx = c.begin()
        yield c
        tx.rollback()


@pytest.fixture
def user(conn):
    return create_user(conn, "admin@example.com")
