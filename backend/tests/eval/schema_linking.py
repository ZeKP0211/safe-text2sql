"""P1 schema-linking prototype (CHESS/RSL-SQL style, lexical/table-level).

Selects a small set of relevant tables for the *generation prompt* while leaving
SQLValidator/Authorizer on the full policy whitelist. This is intentionally a
lightweight, dependency-free selector: it demonstrates the token-saving mechanism and
can be replaced by an embedding/LLM selector later.

Full schema is used as a safe fallback when no table matches (e.g. Chinese questions
against English identifiers in the course e-commerce DB).
"""

from __future__ import annotations

import re
from math import log

from backend.contracts import SchemaMetadata, TableSchema

_TOKEN_RE = re.compile(r"[a-z0-9_]+")
_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "for", "with", "by",
    "is", "are", "was", "were", "be", "been", "from", "at", "as", "that", "this",
    "what", "which", "who", "whom", "whose", "when", "where", "why", "how",
    "all", "any", "each", "every", "list", "show", "find", "give", "get", "return",
    "please", "me", "we", "us", "it", "its", "their", "there",
    "select", "from", "where", "group", "order", "limit", "join",
}


def tokenize(text: str) -> set[str]:
    tokens: set[str] = set()
    for raw in _TOKEN_RE.findall((text or "").lower()):
        for part in raw.split("_"):
            if len(part) >= 2 and part not in _STOPWORDS:
                tokens.add(part)
        if raw not in _STOPWORDS and len(raw) >= 2:
            tokens.add(raw)
    return tokens


def _table_tokens(table: TableSchema) -> set[str]:
    tokens = tokenize(table.name)
    tokens |= tokenize(table.description)
    for column in table.columns:
        tokens |= tokenize(column.name)
        tokens |= tokenize(column.description)
    return tokens


def score_table(question_tokens: set[str], table: TableSchema) -> float:
    if not question_tokens:
        return 0.0
    overlap = question_tokens & _table_tokens(table)
    if not overlap:
        return 0.0
    # Document-frequency-like normalization prevents wide fact tables from dominating.
    name_tokens = tokenize(table.name)
    name_bonus = 2.0 if question_tokens & name_tokens else 0.0
    return len(overlap) / (1.0 + log(1.0 + len(table.columns))) + name_bonus


def select_schema(
    schema: SchemaMetadata,
    question: str,
    *,
    top_k: int = 5,
    include_fk_neighbors: bool = True,
) -> SchemaMetadata:
    """Return a narrowed SchemaMetadata (table-level) with FK-closure expansion."""
    if not schema.tables:
        return schema
    question_tokens = tokenize(question)
    scored = [(table, score_table(question_tokens, table)) for table in schema.tables]
    ranked = [item for item in scored if item[1] > 0]
    if not ranked:
        return schema  # safe fallback: no lexical evidence, keep full schema
    ranked.sort(key=lambda item: (-item[1], item[0].name))
    selected = [table for table, _score in ranked[: max(1, top_k)]]
    selected_names = {table.name.lower() for table in selected}

    if include_fk_neighbors:
        changed = True
        while changed:
            changed = False
            for table in schema.tables:
                table_name = table.name.lower()
                if table_name in selected_names:
                    for fk in table.foreign_keys:
                        ref = fk.ref_table.lower()
                        if ref not in selected_names:
                            neighbor = next((t for t in schema.tables if t.name.lower() == ref), None)
                            if neighbor is not None:
                                selected.append(neighbor)
                                selected_names.add(ref)
                                changed = True
                for other in schema.tables:
                    if other.name.lower() in selected_names:
                        continue
                    for fk in other.foreign_keys:
                        if fk.ref_table.lower() == table_name and table_name in selected_names:
                            if other.name.lower() not in selected_names:
                                selected.append(other)
                                selected_names.add(other.name.lower())
                                changed = True

    ordered = [table for table in schema.tables if table.name.lower() in selected_names]
    return SchemaMetadata(
        dialect=schema.dialect,
        tables=ordered,
        allowed_tables=[table.name for table in ordered],
        allowed_columns={table.name: [column.name for column in table.columns] for table in ordered},
    )


def prompt_token_estimate(schema: SchemaMetadata) -> int:
    """Approximate prompt tokens for the schema block (chars / 4)."""
    return max(1, len(schema.to_prompt_text()) // 4)


__all__ = [
    "prompt_token_estimate",
    "score_table",
    "select_schema",
    "tokenize",
]