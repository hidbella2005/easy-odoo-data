from io import BytesIO
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest


def _academic_workbook() -> bytes:
    output = BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        pd.DataFrame({"code": ["MGSI"]}).to_excel(
            writer, sheet_name="programmes", index=False
        )
        pd.DataFrame({"code": ["MOD101"], "program_codes": ["MGSI"]}).to_excel(
            writer, sheet_name="modules", index=False
        )
        pd.DataFrame(
            {"program_code": ["MGSI"], "module_code": ["MOD101"]}
        ).to_excel(writer, sheet_name="horaires", index=False)
    return output.getvalue()


def test_workbook_offers_ordered_import_mode():
    app_path = Path(__file__).resolve().parents[1] / "main.py"
    app = AppTest.from_file(str(app_path), default_timeout=20).run()
    app.file_uploader[0].upload("academic.xlsx", _academic_workbook()).run()
    next(button for button in app.button if button.label == "Extract data").click().run()

    assert not app.exception
    assert len(app.session_state["workbook_sheets"]) == 3
    assert "Programs → modules → schedules" in app.radio[0].options

    app.radio[0].set_value("Programs → modules → schedules").run()

    assert not app.exception
    assert "Connect to Odoo to configure the ordered import." in [
        item.value for item in app.info
    ]
