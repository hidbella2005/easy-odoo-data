"""Streamlit wizard for exploring and preparing data for Odoo imports."""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from app.cleaner import CleaningReport, clean_dataframe
from app.extractor import ExtractionError, extract_file
from app.importer import build_import_records
from app.odoo_client import OdooClient, OdooConfig, OdooError


st.set_page_config(page_title="Easy Odoo Data", page_icon="↔", layout="wide")


def _init_state() -> None:
    defaults = {
        "connected": False,
        "odoo_client": None,
        "odoo_fields": {},
        "odoo_fields_model": None,
        "data": None,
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
            frame = extract_file(_save_upload(uploaded_file))
            st.session_state.data = frame
            st.session_state.data_revision += 1
            st.session_state.cleaning_report = None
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


def main() -> None:
    _init_state()
    _connection_panel()
    st.title("Easy Odoo Data")
    st.caption("Connect → upload → inspect → map. A clear path from raw files to Odoo.")
    _upload_panel()
    if isinstance(st.session_state.data, pd.DataFrame):
        frame = st.session_state.data
        _visualization_panel(frame)
        _mapping_panel(frame)
    if st.button("Reset current import"):
        st.session_state.data = None
        st.session_state.data_revision += 1
        st.session_state.cleaning_report = None
        st.session_state.source_name = None
        st.session_state.odoo_fields = {}
        st.rerun()


if __name__ == "__main__":
    main()
