# pending_rows_window.py — F-TAGGER-POT (carril utilidades): pendientes del registro
"""Ventana «Pendientes del registro» (Ctrl+P): la precarga de la cola.

Lista las filas del registro Full abierto que aún no se etiquetan, para
trabajarlas en orden sin ir al portal: doble clic en una fila y el código se
busca en la ventana principal, listo para imprimir.

Consume el endpoint PROPUESTO GET /service/pending: mientras el API no lo
publique, la ventana lo explica sin romper nada (degradación sin ruido).
"""
from typing import List

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from full_registry import RegistryRow

__all__ = ["PendingRowsWindow"]

_STATE_COLORS = {"pending": "#B26A00", "picked": "#0E5FA4", "boxed": "#28A745"}


class PendingRowsWindow(QWidget):
    exempt_global_shortcuts = True

    code_activated = pyqtSignal(str)  # doble clic → buscar este código
    refresh_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Tecneu Tagger — Pendientes del registro")
        self.resize(760, 380)
        self._rows: List[RegistryRow] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        top_row = QHBoxLayout()
        self.header_label = QLabel("Pendientes del registro Full abierto")
        self.header_label.setStyleSheet("font-weight: bold; font-size: 10pt;")
        top_row.addWidget(self.header_label, stretch=1)
        self.refresh_button = QPushButton("Actualizar")
        self.refresh_button.clicked.connect(self._on_refresh_clicked)
        top_row.addWidget(self.refresh_button)
        layout.addLayout(top_row)

        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filtrar por código o producto…")
        self.filter_edit.textChanged.connect(self._apply_filter)
        layout.addWidget(self.filter_edit)

        self.message_label = QLabel("")
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet("color: #666; font-size: 9pt;")
        layout.addWidget(self.message_label)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Fila", "Código", "Producto", "Por enviar", "Estado", "Surtió"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        self.table.setColumnWidth(0, 50)
        self.table.setColumnWidth(1, 95)
        self.table.setColumnWidth(2, 280)
        self.table.setColumnWidth(3, 75)
        self.table.setColumnWidth(4, 110)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        self.table.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table)

        hint = QLabel("Doble clic en una fila para buscar su código y dejarlo listo para imprimir.")
        hint.setStyleSheet("color: #888; font-size: 8pt;")
        layout.addWidget(hint)

    # ------------------------------------------------------------------

    def show_loading(self):
        self.message_label.setText("Consultando el registro…")
        self.refresh_button.setEnabled(False)

    def set_result(self, outcome: str, registry_name, rows: List[RegistryRow]):
        self.refresh_button.setEnabled(True)
        if outcome == "ok":
            self._rows = sorted(rows, key=lambda row: (row.position or 10**9, row.line_no))
            name = registry_name or "Registro abierto"
            self.header_label.setText(f"Pendientes de etiquetar · {name}")
            self.message_label.setText("" if self._rows else "No queda ninguna fila pendiente de etiquetar. 🎉")
            self._apply_filter()
            return
        self._rows = []
        self._apply_filter()
        if outcome == "no_registry":
            self.message_label.setText("No hay ningún registro de envío abierto ahora.")
        elif outcome == "offline":
            self.message_label.setText("Sin conexión con el registro — vuelve a intentar cuando regrese la red.")
        else:  # unavailable
            self.message_label.setText(
                "El servidor aún no publica la lista de pendientes (contrato propuesto F-TAGGER-POT). "
                "La ventana quedará lista en cuanto el API se actualice."
            )

    # ------------------------------------------------------------------

    def _visible_rows(self) -> List[RegistryRow]:
        needle = self.filter_edit.text().strip().lower()
        if not needle:
            return self._rows
        return [row for row in self._rows if needle in (row.inventory_id or "").lower() or needle in (row.title or "").lower()]

    def _apply_filter(self):
        rows = self._visible_rows()
        self.table.setRowCount(0)
        for row in rows:
            index = self.table.rowCount()
            self.table.insertRow(index)
            values = [
                str(row.position or "?"),
                row.inventory_id or "—",
                row.title or "—",
                str(row.qty_planned),
                row.state_label,
                row.picked_by_name or "—",
            ]
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                if col in (0, 1, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                if col == 4:
                    item.setForeground(QColor(_STATE_COLORS.get(row.state, "#444444")))
                self.table.setItem(index, col, item)
        total = len(self._rows)
        if total:
            shown = len(rows)
            suffix = f" ({shown} visibles con el filtro)" if shown != total else ""
            self.header_label.setToolTip(f"{total} filas pendientes{suffix}")

    def _on_double_click(self, item):
        row_index = item.row()
        code_item = self.table.item(row_index, 1)
        if code_item and code_item.text() and code_item.text() != "—":
            self.code_activated.emit(code_item.text())

    def _on_refresh_clicked(self):
        self.refresh_requested.emit()

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
            self.refresh_requested.emit()
