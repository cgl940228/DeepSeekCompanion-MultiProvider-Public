from __future__ import annotations

import logging
import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal, Slot


LOGGER = logging.getLogger(__name__)


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str)
    finished = Signal()
    done = Signal(object)


class FunctionWorker(QRunnable):
    def __init__(self, function: Callable[..., Any], *args: Any, **kwargs: Any) -> None:
        super().__init__()
        self.function = function
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()

    @Slot()
    def run(self) -> None:
        try:
            self.signals.result.emit(self.function(*self.args, **self.kwargs))
        except Exception as exc:
            traceback.print_exc()
            LOGGER.exception("背景工作执行失败")
            self.signals.error.emit(str(exc))
        finally:
            self.signals.finished.emit()
            # Managers use this signal to release their strong reference on the
            # GUI thread after all result/error signals have been queued.
            self.signals.done.emit(self)
