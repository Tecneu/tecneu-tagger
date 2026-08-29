# shortcuts_dialog.py — F-TAGGER-POT (carril utilidades): atajos documentados
"""Ventana de atajos de teclado (F1): la referencia viva de la app.

Un atajo que nadie conoce no existe — esta tabla es la documentación EN la UI.
"""
from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QGridLayout, QLabel, QVBoxLayout, QWidget

__all__ = ["ShortcutsDialog"]

_SECTIONS = [
    (
        "Búsqueda e impresión",
        [
            ("Ctrl+F", "Ir a la barra de búsqueda (listo para escanear)"),
            ("Enter / pegar", "Buscar el código y cargar su etiqueta"),
            ("Espacio", "Pausar o reanudar la impresión"),
            ("Supr", "Detener la impresión"),
            ("↑ / ↓", "Subir o bajar el número de copias"),
            ("← / →", "Ajustar la velocidad de impresión"),
            ("Ctrl+R", "Reimprimir lo último impreso"),
        ],
    ),
    (
        "Ventanas",
        [
            ("Ctrl+J", "Historial de impresiones de la sesión"),
            ("Ctrl+D", "Estado del sistema (salud y bitácora)"),
            ("Ctrl+P", "Pendientes del registro Full abierto"),
            ("Ctrl+B", "Buscar publicaciones"),
            ("Ctrl+H", "Mostrar u ocultar carrusel y relaciones"),
            ("Ctrl+G / Esc", "Quitar el foco del campo actual"),
            ("F1", "Esta ventana de atajos"),
        ],
    ),
]


class ShortcutsDialog(QWidget):
    exempt_global_shortcuts = True

    def __init__(self, parent=None):
        super().__init__(parent, Qt.Window)
        self.setWindowTitle("Tecneu Tagger — Atajos de teclado")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        for section, rows in _SECTIONS:
            header = QLabel(section)
            header.setStyleSheet("font-weight: bold; font-size: 10pt; color: #0E5FA4;")
            layout.addWidget(header)

            grid = QGridLayout()
            grid.setHorizontalSpacing(14)
            grid.setVerticalSpacing(4)
            for row, (keys, description) in enumerate(rows):
                key_label = QLabel(keys)
                key_label.setStyleSheet(
                    "background-color: #F0F0F4; border: 1px solid #D5D5DC; border-radius: 4px;"
                    " padding: 1px 8px; font-family: Consolas, monospace; font-size: 9pt;"
                )
                key_label.setAlignment(Qt.AlignCenter)
                desc_label = QLabel(description)
                desc_label.setStyleSheet("font-size: 9pt; color: #333;")
                grid.addWidget(key_label, row, 0)
                grid.addWidget(desc_label, row, 1)
            grid.setColumnStretch(1, 1)
            holder = QWidget()
            holder.setLayout(grid)
            layout.addWidget(holder)

        hint = QLabel("Los atajos globales no interfieren mientras escribes en un campo de texto ni con un diálogo abierto.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #888; font-size: 8pt;")
        layout.addWidget(hint)
        self.adjustSize()

    def toggle(self):
        if self.isVisible():
            self.hide()
        else:
            self.show()
            self.raise_()
            self.activateWindow()
