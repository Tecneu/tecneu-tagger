# api_call_worker.py — F-TAGGER-POT: llamada genérica al API fuera del hilo UI
import logging

from PyQt5.QtCore import QObject, QRunnable, pyqtSignal, pyqtSlot


class ApiCallSignals(QObject):
    finished = pyqtSignal(object)


class ApiCallWorker(QRunnable):
    """Ejecuta `fn(*args)` en el pool y emite el resultado (o None si truena).

    Para sondeos y consultas auxiliares (resumen del registro, pendientes,
    búsqueda global): nada de esto puede tocar el hilo de UI ni el de
    impresión, y un fallo jamás debe tumbar la app.
    """

    def __init__(self, fn, *args):
        super().__init__()
        self.fn = fn
        self.args = args
        self.signals = ApiCallSignals()

    @pyqtSlot()
    def run(self):
        try:
            result = self.fn(*self.args)
        except Exception:
            logging.exception("ApiCallWorker falló")
            result = None
        self.signals.finished.emit(result)
