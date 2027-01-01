"""Levý panel → 🎞 Média → 💬 Komiks: komiks z knihy v okně knihy (i z audioknihy přes přepis Whisper).

Panel = obrázek (kreslí AI, z knihy, ze souboru nebo z připravených fotek) + rámeček s vyprávěním + bubliny
s replikami. Scénář panelů napíše AI, nebo program rozdělí text sám; jde ho upravit. Uloží se jako PDF, CBZ
nebo obrázky. Stejné obrázky bez bublin, s prolínáním, udělají obrázkový film."""
from __future__ import annotations

import copy
import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

import audiobook as ab
import book_images
import comic
import image_ai as iai
import film
from i18n import tr
import qt_power
import qt_ribbon as rb
from qt_common import GpuLine, bridge, label, run_bg
from qt_film import THUMB, AiDraw, ItemEditMixin, PhotoFolderMixin, _pixmap


class ComicPage(AiDraw, ItemEditMixin, PhotoFolderMixin, QtWidgets.QWidget):
    DRAW_WHAT = "panel"
    DRAW_WHAT_4 = "panel"

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.ed = None
        self.cancel = threading.Event()
        self.busy = False
        self.panels: list[dict] = []
        self.ci = -1
        self._thumbs: dict = {}
        self.result: Path | None = None
        self.to_film = None  # obrázky komiksu → obrázkový film (nastaví stránka Média)
        cfg = win.cfg

        hint = ("Komiks z knihy: stránky s panely – obrázek, rámeček s vyprávěním a bubliny s replikami postav. "
                "Obrázky nakreslí AI, nebo použijete obrázky z knihy či vlastní fotky. Nemáte text, jen audioknihu? "
                "Program ji přepíše na text (Whisper, zdarma v počítači).")
        self.b_book = QtWidgets.QPushButton(tr("📂 Otevřít knihu…"))
        self.b_book.clicked.connect(lambda: self.win.media_page.film.open_book())
        self.b_cover_ai = QtWidgets.QPushButton(tr("🎨 Obálka AI…"))
        self.b_cover_ai.setToolTip(tr("AI navrhne obálku knihy s názvem a autorem – komiks ji použije jako první "
                                      "stránku (uloží se do knihy)"))
        self.b_cover_ai.clicked.connect(lambda: __import__("qt_cover").ai_book_cover(self))
        self.b_whisper = QtWidgets.QPushButton(tr("🎙 Přepsat audioknihu na text…"))
        self.b_whisper.setToolTip(tr("Audiokniha bez textu (MP3, M4B…) → kniha s kapitolami; přepis běží ve vašem "
                                     "počítači zdarma (Whisper)"))
        self.b_whisper.clicked.connect(self.transcribe_audiobook)
        self.ch_list = QtWidgets.QListWidget()
        self.ch_list.setMaximumWidth(150)  # úzký – víc místa pro panely; celý název ukáže bublina
        self.ch_list.setTextElideMode(Qt.ElideRight)
        self.ch_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.ch_list.currentRowChanged.connect(self.show_chapter)
        self.panel_list = QtWidgets.QListWidget()
        self.panel_list.setIconSize(QtCore.QSize(*THUMB))
        self.panel_list.setWordWrap(True)
        self.panel_list.setSpacing(2)
        self.panel_list.setMinimumHeight(120)
        self.panel_list.currentRowChanged.connect(self.show_panel)
        self.panel_list.itemDoubleClicked.connect(lambda _it: self.pick_image())
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setPlaceholderText(tr("Vypravěč: text do rámečku\nMarie: replika do bubliny"))
        self.text.setToolTip(tr("Každý řádek jedna bublina: „Jméno: text“. Řádek „Vypravěč: …“ jde do rámečku."))
        self.text.setMaximumHeight(110)
        self.text.textChanged.connect(self._text_edited)
        self.b_ai = QtWidgets.QPushButton(tr("🤖 Scénář pomocí AI"))
        self.b_ai.setToolTip(tr("AI zkrátí text kapitoly do panelů, rozdělí repliky do bublin a popíše obrázky"))
        self.b_ai.clicked.connect(self.ai_script)
        self.b_split = QtWidgets.QPushButton(tr("✂ Rozdělit bez AI"))
        self.b_split.setToolTip(tr("Program rozdělí text sám: vyprávění do rámečků, přímá řeč do bublin"))
        self.b_split.clicked.connect(self.auto_script)
        self.b_image = QtWidgets.QPushButton(tr("🖼 Obrázek…"))
        self.b_image.clicked.connect(self.pick_image)
        self.b_photos = QtWidgets.QPushButton(tr("📁 Fotky ze složky…"))
        self.b_photos.setToolTip(tr("Připravené fotky či obrázky ze složky postupně do panelů (podle názvu)"))
        self.b_photos.clicked.connect(self.photos_to_panels)
        self.b_add = QtWidgets.QPushButton("➕")
        self.b_add.setToolTip(tr("Nový panel za vybraným"))
        self.b_add.clicked.connect(self.add_panel)
        self.b_del = QtWidgets.QPushButton("➖")
        self.b_del.setToolTip(tr("Odebrat panel"))
        self.b_del.clicked.connect(self.remove_panel)
        self.b_up, self.b_down = QtWidgets.QPushButton("⬆"), QtWidgets.QPushButton("⬇")
        self.b_up.setToolTip(tr("Posunout vybraný panel o jedno místo výš (jinak se panely v seznamu nepřesouvají)"))
        self.b_down.setToolTip(tr("Posunout vybraný panel o jedno místo níž"))
        self.b_up.clicked.connect(lambda: self.move_panel(-1))
        self.b_down.clicked.connect(lambda: self.move_panel(1))
        self.b_save_img = QtWidgets.QPushButton(tr("💾 Uložit obrázek"))
        self.b_save_img.setToolTip(tr("Vybraný panel do souboru: jen nakreslený obrázek, nebo i s textem a bublinami"))
        m = QtWidgets.QMenu(self.b_save_img)
        m.addAction(tr("🖼 Jen obrázek…"), lambda: self.save_item_image(self.panel_list.currentRow()))
        m.addAction(tr("💬 Panel s textem a bublinami…"), lambda: self.save_panel_picture(self.panel_list.currentRow()))
        self.b_save_img.setMenu(m)
        self.b_preview = QtWidgets.QPushButton(tr("👁 Náhled"))
        self.b_preview.setToolTip(tr("Stránka komiksu s vybraným panelem"))
        self.b_preview.clicked.connect(self.preview)
        self.b_undo = QtWidgets.QPushButton(tr("↶ Zpět"))
        self.fmt = QtWidgets.QComboBox()
        for key, text in comic.FORMATS.items():
            self.fmt.addItem(tr(text), key)
        self.fmt.setCurrentIndex(max(0, self.fmt.findData(cfg.get("comic_format", "pdf"))))
        self.fmt.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.fmt.setMinimumContentsLength(16)
        self.ch_from, self.ch_to = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        self.b_film = QtWidgets.QPushButton(tr("🎬 Film z obrázků komiksu"))
        self.b_film.setToolTip(tr("Stejné obrázky bez bublin, s pomalým pohybem kamery a prolínáním – scény "
                                  "obrázkového filmu vybraných kapitol se nastaví podle panelů"))
        self.b_film.clicked.connect(self.make_film_scenes)
        self.b_open = QtWidgets.QPushButton(tr("📂 Otevřít komiks"))
        self.b_open.setVisible(False)
        self.b_open.clicked.connect(self.open_result)
        self.b_start = QtWidgets.QPushButton(tr("💬 Uložit komiks"))
        self.b_start.setObjectName("Primary")
        self.b_start.clicked.connect(self.start)

        for b in (self.b_add, self.b_del, self.b_up, self.b_down):
            b.setFixedWidth(42)
        # písmo textu panelu: tučně / kurzíva (značky **…** a *…*) a velikost písma panelu
        self.b_bold, self.b_italic = QtWidgets.QPushButton("B"), QtWidgets.QPushButton("I")
        fb = self.b_bold.font()
        fb.setBold(True)
        self.b_bold.setFont(fb)
        fi = self.b_italic.font()
        fi.setItalic(True)
        self.b_italic.setFont(fi)
        self.b_bold.setToolTip(tr("Tučně (Ctrl+B) – označený text v panelu se uloží jako **text**"))
        self.b_italic.setToolTip(tr("Kurzíva (Ctrl+I) – označený text v panelu se uloží jako *text*"))
        for b, mark in ((self.b_bold, "**"), (self.b_italic, "*")):
            b.setFixedWidth(42)
            b.clicked.connect(lambda _=False, m=mark: self.format_text(m))
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+B"), self.text, activated=lambda: self.format_text("**"),
                        context=Qt.WidgetShortcut)
        QtGui.QShortcut(QtGui.QKeySequence("Ctrl+I"), self.text, activated=lambda: self.format_text("*"),
                        context=Qt.WidgetShortcut)
        self.text_size = QtWidgets.QComboBox()
        for name, f in comic.TEXT_SIZES.items():
            self.text_size.addItem(tr(name), f)
        self.text_size.setCurrentIndex(1)
        self.text_size.setToolTip(tr("Velikost písma v bublinách a rámečku tohoto panelu (když se text nevejde, "
                                     "písmo se samo trochu zmenší)"))
        self.text_size.activated.connect(self._size_chosen)
        self.b_size_all = QtWidgets.QPushButton(tr("Všem panelům"))
        self.b_size_all.setToolTip(tr("Stejnou velikost písma dát všem panelům kapitoly"))
        self.b_size_all.clicked.connect(self._size_all)
        # počet okýnek v kapitole: automaticky podle délky textu, nebo pevně
        self.panel_count = QtWidgets.QSpinBox()
        self.panel_count.setRange(0, 200)
        self.panel_count.setSpecialValueText(tr("podle textu"))
        self.panel_count.setValue(int(cfg.get("comic_panel_count", 0) or 0))
        self.panel_count.setToolTip(tr("Kolik okýnek (panelů) má mít kapitola. „podle textu“ = asi jedno na 80–150 "
                                       "slov. Číslo = scénář od AI i rozdělení bez AI udělá právě tolik panelů "
                                       "(z krátkého textu nejvýš tolik, kolik ho jde rozdělit)."))
        self.panel_count.valueChanged.connect(self._count_changed)
        # ---------- pás karet (jako ve Wordu)
        tabs = [(tr("Domů"), rb.row(
            rb.group(tr("Kniha"), [self.b_book, self.b_cover_ai], [self.b_whisper]),
            rb.group(tr("Scénář"), [self.b_ai, self.b_split], [tr("Okýnek:"), self.panel_count]),
            rb.group(tr("Písmo"), [self.b_bold, self.b_italic, self.text_size], [None, None, self.b_size_all]),
            rb.group(tr("Panely"), [self.b_add, self.b_del, self.b_undo], [self.b_up, self.b_down]),
            rb.group(tr("Obrázek"), [self.b_image, self.b_preview], [self.b_photos, self.b_save_img])))]
        tabs += self._ai_tabs(cfg)
        tabs.append((tr("💾 Uložit"), rb.row(
            rb.group(tr("Formát"), [tr("Uložit jako:"), self.fmt]),
            rb.group(tr("Kapitoly"), [self.ch_from, tr("až"), self.ch_to]),
            rb.group(tr("Film"), [self.b_film]))))
        top, self.ribbon = rb.bar(tabs, tr("Uložit"), [self.b_start, self.b_open])
        self._book_parts = [self.ribbon.widget(i) for i in range(1, self.ribbon.count())] + [
            self.b_ai, self.b_split, self.panel_count, self.b_bold, self.b_italic, self.text_size, self.b_size_all, self.b_add, self.b_del, self.b_up, self.b_down, self.b_undo, self.b_image,
            self.b_preview, self.b_photos, self.b_save_img, self.b_start]

        # ---------- pracovní plocha: kapitoly | panely | text a popis obrázku
        self.book_info = label("", None)
        self.hint = label(hint, "Hint")
        self.hint.setVisible(False)  # bez popisu nahoře – vysvětlení je v bublině
        self.book_info.setToolTip(tr(hint))
        self.body = QtWidgets.QSplitter(Qt.Horizontal)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(self.ch_list)
        self.body.addWidget(self.panel_list)
        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.text.setMaximumHeight(16777215)
        rl.addWidget(self._text_and_prompt_tabs(self.text, "💬 Scénář panelu"), 1)
        self.body.addWidget(right)
        self.body.setStretchFactor(1, 3)
        self.body.setStretchFactor(2, 2)
        self.body.setSizes([150, 520, 360])
        work = QtWidgets.QWidget()
        wl = QtWidgets.QVBoxLayout(work)
        wl.setContentsMargins(10, 6, 10, 0)
        wl.addWidget(self.book_info)
        wl.addWidget(self.hint)
        wl.addWidget(self.body, 1)

        # ---------- průběh a záznam dole
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(50)
        split = QtWidgets.QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(work)
        split.addWidget(rb.bottom(self.bar, GpuLine(self.bar), self.log, self._save_row()))
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 1)
        split.setSizes([520, 120])
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(top)
        root.addWidget(split, 1)
        self._edit_setup()
        self.refresh()

    # ------------------------------------------------------------ kniha
    @property
    def project(self) -> dict | None:
        return self.ed.project if self.ed is not None else None

    def refresh(self):
        ed = getattr(self.win, "editor", None)
        if ed is not None:
            ed.store_current()
        changed = ed is not self.ed
        old, self.ed = self.ed, ed
        self._watch_save(old, ed)
        proj = ed.project if ed is not None else None
        has = bool(proj and proj.get("chapters"))
        self._enable(has)
        if not has:
            self.book_info.setText(tr("Otevřete knihu – komiks se udělá z knihy v okně knihy. Z audioknihy bez "
                                      "textu nejdřív udělejte text tlačítkem 🎙."))
            self.ch_list.clear()
            self.panel_list.clear()
            self.ci = -1
            return
        names = [t for t, _p in ab.chapter_texts(proj)]
        self.book_info.setText(f"<b>{ed.outline.get('title') or tr('kniha')}</b> – "
                               + tr("{} kapitol, {} obrázků").format(len(names), len(proj.get("images") or {})))
        cur = self.ch_list.currentRow() if not changed else 0
        self.ch_list.blockSignals(True)
        self.ch_list.clear()
        for i, t in enumerate(names):
            self.ch_list.addItem(f"{i + 1}. {t}")
            self.ch_list.item(i).setToolTip(f"{i + 1}. {t}")
        self.ch_list.blockSignals(False)
        for sb in (self.ch_from, self.ch_to):
            sb.setRange(1, max(1, len(names)))
        if changed:
            self.ch_from.setValue(1)
            self.ch_to.setValue(len(names))
            self._thumbs.clear()
        self.ci = -1
        self.ch_list.setCurrentRow(min(max(0, cur), len(names) - 1))

    def show_chapter(self, ci: int):
        if ci < 0 or not self.project:
            return
        self.ci = ci
        self.panels = comic.panels_for(self.project, ci)
        self.fill()
        self._undo_reset()
        part = None if self.busy else comic.script_partial(self.project, ci)
        if part:
            self.append(tr("ℹ Scénář kapitoly {} je rozepsaný ({} z {} částí) – 🤖 Scénář pomocí AI ho dopíše od "
                           "místa, kde se skončilo.").format(ci + 1, part["done"], part["chunks"]))
        if comic.script_outdated(self.project, ci):
            self.append(tr("ℹ Text kapitoly {} se od scénáře změnil – panely s replikami, popisy a obrázky "
                           "zůstaly. Nové rozdělení podle textu: ✂ Rozdělit bez AI nebo 🤖 Scénář pomocí AI.")
                        .format(ci + 1))

    def _thumb(self, name: str | None) -> QtGui.QIcon:
        if name not in self._thumbs:
            data = book_images.get_image(self.project, name) if name else None
            try:
                self._thumbs[name] = QtGui.QIcon(_pixmap(film.scene_picture(data, THUMB, "" if data else "?")))
            except Exception:  # noqa: BLE001 – poškozený obrázek
                self._thumbs[name] = QtGui.QIcon()
        return self._thumbs[name]

    def fill(self, select: int = 0):
        self.panel_list.blockSignals(True)
        self.panel_list.clear()
        for k, p in enumerate(self.panels):
            text = comic.plain(comic.panel_text(p)) or tr("(prázdný panel)")
            head = (tr("Panel {}").format(k + 1) + ("" if p.get("image") else " · " + tr("bez obrázku"))
                    + self._place_suffix(p))
            self.panel_list.addItem(QtWidgets.QListWidgetItem(
                self._thumb(p.get("image")), head + "\n" + (text[:160] + "…" if len(text) > 160 else text)))
        self.panel_list.blockSignals(False)
        self.panel_list.setCurrentRow(min(select, len(self.panels) - 1))
        self.show_panel(self.panel_list.currentRow())

    def _show_prompt(self, k: int):
        self.show_panel(k)

    def show_panel(self, k: int):
        self.set_text_keep(self.text, comic.panel_text(self.panels[k]) if 0 <= k < len(self.panels) else "")
        self.text.setEnabled(0 <= k < len(self.panels))
        f = float(self.panels[k].get("text_size") or 1.0) if 0 <= k < len(self.panels) else 1.0
        self.text_size.setCurrentIndex(max(0, self.text_size.findData(f)))
        self._set_prompt_edit(k)
        self._move_buttons()

    def _move_buttons(self):
        """⬆ ⬇ jen tam, kam se panel opravdu posunout dá (první nejde výš, poslední níž)."""
        k = self.panel_list.currentRow()
        ok = 0 <= k < len(self.panels) and not getattr(self, "busy", False)
        self.b_up.setEnabled(ok and k > 0)
        self.b_down.setEnabled(ok and k + 1 < len(self.panels))

    def _text_edited(self):
        k = self.panel_list.currentRow()
        if not 0 <= k < len(self.panels):
            return
        p = self.panels[k]
        old = p.get("bubbles") or []
        p["caption"], p["bubbles"] = comic.parse_panel_text(self.text.toPlainText())
        for i, b in enumerate(p["bubbles"]):  # posunutí bubliny a ocásek z náhledu zůstanou při psaní textu
            if i < len(old):
                b.update({f: old[i][f] for f in ("pos", "tail") if f in old[i]})
        comic.save_panels(self.project, self.ci, self.panels)
        self.ed.mark_changed()
        self._snap = copy.deepcopy(self.panels)  # psaní textu vrací Ctrl+Z v textovém poli
        it = self.panel_list.item(k)
        text = comic.plain(comic.panel_text(p))
        it.setText(it.text().split("\n", 1)[0] + "\n" + (text[:160] + "…" if len(text) > 160 else text))

    # ------------------------------------------------------------ písmo
    def format_text(self, mark: str):
        """Tučně / kurzíva: označený text obalí značkami (znovu = značky pryč); bez výběru vloží značky do kurzoru."""
        if not self.text.isEnabled():
            return
        c = self.text.textCursor()
        sel = c.selectedText()
        if sel.startswith(mark) and sel.endswith(mark) and len(sel) >= 2 * len(mark) and \
                not (mark == "*" and sel.startswith("**") and not sel.startswith("***")):
            c.insertText(sel[len(mark):-len(mark)])
            return
        if sel:
            core = sel.strip()
            lead, trail = sel[:len(sel) - len(sel.lstrip())], sel[len(sel.rstrip()):]
            c.insertText(f"{lead}{mark}{core}{mark}{trail}")  # mezery kolem výběru zůstanou venku
        else:
            c.insertText(mark + mark)
            c.movePosition(QtGui.QTextCursor.Left, n=len(mark))
            self.text.setTextCursor(c)
        self.text.setFocus()

    def _size_chosen(self, _i=None):
        k = self.panel_list.currentRow()
        if not 0 <= k < len(self.panels):
            return
        f = self.text_size.currentData()
        if f == 1.0:
            self.panels[k].pop("text_size", None)
        else:
            self.panels[k]["text_size"] = f
        self._save(k)

    def _size_all(self):
        f = self.text_size.currentData()
        for p in self.panels:
            if f == 1.0:
                p.pop("text_size", None)
            else:
                p["text_size"] = f
        self._save(max(0, self.panel_list.currentRow()))

    def _count_changed(self, n: int):
        self.win.cfg["comic_panel_count"] = n
        self.win.save_cfg()

    def _save(self, select: int = 0, final: bool = False):
        self._undo_record()
        comic.save_panels(self.project, self.ci, self.panels, final)
        self.ed.mark_changed()
        self._keep_scroll(self.fill, select)

    # ------------------------------------------------------------ scénář
    def auto_script(self):
        if self.ci < 0 or not self.project:
            return
        if any(p.get("image") or (p.get("prompt") or "").strip() for p in self.panels) and \
                QtWidgets.QMessageBox.question(
                self, tr("Komiks"), tr("Rozdělit kapitolu znovu? Současné panely i jejich obrázky se nahradí.")) \
                != QtWidgets.QMessageBox.Yes:
            return
        import cast as cs

        _t, paras = comic.chapter_paras(self.project, self.ci)
        self.panels = comic.fit_count(comic.auto_panels(paras, cs.state(self.project)["chars"]),
                                      self.panel_count.value())
        self._save(final=True)

    def ai_script(self):
        """🤖 Scénář pomocí AI: v této kapitole, nebo v kapitolách od–do; pak se může rovnou kreslit."""
        if self.busy or self.ci < 0 or not self.project:
            return
        chapters = self._ask_chapters(tr("🤖 Scénář pomocí AI"))
        if not chapters:
            return
        done_ch = [c for c in chapters if comic.has_script(self.project, c)]
        if done_ch:
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Question)
            box.setWindowTitle(tr("Komiks"))
            box.setText(tr("Kapitoly {} už scénář mají – napsat ho znovu? Jejich panely i obrázky se nahradí.")
                        .format(", ".join(str(c + 1) for c in done_ch)))
            b_all = box.addButton(tr("Napsat znovu"), QtWidgets.QMessageBox.DestructiveRole)
            b_rest = box.addButton(tr("Jen kde chybí"), QtWidgets.QMessageBox.AcceptRole) \
                if len(done_ch) < len(chapters) else None
            box.addButton(QtWidgets.QMessageBox.Cancel)
            box.setDefaultButton(b_rest or b_all)
            self._rewrite_box = box  # pro testy
            box.exec()
            if box.clickedButton() is b_rest and b_rest is not None:
                chapters = [c for c in chapters if c not in done_ch]
            elif box.clickedButton() is not b_all:
                return
        self.write_scripts(chapters, then_draw=chapters)

    def write_scripts(self, chapters: list[int], then_draw: list[int] | None = None):
        """Scénáře kapitol od AI jeden po druhém; potom (je-li zapnuté „Pak rovnou kreslit“) kreslení."""
        try:
            complete = self._ai_complete()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Komiks"), str(e))
            return
        proj, style, count = self.project, self.style.currentText(), self.panel_count.value()
        texts = {ci: comic.chapter_paras(proj, ci)[1] for ci in chapters}
        # rozepsané scénáře (zastavené uprostřed kapitoly) – pokračuje se od hotové části
        resumes = {ci: comic.script_partial(proj, ci, count) for ci in chapters}
        self._busy(True)

        def work():
            self._ensure_looks(complete, proj)
            for n, ci in enumerate(chapters, 1):
                if self.cancel.is_set():
                    raise iai.ImageError(tr("Zastaveno."))
                self.append(tr("🤖 Píšu scénář kapitoly {}…").format(ci + 1)
                            + (f" ({n}/{len(chapters)})" if len(chapters) > 1 else ""))
                panels = comic.ai_panels(
                    texts[ci], proj, complete, style, self.append, self.cancel, count=count, resume=resumes[ci],
                    on_part=lambda pn, d, t, ci=ci: bridge().later(
                        lambda: self._script_part(proj, ci, pn, d, t, count)))
                if not panels:
                    raise iai.ImageError(tr("AI nevrátila žádné panely."))
                bridge().later(lambda ci=ci, panels=panels: self._script_done(proj, ci, panels))
                bridge().later(lambda n=n: self.bar.setValue(int(n / len(chapters) * 1000)))

        def done(_res, err):
            self._busy(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                if comic.script_partial(proj, self.ci) or any(comic.script_partial(proj, c) for c in chapters):
                    self.log.appendPlainText(tr("ℹ Hotové části scénáře zůstaly uložené – 🤖 Scénář pomocí AI "
                                                "příště pokračuje od místa, kde se skončilo."))
                return
            if then_draw:
                self._after_ai(then_draw)

        run_bg(work, done, owner=self)

    def _script_part(self, proj, ci: int, panels: list[dict], done: int, total: int, count: int):
        """Hotová část kapitoly: panely se hned ukážou a uloží – po zastavení zůstanou a AI na ně příště naváže."""
        if proj is not self.project:
            return
        comic.save_partial(proj, ci, panels, done, total, count)
        self.ed.mark_changed()
        if ci == self.ci:
            self.panels = [dict(p) for p in panels]
            self._keep_scroll(self.fill, max(0, len(panels) - 1))
        self.log.appendPlainText(tr("   ✓ část {}/{} hotová – zatím {} panelů (uloženo)").format(
            done, total, len(panels)))

    def _script_done(self, proj, ci: int, panels: list[dict]):
        if proj is not self.project:
            return
        if ci == self.ci:
            self.panels = panels
            self._save(final=True)
        else:
            comic.save_panels(proj, ci, panels, final=True)
            self.ed.mark_changed()
        self.log.appendPlainText(tr("✓ Scénář kapitoly {}: {} panelů.").format(ci + 1, len(panels)))
        odd = comic.unknown_speakers(proj, comic.chapter_paras(proj, ci)[1], panels)
        if odd:
            self.log.appendPlainText(tr("⚠ Neznámá postava v bublinách kapitoly {}: {} – v textu kapitoly ani v "
                                        "seznamu postav není, AI si ji nejspíš vymyslela. Opravte jméno v panelu "
                                        "(nebo ji doplňte na kartu 👤 Postavy).").format(ci + 1, ", ".join(odd)))

    def _missing_script(self, chapters: list[int]) -> list[int]:
        return [c for c in chapters if not comic.has_script(self.project, c)]

    def add_panel(self):
        if self.ci < 0:
            return
        k = self.panel_list.currentRow() + 1
        self.panels.insert(k, {"caption": "", "bubbles": [], "image": None})
        self._save(k)
        self.text.setFocus()

    def remove_panel(self):
        k = self.panel_list.currentRow()
        if 0 <= k < len(self.panels):
            del self.panels[k]
            self._save(max(0, k - 1))

    def move_panel(self, d: int):
        k = self.panel_list.currentRow()
        if 0 <= k < len(self.panels) and 0 <= k + d < len(self.panels):
            self.panels[k], self.panels[k + d] = self.panels[k + d], self.panels[k]
            self._save(k + d)

    # ------------------------------------------------------------ obrázky
    def pick_image(self):
        k = self.panel_list.currentRow()
        if k < 0 or not self.project:
            return
        menu = QtWidgets.QMenu(self)
        self._image_actions(menu, k)
        menu.exec(QtGui.QCursor.pos())

    # háčky pro ItemEditMixin
    def _list_widget(self):
        return self.panel_list

    def _store_items(self):
        comic.save_panels(self.project, self.ci, self.panels)
        self.ed.mark_changed()

    def _set_items(self, items: list[dict], select: int = 0):
        self.panels = items
        comic.save_panels(self.project, self.ci, self.panels)
        self.ed.mark_changed()
        self._keep_scroll(self.fill, select)

    def _image_actions(self, menu, k: int):
        self._image_menu(menu, k, tr("🗑 Odebrat obrázek"))
        menu.addAction(tr("💬 Uložit panel s textem a bublinami…"), lambda: self.save_panel_picture(k))
        menu.addSeparator()
        menu.addAction(tr("📁 Fotky ze složky od tohoto panelu…"), self.photos_to_panels)

    def save_panel_picture(self, k: int):
        """💬 Panel jako jeden obrázek i s rámečkem vypravěče a bublinami (jako v komiksu)."""
        import io

        from PIL import Image

        if not 0 <= k < len(self.panels):
            return None
        panel = self.panels[k]
        data = book_images.get_image(self.project, panel["image"]) if panel.get("image") else None
        w, h = 1600, 900
        if data:
            with Image.open(io.BytesIO(data)) as im:
                w, h = 1600, max(400, round(1600 * im.height / max(1, im.width)))
        page = Image.new("RGB", (w, h), (255, 255, 255))
        comic.draw_panel(page, (0, 0, w, h), panel, data, scale=w / comic.PAGE[0])  # písmo jako na stránce
        buf = io.BytesIO()
        page.save(buf, "PNG")
        return self._save_bytes_as(buf.getvalue(), "png", self._item_image_name(k, " s textem"))

    def _item_actions(self, menu, k: int):
        menu.addAction(tr("➕ Nový panel za tímto"), self.add_panel)
        ok = 0 <= k < len(self.panels)
        for text, fn, on in ((tr("➖ Odebrat panel"), self.remove_panel, ok),
                             (tr("⬆ Posunout výš"), lambda: self.move_panel(-1), ok and k > 0),
                             (tr("⬇ Posunout níž"), lambda: self.move_panel(1), ok and k + 1 < len(self.panels))):
            menu.addAction(text, fn).setEnabled(on)
        menu.addAction(tr("👁 Náhled stránky"), self.preview).setEnabled(ok)

    def _set_image(self, k: int, name: str | None):
        self.panels[k]["image"] = name
        self._save(k)

    def _image_from_file(self, k: int):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Obrázek panelu"), self.win.cfg.get("last_dir", ""),
                                                     tr("Obrázky (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"))
        if f:
            self._set_image(k, self._add_photo(Path(f)))

    def photos_to_panels(self):
        if not self.panels:
            return
        photos = self.choose_photos()
        if not photos:
            return
        start = max(0, self.panel_list.currentRow())
        n = 0
        for p, f in zip(self.panels[start:], photos):
            name = self._add_photo(f)
            if name:
                p["image"] = name
                n += 1
        self._thumbs.clear()
        self._save(start)
        self.log.appendPlainText(tr("✓ {} fotek v panelech {}–{}.").format(n, start + 1, start + n))

    # ------------------------------------------------------------ kreslení AI (háčky pro AiDraw)
    def _draw_items(self) -> list[dict]:
        return self.panels

    def _draw_current(self) -> int:
        return self.panel_list.currentRow()

    def _draw_text(self, k: int) -> str:
        return comic.panel_source_text(self.panels[k])

    def _draw_context(self, k: int) -> str:
        return self._context_of(self.ci, self.panels, k)

    def _draw_missing(self, k: int) -> bool:
        return not self.panels[k].get("image")

    def _items_of(self, ci: int) -> list[dict]:
        return self.panels if ci == self.ci else comic.panels_for(self.project, ci)

    def _text_of(self, ci: int, items: list[dict], k: int) -> str:
        return comic.panel_source_text(items[k])

    def _context_of(self, ci: int, items: list[dict], k: int) -> str:
        return comic.panel_context(items, k) + film.prev_picture_hint(self.project, items, k)

    def _missing_of(self, items: list[dict], k: int) -> bool:
        return not items[k].get("image")

    def _store_of(self, ci: int, items: list[dict]) -> None:
        comic.save_panels(self.project, ci, items)
        self.ed.mark_changed()

    def _draw_key(self):
        return self.ci

    def _draw_save(self, k: int):
        self._save(k)

    def _busy(self, on: bool):
        self.busy = on
        if on:
            self.cancel.clear()
            self.bar.setValue(0)
        self.bar.setVisible(on)
        for w in (self.b_draw, self.b_draw_all, self.b_prompt, self.b_describe, self.b_test, self.b_ai, self.b_split, self.b_image,
                  self.b_photos,
                  self.b_add, self.b_del, self.b_up, self.b_down, self.b_film, self.b_whisper, self.b_book,
                  self.text):
            w.setEnabled(not on)  # seznam kapitol zůstává – při kreslení jde nahlížet do hotových kapitol
        self.b_place_fill.setEnabled(not on)
        self._show_place_box(self._draw_current())
        self._undo_buttons()
        if not on:
            self._move_buttons()
        self.b_start.setText(tr("⏹ Zastavit") if on else tr("💬 Uložit komiks"))

    def append(self, msg: str):
        bridge().later(lambda: self.log.appendPlainText(msg))

    # ------------------------------------------------------------ náhled, uložení, film
    def chapters(self) -> list[int]:
        a, b = sorted((self.ch_from.value(), self.ch_to.value()))
        return list(range(a - 1, b))

    def preview(self):
        k = self.panel_list.currentRow()
        if k < 0 or not self.panels:
            return
        pages = comic.layout(self.panels)
        n = next((i for i, rows in enumerate(pages) if any(k in r for r in rows)), 0)
        dlg = ComicPreview(self, self.ci, n)
        self._preview = dlg  # pro testy
        dlg.exec()
        if dlg.ci == self.ci and dlg.first_panel() is not None:  # po zavření vybrat panel z poslední stránky
            self.panel_list.setCurrentRow(dlg.first_panel())

    def start(self):
        if self.busy:
            self.cancel.set()
            self.log.appendPlainText(tr("Zastavuji…"))
            return
        if not self.project:
            return
        self.ed.store_current()
        fmt = self.fmt.currentData()
        self.win.cfg["comic_format"] = fmt
        self.win.save_cfg()
        proj, chapters = self.project, self.chapters()
        book = (proj.get("outline") or {}).get("title") or "Komiks"
        out = Path(self.ed.export_dir()) / f"{ab.safe_name(book)} – komiks"
        self._busy(True)
        self.b_open.setVisible(False)
        self.log.clear()

        def work():
            pages = comic.book_pages(proj, chapters, log=self.append, cancel=self.cancel,
                                     progress=lambda f: bridge().later(lambda: self.bar.setValue(int(f * 900))))
            self.append(tr("💾 Ukládám {} stránek…").format(len(pages)))
            return comic.save(pages, out, fmt, book, proj.get("author", ""))

        def done(path, err):
            self._busy(False)
            if qt_power.finished(self, not err, tr("Komiks"), self.log.appendPlainText):
                return
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            self.result = path
            self.log.appendPlainText(tr("✓ Hotovo: {}").format(path))
            self.b_open.setVisible(True)

        run_bg(work, done, owner=self)

    def open_result(self):
        if not self.result:
            return
        if hasattr(os, "startfile"):
            os.startfile(str(self.result))
        else:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.result)))

    def make_film_scenes(self):
        if not self.project:
            return
        done = 0
        for ci in self.chapters():
            scenes = film.scenes_from_comic(self.project, ci)
            if scenes:
                film.save_scenes(self.project, ci, scenes)
                done += 1
        if not done:
            QtWidgets.QMessageBox.information(self, tr("Komiks"), tr("Panely vybraných kapitol zatím nemají obrázky."))
            return
        self.ed.mark_changed()
        self.log.appendPlainText(tr("✓ Scény filmu podle komiksu: {} kapitol.").format(done))
        if self.to_film:
            self.to_film()

    # ------------------------------------------------------------ audiokniha → text
    def transcribe_audiobook(self):
        import media
        import transcribe as tsc

        folder = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Složka s audioknihou (MP3, M4B, WAV…)"),
                                                            self.win.cfg.get("last_dir", ""))
        if not folder:
            return
        items = [tr(v[0]) for v in tsc.MODELS.values()]
        choice, ok = QtWidgets.QInputDialog.getItem(
            self, tr("Přepis řeči"), tr("Přepis běží ve vašem počítači (zdarma, bez internetu). Program a model se "
                                        "stáhnou jednou. Přepis trvá zhruba třetinu až celou délku audioknihy."),
            items, 0, False)
        if not ok:
            return
        model = list(tsc.MODELS)[items.index(choice)]

        def go(ff):
            try:
                tracks = media.load_folder(folder, "audio", ff)
            except Exception as e:  # noqa: BLE001
                QtWidgets.QMessageBox.warning(self, tr("Přepis řeči"), str(e))
                return
            if not tracks:
                QtWidgets.QMessageBox.information(self, tr("Přepis řeči"), tr("Ve složce nejsou zvukové soubory."))
                return
            title = Path(folder).name
            path = Path(folder) / f"{ab.safe_name(title)}.kniha.json"
            self._busy(True)
            self.log.clear()

            def work():
                import book_writer as bw

                proj = tsc.audiobook_to_project(tracks, ff, title, model=model, log=self.append, cancel=self.cancel,
                                                progress=lambda f: bridge().later(lambda: self.bar.setValue(
                                                    int(f * 1000))))
                bw.save_project(path, proj)
                return path

            def done(p, err):
                self._busy(False)
                if err:
                    self.log.appendPlainText("✗ " + str(err))
                    return
                self.log.appendPlainText(tr("✓ Text audioknihy je uložený: {}").format(p))
                self.win.reader_page.open_independent(str(p), read=False)
                if self.win.editor is not None and Path(self.win.editor.path) == p:
                    self.win.nav.setCurrentRow(self.win.COMIC_ROW)  # zpátky ke komiksu

            run_bg(work, done, owner=self)

        self.with_ffmpeg(go)


class _PreviewEdit:
    """Ladění bublin v náhledu: přetáhnout bublinu / rámeček, natočit ocásek k postavě, vrátit automaticky."""
    HANDLE = 22  # px na obrazovce – kolečko na konci ocásku

    def _show_pix(self, overlay=None):
        pm = QtGui.QPixmap(self.pix)
        p = QtGui.QPainter(pm)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        for h in self.hits:  # kolečka na koncích ocásků – za ně se bublina natočí
            if h["tip"] is not None:
                c = QtCore.QPointF(h["tip"][0] * self.ratio, h["tip"][1] * self.ratio)
                p.setPen(QtGui.QPen(QtGui.QColor(30, 120, 220), 2))
                p.setBrush(QtGui.QColor(255, 255, 255, 170))
                p.drawEllipse(c, self.HANDLE / 3, self.HANDLE / 3)
        if overlay is not None:
            p.setPen(QtGui.QPen(QtGui.QColor(30, 120, 220), 3, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            if isinstance(overlay, QtCore.QRectF):
                p.drawRect(overlay)
            else:
                a, b = overlay
                p.drawLine(a, b)
                p.drawEllipse(b, self.HANDLE / 3, self.HANDLE / 3)
        p.end()
        self.image.setPixmap(pm)

    def _to_page(self, pos) -> QtCore.QPointF:
        """Bod v okně → bod na stránce (pixely stránky komiksu)."""
        pm = self.image.pixmap()
        ox = (self.image.width() - pm.width()) / 2
        oy = (self.image.height() - pm.height()) / 2
        return QtCore.QPointF((pos.x() - ox) / self.ratio, (pos.y() - oy) / self.ratio)

    def _hit(self, pt: QtCore.QPointF):
        for h in reversed(self.hits):  # bublina sama (výš leží poslední kreslená)
            x, y, w, hh = h["rect"]
            if x <= pt.x() <= x + w and y <= pt.y() <= y + hh:
                return h, "move"
        r = self.HANDLE / 2 / self.ratio
        best = None
        for h in self.hits:  # konec ocásku (nejbližší kolečko)
            if h["tip"] is not None:
                dist = max(abs(pt.x() - h["tip"][0]), abs(pt.y() - h["tip"][1]))
                if dist <= r and (best is None or dist < best[0]):
                    best = (dist, h)
        return (best[1], "tail") if best else (None, None)

    def eventFilter(self, obj, ev):
        if obj is not self.image or not getattr(self, "hits", None):
            return super().eventFilter(obj, ev)
        t = ev.type()
        if t == QtCore.QEvent.MouseButtonPress and ev.button() == Qt.RightButton:
            h, _what = self._hit(self._to_page(ev.position()))
            self._reset_menu(h, ev.globalPosition().toPoint())
            return True
        if t == QtCore.QEvent.MouseButtonPress and ev.button() == Qt.LeftButton:
            pt = self._to_page(ev.position())
            h, what = self._hit(pt)
            if h is not None:
                self.drag = {"hit": h, "what": what, "start": pt, "now": pt}
                return True
        if t == QtCore.QEvent.MouseMove:
            pt = self._to_page(ev.position())
            if self.drag is None:
                _h, what = self._hit(pt)
                self.image.setCursor(Qt.CrossCursor if what == "tail" else
                                     Qt.OpenHandCursor if what else Qt.ArrowCursor)
                return False
            self.drag["now"] = pt
            h, r = self.drag["hit"], self.ratio
            if self.drag["what"] == "move":
                x, y, w, hh = h["rect"]
                dx, dy = pt.x() - self.drag["start"].x(), pt.y() - self.drag["start"].y()
                self._show_pix(QtCore.QRectF((x + dx) * r, (y + dy) * r, w * r, hh * r))
            else:
                x, y, w, hh = h["rect"]
                self._show_pix((QtCore.QPointF((x + w / 2) * r, (y + hh / 2) * r), QtCore.QPointF(pt.x() * r, pt.y() * r)))
            return True
        if t == QtCore.QEvent.MouseButtonRelease and self.drag is not None:
            d, self.drag = self.drag, None
            d["now"] = self._to_page(ev.position())  # puštěno tady (i bez pohybu myši mezi tím)
            if d["now"] != d["start"]:
                self._apply_drag(d)
            return True
        return super().eventFilter(obj, ev)

    def _target_of(self, h) -> tuple[list[dict], dict, dict | None]:
        panels = self._panels(self.ci)
        p = panels[h["panel"]]
        b = (p.get("bubbles") or [])[h["k"]] if h["kind"] == "b" else None
        return panels, p, b

    def _apply_drag(self, d):
        h = d["hit"]
        x0, y0, x1, y1 = h["box"]
        W, H = max(1, x1 - x0), max(1, y1 - y0)
        panels, p, b = self._target_of(h)
        pt = d["now"]
        if d["what"] == "move":
            x, y, _w, _h = h["rect"]
            nx = x + pt.x() - d["start"].x()
            ny = y + pt.y() - d["start"].y()
            pos = [round((nx - x0) / W, 4), round((ny - y0) / H, 4)]
            if b is None:
                p["caption_pos"] = pos
            else:
                b["pos"] = pos
        elif b is not None:
            b["tail"] = [round(min(max((pt.x() - x0) / W, 0), 1), 4), round(min(max((pt.y() - y0) / H, 0), 1), 4)]
        self._store(panels, h["panel"])

    def _reset_menu(self, h, where):
        menu = QtWidgets.QMenu(self)
        if h is not None:
            menu.addAction(tr("↺ Tuto bublinu umístit automaticky"), lambda: self._reset(h["panel"], h))
        menu.addAction(tr("↺ Celý panel automaticky"), lambda: self._reset(h["panel"]) if h else None) \
            .setEnabled(h is not None)
        menu.addAction(tr("↺ Celou stránku automaticky"), lambda: self._reset_page())
        self._menu = menu  # pro testy
        menu.exec(where)

    def _clear(self, p: dict, h=None):
        if h is None or h["kind"] == "c":
            p.pop("caption_pos", None)
        for i, b in enumerate(p.get("bubbles") or []):
            if h is None or (h["kind"] == "b" and h["k"] == i):
                b.pop("pos", None)
                b.pop("tail", None)

    def _reset(self, k: int, h=None):
        panels = self._panels(self.ci)
        self._clear(panels[k], h)
        self._store(panels, k)

    def _reset_page(self):
        panels = self._panels(self.ci)
        for k in sorted({h["panel"] for h in self.hits}):
            self._clear(panels[k])
        if self.hits:
            self._store(panels, self.hits[0]["panel"])

    def _store(self, panels: list[dict], k: int):
        page = self.page
        if self.ci == page.ci:
            page._save(k)  # otevřená kapitola – i náhledy v seznamu panelů
        else:
            comic.save_panels(page.project, self.ci, panels)
            page.ed.mark_changed()
            self._cache = (self.ci, panels)
        self.show_page()


class ComicPreview(_PreviewEdit, QtWidgets.QDialog):
    """Náhled stránek komiksu: ◀ ▶ (i šipky na klávesnici) listují stránkami, na konci kapitoly přejde na další."""

    def __init__(self, page: ComicPage, ci: int, n: int):
        super().__init__(page)
        self.page, self.ci, self.n = page, ci, n
        self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                            | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
        lay = QtWidgets.QVBoxLayout(self)
        book = QtWidgets.QHBoxLayout()  # šipky po stranách stránky uprostřed výšky – jako při listování knihou
        self.b_prev = self._arrow("‹", tr("Předchozí stránka (←)"), -1)
        self.b_next = self._arrow("›", tr("Další stránka (→, mezerník)"), 1)
        self.image = QtWidgets.QLabel()
        self.image.setAlignment(Qt.AlignCenter)
        self.image.setMouseTracking(True)
        self.image.installEventFilter(self)  # bubliny jde přetáhnout myší a ocásek natočit k postavě
        self.image.setToolTip(tr("Bublinu nebo rámeček přetáhněte myší kam patří. Za konec ocásku (kolečko) bublinu "
                                 "natočíte k postavě, která mluví. Pravé tlačítko = vrátit automatické umístění."))
        self.hits, self.drag = [], None
        book.addWidget(self.b_prev, 0, Qt.AlignVCenter)
        book.addWidget(self.image, 1)
        book.addWidget(self.b_next, 0, Qt.AlignVCenter)
        lay.addLayout(book, 1)
        row = QtWidgets.QHBoxLayout()
        self.where = QtWidgets.QLabel()
        self.where.setAlignment(Qt.AlignCenter)
        tip = label(tr("✋ Bublinu přetáhněte myší · ⚪ za kolečko na konci ocásku ji natočte k postavě · "
                       "pravé tlačítko = automaticky"), "Hint")
        lay.addWidget(tip)
        b_close = QtWidgets.QPushButton(tr("Zavřít"))
        b_close.clicked.connect(self.accept)
        row.addWidget(self.where, 1)
        row.addWidget(b_close)
        lay.addLayout(row)
        for keys, d in (((Qt.Key_Left, Qt.Key_PageUp), -1), ((Qt.Key_Right, Qt.Key_PageDown, Qt.Key_Space), 1)):
            for key in keys:
                sc = QtGui.QShortcut(QtGui.QKeySequence(key), self)
                sc.activated.connect(lambda d=d: self.go(d))
        self.h = max(400, int(QtGui.QGuiApplication.primaryScreen().availableGeometry().height() * 0.8))
        self.show_page()

    def _arrow(self, text: str, tip: str, d: int) -> QtWidgets.QPushButton:
        b = QtWidgets.QPushButton(text)
        b.setToolTip(tip)
        b.setFixedSize(56, 120)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)  # šipky na klávesnici listují dál
        b.setStyleSheet("QPushButton{font-size:40px;font-weight:bold;border-radius:12px;"
                        "background:rgba(128,128,128,40);border:none}"
                        "QPushButton:hover{background:rgba(128,128,128,90)}"
                        "QPushButton:disabled{color:rgba(128,128,128,60);background:transparent}")
        b.clicked.connect(lambda: self.go(d))
        return b

    def _panels(self, ci: int) -> list[dict]:
        if ci == self.page.ci:
            return self.page.panels
        cache = getattr(self, "_cache", None)
        if cache and cache[0] == ci:
            return cache[1]
        self._cache = (ci, comic.panels_for(self.page.project, ci))
        return self._cache[1]

    def _pages(self, ci: int):
        return comic.layout(self._panels(ci))

    def first_panel(self) -> int | None:
        pages = self._pages(self.ci)
        return pages[self.n][0][0] if 0 <= self.n < len(pages) else None

    def _target(self, d: int):
        """Sousední stránka (kapitola, stránka) – přes hranici kapitoly; None = dál nic není."""
        ci, n = self.ci, self.n + d
        chapters = len(self.page.project.get("chapters") or [])
        while True:
            pages = self._pages(ci)
            if 0 <= n < len(pages):
                return ci, n
            ci += d
            if not 0 <= ci < chapters:
                return None
            n = 0 if d > 0 else len(self._pages(ci)) - 1

    def go(self, d: int):
        t = self._target(d)
        if t:
            self.ci, self.n = t
            self.show_page()

    def show_page(self):
        panels, pages = self._panels(self.ci), self._pages(self.ci)
        if not pages:
            self.image.setText(tr("Kapitola nemá žádné panely."))
        else:
            first = sum(len(r) for rows in pages[:self.n] for r in rows)
            count = sum(len(r) for r in pages[self.n])
            hits = []
            im = comic.render_pages(self.page.project, panels[first:first + count], start_number=self.n + 1,
                                    hits=hits)[0]
            self.hits = [dict(h, panel=h["panel"] + first) for h in hits]
            self.pix = _pixmap(im).scaledToHeight(self.h, Qt.SmoothTransformation)
            self.ratio = self.pix.height() / im.height
            self._show_pix()
        title = ab.chapter_texts(self.page.project)[self.ci][0]
        self.where.setText(tr("Kapitola {} – {} · stránka {} z {}").format(self.ci + 1, title, self.n + 1,
                                                                          max(1, len(pages))))
        self.setWindowTitle(tr("Náhled komiksu – stránka {}").format(self.n + 1))
        self.b_prev.setEnabled(self._target(-1) is not None)
        self.b_next.setEnabled(self._target(1) is not None)
