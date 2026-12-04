from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_connect_identifies_missing_required_fields():
    app_path = Path(__file__).resolve().parents[1] / "main.py"
    app = AppTest.from_file(str(app_path), default_timeout=15).run()

    next(button for button in app.button if button.label == "Connect").click().run()

    assert not app.exception
    assert app.error[0].value == (
        "Complete the required fields: Odoo URL, Database, Username, Password."
    )
