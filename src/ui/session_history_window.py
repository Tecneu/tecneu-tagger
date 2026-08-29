# session_history_window.py — F-FULL-OPS (W3 · F-TAGGER): historial local de impresiones
from datetime import datetime
from typing import Dict, Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtGui import QColor
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from config import log_dir
from utils import to_csv_text

__all__ = ["SessionHistoryWindow"]

_MAX_ROWS = 300


class SessionHistoryWindow(QWidget):
    """Historial LOCAL de la sesión: qué se imprimió, cuándo, cuántas copias y
    cómo quedó el envío al registro Full (registrado / en cola / omitido /
    rechazado). Solo memoria de la sesión — el histórico duro vive en el
    registro del portal. Se abre/cierra con Ctrl+J.

    F-TAGGER-POT: doble clic en un renglón re-carga esa etiqueta en la ventana
    principal (reimpresión sin re-escanear) y la actividad se exporta a CSV.
    """

    # Doble clic en un renglón → (zpl, copias): la ventana principal lo carga.
    reprint_requested = pyqtSignal(str, int)

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Tecneu Tagger — Historial de la sesión")
        self.resize(760, 320)
        self._row_by_entry: Dict[str, int] = {}
        self._data_by_entry: Dict[str, dict] = {}
        self._counter = 0

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        top_row = QHBoxLayout()
        hint = QLabel(
            "Impresiones de esta sesión (se limpia al cerrar la app). Doble clic en un renglón para volver a cargar esa etiqueta. "
            "El estado «Registro» refleja el envío al registro Full."
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #666; font-size: 9pt;")
        top_row.addWidget(hint, stretch=1)
        self.export_button = QPushButton("Exportar CSV…")
        self.export_button.clicked.connect(self._export_csv)
        top_row.addWidget(self.export_button, alignment=Qt.AlignTop)
        layout.addLayout(top_row)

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
        self.table.itemDoubleClicked.connect(self._on_double_click)
        layout.addWidget(self.table)

    # ------------------------------------------------------------------

    def add_entry(self, code: Optional[str], title: Optional[str], copies: int, zpl: Optional[str] = None) -> str:
        """Registra una impresión y devuelve el id del renglón (para actualizar
        el estado del registro después)."""
        self._counter += 1
        entry_id = f"h{self._counter}"

        row = self.table.rowCount()
        self.table.insertRow(row)
        self._row_by_entry[entry_id] = row
        self._data_by_entry[entry_id] = {"zpl": zpl, "copies": int(copies)}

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
            self._data_by_entry = {k: v for k, v in self._data_by_entry.items() if k in self._row_by_entry}

    def _on_double_click(self, item):
        row = item.row()
        entry_id = next((eid for eid, r in self._row_by_entry.items() if r == row), None)
        data = self._data_by_entry.get(entry_id or "")
        if data and data.get("zpl"):
            self.reprint_requested.emit(str(data["zpl"]), int(data.get("copies") or 0))

    def _export_csv(self):
        if self.table.rowCount() == 0:
            QMessageBox.information(self, "Exportar actividad", "Aún no hay impresiones en esta sesión.")
            return
        default_name = f"{log_dir}\\actividad-tagger-{datetime.now().strftime('%Y%m%d-%H%M%S')}.csv"
        path, _selected = QFileDialog.getSaveFileName(self, "Exportar actividad de la sesión", default_name, "CSV (*.csv)")
        if not path:
            return
        headers = [self.table.horizontalHeaderItem(col).text() for col in range(self.table.columnCount())]
        rows = []
        for row in range(self.table.rowCount()):
            rows.append([(self.table.item(row, col).text() if self.table.item(row, col) else "") for col in range(self.table.columnCount())])
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                f.write(to_csv_text(headers, rows))
        except OSError as exc:
            QMessageBox.warning(self, "Exportar actividad", f"No se pudo guardar el archivo: {exc}")
            return
        QMessageBox.information(self, "Exportar actividad", f"Actividad exportada a:\n{path}")

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
