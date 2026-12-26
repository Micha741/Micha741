"""Okno knihy → Kniha → 🧭 Souvislost a děj: kontrola souvislosti (rozpory mezi kapitolami), časová osa
a mapa děje (postavy po kapitolách). Dvojklik skočí na kapitolu a citované místo v textu."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import book_writer as bw
import story_check as sc
from i18n import tr
from qt_common import bridge, label, run_bg
from qt_rewrite import SERVICES


def _item(text: str, data=None) -> QtWidgets.QTableWidgetItem:
    it = QtWidgets.QTableWidgetItem(text)
    it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
    it.setToolTip(text if len(text) > 40 else "")
    if data is not None:
        it.setData(QtCore.Qt.UserRole, data)
    return it


def _table(headers: list[str]) -> QtWidgets.QTableWidget:
    t = QtWidgets.QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().setVisible(False)
    t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
    t.setWordWrap(True)
    return t


class StoryCheckDialog(QtWidgets.QDialog):
    def __init__(self, editor, parent=None):
        super().__init__(parent or editor)
        self.editor = editor
        self.cancel = threading.Event()
        self.busy = False
        self.setWindowTitle(tr("🧭 Souvislost a děj"))
        # okno jde roztáhnout na celou obrazovku i minimalizovat (tabulky jsou široké)
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowMinMaxButtonsHint | QtCore.Qt.WindowCloseButtonHint)
        self.setSizeGripEnabled(True)
        scr = QtGui.QGuiApplication.primaryScreen()
        av = scr.availableGeometry() if scr else QtCore.QRect(0, 0, 1280, 800)
        self.resize(min(1000, av.width() - 40), min(680, av.height() - 60))
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(label(tr("AI projde knihu kapitolu po kapitole a u každé si zapíše, kdy a kde se odehrává, kdo v ní "
                               "je a co se stane. Přitom hledá rozpory s dřívějšími kapitolami (jiné jméno nebo vzhled "
                               "postavy, mrtvá postava se vrátí, čas nesedí…) a nakonec nedotažené dějové linky. Při "
                               "další kontrole projde jen změněné kapitoly a kapitoly po nich."), "Hint"))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel(tr("AI:")))
        self.service = QtWidgets.QComboBox()
        for name, key in SERVICES:
            self.service.addItem(tr(name), key)
        self.service.setCurrentIndex(max(0, self.service.findData(editor.project.get("service", "claude"))))
        row.addWidget(self.service)
        self.full = QtWidgets.QCheckBox(tr("znovu celou knihu"))
        self.full.setToolTip(tr("Projde znovu i kapitoly, které se od minulé kontroly nezměnily"))
        row.addWidget(self.full)
        row.addStretch(1)
        self.b_run = QtWidgets.QPushButton(tr("🧭 Zkontrolovat"))
        self.b_run.setDefault(True)
        self.b_run.clicked.connect(self.run)
        self.b_stop = QtWidgets.QPushButton(tr("⏹ Zastavit"))
        self.b_stop.setEnabled(False)
        self.b_stop.clicked.connect(self.cancel.set)
        row.addWidget(self.b_run)
        row.addWidget(self.b_stop)
        lay.addLayout(row)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        self.status = label("", "Hint")
        lay.addWidget(self.status)

        self.tabs = QtWidgets.QTabWidget()
        self.issues = _table([tr("Kap."), tr("Druh"), tr("Citace"), tr("Rozpor"), tr("Návrh opravy")])
        self.timeline = _table([tr("Kap."), tr("Kapitola"), tr("Kdy"), tr("Kde"), tr("Postavy"), tr("Co se stane")])
        self.people = QtWidgets.QTableWidget()
        self.people.verticalHeader().setDefaultSectionSize(22)
        self.people.setToolTip(tr("● = postava v kapitole vystupuje · dvojklikem přejdete na kapitolu"))
        for t, w in ((tr("🔎 Rozpory"), self.issues), (tr("🕒 Časová osa"), self.timeline),
                     (tr("🗺 Mapa postav"), self.people)):
            self.tabs.addTab(w, t)
            w.cellDoubleClicked.connect(lambda r, c, w=w: self.go(w, r, c))
        lay.addWidget(self.tabs, 1)
        bb = QtWidgets.QHBoxLayout()
        self.b_save = QtWidgets.QPushButton(tr("💾 Uložit přehled…"))
        self.b_save.setToolTip(tr("Časová osa, postavy po kapitolách a rozpory jako stránka HTML (otevře se v prohlížeči, "
                                  "jde vytisknout)"))
        self.b_save.clicked.connect(self.save_report)
        self.b_store = QtWidgets.QPushButton(tr("💾 Uložit do knihy"))
        self.b_store.setToolTip(tr("Rozpory, časovou osu a mapu postav uloží s knihou – při dalším otevření tu budou"))
        self.b_store.clicked.connect(self.store_in_book)
        bb.addWidget(self.b_store)
        bb.addWidget(self.b_save)
        bb.addStretch(1)
        close = QtWidgets.QPushButton(tr("Zavřít"))
        close.clicked.connect(self.reject)
        bb.addWidget(close)
        lay.addLayout(bb)
        self.fill()

    # ------------------------------------------------------------ zobrazení
    def fill(self):
        proj = self.editor.project
        entries = sc.story_map(proj)
        done = sum(1 for e in entries if e)
        issues = sc.all_issues(proj)
        self.issues.setRowCount(len(issues))
        for r, x in enumerate(issues):
            ch = x.get("chapter", -1)
            vals = [tr("kniha") if ch < 0 else str(ch + 1), tr(sc.KINDS.get(x.get("kind"), "")), x.get("quote") or "",
                    x.get("problem") or "", x.get("fix") or ""]
            for c, v in enumerate(vals):
                self.issues.setItem(r, c, _item(v, (ch, x.get("quote") or "")))
        self.timeline.setRowCount(len(entries))
        for r, e in enumerate(entries):
            vals = [str(r + 1), sc._title(proj, r), e.get("when") or "", e.get("place") or "",
                    ", ".join(e.get("characters") or []), "\n".join("• " + x for x in e.get("events") or [])]
            for c, v in enumerate(vals):
                self.timeline.setItem(r, c, _item(v, (r, "")))
        names, seen = sc.characters_map(proj)
        n = len(entries)
        self.people.clear()
        self.people.setRowCount(len(names))
        self.people.setColumnCount(n)
        self.people.setHorizontalHeaderLabels([str(i + 1) for i in range(n)])
        self.people.setVerticalHeaderLabels(names)
        for r, name in enumerate(names):
            for c in range(n):
                it = _item("●" if c in seen[name] else "", (c, name if c in seen[name] else ""))
                it.setTextAlignment(QtCore.Qt.AlignCenter)
                self.people.setItem(r, c, it)
        self.people.resizeColumnsToContents()
        for t, widths in ((self.issues, (44, 90, 200, 330)), (self.timeline, (44, 150, 140, 130, 160))):
            for c, w in enumerate(widths):
                t.setColumnWidth(c, w)
            t.horizontalHeader().setStretchLastSection(True)
            t.resizeRowsToContents()
        self.tabs.setTabText(0, tr("🔎 Rozpory") + f" ({len(issues)})")
        stale = sc.stale_from(proj)
        if not done:
            self.status.setText(tr("Kniha zatím nebyla zkontrolovaná."))
        elif stale < len(entries):
            self.status.setText(tr("Zkontrolováno {} z {} kapitol – od kapitoly {} se text změnil nebo ještě není "
                                   "zkontrolovaný.").format(min(done, stale), len(entries), stale + 1))
        else:
            self.status.setText(tr("Celá kniha je zkontrolovaná: {} možných rozporů.").format(len(issues)))
        self.b_save.setEnabled(bool(done))
        self.b_store.setEnabled(bool(done))

    def go(self, table: QtWidgets.QTableWidget, r: int, c: int):
        it = table.item(r, c)
        data = it.data(QtCore.Qt.UserRole) if it is not None else None
        if not data or data[0] < 0 or data[0] >= len(self.editor.project["chapters"]):
            return
        ch, quote = data
        self.editor.select_chapter(ch)
        if quote and table is self.issues:
            ed = self.editor.text
            for q in (quote, quote[:60], quote[:30]):
                cur = ed.document().find(q.strip(" „“\"'…"))
                if not cur.isNull():
                    ed.setTextCursor(cur)
                    ed.ensureCursorVisible()
                    break
        self.editor.activateWindow()

    # ------------------------------------------------------------ kontrola
    def run(self):
        ed = self.editor
        ed.store_current()
        proj, svc, full = ed.project, self.service.currentData(), self.full.isChecked()
        engines = (ed.app_cfg or {}).get("engines", {})
        self.cancel.clear()
        self._busy(True)
        prog = lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000)))  # noqa: E731
        log = lambda m: bridge().later(lambda: self.status.setText(m))  # noqa: E731

        def work():
            backend = bw.make_backend(svc, engines, proj.get("language") or "čeština", lambda *_: None, self.cancel,
                                      proj.get("model") if svc == proj.get("service") else "")
            return sc.run(backend, proj, full, log, prog, self.cancel)

        def done(_res, err):
            self._busy(False)
            ed.mark_changed()  # mapa se uloží do projektu knihy (i rozpracovaná po Zastavit)
            self.fill()
            if isinstance(err, sc.Cancelled):
                self.status.setText(tr("⏹ Zastaveno – hotové kapitoly zůstaly uložené, příště se pokračuje."))
            elif err:
                self.status.setText("⚠ " + str(err))

        run_bg(work, done, owner=self)

    def _busy(self, on: bool):
        self.busy = on
        self.b_run.setEnabled(not on)
        self.b_stop.setEnabled(on)
        self.bar.setVisible(on)
        if on:
            self.bar.setValue(0)

    def store_in_book(self):
        """Uloží knihu i s výsledkem kontroly (story_map je součástí projektu)."""
        try:
            self.editor.save()
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, tr("Uložit do knihy"), str(e))
            return
        self.status.setText(self.status.text().split("  ✓")[0] + "  ✓ " + tr("Uloženo do knihy."))

    def save_report(self):
        path = getattr(self.editor, "path", None)
        title = (self.editor.project.get("outline") or {}).get("title") or tr("Kniha")
        start = str(Path(path).with_name(bw.safe_name(title) + " – souvislost a děj.html")) if path else ""
        dst, _ = QtWidgets.QFileDialog.getSaveFileName(self, tr("Uložit přehled"), start, "HTML (*.html)")
        if not dst:
            return
        try:
            Path(dst).write_text(sc.report_html(self.editor.project), encoding="utf-8")
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, tr("Uložit přehled"), str(e))
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(dst))

    def reject(self):
        self.cancel.set()
        super().reject()
