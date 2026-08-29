# full_registry.py — F-FULL-OPS (W3 · F-TAGGER)
"""Integración del Tagger con el «Registro de envíos Full» nativo de TecneuAPI.

Este módulo concentra la lógica NO visual de la integración:

- Parseo tipado de la respuesta de `GET /mercadolibre/full-registries/service/lookup`
  (filas del registro abierto, cartones en uso y catálogo de colores).
- Construcción del payload de `POST /mercadolibre/full-registries/service/labeled`.
- `LabeledDispatcher`: cola de envío del "etiquetado" con reintentos ante fallos
  de red (la impresión NUNCA se bloquea por el registro) y persistencia en
  QSettings para sobrevivir reinicios de la app.

Las ventanas/diálogos viven en `ui/` — aquí no se importa nada de QtWidgets
para que la lógica sea testeable sin GUI.
"""
from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from PyQt5.QtCore import QObject, QRunnable, QSettings, QThreadPool, QTimer, pyqtSignal, pyqtSlot

__all__ = [
    "INVENTORY_ID_RE",
    "STATE_LABELS",
    "ALIVE_LABEL_STATES",
    "CartonColor",
    "CartonUse",
    "RegistryRow",
    "RegistryLookup",
    "parse_lookup_response",
    "parse_pending_response",
    "build_labeled_payload",
    "contrast_text_color",
    "LabeledDispatcher",
]

# Mismo formato que valida el API (AAAA00000) — códigos que no lo cumplan ni
# siquiera se consultan (p. ej. ZPL manuales con otros códigos de barras).
INVENTORY_ID_RE = re.compile(r"^[A-Z]{4}[0-9]{5}$")

# Etiquetas humanas de la máquina de estados del registro (contrato §3.1).
STATE_LABELS: Dict[str, str] = {
    "pending": "Pendiente de surtir",
    "picked": "Surtida",
    "boxed": "En caja",
    "confirmed": "Confirmada",
    "removed": "Sacada del envío",
}

# Estados desde los que el API acepta la acción `label` (etiquetar+encajar).
ALIVE_LABEL_STATES = ("picked", "boxed")


@dataclass
class CartonColor:
    number: int
    color: str  # "#RRGGBB"
    label: Optional[str] = None
    active: bool = True
    duplicate_warning: bool = False


@dataclass
class CartonUse:
    carton: int
    rows: int = 0
    units: int = 0
    last_at: Optional[str] = None


@dataclass
class RegistryRow:
    id: str
    position: Optional[int]
    line_no: int
    inventory_id: Optional[str]
    qty_planned: int
    state: str
    title: Optional[str] = None
    variation_label: Optional[str] = None
    locations: List[str] = field(default_factory=list)
    picked_by_name: Optional[str] = None
    picking_box_number: Optional[int] = None
    boxes: List[Tuple[int, int]] = field(default_factory=list)  # [(carton, qty)]
    labeled_prints: int = 0
    open_issues: int = 0

    @property
    def state_label(self) -> str:
        return STATE_LABELS.get(self.state, self.state)

    @property
    def can_label(self) -> bool:
        """¿El API aceptaría `label` en el estado actual? (informativo: se
        permite intentar con advertencia — el servidor es la autoridad)."""
        return self.state in ALIVE_LABEL_STATES


@dataclass
class RegistryLookup:
    inventory_id: str
    ok: bool
    status: Optional[int] = None  # HTTP status; None = fallo de transporte
    error_code: Optional[str] = None
    error_msg: Optional[str] = None
    registry_id: Optional[str] = None
    registry_name: Optional[str] = None
    registry_status: Optional[str] = None
    rows: List[RegistryRow] = field(default_factory=list)
    cartons_in_use: List[CartonUse] = field(default_factory=list)
    carton_colors: Dict[int, CartonColor] = field(default_factory=dict)

    @property
    def is_transport_error(self) -> bool:
        return self.status is None

    def color_of(self, carton: int) -> Optional[CartonColor]:
        return self.carton_colors.get(carton)

    def suggested_carton(self, row: Optional[RegistryRow] = None) -> Optional[int]:
        """Cartón sugerido: el ya asignado a la fila; si no hay, el de uso más
        reciente en el registro (cartons_in_use viene ordenado por last_at)."""
        if row and row.boxes:
            return row.boxes[0][0]
        if self.cartons_in_use:
            return self.cartons_in_use[0].carton
        return None


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _parse_row(raw: dict) -> RegistryRow:
    snapshot = raw.get("snapshot") or {}
    picked = raw.get("picked") or {}
    labeled = raw.get("labeled") or {}
    boxes: List[Tuple[int, int]] = []
    for box in raw.get("boxes") or []:
        carton = _safe_int((box or {}).get("carton"), -1)
        if carton > 0:
            boxes.append((carton, _safe_int((box or {}).get("qty"))))
    open_issues = sum(1 for issue in raw.get("issues") or [] if not (issue or {}).get("resolved_at"))
    return RegistryRow(
        id=str(raw.get("_id") or ""),
        position=_safe_int(raw.get("position"), 0) or None,
        line_no=_safe_int(raw.get("line_no"), 1) or 1,
        inventory_id=raw.get("inventory_id"),
        qty_planned=_safe_int(raw.get("qty_planned")),
        state=str(raw.get("state") or "pending"),
        title=snapshot.get("title"),
        variation_label=snapshot.get("variation_label"),
        locations=list(snapshot.get("locations_formatted") or []),
        picked_by_name=picked.get("by_name"),
        picking_box_number=_safe_int(picked.get("picking_box_number"), 0) or None,
        boxes=boxes,
        labeled_prints=_safe_int(labeled.get("prints")),
        open_issues=open_issues,
    )


def parse_lookup_response(inventory_id: str, status: Optional[int], body: Optional[Any]) -> RegistryLookup:
    """Convierte la respuesta cruda del lookup en un `RegistryLookup` tipado.

    - `status is None` → fallo de transporte (sin conexión / auth caída).
    - HTTP != 200 → error del API con `{err: {msg, code}}` (NO_OPEN_REGISTRY,
      AMBIGUOUS_REGISTRY, formato inválido…).
    - HTTP 200 → filas + cartones en uso + catálogo de colores.
    """
    if status is None:
        return RegistryLookup(
            inventory_id=inventory_id,
            ok=False,
            status=None,
            error_code="NETWORK",
            error_msg="Sin conexión con el registro Full — se reintentará.",
        )
    if status != 200 or not isinstance(body, dict):
        err = (body or {}).get("err") if isinstance(body, dict) else None
        return RegistryLookup(
            inventory_id=inventory_id,
            ok=False,
            status=status,
            error_code=(err or {}).get("code") or f"HTTP_{status}",
            error_msg=(err or {}).get("msg") or f"Error {status} al consultar el registro.",
        )

    registry = body.get("registry") or {}
    colors: Dict[int, CartonColor] = {}
    for entry in body.get("carton_colors") or []:
        number = _safe_int((entry or {}).get("number"), -1)
        if number <= 0:
            continue
        colors[number] = CartonColor(
            number=number,
            color=str((entry or {}).get("color") or "#BFBFBF"),
            label=(entry or {}).get("label"),
            active=bool((entry or {}).get("active", True)),
            duplicate_warning=bool((entry or {}).get("duplicate_warning", False)),
        )
    cartons_in_use = [
        CartonUse(
            carton=_safe_int((use or {}).get("carton")),
            rows=_safe_int((use or {}).get("rows")),
            units=_safe_int((use or {}).get("units")),
            last_at=(use or {}).get("last_at"),
        )
        for use in body.get("cartons_in_use") or []
        if _safe_int((use or {}).get("carton"), -1) > 0
    ]
    return RegistryLookup(
        inventory_id=inventory_id,
        ok=True,
        status=200,
        registry_id=str(registry.get("_id") or "") or None,
        registry_name=registry.get("name"),
        registry_status=registry.get("status"),
        rows=[_parse_row(raw) for raw in body.get("rows") or [] if isinstance(raw, dict)],
        cartons_in_use=cartons_in_use,
        carton_colors=colors,
    )


def parse_pending_response(status: Optional[int], body: Optional[Any]) -> Tuple[str, Optional[str], List[RegistryRow]]:
    """Interpreta la respuesta del endpoint de PENDIENTES propuesto
    (F-TAGGER-POT): filas del registro abierto aún sin etiquetar.

    Devuelve (estado, nombre_del_registro, filas):
      - ("ok", nombre, filas)      → 200 con la forma esperada.
      - ("no_registry", None, []) → 404 con code NO_OPEN_REGISTRY.
      - ("offline", None, [])     → fallo de transporte.
      - ("unavailable", None, []) → el API aún no publica el endpoint.
    """
    if status is None:
        return "offline", None, []
    if status == 200 and isinstance(body, dict) and isinstance(body.get("registry"), dict) and isinstance(body.get("rows"), list):
        registry = body.get("registry") or {}
        rows = [_parse_row(raw) for raw in body.get("rows") or [] if isinstance(raw, dict)]
        return "ok", registry.get("name"), rows
    if status == 404 and isinstance(body, dict) and ((body.get("err") or {}).get("code") == "NO_OPEN_REGISTRY"):
        return "no_registry", None, []
    return "unavailable", None, []


def build_labeled_payload(
    registry_item_id: str,
    cartons: Optional[List[Tuple[int, int]]],
    prints: int,
    operator_name: Optional[str],
    client_op_id: Optional[str] = None,
) -> dict:
    """Payload del POST labeled. `cartons=None` u [] omite los cartones (el API
    conserva los ya registrados en la fila — caso «mantener cajas actuales»).
    Un solo cartón viaja como `{carton, qty}`; varios como `{cartons: [...]}`.
    La suma de qty por cartón DEBE igualar el qty_planned de la fila (regla del
    servidor: encajar menos = surtir parcial primero, la fila se divide sola).

    `client_op_id` es la clave de idempotencia del intento: el uuid de la
    entrada en cola. El API lo guarda en `labeled.last_op_id`, de modo que un
    reintento tras timeout —cuyo request original SÍ se aplicó— recibe 200
    idempotente en vez de duplicar prints y pisar los cartones que otro
    operador reasignó mientras tanto.
    """
    payload: dict = {"registry_item_id": registry_item_id, "prints": max(0, int(prints))}
    if cartons:
        if len(cartons) == 1:
            payload["carton"] = int(cartons[0][0])
            payload["qty"] = int(cartons[0][1])
        else:
            payload["cartons"] = [{"carton": int(c), "qty": int(q)} for c, q in cartons]
    if operator_name:
        payload["operator_name"] = str(operator_name)[:60]
    if client_op_id:
        payload["client_op_id"] = str(client_op_id)
    return payload


def contrast_text_color(hex_color: str) -> str:
    """Blanco o negro según la luminancia del color de fondo (chips de cartón)."""
    try:
        value = hex_color.lstrip("#")
        r, g, b = (int(value[i : i + 2], 16) for i in (0, 2, 4))
    except (ValueError, IndexError):
        return "#000000"
    # Luminancia relativa aproximada (ITU-R BT.709)
    luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "#000000" if luminance > 150 else "#FFFFFF"


# ============================================================================
# Cola de envío del labeled — la impresión jamás espera al registro
# ============================================================================

_SETTINGS_KEY = "full_registry/pending_labeled"

# 409 TRANSITORIO: mientras el asistente de cierre corre, el API congela las
# filas y rechaza toda transición con este código. NO es un rechazo definitivo
# —si el cierre se aborta las filas se descongelan— así que la entrada se queda
# en cola y el ciclo de reintento la vuelve a mandar. Si el cierre sí termina,
# el siguiente intento recibe el 409 de registro cerrado
# (REGISTRY_NOT_OPEN / ROW_NOT_IN_OPEN_REGISTRY) y ESE se descarta por la vía
# permanente de siempre.
_CLOSING_CODE = "REGISTRY_CLOSING"

# Mensaje al operador mientras el registro está en cierre (la entrada NO se
# pierde: sigue en cola).
_CLOSING_MESSAGE = "El envío se está cerrando, se reintentará."

# Códigos de error del API que NO se reintentan (el reintento daría lo mismo):
# el mensaje se muestra y la entrada sale de la cola.
#
# OJO: la permanencia NO puede depender solo del rango 4xx. `REGISTRY_CLOSING`
# es un 409 transitorio y se excluye explícitamente (ver `_CLOSING_CODE`).
# Cualquier otro código transitorio que aparezca en el futuro debe excluirse
# igual, con nombre propio, en vez de confiar en el status.
_PERMANENT_CODES = {
    "INVALID_STATE",
    "STATE_CHANGED",
    "REGISTRY_NOT_OPEN",
    "ROW_NOT_IN_OPEN_REGISTRY",
    "NO_OPEN_REGISTRY",
    "AMBIGUOUS_REGISTRY",
}


class _DispatchRunnable(QRunnable):
    """Ejecuta el envío HTTP en el pool (fuera del hilo de UI)."""

    def __init__(self, fn):
        super().__init__()
        self._fn = fn

    @pyqtSlot()
    def run(self):
        self._fn()


class LabeledDispatcher(QObject):
    """Cola con reintentos del `POST labeled`.

    Entradas (dict serializable):
      id, inventory_id, registry_item_id (opcional), cartons ([[carton, qty]] o
      None = mantener cajas), prints, operator_name, queued_at, attempts.

    Si la entrada llega SIN `registry_item_id` (se imprimió sin conexión y no
    hubo lookup), al enviarla se resuelve primero: si el código tiene EXACTAMENTE
    una fila viva surtida/en-caja en el registro abierto se usa esa; con cero o
    varias, el envío se marca fallo permanente con instrucción de resolverlo en
    el portal (jamás se adivina).

    Señales (todas aterrizan en el hilo del dispatcher — creado en el hilo UI):
      queue_changed(int)          → pendientes en cola (badge visible).
      delivered(dict, dict)       → (entrada, body de la respuesta 200).
      failed(dict, str, bool)     → (entrada, mensaje humano, permanente).
      retry_scheduled(dict, str)  → (entrada, mensaje humano): el API rechazó
                                    con un código TRANSITORIO y la entrada
                                    sigue en cola esperando el reintento.
    """

    queue_changed = pyqtSignal(int)
    delivered = pyqtSignal(dict, dict)
    failed = pyqtSignal(dict, str, bool)
    retry_scheduled = pyqtSignal(dict, str)
    _send_finished = pyqtSignal(str, object, object)  # entry_id, status, body

    RETRY_INTERVAL_MS = 30_000

    def __init__(self, api, settings: Optional[QSettings] = None, parent: Optional[QObject] = None, threadpool: Optional[QThreadPool] = None):
        super().__init__(parent)
        self.api = api
        self.settings = settings or QSettings("Tecneu", "TecneuTagger")
        self.threadpool = threadpool or QThreadPool.globalInstance()
        self._pending: List[dict] = self._load_pending()
        self._sending = False
        self._send_finished.connect(self._on_send_finished)
        self._retry_timer = QTimer(self)
        self._retry_timer.setInterval(self.RETRY_INTERVAL_MS)
        self._retry_timer.timeout.connect(self.flush)
        if self._pending:
            self._retry_timer.start()

    # ------------------------------ API pública ------------------------------

    def pending_count(self) -> int:
        return len(self._pending)

    def enqueue(
        self,
        inventory_id: str,
        registry_item_id: Optional[str],
        cartons: Optional[List[Tuple[int, int]]],
        prints: int,
        operator_name: Optional[str],
    ) -> dict:
        entry = {
            "id": uuid.uuid4().hex,
            "inventory_id": inventory_id,
            "registry_item_id": registry_item_id,
            "cartons": [[int(c), int(q)] for c, q in cartons] if cartons else None,
            "prints": int(prints),
            "operator_name": operator_name or None,
            "attempts": 0,
        }
        self._pending.append(entry)
        self._persist()
        self.queue_changed.emit(len(self._pending))
        self.flush()
        return entry

    @pyqtSlot()
    def flush(self):
        """Intenta enviar la primera entrada pendiente (una a la vez, en orden)."""
        if self._sending or not self._pending:
            if not self._pending:
                self._retry_timer.stop()
            return
        self._sending = True
        entry = dict(self._pending[0])  # copia para el hilo del pool
        self.threadpool.start(_DispatchRunnable(lambda: self._send(entry)))

    # --------------------------- Internos (pool) -----------------------------

    def _send(self, entry: dict):
        """Corre en el pool: resuelve la fila si hace falta y hace el POST."""
        try:
            item_id = entry.get("registry_item_id")
            if not item_id:
                status, body = self.api.get_full_registry_lookup(entry["inventory_id"])
                lookup = parse_lookup_response(entry["inventory_id"], status, body)
                if lookup.is_transport_error:
                    self._send_finished.emit(entry["id"], None, None)
                    return
                if not lookup.ok:
                    self._send_finished.emit(entry["id"], lookup.status, {"err": {"msg": lookup.error_msg, "code": lookup.error_code}})
                    return
                alive = [row for row in lookup.rows if row.state in ALIVE_LABEL_STATES]
                if len(alive) != 1:
                    msg = (
                        f"El código {entry['inventory_id']} tiene {len(alive)} filas surtidas/en caja en el registro: "
                        "regístralo desde el portal (no se puede decidir sola)."
                    )
                    self._send_finished.emit(entry["id"], 409, {"err": {"msg": msg, "code": "AMBIGUOUS_ROW"}})
                    return
                item_id = alive[0].id
                entry["registry_item_id"] = item_id
            cartons = [(c, q) for c, q in entry.get("cartons") or []] or None
            payload = build_labeled_payload(
                item_id,
                cartons,
                entry.get("prints") or 0,
                entry.get("operator_name"),
                client_op_id=entry.get("id"),
            )
            status, body = self.api.post_full_registry_labeled(payload)
            self._send_finished.emit(entry["id"], status, body)
        except Exception as exc:  # jamás matar el pool por una entrada rota
            logging.exception("LabeledDispatcher._send falló")
            self._send_finished.emit(entry["id"], 0, {"err": {"msg": f"Error interno del Tagger: {exc}", "code": "INTERNAL"}})

    # ------------------------- Internos (hilo UI) ----------------------------

    @pyqtSlot(str, object, object)
    def _on_send_finished(self, entry_id: str, status, body):
        self._sending = False
        entry = next((e for e in self._pending if e["id"] == entry_id), None)
        if entry is None:
            self.flush()
            return

        if status is None:
            # Fallo de transporte: la entrada se queda en cola y se reintenta.
            self._keep_for_retry(entry)
            return

        err = (body or {}).get("err") if isinstance(body, dict) else None
        code = (err or {}).get("code") or f"HTTP_{status}"

        if status != 200 and code == _CLOSING_CODE:
            # Rechazo TRANSITORIO (asistente de cierre corriendo): la entrada NO
            # se descarta — el sello `labeled` se perdería para siempre.
            self._keep_for_retry(entry)
            self.retry_scheduled.emit(entry, _CLOSING_MESSAGE)
            return

        self._pending = [e for e in self._pending if e["id"] != entry_id]
        self._persist()
        self.queue_changed.emit(len(self._pending))

        if status == 200 and isinstance(body, dict):
            self.delivered.emit(entry, body)
        else:
            msg = (err or {}).get("msg") or f"El registro rechazó el etiquetado (error {status})."
            permanent = code in _PERMANENT_CODES or (isinstance(status, int) and 400 <= status < 500) or code in ("AMBIGUOUS_ROW", "INTERNAL")
            self.failed.emit(entry, msg, permanent)
        self.flush()

    def _keep_for_retry(self, entry: dict):
        """Deja la entrada en cola y garantiza que el ciclo de reintento corra."""
        entry["attempts"] = int(entry.get("attempts") or 0) + 1
        self._persist()
        self.queue_changed.emit(len(self._pending))
        if not self._retry_timer.isActive():
            self._retry_timer.start()

    # ------------------------------ Persistencia -----------------------------

    def _load_pending(self) -> List[dict]:
        raw = self.settings.value(_SETTINGS_KEY, "")
        if not raw:
            return []
        try:
            data = json.loads(str(raw))
            return [e for e in data if isinstance(e, dict) and e.get("id")] if isinstance(data, list) else []
        except (ValueError, TypeError):
            logging.warning("Cola de labeled corrupta en QSettings: se descarta.")
            return []

    def _persist(self):
        self.settings.setValue(_SETTINGS_KEY, json.dumps(self._pending))
