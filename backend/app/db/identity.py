from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Iterator

from psycopg import Connection as PsycopgConnection
from psycopg_pool import ConnectionPool
from sqlalchemy import text
from sqlalchemy.engine import Connection as SQLAlchemyConnection


_CHECKPOINT_USER_ID: ContextVar[int | None] = ContextVar(
    "pagetrail_checkpoint_user_id",
    default=None,
)


def _identity_value(user_id: int | None) -> str:
    if user_id is None:
        return ""
    if isinstance(user_id, bool) or not isinstance(user_id, int) or user_id < 1:
        raise ValueError("Database user identity must be a positive integer.")
    return str(user_id)


def set_connection_user_id(
    connection: SQLAlchemyConnection,
    user_id: int | None,
) -> None:
    if connection.dialect.name != "postgresql":
        return
    connection.execute(
        text("SELECT set_config('app.user_id', :user_id, true)"),
        {"user_id": _identity_value(user_id)},
    )


@contextmanager
def checkpoint_user_identity(user_id: int) -> Iterator[None]:
    _identity_value(user_id)
    token = _CHECKPOINT_USER_ID.set(user_id)
    try:
        yield
    finally:
        _CHECKPOINT_USER_ID.reset(token)


class IdentityConnectionPool(ConnectionPool):
    @contextmanager
    def connection(
        self,
        timeout: float | None = None,
    ) -> Iterator[PsycopgConnection[Any]]:
        with super().connection(timeout=timeout) as connection:
            with connection.transaction():
                user_id = _CHECKPOINT_USER_ID.get()
                identity = _identity_value(user_id)
                connection.execute(
                    "SELECT set_config('app.user_id', %s, true)",
                    (identity,),
                )
                yield connection
