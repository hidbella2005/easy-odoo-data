"""Import academic records in dependency order: programs, modules, schedules."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import pandas as pd

from app.importer import build_import_records
from app.odoo_client import OdooClient, OdooError

PROGRAM_MODEL = "ensiasd.program"
MODULE_MODEL = "ensiasd.module"
SCHEDULE_MODEL = "ensiasd.schedule"
CODE_FIELD = "code"
MODULE_PROGRAMS_FIELD = "program_ids"
SCHEDULE_PROGRAM_FIELD = "program_id"
SCHEDULE_MODULE_FIELD = "module_id"


@dataclass(frozen=True)
class AcademicImportResult:
    programs_created: int
    programs_reused: int
    modules_created: int
    modules_updated: int
    schedules_created: int


def import_academic_data(
    programs: pd.DataFrame,
    modules: pd.DataFrame,
    schedules: pd.DataFrame,
    mappings: dict[str, dict[str, str]],
    module_program_codes_column: str,
    schedule_program_code_column: str,
    schedule_module_code_column: str,
    field_metadata: dict[str, dict[str, dict[str, Any]]],
    relation_lookup_fields: dict[str, dict[str, str]],
    client: OdooClient,
) -> AcademicImportResult:
    """Create/reuse programs, upsert modules, then create validated schedules."""
    programs = _without_empty_rows(programs)
    modules = _without_empty_rows(modules)
    schedules = _without_empty_rows(schedules)
    for model, frame in (
        (PROGRAM_MODEL, programs),
        (MODULE_MODEL, modules),
        (SCHEDULE_MODEL, schedules),
    ):
        if frame.empty:
            raise ValueError(f"The {model} worksheet has no data rows.")
    _validate_schema(
        field_metadata,
        mappings,
        programs,
        modules,
        schedules,
        module_program_codes_column,
        schedule_program_code_column,
        schedule_module_code_column,
    )
    module_program_codes = _preflight_source_data(
        programs,
        modules,
        schedules,
        mappings,
        module_program_codes_column,
        schedule_program_code_column,
        schedule_module_code_column,
        client,
    )

    program_ids: dict[str, int] = {}
    programs_created = 0
    programs_reused = 0

    for position in range(len(programs)):
        row_number = _row_number(programs, position)
        program_record = _build_row(
            programs,
            position,
            mappings[PROGRAM_MODEL],
            field_metadata[PROGRAM_MODEL],
            relation_lookup_fields.get(PROGRAM_MODEL, {}),
            client,
        )
        code = _normalize_code(program_record[CODE_FIELD], PROGRAM_MODEL, row_number)
        existing = _find_unique_by_code(client, PROGRAM_MODEL, code, ["id"])
        if existing is None:
            program_id = client.create(PROGRAM_MODEL, program_record)
            programs_created += 1
        else:
            program_id = _record_id(existing, PROGRAM_MODEL, code)
            programs_reused += 1
        program_ids[code] = program_id

    module_ids: dict[str, tuple[int, set[int]]] = {}
    modules_created = 0
    modules_updated = 0
    module_mappings = mappings[MODULE_MODEL]

    for position in range(len(modules)):
        row_number = _row_number(modules, position)
        module_record = _build_row(
            modules,
            position,
            module_mappings,
            field_metadata[MODULE_MODEL],
            relation_lookup_fields.get(MODULE_MODEL, {}),
            client,
        )
        code = _normalize_code(module_record[CODE_FIELD], MODULE_MODEL, row_number)
        source_program_codes = module_program_codes[code]
        related_program_ids = [
            _resolve_program_id(
                client, program_code, program_ids, row_number
            )
            for program_code in source_program_codes
        ]
        module_record[MODULE_PROGRAMS_FIELD] = [(6, 0, related_program_ids)]

        existing = _find_unique_by_code(client, MODULE_MODEL, code, ["id"])
        if existing is None:
            module_id = client.create(MODULE_MODEL, module_record)
            modules_created += 1
        else:
            module_id = _record_id(existing, MODULE_MODEL, code)
            if not client.write_batch(MODULE_MODEL, [module_id], module_record):
                raise OdooError(f"Could not update module {code!r}.")
            modules_updated += 1
        module_ids[code] = (module_id, set(related_program_ids))

    schedule_records: list[dict[str, Any]] = []
    for position in range(len(schedules)):
        values = schedules.iloc[position]
        row_number = _row_number(schedules, position)
        program_code = _normalize_code(
            values[schedule_program_code_column],
            SCHEDULE_PROGRAM_FIELD,
            row_number,
        )
        module_code = _normalize_code(
            values[schedule_module_code_column],
            SCHEDULE_MODULE_FIELD,
            row_number,
        )
        program_id = _resolve_program_id(client, program_code, program_ids, row_number)
        module_id, related_program_ids = _resolve_module(
            module_code, module_ids, row_number
        )
        if program_id not in related_program_ids:
            raise ValueError(
                f"Schedule row {row_number}: program {program_code!r} is not linked "
                f"to module {module_code!r} through {MODULE_PROGRAMS_FIELD}."
            )

        record = _build_row(
            schedules,
            position,
            mappings[SCHEDULE_MODEL],
            field_metadata[SCHEDULE_MODEL],
            relation_lookup_fields.get(SCHEDULE_MODEL, {}),
            client,
            require_values=False,
        )
        record[SCHEDULE_PROGRAM_FIELD] = program_id
        record[SCHEDULE_MODULE_FIELD] = module_id
        schedule_records.append(record)

    schedule_ids = client.create_batch(SCHEDULE_MODEL, schedule_records)
    if len(schedule_ids) != len(schedule_records):
        raise OdooError(
            "Odoo returned a different number of created schedules than rows sent."
        )

    return AcademicImportResult(
        programs_created=programs_created,
        programs_reused=programs_reused,
        modules_created=modules_created,
        modules_updated=modules_updated,
        schedules_created=len(schedule_ids),
    )


def _validate_schema(
    metadata: dict[str, dict[str, dict[str, Any]]],
    mappings: dict[str, dict[str, str]],
    programs: pd.DataFrame,
    modules: pd.DataFrame,
    schedules: pd.DataFrame,
    module_program_codes_column: str,
    schedule_program_code_column: str,
    schedule_module_code_column: str,
) -> None:
    for model in (PROGRAM_MODEL, MODULE_MODEL, SCHEDULE_MODEL):
        if model not in metadata or model not in mappings:
            raise ValueError(f"Load Odoo fields and mappings for {model} first.")

    for model in (PROGRAM_MODEL, MODULE_MODEL):
        code_metadata = metadata[model].get(CODE_FIELD)
        if code_metadata is None or code_metadata.get("type") not in {
            "char",
            "integer",
        }:
            raise ValueError(f"Odoo model {model} must have a char or integer code field.")
        if CODE_FIELD not in mappings[model]:
            raise ValueError(f"Map the source code column to {model}.{CODE_FIELD}.")

    module_programs = metadata[MODULE_MODEL].get(MODULE_PROGRAMS_FIELD, {})
    if (
        module_programs.get("type") != "many2many"
        or module_programs.get("relation") != PROGRAM_MODEL
    ):
        raise ValueError(
            f"Odoo field {MODULE_MODEL}.{MODULE_PROGRAMS_FIELD} must be a "
            f"many-to-many relation to {PROGRAM_MODEL}."
        )

    for field_name, relation_model in (
        (SCHEDULE_PROGRAM_FIELD, PROGRAM_MODEL),
        (SCHEDULE_MODULE_FIELD, MODULE_MODEL),
    ):
        field = metadata[SCHEDULE_MODEL].get(field_name, {})
        if field.get("type") != "many2one" or field.get("relation") != relation_model:
            raise ValueError(
                f"Odoo field {SCHEDULE_MODEL}.{field_name} must be a many-to-one "
                f"relation to {relation_model}."
            )

    for model, frame in (
        (PROGRAM_MODEL, programs),
        (MODULE_MODEL, modules),
        (SCHEDULE_MODEL, schedules),
    ):
        for field_name, source_column in mappings[model].items():
            if field_name not in metadata[model]:
                raise ValueError(f"Unknown Odoo field {field_name!r} on {model}.")
            if source_column not in frame.columns:
                raise ValueError(f"Unknown source column {source_column!r} on {model}.")

    if MODULE_PROGRAMS_FIELD in mappings[MODULE_MODEL]:
        raise ValueError(
            f"Map module program codes with the dedicated source-column selector, "
            f"not {MODULE_MODEL}.{MODULE_PROGRAMS_FIELD}."
        )
    if any(
        field in mappings[SCHEDULE_MODEL]
        for field in (SCHEDULE_PROGRAM_FIELD, SCHEDULE_MODULE_FIELD)
    ):
        raise ValueError(
            "Map schedule program and module codes with their dedicated selectors."
        )

    for label, frame, column in (
        ("module program codes", modules, module_program_codes_column),
        ("schedule program codes", schedules, schedule_program_code_column),
        ("schedule module codes", schedules, schedule_module_code_column),
    ):
        if column not in frame.columns:
            raise ValueError(f"Select a valid source column for {label}.")


def _preflight_source_data(
    programs: pd.DataFrame,
    modules: pd.DataFrame,
    schedules: pd.DataFrame,
    mappings: dict[str, dict[str, str]],
    module_program_codes_column: str,
    schedule_program_code_column: str,
    schedule_module_code_column: str,
    client: OdooClient,
) -> dict[str, list[str]]:
    program_column = mappings[PROGRAM_MODEL][CODE_FIELD]
    module_column = mappings[MODULE_MODEL][CODE_FIELD]
    program_codes = _unique_source_codes(programs, program_column, PROGRAM_MODEL)
    _unique_source_codes(modules, module_column, MODULE_MODEL)

    module_program_codes: dict[str, list[str]] = {}
    for position in range(len(modules)):
        row = modules.iloc[position]
        row_number = _row_number(modules, position)
        module_code = _normalize_code(row[module_column], MODULE_MODEL, row_number)
        related_codes = _split_codes(
            row[module_program_codes_column],
            MODULE_PROGRAMS_FIELD,
            row_number,
        )
        unknown_codes = []
        for code in related_codes:
            if code in program_codes:
                continue
            if _find_unique_by_code(client, PROGRAM_MODEL, code, ["id"]) is None:
                unknown_codes.append(code)
            else:
                program_codes.add(code)
        if unknown_codes:
            raise ValueError(
                f"Module {module_code!r} on spreadsheet row {row_number} references "
                f"program codes missing from the {PROGRAM_MODEL} worksheet: "
                f"{', '.join(unknown_codes)}."
            )
        module_program_codes[module_code] = related_codes

    for position in range(len(schedules)):
        row = schedules.iloc[position]
        row_number = _row_number(schedules, position)
        program_code = _normalize_code(
            row[schedule_program_code_column],
            SCHEDULE_PROGRAM_FIELD,
            row_number,
        )
        module_code = _normalize_code(
            row[schedule_module_code_column],
            SCHEDULE_MODULE_FIELD,
            row_number,
        )
        if module_code not in module_program_codes:
            raise ValueError(
                f"Schedule row {row_number} references module {module_code!r}, "
                f"which is missing from the {MODULE_MODEL} worksheet."
            )
        if program_code not in module_program_codes[module_code]:
            raise ValueError(
                f"Schedule row {row_number}: program {program_code!r} is not "
                f"listed for module {module_code!r} in the {MODULE_PROGRAMS_FIELD} "
                f"column."
            )
        if program_code not in program_codes and _find_unique_by_code(
            client, PROGRAM_MODEL, program_code, ["id"]
        ) is None:
            raise ValueError(
                f"Schedule row {row_number} references program {program_code!r}, "
                f"which is missing from the {PROGRAM_MODEL} worksheet."
            )
        program_codes.add(program_code)

    return module_program_codes


def _unique_source_codes(
    frame: pd.DataFrame, column: str, model: str
) -> set[str]:
    codes: set[str] = set()
    for position in range(len(frame)):
        row = frame.iloc[position]
        row_number = _row_number(frame, position)
        code = _normalize_code(row[column], model, row_number)
        if code in codes:
            raise ValueError(
                f"Duplicate code {code!r} for {model} on spreadsheet row {row_number}."
            )
        codes.add(code)
    return codes


def _without_empty_rows(frame: pd.DataFrame) -> pd.DataFrame:
    data_columns = [column for column in frame.columns if column != "source_file"]
    if not data_columns:
        return frame.iloc[0:0]
    keep = frame[data_columns].apply(
        lambda row: any(not _is_empty(value) for value in row), axis=1
    )
    return frame.loc[keep]


def _build_row(
    frame: pd.DataFrame,
    position: int,
    mapping: dict[str, str],
    metadata: dict[str, dict[str, Any]],
    relation_lookup_fields: dict[str, str],
    client: OdooClient,
    *,
    require_values: bool = True,
) -> dict[str, Any]:
    if not mapping:
        return {}
    records, skipped = build_import_records(
        frame.iloc[[position]],
        mapping,
        metadata,
        relation_lookup_fields,
        client,
        row_number_offset=_row_number(frame, position) - 2,
    )
    if skipped and require_values:
        raise ValueError(
            f"Spreadsheet row {_row_number(frame, position)} has no values for "
            "its mapped Odoo fields."
        )
    return records[0] if records else {}


def _resolve_program_id(
    client: OdooClient,
    code: str,
    known_ids: dict[str, int],
    row_number: int,
) -> int:
    if code in known_ids:
        return known_ids[code]
    existing = _find_unique_by_code(client, PROGRAM_MODEL, code, ["id"])
    if existing is None:
        raise ValueError(
            f"Program code {code!r} on spreadsheet row {row_number} is not in the "
            "programs sheet and does not exist in Odoo."
        )
    program_id = _record_id(existing, PROGRAM_MODEL, code)
    known_ids[code] = program_id
    return program_id


def _resolve_module(
    code: str,
    known_modules: dict[str, tuple[int, set[int]]],
    row_number: int,
) -> tuple[int, set[int]]:
    if code not in known_modules:
        raise ValueError(
            f"Module code {code!r} on spreadsheet row {row_number} "
            f"is missing from the {MODULE_MODEL} worksheet."
        )
    return known_modules[code]


def _find_unique_by_code(
    client: OdooClient, model: str, code: str, fields: list[str]
) -> dict[str, Any] | None:
    records = _find_records_by_code(client, model, code, fields)
    if len(records) > 1:
        raise OdooError(
            f"Multiple {model} records match {CODE_FIELD}={code!r}; "
            "the code must identify one record."
        )
    return records[0] if records else None


def _find_records_by_code(
    client: OdooClient, model: str, code: str, fields: list[str]
) -> list[dict[str, Any]]:
    return client.search_read(
        model,
        [[CODE_FIELD, "=", code]],
        fields=fields,
        limit=2,
    )


def _record_id(record: dict[str, Any], model: str, code: str) -> int:
    record_id = record.get("id")
    if not isinstance(record_id, int):
        raise OdooError(f"Odoo returned an invalid ID for {model} code {code!r}.")
    return record_id


def _split_codes(value: Any, label: str, row_number: int) -> list[str]:
    if _is_empty(value):
        raise ValueError(f"Missing {label} on spreadsheet row {row_number}.")
    if hasattr(value, "item"):
        value = value.item()
    codes = [
        code.strip()
        for code in re.split(r"[;,]", str(value))
        if code.strip()
    ]
    if not codes:
        raise ValueError(f"Missing {label} on spreadsheet row {row_number}.")
    return list(dict.fromkeys(codes))


def _normalize_code(value: Any, label: str, row_number: int) -> str:
    if _is_empty(value):
        raise ValueError(f"Missing code for {label} on spreadsheet row {row_number}.")
    if hasattr(value, "item"):
        value = value.item()
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    code = str(value).strip()
    if not code:
        raise ValueError(f"Missing code for {label} on spreadsheet row {row_number}.")
    return code


def _is_empty(value: Any) -> bool:
    if isinstance(value, str):
        return not value.strip()
    return bool(pd.isna(value))


def _row_number(frame: pd.DataFrame, position: int) -> int:
    try:
        return int(frame.index[position]) + 2
    except (TypeError, ValueError):
        return position + 2
