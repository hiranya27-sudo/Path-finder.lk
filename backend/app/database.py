from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

import psycopg
from psycopg.rows import dict_row

from .config import Settings, load_settings


@lru_cache
def get_settings() -> Settings:
    return load_settings()


def get_connection() -> Iterator[psycopg.Connection]:
    settings = get_settings()
    connection = psycopg.connect(
        host=settings.postgres_host,
        port=settings.postgres_port,
        dbname=settings.postgres_db,
        user=settings.postgres_user,
        password=settings.postgres_password,
        connect_timeout=10,
        row_factory=dict_row,
    )
    try:
        yield connection
    finally:
        connection.close()
