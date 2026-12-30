"""Hlavní okno programu (Qt): Překlad, Napsat knihu, Nastavení."""

from __future__ import annotations

import os
import re
import sys
import threading
import time
import webbrowser
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import app as core
import book_options as bo
import book_writer as bw
import components
from claude_client import DEFAULT_MODEL, MODELS, Cancelled
from converters import DOC_ONLY_EXT, IMAGE_EXT, OUTPUT_FORMATS, SUPPORTED_EXT, find_ebook_convert
from free_engines import ENGINE_LABELS, OCR_LABELS, EngineError, GeminiEngine, OllamaEngine, find_tesseract
from guides import GUIDES
from qt_common import STYLESHEET, app_icon, ask_pdf_passwords, asset, bridge, emoji_icon, label, run_bg, set_status
import i18n
import skins
import updater
from qt_editor import HScroll, RibbonGroup, vline
from qt_textassist import TextAssist
from version import VERSION

Qt = QtCore.Qt


def h_title(text: str) -> QtWidgets.QLabel:
    return label(text, "PageTitle", wrap=False)


def scrolled(w: QtWidgets.QWidget) -> QtWidgets.QScrollArea:
    """Obsah s posuvníkem – když se okno zmenší, nic se neschová mimo obrazovku."""
    sa = QtWidgets.QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QtWidgets.QFrame.NoFrame)
    sa.setWidget(w)
    return sa


# offline balíčky nabízené v Nastavení (nejčastěji z angličtiny a němčiny do češtiny)
OFFLINE_PAIRS = [("en", "cs"), ("de", "en"), ("cs", "en"), ("en", "de"), ("fr", "en"), ("es", "en"), ("it", "en"),
                 ("pl", "en"), ("ru", "en"), ("sk", "en"), ("nl", "en"), ("pt", "en"), ("uk", "en"), ("hu", "en"),
                 ("en", "sk")]


def big_button(icon: str, text: str, tip: str = "", obj: str = "BigAction") -> QtWidgets.QToolButton:
    """Velké tlačítko pásu karet (ikona nad textem) jako ve Wordu."""
    b = QtWidgets.QToolButton()
    b.setObjectName(obj)
    b.setIcon(emoji_icon(icon))
    b.setIconSize(QtCore.QSize(28, 28))
    b.setText(text)
    b.setToolTip(tip)
    b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
    b.setMinimumWidth(92)
    return b


def ribbon_group(title: str, rows) -> "RibbonGroup":
    """Skupina pásu karet: řádky (popisek, prvek); prázdný popisek = prvek přes celou šířku."""
    g = RibbonGroup(title)
    for r, (text, w) in enumerate(rows):
        if text:
            g.grid.addWidget(QtWidgets.QLabel(text), r, 0)
            g.grid.addWidget(w, r, 1)
        else:
            g.grid.addWidget(w, r, 0, 1, 2)
    g.grid.setHorizontalSpacing(6)
    g.grid.setVerticalSpacing(4)
    return g


def ribbon_row(*groups) -> QtWidgets.QWidget:
    w = QtWidgets.QWidget()
    hl = QtWidgets.QHBoxLayout(w)
    hl.setContentsMargins(4, 6, 4, 2)
    hl.setSpacing(6)
    for i, g in enumerate(groups):
        if i:
            hl.addWidget(vline())
        hl.addWidget(g)
    hl.addStretch(1)
    return HScroll(w)


def doc_heading(text: str, hint: str) -> QtWidgets.QWidget:
    w = QtWidgets.QWidget()
    v = QtWidgets.QVBoxLayout(w)
    v.setContentsMargins(0, 8, 0, 2)
    v.setSpacing(0)
    v.addWidget(label(text, "DocHeading", wrap=False))
    v.addWidget(label(hint, "Hint"))
    return w


def paper_canvas(widgets) -> QtWidgets.QScrollArea:
    """Bílá „stránka“ na šedém pozadí (jako ve Wordu) s posuvníkem."""
    paper = QtWidgets.QFrame()
    paper.setObjectName("Paper")
    paper.setMaximumWidth(980)
    pl = QtWidgets.QVBoxLayout(paper)
    pl.setContentsMargins(56, 30, 56, 36)
    pl.setSpacing(6)
    for w in widgets:
        pl.addWidget(w)
    canvas = QtWidgets.QWidget()
    canvas.setObjectName("Canvas")
    cl = QtWidgets.QHBoxLayout(canvas)
    cl.setContentsMargins(24, 20, 24, 24)
    cl.addStretch(1)
    cl.addWidget(paper, 30)
    cl.addStretch(1)
    scroll = QtWidgets.QScrollArea()
    scroll.setObjectName("CanvasScroll")
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    scroll.setWidget(canvas)
    scroll.paper, scroll.canvas_layout = paper, cl
    return scroll


PAPER_WIDTH = 980


def set_paper_full_width(paper: QtWidgets.QWidget, canvas_layout: QtWidgets.QBoxLayout, full: bool) -> None:
    """Stránka uprostřed s šedými okraji (jako ve Wordu), nebo přes celou šířku okna."""
    paper.setMaximumWidth(16777215 if full else PAPER_WIDTH)
    canvas_layout.setContentsMargins(*((8, 8, 8, 8) if full else (24, 20, 24, 24)))
    canvas_layout.setStretch(0, 0 if full else 1)
    canvas_layout.setStretch(2, 0 if full else 1)


def primary(text: str) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setObjectName("Primary")
    return b


def ask_existing_project(parent, f) -> str | None | bool:
    """Kniha (DOCX, EPUB…), ze které už dřív vznikl projekt s úpravami (komiks, film, obrázky…): nabídne ho otevřít.
    Vrátí cestu k projektu, None = načíst knihu znovu ze souboru, False = zrušeno."""
    import book_import

    found = book_import.existing_projects(f)
    if not found:
        return None
    box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Question, "Otevřít knihu", (
        "K této knize už máte uložený projekt s vašimi úpravami (text, komiks, obrázkový film, obrázky…):\n{}\n\n"
        "Otevřít ho? Když knihu načtete znovu ze souboru, vznikne nový projekt bez těchto úprav.").format(found[0]),
        parent=parent)
    b_open = box.addButton("📂 Otevřít uložený projekt", QtWidgets.QMessageBox.AcceptRole)
    b_new = box.addButton("Načíst znovu ze souboru", QtWidgets.QMessageBox.DestructiveRole)
    box.addButton(QtWidgets.QMessageBox.Cancel)
    box.setDefaultButton(b_open)
    box.exec()
    if box.clickedButton() is b_open:
        return str(found[0])
    return None if box.clickedButton() is b_new else False


LIBRE_LOG_CLOSE_MS = 8000  # za jak dlouho se po úspěšné instalaci LibreTranslate zavře výpis pod tlačítky


class LogView(QtWidgets.QPlainTextEdit):
    appended = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setMaximumBlockCount(5000)
        self.setFont(QtGui.QFont("Consolas", 9))

    def log(self, text: str) -> None:
        """Bezpečné volání i z vlákna."""
        text = i18n.tr_lines(text)
        bridge().later(lambda: (self.appendPlainText(text), self.ensureCursorVisible(), self.appended.emit(text)))


class WorkPanel(QtWidgets.QWidget):
    """Průběh a záznam dole. Záznam jde skrýt – pak se při práci ukáže jen tenký proužek
    s poslední zprávou a po chybě se záznam ukáže sám."""

    def __init__(self, show_log: bool = True):
        super().__init__()
        bl = QtWidgets.QVBoxLayout(self)
        bl.setContentsMargins(8, 4, 8, 6)
        bl.setSpacing(4)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.logv = LogView()
        self.logv.setMinimumHeight(60)
        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(self.bar, 1)
        # průběžné využití grafické karty (Ollama / NVIDIA) – jen při práci, když je co ukázat
        self.hw = QtWidgets.QLabel()
        self.hw.setObjectName("Hint")
        self.hw.setToolTip("Využití grafické karty: kolik modelu Ollamy je v grafické kartě (jako „ollama ps“) "
                           "a vytížení a paměť karty NVIDIA. Obnovuje se každých 5 s.")
        self.hw.hide()
        # stav vpravo vedle proužku: (bez záznamu) poslední zpráva, hotovo % a odhad času – text v proužku je
        # stylem skrytý a barevné emoji z něj prosvítalo samo (např. jen „⚠“)
        self.msg = QtWidgets.QLabel()
        self.msg.setObjectName("Hint")
        self.msg.setTextFormat(Qt.PlainText)
        self.msg.setMaximumWidth(560)
        self.msg.hide()
        top.addWidget(self.msg)
        top.addWidget(self.hw)
        bl.addLayout(top)
        bl.addWidget(self.logv)
        self._hw_timer = QtCore.QTimer(self)
        self._hw_timer.setInterval(5000)
        self._hw_timer.timeout.connect(self._hw_tick)
        self._hw_running = False
        self.show_log = show_log
        self.busy = False
        self.error_shown = False
        self.logv.appended.connect(self._message)
        self._last = ""
        self._eta = ""
        self._start = 0.0
        self._start_value = None
        self.bar.valueChanged.connect(self._progress)
        self._update()

    @staticmethod
    def eta_text(elapsed: float, fraction: float) -> str:
        """Odhad zbývajícího času podle dosavadního tempa (až po chvíli, ať není nesmyslný)."""
        if fraction <= 0.02 or fraction >= 1 or elapsed < 20:
            return ""
        left = elapsed * (1 - fraction) / fraction
        if left < 60:
            return "zbývá méně než minuta"
        m = int(left // 60 + 0.5)
        return f"zbývá asi {m} min" if m < 60 else f"zbývá asi {m // 60} h {m % 60:02d} min"

    def _progress(self, value: int):
        import time

        if not self.busy or not self._start:
            return
        # po navázání (kniha od kapitoly 7) se počítá jen tempo od začátku tohoto běhu, ne dřívější kapitoly
        if self._start_value is None:
            self._start_value = value
        top = max(1, self.bar.maximum() - self._start_value)
        self._eta = self.eta_text(time.monotonic() - self._start, (value - self._start_value) / top)
        self._fmt()

    def _fmt(self):
        self.bar.setFormat("")  # nic do proužku (barevné emoji by prosvítalo průhledným textem)
        if not self.busy:
            self.msg.hide()
            return
        pct = int(round(100 * self.bar.value() / max(1, self.bar.maximum())))
        parts = [f"{pct} %"] + ([self._eta] if self._eta else [])
        if self._last and not self.show_log:
            parts.insert(0, self._last[:160])
        full = "  ·  ".join(parts)
        self.msg.setText(self.msg.fontMetrics().elidedText(full, Qt.ElideMiddle, self.msg.maximumWidth()))
        self.msg.setToolTip(self._last)
        self.msg.show()

    def _message(self, text: str):
        last = text.strip().splitlines()[-1] if text.strip() else ""
        self._last = last
        if not self.show_log:
            self._fmt()
            if last.startswith(("✗", "!")) or "chyba" in last.lower() or "error" in last.lower():
                self.error_shown = True  # chybu nesmí uživatel přehlédnout
                self._update()

    def set_log_visible(self, on: bool):
        self.show_log = on
        self.error_shown = False
        self._fmt()
        self._update()

    def set_busy(self, on: bool):
        import time

        self.busy = on
        self._start = time.monotonic() if on else 0.0
        self._start_value = None
        self._eta = ""
        if on:
            self.error_shown = False
            self._hw_timer.start()
            QtCore.QTimer.singleShot(1500, self._hw_tick)
        else:
            self._hw_timer.stop()
            self.hw.hide()
        self._fmt()
        self._update()

    def _hw_tick(self):
        """Zjistí využití grafické karty na pozadí (ollama ps / nvidia-smi trvá chvilku)."""
        if self._hw_running or not self.busy:
            return
        self._hw_running = True
        import gpu_monitor

        def done(text, _err):
            self._hw_running = False
            if self.busy and text:
                self.hw.setText(text)
                self.hw.show()

        run_bg(gpu_monitor.status_line, done, owner=self)

    def _update(self):
        log = self.show_log or self.error_shown
        self.logv.setVisible(log)
        self.setVisible(log or self.busy)
        if log:
            self.setMaximumHeight(16777215)
        else:
            self.setMaximumHeight(max(self.bar.sizeHint().height(), self.msg.sizeHint().height()) + 12)


def view_group(win: "MainWindow", key: str, panel: WorkPanel, paper, canvas_layout) -> "RibbonGroup":
    """Karta Zobrazení: stránka přes celou šířku a záznam průběhu (stav se pamatuje)."""
    opts = win.cfg.setdefault("view", {}).setdefault(key, {})
    full = QtWidgets.QCheckBox("Stránka přes celou šířku okna (bez šedých okrajů)")
    full.setChecked(bool(opts.get("full_width", False)))
    log = QtWidgets.QCheckBox("Zobrazit záznam průběhu dole")
    log.setToolTip("Když je vypnutý, při práci se ukáže jen proužek s poslední zprávou; při chybě se záznam "
                   "ukáže sám.")
    log.setChecked(bool(opts.get("log", True)))

    def apply(save=True):
        opts["full_width"], opts["log"] = full.isChecked(), log.isChecked()
        set_paper_full_width(paper, canvas_layout, full.isChecked())
        panel.set_log_visible(log.isChecked())
        if save:
            win.save_cfg()

    full.toggled.connect(lambda *_: apply())
    log.toggled.connect(lambda *_: apply())
    apply(save=False)
    g = ribbon_group("Zobrazení", [("", full), ("", log)])
    g.full_width, g.show_log = full, log
    return g


class FileList(QtWidgets.QListWidget):
    """Seznam souborů: přetahování myší, výběr více souborů (Ctrl, Shift, Ctrl+A), Delete odebere vybrané."""

    changed = QtCore.Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setMinimumHeight(130)
        self.files: list[str] = []
        self.skipped: list[str] = []
        self.itemSelectionChanged.connect(self.changed)

    def add(self, paths) -> int:
        """Přidá podporované soubory (složky projde včetně podsložek). Vrátí počet přidaných."""
        added = 0
        self.skipped = []
        for p in paths:
            path = Path(str(p))
            if path.is_dir():
                items = sorted(f for f in path.rglob("*") if f.is_file())
            else:
                items = [path]
            for f in items:
                fs = str(f)
                if f.suffix.lower() not in SUPPORTED_EXT:
                    if not path.is_dir():
                        self.skipped.append(f.name)
                    continue
                if fs in self.files:
                    continue
                self.files.append(fs)
                it = QtWidgets.QListWidgetItem(emoji_icon("📄"), f"{f.name}   —   {f.parent}")
                it.setData(Qt.UserRole, fs)
                it.setToolTip(fs)
                self.addItem(it)
                added += 1
        self.changed.emit()
        return added

    def all_selected(self) -> bool:
        return self.count() > 0 and len(self.selectedItems()) == self.count()

    def remove_selected(self):
        for item in self.selectedItems():
            self.files.remove(item.data(Qt.UserRole))
            self.takeItem(self.row(item))
        self.changed.emit()

    def clear_all(self):
        self.files.clear()
        self.clear()
        self.changed.emit()

    def toggle_select_all(self):
        if self.all_selected():
            self.clearSelection()
        else:
            self.selectAll()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace) and self.selectedItems():
            self.remove_selected()
            return
        super().keyPressEvent(e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dragMoveEvent(self, e):
        e.acceptProposedAction()

    def dropEvent(self, e):
        self.add(u.toLocalFile() for u in e.mimeData().urls())
        e.acceptProposedAction()

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.files:
            p = QtGui.QPainter(self.viewport())
            p.setPen(QtGui.QColor(skins.C("disabled_text")))
            p.drawText(self.viewport().rect(), Qt.AlignCenter,
                       "Přetáhněte sem soubory\n(EPUB, AZW3, KFX, MOBI, PDF, DOCX, TXT, RTF, JPG, PNG…)")


# ======================================================================== Překlad
class TranslatePage(QtWidgets.QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        cfg = win.cfg
        self.cancel = threading.Event()
        # ---------- prvky
        self.files = FileList()
        self.files.setMinimumHeight(220)
        self.files.setContextMenuPolicy(Qt.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self.files_menu)
        self.files.changed.connect(self.update_file_buttons)
        b_add = big_button("➕", "Přidat\nsoubory…", "V okně můžete vybrat víc souborů najednou (Ctrl+klik, "
                                                     "Shift+klik, Ctrl+A).")
        b_add.clicked.connect(self.pick)
        b_dir = big_button("📁", "Přidat\nsložku…", "Přidá všechny podporované soubory ze složky včetně podsložek.")
        b_dir.clicked.connect(self.pick_dir)
        self.b_selall = QtWidgets.QPushButton("☑ Vybrat vše")
        self.b_selall.setToolTip("Ctrl+A")
        self.b_selall.clicked.connect(self.files.toggle_select_all)
        self.b_remove = QtWidgets.QPushButton("➖ Odebrat vybrané")
        self.b_remove.setToolTip("Klávesa Delete")
        self.b_remove.clicked.connect(self.remove_files)
        for b in (self.b_selall, self.b_remove):
            b.setFixedWidth(190)  # šířka se nemění, když se text tlačítka přepne
        self.files_info = label("", "Hint", wrap=False)

        self.mode_translate = QtWidgets.QRadioButton("Přeložit")
        self.mode_convert = QtWidgets.QRadioButton("Jen převést formát / přepsat text z obrázku")
        (self.mode_convert if cfg.get("mode") == "convert" else self.mode_translate).setChecked(True)
        self.lang = QtWidgets.QComboBox()
        self.lang.setEditable(True)
        self.lang.addItems(core.LANGUAGES)
        self.lang.setCurrentText(cfg.get("lang", "čeština"))
        self.lang.setMinimumWidth(170)
        self.out_fmt = QtWidgets.QComboBox()
        for f in [core.SAME_FORMAT] + OUTPUT_FORMATS:  # hodnota v data – text se může přeložit
            self.out_fmt.addItem(f, f)
        self.out_fmt.setCurrentIndex(max(0, self.out_fmt.findData(cfg.get("out_fmt", core.SAME_FORMAT))))
        self.out_fmt.setMinimumWidth(170)
        self.engine = QtWidgets.QComboBox()
        for key, text in ENGINE_LABELS.items():
            self.engine.addItem(text, key)
        self.engine.setCurrentIndex(max(0, self.engine.findData(cfg.get("engine", "google"))))
        self.engine.setMinimumWidth(360)
        self.status = label("", wrap=False)
        self.ocr = QtWidgets.QComboBox()
        for key, text in OCR_LABELS.items():
            self.ocr.addItem(text, key)
        self.ocr.setCurrentIndex(max(0, self.ocr.findData(cfg.get("ocr", "tesseract"))))
        self.ocr.setMinimumWidth(230)
        self.ocr_lang = QtWidgets.QComboBox()
        self.ocr_lang.setEditable(True)
        self.ocr_lang.addItems(list(components.OCR_LANGUAGES) + ["eng+ces", "eng+deu"])
        self.ocr_lang.setCurrentText(cfg.get("ocr_lang", "eng"))
        # více obrázků najednou: jeden dokument (stránky za sebou), nebo každý obrázek vlastní soubor
        self.merge = QtWidgets.QRadioButton("📄 Všechny do jednoho dokumentu")
        self.merge.setToolTip("Obrázky se seřadí podle názvu (strana1, strana2 … strana10) a každý bude na nové "
                              "stránce jednoho DOCX – nebo vícestránkového PDF, když zvolíte výstup PDF")
        self.merge_separate = QtWidgets.QRadioButton("📑 Každý obrázek zvlášť")
        self.merge_separate.setToolTip("Každý obrázek se uloží do vlastního souboru (např. foto1 (čeština).docx)")
        (self.merge if cfg.get("merge_images", True) else self.merge_separate).setChecked(True)
        merge_w = QtWidgets.QWidget()
        mw = QtWidgets.QVBoxLayout(merge_w)
        mw.setContentsMargins(0, 0, 0, 0)
        mw.addWidget(self.merge)
        mw.addWidget(self.merge_separate)
        self.notes = QtWidgets.QPlainTextEdit(cfg.get("notes", ""))
        self.notes.setObjectName("DocText")
        self.notes.setPlaceholderText("Pokyny pro překlad – glosář, styl (Claude, Gemini, Ollama, OpenAI…)")
        self.notes.setMinimumHeight(110)
        self.start_btn = big_button("▶️", "Spustit", "Spustí překlad / převod všech souborů v seznamu", "BigPrimary")
        self.stop_btn = big_button("⏹️", "Zastavit", "Zastaví hned – hotové části překladu zůstanou uložené a příště se nepřekládají znovu")
        self.stop_btn.setEnabled(False)
        self.start_btn.clicked.connect(self.start)
        self.stop_btn.clicked.connect(lambda: self.stop_now(self.stop_btn))
        b_out = big_button("📂", "Výstupní\nsložka", "Otevře složku s výsledky")
        b_out.clicked.connect(self.open_output)

        # ---------- pás karet
        mode_w = QtWidgets.QWidget()
        ml = QtWidgets.QVBoxLayout(mode_w)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.addWidget(self.mode_translate)
        ml.addWidget(self.mode_convert)
        sel = RibbonGroup("Výběr")
        sel.grid.addWidget(self.b_selall, 0, 0)
        sel.grid.addWidget(self.b_remove, 1, 0)
        sel.grid.addWidget(self.files_info, 2, 0)
        add = RibbonGroup("Přidat")
        add.grid.addWidget(b_add, 0, 0)
        add.grid.addWidget(b_dir, 0, 1)
        files_tab = ribbon_row(add, sel)
        tr_tab = ribbon_row(
            ribbon_group("Režim", [("", mode_w)]),
            ribbon_group("Jazyk a formát", [("Cílový jazyk:", self.lang), ("Výstupní formát:", self.out_fmt)]))
        keys_btn = QtWidgets.QPushButton(emoji_icon("🔑"), " Klíče a návody…")
        keys_btn.setToolTip("Nastavení → Služby a klíče: klíče k překladačům, návody a test")
        keys_btn.clicked.connect(self.win.open_services)
        self.b_notes = QtWidgets.QPushButton(emoji_icon("📝"), " Pokyny pro překlad")
        self.b_notes.setCheckable(True)
        self.b_notes.setToolTip("Zobrazit nebo skrýt pole Pokyny pro překlad (glosář, styl) pod seznamem souborů")
        self.b_notes.toggled.connect(lambda on: self.set_notes_visible(on))
        self.b_gloss = QtWidgets.QPushButton(emoji_icon("📖"), " Glosář knihy…")
        self.b_gloss.setToolTip("Jména postav, místa a pojmy přeložené v celé knize vždy stejně")
        self.b_gloss.clicked.connect(self.open_glossary)
        engine_tab = ribbon_row(
            ribbon_group("Překladač", [("", self.engine), ("", self.status)]),
            ribbon_group("Nastavení služby", [("", keys_btn), ("", self.b_notes), ("", self.b_gloss)]))
        ocr_tab = ribbon_row(
            ribbon_group("Text z obrázků a skenů (OCR)", [("Rozpoznávání:", self.ocr),
                                                          ("Jazyk originálu:", self.ocr_lang)]),
            ribbon_group("Více obrázků najednou", [("", merge_w)]))
        ribbon = QtWidgets.QTabWidget()
        ribbon.setObjectName("Ribbon")
        ribbon.setDocumentMode(True)
        ribbon.addTab(files_tab, "Soubory")
        ribbon.addTab(tr_tab, "Překlad")
        self.engine_tab_index = ribbon.addTab(engine_tab, emoji_icon("🌐"), "Překladač")
        ribbon.addTab(ocr_tab, "Obrázky a OCR")
        ribbon.setCurrentIndex(1)
        self.ribbon = ribbon
        actions = RibbonGroup("Spustit")
        for i, b in enumerate((self.start_btn, self.stop_btn, b_out)):
            actions.grid.addWidget(b, 0, i)
        top = QtWidgets.QFrame()
        top.setObjectName("RibbonBar")
        tl = QtWidgets.QHBoxLayout(top)
        tl.setContentsMargins(0, 0, 8, 0)
        tl.addWidget(ribbon, 1)
        tl.addWidget(vline())
        tl.addWidget(actions)

        # ---------- stránka: soubory a pokyny
        self.notes_head = doc_heading("Pokyny pro překlad", "Nepovinné – glosář, jména, tykání/vykání, styl. Platí pro "
                                                            "Claude, Gemini, Ollama a OpenAI-kompatibilní služby.")
        canvas = paper_canvas([
            doc_heading("Soubory", "Přetáhněte sem soubory, nebo je přidejte na kartě Soubory. Pravé tlačítko "
                                   "a klávesa Delete fungují i v seznamu."),
            self.files,
            self.notes_head,
            self.notes,
        ])
        self.set_notes_visible(bool(cfg.get("show_notes", True)), save=False)

        # ---------- průběh a záznam dole
        bottom = self.work = WorkPanel()
        self.bar, self.logv = bottom.bar, bottom.logv
        self.view = view_group(win, "translate", bottom, canvas.paper, canvas.canvas_layout)
        ribbon.addTab(ribbon_row(self.view), "Zobrazení")
        split = QtWidgets.QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(canvas)
        split.addWidget(bottom)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 2)
        split.setSizes([560, 170])

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(top)
        outer.addWidget(split, 1)
        self.update_file_buttons()

        self.engine.currentIndexChanged.connect(self.refresh_status)
        self.engine.currentIndexChanged.connect(lambda *_: self.prestart_libre())
        QtCore.QTimer.singleShot(2000, self, self.prestart_libre)  # zvolený LibreTranslate se rozběhne hned
        self.ocr.currentIndexChanged.connect(self.refresh_status)
        self.refresh_status()

    READABLE = (".epub", ".docx", ".pdf", ".txt", ".mobi", ".azw3", ".fb2", ".odt", ".rtf", ".html", ".htm", ".pdb")

    def finished_dialog(self, res: list[str], skipped: list[str] | None = None):
        """Hotovo: u jednoho výsledku rovnou nabídnout Číst / Upravit (přeložit → číst, přeložit → upravit)."""
        box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Information, core.APP_NAME,
                                    f"Hotovo. Vytvořeno souborů: {len(res)}", parent=self)
        info = "\n".join(Path(r).name for r in res[:8]) + ("\n…" if len(res) > 8 else "")
        if skipped:
            info += (f"\n\nPřeskočeno – bez textu ({len(skipped)}):\n" + "\n".join(skipped[:8])
                     + ("\n…" if len(skipped) > 8 else ""))
        box.setInformativeText(info)
        b_read = b_edit = None
        if len(res) == 1 and Path(res[0]).suffix.lower() in self.READABLE:
            b_read = box.addButton("📖 Číst", QtWidgets.QMessageBox.AcceptRole)
            b_edit = box.addButton("✏️ Upravit", QtWidgets.QMessageBox.AcceptRole)
        b_dir = box.addButton("📂 Otevřít složku", QtWidgets.QMessageBox.ActionRole)
        box.addButton(QtWidgets.QMessageBox.Close)
        box.exec()
        clicked = box.clickedButton()
        if clicked is b_dir:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(Path(res[0]).parent)))
        elif b_read is not None and clicked is b_read:
            self.win.reader_page.open_independent(res[0], read=True)
        elif b_edit is not None and clicked is b_edit:
            self.win.reader_page.open_independent(res[0], read=False)

    def open_glossary(self):
        files = [f for f in self.files.files if Path(f).suffix.lower() not in IMAGE_EXT]
        if not files:
            QtWidgets.QMessageBox.information(self, "Glosář knihy", "Nejdřív přidejte knihu do seznamu souborů – "
                                              "glosář patří ke knize a cílovému jazyku.")
            return
        from qt_glossary import GlossaryDialog

        self.remember()
        sel = [it.data(Qt.UserRole) for it in self.files.selectedItems()] if hasattr(self.files, "selectedItems") else []
        GlossaryDialog(files, self.win.cfg, self, current=next((f for f in sel if f in files), "")).exec()

    def set_notes_visible(self, on: bool, save: bool = True):
        """Pokyny pro překlad zobrazit / skrýt (stav se pamatuje)."""
        self.notes_head.setVisible(on)
        self.notes.setVisible(on)
        if hasattr(self, "b_notes") and self.b_notes.isChecked() != on:
            self.b_notes.blockSignals(True)
            self.b_notes.setChecked(on)
            self.b_notes.blockSignals(False)
        if save:
            self.win.cfg["show_notes"] = on
            self.win.save_cfg()

    def open_output(self):
        """Otevře výstupní složku (z Nastavení), jinak složku prvního souboru v seznamu."""
        d = self.win.cfg.get("out_dir") or (str(Path(self.files.files[0]).parent) if self.files.files else "")
        if d and Path(d).is_dir():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(d))
        else:
            QtWidgets.QMessageBox.information(self, "Výstupní složka", "Výsledky se ukládají vedle originálů. "
                                                                     "Nejdřív přidejte soubory, nebo nastavte "
                                                                     "výstupní složku v Nastavení → Obecné.")

    def pick(self):
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED_EXT))
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "Vyberte soubory (víc najednou: Ctrl+klik, Shift+klik nebo Ctrl+A)",
            self.win.cfg.get("last_dir", ""), f"Podporované soubory ({exts});;Vše (*.*)")
        if files:
            self.win.cfg["last_dir"] = str(Path(files[0]).parent)
            self._added(self.files.add(files))

    def pick_dir(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, "Vyberte složku se soubory",
                                                       self.win.cfg.get("last_dir", ""))
        if d:
            self.win.cfg["last_dir"] = d
            n = self.files.add([d])
            self._added(n)
            if not n:
                self.logv.log(f"Ve složce {d} nejsou žádné podporované soubory (nebo už jsou v seznamu).")

    def _added(self, n: int):
        if self.files.skipped:
            self.logv.log("Nepodporovaný formát, přeskočeno: " + ", ".join(self.files.skipped))

    def remove_files(self):
        if self.files.all_selected():
            self.files.clear_all()
        else:
            self.files.remove_selected()

    def update_file_buttons(self):
        total, sel = self.files.count(), len(self.files.selectedItems())
        allsel = self.files.all_selected()
        self.b_remove.setText("🗑 Odebrat vše" if allsel and total > 1 else
                              f"➖ Odebrat vybrané ({sel})" if sel > 1 else "➖ Odebrat vybrané")
        self.b_remove.setEnabled(sel > 0)
        self.b_selall.setText("☐ Zrušit výběr" if allsel else "☑ Vybrat vše")
        self.b_selall.setEnabled(total > 0)
        word = "soubor" if total == 1 else "soubory" if 2 <= total <= 4 else "souborů"
        self.files_info.setText(f"{total} {word}" + (f", vybráno {sel}" if sel else "") if total else "")

    def files_menu(self, pos):
        m = QtWidgets.QMenu(self)
        m.addAction("➕ Přidat soubory…", self.pick)
        m.addAction("📁 Přidat složku…", self.pick_dir)
        m.addSeparator()
        m.addAction("Vybrat vše", self.files.selectAll, QtGui.QKeySequence.SelectAll).setEnabled(self.files.count() > 0)
        sel = self.files.selectedItems()
        m.addAction(self.b_remove.text(), self.remove_files, QtGui.QKeySequence.Delete).setEnabled(bool(sel))
        if len(sel) == 1:
            path = sel[0].data(Qt.UserRole)
            m.addSeparator()
            m.addAction("📂 Otevřít složku souboru",
                        lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(Path(path).parent))))
        m.exec(self.files.viewport().mapToGlobal(pos))

    def prestart_libre(self):
        """Zvolený překladač LibreTranslate (nainstalovaný, spouštění podle potřeby zapnuté): server se spustí
        na pozadí hned – po zapnutí programu i po přepnutí překladače, ať se nečeká až při překladu."""
        if self.engine.currentData() != "libre":
            return
        import libre_launcher

        sect = dict((self.win.cfg.get("engines") or {}).get("libre") or {})
        run_bg(lambda: libre_launcher.prestart(sect))

    def refresh_status(self):
        cfg = self.win.cfg
        e = self.engine.currentData()
        ok, text = core.service_ready(cfg, core.service_of(e))
        if e == "microsoft_doc" and ok and not cfg["engines"].get("microsoft", {}).get("endpoint"):
            ok, text = False, "chybí adresa „Překlad dokumentu“ – otevřete Nastavení"
        o = self.ocr.currentData()
        if o == "tesseract" and not cfg["paths"].get("tesseract"):
            text += " · Tesseract nenalezen (Nastavení → Součásti)"
        elif o in ("gemini", "claude") and not core.service_ready(cfg, o)[0]:
            text += f" · OCR {o}: chybí klíč"
        set_status(self.status, ok, text)

    def remember(self):
        cfg = self.win.cfg
        cfg.update(mode="translate" if self.mode_translate.isChecked() else "convert",
                   lang=self.lang.currentText().strip() or "čeština", out_fmt=self.out_fmt.currentData(),
                   engine=self.engine.currentData(), ocr=self.ocr.currentData(),
                   ocr_lang=self.ocr_lang.currentText().strip(), merge_images=self.merge.isChecked(),
                   notes=self.notes.toPlainText().strip())
        self.win.save_cfg()

    def stop_now(self, btn=None):
        """Zastavit: přeruší i rozpracovanou dávku (Ollama přestane počítat); hotové části překladu zůstanou
        v mezipaměti a příště se nepřekládají znovu."""
        if not self.cancel.is_set():
            self.cancel.set()
            if btn is not None:
                btn.setEnabled(False)
            self.logv.log("⏹ Zastavuji…")

    def start(self):
        files = list(self.files.files)
        if not files:
            QtWidgets.QMessageBox.warning(self, core.APP_NAME, "Nejdřív přidejte soubory.")
            return
        self.remember()
        cfg = self.win.cfg
        translate = cfg["mode"] == "translate"
        if any(Path(f).suffix.lower() in DOC_ONLY_EXT for f in files) and (
                cfg["engine"] != "microsoft_doc" or not translate):
            QtWidgets.QMessageBox.warning(self, core.APP_NAME, "PPTX, XLSX a MD umí přeložit jen překladač "
                                                               "„Microsoft – překlad celých dokumentů“.")
            return
        if not ask_pdf_passwords(self, files):  # PDF s heslem: zeptat se teď, ne až uprostřed převodu
            return
        self.cancel.clear()
        try:
            tr = core.build_translator(dict(cfg), translate,
                                       core.files_need_ocr(files, cfg["out_fmt"], translate, cfg["engine"]),
                                       self.logv.log, self.cancel)
        except Exception as ex:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, core.APP_NAME, str(ex))
            return
        self.start_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.bar.setValue(0)
        self.work.set_busy(True)

        def progress(f):
            bridge().later(lambda: self.bar.setValue(int(f * 1000)))

        skipped: list[str] = []

        def job():
            return core.run_jobs(files, translate, cfg["out_fmt"], tr, cfg.get("out_dir") or None,
                                 cfg["merge_images"], self.logv.log, progress,
                                 cfg["paths"].get("ebook_convert") or None, self.cancel, skipped)

        def done(res, err):
            self.start_btn.setEnabled(True)
            self.stop_btn.setEnabled(False)
            self.work.set_busy(False)
            if err:
                self.logv.log(f"Neočekávaná chyba: {err}")
            elif res:
                self.finished_dialog(res, skipped)
            elif skipped:
                QtWidgets.QMessageBox.information(
                    self, core.APP_NAME, "V obrázcích nebyl nalezen žádný text, nic se neuložilo.\n\n"
                    + "\n".join(skipped[:10]) + ("\n…" if len(skipped) > 10 else "")
                    + "\n\nZkuste jiný jazyk originálu (karta Obrázky a OCR), ostřejší snímek, nebo OCR Gemini / Claude.")

        run_bg(job, done)


# ================================================================== Napsat knihu
def overloaded(e: Exception) -> bool:
    """Služba je přetížená nebo dočasně mimo provoz (HTTP 500/502/503/504/529) – pomůže počkat."""
    t = str(e)
    return "přetížen" in t or "overloaded" in t.lower() or any(f"HTTP {c}" in t for c in (500, 502, 503, 504, 529))


BOOK_SERVICES = {
    "Claude (placené, nejlepší kvalita)": "claude",
    "Google Gemini (bezplatná úroveň s limity)": "gemini",
    "OpenAI-kompatibilní (DeepSeek, OpenAI, Mistral, OpenRouter…)": "openai",
    "Ollama (zdarma, v počítači)": "ollama",
    "llama.cpp (zdarma, v počítači bez Ollamy)": "llamacpp",
}


class BookPage(QtWidgets.QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        cfg = win.cfg
        self.project: dict | None = None
        self.path: Path | None = None
        self.cancel = threading.Event()
        self.busy = False
        self.editors = []

        ta_opts = win.cfg.setdefault("text_assist", {})
        # ---------- prvky (rozmístí je pás karet a stránka níže)
        self.cats: dict[str, QtWidgets.QComboBox] = {}
        for key, text, values in bo.CATEGORIES:
            cb = QtWidgets.QComboBox()
            cb.setEditable(True)
            cb.addItems([""] + values)
            cb.setMaxVisibleItems(25)
            cb.setMinimumWidth(190)
            cb.lineEdit().setPlaceholderText("(nevybráno)")
            cb.currentTextChanged.connect(self.on_category)
            self.cats[key] = cb
        self.extra = QtWidgets.QLineEdit()
        self.extra.setMinimumWidth(260)
        self.extra.setPlaceholderText("např. hodně dialogů, krátké kapitoly s napínavým koncem")
        self.mature = label("", "Warn")
        self.blang = QtWidgets.QComboBox()
        self.blang.setEditable(True)
        self.blang.addItems(core.LANGUAGES)
        self.blang.setCurrentText(cfg.get("lang", "čeština"))
        self.service = QtWidgets.QComboBox()
        for text, key in BOOK_SERVICES.items():
            self.service.addItem(text, key)
        self.service.setCurrentIndex(max(0, self.service.findData(cfg.get("book_service", "claude"))))
        # redaktor: druhý model zkontroluje / opraví každou napsanou kapitolu
        self.reviewer = QtWidgets.QComboBox()
        self.reviewer.addItem("— bez kontroly —", "")
        for text, key in BOOK_SERVICES.items():
            self.reviewer.addItem(text.split(" (")[0], key)
        self.reviewer.setCurrentIndex(max(0, self.reviewer.findData(cfg.get("book_reviewer", ""))))
        self.reviewer.setToolTip("Jiný model (redaktor) po každé kapitole text zkontroluje – např. píše Claude "
                                 "a opravuje Gemini. Model redaktora se bere z ⚙ Nastavení dané služby.")
        self.review_mode = QtWidgets.QComboBox()
        for key, (text, tip) in bw.REVIEW_MODES.items():
            self.review_mode.addItem(text, key)
            self.review_mode.setItemData(self.review_mode.count() - 1, tip, Qt.ToolTipRole)
        self.review_mode.setCurrentIndex(max(0, self.review_mode.findData(cfg.get("book_review_mode", "suggest"))))
        self.reviewer.currentIndexChanged.connect(self._reviewer_changed)
        self.review_mode.currentIndexChanged.connect(self._reviewer_changed)
        self.review_mode.setEnabled(bool(self.reviewer.currentData()))
        self.model = QtWidgets.QComboBox()
        for text, mid in MODELS.items():
            self.model.addItem(text, mid)
        # model ostatních služeb (Gemini, OpenAI-kompatibilní, Ollama): vlastní název, uloží se do Nastavení
        self.omodel = QtWidgets.QComboBox()
        self.omodel.setEditable(True)
        self.omodel.setInsertPolicy(QtWidgets.QComboBox.NoInsert)
        self.omodel.setMinimumContentsLength(18)
        self.omodel.lineEdit().editingFinished.connect(self.on_other_model)
        self.omodel.activated.connect(lambda *_: self.on_other_model())
        self.model_stack = QtWidgets.QStackedWidget()
        self.model_stack.addWidget(self.model)
        self.model_stack.addWidget(self.omodel)
        self.model_stack.setSizePolicy(QtWidgets.QSizePolicy.Preferred, QtWidgets.QSizePolicy.Fixed)
        self.model_label = QtWidgets.QLabel("Model Claude:")
        self.nchap = QtWidgets.QSpinBox()
        self.nchap.setRange(1, 60)
        self.nchap.setValue(int(cfg.get("book_chapters", 12)))
        self.nwords = QtWidgets.QSpinBox()
        self.nwords.setRange(500, 8000)
        self.nwords.setSingleStep(100)
        self.nwords.setValue(int(cfg.get("book_words", 2500)))
        self.svc_status = label("")  # zalamuje se, aby úzké okno nebylo širší než obrazovka
        self.est = label("", "Hint")
        self.fmts = {}
        for f in ("epub", "docx", "pdf", "azw3", "mobi", "odt", "rtf", "txt"):
            c = QtWidgets.QCheckBox(f.upper())
            c.setChecked(f in ("epub", "docx"))
            self.fmts[f] = c
        self.bdir = QtWidgets.QLineEdit(cfg.get("out_dir") or str(Path.home() / "Documents" / "Knihy"))
        self.bdir.setMinimumWidth(260)
        pick = QtWidgets.QPushButton("📁 Vybrat…")
        pick.clicked.connect(lambda: (d := QtWidgets.QFileDialog.getExistingDirectory(self, "Složka knih"))
                             and self.bdir.setText(d))

        def big(icon, text, tip, obj="BigAction"):
            b = QtWidgets.QToolButton()
            b.setObjectName(obj)
            b.setIcon(emoji_icon(icon))
            b.setIconSize(QtCore.QSize(28, 28))
            b.setText(text)
            b.setToolTip(tip)
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setMinimumWidth(92)
            return b

        self.b_outline = big("🧭", "1. Navrhnout\nosnovu", "AI navrhne název, postavy a obsah kapitol", "BigPrimary")
        self.b_write = big("✍️", "2. Napsat\nknihu", "AI napíše knihu kapitolu po kapitole podle osnovy",
                           "BigPrimary")
        self.b_stop = big("⏹️", "Zastavit", "Zastaví psaní (rozepsaná kniha zůstane uložená)")
        self.b_edit = big("✏️", "Upravit\nknihu", "Otevře okno knihy s úpravami ve stylu Wordu")
        self.b_review = big("🧑‍🏫", "Zkontrolovat\nkapitoly", "Redaktor (jiný model z „Rozsah a služba“) projde "
                                                         "už napsané kapitoly a opraví je nebo napíše připomínky")
        self.b_sequel = big("📚", "Další\ndíl", "Připraví zadání pro pokračování: původní zadání, děj, postavy a co se "
                                               "stalo v kapitolách. Zadání pak upravíte a navrhnete osnovu nového dílu.")
        self.b_load = big("📂", "Otevřít\nrozepsanou", "Pokračovat v rozepsané knize (*.kniha.json)")

        # ---------- pás karet
        def group(title, rows):
            g = RibbonGroup(title)
            for r, (text, w) in enumerate(rows):
                if text:
                    g.grid.addWidget(text if isinstance(text, QtWidgets.QWidget) else QtWidgets.QLabel(text), r, 0)
                    g.grid.addWidget(w, r, 1)
                else:
                    g.grid.addWidget(w, r, 0, 1, 2)
            g.grid.setHorizontalSpacing(6)
            g.grid.setVerticalSpacing(4)
            return g

        def ribbon_row(*groups):
            w = QtWidgets.QWidget()
            hl = QtWidgets.QHBoxLayout(w)
            hl.setContentsMargins(4, 6, 4, 2)
            hl.setSpacing(6)
            for i, g in enumerate(groups):
                if i:
                    hl.addWidget(vline())
                hl.addWidget(g)
            hl.addStretch(1)
            return HScroll(w)

        c = self.cats
        style_tab = ribbon_row(
            group("Žánr", [("Žánr:", c["genre"]), ("Pro koho:", c["audience"])]),
            group("Vyprávění", [("Vypravěč:", c["narrator"]), ("Tempo:", c["tempo"])]),
            group("Atmosféra", [("Tón:", c["tone"]), ("Prostředí:", c["setting"])]),
            group("Jazyk a přání", [("Jazyk:", c["language_style"]), ("Další přání:", self.extra)]))
        fmt_w = QtWidgets.QWidget()
        fg = QtWidgets.QGridLayout(fmt_w)
        fg.setContentsMargins(0, 0, 0, 0)
        for i, cb in enumerate(self.fmts.values()):
            fg.addWidget(cb, i // 4, i % 4)
        dir_w = QtWidgets.QWidget()
        dl = QtWidgets.QHBoxLayout(dir_w)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.addWidget(self.bdir, 1)
        dl.addWidget(pick)
        scope_tab = ribbon_row(
            group("Kniha", [("Jazyk knihy:", self.blang), ("Kapitol:", self.nchap), ("Slov na kapitolu:", self.nwords)]),
            group("Umělá inteligence", [("Služba:", self.service), (self.model_label, self.model_stack)]),
            group("Redaktor – kontrola jiným modelem", [("Kontroluje:", self.reviewer), ("Co dělá:", self.review_mode)]))
        self.b_kdp = big("📦", "Vydat na\nAmazon KDP…", "Tiskové PDF, obálka s hřbetem, popis a klíčová slova "
                                                       "pro Amazon, rozbor recenzí podobných knih")
        self.b_kdp.clicked.connect(self.open_kdp)
        kdp_grp = RibbonGroup("Tištěná kniha")
        kdp_grp.grid.addWidget(self.b_kdp, 0, 0)
        out_tab = ribbon_row(
            group("Uložit hotovou knihu do formátů", [("", fmt_w)]),
            group("Výstupní složka", [("", dir_w)]), kdp_grp)
        # karta Soubor (jako ve Wordu): nová, otevřít, uložit, uložit jako, naposledy otevřené
        self.b_new = big("📄", "Nová\nkniha", "Začít novou knihu (Ctrl+N)")
        self.b_save = big("💾", "Uložit", "Uložit knihu – popis, žánr, rozsah i osnovu (Ctrl+S)")
        self.b_saveas = big("🗂️", "Uložit\njako…", "Uložit knihu pod jiným názvem nebo jinam (Ctrl+Shift+S)")
        self.b_load.setText("Otevřít…")
        self.b_load.setToolTip("Otevřít uloženou nebo rozepsanou knihu *.kniha.json (Ctrl+O)")
        filegrp = RibbonGroup("Soubor")
        for i, b in enumerate((self.b_new, self.b_load, self.b_save, self.b_saveas)):
            filegrp.grid.addWidget(b, 0, i)
        self.recent_grp = RibbonGroup("Naposledy otevřené")
        self.recent_grp.setMinimumWidth(320)
        self.path_info = label("", "Hint")
        self.path_info.setMaximumWidth(420)
        file_tab = ribbon_row(filegrp, self.recent_grp)
        # karta Kniha: navrhnout osnovu, napsat, zastavit, upravit
        steps = RibbonGroup("Kniha")
        for i, b in enumerate((self.b_outline, self.b_write, self.b_stop, self.b_edit, self.b_review, self.b_sequel)):
            steps.grid.addWidget(b, 0, i)
        cur = RibbonGroup("Otevřená kniha")
        cur.grid.addWidget(self.path_info, 0, 0)
        book_tab = ribbon_row(steps, cur)
        ribbon = QtWidgets.QTabWidget()
        ribbon.setObjectName("Ribbon")
        ribbon.setDocumentMode(True)
        ribbon.addTab(file_tab, "Soubor")
        self.book_tab_index = ribbon.addTab(book_tab, emoji_icon("📘"), "Kniha")
        ribbon.addTab(style_tab, "Žánr a styl")
        self.scope_tab_index = ribbon.addTab(scope_tab, "Rozsah a služba")
        self.out_tab_index = ribbon.addTab(out_tab, emoji_icon("💾"), "Výstupní formáty")
        ribbon.setCurrentIndex(self.book_tab_index)
        self.ribbon = ribbon
        top = QtWidgets.QFrame()
        top.setObjectName("RibbonBar")
        tl = QtWidgets.QHBoxLayout(top)
        tl.setContentsMargins(0, 0, 8, 0)
        tl.addWidget(ribbon, 1)

        # informační řádek pod pásem (jako ve Wordu)
        info = QtWidgets.QFrame()
        info.setObjectName("InfoBar")
        il = QtWidgets.QHBoxLayout(info)
        il.setContentsMargins(14, 4, 14, 4)
        il.addWidget(self.svc_status, 1)
        il.addWidget(label("·", "Hint", wrap=False))
        il.addWidget(self.est, 1)
        il.addWidget(self.mature)
        # řádek se ukáže na pár sekund (při otevření a při změně osnovy, popisu, rozsahu nebo služby) a pak se
        # skryje, ať nezabírá místo; zůstane, když něco chybí (klíč…)
        self.info = info
        self._info_timer = QtCore.QTimer(self)
        self._info_timer.setSingleShot(True)
        self._info_timer.setInterval(self.INFO_SECONDS * 1000)
        self._info_timer.timeout.connect(self._hide_info)

        # ---------- stránka s popisem a osnovou
        def heading(text, hint):
            w = QtWidgets.QWidget()
            v = QtWidgets.QVBoxLayout(w)
            v.setContentsMargins(0, 8, 0, 2)
            v.setSpacing(0)
            v.addWidget(label(text, "DocHeading", wrap=False))
            v.addWidget(label(hint, "Hint"))
            return w

        self.desc = QtWidgets.QPlainTextEdit()
        self.desc.setObjectName("DocText")
        self.desc.setPlaceholderText("O čem kniha je, hlavní postavy, prostředí, pro koho je, jak má skončit… "
                                     "(stačí kolem 20 vět)")
        self.desc.setMinimumHeight(220)
        self.desc_assist = TextAssist(self.desc, ta_opts, win.save_cfg)
        self.outline = QtWidgets.QPlainTextEdit()
        self.outline.setObjectName("DocText")
        self.outline.setPlaceholderText("Sem se vloží osnova po kliknutí na „1. Navrhnout osnovu“. "
                                        "Můžete ji upravit, přidat nebo ubrat kapitoly.")
        self.outline.setMinimumHeight(320)
        self.outline_assist = TextAssist(self.outline, ta_opts, win.save_cfg, extra_menu=self._outline_menu)
        for ed in (self.desc, self.outline):
            ed.setFont(QtGui.QFont("Georgia", 12))

        paper = QtWidgets.QFrame()
        paper.setObjectName("Paper")
        paper.setMaximumWidth(PAPER_WIDTH)
        pl = QtWidgets.QVBoxLayout(paper)
        pl.setContentsMargins(56, 36, 56, 40)
        pl.setSpacing(6)
        pl.addWidget(heading("Popis knihy", "O čem kniha je – stačí kolem 20 vět. Žánr a styl vyberte nahoře "
                                            "v pásu karet."))
        pl.addWidget(self.desc)
        pl.addSpacing(10)
        pl.addWidget(heading("Osnova", "Kapitoly ve tvaru „1. Název — obsah“. Vznikne tlačítkem "
                                       "„1. Navrhnout osnovu“ a můžete ji upravit. Délku jedné kapitoly "
                                       "změníte pravým tlačítkem na jejím řádku (v osnově pak „[4000 slov]“)."))
        pl.addWidget(self.outline)
        canvas = QtWidgets.QWidget()
        canvas.setObjectName("Canvas")
        cl = QtWidgets.QHBoxLayout(canvas)
        cl.setContentsMargins(24, 20, 24, 24)
        cl.addStretch(1)
        cl.addWidget(paper, 30)
        cl.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName("CanvasScroll")
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setWidget(canvas)

        # ---------- průběh a záznam dole
        bottom = self.work = WorkPanel()
        self.bar, self.logv = bottom.bar, bottom.logv
        self.view = view_group(win, "book", bottom, paper, cl)
        ribbon.addTab(ribbon_row(self.view), "Zobrazení")
        split = QtWidgets.QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(scroll)
        split.addWidget(bottom)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 1)
        split.setSizes([640, 100])

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(top)
        outer.addWidget(info)
        for ed in (self.desc, self.outline):  # úprava popisu nebo osnovy (scénáře) → řádek s odhadem znovu
            ed.textChanged.connect(self.flash_info)
        outer.addWidget(split, 1)

        self.b_outline.clicked.connect(self.do_outline)
        self.b_write.clicked.connect(self.do_write)
        self.b_stop.clicked.connect(self.stop_now)
        self.b_edit.clicked.connect(self.open_editor)
        self.b_sequel.clicked.connect(self.start_sequel)
        self.b_review.clicked.connect(self.do_review)
        self.b_load.clicked.connect(self.do_load)
        self.b_new.clicked.connect(self.new_book)
        self.b_save.clicked.connect(lambda: self.save_book(False))
        self.b_saveas.clicked.connect(lambda: self.save_book(True))
        for seq, fn in (("Ctrl+S", lambda: self.save_book(False)), ("Ctrl+Shift+S", lambda: self.save_book(True)),
                        ("Ctrl+O", self.do_load), ("Ctrl+N", self.new_book)):
            sc = QtGui.QShortcut(QtGui.QKeySequence(seq), self, activated=fn)
            sc.setContext(Qt.WidgetWithChildrenShortcut)  # jen na stránce Napsat knihu
        self.rebuild_recent()
        self.update_path_info()
        self.outline.textChanged.connect(self.update_buttons)
        for sig in (self.service.currentIndexChanged, self.model.currentIndexChanged, self.nchap.valueChanged,
                    self.nwords.valueChanged):
            sig.connect(self.on_service)
        for ed in (self.nchap, self.nwords):
            ed.editingFinished.connect(self.remember_scope)
            ed.valueChanged.connect(lambda *_: self._scope_timer.start())
        self._scope_timer = QtCore.QTimer(self)  # uložit až chvíli po poslední změně, ne při každém kliknutí
        self._scope_timer.setSingleShot(True)
        self._scope_timer.setInterval(800)
        self._scope_timer.timeout.connect(self.remember_scope)
        self.on_service()
        self.update_buttons()

    # --------------------------------------------------------------- pomocné
    def parts(self) -> dict:
        return {k: cb.currentText() for k, cb in self.cats.items()}

    def full_style(self) -> str:
        return bo.compose_style(self.parts(), self.extra.text())

    def on_category(self, *_):
        self.mature.setText(bo.MATURE_NOTE if bo.is_mature(self.parts()) else "")

    def writer(self) -> bw.BookWriter:
        cfg = self.win.cfg
        svc = self.service.currentData()
        language = self.blang.currentText().strip() or "čeština"
        if svc == "claude":
            c = cfg["engines"].get("claude", {})
            key = c.get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
            if not key:
                raise EngineError("Chybí Claude API klíč – zadejte ho v Nastavení (je tam i Návod).")
            backend = bw.ClaudeBackend(key, self.model.currentData(), language, self.logv.log, self.cancel)
        else:
            eng = core.make_engine(svc, language, cfg["engines"].get(svc, {}), "")
            backend = bw.EngineBackend(eng, self.cancel)
        return bw.BookWriter(backend, language, self.logv.log, reviewer=self.reviewer_backend(language),
                             review_mode=self.review_mode.currentData())

    def reviewer_backend(self, language: str):
        """Redaktor: druhý model (služba z „Kontroluje“, model z Nastavení dané služby), nebo None."""
        rsvc = self.reviewer.currentData()
        if not rsvc:
            return None
        try:
            return bw.make_backend(rsvc, self.win.cfg["engines"], language, self.logv.log, self.cancel)
        except Exception as e:  # noqa: BLE001 – chybí klíč apod.
            raise EngineError(f"Redaktor ({self.reviewer.currentText()}): {e}") from e

    def _reviewer_changed(self, *_):
        self.review_mode.setEnabled(bool(self.reviewer.currentData()))
        self.win.cfg["book_reviewer"] = self.reviewer.currentData()
        self.win.cfg["book_review_mode"] = self.review_mode.currentData()
        self.win.save_cfg()

    def review_note(self, wr) -> str:
        if wr.reviewer is None:
            return ""
        what = {"fix": "opraví text", "suggest": "navrhne opravy (přijmete je v okně knihy)"}.get(
            wr.review_mode, "napíše připomínky")
        return (f"Redaktor {wr.reviewer.name} každou kapitolu zkontroluje a {what} – u placených služeb to "
                "znamená zhruba stejný počet tokenů navíc u redaktora.\n\n")

    def do_review(self):
        """🧑‍🏫 Zkontrolovat kapitoly: redaktor projde napsané kapitoly (opraví je nebo napíše připomínky)."""
        proj, path = self.project, self.path
        if not proj or not proj.get("chapters") or not path:
            return
        if self.path and self.open_editor_for(self.path):
            QtWidgets.QMessageBox.warning(self, "Zkontrolovat kapitoly", "Kniha je otevřená v editoru. Nejdřív "
                                          "editor uložte a zavřete – jinak by se úpravy navzájem přepsaly.")
            return
        if not self.reviewer.currentData():
            QtWidgets.QMessageBox.information(
                self, "Zkontrolovat kapitoly", "Vyberte redaktora na kartě „Rozsah a služba“ → „Redaktor – kontrola "
                                               "jiným modelem“ (např. píše Claude, kontroluje Gemini).")
            self.ribbon.setCurrentIndex(self.scope_tab_index)
            return
        language = proj.get("language") or self.blang.currentText().strip() or "čeština"
        try:
            reviewer = self.reviewer_backend(language)
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Zkontrolovat kapitoly", str(e))
            return
        mode = self.review_mode.currentData()
        done_before = sum(1 for ch in proj["chapters"] if ch.get("review"))
        again = False
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Zkontrolovat kapitoly")
        box.setIcon(QtWidgets.QMessageBox.Icon.Question)
        what = {"fix": "opraví text (původní verze zůstane uložená)",
                "suggest": "navrhne jednotlivé opravy – text se nezmění, v okně knihy (🧑‍🏫 Návrhy redaktora) "
                           "je uvidíte barevně a každou přijmete nebo odmítnete"}.get(mode, "napíše připomínky")
        box.setText(f"Redaktor {reviewer.name} projde napsané kapitoly a {what}.")
        go = box.addButton("Zkontrolovat" + (" zbývající" if done_before else ""), QtWidgets.QMessageBox.AcceptRole)
        all_b = box.addButton("Znovu všechny", QtWidgets.QMessageBox.ActionRole) if done_before else None
        box.addButton("Zrušit", QtWidgets.QMessageBox.RejectRole)
        if done_before:
            box.setInformativeText(f"Už zkontrolováno: {done_before} z {len(proj['chapters'])} kapitol.")
        box.exec()
        if box.clickedButton() is all_b and all_b is not None:
            again = True
        elif box.clickedButton() is not go:
            return
        formats = [f for f, c in self.fmts.items() if c.isChecked()] or ["docx"]
        ebook_convert = self.win.cfg["paths"].get("ebook_convert") or None
        self.cancel.clear()
        self.set_busy(True)
        self.bar.setValue(0)

        def job():
            try:
                stats = bw.review_book(reviewer, proj, path, mode, self.logv.log,
                                       lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000))),
                                       self.cancel, again)
            except Cancelled:
                return "stopped", []
            files = bw.export(proj, path.parent, formats, self.logv.log, ebook_convert) \
                if stats["fixed"] and len(proj["chapters"]) == len(proj["outline"]["chapters"]) else []
            return stats, files

        def done(res, err):
            self.set_busy(False)
            self.logv.log(reviewer.cost_summary())
            if err:
                self.logv.log(f"✗ {err}")
                return
            stats, files = res
            if stats == "stopped":
                self.logv.log("Zastaveno. Zkontrolované kapitoly jsou uložené.")
                return
            self.logv.log(f"✓ Redaktor hotov: opraveno {stats['fixed']}, s připomínkami {stats['notes']}"
                          + (f", nepovedlo se {stats['failed']}" if stats["failed"] else "") + " kapitol"
                          + (f"; {stats['suggested']} návrhů oprav – otevřete knihu (✏ Upravit knihu → "
                             "🧑‍🏫 Návrhy redaktora) a rozhodněte o nich." if stats["suggested"] else "."))
            for f in files:
                self.logv.log(f"✓ Uloženo: {f}")

        run_bg(job, done)

    def _outline_menu(self, menu: QtWidgets.QMenu, cursor: QtGui.QTextCursor):
        """Pravé tlačítko na řádku kapitoly v osnově: délka jen této kapitoly."""
        block = cursor.block()
        line = block.text()
        if not bw.CHAPTER_LINE_RE.match(line) or "KAPITOLY:" not in self.outline.toPlainText()[:cursor.position()]:
            return
        title, words = bw.split_words(bw.CHAPTER_LINE_RE.match(line).group(2))
        menu.addAction(f"📏 Délka kapitoly „{title[:30]}“…", lambda: self.ask_chapter_words(block, words))
        if words:
            menu.addAction("Použít výchozí délku (Slov na kapitolu)",
                           lambda: self.set_chapter_words(block, None))

    def ask_chapter_words(self, block: QtGui.QTextBlock, current: int | None):
        n, ok = QtWidgets.QInputDialog.getInt(
            self, "Délka kapitoly", "Kolik slov má mít tato kapitola?\n"
            "(ostatní kapitoly mají výchozí délku z „Slov na kapitolu“)",
            current or self.nwords.value(), 100, 20000, 100)
        if ok:
            self.set_chapter_words(block, n)

    def set_chapter_words(self, block: QtGui.QTextBlock, words: int | None):
        new = bw.set_line_words(block.text(), words)
        if new is None:
            return
        c = QtGui.QTextCursor(block)
        c.movePosition(QtGui.QTextCursor.StartOfBlock)
        c.movePosition(QtGui.QTextCursor.EndOfBlock, QtGui.QTextCursor.KeepAnchor)
        c.insertText(new)

    def remember_scope(self, *_):
        """Počet kapitol a délka kapitoly zůstanou nastavené i po zavření programu."""
        cfg = self.win.cfg
        if (cfg.get("book_chapters"), cfg.get("book_words")) != (self.nchap.value(), self.nwords.value()):
            cfg["book_chapters"], cfg["book_words"] = self.nchap.value(), self.nwords.value()
            self.win.save_cfg()

    INFO_SECONDS = 5

    def open_kdp(self):
        """📦 Vydat na Amazon KDP… – okno s tiskovým PDF, obálkou, popisem a rozborem recenzí."""
        if not self.project or not (self.project.get("outline") or {}).get("chapters"):
            QtWidgets.QMessageBox.information(self, "Vydat na Amazon KDP",
                                              "Nejdřív otevřete nebo napište knihu (karta Soubor nebo Kniha).")
            return
        from qt_kdp import KdpDialog

        KdpDialog(self).exec()

    def flash_info(self, *_):
        """Ukáže informační řádek (služba, odhad rozsahu a ceny) a za INFO_SECONDS ho zase skryje."""
        if not hasattr(self, "info"):
            return
        self.info.show()
        self._info_timer.start()

    def _hide_info(self):
        if self.svc_status.text().startswith("⚠"):  # chybí klíč apod. – nesmí zmizet
            return
        self.info.hide()

    def on_service(self, *_):
        cfg = self.win.cfg
        svc = self.service.currentData()
        ok, text = core.service_ready(cfg, svc)
        model = self.model.currentData() if svc == "claude" else self.service_model(svc)
        self.show_model_row(svc, model)
        set_status(self.svc_status, ok, f"{text} · model: {model}")
        try:
            self.est.setText(self.writer().estimate(self.nchap.value(), self.nwords.value()))
        except Exception as e:  # noqa: BLE001
            self.est.setText(str(e))
        self.flash_info()

    MODEL_SUGGESTIONS = {"gemini": [GeminiEngine.DEFAULT_MODEL],
                         "ollama": [OllamaEngine.DEFAULT_MODEL, "aya-expanse:8b", "gemma3:4b"],
                         "openai": ["deepseek-chat", "gpt-4o-mini", "mistral-large-latest"],
                         "llamacpp": ["gemma3-12b", "qwen3-8b", "aya-8b", "gemma3-4b"]}
    MODEL_NAMES = {"claude": "Claude", "gemini": "Gemini", "ollama": "Ollama", "openai": "služby",
                   "llamacpp": "llama.cpp"}

    def service_model(self, svc: str) -> str:
        sect = self.win.cfg["engines"].get(svc, {})
        return (sect.get("model") or "").strip() or {
            "gemini": GeminiEngine.DEFAULT_MODEL, "ollama": OllamaEngine.DEFAULT_MODEL,
            "llamacpp": "gemma3-12b"}.get(svc, "")

    def show_model_row(self, svc: str, model: str):
        """Řádek Model ukazuje model zvolené služby (ne pořád Claude)."""
        self.model_label.setText(f"Model {self.MODEL_NAMES.get(svc, '')}:".replace("  ", " "))
        if svc == "claude":
            self.model_stack.setCurrentWidget(self.model)
            return
        self.model_stack.setCurrentWidget(self.omodel)
        self.omodel.blockSignals(True)
        self.omodel.clear()
        installed = []
        if svc == "ollama":
            installed = getattr(self, "_ollama_installed", None)
            if installed is None:  # stažené modely zjistit jednou na pozadí (jako „ollama list“)
                self._ollama_installed = []
                self._load_ollama_models()
                installed = []
        for m in dict.fromkeys(([model] if model else []) + installed + self.MODEL_SUGGESTIONS.get(svc, [])):
            self.omodel.addItem(m)
        self.omodel.setCurrentText(model)
        self.omodel.lineEdit().setPlaceholderText("název modelu, např. deepseek-chat" if svc == "openai" else "")
        self.omodel.setToolTip("Model této služby – stejné nastavení jako v Nastavení → Služby a klíče. "
                               "Můžete napsat i jiný název (Ollama: ollama list).")
        self.omodel.blockSignals(False)

    def _load_ollama_models(self):
        from free_engines import ollama_models

        url = (self.win.cfg["engines"].get("ollama", {}).get("url") or "http://localhost:11434").strip()

        def done(models, err):
            if err or not models:
                return
            self._ollama_installed = list(models)
            if self.service.currentData() == "ollama":
                self.show_model_row("ollama", self.service_model("ollama"))

        run_bg(lambda: ollama_models(url), done, owner=self)

    def on_other_model(self):
        svc = self.service.currentData()
        if svc == "claude":
            return
        new = self.omodel.currentText().strip()
        if not new or new == self.service_model(svc):
            return
        self.win.cfg["engines"].setdefault(svc, {})["model"] = new
        field = getattr(getattr(self.win, "settings", None), "fields", {}).get(svc, {}).get("model")
        if isinstance(field, QtWidgets.QLineEdit):  # Nastavení ukazuje totéž (a při uložení to nepřepíše)
            field.setText(new)
        self.win.save_cfg()
        self.on_service()

    def update_buttons(self):
        has_outline = bool(self.outline.toPlainText().strip())
        has_text = bool(self.project and self.project["chapters"])
        self.b_outline.setEnabled(not self.busy)
        self.b_write.setEnabled(not self.busy and has_outline)
        if self.path and self.open_editor_for(self.path):
            self.b_write.setToolTip("Kniha je otevřená v editoru – nejdřív ho zavřete.")
        else:
            self.b_write.setToolTip("")
        self.b_stop.setEnabled(self.busy)
        self.b_load.setEnabled(not self.busy)
        for b in (self.b_new, self.b_save, self.b_saveas):
            b.setEnabled(not self.busy)
        self.b_edit.setEnabled(not self.busy and has_text)
        self.b_review.setEnabled(not self.busy and has_text)
        self.b_sequel.setEnabled(not self.busy and bool(self.project and (self.project.get("outline") or {}).get("title")))

    def set_busy(self, on: bool):
        self.busy = on
        self.work.set_busy(on)
        self.update_buttons()

    def stop_now(self):
        """Zastavit: přeruší i rozepsanou kapitolu (Ollama přestane počítat); hotové části zůstanou uložené."""
        if self.busy and not self.cancel.is_set():
            self.cancel.set()
            self.b_stop.setEnabled(False)
            self.logv.log("⏹ Zastavuji… (hotové kapitoly i části kapitoly zůstanou uložené)")

    def book_dir(self) -> Path:
        d = Path(self.bdir.text().strip() or Path.home() / "Documents" / "Knihy")
        d.mkdir(parents=True, exist_ok=True)
        return d

    def new_project(self, outline: dict):
        proj = {"description": self.desc.toPlainText().strip(), "style": self.full_style(),
                "style_parts": self.parts(), "style_extra": self.extra.text().strip(),
                "language": self.blang.currentText().strip() or "čeština", "service": self.service.currentData(),
                "model": self.model.currentData(), "words": self.nwords.value(), "outline": outline, "chapters": []}
        if self.project is not None and self.path and not self.project.get("chapters"):
            path = self.path  # kniha už je uložená (zatím bez kapitol) – osnova do stejného souboru
        else:
            path = self.book_dir() / (bw.safe_name(outline["title"]) + bw.PROJECT_SUFFIX)
            n = 2
            while path.exists():
                path = self.book_dir() / f"{bw.safe_name(outline['title'])} ({n}){bw.PROJECT_SUFFIX}"
                n += 1
        seq = getattr(self, "_sequel_meta", None)
        if seq:  # nový díl: série a číslo dílu do metadat, odkaz na předchozí díl
            proj["metadata"] = {"series": seq["series"], "series_index": seq["series_index"]}
            proj["previous_part"] = seq.get("previous", "")
            self._sequel_meta = None
        self.project, self.path = proj, path
        bw.save_project(path, proj)
        self.remember_recent(path)
        self.update_path_info()
        self.logv.log(f"Osnova uložena: {path}")

    # ------------------------------------------------------------------ akce
    def do_outline(self):
        text = self.desc.toPlainText().strip()
        if len(text) < 30:
            QtWidgets.QMessageBox.warning(self, "Napsat knihu", "Napište popis knihy (aspoň pár vět).")
            return
        try:
            wr = self.writer()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Napsat knihu", str(e))
            return
        self.cancel.clear()
        self.set_busy(True)
        style = self.full_style()

        def done(o, err):
            self.set_busy(False)
            if err:
                self.logv.log(f"✗ {err}")
                return
            self.outline.setPlainText(bw.outline_to_text(o))
            try:
                self.new_project(o)
            except Exception as e:  # noqa: BLE001
                self.logv.log(f"! Osnovu se nepodařilo uložit: {e}")
            self.update_buttons()
            self.logv.log("✓ Osnova je hotová. Projděte ji, případně upravte, a klikněte na „2. Napsat knihu“.")

        run_bg(lambda: wr.make_outline(text, self.nchap.value(), self.nwords.value(), style), done)

    def do_write(self):
        try:
            outline = bw.text_to_outline(self.outline.toPlainText())
        except bw.BookError as e:
            QtWidgets.QMessageBox.critical(self, "Napsat knihu", str(e))
            return
        formats = [f for f, c in self.fmts.items() if c.isChecked()] or ["docx"]
        if self.path and self.open_editor_for(self.path):
            QtWidgets.QMessageBox.warning(
                self, "Napsat knihu", "Kniha je otevřená v editoru. Nejdřív editor uložte a zavřete – "
                                      "jinak by se psaní AI a vaše úpravy navzájem přepsaly.")
            return
        proj = self.project
        if proj is None:
            self.new_project(outline)
        elif proj["outline"] != outline:
            done = len(proj["chapters"])
            if not done:
                proj.update(outline=outline, words=self.nwords.value(), style=self.full_style(),
                            style_parts=self.parts(), style_extra=self.extra.text().strip(),
                            description=self.desc.toPlainText().strip(),
                            language=self.blang.currentText().strip() or "čeština")
                bw.save_project(self.path, proj)
            else:
                old = proj["outline"]["chapters"]

                def key(c):
                    return c["title"].strip(), c.get("summary", "").strip()

                same = done <= len(outline["chapters"]) and all(
                    key(old[i]) == key(outline["chapters"][i]) for i in range(done))
                if not same:  # změnila se už napsaná kapitola
                    box = QtWidgets.QMessageBox(self)
                    box.setWindowTitle("Napsat knihu")
                    box.setIcon(QtWidgets.QMessageBox.Icon.Question)
                    box.setText(f"V osnově jste změnil(a) i kapitoly, které už jsou napsané ({done}).")
                    box.setInformativeText("Napsané kapitoly můžete ponechat a pokračovat dál, nebo začít psát "
                                           "celou knihu znovu (jako nový soubor – původní zůstane).")
                    keep = box.addButton("Ponechat napsané a pokračovat", QtWidgets.QMessageBox.AcceptRole)
                    restart = box.addButton("Začít znovu od 1. kapitoly", QtWidgets.QMessageBox.DestructiveRole)
                    box.addButton("Zrušit", QtWidgets.QMessageBox.RejectRole)
                    box.setDefaultButton(keep)
                    box.exec()
                    if box.clickedButton() is restart:
                        self.new_project(outline)
                    elif box.clickedButton() is not keep:
                        return
                if self.project is proj:
                    proj["outline"] = outline
                    bw.save_project(self.path, proj)
                    self.logv.log(f"Osnova upravena – {done} napsaných kapitol zůstává, pokračuje se "
                                  f"kapitolou {done + 1}.")
                    if done >= len(outline["chapters"]) and not bw.pending_chapters(proj):
                        QtWidgets.QMessageBox.information(
                            self, "Napsat knihu", "Všechny kapitoly z osnovy už jsou napsané. Pro další "
                                                  "kapitoly je přidejte na konec osnovy.")
                        return
        proj, path = self.project, self.path
        n = len(outline["chapters"])
        if n != self.nchap.value() and not proj["chapters"]:
            ans = QtWidgets.QMessageBox.question(
                self, "Napsat knihu",
                f"Osnova má {n} kapitol, ale v „Rozsah a služba“ je nastaveno {self.nchap.value()}.\n\n"
                "Počet kapitol určuje osnova. Pokračovat s osnovou tak, jak je?\n\n"
                "(Pro jiný počet klikněte na Ne a nechte znovu „1. Navrhnout osnovu“, nebo kapitoly "
                "v osnově přidejte či smažte.)")
            if ans != QtWidgets.QMessageBox.Yes:
                return
        if int(proj.get("words", 0)) != self.nwords.value():  # délku kapitoly jde změnit i po návrhu osnovy
            old_words = proj.get("words")
            proj["words"] = self.nwords.value()
            bw.save_project(path, proj)
            self.logv.log(f"Délka kapitoly změněna z {old_words} na {proj['words']} slov"
                          + (" (platí pro kapitoly, které se teprve napíšou)." if proj["chapters"] else "."))
        try:
            wr = self.writer()
            estimate = wr.estimate(n, bw.total_words(proj) // n)
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Napsat knihu", str(e))
            return
        self.win.cfg["book_service"] = self.service.currentData()
        self.win.save_cfg()
        if QtWidgets.QMessageBox.question(
                self, "Napsat knihu", f"Napsat {bw.chapters_left(proj)} kapitol?\n\n{estimate}\n\n"
                                      f"{self.review_note(wr)}"
                                      f"Rozepsaná kniha se průběžně ukládá do:\n{path}") != QtWidgets.QMessageBox.Yes:
            return
        self.cancel.clear()
        self.set_busy(True)
        self.bar.setValue(int(bw.chapters_written(proj) / n * 1000))
        ebook_convert = self.win.cfg["paths"].get("ebook_convert") or None

        log = self.logv.log
        cancel = self.cancel

        def job():
            waits = 0
            while True:
                try:
                    wr.write(proj, path, lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000))))
                    break
                except Cancelled:
                    return "stopped"
                except Exception as e:  # noqa: BLE001
                    # služba přetížená (HTTP 503…) – napsané kapitoly jsou uložené, počkat a psát dál
                    if not overloaded(e) or waits >= len(self.OVERLOAD_WAITS):
                        raise
                    pause = self.OVERLOAD_WAITS[waits]
                    waits += 1
                    log(f"⏳ {e}\n   Napsané kapitoly ({len(proj['chapters'])}) jsou uložené – zkusím psát dál "
                        f"za {pause // 60} min (pokus {waits} z {len(self.OVERLOAD_WAITS)}; Zastavit přeruší).")
                    if cancel.wait(pause):
                        return "stopped"
            return bw.export(proj, path.parent, formats, self.logv.log, ebook_convert)

        def done(files, err):
            self.set_busy(False)
            self.logv.log(wr.backend.cost_summary())
            if wr.reviewer is not None:
                self.logv.log("Redaktor – " + wr.reviewer.cost_summary())
            if err:
                self.logv.log(f"✗ {err}")
                self.offer_partial(proj, path, formats, ebook_convert, err)
                return
            if files == "stopped":
                self.logv.log("Zastaveno. Rozepsaná kniha je uložená – pokračujte tlačítkem „2. Napsat knihu“ "
                              "nebo později přes Soubor → Otevřít.")
                return
            for f in files:
                self.logv.log(f"✓ Uloženo: {f}")
            if QtWidgets.QMessageBox.question(self, "Napsat knihu", "Kniha je hotová.\n\n" + "\n".join(files)
                                              + "\n\nOtevřít ji v editoru?") == QtWidgets.QMessageBox.Yes:
                self.open_editor()

        run_bg(job, done)

    OVERLOAD_WAITS = (120, 300, 600, 900)  # s – přetížená služba: počkat a psát dál (celkem asi 30 min)

    def offer_partial(self, proj, path, formats, ebook_convert, err):
        """Psaní se zastavilo chybou: napsané kapitoly nabídnout hned – pokračovat, otevřít, nebo uložit soubor."""
        done, total = bw.chapters_written(proj), len(proj["outline"]["chapters"])
        if not done:
            return
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Napsat knihu")
        box.setIcon(QtWidgets.QMessageBox.Icon.Warning)
        box.setText(f"Psaní se zastavilo, ale {done} z {total} kapitol je napsaných a uložených.")
        box.setInformativeText(f"{err}\n\nMůžete pokračovat (napíší se jen chybějící kapitoly), otevřít napsané "
                               "kapitoly v editoru, nebo je uložit jako soubor (DOCX/EPUB…) už teď.")
        again = box.addButton("▶ Pokračovat v psaní", QtWidgets.QMessageBox.AcceptRole)
        edit = box.addButton("📖 Otevřít v editoru", QtWidgets.QMessageBox.ActionRole)
        save = box.addButton("💾 Uložit napsané", QtWidgets.QMessageBox.ActionRole)
        box.addButton("Zavřít", QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(again)
        box.exec()
        b = box.clickedButton()
        if b is again:
            self.do_write()
        elif b is edit:
            self.open_editor()
        elif b is save:
            try:
                files = bw.export(proj, path.parent, formats, self.logv.log, ebook_convert)
            except Exception as e:  # noqa: BLE001
                self.logv.log(f"✗ {e}")
                return
            for f in files:
                self.logv.log(f"✓ Uloženo ({done} z {total} kapitol): {f}")

    def do_load(self):
        import book_import

        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Otevřít knihu", str(self.book_dir()),
                                                     book_import.OPEN_FILTER)
        if f:
            self.load_path(f)

    def load_path(self, f) -> bool:
        import book_import

        if self.busy:
            return False
        if not book_import.is_project(f):
            return self.ask_open_kind(f)
        try:
            proj = bw.load_project(f)
        except UnicodeDecodeError:
            QtWidgets.QMessageBox.critical(self, "Otevřít knihu", "Soubor není projekt knihy z Překladače.")
            self.forget_recent(f)
            return False
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Otevřít knihu", f"Knihu se nepodařilo otevřít:\n{e}")
            self.forget_recent(f)
            return False
        return self.show_project(proj, f)

    def ask_open_kind(self, f) -> bool:
        kind = self.choose_open_kind(f)
        if kind == "desc":
            return self.load_description(f)
        if kind == "book":
            self.import_book(f)
            return True
        return False

    def choose_open_kind(self, f) -> str | None:
        """Dokument (TXT, DOCX…) může být zadání knihy, nebo hotová kniha k úpravám – zeptat se."""
        import book_import

        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Otevřít")
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setText(f"Jak otevřít soubor „{Path(f).name}“?")
        box.setInformativeText(
            "📝 Popis knihy – text se načte do Popisu knihy jako zadání. Osnovu a knihu pak navrhne AI – stejné "
            "zadání tak můžete vyzkoušet s různými službami a modely.\n\n"
            "📖 Hotová kniha – soubor se rozdělí na kapitoly a otevře k úpravám, čtení nebo předčítání.")
        b_desc = box.addButton("📝 Jako popis knihy", QtWidgets.QMessageBox.AcceptRole)
        b_book = box.addButton("📖 Jako hotovou knihu", QtWidgets.QMessageBox.AcceptRole)
        box.addButton("Zrušit", QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(b_desc if book_import.looks_like_description(f) else b_book)
        box.exec()
        return {b_desc: "desc", b_book: "book"}.get(box.clickedButton())

    def load_description(self, f) -> bool:
        """Text souboru do Popisu knihy jako zadání nové knihy (žánr, styl a rozsah zůstanou)."""
        import book_import

        has = self.desc.toPlainText().strip() or self.outline.toPlainText().strip()
        if has and QtWidgets.QMessageBox.question(
                self, "Načíst popis knihy",
                "Načíst text jako zadání nové knihy?\n\nPopis a osnova v okně se nahradí (uložené soubory "
                "zůstanou beze změny). Žánr, styl, rozsah a služba zůstanou nastavené – stejné zadání tak jde "
                "zkusit s jiným modelem.") != QtWidgets.QMessageBox.Yes:
            return False
        if not ask_pdf_passwords(self, [f]):
            return False
        conv = self.win.cfg["paths"].get("ebook_convert") or None
        self.set_busy(True)

        def done(text, err):
            self.set_busy(False)
            if err:
                QtWidgets.QMessageBox.critical(self, "Načíst popis knihy", f"Soubor se nepodařilo načíst:\n{err}")
                return
            self.project, self.path = None, None
            self._sequel_meta = None
            self.outline.clear()
            self.bar.setValue(0)
            self.desc.setPlainText(text)
            self.update_buttons()
            self.update_path_info()
            n = len(text.split())
            self.logv.log(f"✓ Popis knihy načten ze souboru {Path(f).name} ({n} slov). Dál: 1. Navrhnout osnovu.")
            if n > 3000:
                self.logv.log("  ! Popis je dlouhý – AI ho pošle celý v každém požadavku (delší a dražší psaní).")
            self.desc.setFocus()

        run_bg(lambda: book_import.description_from_file(f, conv), done, owner=self)
        return True

    def import_book(self, f, then=None):
        """Hotová kniha (DOCX, EPUB, TXT, MOBI…) → nový projekt *.kniha.json vedle ní, pak jde upravit v editoru.
        then = co udělat po načtení místo dotazu na otevření v editoru (např. otevřít ve čtečce)."""
        import book_import

        if self.win.editor is not None and not self.win.close_editor():
            return
        old = ask_existing_project(self, f)
        if old is False:
            return
        if old:
            if not self.load_path(old):
                return
            if then is not None:
                then()
            return
        if not ask_pdf_passwords(self, [f]):
            return
        self.logv.log(f"Otevírám knihu {Path(f).name} – rozděluji na kapitoly…")
        self.set_busy(True)
        conv = self.win.cfg["paths"].get("ebook_convert") or None

        def job():
            proj = book_import.import_book(f, conv)
            dst = book_import.project_path_for(f)
            bw.save_project(dst, proj, backup=False)
            return proj, dst

        def done(res, err):
            self.set_busy(False)
            if err:
                QtWidgets.QMessageBox.critical(self, "Otevřít knihu", f"Knihu se nepodařilo otevřít:\n{err}")
                return
            proj, dst = res
            self.show_project(proj, dst)
            n = len(proj["chapters"])
            if then is not None:
                then()
                return
            self.logv.log(f"✓ Kniha {Path(f).name} načtena: {n} kapitol. Uložena jako projekt {dst} – "
                          "upravíte ji tlačítkem Upravit knihu.")
            if QtWidgets.QMessageBox.question(
                    self, "Otevřít knihu",
                    f"Kniha má {n} kapitol a je uložená jako projekt:\n{dst}\n\nOtevřít ji v editoru?"
            ) == QtWidgets.QMessageBox.Yes:
                self.open_editor()

        run_bg(job, done, owner=self)

    def show_project(self, proj: dict, f) -> bool:
        ed = self.open_editor_for(f)
        if ed is not None:  # kniha je otevřená v editoru – platí jeho (novější) stav, ne soubor na disku
            ed.store_current()
            proj = ed.project
        self.project, self.path = proj, Path(f)
        self._sequel_meta = None
        self.desc.setPlainText(proj.get("description", ""))
        parts = proj.get("style_parts") or {}
        for key, cb in self.cats.items():
            cb.setCurrentText(parts.get(key, ""))
        self.extra.setText(proj.get("style_extra", "") if parts else proj.get("style", ""))
        self.blang.setCurrentText(proj.get("language", "čeština"))
        self.nwords.setValue(int(proj.get("words", 2500)))
        n = len(proj["outline"].get("chapters", []))
        if n:
            self.nchap.setValue(n)
        i = self.model.findData(proj.get("model"))
        if i >= 0:
            self.model.setCurrentIndex(i)
        i = self.service.findData(proj.get("service", "claude"))
        if i >= 0:
            self.service.setCurrentIndex(i)
        self.bdir.setText(str(Path(f).parent))
        # rozpracovaná (i neúplná) osnova se ukládá jako text, aby se úpravy neztratily
        self.outline.setPlainText(proj.get("outline_text") or (bw.outline_to_text(proj["outline"]) if n else ""))
        self.remember_recent(f)
        self.update_buttons()
        self.update_path_info()
        self.logv.log(f"Otevřeno: {f} – napsáno {len(proj['chapters'])} z {n} kapitol.")
        return True

    def start_sequel(self):
        """Další díl: zadání podle této knihy; nový díl se uloží jako nová kniha (původní zůstane beze změny)."""
        if self.busy or not self.project:
            return
        if self.path:
            self.save_book(False)  # aby se neztratily úpravy zadání původní knihy
        brief, series = bw.sequel_brief(self.project)
        prev = self.path
        self.project, self.path = None, None
        self._sequel_meta = {**series, "previous": str(prev) if prev else ""}
        self.desc.setPlainText(brief)
        self.outline.clear()
        self.bar.setValue(0)
        self.update_buttons()
        self.update_path_info()
        self.logv.log(f"📚 Zadání pro {series['series_index']}. díl připraveno – upravte popis (hlavně konec: o čem má "
                      "nový díl být) a klikněte na 1. Navrhnout osnovu. Původní kniha zůstala beze změny.")
        c = self.desc.textCursor()
        c.movePosition(c.MoveOperation.End)
        self.desc.setTextCursor(c)
        self.desc.setFocus()

    def new_book(self):
        if self.busy:
            return
        has = self.desc.toPlainText().strip() or self.outline.toPlainText().strip()
        if has and QtWidgets.QMessageBox.question(
                self, "Nová kniha", "Začít novou knihu?\n\nPopis a osnova se vyprázdní. Pokud je chcete "
                                    "zachovat, nejdřív klikněte na Uložit.") != QtWidgets.QMessageBox.Yes:
            return
        self.project, self.path = None, None
        self._sequel_meta = None
        self.desc.clear()
        self.outline.clear()
        for cb in self.cats.values():
            cb.setCurrentText("")
        self.extra.clear()
        self.bar.setValue(0)
        self.update_buttons()
        self.update_path_info()
        self.desc.setFocus()

    def _sync_from_editor(self):
        """Kniha otevřená v editoru je jen jedna: karta Napsat knihu převezme jeho projekt (scény filmu, komiks,
        postavy, místa…), aby se při uložení odsud – i „Uložit jako“ na jiný disk – neuložila starší kopie."""
        ed = self.open_editor_for(self.path)
        if ed is not None:
            ed.store_current()
            self.project = ed.project
        return ed

    def gather_project(self) -> dict:
        """Projekt podle toho, co je právě v okně (popis, žánr, rozsah, služba, osnova)."""
        self._sync_from_editor()
        proj = dict(self.project) if self.project else {"chapters": [],
                                                        "outline": {"title": "", "synopsis": "", "characters": [],
                                                                    "chapters": []}}
        proj.update(description=self.desc.toPlainText().strip(), style=self.full_style(),
                    style_parts=self.parts(), style_extra=self.extra.text().strip(),
                    language=self.blang.currentText().strip() or "čeština", service=self.service.currentData(),
                    model=self.model.currentData(), words=self.nwords.value())
        text = self.outline.toPlainText()
        proj["outline_text"] = text
        try:
            outline = bw.text_to_outline(text)
        except bw.BookError:
            outline = None
        done = len(proj.get("chapters", []))
        if outline and (not done or (done <= len(outline["chapters"]) and all(
                (outline["chapters"][i]["title"], outline["chapters"][i]["summary"]) ==
                (proj["outline"]["chapters"][i]["title"], proj["outline"]["chapters"][i].get("summary", ""))
                for i in range(done)))):
            proj["outline"] = outline
        return proj

    def save_book(self, as_new: bool = False) -> bool:
        if self.busy:
            return False
        proj = self.gather_project()
        path = self.path
        if as_new or path is None:
            title = proj["outline"].get("title") or "Nová kniha"
            start = str((Path(path).parent if path else self.book_dir()) / (bw.safe_name(title) + bw.PROJECT_SUFFIX))
            f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Uložit knihu jako", start,
                                                         f"Kniha (*{bw.PROJECT_SUFFIX})")
            if not f:
                return False
            if not f.endswith(bw.PROJECT_SUFFIX):  # „Kniha“, „Kniha.kniha“ i „Kniha.json“ → „Kniha.kniha.json“
                for ext in (".json", ".kniha"):
                    if f.endswith(ext):
                        f = f[:-len(ext)]
                f += bw.PROJECT_SUFFIX
            path = Path(f)
        ed = self.open_editor_for(self.path)
        try:
            if ed is not None:  # editor má stejnou knihu: uloží ji on (do nového souboru), dál pracuje s ním
                proj["outline"] = ed.project["outline"]
                ed.project.update(proj)
                proj = ed.project
                ed.path = path
                ed.save()
                ed._update_title()
            else:
                bw.save_project(path, proj)
        except OSError as e:
            QtWidgets.QMessageBox.critical(self, "Uložit knihu", f"Knihu se nepodařilo uložit:\n{e}")
            return False
        self.project, self.path = proj, path
        self.remember_recent(path)
        self.update_path_info()
        self.update_buttons()
        self.logv.log(f"💾 Uloženo: {path}")
        return True

    # ------------------------------------------------- naposledy otevřené
    def remember_recent(self, path):
        lst = [p for p in self.win.cfg.get("recent_books", []) if Path(p) != Path(path)]
        self.win.cfg["recent_books"] = ([str(path)] + lst)[:8]
        self.win.save_cfg()
        self.rebuild_recent()

    def forget_recent(self, path):
        self.win.cfg["recent_books"] = [p for p in self.win.cfg.get("recent_books", []) if Path(p) != Path(path)]
        self.win.save_cfg()
        self.rebuild_recent()

    def rebuild_recent(self):
        grid = self.recent_grp.grid
        while grid.count():
            w = grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        recent = [p for p in self.win.cfg.get("recent_books", []) if Path(p).exists()][:6]
        if not recent:
            grid.addWidget(label("Zatím žádné – uložené a otevřené knihy se objeví tady.", "Hint"), 0, 0)
            return
        for i, p in enumerate(recent):
            b = QtWidgets.QToolButton()
            b.setObjectName("RecentBook")
            name = Path(p).name[:-len(bw.PROJECT_SUFFIX)] if p.endswith(bw.PROJECT_SUFFIX) else Path(p).name
            b.setText("📘 " + (name if len(name) <= 34 else name[:33] + "…"))
            b.setToolTip(p)
            b.setToolButtonStyle(Qt.ToolButtonTextOnly)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, p=p: self.load_path(p))
            grid.addWidget(b, i % 3, i // 3)

    def update_path_info(self):
        if self.path:
            done = len(self.project.get("chapters", [])) if self.project else 0
            total = len(self.project["outline"].get("chapters", [])) if self.project else 0
            self.path_info.setText(f"<b>{Path(self.path).name}</b><br>{Path(self.path).parent}<br>"
                                   f"napsáno {done} z {total} kapitol")
        else:
            self.path_info.setText("Nová, zatím neuložená kniha.<br>Uloží se sama po návrhu osnovy, "
                                   "nebo klikněte na Uložit.")

    def open_editor_for(self, path):
        """Otevřený editor této knihy (nebo None)."""
        ed = self.win.editor
        return ed if ed is not None and path and ed.path == Path(path) else None

    def open_editor(self, read: bool = False):
        from qt_editor import BookEditor

        if not self.project or not self.project["chapters"]:
            QtWidgets.QMessageBox.information(self, "Upravit knihu", "Kniha zatím nemá napsanou žádnou kapitolu.")
            return
        if self.open_editor_for(self.path):
            self.win.show_editor(self.open_editor_for(self.path), read=read)
            return
        if self.win.editor is not None and not self.win.close_editor():
            return  # jiná kniha v editoru a uživatel zavření zrušil
        ed = BookEditor(self.project, self.path, self.win.cfg["paths"].get("ebook_convert") or None,
                        autosave=self.win.cfg.get("autosave"),
                        text_assist=self.win.cfg.setdefault("text_assist", {}), save_options=self.win.save_cfg,
                        app_cfg=self.win.cfg)
        self.win.show_editor(ed, read=read)
        self.update_buttons()


# ===================================================================== Čtečka
class ReaderPage(QtWidgets.QWidget):
    """Levý panel → Čtečka: otevřít knihu rovnou ke čtení (EPUB, PDF, DOCX, MOBI, TXT, projekt knihy)."""

    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        from qt_booksearch import BookSearch, MyBooksExtras

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 12)
        self.tabs = QtWidgets.QTabWidget()
        outer.addWidget(self.tabs, 1)

        mine = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(mine)
        lay.setSpacing(12)
        b = QtWidgets.QPushButton(emoji_icon("📂"), " Otevřít knihu ke čtení…")
        b.setObjectName("BigPrimary")
        b.setMinimumHeight(48)
        b.setToolTip("EPUB, PDF (i s heslem), DOCX, MOBI, AZW3, FB2, ODT, RTF, TXT nebo projekt knihy *.kniha.json. "
                     "Čtení jako v e-čtečce: listování, záložky, barvy s poznámkou, hledání, překlad slova, "
                     "slovníček a čtení nahlas; mezi čtením a úpravami přepnete klávesou F6.")
        b.clicked.connect(self.pick)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.recent_box = QtWidgets.QGroupBox("Naposledy otevřené knihy")
        self.recent = QtWidgets.QVBoxLayout(self.recent_box)
        lay.addWidget(self.recent_box)
        self.search = BookSearch(win.cfg, win.save_cfg, self.open_path)
        from qt_cloud import CloudBooksBox

        self.cloud = CloudBooksBox(win.cfg, win.save_cfg, self.open_path)
        lay.addWidget(self.cloud)
        self.extras = MyBooksExtras(self.open_path, self.search.download_and_open)
        lay.addWidget(self.extras)
        lay.addStretch(1)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        scroll.setWidget(mine)
        self.tabs.addTab(scroll, emoji_icon("📚"), "Moje knihy")
        self.tabs.addTab(self.search, emoji_icon("🔎"), "Hledat knihy")

    def showEvent(self, e):
        self.rebuild_recent()
        self.extras.refresh()
        self.cloud.refresh()
        super().showEvent(e)

    def rebuild_recent(self):
        while self.recent.count():
            w = self.recent.takeAt(0).widget()
            if w:
                w.deleteLater()
        recent = [p for p in self.win.cfg.get("recent_books", []) if Path(p).exists()][:8]
        if not recent:
            self.recent.addWidget(label("Zatím žádné – otevřené knihy se objeví tady.", "Hint"))
        for p in recent:
            name = Path(p).name[:-len(bw.PROJECT_SUFFIX)] if p.endswith(bw.PROJECT_SUFFIX) else Path(p).name
            b = QtWidgets.QToolButton()
            b.setObjectName("RecentBook")
            b.setText("📘 " + (name if len(name) <= 60 else name[:59] + "…"))
            b.setToolTip(p)
            b.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, p=p: self.open_path(p))
            self.recent.addWidget(b)

    def pick(self):
        import book_import

        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Otevřít knihu ke čtení", str(self.win.book.book_dir()),
                                                     book_import.OPEN_FILTER)
        if f:
            self.open_path(f)

    def open_path(self, f) -> None:
        """Otevře knihu v okně knihy rovnou v režimu čtení (hotová kniha se nejdřív převede na projekt)."""
        import book_import

        book = self.win.book
        ed = book.open_editor_for(f)
        if ed is not None:
            self.win.show_editor(ed, read=True)
            return
        if book.busy:  # AI právě píše knihu (nebo se načítá) – jinou knihu otevřít zvlášť, psaní pokračuje
            self.open_independent(f, read=True)
            return
        if book_import.is_project(f):
            if self.win.editor is not None and not self.win.close_editor():
                return
            if book.load_path(f):
                self.read_current()
        else:
            book.import_book(f, then=self.read_current)

    def open_independent(self, f, read: bool = True):
        """Otevře knihu v okně knihy, aniž by se změnila kniha na stránce Napsat knihu (ta se může právě psát)."""
        import book_import
        from qt_editor import BookEditor

        win, book = self.win, self.win.book
        f = str(f)
        ed = win.editor
        if ed is not None and Path(ed.path) == Path(f):
            win.show_editor(ed, read=read)
            return
        if book.busy and book.path and Path(f) == Path(book.path):
            QtWidgets.QMessageBox.information(self, "Čtečka", "Tuto knihu právě píše AI – otevřít ji půjde, "
                                              "až psaní skončí (nebo ho zastavte).")
            return
        if ed is not None and not win.close_editor():
            return
        conv = win.cfg["paths"].get("ebook_convert") or None

        def show(res, err):
            if err:
                QtWidgets.QMessageBox.critical(self, "Otevřít knihu", f"Knihu se nepodařilo otevřít:\n{err}")
                return
            proj, path = res
            if not proj.get("chapters"):
                QtWidgets.QMessageBox.information(self, "Čtečka", "Kniha nemá žádný text ke čtení.")
                return
            editor = BookEditor(proj, Path(path), conv, autosave=win.cfg.get("autosave"),
                                text_assist=win.cfg.setdefault("text_assist", {}), save_options=win.save_cfg,
                                app_cfg=win.cfg)
            win.show_editor(editor, read=read)
            book.remember_recent(path)

        if book_import.is_project(f):
            try:
                show((bw.load_project(f), f), None)
            except Exception as e:  # noqa: BLE001
                show(None, e)
            return
        old = ask_existing_project(self, f)
        if old is False:
            return
        if old:
            try:
                show((bw.load_project(old), old), None)
            except Exception as e:  # noqa: BLE001
                show(None, e)
            return
        if not ask_pdf_passwords(self, [f]):
            return

        def job():
            proj = book_import.import_book(f, conv)
            dst = book_import.project_path_for(f)
            bw.save_project(dst, proj, backup=False)
            return proj, str(dst)

        run_bg(job, show, owner=self)

    def read_current(self):
        book = self.win.book
        if not book.project or not book.project.get("chapters"):
            QtWidgets.QMessageBox.information(self, "Čtečka", "Kniha nemá žádný text ke čtení.")
            return
        book.open_editor(read=True)


# ===================================================================== Nastavení
class SettingsPage(QtWidgets.QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__()
        self.win = win
        cfg = win.cfg
        lay = QtWidgets.QVBoxLayout(self)
        # nadpis a tlačítko Uložit nahoře – na menší obrazovce tak nezmizí pod lištou Windows
        head = QtWidgets.QHBoxLayout()
        head.addWidget(label("Klíče se ukládají zašifrovaně (Windows DPAPI) jen pro váš účet ve Windows.", "Hint"),
                       1)
        self.save_btn = primary("💾 Uložit nastavení")
        self.save_btn.setToolTip("Ctrl+S")
        self.save_btn.clicked.connect(self.save)
        head.addWidget(self.save_btn)
        lay.addLayout(head)
        tabs = QtWidgets.QTabWidget()
        lay.addWidget(tabs, 1)
        tabs.addTab(self._services_tab(cfg), "Služby a klíče")
        self.components_page = scrolled(self._components_tab(cfg))
        tabs.addTab(self.components_page, "Součásti")
        # Stav Calibre a Tesseractu zjistí program až na kartě Součásti – spouštět Calibre při každém startu
        # programu zdržovalo spuštění (Calibre se rozbíhá dlouho a na Windows ho prověřuje i antivirus).
        tabs.currentChanged.connect(lambda _i: self._check_components_once())
        tabs.addTab(scrolled(self._general_tab(cfg)), "Obecné")
        from qt_skins import SkinsTab

        self.skins_tab = SkinsTab(cfg, win.save_cfg)
        tabs.addTab(scrolled(self.skins_tab), "Vzhled")
        self.tabs = tabs
        tabs.addTab(scrolled(self._info_tab(cfg)), "Info")
        sc = QtGui.QShortcut(QtGui.QKeySequence("Ctrl+S"), self, activated=self.save)
        sc.setContext(Qt.WidgetWithChildrenShortcut)

    def _services_tab(self, cfg) -> QtWidgets.QWidget:
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        inner = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(inner)
        self.fields: dict[str, dict[str, QtWidgets.QWidget]] = {}
        for name, (title, fields) in core.SERVICES.items():
            box = QtWidgets.QGroupBox(title)
            g = QtWidgets.QGridLayout(box)
            help_text, url = core.SERVICE_HELP[name]
            g.addWidget(label(help_text, "Hint"), 0, 0, 1, 2)
            self.fields[name] = {}
            r = 1
            for key, text, secret, default, choices in fields:
                val = cfg["engines"].get(name, {}).get(key) or default
                if choices == "checkbox":
                    w = QtWidgets.QCheckBox(text)
                    w.setChecked(str(val).lower() in ("1", "true", "ano", "yes"))
                    g.addWidget(w, r, 1)
                    self.fields[name][key] = w
                    r += 1
                    continue
                if choices == "claude_models":
                    w = QtWidgets.QComboBox()
                    for t, mid in MODELS.items():
                        w.addItem(t, mid)
                    w.setCurrentIndex(max(0, w.findData(val or DEFAULT_MODEL)))
                elif choices == "llama_models":
                    import llama_local

                    w = QtWidgets.QComboBox()
                    for mid, (t, _r, _f, _g, tip) in llama_local.MODELS.items():
                        w.addItem(t, mid)
                        w.setItemData(w.count() - 1, tip, Qt.ToolTipRole)
                    w.setCurrentIndex(max(0, w.findData(val or llama_local.DEFAULT_MODEL)))
                elif isinstance(choices, (list, tuple)):  # nabídka (hodnota, text)
                    w = QtWidgets.QComboBox()
                    for v, t in choices:
                        w.addItem(t, v)
                    w.setCurrentIndex(max(0, w.findData(val)))
                else:
                    w = QtWidgets.QLineEdit(val)
                    if secret:
                        w.setEchoMode(QtWidgets.QLineEdit.Password)
                        act = w.addAction(emoji_icon("👁"), QtWidgets.QLineEdit.TrailingPosition)
                        act.setToolTip("Zobrazit / skrýt")
                        act.triggered.connect(lambda _c=False, e=w: e.setEchoMode(
                            QtWidgets.QLineEdit.Normal if e.echoMode() == QtWidgets.QLineEdit.Password
                            else QtWidgets.QLineEdit.Password))
                g.addWidget(QtWidgets.QLabel(text + ":"), r, 0)
                if (name, key) == ("libre", "langs"):  # jazyky k zaškrtnutí, ne jen kódy
                    row = QtWidgets.QHBoxLayout()
                    row.addWidget(w, 1)
                    pb = QtWidgets.QPushButton("🌐 Vybrat jazyky…")
                    pb.setToolTip("Zaškrtněte jazyky, které má server umět – chybějící se stáhnou.")
                    pb.clicked.connect(lambda: self.pick_libre_langs())
                    row.addWidget(pb)
                    g.addLayout(row, r, 1)
                else:
                    g.addWidget(w, r, 1)
                self.fields[name][key] = w
                r += 1
                if isinstance(w, QtWidgets.QLineEdit):
                    r = self._smart_field(name, key, w, g, r)
                    if secret:  # klíč se uloží (šifrovaně) hned po vložení – nezmizí ani bez „Uložit nastavení“
                        w.editingFinished.connect(self.save_keys)
            btns = QtWidgets.QHBoxLayout()
            gb = QtWidgets.QPushButton("📘 Návod")
            gb.clicked.connect(lambda _c=False, n=name: self.show_guide(n))
            btns.addWidget(gb)
            if url:
                wb = QtWidgets.QPushButton("🌐 Získat klíč / web")
                wb.clicked.connect(lambda _c=False, u=url: webbrowser.open(u))
                btns.addWidget(wb)
            if name == "gdrive":  # přihlášení kódem (google.com/device) – heslo se do programu nezadává
                lb = QtWidgets.QPushButton("🔑 Přihlásit k Disku")
                lb.clicked.connect(self.gdrive_login)
                btns.addWidget(lb)
            if name == "openai":  # OpenRouter: přihlášení v prohlížeči – klíč se nikam neopisuje
                self.b_or_login = QtWidgets.QPushButton("🔑 Přihlásit k OpenRouteru")
                self.b_or_login.setToolTip("Otevře OpenRouter v prohlížeči. Po přihlášení a povolení program sám "
                                           "dostane klíč, vyplní adresu a nabídne modely zdarma.")
                self.b_or_login.clicked.connect(lambda: self.openrouter_login())
                btns.addWidget(self.b_or_login)
                mb = QtWidgets.QPushButton("📋 Modely zdarma…")
                mb.setToolTip("Seznam modelů zdarma na OpenRouteru (končí „:free“) – vybraný se nastaví jako Model.")
                mb.clicked.connect(lambda _c=False, b=mb: self.openrouter_pick_model(b))
                btns.addWidget(mb)
            if name == "llamacpp":  # stáhne llama-server a model předem (jinak při prvním použití)
                self.b_llama = QtWidgets.QPushButton("⬇ Stáhnout llama.cpp a model")
                self.b_llama.setToolTip("Stáhne llama-server z GitHubu (pro NVIDIA verzi CUDA) a vybraný model "
                                        "z Hugging Face, pak ho na zkoušku spustí. Přerušené stahování příště naváže.")
                self.b_llama.clicked.connect(self.install_llama)
                btns.addWidget(self.b_llama)
            if name == "libre":  # Python v počítači → LibreTranslate do složky programu, spustit
                self.b_libre = QtWidgets.QPushButton("⬇ Nainstalovat a spustit")
                self.b_libre.setToolTip("Najde Python v počítači, nainstaluje LibreTranslate do složky programu "
                                        "(nebo použije ten, který už máte) a spustí server.")
                self.b_libre.clicked.connect(self.install_libre)
                btns.addWidget(self.b_libre)
            if name in ("gdrive", "webdav"):  # stejné nastavení do telefonu bez opisování
                qb = QtWidgets.QPushButton("📱 Přenést do telefonu (QR)")
                qb.setToolTip("Ukáže QR kód – telefon si nastavení i přihlášení načte, nic se neopisuje.")
                qb.clicked.connect(self.transfer_to_phone)
                btns.addWidget(qb)
            tb = QtWidgets.QPushButton("✔ Otestovat")
            tb.clicked.connect(lambda _c=False, n=name, b=tb: self.test(n, b))
            btns.addWidget(tb)
            btns.addStretch(1)
            g.addLayout(btns, r, 0, 1, 2)
            if name == "llamacpp":
                self.llama_log = LogView()
                self.llama_log.setMaximumHeight(130)
                self.llama_log.hide()
                self.llama_log.appended.connect(lambda _t: self.llama_log.show())
                g.addWidget(self.llama_log, r + 1, 0, 1, 2)
            if name == "libre":
                self.libre_log = LogView()
                self.libre_log.setMaximumHeight(130)
                self.libre_log.hide()  # ukáže se až s první zprávou
                self.libre_log.appended.connect(lambda _t: self.libre_log.show())
                g.addWidget(self.libre_log, r + 1, 0, 1, 2)
            g.setColumnStretch(1, 1)
            lay.addWidget(box)
        lay.addStretch(1)
        scroll.setWidget(inner)
        return scroll

    def _smart_field(self, name: str, key: str, w: QtWidgets.QLineEdit, g, r: int) -> int:
        """Adresa bez http(s):// a ID klienta Google bez konce se po opuštění pole doplní; u ID a tajného
        klíče se hned ukáže, když znak chybí nebo přebývá."""
        import inputs

        fix = inputs.normalizer(name, key)
        if fix is not None:
            def apply(e=w, f=fix):
                n = f(e.text())
                if n != e.text():
                    e.setText(n)

            w.editingFinished.connect(apply)
            if key in inputs.URL_KEYS:
                w.setToolTip("http:// nebo https:// se doplní samo (v domácí síti http, jinak https).")
        if (name, key) == ("gemini", "model"):
            b = QtWidgets.QPushButton("📋 Vybrat model…")
            b.setToolTip("Modely Gemini, které váš klíč smí používat – vybraný se nastaví a uloží. Placené "
                         "(Pro) fungují naplno jen se zapnutou fakturací v AI Studiu.")
            b.clicked.connect(lambda _c=False, btn=b: self.gemini_pick_model(btn))
            row = QtWidgets.QHBoxLayout()
            row.addWidget(b)
            row.addStretch(1)
            g.addLayout(row, r, 1)
            r += 1
        if (name, key) == ("ollama", "model"):
            b = QtWidgets.QPushButton("📥 Stáhnout model…")
            b.setToolTip("Doporučené modely (např. aya-expanse:8b) – stáhne je přímo do Ollamy, bez příkazového řádku")
            b.clicked.connect(lambda _c=False, e=w: self.ollama_download(e))
            b2 = QtWidgets.QPushButton("📋 Vybrat stažený…")
            b2.setToolTip("Modely, které už máte v Ollamě stažené (jako „ollama list“) – i ty stažené příkazem, "
                          "např. hf.co/…")
            b2.clicked.connect(lambda _c=False, e=w, btn=b2: self.ollama_pick_installed(e, btn))
            row = QtWidgets.QHBoxLayout()
            row.addWidget(b)
            row.addWidget(b2)
            row.addStretch(1)
            g.addLayout(row, r, 1)
            r += 1
        check = inputs.CHECK.get((name, key))
        if check is not None:
            warn = label("", "Hint")
            warn.setStyleSheet("color: #c0392b;")
            g.addWidget(warn, r, 1)

            def show(t, lab=warn, c=check):
                msg = c(t)
                lab.setText("⚠ " + msg if msg else "")
                lab.setVisible(bool(msg))

            w.textChanged.connect(show)
            show(w.text())
            r += 1
        return r

    @staticmethod
    def _exec_menu(menu: QtWidgets.QMenu, pos):
        return menu.exec(pos)

    def openrouter_login(self, open_browser=None):
        """🔑 Přihlásit k OpenRouteru: prohlížeč → povolit → klíč se uloží šifrovaně, adresa API se vyplní.
        Během čekání tlačítko přihlášení zruší."""
        import openrouter_auth as ora

        if getattr(self, "_or_cancel", None) is not None and not self._or_cancel.is_set():
            self._or_cancel.set()  # ■ Zrušit přihlášení
            return
        self.b_or_login.setText("■ Zrušit přihlášení (čekám na prohlížeč)")
        self._or_cancel = cancel = threading.Event()

        def done(key, err):
            cancel.set()
            self.b_or_login.setText("🔑 Přihlásit k OpenRouteru")
            if err:
                if "zrušeno" in str(err):
                    return
                box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, "OpenRouter", str(err), parent=self)
                box.setInformativeText("Ukázal prohlížeč po povolení „localhost odmítl připojení“? Zkopírujte celou "
                                       "adresu z jeho adresního řádku (http://localhost:3000/?code=…) a vložte ji sem.")
                paste = box.addButton("📋 Vložit adresu z prohlížeče…", QtWidgets.QMessageBox.ActionRole)
                box.addButton(QtWidgets.QMessageBox.Close)
                self._exec_box(box)
                if box.clickedButton() is paste:
                    self.openrouter_paste_code()
                return
            self._openrouter_key_ready(key)

        run_bg(lambda: ora.login(open_browser or webbrowser.open, cancel), done, owner=self)

    @staticmethod
    def _exec_box(box):
        return box.exec()

    def openrouter_paste_code(self, text: str | None = None):
        """Ruční dokončení přihlášení: adresa „http://localhost:3000/?code=…“ z prohlížeče → klíč."""
        import openrouter_auth as ora

        if text is None:
            text, ok = QtWidgets.QInputDialog.getText(
                self, "OpenRouter", "Adresa z prohlížeče po povolení (http://localhost:3000/?code=…):")
            if not ok:
                return

        def done(key, err):
            if err:
                QtWidgets.QMessageBox.warning(self, "OpenRouter", str(err))
                return
            self._openrouter_key_ready(key)

        run_bg(lambda: ora.finish_manually(text), done, owner=self)

    def _openrouter_key_ready(self, key: str):
        import openrouter_auth as ora

        f = self.fields["openai"]
        f["url"].setText(ora.API_URL)
        f["api_key"].setText(key)
        self.collect()
        self.win.save_cfg()
        if not f["model"].text().strip():
            self.openrouter_pick_model(self.b_or_login)
        else:
            QtWidgets.QMessageBox.information(self, "OpenRouter", "Přihlášeno ✓ – klíč je uložený (šifrovaně) "
                                              "a adresa API vyplněná. Model zůstal: " + f["model"].text())

    def gemini_pick_model(self, btn=None, models: list | None = None):
        """📋 Vybrat model… u Gemini: nabídka modelů pro zadaný klíč; vybraný se nastaví a uloží."""
        from free_engines import gemini_model_choices

        f = self.fields["gemini"]
        if models is None:
            key = f["api_key"].text().strip()
            if not key:
                QtWidgets.QMessageBox.information(self, "Gemini", "Nejdřív vložte API klíč (🌐 Získat klíč / web → "
                                                  "aistudio.google.com → Get API key).")
                return None
            try:
                models = gemini_model_choices(key)
            except Exception as e:  # noqa: BLE001
                QtWidgets.QMessageBox.warning(self, "Gemini", f"Seznam modelů se nepodařilo načíst: {e}")
                return None
        if not models:
            QtWidgets.QMessageBox.information(self, "Gemini", "Google pro tento klíč nenabízí žádný textový model.")
            return None
        menu = QtWidgets.QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addSection("Od nejlepšího pro překlad (odhad podle generace a typu) – zdarma s limity bývají Flash a Flash-Lite")
        cur = f["model"].text().strip()
        for mid, text in models[:40]:
            a = menu.addAction(("✓ " if mid == cur else "") + text)
            a.setData(mid)
            a.setToolTip(mid)
        anchor = btn or f["model"]
        act = self._exec_menu(menu, anchor.mapToGlobal(anchor.rect().bottomLeft()))
        if act is None or not act.data():
            return None
        f["model"].setText(act.data())
        self.collect()
        self.win.save_cfg()
        return act.data()

    def openrouter_pick_model(self, btn=None, models: list | None = None):
        """📋 Modely zdarma…: nabídka modelů zdarma z OpenRouteru; vybraný se nastaví a uloží."""
        import openrouter_auth as ora

        if models is None:
            try:
                models = ora.free_models()
            except Exception as e:  # noqa: BLE001
                QtWidgets.QMessageBox.warning(self, "OpenRouter", f"Seznam modelů se nepodařilo načíst: {e}")
                return None
        if not models:
            QtWidgets.QMessageBox.information(self, "OpenRouter", "OpenRouter teď nenabízí žádný model zdarma.")
            return None
        menu = QtWidgets.QMenu(self)
        menu.setToolTipsVisible(True)
        menu.addSection("Modely zdarma (velké modely nahoře – pro češtinu volte větší)")
        for mid, text in models[:40]:
            a = menu.addAction(text)
            a.setData(mid)
            a.setToolTip(mid)
        anchor = btn or self.fields["openai"]["model"]
        act = self._exec_menu(menu, anchor.mapToGlobal(anchor.rect().bottomLeft()))
        if act is None or not act.data():
            return None
        f = self.fields["openai"]
        f["model"].setText(act.data())
        if not f["url"].text().strip() or "api.openai.com" in f["url"].text():
            f["url"].setText(ora.API_URL)
        self.collect()
        self.win.save_cfg()
        QtWidgets.QMessageBox.information(self, "OpenRouter", f"Model nastaven: {act.data()}\n\nKdyž OpenRouter "
                                          "ohlásí „Porušení ZDR“ nebo chybu 404, povolte modely zdarma na openrouter.ai "
                                          "→ Settings → Privacy (📘 Návod).")
        return act.data()

    def ollama_pick_installed(self, model_edit: QtWidgets.QLineEdit, btn=None, models: list | None = None):
        """📋 Vybrat stažený…: nabídka modelů stažených v Ollamě; vybraný se nastaví a uloží."""
        from free_engines import ollama_models

        if models is None:
            url = (self.fields["ollama"]["url"].text().strip() or "http://localhost:11434")
            try:
                models = ollama_models(url)
            except Exception as e:  # noqa: BLE001
                QtWidgets.QMessageBox.warning(self, "Ollama", f"{e}\n\nJe Ollama spuštěná?")
                return None
        if not models:
            QtWidgets.QMessageBox.information(self, "Ollama", "V Ollamě zatím není stažený žádný model – použijte "
                                                              "📥 Stáhnout model…")
            return None
        menu = QtWidgets.QMenu(self)
        for m in models:
            menu.addAction(m)
        anchor = btn or model_edit
        act = self._exec_menu(menu, anchor.mapToGlobal(anchor.rect().bottomLeft()))
        if act is None:
            return None
        model_edit.setText(act.text())
        self.win.cfg["engines"].setdefault("ollama", {})["model"] = act.text()
        self.win.save_cfg()
        if hasattr(self.win.book, "_ollama_installed"):
            self.win.book._ollama_installed = None  # nabídka u knihy se načte znovu
        return act.text()

    def ollama_download(self, model_edit: QtWidgets.QLineEdit):
        """Výběr doporučeného modelu a jeho stažení do Ollamy (s průběhem); po stažení se nastaví jako model."""
        from free_engines import ollama_models, ollama_pull

        url = (self.fields["ollama"]["url"].text().strip() or "http://localhost:11434")
        try:
            have = set(ollama_models(url))
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Ollama", f"{e}\n\nNejdřív nainstalujte a spusťte Ollamu "
                                                          "(📘 Návod).")
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Stáhnout model do Ollamy")
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(label("Vyberte model. Program ho stáhne do Ollamy a nastaví jako model pro překlad i psaní "
                            "knihy. Stahování trvá podle rychlosti internetu i desítky minut."))
        group = QtWidgets.QButtonGroup(dlg)
        for i, (name, size, note) in enumerate(OllamaEngine.RECOMMENDED):
            inst = name in have or f"{name}:latest" in have
            rb = QtWidgets.QRadioButton(f"{name}  ({size}){' – ✓ už staženo' if inst else ''}")
            rb.setProperty("model", name)
            group.addButton(rb, i)
            lay.addWidget(rb)
            lay.addWidget(label(note, "Hint"))
            if name.startswith("hf.co/mradermacher/EuroLLM"):  # 8 GB karta, čeština, i komerčně
                rb.setChecked(True)
        status = label("", "Hint")
        bar = QtWidgets.QProgressBar()
        bar.setRange(0, 1000)
        bar.hide()
        lay.addWidget(status)
        lay.addWidget(bar)
        bb = QtWidgets.QDialogButtonBox()
        b_go = bb.addButton("📥 Stáhnout a použít", QtWidgets.QDialogButtonBox.AcceptRole)
        b_close = bb.addButton("Zavřít", QtWidgets.QDialogButtonBox.RejectRole)
        lay.addWidget(bb)
        cancel = threading.Event()
        b_close.clicked.connect(lambda: (cancel.set(), dlg.reject()))
        dlg.rejected.connect(cancel.set)

        def go():
            rb = group.checkedButton()
            if rb is None:
                return
            model = rb.property("model")
            b_go.setEnabled(False)
            bar.show()
            status.setText(f"Stahuji {model}…")

            def prog(st, f):
                def show():
                    if f is None:
                        bar.setRange(0, 0)
                    else:
                        bar.setRange(0, 1000)
                        bar.setValue(int(f * 1000))
                    status.setText(f"{model}: {st}" + (f" – {int(f * 100)} %" if f is not None else ""))
                bridge().later(show)

            def done(_res, err):
                b_go.setEnabled(True)
                bar.setRange(0, 1000)
                if err is not None:
                    if not cancel.is_set():
                        status.setText(f"✗ {err}")
                    return
                bar.setValue(1000)
                model_edit.setText(model)
                self.win.cfg["engines"].setdefault("ollama", {})["model"] = model
                self.win.save_cfg()
                status.setText(f"✓ {model} je stažený a nastavený. Zkontrolujte ho tlačítkem ✔ Otestovat.")

            run_bg(lambda: ollama_pull(url, model, prog, cancel), done, owner=dlg)

        b_go.clicked.connect(go)
        dlg.resize(560, dlg.sizeHint().height())
        dlg.exec()

    def collect(self):
        import inputs

        cfg = self.win.cfg
        for name, ws in self.fields.items():
            sect = cfg["engines"].setdefault(name, {})
            for key, w in ws.items():
                if isinstance(w, QtWidgets.QCheckBox):
                    sect[key] = "ano" if w.isChecked() else ""
                    continue
                val = w.currentData() if isinstance(w, QtWidgets.QComboBox) else w.text().strip()
                fix = inputs.normalizer(name, key) if isinstance(val, str) else None
                sect[key] = fix(val) if fix and val else val

    def transfer_to_phone(self):
        from qt_cloud import show_transfer

        self.collect()
        self.win.save_cfg()
        show_transfer(self.win.cfg, self)

    def gdrive_login(self):
        from qt_cloud import LoginDialog

        self.collect()
        if not self.win.cfg["engines"].get("gdrive", {}).get("client_id"):
            QtWidgets.QMessageBox.information(self, "Google Disk", "Nejdřív vyplňte ID klienta a tajný klíč klienta "
                                              "(📘 Návod popisuje, jak je jednou vytvořit).")
            return
        self.win.save_cfg()
        if LoginDialog(self.win.cfg, self.win.save_cfg, self).exec():
            QtWidgets.QMessageBox.information(self, "Google Disk", "Přihlášeno ✓\n\nMísto čtení, záložky, označené a knihy "
                                              "se teď synchronizují s telefonem (Čtečka → Moje knihy → ☁ Google Disk).")

    def show_guide(self, name):
        d = QtWidgets.QDialog(self)
        d.setWindowTitle(f"Návod – {core.SERVICES[name][0]}")
        d.resize(760, 520)
        lay = QtWidgets.QVBoxLayout(d)
        from qt_common import guide_view

        t = guide_view(GUIDES.get(name, "Návod není k dispozici."))
        lay.addWidget(t)
        b = QtWidgets.QPushButton("Zavřít")
        b.clicked.connect(d.accept)
        lay.addWidget(b, 0, Qt.AlignRight)
        d.exec()

    def pick_libre_langs(self, codes: list[str] | None = None):
        """🌐 Vybrat jazyky…: zaškrtnout jazyky serveru LibreTranslate. codes = bez okna (testy)."""
        import libre_launcher as ll

        field = self.fields["libre"]["langs"]
        have = {c.strip() for c in field.text().replace(";", ",").split(",") if c.strip()} | {"en"}
        if codes is None:
            dlg = QtWidgets.QDialog(self)
            dlg.setWindowTitle("Jazyky serveru LibreTranslate")
            v = QtWidgets.QVBoxLayout(dlg)
            v.addWidget(label("Zaškrtněte jazyky, které chcete překládat. Každý jazyk má asi 100–200 MB a "
                              "stáhne se při spuštění serveru. Angličtina je vždy – překládá se přes ni. "
                              "Méně jazyků = rychlejší start serveru.", "Hint"))
            inner = QtWidgets.QWidget()
            grid = QtWidgets.QGridLayout(inner)
            checks = {}
            items = sorted(ll.LANGUAGES.items(), key=lambda kv: (kv[0] not in ("en", "cs"), kv[1]))
            for i, (code, title) in enumerate(items):
                c = QtWidgets.QCheckBox(f"{title} ({code})")
                c.setChecked(code in have)
                c.setEnabled(code != "en")
                checks[code] = c
                grid.addWidget(c, i // 3, i % 3)
            sc = QtWidgets.QScrollArea()
            sc.setWidgetResizable(True)
            sc.setWidget(inner)
            sc.setMinimumWidth(560)
            v.addWidget(sc, 1)
            bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
            bb.button(QtWidgets.QDialogButtonBox.Cancel).setText("Zrušit")
            bb.accepted.connect(dlg.accept)
            bb.rejected.connect(dlg.reject)
            v.addWidget(bb)
            dlg.resize(620, 480)
            if dlg.exec() != QtWidgets.QDialog.Accepted:
                return
            codes = [c for c, w in checks.items() if w.isChecked()]
        codes = ["en"] + [c for c in codes if c != "en"]
        field.setText(",".join(dict.fromkeys(codes)))
        self.collect()
        self.win.save_cfg()
        sect = self.win.cfg["engines"].setdefault("libre", {})
        ll.configure(sect)
        if ll.needs_restart():  # běžící server (spuštěný programem) se spustí znovu s novými jazyky
            url = (sect.get("url") or "http://localhost:5000").strip()
            self.libre_log.log("Jazyky uloženy: " + ll.langs())
            run_bg(lambda: ll.restart(url, self.libre_log.log), None)
        else:
            self.libre_log.log("Jazyky uloženy: " + ll.langs() + " – stáhnou se při dalším spuštění serveru "
                               "(⬇ Nainstalovat a spustit, nebo samy při překladu).")

    def install_llama(self):
        """⬇ Stáhnout llama.cpp a model: llama-server + vybraný model GGUF, pak zkušební spuštění."""
        import llama_local

        self.collect()
        sect = self.win.cfg["engines"].setdefault("llamacpp", {})
        llama_local.configure(sect)
        model = llama_local.model_file()
        if not model.is_file() and not sect.get("gguf"):
            size = llama_local.MODELS.get(sect.get("model") or llama_local.DEFAULT_MODEL,
                                          llama_local.MODELS[llama_local.DEFAULT_MODEL])[3]
            if QtWidgets.QMessageBox.question(
                    self, "llama.cpp", f"Stáhnout model {model.name} ({size:.1f} GB) a llama.cpp "
                    f"({llama_local.variant()})?\n\nUloží se do {llama_local.base_dir()}. Stahování může trvat "
                    "desítky minut; přerušené příště naváže.") != QtWidgets.QMessageBox.Yes:
                return
        self.b_llama.setEnabled(False)
        self.llama_cancel = threading.Event()
        log = self.llama_log.log

        def job():
            llama_local.ensure_running(log, self.llama_cancel)
            return llama_local.status()

        def done(res, err):
            self.b_llama.setEnabled(True)
            if err:
                log(f"✗ {err}")
                return
            log(f"✓ {res} – llama.cpp běží. Zvolte ho jako službu (překlad, Napsat knihu, redaktor).")

        run_bg(job, done, owner=self)

    def install_libre(self):
        """⬇ Nainstalovat a spustit: Python v počítači → LibreTranslate (jen když ještě není) → spustit server."""
        import libre_launcher

        self.collect()
        sect = self.win.cfg["engines"].setdefault("libre", {})
        url = (sect.get("url") or "http://localhost:5000").strip()
        libre_launcher.configure(sect)
        self.b_libre.setEnabled(False)
        log = self.libre_log.log

        def job():
            if not libre_launcher.is_local(url):
                raise libre_launcher.LibreError(
                    f"Adresa {url} je jiný počítač – tam LibreTranslate nainstalujte podle 📘 Návodu (možnost C). "
                    "Pro tento počítač napište do Adresy serveru http://localhost:5000.")
            exe = libre_launcher.find_exe()
            if exe:
                log(f"✓ LibreTranslate už je nainstalovaný ({exe}).")
            else:
                libre_launcher.install(log)
            ok = (libre_launcher.restart(url, log) if libre_launcher.needs_restart()
                  else libre_launcher.ensure_running(url, log, force=True))
            if not ok:
                raise libre_launcher.LibreError("Server se nespustil – důvod je výše.")
            return url

        def done(res, err):
            self.b_libre.setEnabled(True)
            if err:
                log(f"✗ {err}")
                return
            log(f"✓ Hotovo – překladač LibreTranslate je připravený. Webová stránka: {res}")
            if self.win.cfg["engines"]["libre"].get("autostart", "on") != "off":
                log("   Příště ho program spustí sám, když překládáte přes LibreTranslate.")
            self.b_libre.setText("✓ Nainstalováno a běží")
            QtCore.QTimer.singleShot(LIBRE_LOG_CLOSE_MS, self._close_libre_log)

        self.b_libre.setText("⬇ Nainstalovat a spustit")
        run_bg(job, done, owner=self)

    def _close_libre_log(self):
        """Po úspěšné instalaci se výpis pod tlačítky sám zavře (při chybě zůstane otevřený)."""
        if self.b_libre.isEnabled():  # mezitím neběží nové spuštění
            self.libre_log.hide()
            self.libre_log.clear()

    def save_keys(self):
        """Klíče a hesla služeb se ukládají hned (šifrovaně): kdo klíč vloží a otestuje, ale neklikne na
        „Uložit nastavení“, by o něj po zavření programu (nebo aktualizaci) přišel."""
        self.collect()
        self.win.save_cfg()

    def test(self, name, btn):
        self.save_keys()
        btn.setEnabled(False)
        btn.setText("Testuji…")
        lang = self.win.cfg.get("lang", "čeština")

        def done(res, err):
            btn.setEnabled(True)
            btn.setText("✔ Otestovat")
            title = f"Test – {core.SERVICES[name][0]}"
            box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Critical if err else QtWidgets.QMessageBox.Information,
                                        title, str(err) if err else f"Funguje ✓\n\n{res}", parent=self)
            box.setTextFormat(Qt.PlainText)  # odpověď serveru se nikdy nevykreslí jako webová stránka
            box.exec()

        if name == "webdav":  # otestovaný WebDAV se stane úložištěm pro synchronizaci
            user_done = done

            def done(res, err):  # noqa: F811
                if not err:
                    self.win.cfg["cloud_provider"] = "webdav"
                    self.win.save_cfg()
                user_done(res, err)
        run_bg(lambda: core.test_service(name, self.win.cfg, lang), done)

    def _components_tab(self, cfg) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        cal = QtWidgets.QGroupBox("Calibre – volitelné, jen pro zápis AZW3, KFX a LIT")
        cg = QtWidgets.QGridLayout(cal)
        self.cal_status = label("Zjišťuji…")
        self.cal_path = QtWidgets.QLineEdit(cfg["paths"].get("ebook_convert", ""))
        cg.addWidget(self.cal_status, 0, 0, 1, 3)
        cg.addWidget(QtWidgets.QLabel("ebook-convert.exe:"), 1, 0)
        cg.addWidget(self.cal_path, 1, 1)
        b = QtWidgets.QPushButton("Najít…")
        b.clicked.connect(lambda: self.pick_exe(self.cal_path, "ebook-convert"))
        cg.addWidget(b, 1, 2)
        row = QtWidgets.QHBoxLayout()
        kfx = QtWidgets.QPushButton("Nainstalovat plugin KFX Input")
        kfx.clicked.connect(self.install_kfx)
        web = QtWidgets.QPushButton("⬇ Stáhnout Calibre")
        web.setToolTip("Calibre je zdarma (licence GPL v3). Po instalaci ho Překladač najde sám.")
        web.clicked.connect(lambda: webbrowser.open(core.CALIBRE_URL))
        row.addWidget(kfx)
        row.addWidget(web)
        row.addStretch(1)
        cg.addLayout(row, 2, 0, 1, 3)
        lay.addWidget(cal)

        from qt_sd import SdBox

        self.sd_box = SdBox(self.win)
        lay.addWidget(self.sd_box)

        tes = QtWidgets.QGroupBox("Tesseract – čtení textu z obrázků a skenů (OCR)")
        tg = QtWidgets.QGridLayout(tes)
        self.tes_status = label("Zjišťuji…")
        self.tes_path = QtWidgets.QLineEdit(cfg["paths"].get("tesseract", ""))
        tg.addWidget(self.tes_status, 0, 0, 1, 3)
        tg.addWidget(QtWidgets.QLabel("tesseract.exe:"), 1, 0)
        tg.addWidget(self.tes_path, 1, 1)
        b = QtWidgets.QPushButton("Najít…")
        b.clicked.connect(lambda: self.pick_exe(self.tes_path, "tesseract"))
        tg.addWidget(b, 1, 2)
        lay.addWidget(tes)

        ffb = QtWidgets.QGroupBox("FFmpeg – zvuky na pozadí, obrázkový film a videa")
        fg = QtWidgets.QGridLayout(ffb)
        fg.addWidget(label("Vyrábí zvuky na pozadí audioknihy (déšť, hrom, kroky… i jejich ▶ Poslech), skládá "
                           "obrázkový film a upravuje videa. Zdarma (licence GPL), stáhne se jednou (asi "
                           "100–150 MB) do složky programu.", "Hint"), 0, 0, 1, 3)
        self.ff_status = label("", wrap=False)
        fg.addWidget(self.ff_status, 1, 0)
        self.b_ffmpeg = QtWidgets.QPushButton("⬇ Stáhnout FFmpeg")
        self.b_ffmpeg.clicked.connect(self.download_ffmpeg)
        fg.addWidget(self.b_ffmpeg, 1, 1)
        fg.setColumnStretch(2, 1)
        lay.addWidget(ffb)
        self.refresh_ffmpeg()

        vbox = QtWidgets.QGroupBox("Vlastní hlas pro čtení nahlas a audioknihy (bez internetu, zdarma)")
        vg = QtWidgets.QGridLayout(vbox)
        vg.addWidget(label("Nahrajte svůj hlas (asi 300 a více vět), natrénujte ho zdarma v Google Colab a importujte – "
                           "pak čte knihy a namlouvá audioknihy offline. Importovat jde i jakýkoli hotový hlas Piper "
                           "(.onnx s .onnx.json).", "Hint"), 0, 0, 1, 5)
        b_st = QtWidgets.QPushButton("🎙 Nahrávací studio…")
        b_st.clicked.connect(self.open_studio)
        b_im = QtWidgets.QPushButton("📥 Importovat hlas (.onnx)…")
        b_im.clicked.connect(self.import_voice)
        b_hl = QtWidgets.QPushButton("📘 Jak natrénovat hlas")
        b_hl.clicked.connect(lambda: __import__("qt_voice_studio").show_training_help(self))
        b_lt = QtWidgets.QPushButton("🖥 Trénovat v tomto počítači…")
        b_lt.setToolTip("S grafikou NVIDIA (např. RTX 3050) přes WSL – bez Colabu a bez odpojování.")
        b_lt.clicked.connect(lambda: (__import__("qt_voice_studio").LocalTrainDialog(self).exec(),
                                      self._show_custom_voices()))
        self.b_phone_voice = QtWidgets.QPushButton("📱 Poslat hlas do telefonu…")
        self.b_phone_voice.setToolTip("Nahraje hlas na Google Disk / Synology (složka Překladač). V telefonu ve čtečce: "
                                      "🗣 → ☁ Z Disku / Synology – pak čte tímto hlasem bez internetu.")
        self.b_phone_voice.clicked.connect(self.send_voice_to_phone)
        vg.addWidget(b_st, 1, 0)
        vg.addWidget(b_lt, 1, 1)
        vg.addWidget(b_im, 1, 2)
        vg.addWidget(b_hl, 1, 3)
        vg.addWidget(self.b_phone_voice, 2, 0, 1, 2)
        vg.setColumnStretch(4, 1)
        self.voices_info = label("", "Hint")
        vg.addWidget(self.voices_info, 3, 0, 1, 5)
        self._show_custom_voices()
        lay.addWidget(vbox)

        langs = QtWidgets.QGroupBox("Jazyky pro OCR (stáhnou se do složky programu; chybějící i automaticky)")
        lg = QtWidgets.QGridLayout(langs)
        self.lang_checks = {}
        for i, (code, name) in enumerate(components.OCR_LANGUAGES.items()):
            c = QtWidgets.QCheckBox(f"{name} ({code})")
            self.lang_checks[code] = c
            lg.addWidget(c, i // 4, i % 4)
        dl = QtWidgets.QPushButton("Stáhnout zaškrtnuté jazyky")
        dl.clicked.connect(self.download_langs)
        lg.addWidget(dl, 99, 0, 1, 2)
        lay.addWidget(langs)

        import offline_mt

        off = QtWidgets.QGroupBox("Offline překlad – v počítači, bez internetu (Argos Translate)")
        og = QtWidgets.QGridLayout(off)
        og.addWidget(label("Zdarma a bez odesílání textu. Kvalita je nižší než u DeepL nebo Google. Každý balíček má "
                           "kolem 100 MB. Když přímý pár chybí, překládá se přes angličtinu (např. němčina → "
                           "angličtina → čeština) – stačí balíčky „… → angličtina“ a „angličtina → čeština“.", "Hint"),
                     0, 0, 1, 4)
        self.off_checks = {}
        for i, (a, b) in enumerate(OFFLINE_PAIRS):
            c = QtWidgets.QCheckBox(f"{offline_mt.LANG_NAMES[a]} → {offline_mt.LANG_NAMES[b]}")
            c.setChecked((a, b) in offline_mt.RECOMMENDED and (a, b) not in offline_mt.installed())
            self.off_checks[(a, b)] = c
            og.addWidget(c, 1 + i // 4, i % 4)
        self.off_status = label("", wrap=False)
        og.addWidget(self.off_status, 90, 0, 1, 4)
        bdl = QtWidgets.QPushButton("⬇ Stáhnout zaškrtnuté balíčky")
        bdl.clicked.connect(self.download_offline)
        brm = QtWidgets.QPushButton("🗑 Odebrat zaškrtnuté")
        brm.clicked.connect(self.remove_offline)
        og.addWidget(bdl, 99, 0, 1, 2)
        og.addWidget(brm, 99, 2)
        lay.addWidget(off)
        self.refresh_offline()
        self.comp_log = LogView()
        self.comp_log.setMaximumHeight(140)
        self.comp_log.hide()  # prázdné okno nemá smysl – ukáže se až se zprávou o stahování
        self.comp_log.appended.connect(lambda _t: self.comp_log.show())
        lay.addWidget(self.comp_log)
        lay.addStretch(1)
        self._components_checked = False  # Calibre a Tesseract se zjistí až po otevření karty Součásti
        return w

    def refresh_ffmpeg(self):
        import film

        ff = film.ffmpeg_exe()
        set_status(self.ff_status, bool(ff), f"FFmpeg je připravený ({ff})" if ff else "FFmpeg zatím není stažený")
        self.b_ffmpeg.setText("↻ Stáhnout znovu" if ff else "⬇ Stáhnout FFmpeg")

    def download_ffmpeg(self):
        import film

        self.b_ffmpeg.setEnabled(False)
        self.comp_log.log("⬇ Stahuji FFmpeg…")

        def done(_ff, err):
            self.b_ffmpeg.setEnabled(True)
            self.comp_log.log(f"✗ {err}" if err else "✓ FFmpeg je stažený – zvuky na pozadí i film jdou použít.")
            self.refresh_ffmpeg()

        run_bg(lambda: film.download_ffmpeg(self.comp_log.log), done,
               owner=self)

    def refresh_offline(self):
        import offline_mt

        have = offline_mt.installed()
        for (a, b), c in self.off_checks.items():
            c.setText(f"{offline_mt.LANG_NAMES[a]} → {offline_mt.LANG_NAMES[b]}" + (" ✓" if (a, b) in have else ""))
        set_status(self.off_status, bool(have),
                   ("nainstalováno: " + ", ".join(f"{offline_mt.LANG_NAMES.get(a, a)} → "
                                                  f"{offline_mt.LANG_NAMES.get(b, b)}" for a, b in sorted(have)))
                   if have else "zatím žádný balíček – zaškrtněte a stáhněte")
        if hasattr(self.win, "translate"):
            self.win.translate.refresh_status()

    def download_offline(self):
        import offline_mt

        want = [p for p, c in self.off_checks.items() if c.isChecked() and p not in offline_mt.installed()]
        if not want:
            QtWidgets.QMessageBox.information(self, "Offline překlad", "Zaškrtněte balíčky, které ještě nemáte.")
            return

        def job():
            index = offline_mt.available()
            for a, b in want:
                pkgs = [p for p in index if p["from_code"] == a and p["to_code"] == b]
                if not pkgs:
                    self.comp_log.log(f"Balíček {a} → {b} není k dispozici.")
                    continue
                pkg = max(pkgs, key=lambda p: [int(x) for x in re.findall(r"\d+", str(p.get("package_version")))])
                offline_mt.install(pkg, self.comp_log.log)

        run_bg(job, lambda _r, err: (self.comp_log.log(f"✗ {err}" if err else "✓ Offline balíčky staženy."),
                                     self.refresh_offline()))

    def remove_offline(self):
        import offline_mt

        chosen = [p for p, c in self.off_checks.items() if c.isChecked() and p in offline_mt.installed()]
        if not chosen:
            return
        if QtWidgets.QMessageBox.question(self, "Offline překlad", "Odebrat zaškrtnuté offline balíčky z počítače?") \
                != QtWidgets.QMessageBox.Yes:
            return
        for p in chosen:
            offline_mt.remove(p)
        self.refresh_offline()

    def pick_exe(self, edit, name):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, f"Najděte {name}", "", f"{name} ({name}*);;Vše (*.*)")
        if f:
            edit.setText(f)
            self.refresh_components()

    def _check_components_once(self):
        if not self._components_checked and self.tabs.currentWidget() is self.components_page:
            self._components_checked = True
            self.refresh_components()

    def refresh_components(self):
        cp = find_ebook_convert(self.cal_path.text() or None)
        tp = find_tesseract(self.tes_path.text() or None)
        if cp and not self.cal_path.text():
            self.cal_path.setText(cp)
        if tp and not self.tes_path.text():
            self.tes_path.setText(tp)

        def done(res, err):
            kfx, langs = res if res else (None, [])
            if cp:
                kfx_txt = {True: "plugin KFX Input je nainstalovaný",
                           False: "chybí plugin KFX Input (nainstaluje se i sám při prvním KFX)",
                           None: "plugin KFX Input nelze ověřit"}[kfx]
                where = "přibalené k programu" if cp == components.bundled_exe("Calibre2", "ebook-convert") \
                    else "nalezeno"
                set_status(self.cal_status, kfx is not False, f"Calibre {where} · {kfx_txt}")
            else:
                set_status(self.cal_status, None, "Calibre není nainstalované – všechny běžné formáty převádí Překladač "
                                                  "sám; Calibre je potřeba jen pro zápis AZW3, KFX a LIT")
            if tp:
                set_status(self.tes_status, True, f"Tesseract nalezen · jazyky: {', '.join(langs) or 'žádné'}")
            else:
                set_status(self.tes_status, False, "Tesseract nebyl nalezen – je součástí instalátoru")
            for code, c in self.lang_checks.items():
                c.setText(f"{components.OCR_LANGUAGES[code]} ({code})" + (" ✓" if code in langs else ""))

        run_bg(lambda: (components.calibre_kfx_plugin(cp), sorted(components.tesseract_languages(tp))), done)

    def install_kfx(self):
        cp = find_ebook_convert(self.cal_path.text() or None)
        run_bg(lambda: components.install_kfx_plugin(cp, self.comp_log.log),
               lambda _r, err: (self.comp_log.log(f"✗ {err}" if err else "✓ Hotovo."), self.refresh_components()))

    def download_langs(self):
        chosen = [c for c, cb in self.lang_checks.items() if cb.isChecked()]
        if not chosen:
            QtWidgets.QMessageBox.information(self, "Jazyky OCR", "Zaškrtněte jazyky, které chcete stáhnout.")
            return

        def job():
            for c in chosen:
                components.download_tessdata(c, self.comp_log.log)

        run_bg(job, lambda _r, err: (self.comp_log.log(f"✗ {err}" if err else "✓ Jazyky staženy."),
                                     self.refresh_components()))

    def _general_tab(self, cfg) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        g = QtWidgets.QGridLayout(w)
        self.out_dir = QtWidgets.QLineEdit(cfg.get("out_dir", ""))
        self.out_dir.setPlaceholderText("prázdné = výsledek se uloží vedle originálu")
        b = QtWidgets.QPushButton("Vybrat…")
        b.clicked.connect(lambda: (d := QtWidgets.QFileDialog.getExistingDirectory(self, "Výstupní složka"))
                          and self.out_dir.setText(d))
        g.addWidget(QtWidgets.QLabel("Výstupní složka:"), 0, 0)
        g.addWidget(self.out_dir, 0, 1)
        g.addWidget(b, 0, 2)
        from qt_editor import AUTOSAVE_DEFAULT, AUTOSAVE_MODES

        auto = {**AUTOSAVE_DEFAULT, **cfg.get("autosave", {})}
        abox = QtWidgets.QGroupBox("Automatické ukládání v editoru knihy")
        ag = QtWidgets.QGridLayout(abox)
        self.auto_mode = QtWidgets.QComboBox()
        for key, text in AUTOSAVE_MODES.items():
            self.auto_mode.addItem(text, key)
        self.auto_mode.setCurrentIndex(max(0, self.auto_mode.findData(auto["mode"])))
        self.auto_seconds = QtWidgets.QSpinBox()
        self.auto_seconds.setRange(5, 3600)
        self.auto_seconds.setSuffix(" s")
        self.auto_seconds.setValue(int(auto["seconds"]))
        self.auto_chars = QtWidgets.QSpinBox()
        self.auto_chars.setRange(10, 100000)
        self.auto_chars.setSuffix(" znaků")
        self.auto_chars.setValue(int(auto["chars"]))
        ag.addWidget(QtWidgets.QLabel("Ukládat:"), 0, 0)
        ag.addWidget(self.auto_mode, 0, 1)
        ag.addWidget(QtWidgets.QLabel("Interval:"), 1, 0)
        ag.addWidget(self.auto_seconds, 1, 1)
        ag.addWidget(QtWidgets.QLabel("Počet znaků:"), 2, 0)
        ag.addWidget(self.auto_chars, 2, 1)
        ag.addWidget(label("Na disk se zapisuje nejvýš jednou za 2 sekundy, i když píšete rychle. Předchozí verze "
                           "zůstává jako záloha „*.kniha.json.bak“. Psaní knihy přes AI ukládá samo po každé "
                           "kapitole; dokud je kniha otevřená v editoru, AI do ní nepíše.", "Hint"), 3, 0, 1, 2)

        def auto_visibility(*_):
            m = self.auto_mode.currentData()
            self.auto_seconds.setEnabled(m == "time")
            self.auto_chars.setEnabled(m == "chars")

        self.auto_mode.currentIndexChanged.connect(auto_visibility)
        auto_visibility()
        g.addWidget(abox, 1, 0, 1, 3)
        g.addWidget(QtWidgets.QLabel(f"Verze programu: {VERSION}"), 2, 0, 1, 2)
        self.upd_btn = QtWidgets.QPushButton("🌐 Zkontrolovat novou verzi")
        self.upd_btn.clicked.connect(lambda: self.win.check_updates(manual=True))
        g.addWidget(self.upd_btn, 2, 2)
        self.check_updates = QtWidgets.QCheckBox("Při spuštění zkontrolovat, zda je k dispozici nová verze")
        self.check_updates.setChecked(cfg.get("check_updates", True))
        upd = QtWidgets.QVBoxLayout()
        upd.setContentsMargins(0, 0, 0, 0)
        upd.addWidget(self.check_updates)
        g.addLayout(upd, 3, 0, 1, 3)
        self.auto_update = QtWidgets.QCheckBox("Novou verzi rovnou stáhnout a nabídnout instalaci (automatická aktualizace)")
        self.auto_update.setToolTip("Stáhne se na pozadí z GitHubu, ověří otiskem SHA-256 a nainstaluje teď nebo "
                                    "při zavření programu")
        self.auto_update.setChecked(cfg.get("auto_update", True))
        upd.addWidget(self.auto_update)

        from qt_reader import SPREADS

        rbox = QtWidgets.QGroupBox("Čtečka")
        rg = QtWidgets.QGridLayout(rbox)
        self.r_spread = QtWidgets.QComboBox()
        for key, text in SPREADS.items():
            self.r_spread.addItem(text, key)
        self.r_spread.setCurrentIndex(max(0, self.r_spread.findData((cfg.get("reader") or {}).get("spread", "auto"))))
        self.r_spread.setToolTip("Podle okna = dvě strany vedle sebe, když je okno široké; jinak jedna")
        self.r_full = QtWidgets.QCheckBox("Číst na celé obrazovce (bez pásu karet a panelů; návrat Esc nebo F11)")
        self.r_full.setChecked(bool(cfg.get("reader_fullscreen")))
        rg.addWidget(QtWidgets.QLabel("Zobrazit stránky:"), 0, 0)
        rg.addWidget(self.r_spread, 0, 1)
        rg.addWidget(self.r_full, 1, 0, 1, 3)
        rg.setColumnStretch(2, 1)

        tbox = QtWidgets.QGroupBox("Psaní textu (editor knihy, popis a osnova)")
        tg = QtWidgets.QGridLayout(tbox)
        ta = cfg.get("text_assist", {})
        self.ta_spell = QtWidgets.QCheckBox("Kontrola pravopisu – chybná slova červeně podtrhnout")
        self.ta_spell.setChecked(ta.get("spell", True))
        self.ta_complete = QtWidgets.QCheckBox("Návrhy slov při psaní (T9) – Tab vloží návrh, šipkami vyberete jiný")
        self.ta_complete.setChecked(ta.get("complete", True))
        self.ta_caps = QtWidgets.QCheckBox("Velké písmeno na začátku věty (po tečce, otazníku, vykřičníku)")
        self.ta_caps.setChecked(ta.get("capitalize", True))
        self.ta_a4 = QtWidgets.QCheckBox("Stránky A4 v editoru knihy – čárkované hranice stran, jak se kniha vytiskne")
        self.ta_a4.setToolTip("Jde zapnout i v okně knihy → Zobrazení → 📄 Stránky A4. Nová strana ručně: Ctrl+Enter.")
        self.ta_a4.setChecked(ta.get("a4_pages", False))
        self.dict_status = label("", "Hint")
        self.dict_btn = QtWidgets.QPushButton("⬇ Stáhnout český slovník")
        self.dict_btn.clicked.connect(self.download_dictionary)
        tg.addWidget(self.ta_spell, 0, 0, 1, 2)
        tg.addWidget(self.ta_complete, 1, 0, 1, 2)
        tg.addWidget(self.ta_caps, 2, 0, 1, 2)
        tg.addWidget(self.ta_a4, 3, 0, 1, 2)
        tg.addWidget(self.dict_status, 4, 0)
        tg.addWidget(self.dict_btn, 4, 1)
        tg.addWidget(label("Pravým tlačítkem na podtržené slovo nabídne opravy, „Přidat do slovníku“ si slovo "
                           "zapamatuje (jména postav apod.). Kontrola se zapíná jen u knih v češtině.", "Hint"),
                     5, 0, 1, 2)
        tg.setColumnStretch(0, 1)
        g.addWidget(tbox, 4, 0, 1, 3)

        lbox = QtWidgets.QGroupBox("Jazyk programu")
        lg = QtWidgets.QGridLayout(lbox)
        self.ui_lang = QtWidgets.QComboBox()
        self.fill_ui_langs(cfg.get("ui_lang") or i18n.current())
        self.lang_dl = QtWidgets.QPushButton("⬇ Stáhnout další jazyky…")
        self.lang_dl.clicked.connect(self.download_ui_lang)
        lg.addWidget(QtWidgets.QLabel("Jazyk programu:"), 0, 0)
        lg.addWidget(self.ui_lang, 0, 1)
        lg.addWidget(self.lang_dl, 0, 2)
        lg.addWidget(label("Texty programu; návody ke službám a podrobné chybové hlášky zůstávají česky.", "Hint"),
                     1, 0, 1, 3)
        lg.setColumnStretch(1, 1)
        g.addWidget(rbox, 5, 0, 1, 3)
        g.addWidget(lbox, 6, 0, 1, 3)
        bbox = QtWidgets.QGroupBox("Záloha nastavení (nový počítač, přeinstalace)")
        bg = QtWidgets.QGridLayout(bbox)
        bg.addWidget(label("Jeden soubor .zip: nastavení, místa čtení, záložky a označené, slovníček, vlastní slova, "
                           "skiny a glosáře knih. Klíče a hesla se nezálohují – zůstávají šifrované jen v tomto "
                           "počítači (po obnově se zadávají znovu).", "Hint"), 0, 0, 1, 3)
        b_bak = QtWidgets.QPushButton("💾 Zálohovat…")
        b_bak.clicked.connect(self.make_backup)
        b_res = QtWidgets.QPushButton("♻ Obnovit ze zálohy…")
        b_res.clicked.connect(self.restore_backup)
        bg.addWidget(b_bak, 1, 0)
        bg.addWidget(b_res, 1, 1)
        b_dict = QtWidgets.QPushButton("📒 Můj slovník…")
        b_dict.setToolTip("Slova s vlastním překladem – upravit, přidat; zaškrtnutá se použijí při překladu všech knih")
        b_dict.clicked.connect(lambda: __import__("qt_reader").VocabDialog(self, self.win.cfg.get("lang", "čeština")).exec())
        bg.addWidget(b_dict, 1, 2)
        bg.setColumnStretch(3, 1)
        g.addWidget(bbox, 7, 0, 1, 3)
        kbox = QtWidgets.QGroupBox("Kapitoly (fotky, skeny, PDF bez nadpisů)")
        kg = QtWidgets.QHBoxLayout(kbox)
        per = int(cfg.get("pages_per_chapter", 0) or 0)
        self.page_chapters = QtWidgets.QCheckBox("Každá stránka jako nová kapitola")
        self.page_chapters.setToolTip("Vypnuto (doporučeno): stránky se na kapitoly nedělí – kapitoly vzniknou jen "
                                      "z nadpisů kapitol v textu. Zapnuto: nová kapitola po zadaném počtu stránek. "
                                      "Kapitoly jde i později sloučit nebo rozdělit v okně knihy (Kniha → Kapitoly).")
        self.page_chapters.setChecked(per > 0)
        self.pages_per_chapter = QtWidgets.QSpinBox()
        self.pages_per_chapter.setRange(1, 999)
        self.pages_per_chapter.setPrefix("po ")
        self.pages_per_chapter.setSuffix(" str.")
        self.pages_per_chapter.setValue(per or 1)
        self.pages_per_chapter.setEnabled(per > 0)
        self.page_chapters.toggled.connect(self.pages_per_chapter.setEnabled)
        kg.addWidget(self.page_chapters)
        kg.addWidget(self.pages_per_chapter)
        kg.addStretch(1)
        g.addWidget(kbox, 8, 0, 1, 3)
        cbox = QtWidgets.QGroupBox("Mezipaměť překladů")
        cg = QtWidgets.QGridLayout(cbox)
        self.tr_cache = QtWidgets.QCheckBox("Pamatovat si přeložený text (stejný úsek se podruhé nepřekládá)")
        self.tr_cache.setToolTip("Při opakovaném překladu stejné knihy, po přerušení nebo u opakovaných vět se už "
                                 "přeložené úseky vezmou z mezipaměti – rychlejší a šetří placené znaky. Změna "
                                 "překladače, modelu, jazyka, pokynů nebo glosáře znamená nový překlad.")
        self.tr_cache.setChecked(cfg.get("translation_cache", True))
        cg.addWidget(self.tr_cache, 0, 0, 1, 3)
        import translation_cache

        self.tr_cache_info = label(translation_cache.describe(translation_cache.TranslationCache()), "Hint")
        cg.addWidget(self.tr_cache_info, 1, 0, 1, 2)
        b_clr = QtWidgets.QPushButton("🗑 Vymazat mezipaměť")
        b_clr.setToolTip("Smaže uložené překlady – další překlad půjde znovu přes překladač.")
        b_clr.clicked.connect(self.clear_translation_cache)
        cg.addWidget(b_clr, 1, 2)
        cg.setColumnStretch(1, 1)
        g.addWidget(cbox, 9, 0, 1, 3)
        g.addWidget(label(f"Nastavení programu: {core.config_path()}", "Hint"), 10, 0, 1, 3)
        g.setRowStretch(11, 1)
        g.setColumnStretch(1, 1)
        self.refresh_dictionary()
        return w

    def clear_translation_cache(self):
        import translation_cache

        c = translation_cache.TranslationCache()
        if QtWidgets.QMessageBox.question(self, "Mezipaměť překladů",
                                          translation_cache.describe(c) + "\n\nOpravdu smazat uložené překlady?") \
                != QtWidgets.QMessageBox.Yes:
            return
        try:
            c.clear()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Mezipaměť překladů", f"Nepodařilo se smazat: {e}")
        self.tr_cache_info.setText(translation_cache.describe(c))

    def _info_tab(self, cfg) -> QtWidgets.QWidget:
        """O programu: verze, co umí, historie verzí, plány a vlastní poznámky uživatele."""
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        head = QtWidgets.QHBoxLayout()
        logo = QtWidgets.QLabel()
        logo.setPixmap(app_icon().pixmap(QtCore.QSize(56, 56)))
        head.addWidget(logo)
        info = QtWidgets.QVBoxLayout()
        info.addWidget(label(core.APP_NAME, "PageTitle", wrap=False))
        info.addWidget(label(f"Verze programu: {VERSION}"))
        info.addWidget(label("© 2026 Micha741 · zdarma pro osobní použití", "Hint"))
        import startup_time

        prev = startup_time.last()
        self.start_info = label(("Poslední spuštění: " + prev) if prev else "", "Hint")
        self.start_info.setToolTip("Jak dlouho trvalo spuštění programu (posledních 10 je v souboru spusteni.txt "
                                   "ve složce %APPDATA%\\Prekladac). „Načtení programu“ = spuštění souboru .exe, "
                                   "kontrola antivirem a načtení knihoven; „okno“ = sestavení oken programu.")
        info.addWidget(self.start_info)
        head.addLayout(info, 1)
        web = QtWidgets.QPushButton("🌐 Stránka programu")
        web.clicked.connect(lambda: webbrowser.open(updater.RELEASE_URL))
        head.addWidget(web, 0, Qt.AlignTop)
        lay.addLayout(head)
        split = QtWidgets.QSplitter(Qt.Vertical)
        self.changelog = QtWidgets.QTextBrowser()
        self.changelog.setOpenExternalLinks(True)
        try:
            self.changelog.setMarkdown(Path(asset("changelog.md")).read_text(encoding="utf-8"))
        except OSError:
            self.changelog.setPlainText("Seznam změn není k dispozici.")
        split.addWidget(self.changelog)
        nbox = QtWidgets.QGroupBox("Moje poznámky a nápady")
        nl = QtWidgets.QVBoxLayout(nbox)
        nl.addWidget(label("Co ještě chcete v programu mít nebo vyzkoušet – uloží se tlačítkem Uložit nastavení.",
                           "Hint"))
        self.my_notes = QtWidgets.QPlainTextEdit(cfg.get("my_notes", ""))
        self.my_notes.setPlaceholderText("např. přidat tlačítko Přepsat kapitolu, vyzkoušet DeepL u PDF…")
        nl.addWidget(self.my_notes)
        split.addWidget(nbox)
        split.setSizes([420, 160])
        lay.addWidget(split, 1)
        return w

    def fill_ui_langs(self, select: str):
        self.ui_lang.blockSignals(True)
        self.ui_lang.clear()
        for code, name in i18n.installed().items():
            self.ui_lang.addItem(name, code)  # názvy jazyků se nepřekládají (každý ve svém jazyce)
            self.ui_lang.setItemText(self.ui_lang.count() - 1, name)
        self.ui_lang.setCurrentIndex(max(0, self.ui_lang.findData(select)))
        self.ui_lang.blockSignals(False)

    def download_ui_lang(self):
        self.lang_dl.setEnabled(False)

        def got(online, err):
            self.lang_dl.setEnabled(True)
            if err:
                QtWidgets.QMessageBox.warning(self, "Jazyk programu", f"Jazyky se nepodařilo stáhnout:\n{err}")
                return
            have = i18n.installed()
            new = {c: n for c, n in online.items() if c not in have}
            if not new:
                QtWidgets.QMessageBox.information(self, "Jazyk programu", "Žádné další jazyky ke stažení nejsou.")
                return
            names = list(new.values())
            name, ok = QtWidgets.QInputDialog.getItem(self, "Jazyk programu", "Vyberte jazyk ke stažení:",
                                                      names, 0, False)
            if not ok:
                return
            code = next(c for c, n in new.items() if n == name)
            self.lang_dl.setEnabled(False)

            def done(_r, e):
                self.lang_dl.setEnabled(True)
                if e:
                    QtWidgets.QMessageBox.warning(self, "Jazyk programu", f"Jazyky se nepodařilo stáhnout:\n{e}")
                    return
                self.fill_ui_langs(code)
                QtWidgets.QMessageBox.information(self, "Jazyk programu", f"✓ Jazyk {name} je nainstalovaný.")

            run_bg(lambda: i18n.download(code), done)

        run_bg(i18n.available_online, got)

    def refresh_dictionary(self):
        import spell

        st = spell.status()
        text = {"ready": "✓ Český slovník je načtený.",
                "loading": "Slovník se načítá…",
                "idle": "✓ Český slovník je nainstalovaný.",
                "missing": "Český slovník chybí (je součástí instalátoru, nebo ho stáhněte).",
                "error": f"✗ Slovník se nepodařilo načíst: {spell.last_error()}"}[st]
        self.dict_status.setText(text)
        self.dict_btn.setVisible(st in ("missing", "error"))

    def open_studio(self):
        from qt_voice_studio import StudioDialog

        StudioDialog(self).exec()

    def import_voice(self):
        from qt_voice_studio import import_voice_dialog

        if import_voice_dialog(self):
            self._show_custom_voices()

    def send_voice_to_phone(self):
        """Hlas Piper (vlastní nebo Jirka…) na Google Disk / Synology – telefon si ho stáhne ve čtečce."""
        import cloud_sync
        import qt_cloud
        import tts_win

        voices = [v for v in tts_win.piper_installed() if Path(str(v["model"]) + ".json").is_file()]
        if not voices:
            QtWidgets.QMessageBox.information(self, "Poslat hlas do telefonu",
                                              "Zatím tu není žádný hlas Piper. Importujte vlastní hlas (📥) nebo stáhněte Jirku "
                                              "(Součásti → Čtení nahlas).")
            return
        st = qt_cloud.storage_from_cfg(self.win.cfg)
        if st is None:
            QtWidgets.QMessageBox.information(self, "Poslat hlas do telefonu",
                                              "Nejdřív nastavte Google Disk nebo Synology: Čtečka → ☁ Moje knihy (stejné jako "
                                              "pro synchronizaci knih s telefonem).")
            return
        labels = [f"{v['label']} – {Path(v['model']).stat().st_size // 1_000_000} MB" for v in voices]
        pick, ok = QtWidgets.QInputDialog.getItem(self, "Poslat hlas do telefonu", "Který hlas poslat do telefonu?",
                                                  labels, 0, False)
        if not ok:
            return
        v = voices[labels.index(pick)]
        btn = self.b_phone_voice
        btn.setEnabled(False)

        def prog(done, total):
            bridge().later(lambda: btn.setText(f"📱 Nahrávám… {done * 100 // max(1, total)} %"))

        def done(_res, err):
            btn.setEnabled(True)
            btn.setText("📱 Poslat hlas do telefonu…")
            if err:
                QtWidgets.QMessageBox.warning(self, "Poslat hlas do telefonu", str(err))
            else:
                QtWidgets.QMessageBox.information(
                    self, "Poslat hlas do telefonu",
                    f"Hlas je na {st.name} (složka Překladač).\n\nV telefonu otevřete knihu, spusťte 🔊 čtení nahlas, "
                    "klepněte na 🗣 a zvolte ☁ Z Disku / Synology. Hlas se stáhne (asi 60 MB, nejlépe přes Wi-Fi) "
                    "a pak čte bez internetu.")

        run_bg(lambda: cloud_sync.send_voice(st, v["model"], prog), done, owner=self)

    def _show_custom_voices(self):
        import tts_win

        names = [v["label"].split(" (")[0] for v in tts_win.custom_piper_voices()]
        self.voices_info.setText(("Vlastní hlasy: " + ", ".join(names)) if names else "Zatím žádný vlastní hlas.")

    def make_backup(self):
        import backup

        self.collect()
        name = f"Prekladac-zaloha-{time.strftime('%Y-%m-%d')}.zip"
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Uložit zálohu nastavení", str(Path.home() / name),
                                                     "Záloha (*.zip)")
        if not f:
            return
        try:
            m = backup.create_backup(self.win.cfg, f)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "Záloha", f"Zálohu se nepodařilo uložit:\n{e}")
            return
        QtWidgets.QMessageBox.information(self, "Záloha", f"Záloha uložena ✓\n\n{f}\n\nSoubory: {m['files']} "
                                          "+ nastavení. Klíče a hesla v záloze nejsou.")

    def restore_backup(self):
        import backup

        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Obnovit ze zálohy", str(Path.home()), "Záloha (*.zip)")
        if not f:
            return
        try:
            m = backup.read_manifest(f)
        except backup.BackupError as e:
            QtWidgets.QMessageBox.warning(self, "Obnovit", str(e))
            return
        if QtWidgets.QMessageBox.question(
                self, "Obnovit ze zálohy",
                f"Obnovit nastavení ze zálohy z {m.get('created', '?')} (verze {m.get('program', '?')})?\n\n"
                "Současné nastavení se předtím uloží jako záloha do složky programu. Klíče a hesla zůstanou "
                "tak, jak jsou v tomto počítači. Program se pak znovu spustí.") != QtWidgets.QMessageBox.Yes:
            return
        try:
            new_cfg = backup.restore_backup(f, self.win.cfg)
        except (backup.BackupError, OSError, KeyError, ValueError) as e:
            QtWidgets.QMessageBox.warning(self, "Obnovit", f"Zálohu se nepodařilo obnovit:\n{e}")
            return
        self.win.cfg.clear()
        self.win.cfg.update(new_cfg)
        self.win.save_cfg()
        restart_app()

    def download_dictionary(self):
        import spell

        self.dict_btn.setEnabled(False)
        self.dict_status.setText("Stahuji a načítám slovník…")

        def ready():
            bridge().later(lambda: (self.dict_btn.setEnabled(True), self.refresh_dictionary()))

        def log(msg):
            bridge().later(lambda: (self.dict_status.setText(msg), self.dict_btn.setEnabled(True))
                           if msg.startswith("Slovník se nepodařilo") else self.dict_status.setText(msg))

        spell.load_async(ready, download=True, log=log)

    def save(self):
        self.collect()
        cfg = self.win.cfg
        cfg["paths"]["ebook_convert"] = self.cal_path.text().strip()
        cfg["paths"]["tesseract"] = self.tes_path.text().strip()
        cfg["out_dir"] = self.out_dir.text().strip()
        cfg["autosave"] = {"mode": self.auto_mode.currentData(), "seconds": self.auto_seconds.value(),
                           "chars": self.auto_chars.value()}
        cfg["check_updates"] = self.check_updates.isChecked()
        cfg["auto_update"] = self.auto_update.isChecked()
        cfg["translation_cache"] = self.tr_cache.isChecked()
        cfg["pages_per_chapter"] = self.pages_per_chapter.value() if self.page_chapters.isChecked() else 0
        import ebook

        ebook.PAGES_PER_CHAPTER = cfg["pages_per_chapter"]
        cfg.setdefault("reader", {})["spread"] = self.r_spread.currentData()
        cfg["reader_fullscreen"] = self.r_full.isChecked()
        ed = self.win.editor
        if ed is not None and ed.reader is not None:
            ed.reader.voices_changed.emit()  # nové klíče hlasů → obnovit nabídku hlasů ve čtečce
        if ed is not None and ed.reader is not None and ed.reader.prefs.get("spread") != self.r_spread.currentData():
            ed.reader.prefs["spread"] = self.r_spread.currentData()
            ed.reader.view.relayout()
        ta = cfg.setdefault("text_assist", {})  # stejný slovník sdílí otevřená textová pole
        ta["spell"] = self.ta_spell.isChecked()
        ta["complete"] = self.ta_complete.isChecked()
        ta["capitalize"] = self.ta_caps.isChecked()
        ta["a4_pages"] = self.ta_a4.isChecked()
        if ed is not None and hasattr(ed, "b_a4") and ed.b_a4.isChecked() != ta["a4_pages"]:
            ed.set_a4(ta["a4_pages"], save=False)
        cfg["my_notes"] = self.my_notes.toPlainText()
        for a in (self.win.book.desc_assist, self.win.book.outline_assist):
            a.on_dictionary_ready() if ta["spell"] else a.rehighlight()
        new_lang = self.ui_lang.currentData() or "cs"
        lang_changed = new_lang != (cfg.get("ui_lang") or i18n.current())
        cfg["ui_lang"] = new_lang
        self.win.save_cfg()
        self.win.refresh_statuses()
        if lang_changed:
            if QtWidgets.QMessageBox.question(self, "Jazyk programu", "Jazyk se změní po restartu programu. "
                                                                     "Restartovat teď?") == QtWidgets.QMessageBox.Yes:
                restart_app()
            return
        QtWidgets.QMessageBox.information(self, "Nastavení", "Nastavení uloženo.")


# ==================================================================== Nápověda
class HelpPage(QtWidgets.QWidget):
    """Levý panel → Nápověda (F1): popis programu, klávesové zkratky a co je nového."""

    def __init__(self, win: "MainWindow"):
        super().__init__()
        import help_content

        self.win = win
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 18, 24, 12)
        self.tabs = QtWidgets.QTabWidget()
        lay.addWidget(self.tabs, 1)
        self.about = QtWidgets.QTextBrowser()
        self.about.setOpenExternalLinks(True)
        ver = f"Verze {VERSION}" if VERSION[:1].isdigit() else VERSION.capitalize()
        self.about.setHtml(help_content.ABOUT + f"<p style='color:gray'>{ver}</p>")
        self.tabs.addTab(self.about, emoji_icon("ℹ️"), "O programu")
        keys = QtWidgets.QWidget()
        kl = QtWidgets.QVBoxLayout(keys)
        kl.setContentsMargins(0, 6, 0, 0)
        self.key_filter = QtWidgets.QLineEdit()
        self.key_filter.setPlaceholderText("Hledat zkratku nebo činnost… (např. F11, uložit, čtečka)")
        self.key_filter.setClearButtonEnabled(True)
        self.keys = QtWidgets.QTextBrowser()
        self.key_filter.textChanged.connect(lambda t: self.keys.setHtml(help_content.shortcuts_html(t)))
        self.keys.setHtml(help_content.shortcuts_html())
        kl.addWidget(self.key_filter)
        kl.addWidget(self.keys, 1)
        self.tabs.addTab(keys, emoji_icon("⌨️"), "Klávesové zkratky")
        news = QtWidgets.QTextBrowser()
        news.setOpenExternalLinks(True)
        try:
            news.setMarkdown(Path(asset("changelog.md")).read_text(encoding="utf-8"))
        except OSError:
            news.setPlainText("Seznam změn není k dispozici.")
        self.tabs.addTab(news, emoji_icon("📋"), "Co program umí")


# ==================================================================== hlavní okno
class NoticeBar(QtWidgets.QFrame):
    """Upozornění nahoře v okně (nová verze…): text, tlačítka a ✕. Nic nevyskakuje, práci nepřeruší."""

    def __init__(self):
        super().__init__()
        self.setObjectName("NoticeBar")
        self.setStyleSheet("#NoticeBar { background: #fef9c3; border-bottom: 1px solid #eab308; }"
                           "#NoticeBar QLabel { color: #422006; }")
        self.lay = QtWidgets.QHBoxLayout(self)
        self.lay.setContentsMargins(12, 6, 8, 6)
        self.text = QtWidgets.QLabel()
        self.text.setWordWrap(True)
        self.lay.addWidget(self.text, 1)
        self.buttons: list[QtWidgets.QPushButton] = []
        self.close_btn = QtWidgets.QToolButton()
        self.close_btn.setText("✕")
        self.close_btn.setToolTip("Zavřít upozornění")
        self.close_btn.clicked.connect(self.hide)
        self.lay.addWidget(self.close_btn)
        self.hide()

    def show_notice(self, text: str, actions: list[tuple[str, object]]):
        for b in self.buttons:
            b.deleteLater()
        self.buttons = []
        self.text.setText(text)
        for i, (title, fn) in enumerate(actions):
            b = QtWidgets.QPushButton(title)
            b.clicked.connect(lambda _=False, fn=fn: (self.hide(), fn()))
            self.lay.insertWidget(1 + i, b)
            self.buttons.append(b)
        self.show()


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = core.load_config()
        import ebook

        ebook.PAGES_PER_CHAPTER = int(self.cfg.get("pages_per_chapter", 0) or 0)
        paths = self.cfg.setdefault("paths", {})
        for old in ("ebook_convert", "tesseract"):
            if self.cfg.get(old) and not paths.get(old):
                paths[old] = self.cfg.pop(old)
        # uložená cesta, která už neexistuje (např. Calibre z dřívější verze po odinstalování), se hledá znovu
        for key, finder in (("ebook_convert", find_ebook_convert), ("tesseract", find_tesseract)):
            if not paths.get(key) or not os.path.isfile(paths[key]):
                paths[key] = finder() or ""

        self.setWindowTitle(self.title())
        # velikost podle obrazovky (např. notebook 1366×768 s lištou Windows)
        avail = QtGui.QGuiApplication.primaryScreen().availableGeometry()
        self.resize(min(1180, int(avail.width() * 0.95)), min(860, int(avail.height() * 0.92)))
        self.move(avail.center() - self.rect().center())
        self._restore_geometry()
        central = QtWidgets.QWidget()
        h = QtWidgets.QHBoxLayout(central)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(0)

        self.setWindowIcon(app_icon())
        self.side = side = QtWidgets.QWidget()
        side.setObjectName("SidePanel")
        side.setAttribute(Qt.WA_StyledBackground, True)
        sl = QtWidgets.QVBoxLayout(side)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        head = QtWidgets.QWidget()
        head.setObjectName("SideHeader")
        hl = QtWidgets.QHBoxLayout(head)
        hl.setContentsMargins(12, 14, 8, 12)
        hl.setSpacing(10)
        self.logo = QtWidgets.QLabel()
        self.skin_changed()
        self.logo.setFixedSize(36, 36)
        self.brand = QtWidgets.QWidget()
        bl = QtWidgets.QVBoxLayout(self.brand)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(0)
        bl.addWidget(label("Překladač", "AppName", wrap=False))
        bl.addWidget(label(f"verze {VERSION}" if VERSION[:1].isdigit() else VERSION, "AppVersion", wrap=False))
        self.side_toggle = QtWidgets.QToolButton()
        self.side_toggle.setObjectName("SideToggle")
        self.side_toggle.setText("☰")
        self.side_toggle.setCursor(Qt.PointingHandCursor)
        self.side_toggle.clicked.connect(lambda: self.set_sidebar_collapsed(not self.sidebar_collapsed))
        hl.addWidget(self.logo)
        hl.addWidget(self.brand, 1)
        hl.addWidget(self.side_toggle)
        sl.addWidget(head)
        self.nav = QtWidgets.QListWidget()
        self.nav.setObjectName("Sidebar")
        self.nav.setIconSize(QtCore.QSize(22, 22))
        self.nav.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # pod Média se rozbalí jednotlivé části (Audiokniha, Obrázkový film…) – místo řady záložek nahoře
        for icon, text, sub in (("🌍", "Překlad", False), ("✍️", "Napsat knihu", False), ("📖", "Čtečka", False),
                                ("🎞", "Média", False), ("🎧", "Audiokniha", True), ("🎬", "Obrázkový film", True),
                                ("✂", "Hotový film", True), ("💬", "Komiks", True),
                                ("⚙️", "Nastavení", False), ("❓", "Nápověda", False)):
            it = QtWidgets.QListWidgetItem(emoji_icon(icon), (self.SUB_INDENT if sub else "") + text)
            it.setData(Qt.UserRole, text)
            if sub:
                f = it.font()
                f.setPointSizeF(f.pointSizeF() * 0.92)
                it.setFont(f)
            self.nav.addItem(it)
        sl.addWidget(self.nav, 1)
        h.addWidget(side)
        self.sidebar_collapsed = False

        self.stack = QtWidgets.QStackedWidget()
        self.translate = TranslatePage(self)
        self.book = BookPage(self)
        self.reader_page = ReaderPage(self)
        from qt_media import MediaPage

        self.media_page = MediaPage(self)
        self.film_page = self.media_page.film
        self.media_page.tabs.currentChanged.connect(self._media_tab_changed)
        self.settings = SettingsPage(self)
        self.help_page = HelpPage(self)
        for page in (self.translate, self.book, self.reader_page, self.media_page, self.settings, self.help_page):
            wrap = QtWidgets.QWidget()
            wl = QtWidgets.QVBoxLayout(wrap)
            wl.setContentsMargins(*((20, 12, 20, 12) if page is self.settings else (0, 0, 0, 0)))
            wl.addWidget(page)
            self.stack.addWidget(wrap)  # posuvníky mají stránky uvnitř
        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        self.notice = NoticeBar()
        rl.addWidget(self.notice)
        rl.addWidget(self.stack, 1)
        h.addWidget(right, 1)
        self.setCentralWidget(central)
        self.editor = None  # editor knihy otevřený uvnitř okna místo stránky Napsat knihu
        self.nav.currentRowChanged.connect(self._nav_changed)
        self.nav.setCurrentRow(0)
        self._show_media_items(False)
        self.set_sidebar_collapsed(bool(self.cfg.get("sidebar_collapsed")), save=False)
        QtGui.QShortcut(QtGui.QKeySequence("F1"), self, activated=lambda: self.nav.setCurrentRow(self.HELP_ROW))

        if self.cfg.get("check_updates", True):
            # až program naběhne: kontrola na pozadí, výsledek jen jako upozornění nahoře v okně
            QtCore.QTimer.singleShot(self.UPDATE_DELAY_MS, self.check_updates)

    UPDATE_DELAY_MS = 10000

    def title(self) -> str:
        return f"{core.APP_NAME} – verze {VERSION}"

    BOOK_ROW, READER_ROW, MEDIA_ROW, SETTINGS_ROW, HELP_ROW = 1, 2, 3, 8, 9
    AUDIOBOOK_ROW, FILM_ROW, VIDEO_ROW, COMIC_ROW = 4, 5, 6, 7  # části stránky Média (pořadí jako její karty)
    MEDIA_ROWS = (4, 5, 6, 7)
    SUB_INDENT = "      "
    # řádek levého panelu → stránka v self.stack
    STACK_OF_ROW = {0: 0, 1: 1, 2: 2, 3: 3, 4: 3, 5: 3, 6: 3, 7: 3, 8: 4, 9: 5}

    def _show_media_items(self, on: bool):
        for r in self.MEDIA_ROWS:
            self.nav.item(r).setHidden(not on)

    def _media_tab_changed(self, i: int):
        """Část Média přepnutá programem (např. komiks → obrázkový film) → označit ji i v levém panelu."""
        if self.nav.currentRow() in self.MEDIA_ROWS and 0 <= i < len(self.MEDIA_ROWS):
            self.nav.blockSignals(True)
            self.nav.setCurrentRow(self.MEDIA_ROWS[i])
            self.nav.blockSignals(False)
        self.media_page.show_part(i)

    def _nav_changed(self, row: int):
        in_media = row == self.MEDIA_ROW or row in self.MEDIA_ROWS
        self._show_media_items(in_media)
        if row == self.MEDIA_ROW:
            # Média = rozbalit a otevřít naposledy použitou část
            self.nav.setCurrentRow(self.MEDIA_ROWS[max(0, self.media_page.tabs.currentIndex())])
            return
        if row in self.MEDIA_ROWS:
            self.media_page.tabs.setCurrentIndex(self.MEDIA_ROWS.index(row))
        if row in (self.BOOK_ROW, self.READER_ROW) and self.editor is not None:
            # otevřená kniha: Napsat knihu = úpravy, Čtečka = čtení téže knihy
            self.stack.setCurrentWidget(self.editor)
            self.editor.set_mode(row == self.READER_ROW)
            self.editor._update_title()
        else:
            if in_media and not self.media_page.busy:
                self.media_page.refresh()  # audiokniha a film z knihy, která je právě v okně knihy
            self.stack.setCurrentIndex(self.STACK_OF_ROW.get(row, row))
            self.setWindowTitle(self.title())

    def _editor_mode_changed(self, read: bool):
        """Přepínač Úpravy / Čtení v okně knihy → označit v levém panelu Napsat knihu nebo Čtečka."""
        row = self.READER_ROW if read else self.BOOK_ROW
        if self.nav.currentRow() in (self.BOOK_ROW, self.READER_ROW) and self.nav.currentRow() != row:
            self.nav.blockSignals(True)
            self.nav.setCurrentRow(row)
            self.nav.blockSignals(False)

    def show_editor(self, ed, read: bool = False):
        """Editor knihy se zobrazí v hlavním okně místo stránky Napsat knihu (jako ve Wordu); read = rovnou čtečka."""
        if ed is not self.editor:
            ed.setWindowFlags(Qt.Widget)
            self.stack.addWidget(ed)
            self.editor = ed
            ed.destroyed.connect(self._editor_destroyed)
            ed.closed.connect(lambda e=ed: self._editor_closed(e))
            ed.mode_changed.connect(self._editor_mode_changed)
            ed.path_changed.connect(lambda old, new, e=ed: self._editor_path_changed(e, old, new))
        row = self.READER_ROW if read else self.BOOK_ROW
        if self.nav.currentRow() != row:
            self.nav.setCurrentRow(row)  # → _nav_changed
        else:
            self._nav_changed(row)
        ed.show()
        if not read:
            ed.text.setFocus()

    def close_editor(self) -> bool:
        """Zavře editor (zeptá se na neuložené změny); False, když uživatel zavření zrušil."""
        return self.editor is None or self.editor.close()

    def _editor_path_changed(self, ed, old, new):
        """Editor uložil knihu jako nový soubor (třeba na jiný disk): karta Napsat knihu jde s ním."""
        book = self.book
        if book.path is not None and Path(book.path) == Path(old):
            book.project, book.path = ed.project, Path(new)
            book.update_path_info()
        book.remember_recent(new)

    def _editor_closed(self, ed):
        if ed is not self.editor:
            return
        book = self.book
        if book.path is not None and Path(book.path) == ed.path:
            book.project = ed.project  # karta Napsat knihu nesmí zůstat se starší kopií (bez scén, komiksu…)
        self.editor = None
        self.stack.removeWidget(ed)
        self._nav_changed(self.nav.currentRow())
        self.book.update_buttons()

    def _editor_destroyed(self, *_):
        try:
            self.book.update_buttons()
        except RuntimeError:  # okno se zavírá
            pass

    def _restore_geometry(self):
        """Velikost a poloha okna z minula – jen když se vejde na některou z obrazovek."""
        geo = self.cfg.get("window_geometry")
        if not geo:
            return
        old = self.saveGeometry()
        if not self.restoreGeometry(QtCore.QByteArray.fromBase64(geo.encode("ascii"))):
            return
        fits = any(s.availableGeometry().adjusted(-20, -20, 20, 20).contains(self.frameGeometry())
                   for s in QtGui.QGuiApplication.screens())
        if not fits and not self.isMaximized():
            self.restoreGeometry(old)

    def _running_work(self) -> list:
        """Okna/karty, které právě něco dělají (překlad, psaní knihy, kreslení…)."""
        return [w for w in [self, *self.findChildren(QtCore.QObject)] if getattr(w, "busy", False) is True]

    def stop_all_work(self):
        """Zastaví všechno, co běží na pozadí: Ollama přestane počítat, Stable Diffusion se ukončí."""
        for w in [self, *self.findChildren(QtCore.QObject)]:
            ev = getattr(w, "cancel", None)
            if isinstance(ev, threading.Event):
                ev.set()
        try:
            import image_ai

            image_ai.stop_all()
        except Exception:  # noqa: BLE001 – zavření nesmí spadnout
            pass

    def closeEvent(self, e):
        if not self.close_editor():
            e.ignore()
            return
        if self._running_work() and QtWidgets.QMessageBox.question(
                self, core.APP_NAME, "Program právě pracuje (překlad, psaní knihy nebo kreslení).\n\n"
                "Zastavit práci a ukončit program? Hotové části zůstanou uložené – rozepsaná kniha i "
                "přeložené úseky – a příště se na ně naváže.") != QtWidgets.QMessageBox.Yes:
            e.ignore()
            return
        self.stop_all_work()
        try:  # Ollama hned uvolní grafickou kartu a paměť (jinak model drží ještě 5 minut)
            from free_engines import ollama_unload

            ollama_unload()
        except Exception:  # noqa: BLE001
            pass
        try:  # Ollamu, kterou spustil program sám (Ollama podle potřeby), zase ukončit
            import ollama_launcher

            ollama_launcher.stop()
        except Exception:  # noqa: BLE001
            pass
        try:  # stejně LibreTranslate a llama.cpp, které spustil program
            import libre_launcher
            import llama_local

            libre_launcher.stop()
            llama_local.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.cfg["window_geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
            self.save_cfg()
        except Exception:  # noqa: BLE001 – zavření okna nesmí spadnout kvůli nastavení
            pass
        pending = getattr(self, "_install_on_close", None)
        if pending:  # stažená nová verze: nainstalovat po zavření programu
            try:
                updater.start_install(*pending)
            except OSError as ex:
                box = QtWidgets.QMessageBox(QtWidgets.QMessageBox.Warning, "Nová verze",
                                            f"Instalaci se nepodařilo spustit:\n{ex}\n\nNová verze je stažená – "
                                            "spusťte ji ručně dvojklikem na Prekladac-Setup.exe. Pokud ji blokuje "
                                            "antivirus nebo Inteligentní řízení aplikací, povolte ji tam, nebo ji "
                                            "stáhněte z GitHubu (Nastavení → Info).", parent=self)
                b_open = box.addButton("📂 Otevřít složku s instalátorem", QtWidgets.QMessageBox.AcceptRole)
                box.addButton("Zavřít", QtWidgets.QMessageBox.RejectRole)
                box.exec()
                if box.clickedButton() is b_open:
                    updater.open_folder(pending[0])
        super().closeEvent(e)

    def skin_changed(self):
        """Volá skins.apply(): logo ze skinu (nebo ikona programu)."""
        from qt_skins import apply_logo

        apply_logo(self.logo, app_icon())

    def open_services(self):
        """Nastavení → Služby a klíče."""
        self.nav.setCurrentRow(self.SETTINGS_ROW)
        self.settings.tabs.setCurrentIndex(0)

    def open_skin_file(self, path: str):
        """Soubor .skin otevřený dvojklikem ve Windows: nainstalovat a ukázat v Nastavení → Vzhled."""
        self.nav.setCurrentRow(self.SETTINGS_ROW)
        self.settings.tabs.setCurrentWidget(self.settings.skins_tab)
        self.settings.skins_tab.install_file(path)

    def set_sidebar_collapsed(self, collapsed: bool, save: bool = True):
        """Sbalený panel = úzký proužek jen s ikonami; tlačítko ☰ ho zase rozbalí."""
        self.sidebar_collapsed = collapsed
        self.side.setFixedWidth(72 if collapsed else 220)
        self.logo.setVisible(not collapsed)
        self.brand.setVisible(not collapsed)
        self.side_toggle.setToolTip("Rozbalit panel" if collapsed else "Skrýt panel")
        for i in range(self.nav.count()):
            it = self.nav.item(i)
            name = it.data(Qt.UserRole)
            it.setText("" if collapsed else (self.SUB_INDENT if i in self.MEDIA_ROWS else "") + name)
            it.setToolTip(name if collapsed else "")
        if save:
            self.cfg["sidebar_collapsed"] = collapsed
            self.save_cfg()

    def check_updates(self, manual: bool = False):
        """Zjistí na GitHubu novou verzi; při automatické kontrole mlčí, když žádná není."""
        skip = "" if manual else self.cfg.get("skip_version", "")

        def done(info, err):
            if err:
                if manual:
                    QtWidgets.QMessageBox.warning(self, "Nová verze",
                                                  f"Novou verzi se nepodařilo zjistit:\n{err}")
                return
            if info:
                self.offer_update(info, auto=not manual)
            elif manual:
                QtWidgets.QMessageBox.information(
                    self, "Nová verze", f"Máte nejnovější verzi ({VERSION})." if VERSION[:1].isdigit()
                    else "Vývojová verze (spuštěná z Pythonu) se neaktualizuje.")

        run_bg(lambda: updater.check(VERSION, skip), done)

    def offer_update(self, info: dict, auto: bool = False):
        """Nová verze: automaticky se stáhne na pozadí (Nastavení → Obecné), jinak nabídka Aktualizovat teď.
        Při kontrole po spuštění jen upozornění nahoře v okně – nic nevyskakuje a práci nepřeruší."""
        if auto and self.cfg.get("auto_update", True) and info.get("sha256"):
            run_bg(lambda: updater.download_setup(info), lambda path, err: self._update_ready(info, path, err), owner=self)
            return
        if auto:
            self.notice.show_notice(
                f"🆕 Je k dispozici nová verze {info['version']} (máte {VERSION}).",
                [("⬇ Aktualizovat teď", lambda: self.download_update(info)),
                 ("Stáhnout v prohlížeči", lambda: webbrowser.open(info["setup_url"])),
                 ("Tuto verzi přeskočit", lambda: self._skip_version(info))])
            return
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle("Nová verze")
        box.setIcon(QtWidgets.QMessageBox.Icon.Information)
        box.setText(f"<b>Je k dispozici nová verze {info['version']}</b> (máte {VERSION}).")
        box.setInformativeText(
            "„Aktualizovat teď“ stáhne instalátor, ověří ho a nainstaluje přes stávající verzi – program se zavře "
            "a po instalaci znovu spustí. Nastavení, klíče i rozepsané knihy zůstanou zachované.")
        now = box.addButton("⬇ Aktualizovat teď", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        web = box.addButton("Stáhnout v prohlížeči", QtWidgets.QMessageBox.ButtonRole.ActionRole)
        skip = box.addButton("Tuto verzi přeskočit", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        box.addButton("Později", QtWidgets.QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(now)
        box.exec()
        if box.clickedButton() is now:
            self.download_update(info)
        elif box.clickedButton() is web:
            webbrowser.open(info["setup_url"])
        elif box.clickedButton() is skip:
            self.cfg["skip_version"] = info["version"]
            self.save_cfg()

    def download_update(self, info: dict):
        """Stáhne instalátor s ukazatelem průběhu a hned ho nainstaluje."""
        import threading

        dlg = QtWidgets.QProgressDialog(f"Stahuji verzi {info['version']}…", "Zrušit", 0, 100, self)
        dlg.setWindowTitle("Aktualizace")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        cancel = threading.Event()
        dlg.canceled.connect(cancel.set)
        state = {"done": 0, "total": info.get("size") or 0}
        timer = QtCore.QTimer(dlg)
        timer.timeout.connect(lambda: dlg.setValue(int(100 * state["done"] / state["total"])) if state["total"] else None)
        timer.start(200)

        def prog(done, total):
            state["done"], state["total"] = done, total or state["total"]

        def finished(path, err):
            timer.stop()
            dlg.close()
            if err:
                if not cancel.is_set():
                    QtWidgets.QMessageBox.warning(self, "Aktualizace", str(err))
                return
            self.install_update(path, now=True)

        run_bg(lambda: updater.download_setup(info, prog, cancel), finished, owner=self)
        dlg.show()

    def _skip_version(self, info: dict):
        self.cfg["skip_version"] = info["version"]
        self.save_cfg()

    def _update_ready(self, info: dict, path, err):
        """Nová verze stažená na pozadí: upozornění nahoře v okně – nainstaluje se po zavření, nebo hned."""
        if err:  # stažení se nepovedlo – nabídne se jako upozornění s tlačítkem Aktualizovat teď
            self.offer_update(dict(info, sha256=""), auto=True)
            return
        self.install_update(path, now=False)
        self.notice.show_notice(
            f"✓ Nová verze {info['version']} je stažená a ověřená – nainstaluje se po zavření programu.",
            [("Nainstalovat teď", lambda: self.install_update(path, now=True)),
             ("Teď neinstalovat", lambda: setattr(self, "_install_on_close", None))])

    def install_update(self, path, now: bool):
        """now=True: zavřít program a hned instalovat (pak se spustí znovu); jinak instalace až po zavření."""
        self._install_on_close = (path, now)
        if now:
            self.close()

    def save_cfg(self):
        try:
            core.save_config(self.cfg)
        except Exception as e:  # noqa: BLE001
            self.translate.logv.log(f"Nastavení se nepodařilo uložit: {e}")

    def refresh_statuses(self):
        self.translate.refresh_status()
        self.book.on_service()


def restart_app() -> None:
    """Spustí program znovu (po změně jazyka) a tento zavře."""
    args = sys.argv[1:] if getattr(sys, "frozen", False) else sys.argv
    QtCore.QProcess.startDetached(sys.executable, args)
    QtWidgets.QApplication.quit()


def main(skin_file: str | None = None) -> int:
    import startup_time

    clock = startup_time.Clock()
    QtWidgets.QApplication.setHighDpiScaleFactorRoundingPolicy(
        QtCore.Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    if sys.platform == "win32":  # vlastní ikona na hlavním panelu Windows (ne ikona Pythonu)
        try:
            import ctypes

            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Micha741.Prekladac")
        except Exception:  # noqa: BLE001
            pass
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv)
    qapp.setApplicationName(core.APP_NAME)
    qapp.setWindowIcon(app_icon())
    qapp.setStyle("Fusion")
    qapp.setStyleSheet(STYLESHEET)
    bridge()
    try:  # vzhled (skin) – chyba skinu nesmí zabránit spuštění
        skins.apply(skins.find(core.load_config().get("skin")), qapp)
    except Exception:  # noqa: BLE001
        pass
    try:  # jazyk programu (čeština = beze změny)
        cfg = core.load_config()
        if not i18n.load(cfg.get("ui_lang") or i18n.system_language()):
            i18n.load("cs")
        i18n.install(qapp)
    except Exception:  # noqa: BLE001 – chyba jazyka nesmí zabránit spuštění
        i18n.load("cs")
    win = MainWindow()
    win.show()

    def started():
        line = clock.done()
        try:
            win.settings.start_info.setText("Poslední spuštění: " + line)
        except (AttributeError, RuntimeError):
            pass

    QtCore.QTimer.singleShot(0, started)  # až je okno opravdu vidět
    if skin_file:
        QtCore.QTimer.singleShot(300, lambda: win.open_skin_file(skin_file))
    code = qapp.exec()
    _finish_threads(code)
    return code


def _finish_threads(code: int, wait: float = 3.0) -> None:
    """Po zavření okna: práce na pozadí je zastavená – chvíli počkat, ať doukládá, pak proces opravdu ukončit
    (jinak by Python čekal, až doběhne rozpracovaná dávka, a program by v počítači zůstal viset)."""
    import time

    end = time.monotonic() + wait
    for t in threading.enumerate():
        if t is not threading.main_thread() and not t.daemon:
            t.join(max(0.0, end - time.monotonic()))
    if any(t.is_alive() and not t.daemon for t in threading.enumerate() if t is not threading.main_thread()):
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except Exception:  # noqa: BLE001
                pass
        os._exit(code)
