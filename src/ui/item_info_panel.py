# item_info_panel.py — F-FULL-OPS (W3 · F-TAGGER): panel de datos de publicación
from typing import Optional

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout

__all__ = ["ItemInfoPanel"]

# Estado de la publicación → (texto humano, color de chip)
_STATUS_CHIP = {
    "active": ("Activa", "#28A745"),
    "paused": ("Pausada", "#F27405"),
    "closed": ("Cerrada", "#BD2A2E"),
    "under_review": ("En revisión", "#8045F7"),
    "inactive": ("Inactiva", "#6b6b6b"),
}


class ItemInfoPanel(QFrame):
    """Datos de la publicación escaneada: título COMPLETO, estado, variante,
    resumen de relaciones y ubicaciones formateadas (todo ya viaja en el
    GET /mercadolibre/items/:inventory_id — aquí solo se muestra)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("itemInfoPanel")
        self.setStyleSheet(
            """
            QFrame#itemInfoPanel {
                background-color: #F4F8FC;
                border: 1px solid #C9DCEE;
                border-radius: 6px;
            }
            QLabel { background-color: transparent; border: none; }
            """
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 5)
        layout.setSpacing(2)

        title_row = QHBoxLayout()
        title_row.setSpacing(6)
        self.title_label = QLabel()
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet("font-weight: bold; font-size: 10pt; color: #1a1a1a;")
        self.title_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.status_chip = QLabel()
        self.status_chip.setAlignment(Qt.AlignCenter)
        self.status_chip.setFixedHeight(20)
        title_row.addWidget(self.title_label, stretch=1)
        title_row.addWidget(self.status_chip, alignment=Qt.AlignTop)
        layout.addLayout(title_row)

        self.details_label = QLabel()
        self.details_label.setWordWrap(True)
        self.details_label.setStyleSheet("color: #444; font-size: 9pt;")
        layout.addWidget(self.details_label)

        self.locations_label = QLabel()
        self.locations_label.setWordWrap(True)
        self.locations_label.setStyleSheet("color: #0E5FA4; font-size: 9pt;")
        layout.addWidget(self.locations_label)

        self.hide()

    # ------------------------------------------------------------------

    def clear(self):
        self.title_label.clear()
        self.details_label.clear()
        self.locations_label.clear()
        self.hide()

    def set_item(self, item: dict, inventory_id: Optional[str] = None):
        if not item:
            self.clear()
            return

        title = str(item.get("title") or "Sin título")
        self.title_label.setText(title)
        self.title_label.setToolTip(title)

        status = str(item.get("status") or "")
        chip = _STATUS_CHIP.get(status)
        if chip:
            text, color = chip
            self.status_chip.setText(f" {text} ")
            self.status_chip.setStyleSheet(
                f"background-color: {color}; color: white; border-radius: 10px; font-size: 8pt; font-weight: bold; padding: 1px 8px;"
            )
            self.status_chip.show()
        else:
            self.status_chip.hide()

        details_parts = []
        variant = self._variant_for(item, inventory_id)
        if variant:
            details_parts.append(f"<b>{variant}</b>")
        relationships = item.get("tecneu_item_relationships") or []
        if relationships:
            total_qty = sum(int(rel.get("quantity") or 0) for rel in relationships)
            details_parts.append(
                f"{len(relationships)} {'producto' if len(relationships) == 1 else 'productos'} · {total_qty} {'unidad' if total_qty == 1 else 'unidades'}"
            )
        sku = item.get("sku")
        if sku:
            details_parts.append(f"SKU {sku}")
        self.details_label.setText("  |  ".join(details_parts))
        self.details_label.setVisible(bool(details_parts))

        locations = self._collect_locations(relationships)
        if locations:
            shown = " · ".join(locations[:6]) + (f"  (+{len(locations) - 6} más)" if len(locations) > 6 else "")
            self.locations_label.setText(f"📍 {shown}")
            self.locations_label.setToolTip(" · ".join(locations))
            self.locations_label.show()
        else:
            self.locations_label.hide()

        self.show()

    # ------------------------------------------------------------------

    @staticmethod
    def _variant_for(item: dict, inventory_id: Optional[str]) -> Optional[str]:
        variations = item.get("variations") or []
        chosen = None
        if inventory_id:
            chosen = next((v for v in variations if (v or {}).get("inventory_id") == inventory_id), None)
        if chosen is None and len(variations) == 1:
            chosen = variations[0]
        if not chosen:
            return None
        attr = str(chosen.get("attribute_name") or "").strip()
        value = str(chosen.get("value_name") or "").strip()
        if not attr and not value:
            return None
        return f"{attr.capitalize()}: {value}" if attr else value

    @staticmethod
    def _collect_locations(relationships: list) -> list:
        seen = []
        for rel in relationships or []:
            tecneu = (rel or {}).get("tecneu_item") or {}
            for bin_info in tecneu.get("tecneu_warehouse_bins") or []:
                formatted = (bin_info or {}).get("formatted_bin")
                if formatted and formatted not in seen:
                    seen.append(str(formatted))
        return seen
