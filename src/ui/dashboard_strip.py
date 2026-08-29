# dashboard_strip.py — F-TAGGER-POT: franja de salud e indicadores
"""Franja SIEMPRE visible al pie de la ventana principal.

Línea de salud: semáforo del último self-test (API + impresora + cola) y
versión. Línea de indicadores: productividad de la sesión y progreso del
registro Full abierto. Clic en cualquier parte abre «Estado del sistema».
"""
from typing import Optional

from PyQt5.QtCore import Qt, pyqtSignal
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from diagnostics import LEVEL_ERROR, LEVEL_OK, LEVEL_WARN, HealthReport

__all__ = ["DashboardStrip"]

_LEVEL_COLOR = {LEVEL_OK: "#28A745", LEVEL_WARN: "#F27405", LEVEL_ERROR: "#BD2A2E"}


class DashboardStrip(QFrame):
    diagnostics_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("dashboardStrip")
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("Abrir el estado del sistema (Ctrl+D)")
        self.setStyleSheet(
            """
            QFrame#dashboardStrip { background-color: #F7F7F9; border: 1px solid #DDDDE3; border-radius: 6px; }
            QLabel { background-color: transparent; border: none; font-size: 8pt; color: #444; }
            """
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 3, 10, 3)
        layout.setSpacing(1)

        health_row = QHBoxLayout()
        health_row.setSpacing(6)
        self.health_dot = QLabel("●")
        self.health_dot.setStyleSheet("color: #999; font-size: 10pt;")
        health_row.addWidget(self.health_dot)
        self.health_label = QLabel("Self-test en curso…")
        health_row.addWidget(self.health_label, stretch=1)
        self.shortcut_hint = QLabel("Diagnóstico: Ctrl+D · Atajos: F1")
        self.shortcut_hint.setStyleSheet("color: #999;")
        health_row.addWidget(self.shortcut_hint)
        layout.addLayout(health_row)

        metrics_row = QHBoxLayout()
        metrics_row.setSpacing(6)
        self.metrics_label = QLabel("Sesión: 0 etiquetas")
        metrics_row.addWidget(self.metrics_label, stretch=1)
        self.registry_label = QLabel("")
        self.registry_label.setStyleSheet("color: #0E5FA4;")
        metrics_row.addWidget(self.registry_label)
        layout.addLayout(metrics_row)

    # ------------------------------------------------------------------

    def set_report(self, report: HealthReport):
        color = _LEVEL_COLOR.get(report.level, "#999")
        self.health_dot.setStyleSheet(f"color: {color}; font-size: 10pt;")
        problems = report.problems
        if not problems:
            api = next((item for item in report.items if item.key == "api"), None)
            printer = next((item for item in report.items if item.key == "printer"), None)
            parts = []
            if api:
                parts.append(api.detail.split(" · ")[0] + (f" · {api.detail.split(' · ')[1]}" if " · " in api.detail else ""))
            if printer:
                parts.append(printer.detail.rstrip("."))
            self.health_label.setText("  |  ".join(parts) or "Todo en orden")
            self.health_label.setStyleSheet("color: #444;")
        else:
            worst = problems[0]
            extra = f" (+{len(problems) - 1} más)" if len(problems) > 1 else ""
            self.health_label.setText(f"{worst.title}: {worst.detail}{extra}")
            self.health_label.setStyleSheet(f"color: {color}; font-weight: bold;")

    def set_metrics_text(self, text: str):
        self.metrics_label.setText(text)

    def set_registry_text(self, text: str, tooltip: Optional[str] = None):
        self.registry_label.setText(text)
        self.registry_label.setToolTip(tooltip or text)

    def mousePressEvent(self, event):
        self.diagnostics_requested.emit()
        super().mousePressEvent(event)
