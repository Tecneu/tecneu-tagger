# global_search_window.py — F-TAGGER-POT (carril utilidades): búsqueda global
"""Ventana «Buscar publicaciones» (Ctrl+B).

Busca por título, SKU o código cuando la etiqueta física no está a la mano.
Doble clic (o Enter) en un resultado manda su inventory_id a la ventana
principal y dispara la búsqueda normal.

Consume el endpoint PROPUESTO GET /mercadolibre/items/service/search:
mientras el API no lo publique, la ventana lo explica sin romper nada.
"""
from typing import Any, List, Optional, Tuple

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

__all__ = ["GlobalSearchWindow", "parse_search_response"]

_STATUS_LABELS = {"active": "Activa", "paused": "Pausada", "closed": "Cerrada", "under_review": "En revisión", "inactive": "Inactiva"}


def parse_search_response(status: Optional[int], body: Optional[Any]) -> Tuple[str, List[dict]]:
    """(estado, items) del endpoint propuesto: ok / offline / unavailable."""
    if status is None:
        return "offline", []
    if status == 200 and isinstance(body, dict) and isinstance(body.get("items"), list):
        items = [item for item in body["items"] if isinstance(item, dict)]
        return "ok", items
    return "unavailable", []


class GlobalSearchWindow(QWidget):
    exempt_global_shortcuts = True

    code_activated = pyqtSignal(str)  # doble clic/Enter → buscar este código
    search_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Tecneu Tagger — Buscar publicaciones")
        self.resize(720, 360)
        self._items: List[dict] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        search_row = QHBoxLayout()
        self.query_edit = QLineEdit()
        self.query_edit.setPlaceholderText("Título, SKU o código de la publicación…")
        self.query_edit.returnPressed.connect(self._on_search_clicked)
        search_row.addWidget(self.query_edit, stretch=1)
        self.search_button = QPushButton("Buscar")
        self.search_button.clicked.connect(self._on_search_clicked)
        search_row.addWidget(self.search_button)
        layout.addLayout(search_row)

        self.message_label = QLabel("Escribe al menos 2 caracteres y presiona Enter.")
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet("color: #666; font-size: 9pt;")
        layout.addWidget(self.message_label)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["Código", "Título", "Variante / SKU", "Estado"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        self.table.setColumnWidth(0, 95)
        self.table.setColumnWidth(1, 330)
        self.table.setColumnWidth(2, 150)
        header.setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table)

        hint = QLabel("Doble clic en un resultado para cargar su etiqueta en la ventana principal.")
        hint.setStyleSheet("color: #888; font-size: 8pt;")
        layout.addWidget(hint)

    # ------------------------------------------------------------------

    def _on_search_clicked(self):
        query = self.query_edit.text().strip()
        if len(query) < 2:
            self.message_label.setText("Escribe al menos 2 caracteres para buscar.")
            return
        self.message_label.setText("Buscando…")
        self.search_button.setEnabled(False)
        self.search_requested.emit(query)

    def set_result(self, outcome: str, items: List[dict]):
        self.search_button.setEnabled(True)
        self._items = items if outcome == "ok" else []
        self.table.setRowCount(0)
        if outcome == "ok":
            for item in self._items:
                index = self.table.rowCount()
                self.table.insertRow(index)
                variant = str(item.get("variation_label") or "")
                sku = str(item.get("sku") or "")
                variant_sku = " · ".join(part for part in (variant, sku) if part) or "—"
                values = [
                    str(item.get("inventory_id") or "—"),
                    str(item.get("title") or "—"),
                    variant_sku,
                    _STATUS_LABELS.get(str(item.get("status") or ""), str(item.get("status") or "—")),
                ]
                for col, value in enumerate(values):
                    cell = QTableWidgetItem(value)
                    if col == 0:
                        cell.setTextAlignment(Qt.AlignCenter)
                    self.table.setItem(index, col, cell)
            found = len(self._items)
            self.message_label.setText(f"{found} resultado{'s' if found != 1 else ''}." if found else "Sin resultados para esa búsqueda.")
        elif outcome == "offline":
            self.message_label.setText("Sin conexión con el API — vuelve a intentar cuando regrese la red.")
        else:  # unavailable
            self.message_label.setText(
                "El servidor aún no publica la búsqueda global (contrato propuesto F-TAGGER-POT). "
                "Mientras tanto puedes escanear el código o pegarlo en la ventana principal."
            )

    def _on_double_click(self, item):
        code_item = self.table.item(item.row(), 0)
        if code_item and code_item.text() and code_item.text() != "—":
            self.code_activated.emit(code_item.text())

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
            self.query_edit.setFocus()
            self.query_edit.selectAll()
