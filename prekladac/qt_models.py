"""Jednotný výběr a stahování modelů v počítači (Ollama i llama.cpp) – viz local_models.

ModelPicker: rozbalovací seznam (✓ stažené, ⬇ ke stažení) + „⬇ Stáhnout“.
DownloadConsole: výpis jako příkazový řádek přímo v Nastavení pod tlačítky; ukáže se při stahování
a po úspěšném stažení se zase schová (při chybě zůstane).
"""
from __future__ import annotations

import threading

from PySide6 import QtCore, QtGui, QtWidgets

import local_models as lm
from qt_common import bridge, run_bg

HIDE_AFTER_MS = 3000  # po stažení výpis krátce ukáže „✓“, pak zmizí


class DownloadConsole(QtWidgets.QWidget):
    """Průběh stažení jako v příkazovém řádku (stejný pro Ollamu i llama.cpp)."""

    finished_ok = QtCore.Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.ok = False
        self.busy = False
        self.cancel = threading.Event()
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.out = QtWidgets.QPlainTextEdit()
        self.out.setReadOnly(True)
        self.out.setMaximumBlockCount(3000)
        self.out.setFont(QtGui.QFont("Consolas", 9))
        self.out.setMaximumHeight(130)
        lay.addWidget(self.out)
        row = QtWidgets.QHBoxLayout()
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.setMaximumHeight(14)
        row.addWidget(self.bar, 1)
        self.b_stop = QtWidgets.QPushButton("■ Zastavit")
        self.b_stop.clicked.connect(self.stop)
        row.addWidget(self.b_stop)
        lay.addLayout(row)
        self._hide = QtCore.QTimer(self)
        self._hide.setSingleShot(True)
        self._hide.timeout.connect(self.hide)
        self.hide()

    def _later(self, fn) -> None:
        from shiboken6 import isValid

        bridge().later(lambda: fn() if isValid(self) and isValid(self.out) else None)  # Nastavení už zavřené

    def log(self, text: str) -> None:
        self._later(lambda: (self.out.appendPlainText(text), self.out.ensureCursorVisible()))

    def progress(self, frac: float | None) -> None:
        def show():
            if frac is None:
                self.bar.setRange(0, 0)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(frac * 1000))
        self._later(show)

    def stop(self):
        if self.busy:
            self.cancel.set()
            self.log("Zastavuji… (přerušené stahování příště naváže)")
        else:
            self.hide()

    def start(self, svc: str, model: str, cfg: dict):
        self._hide.stop()
        self.ok, self.busy = False, True
        self.cancel = threading.Event()
        cancel = cancel_ev = self.cancel
        self.out.clear()
        self.bar.show()
        self.bar.setRange(0, 0)
        self.b_stop.setText("■ Zastavit")
        self.show()

        def done(_res, err):
            self.busy = False
            self.bar.setRange(0, 1000)
            if err is not None:
                self.log("" if cancel_ev.is_set() else f"✗ {err}")
                self.b_stop.setText("Zavřít")
                return
            self.ok = True
            self.bar.setValue(1000)
            self.log(f"✓ {model} je připravený.")
            self.b_stop.setText("Zavřít")
            self.finished_ok.emit(model)
            self._hide.start(HIDE_AFTER_MS)

        run_bg(lambda: lm.download(svc, model, cfg, self.log, self.progress, cancel), done, owner=self)


class ModelPicker(QtWidgets.QWidget):
    """Model služby v počítači: rozbalovací seznam + ⬇ Stáhnout (stejné pro Ollamu i llama.cpp)."""

    changed = QtCore.Signal(str)

    def __init__(self, svc: str, cfg_getter, value: str = "", parent=None):
        super().__init__(parent)
        self.svc, self.cfg = svc, cfg_getter
        self._have: list[str] | None = None if svc == "ollama" else lm.installed(svc, {})
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.combo = QtWidgets.QComboBox()
        self.combo.setEditable(svc == "ollama")  # Ollama: i jiný model, např. hf.co/…
        self.combo.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.combo.setMinimumContentsLength(24)
        self.combo.setToolTip("✓ = stažený, ⬇ = stáhne se tlačítkem ⬇ Stáhnout (nebo sám při prvním použití).")
        lay.addWidget(self.combo, 1)
        self.b_dl = QtWidgets.QPushButton("⬇ Stáhnout")
        self.b_dl.setToolTip("Stáhne vybraný model – průběh ukáže výpis pod tlačítky, po stažení se zase schová.")
        self.b_dl.clicked.connect(self.download)
        lay.addWidget(self.b_dl)
        self.console = DownloadConsole()  # umístí ho Nastavení pod tlačítka služby
        self.console.finished_ok.connect(lambda m: (self._mark(m), self.changed.emit(m)))
        self.fill(value or lm.default(svc))
        self.combo.activated.connect(lambda _i: self._changed())
        if self.combo.isEditable():
            self.combo.lineEdit().editingFinished.connect(self._changed)
        self.combo.installEventFilter(self)

    # -------------------------------------------------------------- seznam
    def showEvent(self, ev):
        super().showEvent(ev)
        if self.svc == "ollama" and self._have is None and not getattr(self, "_asked", False):
            self._asked = True
            self.refresh()

    def eventFilter(self, obj, ev):
        if obj is self.combo and ev.type() == QtCore.QEvent.MouseButtonPress:
            self.refresh()  # před rozbalením zjistit, co je stažené (Ollama: na pozadí)
        return False

    def fill(self, current: str):
        self.combo.blockSignals(True)
        self.combo.clear()
        for e in lm.entries(self.svc, self._have, current):
            self.combo.addItem(lm.label(e), e["id"])
            self.combo.setItemData(self.combo.count() - 1, e["note"], QtCore.Qt.ToolTipRole)
        self.set_value(current)
        self.combo.blockSignals(False)
        self._update_button()

    def refresh(self):
        cur = self.value()
        if self.svc != "ollama":
            self._have = lm.installed(self.svc, self.cfg())
            self.fill(cur)
            return

        def done(have, _err):
            if have is not None and have != self._have:
                self._have = have
                self.fill(self.value() or cur)

        run_bg(lambda: lm.installed("ollama", self.cfg()), done, owner=self)

    def value(self) -> str:
        i = self.combo.currentIndex()
        text = self.combo.currentText().strip()
        if self.combo.isEditable() and (i < 0 or self.combo.itemText(i) != text):
            j = self.combo.findText(text)
            return self.combo.itemData(j) if j >= 0 else text
        return self.combo.itemData(i) if i >= 0 else text

    def set_value(self, model: str):
        i = self.combo.findData(model)
        if i < 0 and model:
            self.combo.addItem(model, model)
            i = self.combo.count() - 1
        self.combo.setCurrentIndex(max(0, i))
        self._update_button()

    def text(self) -> str:  # stejně jako u textového pole (Nastavení, testy)
        return self.value()

    def setText(self, model: str):
        if self.combo.findData(model) < 0:
            self.fill(model)
        else:
            self.set_value(model)

    def _changed(self):
        self._update_button()
        self.changed.emit(self.value())

    def _update_button(self):
        have = self._have or []
        done = self.svc != "ollama" and self.value() in have or self.svc == "ollama" and lm.is_installed(
            self.value(), have)
        self.b_dl.setText("✓ Staženo" if done else "⬇ Stáhnout")
        self.b_dl.setEnabled(not done and bool(self.value()))

    # -------------------------------------------------------------- stažení
    def download(self) -> DownloadConsole:
        self.console.start(self.svc, self.value(), self.cfg())
        return self.console

    def _mark(self, model: str):
        self._have = list(self._have or []) + [model]
        self.fill(model)
