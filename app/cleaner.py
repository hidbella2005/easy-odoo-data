"""Conservative cleanup operations for extracted tabular data."""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass(frozen=True)
class CleaningReport:
    empty_rows_removed: int
    duplicate_rows_removed: int
    text_cells_trimmed: int


def clean_dataframe(frame: pd.DataFrame) -> tuple[pd.DataFrame, CleaningReport]:
    """Trim text, remove fully empty rows and exact duplicates."""
    cleaned = frame.copy()
    text_cells_trimmed = 0

    for column in cleaned.columns:
        values = cleaned[column]
        text_cells_trimmed += sum(
            isinstance(value, str) and value != value.strip() for value in values
        )

        def normalize(value):
            if isinstance(value, str):
                value = value.strip()
                return value if value else pd.NA
            return value

        cleaned[column] = values.map(normalize)

    empty_rows = cleaned.isna().all(axis=1)
    empty_rows_removed = int(empty_rows.sum())
    cleaned = cleaned.loc[~empty_rows]

    duplicate_rows_removed = int(cleaned.duplicated().sum())
    cleaned = cleaned.drop_duplicates().reset_index(drop=True)

    return cleaned, CleaningReport(
        empty_rows_removed=empty_rows_removed,
        duplicate_rows_removed=duplicate_rows_removed,
        text_cells_trimmed=int(text_cells_trimmed),
    )
