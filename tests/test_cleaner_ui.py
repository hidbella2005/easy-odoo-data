from pathlib import Path

from streamlit.testing.v1 import AppTest


def test_cleaning_controls_are_visible_and_show_results():
    app_path = Path(__file__).resolve().parents[1] / "main.py"
    app = AppTest.from_file(str(app_path), default_timeout=15).run()

    app.file_uploader[0].upload(
        "contacts.csv",
        b"name,email\n Ada ,ada@example.com \nAda,ada@example.com\nBea,bea@example.com\n",
    ).run()
    next(button for button in app.button if button.label == "Extract data").click().run()

    assert not app.exception
    assert any(button.label == "Clean data" for button in app.button)

    next(button for button in app.button if button.label == "Clean data").click().run()

    assert not app.exception
    assert [metric.value for metric in app.metric] == ["2", "3", "0", "0", "1", "2"]
