from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from app.odoo_client import OdooError


class FailingCreateClient:
    def create_batch(self, model, records):
        raise OdooError(
            f"Odoo {model}.create request failed: "
            "The module must belong to the selected program."
        )


def test_import_error_is_displayed_without_crashing_app():
    app_path = Path(__file__).resolve().parents[1] / "main.py"
    app = AppTest.from_file(str(app_path), default_timeout=15)
    app.session_state["data"] = pd.DataFrame({"Schedule name": ["Monday"]})
    app.session_state["connected"] = True
    app.session_state["odoo_client"] = FailingCreateClient()
    app.session_state["odoo_fields"] = {
        "name": {"string": "Name", "type": "char"}
    }
    app.session_state["odoo_fields_model"] = "ensiasd.schedule"
    app.session_state["target_model"] = "ensiasd.schedule"
    app.run()
    app.selectbox(key="mapping_name").select("Schedule name").run()
    app.checkbox(key="confirm_import_ensiasd.schedule").check().run()
    next(
        button for button in app.button if button.label == "Import 1 rows into Odoo"
    ).click().run()

    assert not app.exception
    assert app.error[0].value == (
        "Import failed: Odoo ensiasd.schedule.create request failed: "
        "The module must belong to the selected program."
    )
