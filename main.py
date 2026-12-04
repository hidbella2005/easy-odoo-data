"""Streamlit wizard for exploring and preparing data for Odoo imports."""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from app.cleaner import CleaningReport, clean_dataframe
from app.academic_importer import (
    MODULE_MODEL,
    PROGRAM_MODEL,
    SCHEDULE_MODEL,
    import_academic_data,
)
from app.extractor import ExtractionError, extract_file, extract_workbook
from app.importer import build_import_records
from app.odoo_client import OdooClient, OdooConfig, OdooError


st.set_page_config(page_title="Easy Odoo Data", page_icon="↔", layout="wide")


def _init_state() -> None:
    defaults = {
        "connected": False,
        "odoo_client": None,
        "odoo_fields": {},
        "odoo_fields_model": None,
        "academic_fields": {},
        "data": None,
        "workbook_sheets": {},
        "workbook_source_name": None,
        "data_revision": 0,
        "cleaning_report": None,
        "source_name": None,
        "upload_key": None,
        "temp_path": None,
        "related_field_metadata": {},
    }
    for key, value in defaults.items():
        st.session_state.setdefault(key, value)


def _save_upload(uploaded_file) -> Path:
    """Persist an upload long enough for the shared extractor to process it."""
    digest = hashlib.sha256(uploaded_file.getvalue()).hexdigest()
    if st.session_state.upload_key != digest:
        if st.session_state.temp_path:
            Path(st.session_state.temp_path).unlink(missing_ok=True)
        suffix = Path(uploaded_file.name).suffix.lower()
        temporary = tempfile.NamedTemporaryFile(delete=False, suffix=suffix)
        temporary.write(uploaded_file.getvalue())
        temporary.close()
        st.session_state.temp_path = temporary.name
        st.session_state.upload_key = digest
    return Path(st.session_state.temp_path)


def _connection_panel() -> None:
    with st.sidebar:
        st.header("1. Connect to Odoo")
        url = st.text_input(
            "Odoo URL",
            placeholder="http://127.0.0.1:8069",
            help=(
                "Enter the server base URL, not a page route such as /web or /odoo. "
                "Keep a path only if your reverse proxy is configured with that prefix."
            ),
        )
        database = st.text_input("Database")
        username = st.text_input("Username")
        password = st.text_input("Password", type="password")
        if st.button("Connect", type="primary", use_container_width=True):
            missing_fields = [
                label
                for label, value in (
                    ("Odoo URL", url),
                    ("Database", database),
                    ("Username", username),
                    ("Password", password),
                )
                if not value.strip()
            ]
            if missing_fields:
                st.error(f"Complete the required fields: {', '.join(missing_fields)}.")
            else:
                try:
                    client = OdooClient(OdooConfig(url, database, username, password))
                    uid = client.authenticate()
                    st.session_state.odoo_client = client
                    st.session_state.connected = True
                    st.session_state.odoo_fields = {}
                    st.session_state.odoo_fields_model = None
                    st.session_state.academic_fields = {}
                    st.session_state.related_field_metadata = {}
                    st.success(f"Connected as user #{uid}.")
                except (OdooError, ValueError) as exc:
                    st.session_state.connected = False
                    st.error(str(exc))
        if st.session_state.connected:
            st.success("Odoo connection active")


def _upload_panel() -> None:
    st.header("2. Upload and preview")
    uploaded_file = st.file_uploader(
        "Choose a CSV, Excel file, image, or PDF",
        type=["csv", "xlsx", "xls", "jpg", "jpeg", "png", "bmp", "tif", "tiff", "pdf"],
    )
    if uploaded_file is None:
        st.info("Upload a source file to start the import wizard.")
        return

    st.session_state.source_name = uploaded_file.name
    if st.button("Extract data", type="primary", use_container_width=False):
        try:
            upload_path = _save_upload(uploaded_file)
            if upload_path.suffix.lower() in {".xls", ".xlsx"}:
                sheets = extract_workbook(upload_path)
                if not sheets:
                    raise ExtractionError("The Excel workbook contains no worksheets.")
                frame = next(iter(sheets.values()))
                st.session_state.workbook_sheets = sheets
                st.session_state.workbook_source_name = uploaded_file.name
            else:
                frame = extract_file(upload_path)
                st.session_state.workbook_sheets = {}
                st.session_state.workbook_source_name = None
            st.session_state.data = frame
            st.session_state.data_revision += 1
            st.session_state.cleaning_report = None
            if st.session_state.workbook_sheets:
                st.success(
                    f"Extracted {len(st.session_state.workbook_sheets):,} worksheets "
                    f"from {uploaded_file.name}."
                )
            else:
                st.success(f"Extracted {len(frame):,} rows and {len(frame.columns):,} columns.")
        except ExtractionError as exc:
            st.error(str(exc))

    frame = st.session_state.data
    if isinstance(frame, pd.DataFrame) and st.session_state.source_name == uploaded_file.name:
        st.subheader(f"Preview: {uploaded_file.name}")
        edited = st.data_editor(
            frame.head(100),
            use_container_width=True,
            hide_index=True,
            key=f"source_preview_{st.session_state.data_revision}",
        )
        if not edited.equals(frame.head(100)):
            updated = frame.copy()
            updated.loc[edited.index, edited.columns] = edited
            st.session_state.data = updated
            sheet_names = list(st.session_state.workbook_sheets)
            if sheet_names:
                st.session_state.workbook_sheets[sheet_names[0]] = updated
        st.download_button(
            "Download preview as CSV",
            data=frame.to_csv(index=False).encode("utf-8"),
            file_name=f"{Path(uploaded_file.name).stem}-preview.csv",
            mime="text/csv",
        )


def _clean_current_data() -> None:
    frame = st.session_state.data
    if not isinstance(frame, pd.DataFrame):
        raise TypeError("There is no extracted dataset to clean.")
    cleaned, report = clean_dataframe(frame)
    st.session_state.data = cleaned
    st.session_state.data_revision += 1
    st.session_state.cleaning_report = report
    sheet_names = list(st.session_state.workbook_sheets)
    if sheet_names:
        st.session_state.workbook_sheets[sheet_names[0]] = cleaned


def _visualization_panel(frame: pd.DataFrame) -> None:
    st.header("3. Data quality and visualisation")
    row_count, column_count = frame.shape
    missing_count = int(frame.isna().sum().sum())
    metric_columns = st.columns(3)
    metric_columns[0].metric("Rows", f"{row_count:,}")
    metric_columns[1].metric("Columns", f"{column_count:,}")
    metric_columns[2].metric("Missing values", f"{missing_count:,}")

    st.subheader("Data cleaning")
    st.caption(
        "Remove completely empty rows and exact duplicates, and trim surrounding "
        "whitespace in text cells. Missing cells in other rows are kept."
    )
    st.button(
        "Clean data",
        key="clean_data",
        on_click=_clean_current_data,
        type="secondary",
    )
    cleaning_report: CleaningReport | None = st.session_state.cleaning_report
    if cleaning_report is not None:
        st.caption("Last cleaning results")
        cleaning_columns = st.columns(3)
        cleaning_columns[0].metric(
            "Empty rows removed", f"{cleaning_report.empty_rows_removed:,}"
        )
        cleaning_columns[1].metric(
            "Duplicate rows removed", f"{cleaning_report.duplicate_rows_removed:,}"
        )
        cleaning_columns[2].metric(
            "Text cells trimmed", f"{cleaning_report.text_cells_trimmed:,}"
        )

    left, right = st.columns(2)
    with left:
        st.subheader("Missing values by column")
        missing = frame.isna().sum().sort_values(ascending=False)
        st.bar_chart(missing[missing > 0], height=260)
        if missing.sum() == 0:
            st.success("No missing values detected.")
    with right:
        st.subheader("Numeric distribution")
        numeric = frame.select_dtypes(include="number")
        if numeric.empty:
            st.info("No numeric columns available for a chart.")
        else:
            selected = st.selectbox("Numeric column", list(numeric.columns))
            st.line_chart(numeric[selected].reset_index(drop=True), height=260)

    st.subheader("Column profile")
    profile = pd.DataFrame(
        {
            "Column": frame.columns,
            "Type": [str(frame[column].dtype) for column in frame.columns],
            "Non-empty": [int(frame[column].notna().sum()) for column in frame.columns],
            "Unique": [int(frame[column].nunique(dropna=True)) for column in frame.columns],
        }
    )
    st.dataframe(profile, use_container_width=True, hide_index=True)


def _mapping_panel(frame: pd.DataFrame) -> None:
    st.header("4. Visual field mapping")
    model = st.text_input("Target Odoo model", value="res.partner", key="target_model")
    client: OdooClient = st.session_state.odoo_client
    if st.button("Load Odoo fields", disabled=not st.session_state.connected):
        st.session_state.odoo_fields = {}
        st.session_state.odoo_fields_model = None
        try:
            st.session_state.odoo_fields = client.fields_get(model)
            st.session_state.odoo_fields_model = model
            st.success(f"Loaded {len(st.session_state.odoo_fields)} fields from {model}.")
        except (OdooError, ValueError) as exc:
            st.error(str(exc))
    if not st.session_state.connected:
        st.caption("Connect to Odoo to load live target fields. You can still review source data.")
        return
    fields = st.session_state.odoo_fields
    if not fields or st.session_state.odoo_fields_model != model:
        st.info("Load the target model fields to create mappings.")
        return
    source_columns = ["(skip)"] + list(frame.columns)
    mapping: dict[str, str] = {}
    relation_lookup_fields: dict[str, str] = {}
    for field_name, metadata in fields.items():
        if metadata.get("type") == "one2many":
            st.caption(
                f"{metadata.get('string', field_name)}: import related records "
                "separately instead of changing existing records."
            )
            continue
        selected = st.selectbox(
            f"{metadata.get('string', field_name)} ({metadata.get('type', 'unknown')})",
            source_columns,
            key=f"mapping_{field_name}",
        )
        if selected != "(skip)":
            if metadata.get("type") in {"many2one", "many2many", "one2many"}:
                relation = metadata.get("relation")
                if not relation:
                    st.error(f"Odoo field {field_name!r} has no related model.")
                    continue
                related_fields = st.session_state.related_field_metadata.get(relation)
                if related_fields is None:
                    try:
                        related_fields = client.fields_get(
                            relation, attributes=("string", "type")
                        )
                        st.session_state.related_field_metadata[relation] = related_fields
                    except (OdooError, ValueError) as exc:
                        st.error(f"Could not load fields for related model {relation}: {exc}")
                        continue
                lookup_options = ["id"] + [
                    name
                    for name, related_metadata in related_fields.items()
                    if related_metadata.get("type") in {"char", "text", "integer"}
                ]
                default_lookup = "name" if "name" in lookup_options else lookup_options[0]
                lookup_field = st.selectbox(
                    f"Find {metadata.get('string', field_name)} by",
                    lookup_options,
                    index=lookup_options.index(default_lookup),
                    key=f"relation_lookup_{field_name}",
                )
                relation_lookup_fields[field_name] = lookup_field
            mapping[field_name] = selected

    if mapping:
        st.dataframe(
            pd.DataFrame(
                [
                    {"Odoo field": field_name, "Source column": source_column}
                    for field_name, source_column in mapping.items()
                ]
            ),
            use_container_width=True,
            hide_index=True,
        )
        st.caption(
            "Related records must already exist in Odoo. Separate multiple "
            "many-to-many or one-to-many values with semicolons."
        )
        confirmed = st.checkbox(
            f"I confirm creating records in {model}. Existing records will not be updated.",
            key=f"confirm_import_{model}",
        )
        if st.button(
            f"Import {len(frame):,} rows into Odoo",
            type="primary",
            disabled=not confirmed,
        ):
            try:
                records, skipped_rows = build_import_records(
                    frame, mapping, fields, relation_lookup_fields, client
                )
                if not records:
                    st.error("There are no non-empty mapped rows to import.")
                else:
                    created_ids = client.create_batch(model, records)
                    if len(created_ids) != len(records):
                        st.error(
                            "Odoo returned a different number of created records "
                            "than rows sent."
                        )
                    else:
                        st.success(f"Created {len(created_ids):,} records in {model}.")
                        if skipped_rows:
                            st.warning(
                                f"Skipped {skipped_rows:,} rows with no mapped values."
                            )
            except (OdooError, ValueError) as exc:
                st.error(f"Import failed: {exc}")


def _academic_import_panel(sheets: dict[str, pd.DataFrame]) -> None:
    st.header("4. Programs → modules → schedules")
    st.caption(
        "Programs are found or created by code, modules are created or updated "
        "by code, then schedules are created after checking the program-module link."
    )
    if not st.session_state.connected:
        st.info("Connect to Odoo to configure the ordered import.")
        return

    client: OdooClient = st.session_state.odoo_client
    models = (PROGRAM_MODEL, MODULE_MODEL, SCHEDULE_MODEL)
    if st.button("Load academic model fields", key="load_academic_fields"):
        try:
            st.session_state.academic_fields = {
                model: client.fields_get(model) for model in models
            }
            st.success("Loaded fields for programs, modules, and schedules.")
        except (OdooError, ValueError) as exc:
            st.session_state.academic_fields = {}
            st.error(f"Could not load academic model fields: {exc}")

    fields = st.session_state.academic_fields
    if not all(model in fields for model in models):
        st.info("Load the fields for the three Odoo models to configure this import.")
        return

    sheet_names = list(sheets)
    program_sheet_name = _select_sheet(
        "Programs worksheet",
        sheet_names,
        "academic_program_sheet",
        ("programmes", "programs", "program"),
    )
    module_sheet_name = _select_sheet(
        "Modules worksheet",
        sheet_names,
        "academic_module_sheet",
        ("modules", "module"),
    )
    schedule_sheet_name = _select_sheet(
        "Schedules worksheet",
        sheet_names,
        "academic_schedule_sheet",
        ("horaires", "schedules", "schedule", "timetables"),
    )
    if len({program_sheet_name, module_sheet_name, schedule_sheet_name}) != 3:
        st.error("Choose a different worksheet for programs, modules, and schedules.")
        return

    program_frame = sheets[program_sheet_name]
    module_frame = sheets[module_sheet_name]
    schedule_frame = sheets[schedule_sheet_name]
    if any(frame.empty for frame in (program_frame, module_frame, schedule_frame)):
        st.error("Each selected worksheet must contain at least one row.")
        return
    if any(
        not any(column != "source_file" for column in frame.columns)
        for frame in (program_frame, module_frame, schedule_frame)
    ):
        st.error("Each selected worksheet must contain named data columns.")
        return

    st.subheader("Programs")
    program_code_column = _select_source_column(
        "Program code column",
        program_frame,
        "academic_program_code_column",
        ("code", "program_code", "code_filiere"),
    )
    program_mapping, program_lookups = _academic_field_mapping(
        PROGRAM_MODEL,
        program_frame,
        fields[PROGRAM_MODEL],
        {"code"},
        client,
    )
    program_mapping["code"] = program_code_column

    st.subheader("Modules")
    module_code_column = _select_source_column(
        "Module code column",
        module_frame,
        "academic_module_code_column",
        ("code", "module_code"),
    )
    module_program_codes_column = _select_source_column(
        "Module program codes column",
        module_frame,
        "academic_module_programs_column",
        ("program_codes", "program_ids", "codes_filieres", "program_code"),
    )
    st.caption("Separate multiple program codes with commas or semicolons.")
    module_mapping, module_lookups = _academic_field_mapping(
        MODULE_MODEL,
        module_frame,
        fields[MODULE_MODEL],
        {"code", "program_ids"},
        client,
    )
    module_mapping["code"] = module_code_column

    st.subheader("Schedules")
    schedule_program_code_column = _select_source_column(
        "Schedule program code column",
        schedule_frame,
        "academic_schedule_program_column",
        ("program_code", "code_programme", "program", "code_filiere"),
    )
    schedule_module_code_column = _select_source_column(
        "Schedule module code column",
        schedule_frame,
        "academic_schedule_module_column",
        ("module_code", "code_module", "module"),
    )
    schedule_mapping, schedule_lookups = _academic_field_mapping(
        SCHEDULE_MODEL,
        schedule_frame,
        fields[SCHEDULE_MODEL],
        {"program_id", "module_id"},
        client,
    )

    st.warning(
        "Updating an existing module replaces its program associations with the "
        "codes in this workbook. Schedules are create-only; importing the same "
        "schedule rows again may create duplicates."
    )
    confirmed = st.checkbox(
        "I confirm creating programs, replacing module program associations, "
        "updating modules, and creating schedules.",
        key="confirm_academic_import",
    )
    if st.button(
        "Import programs, modules, and schedules",
        key="run_academic_import",
        type="primary",
        disabled=not confirmed,
    ):
        try:
            result = import_academic_data(
                program_frame,
                module_frame,
                schedule_frame,
                {
                    PROGRAM_MODEL: program_mapping,
                    MODULE_MODEL: module_mapping,
                    SCHEDULE_MODEL: schedule_mapping,
                },
                module_program_codes_column,
                schedule_program_code_column,
                schedule_module_code_column,
                fields,
                {
                    PROGRAM_MODEL: program_lookups,
                    MODULE_MODEL: module_lookups,
                    SCHEDULE_MODEL: schedule_lookups,
                },
                client,
            )
            st.success(
                "Import complete: "
                f"{result.programs_created:,} programs created, "
                f"{result.programs_reused:,} programs reused, "
                f"{result.modules_created:,} modules created, "
                f"{result.modules_updated:,} modules updated, "
                f"{result.schedules_created:,} schedules created."
            )
        except (OdooError, ValueError) as exc:
            st.error(f"Academic import failed: {exc}")


def _select_sheet(
    label: str, sheet_names: list[str], key: str, aliases: tuple[str, ...]
) -> str:
    normalized = {name.casefold(): name for name in sheet_names}
    default = next(
        (normalized[alias] for alias in aliases if alias in normalized),
        sheet_names[0],
    )
    return st.selectbox(label, sheet_names, index=sheet_names.index(default), key=key)


def _select_source_column(
    label: str,
    frame: pd.DataFrame,
    key: str,
    aliases: tuple[str, ...],
) -> str:
    columns = [str(column) for column in frame.columns if column != "source_file"]
    normalized = {column.casefold(): column for column in columns}
    default = next(
        (normalized[alias] for alias in aliases if alias in normalized),
        columns[0],
    )
    return st.selectbox(label, columns, index=columns.index(default), key=key)


def _academic_field_mapping(
    model: str,
    frame: pd.DataFrame,
    fields: dict[str, dict[str, object]],
    excluded_fields: set[str],
    client: OdooClient,
) -> tuple[dict[str, str], dict[str, str]]:
    source_columns = ["(skip)"] + [
        str(column) for column in frame.columns if column != "source_file"
    ]
    mapping: dict[str, str] = {}
    relation_lookup_fields: dict[str, str] = {}
    for field_name, metadata in fields.items():
        if field_name in excluded_fields or metadata.get("type") == "one2many":
            continue
        matching_column = (
            source_columns.index(field_name) if field_name in source_columns else 0
        )
        selected = st.selectbox(
            f"{metadata.get('string', field_name)} "
            f"({metadata.get('type', 'unknown')})",
            source_columns,
            index=matching_column,
            key=f"academic_mapping_{model}_{field_name}",
        )
        if selected == "(skip)":
            continue
        if metadata.get("type") in {"many2one", "many2many"}:
            relation = metadata.get("relation")
            if not isinstance(relation, str) or not relation:
                st.error(f"Odoo field {field_name!r} has no related model.")
                continue
            related_fields = st.session_state.related_field_metadata.get(relation)
            if related_fields is None:
                try:
                    related_fields = client.fields_get(
                        relation, attributes=("string", "type")
                    )
                    st.session_state.related_field_metadata[relation] = related_fields
                except (OdooError, ValueError) as exc:
                    st.error(f"Could not load fields for related model {relation}: {exc}")
                    continue
            lookup_options = ["id"] + [
                name
                for name, related_metadata in related_fields.items()
                if related_metadata.get("type") in {"char", "text", "integer"}
            ]
            default_lookup = "code" if "code" in lookup_options else (
                "name" if "name" in lookup_options else "id"
            )
            lookup_field = st.selectbox(
                f"Find {metadata.get('string', field_name)} by",
                lookup_options,
                index=lookup_options.index(default_lookup),
                key=f"academic_relation_lookup_{model}_{field_name}",
            )
            relation_lookup_fields[field_name] = lookup_field
        mapping[field_name] = selected
    return mapping, relation_lookup_fields


def main() -> None:
    _init_state()
    _connection_panel()
    st.title("Easy Odoo Data")
    st.caption("Connect → upload → inspect → map. A clear path from raw files to Odoo.")
    _upload_panel()
    if isinstance(st.session_state.data, pd.DataFrame):
        frame = st.session_state.data
        _visualization_panel(frame)
        workbook_sheets = st.session_state.workbook_sheets
        if (
            len(workbook_sheets) >= 3
            and st.session_state.workbook_source_name == st.session_state.source_name
        ):
            import_mode = st.radio(
                "Import mode",
                ["Single model", "Programs → modules → schedules"],
                key="import_mode",
                horizontal=True,
            )
            if import_mode == "Programs → modules → schedules":
                _academic_import_panel(workbook_sheets)
            else:
                _mapping_panel(frame)
        else:
            _mapping_panel(frame)
    if st.button("Reset current import"):
        st.session_state.data = None
        st.session_state.workbook_sheets = {}
        st.session_state.workbook_source_name = None
        st.session_state.academic_fields = {}
        st.session_state.data_revision += 1
        st.session_state.cleaning_report = None
        st.session_state.source_name = None
        st.session_state.odoo_fields = {}
        st.rerun()


if __name__ == "__main__":
    main()
