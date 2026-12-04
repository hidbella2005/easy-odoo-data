import pandas as pd

from app.cleaner import clean_dataframe


def test_clean_dataframe_trims_text_removes_empty_and_duplicate_rows():
    frame = pd.DataFrame(
        {
            "name": [" Ada ", "Ada", "  ", None, "Bea"],
            "email": ["one@example.com ", "one@example.com", "other@example.com", None, None],
        }
    )

    cleaned, report = clean_dataframe(frame)

    assert cleaned.loc[0].to_dict() == {"name": "Ada", "email": "one@example.com"}
    assert pd.isna(cleaned.loc[1, "name"])
    assert cleaned.loc[1, "email"] == "other@example.com"
    assert cleaned.loc[2, "name"] == "Bea"
    assert pd.isna(cleaned.loc[2, "email"])
    assert report.empty_rows_removed == 1
    assert report.duplicate_rows_removed == 1
    assert report.text_cells_trimmed == 3


def test_clean_dataframe_is_idempotent():
    frame = pd.DataFrame({"name": ["Ada", "Bea"], "email": [None, "bea@example.com"]})

    cleaned, report = clean_dataframe(frame)
    cleaned_again, second_report = clean_dataframe(cleaned)

    pd.testing.assert_frame_equal(cleaned_again, cleaned)
    assert second_report.empty_rows_removed == 0
    assert second_report.duplicate_rows_removed == 0
    assert second_report.text_cells_trimmed == 0
    assert report.empty_rows_removed == 0
