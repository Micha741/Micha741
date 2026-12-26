"""📦 Vydat na Amazon KDP…: tiskové PDF vnitřku, obálka s hřbetem, popis a klíčová slova pro Amazon,
rozbor recenzí podobných knih. Okno se otevírá z Napsat knihu (karta Výstupní formáty)."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

import book_images
import book_writer as bw
import ebook
import kdp
from qt_common import emoji_icon, label, run_bg


def _row(*widgets) -> QtWidgets.QWidget:
    w = QtWidgets.QWidget()
    h = QtWidgets.QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        if x == "stretch":
            h.addStretch(1)
        else:
            h.addWidget(x)
    return w


class KdpDialog(QtWidgets.QDialog):
    """page = stránka Napsat knihu (project, path, writer(), desc, bdir)."""

    def __init__(self, page, parent=None):
        super().__init__(parent or page)
        self.page = page
        self.project = page.project
        self.setWindowTitle("Vydat na Amazon KDP")
        self.setWindowIcon(emoji_icon("📦"))
        self.resize(760, 600)
        kd = self.kd = dict(self.project.get("kdp") or {})
        self.pages = int(kd.get("pages") or 0)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(label("Amazon KDP vytiskne knihu až po objednávce a pošle ji čtenáři. Nahrává se vnitřek "
                            "(PDF), obálka (PDF) a vyplní se stránka knihy – vše připravíte tady. Účet založíte "
                            "zdarma na kdp.amazon.com.", "Hint"))
        tabs = self.tabs = QtWidgets.QTabWidget()
        lay.addWidget(tabs, 1)
        tabs.addTab(self._print_tab(), emoji_icon("📕"), "1. Tiskové PDF")
        tabs.addTab(self._cover_tab(), emoji_icon("🖼"), "2. Obálka s hřbetem")
        tabs.addTab(self._listing_tab(), emoji_icon("📝"), "3. Popis pro Amazon")
        tabs.addTab(self._reviews_tab(), emoji_icon("🔍"), "4. Rozbor recenzí")
        close = QtWidgets.QPushButton("Zavřít")
        close.clicked.connect(self.reject)
        lay.addWidget(_row("stretch", close))
        self._update_cover_size()

    # ------------------------------------------------------------ společné
    def out_dir(self) -> Path:
        d = Path(self.page.bdir.text().strip() or Path.home())
        return d if d.is_dir() else Path.home()

    def base_name(self) -> str:
        return bw.safe_name(self.project["outline"].get("title") or "kniha")

    def save_kdp(self) -> None:
        self.project["kdp"] = self.kd
        if self.page.path:
            bw.save_project(self.page.path, self.project)

    def ask_save(self, title: str, name: str) -> str:
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, title, str(self.out_dir() / name), "PDF (*.pdf)")
        if f and not f.lower().endswith(".pdf"):
            f += ".pdf"
        return f

    def _combo(self, items: dict, current: str) -> QtWidgets.QComboBox:
        c = QtWidgets.QComboBox()
        for k, v in items.items():
            c.addItem(v[-1], k)
        i = c.findData(current)
        c.setCurrentIndex(max(0, i))
        return c

    # ------------------------------------------------------------ 1. tiskové PDF
    def _print_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(w)
        self.trim = self._combo(kdp.TRIMS, self.kd.get("trim", "6x9"))
        self.paper = self._combo(kdp.PAPERS, self.kd.get("paper", "cream"))
        self.font = QtWidgets.QFontComboBox()
        self.font.setCurrentFont(QtGui.QFont(self.kd.get("font", "Georgia")))
        self.font_pt = QtWidgets.QDoubleSpinBox()
        self.font_pt.setRange(8, 16)
        self.font_pt.setSingleStep(0.5)
        self.font_pt.setSuffix(" b.")
        self.font_pt.setValue(float(self.kd.get("font_pt", 11)))
        self.b_print = QtWidgets.QPushButton(emoji_icon("📕"), "Uložit tiskové PDF…")
        self.b_print.clicked.connect(self.save_interior)
        self.print_info = label("", "Hint")
        f.addRow(label("Vnitřek knihy pro tisk: zvolený formát, širší okraj u hřbetu (podle počtu stran), čísla "
                       "stran, titulní strana a tiráž. Obálka se do vnitřku nedává – nahrává se zvlášť.", "Hint"))
        f.addRow("Formát knihy:", self.trim)
        f.addRow("Papír:", self.paper)
        f.addRow("Písmo:", self.font)
        f.addRow("Velikost písma:", self.font_pt)
        f.addRow(_row(self.b_print, "stretch"))
        f.addRow(self.print_info)
        for sig in (self.trim.currentIndexChanged, self.paper.currentIndexChanged):
            sig.connect(self._update_cover_size)
        if self.pages:
            self.print_info.setText(f"Naposledy uloženo: {self.pages} stran.")
        return w

    def book(self) -> ebook.RichBook:
        b = ebook.from_project(self.project)
        b.cover = None  # obálka se nahrává zvlášť
        return b

    def save_interior(self) -> str | None:
        if not self.project.get("chapters"):
            QtWidgets.QMessageBox.warning(self, "Tiskové PDF", "Kniha zatím nemá napsané kapitoly.")
            return None
        f = self.ask_save("Uložit tiskové PDF vnitřku", self.base_name() + " - tisk.pdf")
        if not f:
            return None
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            res = kdp.write_interior_pdf(self.book(), f, self.trim.currentData(), self.font.currentFont().family(),
                                         self.font_pt.value())
        except Exception as e:  # noqa: BLE001
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.critical(self, "Tiskové PDF", str(e))
            return None
        QtWidgets.QApplication.restoreOverrideCursor()
        self.pages = res["pages"]
        self.kd.update(pages=self.pages, trim=self.trim.currentData(), paper=self.paper.currentData(),
                       font=self.font.currentFont().family(), font_pt=self.font_pt.value())
        self.save_kdp()
        lines = [f"✓ Uloženo: {Path(f).name} – {self.pages} stran, okraj u hřbetu {kdp.inches_cm(res['inside'])}.",
                 "Na KDP zvolte stejný formát a papír, „bez spadávky“ (No Bleed) a nahrajte toto PDF.",
                 *("⚠ " + x for x in res["warnings"])]
        self.print_info.setText("\n".join(lines))
        self._update_cover_size()
        return f

    # ------------------------------------------------------------ 2. obálka
    def _cover_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(w)
        self.cover_size = label("", "Hint")
        self.front_info = label("")
        self.front = book_images.get_image(self.project, self.project.get("cover") or "") \
            if self.project.get("cover") else None
        b_front = QtWidgets.QPushButton("Vybrat obrázek…")
        b_front.clicked.connect(self.pick_front)
        self.bg = QtGui.QColor(self.kd.get("bg", "#1f2a44"))
        self.b_bg = QtWidgets.QPushButton("Barva zadní strany a hřbetu…")
        self.b_bg.clicked.connect(self.pick_bg)
        self.back = QtWidgets.QPlainTextEdit(self.kd.get("back_text") or kdp.plain_back_text(self.project))
        self.back.setPlaceholderText("Text na zadní stranu – anotace knihy (vyplní se z popisu pro Amazon)")
        self.back.setMaximumHeight(150)
        self.b_cover = QtWidgets.QPushButton(emoji_icon("🖼"), "Uložit obálku PDF…")
        self.b_cover.clicked.connect(self.save_cover)
        self.cover_info = label("", "Hint")
        f.addRow(label("Zadní strana + hřbet + přední strana v jednom PDF, i se spadávkou 0,32 cm. Šířka hřbetu "
                       "se spočítá z počtu stran tiskového PDF. Vpravo dole na zadní straně zůstane místo pro "
                       "čárový kód (KDP ho tam dá samo).", "Hint"))
        f.addRow(self.cover_size)
        f.addRow("Přední strana:", _row(self.front_info, b_front, "stretch"))
        f.addRow("Barva:", _row(self.b_bg, "stretch"))
        f.addRow("Zadní strana:", self.back)
        f.addRow(_row(self.b_cover, "stretch"))
        f.addRow(self.cover_info)
        self._front_label()
        self._bg_button()
        return w

    def _front_label(self):
        if self.front:
            wpx, hpx = book_images.size_px(self.front)
            self.front_info.setText(f"obálka knihy ({wpx} × {hpx} bodů)")
        else:
            self.front_info.setText("bez obrázku – jen název a autor")

    def _bg_button(self):
        self.b_bg.setStyleSheet(f"QPushButton{{border-left: 18px solid {self.bg.name()}}}")

    def pick_front(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Obrázek přední strany", str(self.out_dir()),
                                                     "Obrázky (*.png *.jpg *.jpeg *.webp)")
        if f:
            self.front = Path(f).read_bytes()
            self._front_label()

    def pick_bg(self):
        c = QtWidgets.QColorDialog.getColor(self.bg, self, "Barva zadní strany a hřbetu")
        if c.isValid():
            self.bg = c
            self._bg_button()

    def _update_cover_size(self, *_):
        if not hasattr(self, "cover_size"):
            return
        trim, paper = self.trim.currentData(), self.paper.currentData()
        if not self.pages:
            self.cover_size.setText("⚠ Nejdřív uložte tiskové PDF (karta 1) – podle počtu stran se spočítá hřbet.")
            return
        tw, th, spine = kdp.cover_size(trim, self.pages, paper)
        text = (f"{self.pages} stran → hřbet {kdp.inches_cm(spine)}; celá obálka "
                f"{kdp.inches_cm(tw)} × {kdp.inches_cm(th)}.")
        if self.pages < kdp.SPINE_TEXT_MIN_PAGES:
            text += f" Hřbet bude bez textu (KDP ho dovolí od {kdp.SPINE_TEXT_MIN_PAGES} stran)."
        self.cover_size.setText(text)

    def save_cover(self) -> str | None:
        if not self.pages:
            QtWidgets.QMessageBox.information(self, "Obálka", "Nejdřív uložte tiskové PDF (karta 1) – podle "
                                                              "počtu stran se spočítá šířka hřbetu.")
            self.tabs.setCurrentIndex(0)
            return None
        f = self.ask_save("Uložit obálku pro tisk", self.base_name() + " - obálka.pdf")
        if not f:
            return None
        o = self.project["outline"]
        try:
            res = kdp.write_cover_pdf(f, self.trim.currentData(), self.pages, self.paper.currentData(), self.front,
                                      o.get("title", ""), self.project.get("author", ""),
                                      self.back.toPlainText(), self.bg.name())
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.critical(self, "Obálka", str(e))
            return None
        self.kd.update(bg=self.bg.name(), back_text=self.back.toPlainText())
        self.save_kdp()
        self.cover_info.setText("\n".join([
            f"✓ Uloženo: {Path(f).name} – {kdp.inches_cm(res['width'])} × {kdp.inches_cm(res['height'])}, "
            f"hřbet {kdp.inches_cm(res['spine'])}.",
            "Na KDP u obálky zvolte „Upload a cover you already have“ a nahrajte toto PDF.",
            *("⚠ " + x for x in res["warnings"])]))
        return f

    # ------------------------------------------------------------ 3. popis pro Amazon
    def _listing_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        f = QtWidgets.QFormLayout(w)
        self.b_listing = QtWidgets.QPushButton(emoji_icon("✨"), "Navrhnout pomocí AI")
        self.b_listing.setToolTip("Podtitul, popis, 7 klíčových slov a 3 kategorie z osnovy knihy "
                                  "(posílá se název, shrnutí a obsah kapitol – ne celý text)")
        self.b_listing.clicked.connect(self.make_listing)
        self.listing_status = label("", "Hint")
        self.subtitle = QtWidgets.QLineEdit(self.kd.get("subtitle", ""))
        self.desc = QtWidgets.QPlainTextEdit(self.kd.get("description", ""))
        self.desc.setPlaceholderText("Popis knihy (smí obsahovat <b>, <i>, <br>, <p>, <ul>, <li>)")
        self.desc_count = label("", "Hint")
        self.kws = []
        kw_w = QtWidgets.QWidget()
        kg = QtWidgets.QGridLayout(kw_w)
        kg.setContentsMargins(0, 0, 0, 0)
        saved = list(self.kd.get("keywords") or [])
        for i in range(kdp.KEYWORDS):
            e = QtWidgets.QLineEdit(saved[i] if i < len(saved) else "")
            e.setMaxLength(kdp.KEYWORD_MAX)
            e.setPlaceholderText(f"{i + 1}. klíčové slovo")
            self.kws.append(e)
            kg.addWidget(e, i // 2, i % 2)
        self.cats = QtWidgets.QPlainTextEdit("\n".join(self.kd.get("categories") or []))
        self.cats.setMaximumHeight(70)
        self.cats.setPlaceholderText("Návrhy kategorií – na KDP je vyberete v nabídce")
        self.listing_warn = label("", "Hint")
        b_save = QtWidgets.QPushButton(emoji_icon("💾"), "Uložit ke knize")
        b_save.clicked.connect(self.save_listing)
        b_copy = QtWidgets.QPushButton(emoji_icon("📋"), "Kopírovat popis")
        b_copy.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(self.desc.toPlainText()))
        b_kw = QtWidgets.QPushButton(emoji_icon("📋"), "Kopírovat klíčová slova")
        b_kw.clicked.connect(lambda: QtWidgets.QApplication.clipboard().setText(
            "\n".join(e.text() for e in self.kws if e.text().strip())))
        f.addRow(_row(self.b_listing, self.listing_status, "stretch"))
        f.addRow("Podtitul:", self.subtitle)
        f.addRow("Popis:", self.desc)
        f.addRow("", self.desc_count)
        f.addRow("Klíčová slova:", kw_w)
        f.addRow("Kategorie:", self.cats)
        f.addRow(self.listing_warn)
        f.addRow(_row(b_save, b_copy, b_kw, "stretch"))
        self.desc.textChanged.connect(self._check_listing)
        for e in self.kws:
            e.textChanged.connect(self._check_listing)
        self._check_listing()
        return w

    def listing(self) -> dict:
        return {"subtitle": self.subtitle.text().strip(), "description": self.desc.toPlainText().strip(),
                "keywords": [e.text().strip() for e in self.kws if e.text().strip()],
                "categories": [c.strip() for c in self.cats.toPlainText().splitlines() if c.strip()]}

    def _check_listing(self, *_):
        n = len(self.desc.toPlainText())
        self.desc_count.setText(f"{n} / {kdp.DESC_MAX} znaků")
        warn = kdp.listing_warnings(self.listing(), self.project["outline"].get("title", ""))
        self.listing_warn.setText("\n".join("⚠ " + x for x in warn))

    def make_listing(self):
        try:
            writer = self.page.writer()
        except Exception as e:  # noqa: BLE001 – chybí klíč apod.
            QtWidgets.QMessageBox.warning(self, "Popis pro Amazon", str(e))
            return
        self.b_listing.setEnabled(False)
        self.listing_status.setText("Píšu popis…")
        lang = self.project.get("language") or "čeština"

        def done(res, err):
            self.b_listing.setEnabled(True)
            if err:
                self.listing_status.setText("✗ " + str(err))
                return
            self.listing_status.setText("✓ Hotovo – upravte podle sebe a uložte.")
            self.subtitle.setText(res["subtitle"])
            self.desc.setPlainText(res["description"])
            for i, e in enumerate(self.kws):
                e.setText(res["keywords"][i] if i < len(res["keywords"]) else "")
            self.cats.setPlainText("\n".join(res["categories"]))
            self.save_listing(quiet=True)

        run_bg(lambda: kdp.make_listing(writer.backend, self.project, lang), done, owner=self)

    def save_listing(self, quiet=False):
        auto = kdp.plain_back_text({**self.project, "kdp": self.kd})  # zadní strana, jak by vyšla z dosavadního
        self.kd.update(self.listing())
        if self.back.toPlainText().strip() in ("", auto):  # vlastní úpravy zadní strany se nepřepíšou
            self.back.setPlainText(kdp.plain_back_text({**self.project, "kdp": self.kd}))
        self.save_kdp()
        if not quiet:
            self.listing_status.setText("✓ Uloženo ke knize.")

    # ------------------------------------------------------------ 4. rozbor recenzí
    def _reviews_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.addWidget(label("Otevřete na Amazonu 2–3 podobné knihy (stejný žánr), zkopírujte jejich recenze – hlavně "
                          "ty se 2–4 hvězdičkami, tam čtenáři píšou, co jim chybělo – a vložte je sem. AI shrne, co "
                          "chválí, co jim chybělo a co přidat do vaší knihy. Program sám z Amazonu nic nestahuje.",
                          "Hint"))
        self.reviews = QtWidgets.QPlainTextEdit(self.kd.get("reviews", ""))
        self.reviews.setPlaceholderText("Sem vložte text recenzí…")
        v.addWidget(self.reviews, 1)
        self.b_reviews = QtWidgets.QPushButton(emoji_icon("🔍"), "Rozebrat recenze")
        self.b_reviews.clicked.connect(self.analyze)
        self.reviews_status = label("", "Hint")
        v.addWidget(_row(self.b_reviews, self.reviews_status, "stretch"))
        self.review_out = QtWidgets.QPlainTextEdit(self.kd.get("review_result", ""))
        self.review_out.setReadOnly(True)
        self.review_out.setPlaceholderText("Tady bude výsledek rozboru.")
        v.addWidget(self.review_out, 1)
        self.b_to_desc = QtWidgets.QPushButton(emoji_icon("➕"), "Přidat návrhy do popisu knihy")
        self.b_to_desc.setToolTip("Návrhy se připíšou na konec Popisu knihy – použijí se při návrhu osnovy")
        self.b_to_desc.clicked.connect(self.suggestions_to_desc)
        self.b_to_desc.setEnabled(bool(self.kd.get("suggestions")))
        v.addWidget(_row(self.b_to_desc, "stretch"))
        return w

    def analyze(self):
        text = self.reviews.toPlainText()
        try:
            writer = self.page.writer()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, "Rozbor recenzí", str(e))
            return
        self.b_reviews.setEnabled(False)
        self.reviews_status.setText("Čtu recenze…")
        lang = self.project.get("language") or "čeština"

        def done(res, err):
            self.b_reviews.setEnabled(True)
            if err:
                self.reviews_status.setText("✗ " + str(err))
                return
            self.reviews_status.setText("✓ Hotovo")
            out = kdp.reviews_text(res)
            self.review_out.setPlainText(out)
            self.kd.update(reviews=text, review_result=out, suggestions=res["suggestions"] + res["missing"])
            self.b_to_desc.setEnabled(bool(self.kd["suggestions"]))
            self.save_kdp()

        run_bg(lambda: kdp.analyze_reviews(writer.backend, text, self.project, lang), done, owner=self)

    def suggestions_to_desc(self):
        items = self.kd.get("suggestions") or []
        if not items:
            return
        ed = self.page.desc
        add = "Čtenáři podobných knih chtějí:\n" + "\n".join(f"- {x}" for x in items)
        ed.setPlainText((ed.toPlainText().rstrip() + "\n\n" + add).strip())
        self.reviews_status.setText("✓ Přidáno do Popisu knihy – projeví se při návrhu osnovy nebo pokračování.")
