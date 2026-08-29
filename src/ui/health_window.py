# health_window.py — F-TAGGER-POT (carril diagnóstico): Estado del sistema
"""Ventana «Estado del sistema» (Ctrl+D): panel de salud + visor de bitácora.

- Pestaña Salud: filas del último self-test (API, credencial, impresora, cola
  de etiquetados, versión) con botón para re-ejecutarlo al momento.
- Pestaña Bitácora: los últimos eventos de la bitácora interna en vivo, con
  filtro por nivel, exportación a archivo y acceso a la carpeta de bitácoras.
"""
import logging
import os
from datetime import datetime
from typing import Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPlainTextEdit, QPushButton, QTabWidget, QVBoxLayout, QWidget

from config import log_dir
from diagnostics import LEVEL_ERROR, LEVEL_OK, LEVEL_WARN, HealthReport, LogBuffer

__all__ = ["HealthWindow"]

_LEVEL_DOT = {LEVEL_OK: "#28A745", LEVEL_WARN: "#F27405", LEVEL_ERROR: "#BD2A2E"}

# Filtro de nivel del visor: etiqueta visible → nivel mínimo de logging.
_LOG_FILTERS = [("Todo", logging.DEBUG), ("Info y más", logging.INFO), ("Advertencias y errores", logging.WARNING), ("Solo errores", logging.ERROR)]

_MAX_VIEWER_BLOCKS = 3500  # tope de líneas del visor (el archivo guarda todo)


class HealthWindow(QWidget):
    """Estado del sistema. No modal, nunca toca el hilo de impresión."""

    # El orquestador de atajos globales no debe actuar mientras esta ventana
    # está activa (aquí Space/flechas son navegación normal, no pausa).
    exempt_global_shortcuts = True

    selftest_requested = pyqtSignal()

    def __init__(self, log_buffer: Optional[LogBuffer], parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Tecneu Tagger — Estado del sistema")
        self.resize(680, 430)
        self.log_buffer = log_buffer
        self._live_paused = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)

        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)

        # ------------------------- Pestaña Salud -------------------------
        health_tab = QWidget()
        health_layout = QVBoxLayout(health_tab)
        health_layout.setSpacing(8)

        self.checked_label = QLabel("Aún sin self-test.")
        self.checked_label.setStyleSheet("color: #666; font-size: 9pt;")
        health_layout.addWidget(self.checked_label)

        self.items_grid = QGridLayout()
        self.items_grid.setHorizontalSpacing(10)
        self.items_grid.setVerticalSpacing(6)
        grid_holder = QWidget()
        grid_holder.setLayout(self.items_grid)
        health_layout.addWidget(grid_holder)
        health_layout.addStretch(1)

        buttons_row = QHBoxLayout()
        self.selftest_button = QPushButton("Ejecutar self-test ahora")
        self.selftest_button.clicked.connect(self._on_selftest_clicked)
        buttons_row.addWidget(self.selftest_button)
        buttons_row.addStretch(1)
        health_layout.addLayout(buttons_row)

        self.tabs.addTab(health_tab, "Salud")

        # ----------------------- Pestaña Bitácora ------------------------
        log_tab = QWidget()
        log_layout = QVBoxLayout(log_tab)
        log_layout.setSpacing(6)

        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Mostrar:"))
        self.level_combo = QComboBox()
        for label, _level in _LOG_FILTERS:
            self.level_combo.addItem(label)
        self.level_combo.currentIndexChanged.connect(self._reload_log_view)
        filter_row.addWidget(self.level_combo)
        filter_row.addStretch(1)

        self.export_button = QPushButton("Exportar bitácora…")
        self.export_button.clicked.connect(self._export_log)
        filter_row.addWidget(self.export_button)

        self.open_folder_button = QPushButton("Abrir carpeta de bitácoras")
        self.open_folder_button.clicked.connect(self._open_log_folder)
        filter_row.addWidget(self.open_folder_button)
        log_layout.addLayout(filter_row)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(_MAX_VIEWER_BLOCKS)
        self.log_view.setStyleSheet("font-family: Consolas, monospace; font-size: 9pt;")
        log_layout.addWidget(self.log_view)

        hint = QLabel(f"La bitácora completa se guarda en {os.path.join(log_dir, 'app.log')}")
        hint.setStyleSheet("color: #888; font-size: 8pt;")
        hint.setWordWrap(True)
        log_layout.addWidget(hint)

        self.tabs.addTab(log_tab, "Bitácora")

        if self.log_buffer is not None:
            self.log_buffer.notifier.record_added.connect(self._on_record_added)
        self._reload_log_view()

    # ------------------------------------------------------------------

    def set_report(self, report: HealthReport):
        """Pinta el reporte del último chequeo (llega del worker, hilo UI)."""
        while self.items_grid.count():
            child = self.items_grid.takeAt(0)
            if child.widget():
                child.widget().deleteLater()

        for row, item in enumerate(report.items):
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {_LEVEL_DOT.get(item.level, '#888')}; font-size: 12pt;")
            dot.setFixedWidth(16)
            title = QLabel(item.title)
            title.setStyleSheet("font-weight: bold; font-size: 9pt;")
            detail = QLabel(item.detail)
            detail.setWordWrap(True)
            detail.setStyleSheet("font-size: 9pt; color: #333;")
            self.items_grid.addWidget(dot, row, 0, alignment=Qt.AlignTop)
            self.items_grid.addWidget(title, row, 1, alignment=Qt.AlignTop)
            self.items_grid.addWidget(detail, row, 2)
        self.items_grid.setColumnStretch(2, 1)

        stamp = report.checked_at.strftime("%H:%M:%S") if report.checked_at else "—"
        problems = len(report.problems)
        summary = "todo en orden" if problems == 0 else f"{problems} punto{'s' if problems != 1 else ''} por revisar"
        self.checked_label.setText(f"Último chequeo: {stamp} — {summary}. Se repite solo cada minuto.")
        self.selftest_button.setEnabled(True)

    def _on_selftest_clicked(self):
        self.selftest_button.setEnabled(False)
        self.checked_label.setText("Ejecutando self-test…")
        self.selftest_requested.emit()

    # ------------------------------------------------------------------

    def _current_min_level(self) -> int:
        index = self.level_combo.currentIndex()
        return _LOG_FILTERS[index][1] if 0 <= index < len(_LOG_FILTERS) else logging.DEBUG

    def _reload_log_view(self):
        if self.log_buffer is None:
            self.log_view.setPlainText("Bitácora interna no disponible.")
            return
        self.log_view.setPlainText("\n".join(self.log_buffer.lines(self._current_min_level())))
        self.log_view.verticalScrollBar().setValue(self.log_view.verticalScrollBar().maximum())

    def _on_record_added(self, line: str):
        # Solo appendear si la ventana está visible y el filtro lo admite: el
        # buffer guarda todo y un reload al abrir repinta completo.
        if not self.isVisible():
            return
        if self._current_min_level() > logging.DEBUG:
            self._reload_log_view()
            return
        self.log_view.appendPlainText(line)

    def showEvent(self, event):
        self._reload_log_view()
        super().showEvent(event)

    def _export_log(self):
        if self.log_buffer is None:
            return
        default_name = os.path.join(log_dir, f"bitacora-tagger-{datetime.now().strftime('%Y%m%d-%H%M%S')}.txt")
        path, _selected = QFileDialog.getSaveFileName(self, "Exportar bitácora", default_name, "Texto (*.txt)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(self.log_buffer.lines(self._current_min_level())))
        except OSError as exc:
            QMessageBox.warning(self, "Exportar bitácora", f"No se pudo guardar el archivo: {exc}")
            return
        QMessageBox.information(self, "Exportar bitácora", f"Bitácora exportada a:\n{path}")

    def _open_log_folder(self):
        try:
            os.startfile(log_dir)  # noqa: S606 — abrir carpeta local es intencional
        except OSError as exc:
            QMessageBox.warning(self, "Bitácoras", f"No se pudo abrir la carpeta: {exc}")

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
