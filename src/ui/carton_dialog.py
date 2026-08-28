# carton_dialog.py — F-FULL-OPS (W3 · F-TAGGER): diálogo de cartón al imprimir
from typing import List, Optional, Tuple

from PyQt5.QtCore import Qt
from PyQt5.QtGui import QColor, QIcon, QPixmap, QStandardItem, QStandardItemModel
from PyQt5.QtWidgets import QCheckBox, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QSpinBox, QVBoxLayout, QWidget

from full_registry import RegistryLookup, RegistryRow

__all__ = ["CartonDialog"]

_MAX_CARTON_ROWS = 20  # tope del API (máximo 20 cartones por fila)


def _carton_icon(color_hex: str) -> QIcon:
    pixmap = QPixmap(14, 14)
    pixmap.fill(QColor(color_hex))
    return QIcon(pixmap)


class _CartonEntry(QWidget):
    """Una línea del editor: cartón (combo editable con colores) + cantidad."""

    def __init__(self, dialog: "CartonDialog", carton: Optional[int], qty: int):
        super().__init__()
        self.dialog = dialog
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.carton_combo = QComboBox()
        self.carton_combo.setEditable(True)
        self.carton_combo.setInsertPolicy(QComboBox.NoInsert)
        self.carton_combo.setMinimumWidth(150)
        model = QStandardItemModel()
        for color in dialog.carton_colors:
            item = QStandardItem(_carton_icon(color.color), f"{color.number}" + (f" — {color.label}" if color.label else ""))
            item.setData(color.number, Qt.UserRole)
            model.appendRow(item)
        self.carton_combo.setModel(model)
        self.carton_combo.setCurrentIndex(-1)
        if carton is not None:
            index = self._index_of(carton)
            if index >= 0:
                self.carton_combo.setCurrentIndex(index)
            else:
                self.carton_combo.setEditText(str(carton))
        self.carton_combo.currentIndexChanged.connect(dialog.revalidate)
        self.carton_combo.editTextChanged.connect(dialog.revalidate)
        layout.addWidget(QLabel("Cartón:"))
        layout.addWidget(self.carton_combo, stretch=1)

        self.qty_spin = QSpinBox()
        self.qty_spin.setRange(1, 999)
        self.qty_spin.setValue(max(1, qty))
        self.qty_spin.valueChanged.connect(dialog.revalidate)
        layout.addWidget(QLabel("Unidades:"))
        layout.addWidget(self.qty_spin)

        self.remove_button = QPushButton("✕")
        self.remove_button.setFixedSize(24, 24)
        self.remove_button.setToolTip("Quitar este cartón")
        self.remove_button.clicked.connect(lambda: dialog.remove_entry(self))
        layout.addWidget(self.remove_button)

    def _index_of(self, carton: int) -> int:
        model = self.carton_combo.model()
        for i in range(model.rowCount()):
            if model.item(i).data(Qt.UserRole) == carton:
                return i
        return -1

    def carton_number(self) -> Optional[int]:
        index = self.carton_combo.currentIndex()
        if index >= 0:
            data = self.carton_combo.model().item(index).data(Qt.UserRole)
            if isinstance(data, int):
                return data
        text = self.carton_combo.currentText().strip()
        digits = ""
        for ch in text:
            if ch.isdigit():
                digits += ch
            elif digits:
                break
        return int(digits) if digits else None

    def qty(self) -> int:
        return int(self.qty_spin.value())


class CartonDialog(QDialog):
    """Al confirmar la impresión: ¿en qué cartón(es) queda el material?

    - La impresión YA está corriendo cuando este diálogo aparece: registrar el
      etiquetado jamás la detiene («Omitir» siempre disponible).
    - Con fila conocida: muestra el plan y valida que las cantidades sumen lo
      planeado (regla dura del servidor). Fila ya encajada → opción de mantener
      los cartones registrados (no se mandan cartones y el API los conserva).
    - Sin conexión (fila desconocida): pide cartón y unidades a ciegas y el
      envío queda en cola hasta reconectar.
    """

    def __init__(
        self,
        parent,
        lookup: Optional[RegistryLookup],
        row: Optional[RegistryRow],
        inventory_id: str,
        prints: int,
        operator_name: str = "",
        recent_operators: Optional[List[str]] = None,
    ):
        super().__init__(parent)
        self.setWindowTitle("Registro Full — cartón del material")
        self.setMinimumWidth(430)
        self.lookup = lookup
        self.row = row
        self.inventory_id = inventory_id
        self.prints = prints
        self.carton_colors = sorted((lookup.carton_colors.values() if lookup else []), key=lambda c: c.number)
        self.entries: List[_CartonEntry] = []

        layout = QVBoxLayout(self)
        layout.setSpacing(8)

        header = QLabel(f"<b>{inventory_id}</b> — {prints} etiqueta{'s' if prints != 1 else ''} impresa{'s' if prints != 1 else ''}")
        header.setStyleSheet("font-size: 10pt;")
        layout.addWidget(header)

        if row is not None:
            plan = QLabel(f"Fila #{row.position or '?'} · <b>{row.qty_planned}</b> por enviar · {row.state_label}")
            plan.setStyleSheet("color: #333;")
            layout.addWidget(plan)
            if row.state == "pending":
                warn = QLabel(
                    "⚠ La fila sigue PENDIENTE de surtir: el registro puede rechazar el etiquetado (surte primero o resuélvelo en el portal). Puedes intentarlo de todos modos."
                )
                warn.setWordWrap(True)
                warn.setStyleSheet("color: #B26A00; font-size: 9pt;")
                layout.addWidget(warn)
            elif row.state == "confirmed":
                warn = QLabel("⚠ La fila ya está CONFIRMADA: reimprimir no la toca, pero el registro rechazará re-etiquetarla.")
                warn.setWordWrap(True)
                warn.setStyleSheet("color: #B26A00; font-size: 9pt;")
                layout.addWidget(warn)
        else:
            offline = QLabel(
                "Sin conexión con el registro: indica el cartón y las unidades y el etiquetado se enviará en cuanto vuelva la red (queda en cola)."
            )
            offline.setWordWrap(True)
            offline.setStyleSheet("color: #B26A00; font-size: 9pt;")
            layout.addWidget(offline)

        # --- Mantener cartones ya registrados (fila re-impresa) -------------
        self.keep_boxes_check: Optional[QCheckBox] = None
        if row is not None and row.boxes:
            existing = ", ".join(f"cartón {c} ({q} u.)" for c, q in row.boxes)
            self.keep_boxes_check = QCheckBox(f"Mantener lo ya encajado: {existing}")
            self.keep_boxes_check.setChecked(True)
            self.keep_boxes_check.toggled.connect(self._on_keep_toggled)
            layout.addWidget(self.keep_boxes_check)

        # --- Editor de cartones ---------------------------------------------
        self.entries_container = QWidget()
        self.entries_layout = QVBoxLayout(self.entries_container)
        self.entries_layout.setContentsMargins(0, 0, 0, 0)
        self.entries_layout.setSpacing(4)
        layout.addWidget(self.entries_container)

        self.add_button = QPushButton("+ Otro cartón (repartir en varias cajas)")
        self.add_button.setStyleSheet("QPushButton {text-align: left; padding: 3px 8px; font-size: 9pt;}")
        self.add_button.clicked.connect(lambda: self.add_entry(None, 1))
        layout.addWidget(self.add_button)

        self.validation_label = QLabel()
        self.validation_label.setWordWrap(True)
        self.validation_label.setStyleSheet("color: #BD2A2E; font-size: 9pt;")
        self.validation_label.hide()
        layout.addWidget(self.validation_label)

        # --- Operador --------------------------------------------------------
        operator_row = QHBoxLayout()
        operator_row.addWidget(QLabel("Operador:"))
        self.operator_combo = QComboBox()
        self.operator_combo.setEditable(True)
        self.operator_combo.setInsertPolicy(QComboBox.NoInsert)
        for name in recent_operators or []:
            self.operator_combo.addItem(name)
        self.operator_combo.setEditText(operator_name or "")
        operator_row.addWidget(self.operator_combo, stretch=1)
        layout.addLayout(operator_row)

        # --- Botones ---------------------------------------------------------
        buttons = QDialogButtonBox()
        self.ok_button = buttons.addButton("Registrar en el registro", QDialogButtonBox.AcceptRole)
        skip_button = buttons.addButton("Omitir (solo imprimir)", QDialogButtonBox.RejectRole)
        skip_button.setToolTip("La impresión sigue; la fila del registro no se toca.")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        # Estado inicial del editor
        default_qty = row.qty_planned if row is not None and row.qty_planned > 0 else max(1, prints)
        suggested = lookup.suggested_carton(row) if lookup else None
        self.add_entry(suggested, default_qty)
        self._on_keep_toggled(self.keep_boxes_check.isChecked() if self.keep_boxes_check else False)
        self.revalidate()

    # ------------------------------------------------------------------

    def add_entry(self, carton: Optional[int], qty: int):
        if len(self.entries) >= _MAX_CARTON_ROWS:
            return
        entry = _CartonEntry(self, carton, qty)
        self.entries.append(entry)
        self.entries_layout.addWidget(entry)
        self._refresh_remove_buttons()
        self.revalidate()

    def remove_entry(self, entry: "_CartonEntry"):
        if len(self.entries) <= 1:
            return
        self.entries.remove(entry)
        entry.setParent(None)
        entry.deleteLater()
        self._refresh_remove_buttons()
        self.revalidate()

    def _refresh_remove_buttons(self):
        for entry in self.entries:
            entry.remove_button.setEnabled(len(self.entries) > 1)

    def _on_keep_toggled(self, keep: bool):
        self.entries_container.setVisible(not keep)
        self.add_button.setVisible(not keep)
        self.revalidate()

    def keeping_existing_boxes(self) -> bool:
        return bool(self.keep_boxes_check and self.keep_boxes_check.isChecked())

    def cartons(self) -> Optional[List[Tuple[int, int]]]:
        """None = mantener los cartones ya registrados (no viajan en el POST)."""
        if self.keeping_existing_boxes():
            return None
        return [(entry.carton_number() or 0, entry.qty()) for entry in self.entries]

    def operator_name(self) -> str:
        return self.operator_combo.currentText().strip()

    # ------------------------------------------------------------------

    def revalidate(self):
        """Valida en vivo: cartones completos, sin repetidos y suma = plan.
        Solo bloquea lo que el servidor rechazaría con seguridad."""
        if self.keeping_existing_boxes():
            self.validation_label.hide()
            self.ok_button.setEnabled(True)
            return

        problems = []
        numbers = []
        total = 0
        for entry in self.entries:
            carton = entry.carton_number()
            if carton is None or carton < 1:
                problems.append("Indica el número de cartón en cada línea.")
                break
            numbers.append(carton)
            total += entry.qty()
        if len(numbers) != len(set(numbers)):
            problems.append("Hay un cartón repetido: junta sus cantidades en una sola línea.")
        if self.row is not None and self.row.qty_planned > 0 and not problems and total != self.row.qty_planned:
            problems.append(
                f"Las cantidades suman {total} y la fila lleva {self.row.qty_planned}: deben coincidir "
                "(para encajar menos, surte parcial desde el portal/PWA — la fila se divide sola)."
            )

        if problems:
            self.validation_label.setText(" ".join(problems))
            self.validation_label.show()
            self.ok_button.setEnabled(False)
        else:
            self.validation_label.hide()
            self.ok_button.setEnabled(True)
