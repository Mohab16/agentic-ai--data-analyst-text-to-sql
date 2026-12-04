"""The PostgreSQL adapter, exercised against a real database when one is available.

This test needs a running PostgreSQL with a `test` database and a `test_user`
role. It is skipped automatically when the connection cannot be made, so the
CI matrix stays green without a database.

When it does run, it seeds a small table, introspects it through the adapter,
runs a guarded SELECT, and checks that the read-only transaction prevents writes.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import date
from typing import Any

import pytest

from core.config import Settings
from core.types import BackendUnavailable
from db.base import ColumnInfo, Database, TableInfo
from db.factory import build_database


_PG_URL = os.environ.get("AI_ANALYST_TEST_PG_URL", "postgresql+psycopg://test_user:test_pass@127.0.0.1:5432/test")


def _connect() -> Any:
    import psycopg

    return psycopg.connect(_PG_URL)


def _seed(conn: Any) -> None:
    conn.execute("DROP TABLE IF EXISTS pg_test_orders CASCADE")
    conn.execute(
        "CREATE TABLE pg_test_orders (id SERIAL PRIMARY KEY, status TEXT, amount NUMERIC)"
    )
    conn.execute(
        "INSERT INTO pg_test_orders (status, amount) VALUES ('completed', 100.0), ('completed', 50.0), ('cancelled', 25.0)"
    )
    conn.commit()


def _teardown(conn: Any) -> None:
    conn.execute("DROP TABLE IF EXISTS pg_test_orders CASCADE")
    conn.commit()
    conn.close()


def _settings(env: dict[str, str]) -> Settings:
    return Settings.from_env(
        {
            **env,
            "DATABASE_BACKEND": "postgres",
            "DATABASE_URL": _PG_URL,
        }
    )


def test_postgres_adapter_satisfies_the_protocol(env: dict[str, str]) -> None:
    try:
        conn = _connect()
    except Exception as exc:  # pragma: no cover - depends on environment
        pytest.skip(f"no PostgreSQL available: {exc}")
    try:
        _seed(conn)
        settings = _settings(env)
        database: Database = build_database(settings)
        try:
            table = database.schema().table("pg_test_orders")
            assert table is not None
            assert table.row_count == 3
            assert any(col.name == "status" for col in table.columns)

            result = database.execute(
                "SELECT status, COUNT(*) AS n FROM pg_test_orders GROUP BY status ORDER BY status",
                max_rows=500,
                timeout_ms=5000,
                tables=("pg_test_orders",),
            )
            assert result is not None
            assert not isinstance(result, type(None).__class__)  # not an error
            # The error type is QueryError; success is QueryResult
            from db.base import QueryResult

            assert isinstance(result, QueryResult)
            assert len(result.rows) == 2
        finally:
            database.close()
    finally:
        _teardown(conn)


def test_postgres_adapter_is_read_only(env: dict[str, str]) -> None:
    try:
        conn = _connect()
    except Exception as exc:  # pragma: no cover - depends on environment
        pytest.skip(f"no PostgreSQL available: {exc}")
    try:
        _seed(conn)
        settings = _settings(env)
        database = build_database(settings)
        try:
            from db.base import QueryError

            result = database.execute(
                "INSERT INTO pg_test_orders (status, amount) VALUES ('x', 1)",
                max_rows=500,
                timeout_ms=5000,
                tables=("pg_test_orders",),
            )
            assert isinstance(result, QueryError)
            assert result.kind in ("forbidden", "invalid_query", "internal")
        finally:
            database.close()
    finally:
        _teardown(conn)


# ---------------------------------------------------------------------------
# Unit tests that need no live PostgreSQL server
# ---------------------------------------------------------------------------


class _FakeCursor:
    def __init__(self, row: Any = None, rows: list[tuple[Any, ...]] | None = None,
                 description: list[tuple[str]] | None = None) -> None:
        self._row = row
        self._rows = rows or []
        self.description = description

    def fetchone(self) -> Any:
        return self._row

    def fetchmany(self, size: int) -> list[tuple[Any, ...]]:
        return self._rows[:size]

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self._rows


class _FakeConnection:
    def __init__(self, results: list[Any]) -> None:
        self._results = list(results)
        self.read_only_calls: list[bool] = []
        self.savepoint_rollbacks = 0
        self.closed = False
        self.statements: list[str] = []

    def set_read_only(self, value: bool) -> None:
        self.read_only_calls.append(value)

    @contextmanager
    def transaction(self) -> Any:
        try:
            yield
        except Exception:
            self.savepoint_rollbacks += 1
            raise

    def execute(self, query: Any) -> Any:
        self.statements.append(str(query))
        result = self._results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    def rollback(self) -> None:
        pass

    def close(self) -> None:
        self.closed = True


def test_sqlalchemy_style_url_is_normalized() -> None:
    from db.postgres_source import _normalize_url

    assert _normalize_url("postgresql://u:p@h:1/db") == "postgresql://u:p@h:1/db"
    assert (
        _normalize_url("postgresql+psycopg://u:p@h:1/db")
        == "postgresql://u:p@h:1/db"
    )
    assert _normalize_url("postgres+psycopg://u:p@h:1/db") == "postgresql://u:p@h:1/db"
    assert (
        _normalize_url("postgresql+psycopg2://u:p@h:1/db")
        == "postgresql+psycopg2://u:p@h:1/db"
    )


def test_data_span_handles_datetimes_and_survives_a_failed_column() -> None:
    from datetime import date, datetime

    from db.postgres_source import _data_span

    table = TableInfo(
        name="orders",
        columns=(
            ColumnInfo(name="created_at", type="TIMESTAMP"),
            ColumnInfo(name="order_date", type="DATE"),
        ),
    )
    conn = _FakeConnection(
        [
            RuntimeError("permission denied"),  # first date column fails
            _FakeCursor(
                row=(
                    datetime(2024, 1, 1, 23, 30),
                    datetime(2024, 12, 31, 23, 59),
                )
            ),
        ]
    )
    span = _data_span(conn, [table])
    assert span == (date(2024, 1, 1), date(2024, 12, 31))
    assert conn.savepoint_rollbacks == 1


def test_build_calls_set_read_only_and_closes_on_introspection_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from db.base import SchemaSnapshot
    from db.postgres_source import PostgresDatabase

    snapshot = SchemaSnapshot(backend="postgres", as_of="2026-12-02", tables=())
    conn = _FakeConnection([])
    monkeypatch.setattr(
        "psycopg.connect", lambda url, autocommit=False: conn
    )
    monkeypatch.setattr(
        "db.postgres_source._introspect", lambda *args, **kwargs: snapshot
    )
    database = PostgresDatabase.build(
        url="postgresql+psycopg://u:p@h:1/db", reference_date=date(2026, 12, 2)
    )
    assert conn.read_only_calls == [True]
    database.close()
    assert conn.closed

    failing = _FakeConnection([])
    monkeypatch.setattr("psycopg.connect", lambda url, autocommit=False: failing)

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise RuntimeError("introspection failed")

    monkeypatch.setattr("db.postgres_source._introspect", explode)
    with pytest.raises(RuntimeError):
        PostgresDatabase.build(url="postgresql://u:p@h:1/db")
    assert failing.closed


def test_execute_rolls_back_the_savepoint_and_keeps_the_transaction_usable() -> None:
    from db.base import QueryError, QueryResult, SchemaSnapshot
    from db.postgres_source import PostgresDatabase

    conn = _FakeConnection(
        [
            _FakeCursor(),  # SET LOCAL statement_timeout
            RuntimeError("bad column"),  # the guarded statement fails
            _FakeCursor(),  # SET LOCAL for the next attempt
            _FakeCursor(rows=[(1,)], description=[("n",)]),
        ]
    )
    database = PostgresDatabase(
        conn, SchemaSnapshot(backend="postgres", as_of="2026-12-02", tables=())
    )

    failure = database.execute("SELECT broken", max_rows=10, timeout_ms=1000)
    assert isinstance(failure, QueryError)
    assert conn.savepoint_rollbacks == 1

    success = database.execute("SELECT 1 AS n", max_rows=10, timeout_ms=1000)
    assert isinstance(success, QueryResult)
    assert success.rows == ((1,),)