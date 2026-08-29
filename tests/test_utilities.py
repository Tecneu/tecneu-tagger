# test_utilities.py — F-TAGGER-POT (carril utilidades)
"""Pruebas puras de las utilidades: pendientes del registro, búsqueda global
y exportación CSV (sin red ni GUI)."""
from full_registry import parse_pending_response
from ui.global_search_window import parse_search_response
from utils import to_csv_text

PENDING_BODY = {
    "registry": {"_id": "66aa00000000000000000001", "name": "Embarque 70", "status": "open"},
    "rows": [
        {
            "_id": "66aa00000000000000000009",
            "position": 5,
            "line_no": 1,
            "inventory_id": "DGLC72884",
            "qty_planned": 4,
            "state": "picked",
            "snapshot": {"title": "Producto de prueba"},
            "picked": {"by_name": "Ana"},
        },
        {
            "_id": "66aa00000000000000000010",
            "position": 2,
            "line_no": 1,
            "inventory_id": "ZAWQ54304",
            "qty_planned": 1,
            "state": "pending",
            "snapshot": {"title": "Otro producto"},
        },
    ],
    "totals_cache": {"by_state": {"pending": 1, "picked": 1}},
}


def test_parse_pending_response_ok():
    outcome, name, rows = parse_pending_response(200, PENDING_BODY)
    assert outcome == "ok" and name == "Embarque 70"
    assert len(rows) == 2
    assert rows[0].inventory_id == "DGLC72884" and rows[0].picked_by_name == "Ana"
    assert rows[1].state_label == "Pendiente de surtir"


def test_parse_pending_response_degrades():
    assert parse_pending_response(404, {"err": {"code": "NO_OPEN_REGISTRY"}})[0] == "no_registry"
    assert parse_pending_response(None, None)[0] == "offline"
    # Ruta inexistente (404 HTML de Express) o forma inesperada → unavailable.
    assert parse_pending_response(404, None)[0] == "unavailable"
    assert parse_pending_response(200, {"rows": []})[0] == "unavailable"
    assert parse_pending_response(400, {"err": {"msg": "id inválido"}})[0] == "unavailable"


def test_parse_search_response():
    ok, items = parse_search_response(200, {"items": [{"inventory_id": "DGLC72884", "title": "X"}, "basura"]})
    assert ok == "ok" and len(items) == 1 and items[0]["inventory_id"] == "DGLC72884"

    assert parse_search_response(None, None)[0] == "offline"
    assert parse_search_response(404, None)[0] == "unavailable"
    assert parse_search_response(200, {"ok": True})[0] == "unavailable"


def test_to_csv_text_escapes():
    text = to_csv_text(["Hora", "Producto"], [["09:00", 'Cable "premium", 2m'], ["09:01", None]])
    lines = text.splitlines()
    assert lines[0] == "Hora,Producto"
    assert lines[1] == '09:00,"Cable ""premium"", 2m"'
    assert lines[2] == "09:01,"
