"""Pás karet jako ve Wordu pro stránky Komiks a Obrázkový film (stejný vzhled jako okno knihy a Překlad)."""
from __future__ import annotations

from PySide6 import QtWidgets
from PySide6.QtCore import Qt

from qt_editor import HScroll, RibbonGroup, vline


def group(title: str, *rows) -> RibbonGroup:
    """Skupina pásu karet: každý řádek je seznam prvků (text = popisek); None = prázdné místo."""
    g = RibbonGroup(title)
    g.grid.setHorizontalSpacing(4)
    g.grid.setVerticalSpacing(3)
    for r, row in enumerate(rows):
        for c, w in enumerate(row):
            if w is None:
                continue
            if isinstance(w, str):
                w = QtWidgets.QLabel(w)
            g.grid.addWidget(w, r, c)
    return g


def row(*groups) -> HScroll:
    """Jedna karta: skupiny vedle sebe; na malé obrazovce se posouvá šipkami ◀ ▶ (okno se neroztáhne)."""
    w = QtWidgets.QWidget()
    hl = QtWidgets.QHBoxLayout(w)
    hl.setContentsMargins(4, 4, 4, 2)
    hl.setSpacing(6)
    for i, g in enumerate(groups):
        if i:
            hl.addWidget(vline())
        hl.addWidget(g, 0, Qt.AlignTop)
    hl.addStretch(1)
    return HScroll(w)


def bar(tabs, actions_title: str, actions) -> tuple[QtWidgets.QFrame, QtWidgets.QTabWidget]:
    """Horní pás: karty vlevo, hlavní tlačítka (např. Uložit) vždy vpravo."""
    ribbon = QtWidgets.QTabWidget()
    ribbon.setObjectName("Ribbon")
    ribbon.setDocumentMode(True)
    for title, page in tabs:
        ribbon.addTab(page, title)
    acts = RibbonGroup(actions_title)
    for i, b in enumerate(actions):
        acts.grid.addWidget(b, i // 2, i % 2)
    top = QtWidgets.QFrame()
    top.setObjectName("RibbonBar")
    tl = QtWidgets.QHBoxLayout(top)
    tl.setContentsMargins(0, 0, 8, 0)
    tl.addWidget(ribbon, 1)
    tl.addWidget(vline())
    tl.addWidget(acts, 0, Qt.AlignVCenter)
    return top, ribbon


def bottom(*widgets) -> QtWidgets.QWidget:
    """Průběh, grafická karta a záznam pod pracovní plochou."""
    w = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(w)
    lay.setContentsMargins(8, 4, 8, 6)
    lay.setSpacing(4)
    for x in widgets:
        lay.addWidget(x)
    return w
