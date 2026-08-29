# full_registry_panel.py — F-FULL-OPS (W3 · F-TAGGER): plan del registro al escanear
from typing import Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from full_registry import RegistryLookup, RegistryRow, contrast_text_color

__all__ = ["FullRegistryPanel", "make_carton_chip"]


def make_carton_chip(carton: int, qty: Optional[int], color_hex: Optional[str], parent: Optional[QWidget] = None) -> QLabel:
    """Chip «Cartón N (xQ)» pintado con el color REAL del catálogo (número y
    color en todas las superficies — regla del diseño §4C)."""
    color = color_hex or "#BFBFBF"
    text = f"Cartón {carton}" + (f" · {qty} u." if qty else "")
    chip = QLabel(text, parent)
    chip.setAlignment(Qt.AlignCenter)
    chip.setStyleSheet(
        f"background-color: {color}; color: {contrast_text_color(color)};"
        " border-radius: 9px; padding: 2px 8px; font-size: 8pt; font-weight: bold; border: 1px solid rgba(0,0,0,60);"
    )
    return chip


class FullRegistryPanel(QFrame):
    """Franja del registro Full para el código escaneado.

    Muestra si el código está en el registro ABIERTO: nombre del registro, la(s)
    fila(s) con su plan (cantidad, estado, quién surtió, cartones asignados con
    color), selector de fila cuando hay varias y errores en lenguaje humano.
    La fila seleccionada aquí es la que usa el diálogo de cartón al imprimir.
    """

    row_selected = pyqtSignal(object)  # RegistryRow | None
    retry_requested = pyqtSignal(str)  # inventory_id

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("fullRegistryPanel")
        self._lookup: Optional[RegistryLookup] = None
        self._base_style = (
            "QFrame#fullRegistryPanel {background-color: %s; border: 1px solid %s; border-radius: 6px;}"
            " QLabel {background-color: transparent; border: none;}"
        )
        self.setStyleSheet(self._base_style % ("#F3F6F3", "#C6D8C6"))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(3)

        header_row = QHBoxLayout()
        header_row.setSpacing(6)
        self.header_label = QLabel()
        self.header_label.setStyleSheet("font-weight: bold; font-size: 9pt; color: #1a1a1a;")
        self.header_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        header_row.addWidget(self.header_label, stretch=1)

        self.row_selector = QComboBox()
        self.row_selector.setMinimumWidth(210)
        self.row_selector.currentIndexChanged.connect(self._on_row_index_changed)
        self.row_selector.hide()
        header_row.addWidget(self.row_selector)

        self.retry_button = QPushButton("Reintentar")
        self.retry_button.setFixedHeight(22)
        self.retry_button.setStyleSheet("QPushButton {padding: 1px 10px; font-size: 8pt;}")
        self.retry_button.clicked.connect(self._on_retry_clicked)
        self.retry_button.hide()
        header_row.addWidget(self.retry_button)
        layout.addLayout(header_row)

        detail_row = QHBoxLayout()
        detail_row.setSpacing(6)
        self.detail_label = QLabel()
        self.detail_label.setWordWrap(True)
        self.detail_label.setStyleSheet("color: #333; font-size: 9pt;")
        detail_row.addWidget(self.detail_label, stretch=1)

        self.chips_container = QWidget()
        self.chips_layout = QHBoxLayout(self.chips_container)
        self.chips_layout.setContentsMargins(0, 0, 0, 0)
        self.chips_layout.setSpacing(4)
        detail_row.addWidget(self.chips_container, alignment=Qt.AlignRight | Qt.AlignVCenter)
        layout.addLayout(detail_row)

        self.hide()

    # ------------------------------------------------------------------

    def clear(self):
        self._lookup = None
        self.row_selector.blockSignals(True)
        self.row_selector.clear()
        self.row_selector.blockSignals(False)
        self.row_selector.hide()
        self.retry_button.hide()
        self._clear_chips()
        self.hide()
        self.row_selected.emit(None)

    def show_loading(self, inventory_id: str):
        self._lookup = None
        self._set_tone("info")
        self.header_label.setText(f"Registro Full · consultando {inventory_id}…")
        self.detail_label.setText("")
        self.row_selector.hide()
        self.retry_button.hide()
        self._clear_chips()
        self.show()

    def _visible_rows(self):
        """Filas que se muestran: las vivas. Las `removed` (sacadas del envío)
        no entran al selector — solo confundirían al operador."""
        if not self._lookup:
            return []
        return [row for row in self._lookup.rows if row.state != "removed"]

    def selected_row(self) -> Optional[RegistryRow]:
        rows = self._visible_rows()
        if not rows:
            return None
        if len(rows) == 1:
            return rows[0]
        index = self.row_selector.currentIndex()
        if 0 <= index < len(rows):
            return rows[index]
        return rows[0]

    def lookup(self) -> Optional[RegistryLookup]:
        return self._lookup

    def set_lookup(self, lookup: RegistryLookup):
        # F-TAGGER-POT — el refresco silencioso (polling) no debe patear la
        # fila que el operador ya eligió: se conserva por id si sigue viva.
        previous_row = self.selected_row() if (self._lookup and self._lookup.inventory_id == lookup.inventory_id) else None
        self._lookup = lookup
        self._clear_chips()
        self.retry_button.hide()
        self.row_selector.hide()

        if not lookup.ok:
            if lookup.is_transport_error:
                self._set_tone("warn")
                self.header_label.setText("Registro Full · sin conexión")
                self.detail_label.setText("No se pudo consultar el registro (la impresión NO se bloquea). Reintenta o revisa la red.")
                self.retry_button.show()
            elif lookup.error_code == "NO_OPEN_REGISTRY":
                self._set_tone("muted")
                self.header_label.setText("Registro Full")
                self.detail_label.setText("No hay ningún registro de envío abierto ahora.")
            else:
                self._set_tone("error")
                self.header_label.setText("Registro Full · error")
                self.detail_label.setText(lookup.error_msg or "Error al consultar el registro.")
                self.retry_button.show()
            self.show()
            self.row_selected.emit(None)
            return

        name = lookup.registry_name or "Registro abierto"
        rows = self._visible_rows()
        if not rows:
            self._set_tone("muted")
            self.header_label.setText(f"Registro Full · {name}")
            if lookup.rows:
                removed = len(lookup.rows)
                self.detail_label.setText(
                    f"La{'s' if removed != 1 else ''} {removed if removed != 1 else ''} línea{'s' if removed != 1 else ''} de {lookup.inventory_id} "
                    "está(n) SACADA(S) del envío (se imprime normal, sin marcar nada)."
                )
            else:
                self.detail_label.setText(f"El código {lookup.inventory_id} NO está en este registro (se imprime normal, sin marcar nada).")
            self.show()
            self.row_selected.emit(None)
            return

        self._set_tone("ok")
        rows_note = "" if len(rows) == 1 else f" · {len(rows)} filas de este código"
        self.header_label.setText(f"Registro Full · {name}{rows_note}")

        if len(rows) > 1:
            self.row_selector.blockSignals(True)
            self.row_selector.clear()
            for row in rows:
                self.row_selector.addItem(f"Fila #{row.position or '?'} · {row.qty_planned} u. · {row.state_label}")
            self.row_selector.blockSignals(False)
            # Preselección útil: la fila ya elegida si sigue viva; si no, la
            # primera donde etiquetar aplica.
            default_index = next((i for i, row in enumerate(rows) if row.can_label), 0)
            if previous_row is not None:
                kept_index = next((i for i, row in enumerate(rows) if row.id == previous_row.id), None)
                if kept_index is not None:
                    default_index = kept_index
            self.row_selector.setCurrentIndex(default_index)
            self.row_selector.show()

        self._render_selected_row()
        self.show()
        self.row_selected.emit(self.selected_row())

    # ------------------------------------------------------------------

    def _render_selected_row(self):
        row = self.selected_row()
        self._clear_chips()
        if not row or not self._lookup:
            self.detail_label.setText("")
            return
        parts = [f"Fila #{row.position or '?'}", f"<b>{row.qty_planned}</b> por enviar", f"<b>{row.state_label}</b>"]
        if row.picked_by_name:
            picker = f"Surtió {row.picked_by_name}"
            if row.picking_box_number:
                picker += f" (caja picking {row.picking_box_number})"
            parts.append(picker)
        if row.labeled_prints:
            parts.append(f"{row.labeled_prints} impresiones previas")
        if row.open_issues:
            parts.append(f"⚠ {row.open_issues} problema{'s' if row.open_issues != 1 else ''} abierto{'s' if row.open_issues != 1 else ''}")
        self.detail_label.setText(" · ".join(parts))

        for carton, qty in row.boxes:
            color = self._lookup.color_of(carton)
            self.chips_layout.addWidget(make_carton_chip(carton, qty, color.color if color else None, self.chips_container))
        if not row.boxes:
            suggested = self._lookup.suggested_carton(row)
            if suggested:
                color = self._lookup.color_of(suggested)
                hint = make_carton_chip(suggested, None, color.color if color else None, self.chips_container)
                hint.setText(f"Sugerido: cartón {suggested}")
                self.chips_layout.addWidget(hint)

    def _on_row_index_changed(self, _index: int):
        if self._visible_rows():
            self._render_selected_row()
            self.row_selected.emit(self.selected_row())

    def _on_retry_clicked(self):
        if self._lookup:
            self.retry_requested.emit(self._lookup.inventory_id)

    def _clear_chips(self):
        while self.chips_layout.count():
            child = self.chips_layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

    def _set_tone(self, tone: str):
        palette = {
            "ok": ("#F1F8F1", "#9CC79C"),
            "info": ("#F4F8FC", "#C9DCEE"),
            "warn": ("#FDF6EC", "#EACB8F"),
            "error": ("#FCF0F0", "#E3A6A6"),
            "muted": ("#F5F5F5", "#D5D5D5"),
        }.get(tone, ("#F5F5F5", "#D5D5D5"))
        self.setStyleSheet(self._base_style % palette)
