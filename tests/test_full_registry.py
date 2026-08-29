# test_full_registry.py — F-FULL-OPS (W3 · F-TAGGER)
"""Pruebas de la lógica de integración con el registro Full (sin red ni GUI:
el contrato del API se representa con cuerpos de respuesta reales de dev)."""
import json

import pytest
from PyQt5.QtCore import QSettings

from full_registry import ALIVE_LABEL_STATES, INVENTORY_ID_RE, LabeledDispatcher, build_labeled_payload, contrast_text_color, parse_lookup_response

# Cuerpo REAL (forma) del lookup de dev — contrato §3.2 del PLAN-20260828.
LOOKUP_BODY = {
    "registry": {"_id": "66aa00000000000000000001", "name": "Embarque 68 (prueba W1)", "status": "open"},
    "inventory_id": "DGLC72884",
    "rows": [
        {
            "_id": "66aa00000000000000000002",
            "position": 12,
            "line_no": 1,
            "inventory_id": "DGLC72884",
            "qty_planned": 4,
            "state": "picked",
            "snapshot": {
                "title": "Producto de prueba",
                "variation_label": "Color: Rojo",
                "locations_formatted": ["A-01-03", "B-02-01"],
            },
            "picked": {"by": "u1", "by_name": "Ana", "at": "2026-08-28T10:00:00Z", "picking_box_number": 3},
            "boxes": [],
            "issues": [{"code": "otro", "text": "x", "resolved_at": None}, {"code": "otro", "resolved_at": "2026-08-28T10:00:00Z"}],
        },
        {
            "_id": "66aa00000000000000000003",
            "position": 31,
            "line_no": 2,
            "inventory_id": "DGLC72884",
            "qty_planned": 9,
            "state": "boxed",
            "snapshot": {"title": "Producto de prueba"},
            "boxes": [{"carton": 1, "qty": 4}, {"carton": 28, "qty": 5}],
            "labeled": {"prints": 9},
        },
    ],
    "cartons_in_use": [{"carton": 28, "rows": 3, "units": 12, "last_at": "2026-08-28T11:00:00Z"}],
    "carton_colors": [
        {"number": 1, "color": "#FFFF00", "label": None, "active": True},
        {"number": 28, "color": "#347AEB", "label": "Frágil", "active": True, "duplicate_warning": False},
    ],
}


def test_inventory_id_regex():
    assert INVENTORY_ID_RE.match("DGLC72884")
    assert not INVENTORY_ID_RE.match("dglc72884")
    assert not INVENTORY_ID_RE.match("MLM123456")  # 3 letras + 6 dígitos no aplica
    assert not INVENTORY_ID_RE.match("66aa00000000000000000001")


def test_parse_lookup_success():
    lookup = parse_lookup_response("DGLC72884", 200, LOOKUP_BODY)
    assert lookup.ok and lookup.status == 200
    assert lookup.registry_name == "Embarque 68 (prueba W1)"
    assert len(lookup.rows) == 2

    picked = lookup.rows[0]
    assert picked.state == "picked" and picked.can_label
    assert picked.qty_planned == 4
    assert picked.picked_by_name == "Ana" and picked.picking_box_number == 3
    assert picked.open_issues == 1  # el resuelto no cuenta
    assert picked.locations == ["A-01-03", "B-02-01"]

    boxed = lookup.rows[1]
    assert boxed.boxes == [(1, 4), (28, 5)]
    assert boxed.labeled_prints == 9

    assert lookup.color_of(28).color == "#347AEB"
    # Cartón sugerido: el ya asignado a la fila; sin cajas, el de uso reciente.
    assert lookup.suggested_carton(boxed) == 1
    assert lookup.suggested_carton(picked) == 28


def test_parse_lookup_errors():
    transport = parse_lookup_response("DGLC72884", None, None)
    assert not transport.ok and transport.is_transport_error and transport.error_code == "NETWORK"

    not_open = parse_lookup_response("DGLC72884", 404, {"err": {"msg": "No hay ningún registro Full abierto ahora.", "code": "NO_OPEN_REGISTRY"}})
    assert not not_open.ok and not_open.error_code == "NO_OPEN_REGISTRY"
    assert not not_open.is_transport_error

    weird = parse_lookup_response("DGLC72884", 500, None)
    assert not weird.ok and weird.error_code == "HTTP_500"


def test_build_labeled_payload_forms():
    single = build_labeled_payload("abc", [(7, 4)], prints=4, operator_name="Jonathan")
    assert single == {"registry_item_id": "abc", "prints": 4, "carton": 7, "qty": 4, "operator_name": "Jonathan"}

    multi = build_labeled_payload("abc", [(1, 4), (28, 5)], prints=9, operator_name=None)
    assert multi["cartons"] == [{"carton": 1, "qty": 4}, {"carton": 28, "qty": 5}]
    assert "carton" not in multi and "operator_name" not in multi

    keep = build_labeled_payload("abc", None, prints=2, operator_name="  ")
    assert "carton" not in keep and "cartons" not in keep
    assert keep["prints"] == 2

    # El API corta operator_name a 60 — el cliente manda máx. 60 también.
    long_name = build_labeled_payload("abc", None, 1, "x" * 100)
    assert len(long_name["operator_name"]) == 60

    # Clave de idempotencia: solo viaja cuando se pasa (nunca vacía).
    assert "client_op_id" not in single
    with_op = build_labeled_payload("abc", None, 1, None, client_op_id="op-123")
    assert with_op["client_op_id"] == "op-123"


def test_contrast_text_color():
    assert contrast_text_color("#FFFF00") == "#000000"  # amarillo → texto negro
    assert contrast_text_color("#1F497D") == "#FFFFFF"  # azul oscuro → texto blanco
    assert contrast_text_color("no-color") == "#000000"  # fallback defensivo


class _ApiStub:
    """Doble del APIEndpoints: respuestas programadas por llamada."""

    def __init__(self, lookup_result=(200, LOOKUP_BODY), labeled_result=(200, {"item": {"state": "boxed"}})):
        self.lookup_result = lookup_result
        self.labeled_result = labeled_result
        self.labeled_payloads = []

    def get_full_registry_lookup(self, inventory_id):
        return self.lookup_result

    def post_full_registry_labeled(self, payload):
        self.labeled_payloads.append(payload)
        return self.labeled_result


@pytest.fixture()
def temp_settings(tmp_path):
    return QSettings(str(tmp_path / "tagger-test.ini"), QSettings.IniFormat)


def test_dispatcher_delivers_direct_entry(qtbot, temp_settings):
    api = _ApiStub()
    dispatcher = LabeledDispatcher(api, settings=temp_settings)
    with qtbot.waitSignal(dispatcher.delivered, timeout=5000) as blocker:
        dispatcher.enqueue("DGLC72884", "66aa00000000000000000002", [(7, 4)], prints=4, operator_name="Ana")
    entry, body = blocker.args
    assert entry["registry_item_id"] == "66aa00000000000000000002"
    assert body["item"]["state"] == "boxed"
    assert dispatcher.pending_count() == 0
    assert api.labeled_payloads[0]["carton"] == 7
    # El uuid de la entrada viaja como clave de idempotencia del intento.
    assert api.labeled_payloads[0]["client_op_id"] == entry["id"]
    # La cola persistida quedó vacía.
    assert json.loads(str(temp_settings.value("full_registry/pending_labeled"))) == []


def test_dispatcher_keeps_entry_on_network_failure(qtbot, temp_settings):
    api = _ApiStub(labeled_result=(None, None))
    dispatcher = LabeledDispatcher(api, settings=temp_settings)
    with qtbot.waitSignal(dispatcher.queue_changed, timeout=5000):
        dispatcher.enqueue("DGLC72884", "66aa00000000000000000002", [(7, 4)], prints=4, operator_name=None)
    qtbot.waitUntil(lambda: not dispatcher._sending, timeout=5000)
    assert dispatcher.pending_count() == 1  # sigue en cola: se reintentará
    persisted = json.loads(str(temp_settings.value("full_registry/pending_labeled")))
    assert len(persisted) == 1 and persisted[0]["inventory_id"] == "DGLC72884"


def test_dispatcher_permanent_rejection(qtbot, temp_settings):
    api = _ApiStub(labeled_result=(409, {"err": {"msg": "La fila está pendiente…", "code": "INVALID_STATE"}}))
    dispatcher = LabeledDispatcher(api, settings=temp_settings)
    with qtbot.waitSignal(dispatcher.failed, timeout=5000) as blocker:
        dispatcher.enqueue("DGLC72884", "66aa00000000000000000002", [(7, 4)], prints=4, operator_name=None)
    entry, message, permanent = blocker.args
    assert permanent is True
    assert "pendiente" in message
    assert dispatcher.pending_count() == 0


def test_dispatcher_keeps_entry_while_registry_is_closing(qtbot, temp_settings):
    """409 REGISTRY_CLOSING es TRANSITORIO: si el asistente de cierre aborta,
    las filas se descongelan — la entrada NO puede descartarse o el sello
    `labeled` se perdería para siempre."""
    api = _ApiStub(labeled_result=(409, {"err": {"msg": "El envío se está cerrando.", "code": "REGISTRY_CLOSING"}}))
    dispatcher = LabeledDispatcher(api, settings=temp_settings)
    with qtbot.waitSignal(dispatcher.retry_scheduled, timeout=5000) as blocker:
        dispatcher.enqueue("DGLC72884", "66aa00000000000000000002", [(7, 4)], prints=4, operator_name=None)
    entry, message = blocker.args
    assert message == "El envío se está cerrando, se reintentará."
    assert dispatcher.pending_count() == 1  # sigue en cola
    assert entry["attempts"] == 1
    persisted = json.loads(str(temp_settings.value("full_registry/pending_labeled")))
    assert len(persisted) == 1 and persisted[0]["registry_item_id"] == "66aa00000000000000000002"

    # Si el cierre SÍ termina, el reintento recibe el 409/404 definitivo de
    # registro cerrado y ESE se descarta como permanente.
    api.labeled_result = (404, {"err": {"msg": "La fila no está en ningún registro abierto.", "code": "ROW_NOT_IN_OPEN_REGISTRY"}})
    with qtbot.waitSignal(dispatcher.failed, timeout=5000) as blocker:
        dispatcher.flush()
    _entry, _message, permanent = blocker.args
    assert permanent is True
    assert dispatcher.pending_count() == 0


def test_dispatcher_resolves_row_by_inventory(qtbot, temp_settings):
    """Entrada encolada SIN registry_item_id (impresión sin conexión): al
    enviarla se resuelve la fila única surtida/en-caja del código."""
    body = json.loads(json.dumps(LOOKUP_BODY))
    body["rows"] = [row for row in body["rows"] if row["state"] in ALIVE_LABEL_STATES][:1]
    api = _ApiStub(lookup_result=(200, body))
    dispatcher = LabeledDispatcher(api, settings=temp_settings)
    with qtbot.waitSignal(dispatcher.delivered, timeout=5000) as blocker:
        dispatcher.enqueue("DGLC72884", None, [(7, 4)], prints=4, operator_name=None)
    entry, _body = blocker.args
    assert api.labeled_payloads[0]["registry_item_id"] == "66aa00000000000000000002"


def test_dispatcher_ambiguous_row_is_permanent(qtbot, temp_settings):
    api = _ApiStub()  # el lookup trae DOS filas vivas → ambigüedad real
    dispatcher = LabeledDispatcher(api, settings=temp_settings)
    with qtbot.waitSignal(dispatcher.failed, timeout=5000) as blocker:
        dispatcher.enqueue("DGLC72884", None, [(7, 4)], prints=4, operator_name=None)
    _entry, message, permanent = blocker.args
    assert permanent is True and "portal" in message
    assert not api.labeled_payloads  # jamás adivina: no hubo POST
