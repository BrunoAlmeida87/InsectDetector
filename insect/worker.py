import logging
import threading
import time

from PySide6.QtCore import QThread, Signal

from .session import Cancelled


class Worker(QThread):
    progress = Signal(float, str)
    result = Signal(object)
    failed = Signal(str)

    def __init__(self, task):
        super().__init__()
        self.task = task
        self.ready = threading.Event()
        self.ready.set()
        self.last = 0

    def check(self):
        self.ready.wait()
        if self.isInterruptionRequested():
            raise Cancelled()

    def update(self, fraction, message):
        now = time.monotonic()
        if fraction == 1 or now - self.last >= 0.25:
            self.last = now
            self.progress.emit(fraction, message)

    def cancel(self):
        self.requestInterruption()
        self.ready.set()

    def run(self):
        try:
            self.result.emit(self.task(self))
        except Cancelled:
            self.progress.emit(0, "Interrompido • progresso da análise preservado")
        except Exception as exc:
            logging.exception("Tarefa interrompida")
            self.failed.emit(str(exc) or type(exc).__name__)
