"""⏻ Po dokončení vypnout počítač: jedna volba pro celý program, jen po úspěchu, s odpočtem, jde skrýt."""
import pytest
from PySide6 import QtWidgets

import qt_power


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    calls = []
    monkeypatch.setattr(qt_power, "power_off", lambda: calls.append("off") or True)
    qt_power.set_enabled(True)
    qt_power.set_armed(False)
    yield calls
    qt_power.set_enabled(True)
    qt_power.set_armed(False)


def test_boxes_are_linked_and_hidden_when_disabled(_reset):
    a, b = qt_power.ShutdownBox(), qt_power.ShutdownBox()
    a.setChecked(True)
    assert b.isChecked() and qt_power.armed()
    qt_power.set_enabled(False)
    assert a.isHidden() and not qt_power.armed() and not b.isChecked()
    assert qt_power.finished(None, True, "Kniha") is False and not _reset


def test_shuts_down_only_after_success(_reset, monkeypatch):
    msgs = []
    qt_power.set_armed(True)
    assert qt_power.finished(None, False, "Kniha", msgs.append) is False        # chyba / Zastavit
    assert not _reset and not qt_power.armed() and "nevypne" in msgs[-1]
    monkeypatch.setattr(qt_power.Countdown, "exec", lambda self: QtWidgets.QDialog.Rejected)
    qt_power.set_armed(True)
    assert qt_power.finished(None, True, "Kniha", msgs.append) is False and "zrušeno" in msgs[-1]
    monkeypatch.setattr(qt_power.Countdown, "exec", lambda self: QtWidgets.QDialog.Accepted)
    qt_power.set_armed(True)
    assert qt_power.finished(None, True, "Kniha", msgs.append) is True and _reset == ["off"]
    assert not qt_power.armed()                                                  # platí pro jednu práci
    assert qt_power.finished(None, True, "Kniha") is False and _reset == ["off"]


def test_countdown_ends_by_itself(_reset):
    d = qt_power.Countdown(None, "Kniha", seconds=2)
    assert "2 s" in d.text.text()
    d._tick()
    assert "1 s" in d.text.text()
    d._tick()
    assert d.result() == QtWidgets.QDialog.Accepted
