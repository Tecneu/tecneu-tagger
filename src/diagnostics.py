# diagnostics.py — F-TAGGER-POT (carril diagnóstico)
"""Diagnóstico y bitácora del Tagger.

Piezas NO visuales (testeables sin GUI):

- `LogBuffer`: handler de logging con memoria circular + señal Qt para el
  visor de bitácora en vivo (la bitácora persistente en disco ya la escribe
  `config.py` en Documents/LogTTagger/app.log).
- `install_crash_capture`: capta excepciones no manejadas (hilo principal,
  hilos `threading` y slots de Qt) y las manda a la bitácora persistente en
  vez de dejar que maten la app en silencio. Opcionalmente reporta el error
  al API (fire-and-forget, jamás bloquea).
- `check_api_health` / `summarize_health`: sonda de conectividad + latencia +
  sesión de la API key (auth y scope) y resumen del estado global.

Las ventanas viven en `ui/` — aquí no se importa nada de QtWidgets.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
import traceback
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

import requests
from PyQt5.QtCore import QObject, pyqtSignal

__all__ = [
    "LEVEL_OK",
    "LEVEL_WARN",
    "LEVEL_ERROR",
    "HealthItem",
    "HealthReport",
    "LogBuffer",
    "install_log_buffer",
    "install_crash_capture",
    "check_api_health",
    "build_printer_item",
    "summarize_health",
]

# Niveles de las filas del panel de salud (orden = severidad).
LEVEL_OK = "ok"
LEVEL_WARN = "warn"
LEVEL_ERROR = "error"

_LEVEL_RANK = {LEVEL_OK: 0, LEVEL_WARN: 1, LEVEL_ERROR: 2}

# Código con formato válido que casi seguro no existe: sirve como sonda barata
# del lookup (valida conectividad + API key + scope full_registry.read).
PROBE_INVENTORY_ID = "AAAA00000"


@dataclass
class HealthItem:
    """Una fila del panel de salud: qué se revisó y cómo quedó."""

    key: str
    title: str
    level: str
    detail: str


@dataclass
class HealthReport:
    """Resultado completo de una corrida de self-test / chequeo periódico."""

    items: List[HealthItem] = field(default_factory=list)
    checked_at: Optional[datetime] = None

    @property
    def level(self) -> str:
        worst = LEVEL_OK
        for item in self.items:
            if _LEVEL_RANK.get(item.level, 0) > _LEVEL_RANK.get(worst, 0):
                worst = item.level
        return worst

    @property
    def problems(self) -> List[HealthItem]:
        return [item for item in self.items if item.level != LEVEL_OK]


# ============================================================================
# Bitácora en memoria (visor en vivo)
# ============================================================================


class _LogNotifier(QObject):
    # Se emite desde CUALQUIER hilo; las conexiones Qt la aterrizan en el hilo
    # del receptor (queued) — el visor puede conectarse sin preocuparse.
    record_added = pyqtSignal(str)


class LogBuffer(logging.Handler):
    """Handler de logging con memoria circular para el visor de bitácora.

    No sustituye al archivo (ese lo configura config.py): es la vista en vivo
    de los últimos eventos, con señal para refrescar la ventana abierta.
    """

    def __init__(self, capacity: int = 3000):
        super().__init__(level=logging.DEBUG)
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-8s %(message)s", datefmt="%H:%M:%S"))
        self._lines: deque = deque(maxlen=capacity)
        self._lock_buffer = threading.Lock()
        self.notifier = _LogNotifier()

    def emit(self, record: logging.LogRecord):
        try:
            line = self.format(record)
        except Exception:  # jamás romper la app por formatear un log
            return
        with self._lock_buffer:
            self._lines.append((record.levelno, line))
        try:
            self.notifier.record_added.emit(line)
        except RuntimeError:
            pass  # app cerrándose: el QObject ya no existe

    def lines(self, min_level: int = logging.DEBUG) -> List[str]:
        with self._lock_buffer:
            return [line for levelno, line in self._lines if levelno >= min_level]


_log_buffer: Optional[LogBuffer] = None


def install_log_buffer() -> LogBuffer:
    """Registra (una sola vez) el buffer circular en el logger raíz."""
    global _log_buffer
    if _log_buffer is None:
        _log_buffer = LogBuffer()
        logging.getLogger().addHandler(_log_buffer)
    return _log_buffer


# ============================================================================
# Captura de errores no manejados
# ============================================================================

# Tope de reportes remotos por sesión: un bucle de errores no debe convertirse
# en una tormenta de POSTs.
_MAX_REMOTE_REPORTS = 5
_remote_reports_sent = 0


def format_exception_report(exc_type, exc_value, exc_tb) -> str:
    """Texto plano del error para bitácora y reporte (stack acotado)."""
    stack = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
    return stack[-8000:]


def _report_error_to_api(stack_text: str, context: str):
    """POST del error al API (contrato propuesto F-TAGGER-POT, aún sin
    implementar en el servidor). Fire-and-forget: si el endpoint no existe o
    no hay red, se ignora en silencio — la bitácora local es la fuente dura."""
    global _remote_reports_sent
    if _remote_reports_sent >= _MAX_REMOTE_REPORTS:
        return
    _remote_reports_sent += 1

    def _send():
        try:
            # Import diferido: config ya cargó el env al llegar aquí.
            import socket

            from config import API_BASE_URL, APP_VERSION
            from device_auth import DeviceAuth

            auth = DeviceAuth()
            api_key = auth.settings.value("device_api_key", None)
            if not API_BASE_URL or not api_key:
                return
            requests.post(
                f"{API_BASE_URL}/service/app-errors",
                headers={"X-API-Key": str(api_key)},
                json={
                    "app": "tecneu-tagger",
                    "version": APP_VERSION,
                    "device_id": auth.device_id,
                    "hostname": socket.gethostname(),
                    "context": context,
                    "stack": stack_text,
                    "occurred_at": datetime.now().astimezone().isoformat(),
                },
                timeout=4.0,
            )
        except Exception:
            pass  # nunca escalar: el reporte remoto es cortesía, no requisito

    threading.Thread(target=_send, daemon=True).start()


def install_crash_capture(report_to_api: bool = True):
    """Capta excepciones no manejadas y las persiste en la bitácora.

    - `sys.excepthook`: hilo principal Y slots de Qt (PyQt5 aborta la app ante
      una excepción no manejada en un slot SOLO cuando el excepthook es el de
      fábrica; con hook propio, el error se registra y la app sigue viva).
    - `threading.excepthook`: hilos de trabajo (preview, pool, reportes).
    """

    def _handle(exc_type, exc_value, exc_tb, context: str):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        stack_text = format_exception_report(exc_type, exc_value, exc_tb)
        logging.critical(f"ERROR NO MANEJADO ({context}):\n{stack_text}")
        if report_to_api:
            _report_error_to_api(stack_text, context)

    def _excepthook(exc_type, exc_value, exc_tb):
        _handle(exc_type, exc_value, exc_tb, "hilo principal / slot Qt")

    def _threading_hook(args):
        _handle(args.exc_type, args.exc_value, args.exc_traceback, f"hilo {getattr(args.thread, 'name', '?')}")

    sys.excepthook = _excepthook
    threading.excepthook = _threading_hook


# ============================================================================
# Chequeos de salud
# ============================================================================


def check_api_health(base_url: str, api_key: Optional[str], timeout: float = 3.0) -> Dict[str, Any]:
    """Sonda del API: conectividad, latencia y sesión de la API key.

    Usa el lookup del registro Full con un código sonda: una sola petición
    valida red + credencial + scope `full_registry.read`. Devuelve un dict
    puro (sin Qt) que `summarize_health` convierte en filas del panel.
    """
    result: Dict[str, Any] = {"reachable": False, "latency_ms": None, "auth_ok": None, "status": None}
    if not base_url:
        result["error"] = "API_BASE_URL vacío (revisa el archivo env)."
        return result
    if not api_key:
        result["error"] = "Dispositivo sin enrolar (sin API key local)."
        return result
    try:
        started = time.monotonic()
        response = requests.get(
            f"{base_url}/mercadolibre/full-registries/service/lookup",
            headers={"X-API-Key": api_key},
            params={"inventory_id": PROBE_INVENTORY_ID},
            timeout=timeout,
        )
        result["latency_ms"] = int((time.monotonic() - started) * 1000)
        result["reachable"] = True
        result["status"] = response.status_code
        result["auth_ok"] = response.status_code not in (401, 403)
    except requests.RequestException as exc:
        result["error"] = f"Sin conexión con el API: {exc.__class__.__name__}"
    return result


def build_printer_item(printer_name: Optional[str], health: Optional[Dict[str, Any]]) -> HealthItem:
    """Fila del panel para la impresora (health = dict de printer_health)."""
    if not printer_name:
        return HealthItem("printer", "Impresora", LEVEL_WARN, "Sin impresora seleccionada — elígela en el selector antes de imprimir.")
    if not health or not health.get("exists"):
        return HealthItem("printer", "Impresora", LEVEL_ERROR, f"«{printer_name}» no responde (¿apagada o desconectada?).")
    if health.get("offline"):
        return HealthItem("printer", "Impresora", LEVEL_ERROR, f"«{printer_name}» figura FUERA DE LÍNEA en Windows.")
    jobs = int(health.get("jobs") or 0)
    if jobs >= 5:
        return HealthItem("printer", "Impresora", LEVEL_WARN, f"«{printer_name}» lista, pero con {jobs} trabajos atorados en la cola ZPL.")
    detail = f"«{printer_name}» lista"
    if jobs:
        detail += f" · {jobs} trabajo{'s' if jobs != 1 else ''} en cola"
    return HealthItem("printer", "Impresora", LEVEL_OK, detail + ".")


def summarize_health(
    api_result: Dict[str, Any],
    printer_item: HealthItem,
    pending_labeled: int = 0,
    app_version: str = "",
    base_url: str = "",
    device_line: str = "",
) -> HealthReport:
    """Convierte los resultados crudos en el reporte del panel de salud."""
    items: List[HealthItem] = []

    # --- API: conectividad + latencia ---
    if api_result.get("reachable"):
        latency = api_result.get("latency_ms")
        latency_txt = f"{latency} ms" if latency is not None else "—"
        if latency is not None and latency > 1500:
            items.append(HealthItem("api", "Conexión con Tecneu", LEVEL_WARN, f"Responde lento ({latency_txt}) — revisa la red."))
        else:
            items.append(HealthItem("api", "Conexión con Tecneu", LEVEL_OK, f"En línea · {latency_txt} · {base_url}"))
    else:
        items.append(HealthItem("api", "Conexión con Tecneu", LEVEL_ERROR, api_result.get("error") or "Sin conexión con el API."))

    # --- Sesión de la API key (auth + scope del registro Full) ---
    if api_result.get("auth_ok") is True:
        items.append(HealthItem("auth", "Credencial del dispositivo", LEVEL_OK, "API key vigente con acceso al registro Full."))
    elif api_result.get("auth_ok") is False:
        items.append(
            HealthItem(
                "auth",
                "Credencial del dispositivo",
                LEVEL_ERROR,
                "El API rechazó la credencial (revocada o sin permisos del registro Full). Puede requerir re-enrolar el equipo.",
            )
        )
    else:
        detail = api_result.get("error") or "No se pudo validar la credencial (sin conexión)."
        level = LEVEL_ERROR if "enrolar" in detail else LEVEL_WARN
        items.append(HealthItem("auth", "Credencial del dispositivo", level, detail))

    # --- Impresora / cola ZPL ---
    items.append(printer_item)

    # --- Cola de etiquetados pendientes (registro Full) ---
    if pending_labeled > 0:
        items.append(
            HealthItem(
                "queue",
                "Etiquetados por enviar",
                LEVEL_WARN,
                f"{pending_labeled} etiquetado{'s' if pending_labeled != 1 else ''} en cola — se reenvía{'n' if pending_labeled != 1 else ''} solo{'s' if pending_labeled != 1 else ''} al volver la conexión.",
            )
        )
    else:
        items.append(HealthItem("queue", "Etiquetados por enviar", LEVEL_OK, "Nada pendiente: todo entregado al registro."))

    # --- Versión / identidad ---
    version_detail = f"Versión {app_version}" if app_version else "Versión desconocida"
    if device_line:
        version_detail += f" · {device_line}"
    items.append(HealthItem("version", "Aplicación", LEVEL_OK, version_detail))

    return HealthReport(items=items, checked_at=datetime.now())
