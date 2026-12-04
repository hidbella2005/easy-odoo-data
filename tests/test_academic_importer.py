import pandas as pd
import pytest

from app.academic_importer import (
    MODULE_MODEL,
    PROGRAM_MODEL,
    SCHEDULE_MODEL,
    import_academic_data,
)


class FakeClient:
    def __init__(self):
        self.programs = {"MGSI": {"id": 11, "code": "MGSI"}}
        self.modules = {
            "MOD101": {"id": 21, "code": "MOD101", "program_ids": [11]}
        }
        self.events = []

    def search_read(self, model, domain, *, fields, limit=100):
        code = domain[0][2]
        records = self.programs if model == PROGRAM_MODEL else self.modules
        record = records.get(code)
        if record is None:
            return []
        return [{field: record.get(field) for field in fields}]

    def create(self, model, values):
        self.events.append(("create", model, values.copy()))
        if model == PROGRAM_MODEL:
            record_id = 12
            self.programs[values["code"]] = {
                "id": record_id,
                **values,
            }
            return record_id
        record_id = 22
        self.modules[values["code"]] = {
            "id": record_id,
            "program_ids": values["program_ids"][0][2],
            **values,
        }
        return record_id

    def write_batch(self, model, record_ids, values):
        self.events.append(("write", model, values.copy()))
        for code, record in self.modules.items():
            if record["id"] in record_ids:
                record.update(values)
                record["program_ids"] = values["program_ids"][0][2]
        return True

    def create_batch(self, model, values):
        self.events.append(("create_batch", model, values))
        return list(range(100, 100 + len(values)))


def _metadata():
    return {
        PROGRAM_MODEL: {"code": {"type": "char"}},
        MODULE_MODEL: {
            "code": {"type": "char"},
            "program_ids": {"type": "many2many", "relation": PROGRAM_MODEL},
        },
        SCHEDULE_MODEL: {
            "program_id": {"type": "many2one", "relation": PROGRAM_MODEL},
            "module_id": {"type": "many2one", "relation": MODULE_MODEL},
        },
    }


def _import(client, schedule_program="IL"):
    return import_academic_data(
        pd.DataFrame({"filiere": ["MGSI", "IL"]}),
        pd.DataFrame({"module": ["MOD101"], "filieres": ["MGSI,IL"]}),
        pd.DataFrame({"filiere": [schedule_program], "module": ["MOD101"]}),
        {
            PROGRAM_MODEL: {"code": "filiere"},
            MODULE_MODEL: {"code": "module"},
            SCHEDULE_MODEL: {},
        },
        "filieres",
        "filiere",
        "module",
        _metadata(),
        {},
        client,
    )


def test_import_academic_data_orders_upserts_and_validates_schedule_links():
    client = FakeClient()

    result = _import(client)

    assert result.programs_created == 1
    assert result.programs_reused == 1
    assert result.modules_created == 0
    assert result.modules_updated == 1
    assert result.schedules_created == 1
    assert client.modules["MOD101"]["program_ids"] == [11, 12]
    assert [event[0] for event in client.events] == ["create", "write", "create_batch"]
    schedule = client.events[-1][2][0]
    assert schedule == {"program_id": 12, "module_id": 21}


def test_invalid_schedule_relationship_fails_before_odoo_writes():
    client = FakeClient()

    with pytest.raises(ValueError, match="not listed for module 'MOD101'"):
        _import(client, schedule_program="CS")

    assert client.events == []
