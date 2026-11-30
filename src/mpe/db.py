from functools import lru_cache

from sqlalchemy import Engine, create_engine

from mpe.config import get_settings
from mpe.schema import metadata


def make_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True)


@lru_cache
def get_engine() -> Engine:
    return make_engine(get_settings().database_url)


def create_schema(engine: Engine) -> None:
    metadata.create_all(engine)
