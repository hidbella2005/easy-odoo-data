"""Prepare mapped tabular data for creation in Odoo."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import pandas as pd

from app.odoo_client import OdooClient, OdooError


_RELATIONAL_TYPES = {"many2one", "many2many"}
_TEXT_TYPES = {"char", "html", "reference", "selection", "text"}
_XMLRPC_INT_MIN = -(2**31)
_XMLRPC_INT_MAX = 2**31 - 1
_SKIP = object()


def build_import_records(
    frame: pd.DataFrame,
    mapping: dict[str, str],
    field_metadata: dict[str, dict[str, Any]],
    relation_lookup_fields: dict[str, str],
    client: OdooClient,
    *,
    row_number_offset: int = 0,
) -> tuple[list[dict[str, Any]], int]:
    """Convert mapped rows into Odoo create values and count empty rows."""
    records: list[dict[str, Any]] = []
    skipped_rows = 0

    for row_number, (_, row) in enumerate(
        frame.iterrows(), start=row_number_offset + 2
    ):
        values: dict[str, Any] = {}
        for field_name, source_column in mapping.items():
            if field_name not in field_metadata:
                raise ValueError(f"Unknown Odoo field {field_name!r}.")
            if source_column not in frame.columns:
                raise ValueError(f"Unknown source column {source_column!r}.")

            metadata = field_metadata[field_name]
            if metadata.get("type") == "one2many":
                raise ValueError(
                    f"Odoo one-to-many field {field_name!r} must be imported "
                    "separately to avoid changing existing related records."
                )
            value = row[source_column]
            if _is_empty(value):
                continue

            field_type = metadata.get("type")
            if field_type in _RELATIONAL_TYPES:
                value = _resolve_relation(
                    client,
                    field_name,
                    metadata,
                    value,
                    relation_lookup_fields.get(field_name, "name"),
                    row_number,
                )
            else:
                value = _convert_scalar(value, field_type, field_name, row_number)
            if value is not _SKIP:
                values[field_name] = value

        if values:
            records.append(values)
        else:
            skipped_rows += 1

    return records, skipped_rows


def _is_empty(value: Any) -> bool:
    if isinstance(value, str):
        return not value.strip()
    return bool(pd.isna(value))


def _convert_scalar(value: Any, field_type: str, field_name: str, row_number: int) -> Any:
    if isinstance(value, pd.Timestamp):
        value = value.date().isoformat() if field_type == "date" else value.isoformat()
    elif isinstance(value, (datetime, date)):
        if field_type == "date" and isinstance(value, datetime):
            value = value.date().isoformat()
        else:
            value = value.isoformat()
    elif hasattr(value, "item"):
        value = value.item()

    if field_type in _TEXT_TYPES:
        if isinstance(value, float) and value.is_integer():
            return str(int(value))
        return str(value)

    if field_type == "integer":
        try:
            integer_value = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"Invalid value for Odoo field {field_name!r} on spreadsheet row "
                f"{row_number}: {value!r}."
            ) from exc
        if not _XMLRPC_INT_MIN <= integer_value <= _XMLRPC_INT_MAX:
            raise ValueError(
                f"Value {integer_value} for Odoo integer field {field_name!r} on "
                f"spreadsheet row {row_number} is outside XML-RPC's supported "
                f"range ({_XMLRPC_INT_MIN} to {_XMLRPC_INT_MAX}). Map large "
                "identifiers to an Odoo text field instead."
            )
        return integer_value

    try:
        if field_type in {"float", "monetary"}:
            return float(value)
        if field_type == "boolean":
            if isinstance(value, bool):
                return value
            if isinstance(value, (int, float)) and value in (0, 1):
                return bool(value)
            normalized = str(value).strip().lower()
            if normalized in {"true", "1", "yes", "y"}:
                return True
            if normalized in {"false", "0", "no", "n"}:
                return False
            raise ValueError("expected true/false or 1/0")
    except (TypeError, ValueError) as exc:
        raise ValueError(
            f"Invalid value for Odoo field {field_name!r} on spreadsheet row "
            f"{row_number}: {value!r}."
        ) from exc

    return value


def _resolve_relation(
    client: OdooClient,
    field_name: str,
    metadata: dict[str, Any],
    value: Any,
    lookup_field: str,
    row_number: int,
) -> Any:
    relation = metadata.get("relation")
    if not relation:
        raise ValueError(f"Odoo field {field_name!r} has no related model.")

    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and value.is_integer():
        value = int(value)

    values = value.split(";") if metadata["type"] == "many2many" else [value]
    ids: list[int] = []
    for item in values:
        item = item.strip() if isinstance(item, str) else item
        if item == "":
            continue
        if lookup_field == "id" and isinstance(item, str):
            try:
                item = int(item)
            except ValueError as exc:
                raise ValueError(
                    f"Invalid related record id for Odoo field {field_name!r} "
                    f"on spreadsheet row {row_number}: {item!r}."
                ) from exc
        try:
            ids.append(client.resolve_many2one(relation, item, lookup_field=lookup_field))
        except (OdooError, ValueError) as exc:
            raise OdooError(
                f"Could not resolve Odoo field {field_name!r} on spreadsheet "
                f"row {row_number}: {exc}"
            ) from exc

    if metadata["type"] == "many2one":
        if len(ids) != 1:
            raise ValueError(
                f"Odoo field {field_name!r} needs exactly one related value "
                f"on spreadsheet row {row_number}."
            )
        return ids[0]
    return [(6, 0, ids)]
