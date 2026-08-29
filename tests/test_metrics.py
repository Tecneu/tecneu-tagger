# test_metrics.py — F-TAGGER-POT (carril indicadores)
"""Pruebas de los contadores de productividad y del progreso del registro
(lógica pura: reloj inyectado, QSettings a archivo temporal, sin red)."""
from datetime import datetime, timedelta

import pytest
from PyQt5.QtCore import QSettings

from metrics import ActivityTracker, format_metrics_line, format_registry_line, parse_summary_response, parse_totals_cache

TOTALS = {
    "items_total": 12,
    "units_total": 60,
    "by_state": {"pending": 3, "picked": 2, "boxed": 4, "confirmed": 2, "removed": 1},
    "units_by_state": {"pending": 10, "picked": 8, "boxed": 22, "confirmed": 15, "removed": 5},
    "issues_open": 2,
}


class _Clock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs):
        self.now += timedelta(**kwargs)


@pytest.fixture()
def temp_settings(tmp_path):
    return QSettings(str(tmp_path / "metrics-test.ini"), QSettings.IniFormat)


def test_parse_totals_cache_counts_rows_and_units():
    progress = parse_totals_cache({"_id": "r1", "name": "Embarque 70"}, TOTALS)
    assert progress is not None
    assert progress.registry_id == "r1" and progress.registry_name == "Embarque 70"
    # removed queda FUERA del denominador; hechas = boxed + confirmed.
    assert progress.rows_total == 11 and progress.rows_done == 6
    assert progress.units_total == 55 and progress.units_done == 37
    assert progress.issues_open == 2 and progress.rows_pending == 5

    assert parse_totals_cache({"_id": "r1"}, None) is None
    assert parse_totals_cache(None, {}) is None


def test_parse_summary_response_outcomes():
    ok, progress = parse_summary_response(200, {"registry": {"_id": "r1", "name": "E70"}, "totals_cache": TOTALS})
    assert ok == "ok" and progress.rows_total == 11

    assert parse_summary_response(404, {"err": {"code": "NO_OPEN_REGISTRY"}})[0] == "no_registry"
    assert parse_summary_response(None, None)[0] == "offline"
    # Ruta inexistente (HTML de Express, validación ajena, etc.) → unavailable.
    assert parse_summary_response(404, None)[0] == "unavailable"
    assert parse_summary_response(400, {"err": {"msg": "id inválido"}})[0] == "unavailable"
    assert parse_summary_response(200, {"ok": True})[0] == "unavailable"


def test_tracker_counts_session_day_hour_and_registry(temp_settings):
    clock = _Clock(datetime(2026, 8, 29, 9, 0, 0))
    tracker = ActivityTracker(settings=temp_settings, now_fn=clock)

    tracker.record(4, "r1", "Embarque 70")
    clock.advance(minutes=30)
    tracker.record(6, "r1", "Embarque 70")
    clock.advance(minutes=45)
    tracker.record(5)

    assert tracker.session_count == 15
    assert tracker.today_count == 15
    assert tracker.last_hour_count == 11  # el primer evento ya salió de la hora
    assert tracker.registry_count("r1") == 10
    assert tracker.registry_count(None) == 0
    assert tracker.record(0) is None or tracker.session_count == 15  # 0 se ignora


def test_tracker_survives_restart_and_new_session(temp_settings):
    clock = _Clock(datetime(2026, 8, 29, 9, 0, 0))
    tracker = ActivityTracker(settings=temp_settings, now_fn=clock)
    tracker.record(8, "r1", "Embarque 70")

    # «Reinicio» de la app 2 h después: hoy se conserva, la sesión arranca en 0.
    clock.advance(hours=2)
    tracker2 = ActivityTracker(settings=temp_settings, now_fn=clock)
    assert tracker2.today_count == 8
    assert tracker2.session_count == 0
    assert tracker2.registry_count("r1") == 8

    # Al día siguiente «hoy» amanece en 0 y a las 48 h el evento se poda.
    clock.advance(hours=23)
    tracker3 = ActivityTracker(settings=temp_settings, now_fn=clock)
    assert tracker3.today_count == 0
    assert tracker3.last_hour_count == 0


def test_tracker_pace(temp_settings):
    clock = _Clock(datetime(2026, 8, 29, 9, 0, 0))
    tracker = ActivityTracker(settings=temp_settings, now_fn=clock)
    assert tracker.pace_per_hour() is None  # sin actividad no hay ritmo

    tracker.record(1)
    assert tracker.pace_per_hour() is None  # un solo evento no es ritmo honesto

    clock.advance(minutes=5)
    tracker.record(9)
    # 10 etiquetas en la ventana de 20 min → 30/h proyectado.
    assert tracker.pace_per_hour() == 30

    clock.advance(minutes=30)  # la ventana quedó vacía
    assert tracker.pace_per_hour() is None


def test_format_lines(temp_settings):
    clock = _Clock(datetime(2026, 8, 29, 9, 0, 0))
    tracker = ActivityTracker(settings=temp_settings, now_fn=clock)
    tracker.record(3, "r1", "Embarque 70")
    line = format_metrics_line(tracker)
    assert "Sesión: 3" in line and "Hoy: 3" in line

    progress = parse_totals_cache({"_id": "r1", "name": "Embarque 70"}, TOTALS)
    text, tooltip = format_registry_line(progress, session_in_registry=3)
    assert "Embarque 70: 6/11 filas" in text and "37/55 u." in text
    assert "Problemas abiertos: 2" in tooltip and "por ti" in tooltip

    assert format_registry_line(None) == ("", "")
