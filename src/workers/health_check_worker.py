# health_check_worker.py — F-TAGGER-POT (carril diagnóstico)
"""Corre el self-test / chequeo periódico FUERA del hilo de UI.

Sonda del API + estado de la impresora en el pool; el reporte aterriza en el
hilo de UI vía señal. Nada de esto toca jamás el hilo de impresión.
"""
from PyQt5.QtCore import QObject, QRunnable, pyqtSignal, pyqtSlot

from diagnostics import build_printer_item, check_api_health, summarize_health
from utils.printer import printer_health


class HealthCheckSignals(QObject):
    finished = pyqtSignal(object)  # HealthReport


class HealthCheckWorker(QRunnable):
    def __init__(
        self,
        base_url: str,
        api_key,
        printer_name,
        pending_labeled: int,
        app_version: str,
        device_line: str,
    ):
        super().__init__()
        self.base_url = base_url
        self.api_key = api_key
        self.printer_name = printer_name
        self.pending_labeled = pending_labeled
        self.app_version = app_version
        self.device_line = device_line
        self.signals = HealthCheckSignals()

    @pyqtSlot()
    def run(self):
        api_result = check_api_health(self.base_url, self.api_key)
        printer_item = build_printer_item(self.printer_name, printer_health(self.printer_name) if self.printer_name else None)
        report = summarize_health(
            api_result,
            printer_item,
            pending_labeled=self.pending_labeled,
            app_version=self.app_version,
            base_url=self.base_url,
            device_line=self.device_line,
        )
        self.signals.finished.emit(report)
