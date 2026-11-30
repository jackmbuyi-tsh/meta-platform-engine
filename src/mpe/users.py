"""Minimal users. Roles, profiles and the role hierarchy come with the sharing model."""

from sqlalchemy import Connection, insert, select

from mpe.errors import NotFoundError, RecordError
from mpe.ids import USER_PREFIX, new_id
from mpe.schema import users


def create_user(conn: Connection, username: str) -> str:
    if not username or len(username) > 80:
        raise RecordError.one("INVALID_USERNAME", "username is required (max 80 characters)")
    if conn.scalar(select(users.c.id).where(users.c.username == username)):
        raise RecordError.one("DUPLICATE_USERNAME", f"username '{username}' is taken")
    user_id = new_id(USER_PREFIX)
    conn.execute(insert(users).values(id=user_id, username=username))
    return user_id


def require_active_user(conn: Connection, user_id: str) -> None:
    active = conn.scalar(select(users.c.is_active).where(users.c.id == user_id))
    if not active:
        raise NotFoundError.one("INVALID_USER", f"user '{user_id}' does not exist or is inactive")
