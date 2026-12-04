"""Schema retrieval: rank the tables a question needs, name the rest."""

from __future__ import annotations

from dataclasses import replace

from core.config import Settings
from db.base import ColumnInfo, ForeignKeyInfo, SchemaSnapshot, TableInfo
from tools.retrieval import render_retrieved_digest, select_tables


def table(
    name: str,
    columns: tuple[str, ...] = ("id",),
    *,
    foreign_keys: tuple[ForeignKeyInfo, ...] = (),
    rows: int = 10,
) -> TableInfo:
    return TableInfo(
        name=name,
        columns=tuple(
            ColumnInfo(name=column, type="INTEGER" if column == "id" else "TEXT")
            for column in columns
        ),
        primary_key=("id",),
        foreign_keys=foreign_keys,
        row_count=rows,
    )


def big_schema() -> SchemaSnapshot:
    tables = [
        table("customers", ("id", "name", "segment", "region")),
        table(
            "products",
            ("id", "name", "category", "cost"),
        ),
        table(
            "orders",
            ("id", "customer_id", "status", "order_date", "channel"),
            foreign_keys=(
                ForeignKeyInfo("customer_id", "customers", "id"),
            ),
            rows=500,
        ),
        table(
            "order_items",
            ("id", "order_id", "product_id", "quantity", "line_total"),
            foreign_keys=(
                ForeignKeyInfo("order_id", "orders", "id"),
                ForeignKeyInfo("product_id", "products", "id"),
            ),
            rows=2000,
        ),
        table(
            "payments",
            ("id", "order_id", "amount", "method"),
            foreign_keys=(ForeignKeyInfo("order_id", "orders", "id"),),
        ),
        table(
            "returns",
            ("id", "order_item_id", "quantity", "refund_amount"),
            foreign_keys=(ForeignKeyInfo("order_item_id", "order_items", "id"),),
        ),
        table(
            "inventory",
            ("id", "product_id", "warehouse", "stock"),
            foreign_keys=(ForeignKeyInfo("product_id", "products", "id"),),
        ),
        table("employees", ("id", "name", "role", "salary")),
    ]
    tables.extend(
        table(f"dim_{index:02d}", ("id", "label", "value")) for index in range(30)
    )
    return SchemaSnapshot(
        backend="postgres",
        as_of="2026-12-02",
        tables=tuple(tables),
        dialect="postgres",
        data_span=("2024-01-01", "2026-12-02"),
    )


# --------------------------------------------------------------------------
# Selection
# --------------------------------------------------------------------------


def test_a_small_schema_is_left_alone() -> None:
    snapshot = SchemaSnapshot(
        backend="mock",
        as_of="2026-12-02",
        tables=(table("orders"), table("customers")),
    )
    selection = select_tables(snapshot, "how many orders?", limit=12)
    assert selection.selected == ("orders", "customers")
    assert selection.omitted == ()
    assert selection.used is False


def test_a_zero_limit_disables_retrieval() -> None:
    selection = select_tables(big_schema(), "orders", limit=0)
    assert len(selection.selected) == len(big_schema().tables)
    assert selection.omitted == ()


def test_the_result_is_bounded_and_deterministic() -> None:
    first = select_tables(big_schema(), "revenue by product category", limit=8)
    second = select_tables(big_schema(), "revenue by product category", limit=8)
    assert first == second
    assert len(first.selected) <= 8
    assert len(first.selected) + len(first.omitted) == len(big_schema().tables)
    assert set(first.selected).isdisjoint(first.omitted)


def test_the_question_ranks_the_tables_it_names() -> None:
    selection = select_tables(
        big_schema(),
        "Which product category has the highest return rate?",
        limit=8,
    )
    assert "products" in selection.selected
    assert "returns" in selection.selected


def test_column_names_are_matched_too() -> None:
    selection = select_tables(
        big_schema(),
        "Which warehouse has the most stock?",
        limit=6,
    )
    assert "inventory" in selection.selected


def test_foreign_key_neighbours_are_added_for_joins() -> None:
    selection = select_tables(
        big_schema(),
        "line total by order status",
        limit=6,
    )
    assert "order_items" in selection.selected
    assert "orders" in selection.selected


def test_pinned_tables_are_always_selected() -> None:
    selection = select_tables(
        big_schema(),
        "how many employees are there?",
        limit=4,
        pinned=("payments",),
    )
    assert "payments" in selection.selected


def test_pinned_tables_are_kept_even_beyond_the_limit() -> None:
    selection = select_tables(
        big_schema(),
        "an unrelated question",
        limit=2,
        pinned=("orders", "order_items", "products"),
    )
    assert {"orders", "order_items", "products"} <= set(selection.selected)


def test_a_pinned_table_still_respects_the_other_ranks() -> None:
    selection = select_tables(
        big_schema(),
        "employee salary",
        limit=4,
        pinned=("returns",),
    )
    assert "employees" in selection.selected
    assert "returns" in selection.selected


def test_selected_tables_keep_the_selection_order() -> None:
    selection = select_tables(big_schema(), "orders", limit=5)
    assert selection.snapshot.table_names == selection.selected


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def test_the_digest_expands_selected_tables_and_names_the_rest() -> None:
    text, selection = render_retrieved_digest(
        big_schema(),
        "Which product category has the highest return rate?",
        20_000,
        limit=8,
    )
    assert selection.used is True
    assert "orders (" in text or "orders  (" in text
    assert "schema retrieval:" in text
    assert "not shown" in text
    assert "inspect_schema" in text
    # A table left out is still discoverable by name.
    omitted = [name for name in selection.omitted if name.startswith("dim_")]
    assert omitted
    assert omitted[0] in text


def test_the_digest_respects_the_budget() -> None:
    for budget in (6_000, 3_000, 1_500, 800, 400):
        text, _ = render_retrieved_digest(
            big_schema(), "orders revenue", budget, limit=12
        )
        assert len(text) <= budget


def test_a_small_schema_renders_without_a_retrieval_note() -> None:
    snapshot = SchemaSnapshot(
        backend="mock",
        as_of="2026-12-02",
        tables=(table("orders"), table("customers")),
    )
    text, selection = render_retrieved_digest(snapshot, "orders", 10_000, limit=12)
    assert selection.used is False
    assert "schema retrieval" not in text
    assert "not shown" not in text


# --------------------------------------------------------------------------
# Wiring
# --------------------------------------------------------------------------


class _LargeDatabase:
    backend = "postgres"
    dialect = "postgresql"

    def __init__(self, snapshot: SchemaSnapshot) -> None:
        self._snapshot = snapshot

    def schema(self) -> SchemaSnapshot:
        return self._snapshot


def test_wire_retrieves_for_a_large_schema(settings: Settings) -> None:
    import wire

    artifact = wire.schema_artifact(
        _LargeDatabase(big_schema()),
        replace(settings, schema_top_k=6),
        "product category return rate",
    )
    assert artifact.data is None
    assert "schema retrieval" in artifact.text
    assert "not shown" in artifact.text
    assert "dim_00" in artifact.text


def test_wire_shows_every_table_without_a_question(settings: Settings) -> None:
    import wire

    artifact = wire.schema_artifact(
        _LargeDatabase(big_schema()),
        replace(settings, schema_top_k=6, context_budget=200_000),
        "",
    )
    assert "schema retrieval" not in artifact.text
    assert "not shown" not in artifact.text
    for name in big_schema().table_names:
        assert name in artifact.text