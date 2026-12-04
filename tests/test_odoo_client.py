import xmlrpc.client
from unittest.mock import Mock

import pytest

from app.odoo_client import OdooClient, OdooConfig, OdooError


def test_xmlrpc_integer_overflow_is_reported_as_odoo_error():
    client = OdooClient(OdooConfig("http://localhost:8069", "db", "user", "password"))
    client.uid = 1
    client._object = Mock()
    client._object.execute_kw.side_effect = OverflowError("int exceeds XML-RPC limits")

    with pytest.raises(OdooError, match="XML-RPC supports integers"):
        client.create_batch("res.partner", [{"registration_number": 2**31}])


def test_odoo_fault_uses_readable_server_message():
    client = OdooClient(OdooConfig("http://localhost:8069", "db", "user", "password"))
    client.uid = 1
    client._object = Mock()
    client._object.execute_kw.side_effect = xmlrpc.client.Fault(
        2, "The module must belong to the selected program."
    )

    with pytest.raises(
        OdooError,
        match="Odoo ensiasd.schedule.create request failed: "
        "The module must belong to the selected program.",
    ):
        client.create_batch("ensiasd.schedule", [{"program_id": 1, "module_id": 2}])
