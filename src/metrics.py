# metrics.py — F-TAGGER-POT (carril indicadores)
"""Indicadores de productividad del Tagger.

Lógica pura y testeable (sin GUI, sin red):

- `ActivityTracker`: contadores de etiquetas impresas por sesión / última
  hora / día y por registro Full, con ritmo personal. Persiste los eventos
  recientes en QSettings para que «Hoy» sobreviva reinicios de la app.
- `parse_totals_cache` / `parse_summary_response`: progreso del registro Full
  abierto (X de Y filas etiquetadas) a partir del `totals_cache` que el API
  devuelve en el POST labeled — y del endpoint de resumen propuesto
  (`GET /service/summary`), degradando en silencio si aún no existe.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional, Tuple

from PyQt5.QtCore import QSettings

__all__ = [
    "RegistryProgress",
    "parse_totals_cache",
    "parse_summary_response",
    "ActivityTracker",
    "format_metrics_line",
    "format_registry_line",
]

# Estados de fila que cuentan para el denominador del progreso (las `removed`
# están fuera del envío) y estados que ya quedaron etiquetados+encajados.
_PROGRESS_STATES = ("pending", "picked", "boxed", "confirmed")
_DONE_STATES = ("boxed", "confirmed")

_SETTINGS_KEY = "metrics/activity_v1"

# Los eventos persistidos más viejos que esto se podan (el histórico duro
# vive en el registro del portal, no aquí).
_RETENTION_HOURS = 48

# Máximo de registros Full con contador propio persistido.
_MAX_REGISTRIES = 8


@dataclass
class RegistryProgress:
    """Avance del registro Full abierto (para la franja y el tooltip)."""

    registry_id: Optional[str]
    registry_name: Optional[str]
    rows_done: int
    rows_total: int
    units_done: int
    units_total: int
    issues_open: int = 0

    @property
    def rows_pending(self) -> int:
        return max(0, self.rows_total - self.rows_done)


def parse_totals_cache(registry: Optional[dict], totals: Optional[dict]) -> Optional[RegistryProgress]:
    """Convierte el `totals_cache` del API en progreso (None si no hay datos)."""
    if not isinstance(totals, dict) or not totals:
        return None
    by_state = totals.get("by_state") or {}
    units_by_state = totals.get("units_by_state") or {}
    if not isinstance(by_state, dict):
        return None

    def _count(source: dict, states: Tuple[str, ...]) -> int:
        total = 0
        for state in states:
            try:
                total += int(source.get(state) or 0)
            except (TypeError, ValueError):
                continue
        return total

    registry = registry if isinstance(registry, dict) else {}
    return RegistryProgress(
        registry_id=str(registry.get("_id") or "") or None,
        registry_name=registry.get("name"),
        rows_done=_count(by_state, _DONE_STATES),
        rows_total=_count(by_state, _PROGRESS_STATES),
        units_done=_count(units_by_state, _DONE_STATES),
        units_total=_count(units_by_state, _PROGRESS_STATES),
        issues_open=int(totals.get("issues_open") or 0),
    )


def parse_summary_response(status: Optional[int], body: Optional[Any]) -> Tuple[str, Optional[RegistryProgress]]:
    """Interpreta la respuesta del endpoint de resumen PROPUESTO.

    Devuelve (estado, progreso):
      - ("ok", progreso)        → 200 con la forma esperada.
      - ("no_registry", None)   → 404 con code NO_OPEN_REGISTRY (no hay envío).
      - ("offline", None)       → fallo de transporte (status None).
      - ("unavailable", None)   → cualquier otra cosa: el API aún no publica
                                  el endpoint (se deja de sondear sin ruido).
    """
    if status is None:
        return "offline", None
    if status == 200 and isinstance(body, dict) and isinstance(body.get("registry"), dict):
        progress = parse_totals_cache(body.get("registry"), body.get("totals_cache"))
        if progress is not None:
            return "ok", progress
        return "unavailable", None
    if status == 404 and isinstance(body, dict) and ((body.get("err") or {}).get("code") == "NO_OPEN_REGISTRY"):
        return "no_registry", None
    return "unavailable", None


# ============================================================================
# Contadores de productividad
# ============================================================================


class ActivityTracker:
    """Cuenta etiquetas impresas y calcula el ritmo personal.

    Cada evento es (momento, cantidad, registry_id). Los eventos de las
    últimas 48 h se persisten en QSettings: «Hoy» y «Última hora» son honestos
    aunque la app se reinicie a media jornada. Todo el estado es local — el
    histórico oficial vive en el registro del portal.
    """

    def __init__(self, settings: Optional[QSettings] = None, now_fn: Optional[Callable[[], datetime]] = None):
        self.settings = settings or QSettings("Tecneu", "TecneuTagger")
        self._now = now_fn or datetime.now
        self.session_started_at = self._now()
        self._events: List[Tuple[datetime, int, Optional[str]]] = []
        self._registries: Dict[str, Dict[str, Any]] = {}
        self._load()

    # ------------------------------ API ------------------------------

    def record(self, count: int, registry_id: Optional[str] = None, registry_name: Optional[str] = None):
        """Registra `count` etiquetas impresas ahora (ignora count <= 0)."""
        count = int(count)
        if count <= 0:
            return
        now = self._now()
        self._events.append((now, count, registry_id or None))
        if registry_id:
            entry = self._registries.setdefault(str(registry_id), {"name": registry_name, "labels": 0, "last_at": None})
            entry["labels"] = int(entry.get("labels") or 0) + count
            entry["last_at"] = now.isoformat()
            if registry_name:
                entry["name"] = registry_name
        self._prune(now)
        self._persist()

    @property
    def session_count(self) -> int:
        return sum(n for at, n, _rid in self._events if at >= self.session_started_at)

    @property
    def today_count(self) -> int:
        today = self._now().date()
        return sum(n for at, n, _rid in self._events if at.date() == today)

    @property
    def last_hour_count(self) -> int:
        cutoff = self._now() - timedelta(hours=1)
        return sum(n for at, n, _rid in self._events if at >= cutoff)

    def pace_per_hour(self, window_minutes: int = 20) -> Optional[int]:
        """Ritmo proyectado a una hora según los últimos `window_minutes`.
        None mientras no haya actividad suficiente para un ritmo honesto."""
        cutoff = self._now() - timedelta(minutes=window_minutes)
        recent = [(at, n) for at, n, _rid in self._events if at >= cutoff]
        total = sum(n for _at, n in recent)
        if len(recent) < 2 or total < 2:
            return None
        return round(total * 60 / window_minutes)

    def registry_count(self, registry_id: Optional[str]) -> int:
        if not registry_id:
            return 0
        return int((self._registries.get(str(registry_id)) or {}).get("labels") or 0)

    # -------------------------- Persistencia --------------------------

    def _load(self):
        raw = self.settings.value(_SETTINGS_KEY, "")
        if not raw:
            return
        try:
            data = json.loads(str(raw))
        except (ValueError, TypeError):
            return
        if not isinstance(data, dict):
            return
        for item in data.get("events") or []:
            try:
                at = datetime.fromisoformat(str(item[0]))
                count = int(item[1])
                registry_id = str(item[2]) if len(item) > 2 and item[2] else None
            except (ValueError, TypeError, IndexError):
                continue
            if count > 0:
                self._events.append((at, count, registry_id))
        registries = data.get("registries")
        if isinstance(registries, dict):
            self._registries = {str(k): v for k, v in registries.items() if isinstance(v, dict)}
        self._prune(self._now())

    def _prune(self, now: datetime):
        cutoff = now - timedelta(hours=_RETENTION_HOURS)
        self._events = [(at, n, rid) for at, n, rid in self._events if at >= cutoff]
        if len(self._registries) > _MAX_REGISTRIES:
            # Conserva los de actividad más reciente.
            ordered = sorted(self._registries.items(), key=lambda kv: str(kv[1].get("last_at") or ""), reverse=True)
            self._registries = dict(ordered[:_MAX_REGISTRIES])

    def _persist(self):
        payload = {
            "events": [[at.isoformat(), n, rid] for at, n, rid in self._events],
            "registries": self._registries,
        }
        self.settings.setValue(_SETTINGS_KEY, json.dumps(payload))


def format_metrics_line(tracker: ActivityTracker) -> str:
    """Texto compacto de la franja: sesión, día y ritmo."""
    parts = [f"Sesión: {tracker.session_count}", f"Hoy: {tracker.today_count}", f"Última hora: {tracker.last_hour_count}"]
    pace = tracker.pace_per_hour()
    if pace is not None:
        parts.append(f"Ritmo: {pace}/h")
    return "Etiquetas — " + " · ".join(parts)


def format_registry_line(progress: Optional[RegistryProgress], session_in_registry: int = 0) -> Tuple[str, str]:
    """(texto, tooltip) del avance del registro Full para la franja."""
    if progress is None or progress.rows_total <= 0:
        return "", ""
    name = progress.registry_name or "Registro abierto"
    text = f"{name}: {progress.rows_done}/{progress.rows_total} filas"
    if progress.units_total:
        text += f" · {progress.units_done}/{progress.units_total} u."
    tooltip_parts = [f"Filas etiquetadas y encajadas: {progress.rows_done} de {progress.rows_total}"]
    if progress.units_total:
        tooltip_parts.append(f"Unidades encajadas: {progress.units_done} de {progress.units_total}")
    if progress.issues_open:
        tooltip_parts.append(f"Problemas abiertos: {progress.issues_open}")
    if session_in_registry:
        tooltip_parts.append(f"Impresas por ti en este registro: {session_in_registry}")
    return text, "\n".join(tooltip_parts)
