# session_history_window.py — F-FULL-OPS (W3 · F-TAGGER): historial local de impresiones
from datetime import datetime
from typing import Dict, Optional

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import QAbstractItemView, QHeaderView, QLabel, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

__all__ = ["SessionHistoryWindow"]

_MAX_ROWS = 300


class SessionHistoryWindow(QWidget):
    """Historial LOCAL de la sesión: qué se imprimió, cuándo, cuántas copias y
    cómo quedó el envío al registro Full (registrado / en cola / omitido /
    rechazado). Solo memoria de la sesión — el histórico duro vive en el
    registro del portal. Se abre/cierra con Ctrl+J."""

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Tecneu Tagger — Historial de la sesión")
        self.resize(760, 320)
        self._row_by_entry: Dict[str, int] = {}
        self._counter = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        hint = QLabel("Impresiones de esta sesión (se limpia al cerrar la app). El estado «Registro» refleja el envío al registro Full.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666; font-size: 9pt;")
        layout.addWidget(hint)

        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Hora", "Código", "Producto", "Copias", "Cartones", "Registro"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.Interactive)
        self.table.setColumnWidth(0, 60)
        self.table.setColumnWidth(1, 95)
        self.table.setColumnWidth(2, 230)
        self.table.setColumnWidth(3, 55)
        self.table.setColumnWidth(4, 120)
        header.setSectionResizeMode(5, QHeaderView.Stretch)
        layout.addWidget(self.table)

    # ------------------------------------------------------------------

    def add_entry(self, code: Optional[str], title: Optional[str], copies: int) -> str:
        """Registra una impresión y devuelve el id del renglón (para actualizar
        el estado del registro después)."""
        self._counter += 1
        entry_id = f"h{self._counter}"

        row = self.table.rowCount()
        self.table.insertRow(row)
        self._row_by_entry[entry_id] = row

        values = [datetime.now().strftime("%H:%M:%S"), code or "—", title or "—", str(copies), "—", "—"]
        for col, value in enumerate(values):
            item = QTableWidgetItem(value)
            if col in (0, 1, 3):
                item.setTextAlignment(Qt.AlignCenter)
            self.table.setItem(row, col, item)

        self.table.scrollToBottom()
        self._trim()
        return entry_id

    def set_cartons(self, entry_id: str, cartons_text: str):
        self._set_cell(entry_id, 4, cartons_text)

    def set_registry_status(self, entry_id: str, text: str, color: str = "#444444"):
        row = self._row_by_entry.get(entry_id)
        if row is None:
            return
        item = QTableWidgetItem(text)
        item.setForeground(QColor(color))
        self.table.setItem(row, 5, item)

    # ------------------------------------------------------------------

    def _set_cell(self, entry_id: str, col: int, text: str):
        row = self._row_by_entry.get(entry_id)
        if row is not None:
            self.table.setItem(row, col, QTableWidgetItem(text))

    def _trim(self):
        while self.table.rowCount() > _MAX_ROWS:
            self.table.removeRow(0)
            self._row_by_entry = {k: v - 1 for k, v in self._row_by_entry.items() if v > 0}

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
