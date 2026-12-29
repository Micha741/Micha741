"""Okno knihy → 🧑‍🏫 Návrhy redaktora: druhý model navrhne jednotlivé opravy (překlepy, opakování, souvislosti,
čas a data, paradoxy, vhodnější výraz). Text se sám nemění – návrhy jsou barevně podtržené ve vrstvě nad textem
(ExtraSelections) a autor každý přijme nebo odmítne. Přijetí jde vrátit Ctrl+Z."""
from __future__ import annotations

import threading

from PySide6 import QtCore, QtGui, QtWidgets

import book_writer as bw
from i18n import tr
from qt_common import label, run_bg
from qt_rewrite import SERVICES

COLORS = {"open": QtGui.QColor(255, 140, 0), "current": QtGui.QColor(220, 40, 40)}
STATUS = {"open": "", "accepted": "✓ ", "rejected": "✗ "}


class ReviewDialog(QtWidgets.QDialog):
    def __init__(self, editor, parent=None):
        super().__init__(parent or editor)
        self.editor = editor
        self.cancel = threading.Event()
        self.busy = False
        self.setWindowTitle(tr("🧑‍🏫 Návrhy redaktora"))
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowMinMaxButtonsHint | QtCore.Qt.WindowCloseButtonHint)
        self.setSizeGripEnabled(True)
        self.resize(560, 560)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(label(tr("Jiný model (redaktor) projde kapitolu a navrhne jednotlivé opravy – překlepy, opakování, "
                               "souvislosti, čas a data, paradoxy nebo vhodnější výraz. Text se sám nezmění: návrhy jsou "
                               "v textu oranžově podtržené a o každém rozhodnete vy."), "Hint"))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel(tr("Redaktor:")))
        self.service = QtWidgets.QComboBox()
        for name, key in SERVICES:
            self.service.addItem(tr(name), key)
        cfg = editor.app_cfg or {}
        self.service.setCurrentIndex(max(0, self.service.findData(cfg.get("book_reviewer") or "gemini")))
        row.addWidget(self.service, 1)
        self.b_run = QtWidgets.QPushButton(tr("🔍 Zkontrolovat kapitolu"))
        self.b_run.clicked.connect(lambda: self.run(False))
        self.b_all = QtWidgets.QPushButton(tr("celou knihu"))
        self.b_all.setToolTip(tr("Projde kapitoly, které redaktor ještě nekontroloval"))
        self.b_all.clicked.connect(lambda: self.run(True))
        row.addWidget(self.b_run)
        row.addWidget(self.b_all)
        lay.addLayout(row)
        rep_row = QtWidgets.QHBoxLayout()
        self.b_rep = QtWidgets.QPushButton(tr("🔁 Najít opakování v celé knize"))
        self.b_rep.setToolTip(tr("Bez AI a za pár sekund najde odstavce a věty napsané dvakrát (i v různých "
                                 "kapitolách). Přijmout = smazat zopakovaný výskyt, původní zůstane."))
        self.b_rep.clicked.connect(self.find_repeats)
        rep_row.addWidget(self.b_rep)
        rep_row.addStretch(1)
        lay.addLayout(rep_row)
        self.status = label("", "Hint")
        lay.addWidget(self.status)
        self.list = QtWidgets.QListWidget()
        self.list.setWordWrap(True)
        self.list.setSpacing(2)
        self.list.currentRowChanged.connect(self.show_current)
        self.list.itemDoubleClicked.connect(lambda _it: self.accept_current())
        lay.addWidget(self.list, 1)
        bb = QtWidgets.QHBoxLayout()
        self.b_ok = QtWidgets.QPushButton(tr("✓ Přijmout"))
        self.b_ok.setToolTip(tr("Nahradí text v kapitole návrhem (Ctrl+Z vrátí)"))
        self.b_ok.clicked.connect(self.accept_current)
        self.b_no = QtWidgets.QPushButton(tr("✗ Odmítnout"))
        self.b_no.clicked.connect(self.reject_current)
        self.b_ok_all = QtWidgets.QPushButton(tr("Přijmout vše v kapitole"))
        self.b_ok_all.clicked.connect(self.accept_all)
        for b in (self.b_ok, self.b_no, self.b_ok_all):
            bb.addWidget(b)
        bb.addStretch(1)
        close = QtWidgets.QPushButton(tr("Zavřít"))
        close.clicked.connect(self.reject)
        bb.addWidget(close)
        lay.addLayout(bb)
        editor.chapters.currentRowChanged.connect(lambda _r: QtCore.QTimer.singleShot(0, self.fill))

    def showEvent(self, e):  # noqa: N802
        super().showEvent(e)
        self.fill()

    # ------------------------------------------------------------ zobrazení
    def chapter(self) -> dict | None:
        chs = self.editor.project["chapters"]
        return chs[self.editor.cur] if chs and 0 <= self.editor.cur < len(chs) else None

    def suggestions(self) -> list[dict]:
        ch = self.chapter()
        return list(((ch or {}).get("review") or {}).get("suggestions") or [])

    def fill(self):
        from shiboken6 import isValid

        if not isValid(self) or not self.isVisible():  # zavřené okno nesmí přemazat zvýraznění v textu
            return
        sgs = self.suggestions()
        keep = self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for sg in sgs:
            kind = tr(bw.SUGGESTION_KINDS.get(sg.get("kind"), ""))
            quote = sg["quote"] if len(sg["quote"]) <= 240 else sg["quote"][:220].rstrip() + " …"
            text = f"{STATUS.get(sg.get('status'), '')}{kind}: „{quote}“"
            if sg.get("replacement") and sg["replacement"] != sg["quote"]:
                text += f"\n→ „{sg['replacement']}“"
            elif not sg.get("replacement"):
                text += "\n→ " + tr("smazat")
            if sg.get("reason"):
                text += f"\n{sg['reason']}"
            it = QtWidgets.QListWidgetItem(text)
            if sg.get("status") != "open":
                it.setForeground(QtGui.QColor(140, 140, 140))
            self.list.addItem(it)
        self.list.blockSignals(False)
        n_open = sum(1 for s in sgs if s.get("status") == "open")
        ch = self.chapter()
        by = ((ch or {}).get("review") or {}).get("by")
        total = bw.open_suggestions(self.editor.project)
        if not sgs:
            self.status.setText(tr("V této kapitole nejsou žádné návrhy.")
                                + (f" {tr('V celé knize čeká')} {total}." if total else ""))
        else:
            self.status.setText(f"{tr('Kapitola')} {self.editor.cur + 1}: {n_open} {tr('návrhů čeká')}"
                                + (f" ({tr('redaktor')} {by})" if by else "")
                                + (f" · {tr('v celé knize')} {total}" if total != n_open else ""))
        if sgs:
            first_open = next((i for i, s in enumerate(sgs) if s.get("status") == "open"), 0)
            self.list.setCurrentRow(keep if 0 <= keep < len(sgs) and sgs[keep].get("status") == "open" else first_open)
        self.mark()
        self._buttons()

    def _buttons(self):
        sgs = self.suggestions()
        r = self.list.currentRow()
        cur_open = 0 <= r < len(sgs) and sgs[r].get("status") == "open"
        for b in (self.b_ok, self.b_no):
            b.setEnabled(cur_open and not self.busy)
        self.b_ok_all.setEnabled(not self.busy and any(s.get("status") == "open" for s in sgs))
        self.b_run.setEnabled(not self.busy)
        self.b_all.setEnabled(not self.busy)
        self.b_rep.setEnabled(not self.busy)

    def _find(self, quote: str, doc: QtGui.QTextDocument | None = None, nth: int = 0) -> QtGui.QTextCursor:
        """Citace v textu; nth = kolikátý výskyt (stejný odstavec dvakrát v kapitole → označit ten druhý)."""
        doc = doc or self.editor.text.document()
        for q in (quote, quote.replace("\n", "\u2028"), " ".join(quote.split())):
            cur, found = doc.find(q), []
            while not cur.isNull() and len(found) <= nth:
                found.append(cur)
                cur = doc.find(q, cur)
            if found:
                return found[min(nth, len(found) - 1)]
        return QtGui.QTextCursor()

    def _find_sg(self, sg: dict) -> QtGui.QTextCursor:
        return self._find(sg["quote"], nth=int(sg.get("occurrence") or 0))

    @staticmethod
    def _replace(cur: QtGui.QTextCursor, repl: str):
        """Nahradit; smazání celého odstavce smaže i prázdný řádek po něm."""
        if not repl:
            block = cur.document().findBlock(cur.selectionStart())
            whole = cur.selectionStart() == block.position() and \
                cur.selectionEnd() == block.position() + block.length() - 1
            if whole:
                c = QtGui.QTextCursor(cur)
                if block.next().isValid():
                    c.setPosition(block.position())
                    c.setPosition(block.next().position(), QtGui.QTextCursor.KeepAnchor)
                elif block.previous().isValid():
                    c.setPosition(block.previous().position() + block.previous().length() - 1)
                    c.setPosition(block.position() + block.length() - 1, QtGui.QTextCursor.KeepAnchor)
                c.removeSelectedText()
                return
        cur.insertText(repl)

    def mark(self):
        """Návrhy ve vrstvě nad textem: oranžové vlnovky, vybraný návrh červeně s podbarvením."""
        sels = []
        sgs = self.suggestions()
        r = self.list.currentRow()
        for i, sg in enumerate(sgs):
            if sg.get("status") != "open":
                continue
            cur = self._find_sg(sg)
            if cur.isNull():
                continue
            fmt = QtGui.QTextCharFormat()
            fmt.setUnderlineStyle(QtGui.QTextCharFormat.WaveUnderline)
            fmt.setUnderlineColor(COLORS["current" if i == r else "open"])
            if i == r:
                fmt.setBackground(QtGui.QColor(255, 220, 200))
            es = QtWidgets.QTextEdit.ExtraSelection()
            es.cursor, es.format = cur, fmt
            sels.append(es)
        self.editor.text.setExtraSelections(sels)

    def show_current(self, r: int):
        sgs = self.suggestions()
        self.mark()
        self._buttons()
        if 0 <= r < len(sgs):
            cur = self._find_sg(sgs[r])
            if not cur.isNull():
                c = QtGui.QTextCursor(cur)
                c.setPosition(cur.selectionStart())
                self.editor.text.setTextCursor(c)
                self.editor.text.ensureCursorVisible()

    # ------------------------------------------------------------ rozhodnutí
    def _set_status(self, i: int, status: str):
        ch = self.chapter()
        ch["review"]["suggestions"][i]["status"] = status
        self.editor.mark_changed()

    def accept_current(self) -> bool:
        r = self.list.currentRow()
        sgs = self.suggestions()
        if not (0 <= r < len(sgs)) or sgs[r].get("status") != "open":
            return False
        sg = sgs[r]
        cur = self._find_sg(sg)
        if cur.isNull():
            QtWidgets.QMessageBox.information(self, tr("Návrhy redaktora"),
                                              tr("Tento text už v kapitole není (mezitím se změnil) – návrh odmítám."))
            self._set_status(r, "rejected")
            self.fill()
            return False
        self._replace(cur, sg["replacement"])  # zachová formátování okolí; Ctrl+Z vrátí
        self._set_status(r, "accepted")
        self.fill()
        return True

    def reject_current(self):
        r = self.list.currentRow()
        if 0 <= r < len(self.suggestions()):
            self._set_status(r, "rejected")
            self.fill()

    def accept_all(self):
        sgs = self.suggestions()
        cur = QtGui.QTextCursor(self.editor.text.document())
        cur.beginEditBlock()  # celé „přijmout vše“ vrátí jedno Ctrl+Z
        try:
            # odzadu: smazání dřívějšího výskytu neposune pořadí (occurrence) těch dalších
            todo = [i for i, sg in enumerate(sgs) if sg.get("status") == "open"]
            found = [(i, self._find_sg(sgs[i])) for i in todo]
            for i, c in sorted(found, key=lambda x: -x[1].selectionStart() if not x[1].isNull() else 0):
                if c.isNull():
                    self._set_status(i, "rejected")
                    continue
                cur.setPosition(c.selectionStart())
                cur.setPosition(c.selectionEnd(), QtGui.QTextCursor.KeepAnchor)
                self._replace(cur, sgs[i]["replacement"])
                self._set_status(i, "accepted")
        finally:
            cur.endEditBlock()
        self.fill()

    # ------------------------------------------------------------ kontrola
    def find_repeats(self):
        """🔁 Najít opakování: bez AI, v celé knize – nálezy přidá jako návrhy (přijmout = smazat)."""
        ed = self.editor
        ed.store_current()
        n = bw.add_repeat_suggestions(ed.project)
        if n:
            ed.mark_changed()
        total = sum(1 for ch in ed.project["chapters"] for sg in (ch.get("review") or {}).get("suggestions") or []
                    if sg.get("kind") == "opakování" and sg.get("status") == "open")
        chapters = sorted({i + 1 for i, ch in enumerate(ed.project["chapters"])
                           for sg in (ch.get("review") or {}).get("suggestions") or []
                           if sg.get("kind") == "opakování" and sg.get("status") == "open"})
        self.list.setCurrentRow(-1)
        self.fill()
        if not total:
            self.status.setText(tr("🔁 V knize jsem nenašel žádný odstavec ani věty napsané dvakrát."))
        else:
            self.status.setText(f"🔁 {tr('Zopakovaný text')}: {total}× – {tr('kapitoly')} "
                                f"{', '.join(map(str, chapters))}. {tr('Přepínejte kapitoly vlevo; Přijmout = smazat.')}")

    def run(self, whole: bool):
        ed = self.editor
        ed.store_current()
        proj, svc = ed.project, self.service.currentData()
        engines = (ed.app_cfg or {}).get("engines", {})
        idx = ed.cur
        self.cancel.clear()
        self.busy = True
        self._buttons()
        self.status.setText(tr("Redaktor čte…"))

        def work():
            backend = bw.make_backend(svc, engines, proj.get("language") or "čeština", lambda *_: None, self.cancel,
                                      proj.get("model") if svc == proj.get("service") else "")
            if whole:
                return bw.review_book(backend, proj, None, "suggest", lambda *_: None, cancel=self.cancel)
            res = bw.review_chapter(backend, proj, idx, "suggest")
            return res, backend.name

        def done(res, err):
            self.busy = False
            if err:
                self.status.setText("✗ " + str(err))
                self._buttons()
                return
            if not whole:
                r, name = res
                bw.apply_review(proj, idx, r, name)
            ed.mark_changed()
            self.list.setCurrentRow(-1)
            self.fill()

        run_bg(work, done, owner=self)

    def reject(self):
        self.cancel.set()
        self.editor.text.setExtraSelections([])
        super().reject()
