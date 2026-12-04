# Easy Odoo Data

Open-source ETL foundation for importing Excel, CSV, and OCR-extracted documents into Odoo.

## Phase 1

- `app/odoo_client.py`: authenticated XML-RPC client, model metadata, many2one lookup, and batch create/write.
- `app/extractor.py`: CSV/XLS/XLSX and image/PDF extraction into pandas DataFrames.
- `main.py`: Streamlit wizard with Odoo connection, file upload, editable preview,
  data-quality metrics, conservative data cleaning, charts, column profiling, and live field mapping.

## Local setup

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
pytest
streamlit run main.py
```

OCR dependencies are loaded only when an image or PDF is extracted. Keep Odoo credentials in `.env`, never in source control.

After extracting a file, connect to Odoo, load the target model's fields, and map the source columns. Confirm the import to create records in the selected model; existing records are not updated. Related records must already exist in Odoo and are matched using the selected lookup field. Separate multiple many-to-many values with semicolons. One-to-many fields should be imported separately to avoid changing existing related records. Odoo constraints (including unique codes and registration numbers) reject duplicates.

For academic imports, upload an Excel workbook with separate programs, modules, and schedules worksheets and choose **Programs → modules → schedules**. Map each worksheet's code columns and other fields. Programs are found or created by `code`; modules are found by `code`, created or updated, and their `program_ids` are replaced with the program codes listed in the workbook. Schedules are created only after the importer verifies each selected program is linked to its module. Re-importing the same workbook can create duplicate schedules.

The UI guides users through four visible steps:

1. Connect to Odoo.
2. Upload and extract a CSV, Excel file, image, or PDF.
3. Review data-quality metrics and profiles, then optionally remove fully empty rows
   and exact duplicates and trim surrounding whitespace from text cells. Missing
   cells in other rows are preserved.
4. Load a target Odoo model and map source columns to its fields.

