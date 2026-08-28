# full_registry_lookup_worker.py — F-FULL-OPS (W3 · F-TAGGER)
from PyQt5.QtCore import QObject, QRunnable, pyqtSignal, pyqtSlot

from full_registry import parse_lookup_response


class FullRegistryLookupSignals(QObject):
    # Emite el RegistryLookup tipado (ok, filas, cartones, colores o error).
    finished = pyqtSignal(object)


class FullRegistryLookupWorker(QRunnable):
    """Consulta el registro Full abierto para un código, fuera del hilo de UI.

    La búsqueda de la ficha del producto (SearchWorker) y esta consulta corren
    en paralelo: la ficha y la impresión NUNCA esperan al registro.
    """

    def __init__(self, api, inventory_id: str):
        super().__init__()
        self.api = api
        self.inventory_id = inventory_id
        self.signals = FullRegistryLookupSignals()

    @pyqtSlot()
    def run(self):
        status, body = self.api.get_full_registry_lookup(self.inventory_id)
        self.signals.finished.emit(parse_lookup_response(self.inventory_id, status, body))
