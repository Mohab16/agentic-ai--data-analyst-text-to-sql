"""The governed metrics catalog: loading, validation, and the planner digest."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from core.config import Settings
from core.metrics import (
    Metric,
    MetricsCatalog,
    MetricsError,
    load_catalog,
    render_digest,
    render_report,
    validate_against_schema,
)
from db.factory import build_database

CATALOG = Path(__file__).resolve().parents[1] / "metrics" / "catalog.json"


@pytest.fixture
def schema(settings: Settings):
    return build_database(settings).schema()


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------


def test_the_shipped_catalog_loads_and_validates(schema) -> None:
    catalog = load_catalog(CATALOG)
    ids = {metric.id for metric in catalog.metrics}
    assert {"gross_revenue", "net_revenue", "return_rate_units", "order_count"} <= ids
    assert validate_against_schema(catalog, schema) == ()


def test_the_catalog_lists_the_tables_its_metrics_read() -> None:
    names = load_catalog(CATALOG).table_names()
    assert "orders" in names
    assert "order_items" in names
    assert len(names) == len(set(names))


def test_a_missing_catalog_is_an_empty_catalog(tmp_path) -> None:
    catalog = load_catalog(tmp_path / "missing.json")
    assert catalog.metrics == ()
    assert not catalog


def test_duplicate_ids_are_rejected(tmp_path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps(
            {
                "metrics": [
                    {"id": "revenue", "label": "a", "definition": "x"},
                    {"id": "revenue", "label": "b", "definition": "y"},
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(MetricsError) as caught:
        load_catalog(path)
    assert any("duplicated" in problem for problem in caught.value.problems)


def test_a_bad_column_reference_is_rejected(tmp_path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps(
            {
                "metrics": [
                    {
                        "id": "revenue",
                        "label": "Revenue",
                        "definition": "x",
                        "columns": ["line_total"],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(MetricsError) as caught:
        load_catalog(path)
    assert any("table.column" in problem for problem in caught.value.problems)


def test_every_problem_is_reported(tmp_path) -> None:
    path = tmp_path / "catalog.json"
    path.write_text(
        json.dumps({"metrics": [{"id": "Bad Id"}, {"id": "ok"}]}),
        encoding="utf-8",
    )
    with pytest.raises(MetricsError) as caught:
        load_catalog(path)
    assert len(caught.value.problems) >= 3


# ---------------------------------------------------------------------------
# Digest and report
# ---------------------------------------------------------------------------


def test_the_digest_lists_ids_definitions_and_aliases() -> None:
    text = render_digest(load_catalog(CATALOG))
    assert "GOVERNED METRICS" in text
    assert "gross_revenue" in text
    assert "SUM(order_items.line_total)" in text
    assert "aliases:" in text


def test_the_digest_is_bounded() -> None:
    catalog = MetricsCatalog(
        tuple(
            Metric(id=f"m{index}", label="x", definition="d" * 100)
            for index in range(50)
        )
    )
    text = render_digest(catalog, limit=200)
    assert len(text) <= 200
    assert text.endswith("...")


def test_the_report_prints_validation_problems() -> None:
    text = render_report(load_catalog(CATALOG), ("gross_revenue: unknown table 'x'",))
    assert "Schema validation:" in text
    assert "unknown table" in text


# ---------------------------------------------------------------------------
# Schema validation
# ---------------------------------------------------------------------------


def test_unknown_tables_and_columns_are_reported(schema) -> None:
    catalog = MetricsCatalog(
        (
            Metric(
                id="broken",
                label="Broken",
                definition="x",
                tables=("ghost",),
                columns=("orders.nope", "ghost.id"),
            ),
        )
    )
    problems = validate_against_schema(catalog, schema)
    assert any("unknown table 'ghost'" in problem for problem in problems)
    assert any("unknown column 'orders.nope'" in problem for problem in problems)


# ---------------------------------------------------------------------------
# Wiring
# ---------------------------------------------------------------------------


def test_the_planner_is_told_to_reuse_governed_metrics() -> None:
    from agents.planner import _PLANNER_SYSTEM

    assert "GOVERNED METRICS" in _PLANNER_SYSTEM


def test_the_wire_artifact_contains_the_catalog(settings: Settings) -> None:
    import wire

    artifact = wire.metrics_artifact(replace(settings, metrics_path=CATALOG))
    assert artifact.status == "ok"
    assert "gross_revenue" in artifact.text