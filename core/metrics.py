"""Governed metrics: canonical definitions that every run reuses.

A metrics catalog is a small JSON file of named metrics. Each entry states the
measure in words, its canonical SQL expression, the tables and columns it reads,
the filters it assumes, and the aliases a question may use. The planner receives
a compact digest and is told to copy a matching metric's definition instead of
inventing one, so "revenue" means the same thing on every run.

This is deliberately not a SQL compiler: the definition is guidance the
investigator implements, and the guard still vets every statement. The catalog is
validated structurally on load; ``--metrics`` validates it against a schema.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core.utils import is_slug

DEFAULT_CATALOG = Path("metrics/catalog.json")
_MAX_DIGEST_CHARS = 2_400


class MetricsError(Exception):
    """The catalog is malformed. `problems` lists every issue, not just the first."""

    def __init__(self, problems: list[str]) -> None:
        self.problems = list(problems)
        super().__init__("; ".join(self.problems))


@dataclass(frozen=True)
class Metric:
    """One governed definition. IDs are stable; versions track edits."""

    id: str
    label: str
    definition: str
    description: str = ""
    tables: tuple[str, ...] = ()
    columns: tuple[str, ...] = ()
    filters: tuple[str, ...] = ()
    synonyms: tuple[str, ...] = ()
    owner: str | None = None
    version: int = 1


@dataclass(frozen=True)
class MetricsCatalog:
    metrics: tuple[Metric, ...] = ()
    path: str = ""

    def __bool__(self) -> bool:
        return bool(self.metrics)

    def by_id(self, metric_id: str) -> Metric | None:
        for metric in self.metrics:
            if metric.id == metric_id:
                return metric
        return None

    def table_names(self) -> tuple[str, ...]:
        """Every table a governed metric reads, in first-appearance order.

        Schema retrieval pins these, so a metric definition can always be
        resolved against the digest the planner receives.
        """
        seen: list[str] = []
        for metric in self.metrics:
            for table in metric.tables:
                if table not in seen:
                    seen.append(table)
        return tuple(seen)


def load_catalog(path: Path | str = DEFAULT_CATALOG) -> MetricsCatalog:
    """Load and structurally validate a catalog. A missing file is an empty one."""
    target = Path(path)
    if not target.exists():
        return MetricsCatalog((), str(target))
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise MetricsError([f"could not read {target}: {exc}"]) from exc

    rows = raw.get("metrics") if isinstance(raw, dict) else raw
    if not isinstance(rows, list):
        raise MetricsError(["the catalog must be a list or {'metrics': [...]}"])

    problems: list[str] = []
    metrics: list[Metric] = []
    seen: set[str] = set()
    for index, row in enumerate(rows):
        where = f"metrics[{index}]"
        if not isinstance(row, dict):
            problems.append(f"{where} must be an object")
            continue
        metric_id = str(row.get("id") or "").strip()
        if not is_slug(metric_id):
            problems.append(f"{where}.id must match [a-z][a-z0-9_]*")
            continue
        if metric_id in seen:
            problems.append(f"{where}.id is duplicated: {metric_id!r}")
        seen.add(metric_id)

        label = str(row.get("label") or "").strip()
        definition = str(row.get("definition") or "").strip()
        if not label:
            problems.append(f"{where}.label is required")
        if not definition:
            problems.append(f"{where}.definition is required")
        columns = _strings(row.get("columns"))
        for column in columns:
            if "." not in column:
                problems.append(
                    f"{where}.columns entries must be 'table.column', got {column!r}"
                )

        try:
            version = int(row.get("version", 1))
        except (TypeError, ValueError):
            problems.append(f"{where}.version must be an integer")
            version = 1

        metrics.append(
            Metric(
                id=metric_id,
                label=label,
                definition=definition,
                description=str(row.get("description") or "").strip(),
                tables=_strings(row.get("tables")),
                columns=columns,
                filters=_strings(row.get("filters")),
                synonyms=_strings(row.get("synonyms")),
                owner=(str(row["owner"]).strip() if row.get("owner") else None),
                version=version,
            )
        )

    if problems:
        raise MetricsError(problems)
    return MetricsCatalog(tuple(metrics), str(target))


def render_digest(catalog: MetricsCatalog, limit: int = _MAX_DIGEST_CHARS) -> str:
    """The compact catalog the planner reads, bounded for the context budget."""
    if not catalog:
        return ""
    lines = ["GOVERNED METRICS (canonical; reuse the matching definition verbatim):"]
    for metric in catalog.metrics:
        lines.append(f"- {metric.id} ({metric.label}): {metric.definition}")
        if metric.filters:
            lines.append("  filters: " + "; ".join(metric.filters))
        if metric.synonyms:
            lines.append("  aliases: " + ", ".join(metric.synonyms))
    text = "\n".join(lines)
    if len(text) > limit:
        text = text[: limit - 3] + "..."
    return text


def validate_against_schema(
    catalog: MetricsCatalog, schema: Any
) -> tuple[str, ...]:
    """Every table and ``table.column`` a metric names must exist in the schema.

    ``schema`` is duck-typed (``.table(name)`` returning an object with
    ``.columns[].name``) so core does not depend on the database layer.
    """
    problems: list[str] = []
    for metric in catalog.metrics:
        for table_name in metric.tables:
            if schema.table(table_name) is None:
                problems.append(f"{metric.id}: unknown table {table_name!r}")
        for qualified in metric.columns:
            table_name, _, column_name = qualified.partition(".")
            table = schema.table(table_name)
            if table is None:
                problems.append(f"{metric.id}: unknown table {table_name!r} in {qualified!r}")
                continue
            names = {column.name.lower() for column in table.columns}
            if column_name.lower() not in names:
                problems.append(f"{metric.id}: unknown column {qualified!r}")
    return tuple(dict.fromkeys(problems))


def render_report(catalog: MetricsCatalog, problems: tuple[str, ...] = ()) -> str:
    """Human-readable catalog for the ``--metrics`` command."""
    if not catalog:
        return f"No governed metrics catalog at {catalog.path or DEFAULT_CATALOG}."
    lines = [f"Governed metrics: {len(catalog.metrics)} ({catalog.path})", ""]
    for metric in catalog.metrics:
        lines.append(f"{metric.id}  [{metric.label}]  v{metric.version}")
        lines.append(f"  {metric.definition}")
        if metric.tables:
            lines.append(f"  tables:  {', '.join(metric.tables)}")
        if metric.filters:
            lines.append(f"  filters: {'; '.join(metric.filters)}")
        if metric.synonyms:
            lines.append(f"  aliases: {', '.join(metric.synonyms)}")
        if metric.owner:
            lines.append(f"  owner:   {metric.owner}")
        lines.append("")
    if problems:
        lines.append("Schema validation:")
        lines.extend(f"  x {problem}" for problem in problems)
    else:
        lines.append("Schema validation: ok")
    return "\n".join(lines)


def _strings(value: Any) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(str(item).strip() for item in value if str(item).strip())