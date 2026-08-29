# test_diagnostics.py — F-TAGGER-POT (carril diagnóstico)
"""Pruebas de la lógica pura de diagnóstico (sin red ni GUI)."""
import logging

from diagnostics import LEVEL_ERROR, LEVEL_OK, LEVEL_WARN, LogBuffer, build_printer_item, check_api_health, format_exception_report, summarize_health


def _api_ok(latency=42):
    return {"reachable": True, "latency_ms": latency, "auth_ok": True, "status": 404}


def test_log_buffer_keeps_and_filters_lines():
    buffer = LogBuffer(capacity=5)
    logger = logging.getLogger("test_diag_buffer")
    logger.setLevel(logging.DEBUG)
    logger.addHandler(buffer)
    try:
        logger.debug("detalle fino")
        logger.info("evento normal")
        logger.error("algo tronó")
        for i in range(10):
            logger.info(f"relleno {i}")
    finally:
        logger.removeHandler(buffer)

    lines = buffer.lines()
    assert len(lines) == 5  # memoria circular: solo los últimos 5
    assert all("relleno" in line for line in lines)

    buffer2 = LogBuffer(capacity=10)
    logger.addHandler(buffer2)
    try:
        logger.debug("detalle fino")
        logger.warning("ojo con esto")
    finally:
        logger.removeHandler(buffer2)
    assert buffer2.lines(logging.WARNING) and all("ojo" in line for line in buffer2.lines(logging.WARNING))


def test_check_api_health_without_key_or_url():
    no_url = check_api_health("", "tcn_sk_x")
    assert not no_url["reachable"] and "API_BASE_URL" in no_url["error"]

    no_key = check_api_health("http://localhost:9", None)
    assert not no_key["reachable"] and "enrolar" in no_key["error"]


def test_build_printer_item_levels():
    assert build_printer_item(None, None).level == LEVEL_WARN  # sin impresora elegida
    assert build_printer_item("Zebra", None).level == LEVEL_ERROR  # no responde
    assert build_printer_item("Zebra", {"exists": True, "offline": True, "jobs": 0}).level == LEVEL_ERROR
    stuck = build_printer_item("Zebra", {"exists": True, "offline": False, "jobs": 7})
    assert stuck.level == LEVEL_WARN and "7" in stuck.detail
    ok = build_printer_item("Zebra", {"exists": True, "offline": False, "jobs": 1})
    assert ok.level == LEVEL_OK and "lista" in ok.detail


def test_summarize_health_levels_and_rows():
    report = summarize_health(
        _api_ok(),
        build_printer_item("Zebra", {"exists": True, "offline": False, "jobs": 0}),
        pending_labeled=0,
        app_version="1.3.0",
        base_url="http://localhost:3400",
        device_line="PC-ALMACEN",
    )
    assert report.level == LEVEL_OK
    assert [item.key for item in report.items] == ["api", "auth", "printer", "queue", "version"]
    assert not report.problems
    assert "1.3.0" in next(item for item in report.items if item.key == "version").detail

    # Credencial rechazada → error dominante, y cola pendiente → advertencia.
    bad = summarize_health(
        {"reachable": True, "latency_ms": 30, "auth_ok": False, "status": 401},
        build_printer_item("Zebra", {"exists": True, "offline": False, "jobs": 0}),
        pending_labeled=3,
        app_version="1.3.0",
    )
    assert bad.level == LEVEL_ERROR
    keys = {item.key: item.level for item in bad.items}
    assert keys["auth"] == LEVEL_ERROR and keys["queue"] == LEVEL_WARN

    # Sin conexión → API en error, credencial queda como advertencia honesta.
    offline = summarize_health(
        {"reachable": False, "latency_ms": None, "auth_ok": None, "error": "Sin conexión con el API: ConnectionError"},
        build_printer_item("Zebra", {"exists": True, "offline": False, "jobs": 0}),
    )
    keys = {item.key: item.level for item in offline.items}
    assert keys["api"] == LEVEL_ERROR and keys["auth"] == LEVEL_WARN

    # Latencia alta → advertencia aunque haya conexión.
    slow = summarize_health(_api_ok(latency=2500), build_printer_item("Zebra", {"exists": True, "offline": False, "jobs": 0}))
    assert {item.key: item.level for item in slow.items}["api"] == LEVEL_WARN


def test_format_exception_report_caps_stack():
    try:
        raise ValueError("x" * 20000)
    except ValueError:
        import sys

        report = format_exception_report(*sys.exc_info())
    assert len(report) <= 8000
    assert "ValueError" in report or "x" in report
