import xmlrpc.client

import pandas as pd
import pytest

from app.importer import _convert_scalar, build_import_records


class FakeClient:
    def resolve_many2one(self, model, value, *, lookup_field="name"):
        if model == "ensiasd.program" and lookup_field == "code" and value == "CS":
            return 7
        if model == "ensiasd.teacher" and value == "Ada":
            return 12
        raise ValueError(f"No {model} record matches {value!r}")


def test_build_import_records_converts_values_and_resolves_relation():
    frame = pd.DataFrame(
        {
            "registration": ["S001", "  "],
            "program": ["CS", "CS"],
            "active": ["true", "false"],
        }
    )
    fields = {
        "registration_number": {"type": "char"},
        "program_id": {"type": "many2one", "relation": "ensiasd.program"},
        "active": {"type": "boolean"},
    }

    records, skipped = build_import_records(
        frame,
        {
            "registration_number": "registration",
            "program_id": "program",
            "active": "active",
        },
        fields,
        {"program_id": "code"},
        FakeClient(),
    )

    assert records == [
        {"registration_number": "S001", "program_id": 7, "active": True},
        {"program_id": 7, "active": False},
    ]
    assert skipped == 0


def test_build_import_records_resolves_multiple_related_values():
    frame = pd.DataFrame({"teachers": ["Ada;Ada"]})

    records, skipped = build_import_records(
        frame,
        {"teacher_ids": "teachers"},
        {"teacher_ids": {"type": "many2many", "relation": "ensiasd.teacher"}},
        {"teacher_ids": "name"},
        FakeClient(),
    )

    assert records == [{"teacher_ids": [(6, 0, [12, 12])]}]
    assert skipped == 0


def test_build_import_records_reports_invalid_scalar_values():
    with pytest.raises(ValueError, match="spreadsheet row 2"):
        build_import_records(
            pd.DataFrame({"score": ["not-a-number"]}),
            {"score": "score"},
            {"score": {"type": "float"}},
            {},
            FakeClient(),
        )


def test_large_numeric_identifier_is_serialized_as_text():
    identifier = 9_876_543_210

    converted = _convert_scalar(identifier, "char", "registration_number", 2)

    assert converted == str(identifier)
    xmlrpc.client.dumps(({"registration_number": converted},))


@pytest.mark.parametrize("value", [2**31, -(2**31) - 1])
def test_build_import_records_reports_integer_outside_xmlrpc_range(value):
    with pytest.raises(ValueError, match="spreadsheet row 2.*XML-RPC"):
        build_import_records(
            pd.DataFrame({"score": [value]}),
            {"score": "score"},
            {"score": {"type": "integer"}},
            {},
            FakeClient(),
        )
