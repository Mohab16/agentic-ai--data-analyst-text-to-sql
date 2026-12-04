"""Schema retrieval for large databases.

A full schema digest is cheap for a handful of tables and impossible for a
hundred: the prompt would spend its context budget before the model reads the
question. Retrieval keeps the schema to the tables a question can plausibly
touch, ranked by lexical overlap with the table and column names, seeded by the
governed metrics, and expanded along foreign keys so joins stay writable.

The tables left out are still named in the digest, so the investigator can bring
any of them back with `inspect_schema(table)`. Nothing is hidden, only collapsed.

The ranking is deterministic and dependency-free: token overlap, not an embedding
model. An analyst has to be able to reproduce why a table was selected, and a
reader can.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from db.base import SchemaSnapshot, TableInfo
from tools.schema import render_schema_digest

_TOKEN = re.compile(r"[a-z0-9]+")

# Question words and glue. Kept small on purpose: a word that is also a column
# name must still match it.
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "did",
        "do",
        "does",
        "for",
        "from",
        "give",
        "how",
        "in",
        "is",
        "it",
        "list",
        "many",
        "me",
        "much",
        "of",
        "on",
        "or",
        "our",
        "per",
        "show",
        "than",
        "that",
        "the",
        "their",
        "there",
        "these",
        "this",
        "those",
        "to",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "who",
        "why",
        "with",
        "you",
    }
)

# Governed-metric tables must always be resolvable, so they outrank everything.
_PINNED_BONUS = 1_000


@dataclass(frozen=True)
class SchemaSelection:
    """The subset of a schema a question needs, plus what was left out."""

    snapshot: SchemaSnapshot
    selected: tuple[str, ...]
    omitted: tuple[str, ...]

    @property
    def used(self) -> bool:
        """True when retrieval dropped at least one table."""
        return bool(self.omitted)


def select_tables(
    snapshot: SchemaSnapshot,
    question: str,
    *,
    limit: int,
    pinned: Iterable[str] = (),
    expand_foreign_keys: bool = True,
) -> SchemaSelection:
    """Choose up to ``limit`` tables for one question.

    ``limit <= 0`` or a schema no larger than the limit selects every table, so a
    small database behaves exactly as it did before retrieval existed.
    """
    names = snapshot.table_names
    if limit <= 0 or len(names) <= limit:
        return SchemaSelection(snapshot=snapshot, selected=names, omitted=())

    tables = {table.name: table for table in snapshot.tables}
    tokens = _tokens(question)
    scores = {name: _score(tables[name], tokens) for name in names}
    pinned_names = {name for name in pinned if name in tables}
    for name in pinned_names:
        scores[name] += _PINNED_BONUS

    ranked = _rank(names, scores)
    # A governed metric's tables are a hard inclusion: the plan cannot resolve a
    # metric whose tables retrieval dropped, even if that means exceeding `limit`.
    chosen: set[str] = set(pinned_names)
    target = max(limit, len(chosen))

    # Seed only with tables the question actually touches. Filling every slot
    # with zero-score tables first would crowd out the foreign-key neighbours a
    # selected table needs to be joinable.
    for name in ranked:
        if len(chosen) >= target:
            break
        if scores[name] > 0:
            chosen.add(name)

    neighbours: set[str] = set()
    if expand_foreign_keys:
        neighbours = _neighbours(snapshot, chosen)

    # Join neighbours first, then fill the remaining slots by rank.
    for name in ranked:
        if len(chosen) >= target:
            break
        if name in neighbours:
            chosen.add(name)
    for name in ranked:
        if len(chosen) >= target:
            break
        chosen.add(name)

    selected = tuple(_rank(chosen, scores))
    omitted = tuple(name for name in names if name not in chosen)
    detail = replace(snapshot, tables=tuple(tables[name] for name in selected))
    return SchemaSelection(snapshot=detail, selected=selected, omitted=omitted)


def render_retrieved_digest(
    snapshot: SchemaSnapshot,
    question: str,
    budget: int,
    *,
    pinned: Iterable[str] = (),
    limit: int = 12,
    expand_foreign_keys: bool = True,
) -> tuple[str, SchemaSelection]:
    """Return the bounded digest a question needs, and the selection behind it.

    Detailed table blocks are rendered first, then a footer names the tables held
    back, so the model knows they exist and how to reach them. The footer is part
    of the budget, not appended outside it.
    """
    selection = select_tables(
        snapshot,
        question,
        limit=limit,
        pinned=pinned,
        expand_foreign_keys=expand_foreign_keys,
    )
    total = len(snapshot.tables)
    if not selection.used:
        text, _truncated = render_schema_digest(
            selection.snapshot, budget, total_tables=total
        )
        return text, selection

    detail = replace(
        selection.snapshot,
        notes=selection.snapshot.notes
        + (f"schema retrieval: {len(selection.selected)} of {total} tables shown in detail",),
    )

    footer = _omitted_footer(selection.omitted)
    text, _truncated = render_schema_digest(
        detail, max(0, budget - len(footer) - 2), total_tables=total
    )
    if len(text) + 2 + len(footer) <= budget:
        return text + "\n\n" + footer, selection

    # The budget cannot hold every name; keep the count and a shorter sample.
    short = _omitted_footer(selection.omitted, sample=8)
    if len(text) + 2 + len(short) <= budget:
        return text + "\n\n" + short, selection
    return text, selection


def _omitted_footer(omitted: Sequence[str], *, sample: int | None = None) -> str:
    names = list(omitted)
    if sample is not None and len(names) > sample:
        shown = ", ".join(names[:sample])
        hidden = len(names) - sample
        return (
            f"[{len(names)} tables not shown; call inspect_schema(table) for any "
            f"table, e.g. {shown}, and {hidden} more]"
        )
    return (
        f"[{len(names)} tables not shown; call inspect_schema(table) for any table: "
        f"{', '.join(names)}]"
    )


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(
        word
        for word in _TOKEN.findall((text or "").lower())
        if len(word) > 1 and word not in _STOPWORDS
    )


def _score(table: TableInfo, question_tokens: Sequence[str]) -> int:
    """Lexical overlap between one table's names and the question."""
    if not question_tokens:
        return 0
    name_tokens = set(_TOKEN.findall(table.name.lower()))
    column_tokens: set[str] = set()
    for column in table.columns:
        column_tokens.update(_TOKEN.findall(column.name.lower()))
    flat_name = table.name.lower().replace("_", "")
    flat_columns = " ".join(
        column.name.lower().replace("_", "") for column in table.columns
    )

    score = 0
    for token in question_tokens:
        variants = {token}
        if len(token) > 3 and token.endswith("s"):
            variants.add(token[:-1])
        else:
            variants.add(token + "s")
        if variants & name_tokens:
            score += 4
        elif variants & column_tokens:
            score += 1
        if len(token) >= 4:
            if token in flat_name:
                score += 2
            elif token in flat_columns:
                score += 1
    return score


def _rank(names: Iterable[str], scores: dict[str, int]) -> list[str]:
    """Best score first, ties broken by name so the result is reproducible."""
    return sorted(names, key=lambda name: (-scores.get(name, 0), name))


def _neighbours(snapshot: SchemaSnapshot, chosen: set[str]) -> set[str]:
    """One foreign-key hop from the chosen tables, so they can be joined."""
    adjacency: dict[str, set[str]] = {table.name: set() for table in snapshot.tables}
    for table in snapshot.tables:
        for key in table.foreign_keys:
            other = key.references_table
            if other in adjacency:
                adjacency[table.name].add(other)
                adjacency[other].add(table.name)

    neighbours: set[str] = set()
    for name in chosen:
        neighbours |= adjacency.get(name, set())
    return neighbours - chosen