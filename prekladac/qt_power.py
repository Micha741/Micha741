"""⏻ Po dokončení vypnout počítač – dlouhá práce (psaní knihy, překlad, obrázky, video, audiokniha) v noci nebo bez dozoru.

Zaškrtávátko „⏻ Po dokončení vypnout počítač“ je u průběhu každé dlouhé práce; všechna jsou propojená (jedna
volba pro celý program) a platí pro jednu práci – po jejím konci se samo odškrtne. Počítač se vypne jen po
úspěšném dokončení; po chybě nebo po Zastavit zůstane zapnutý, ať je chyba vidět. Před vypnutím běží
odpočet (COUNTDOWN_S) s tlačítkem Nevypínat. Celou volbu jde skrýt v Nastavení → Program.
"""
from __future__ import annotations

import subprocess
import sys
import weakref

from PySide6 import QtCore, QtWidgets

COUNTDOWN_S = 60
_boxes: "weakref.WeakSet[ShutdownBox]" = weakref.WeakSet()
_state = {"enabled": True, "armed": False}


def enabled() -> bool:
    return _state["enabled"]


def armed() -> bool:
    return _state["enabled"] and _state["armed"]


def set_enabled(on: bool) -> None:
    """Nastavení → Program: nabízet vypnutí počítače (vypnuto = zaškrtávátka se skryjí a nic se nevypne)."""
    _state["enabled"] = bool(on)
    if not on:
        _state["armed"] = False
    _sync()


def set_armed(on: bool) -> None:
    _state["armed"] = bool(on) and _state["enabled"]
    _sync()


def _sync() -> None:
    for b in list(_boxes):
        try:
            b.blockSignals(True)
            b.setChecked(_state["armed"])
            b.setVisible(_state["enabled"])
            b.blockSignals(False)
        except RuntimeError:  # widget už je zavřený
            pass


class ShutdownBox(QtWidgets.QCheckBox):
    def __init__(self, parent=None):
        super().__init__("⏻ Po dokončení vypnout počítač", parent)
        self.setToolTip("Až se tato práce (psaní knihy, překlad, obrázky, video, audiokniha) úspěšně dokončí, počítač se po "
                        f"{COUNTDOWN_S} s odpočtu sám vypne – hotová práce je uložená. Po chybě nebo po Zastavit "
                        "zůstane zapnutý. Platí pro jednu práci. Skrýt jde v Nastavení → Program.")
        self.setChecked(_state["armed"])
        self.setVisible(_state["enabled"])
        self.toggled.connect(set_armed)
        _boxes.add(self)


def power_off() -> bool:
    """Vypne Windows (hotová práce je už uložená). Jinde nic nedělá."""
    if sys.platform != "win32":
        return False
    subprocess.Popen(["shutdown", "/s", "/t", "0"], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return True


class Countdown(QtWidgets.QDialog):
    """Odpočet před vypnutím – Nevypínat ho zruší, Vypnout hned zkrátí."""

    def __init__(self, parent, what: str, seconds: int = COUNTDOWN_S):
        super().__init__(parent)
        self.setWindowTitle("Vypnout počítač")
        self.left = seconds
        lay = QtWidgets.QVBoxLayout(self)
        self.text = QtWidgets.QLabel()
        self.text.setWordWrap(True)
        lay.addWidget(self.text)
        row = QtWidgets.QHBoxLayout()
        self.b_now = QtWidgets.QPushButton("⏻ Vypnout hned")
        self.b_cancel = QtWidgets.QPushButton("Nevypínat")
        self.b_cancel.setDefault(True)
        row.addStretch(1)
        row.addWidget(self.b_now)
        row.addWidget(self.b_cancel)
        lay.addLayout(row)
        self.what = what
        self.b_now.clicked.connect(self.accept)
        self.b_cancel.clicked.connect(self.reject)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(1000)
        self.timer.timeout.connect(self._tick)
        self._show()
        self.timer.start()

    def _show(self):
        self.text.setText(f"✓ {self.what} – hotovo a uloženo.\n\nPočítač se vypne za {self.left} s.")

    def _tick(self):
        self.left -= 1
        if self.left <= 0:
            self.timer.stop()
            self.accept()
        else:
            self._show()


def finished(parent, ok: bool, what: str, log=None) -> bool:
    """Volá se na konci dlouhé práce. Vrací True, když se počítač vypíná."""
    if not armed():
        return False
    set_armed(False)  # volba platí pro jednu práci
    if not ok:
        if log:
            log("⏻ Počítač se nevypne – práce neskončila úspěšně (chyba nebo Zastavit).")
        return False
    dlg = Countdown(parent, what)
    if dlg.exec() != QtWidgets.QDialog.Accepted:
        if log:
            log("⏻ Vypnutí počítače zrušeno.")
        return False
    if log:
        log("⏻ Vypínám počítač…")
    return power_off()
