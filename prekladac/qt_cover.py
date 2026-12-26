"""🎨 Navrhnout obálku AI: AI nakreslí obrázek obálky podle knihy a program na něj napíše název a autora.
Stejné okno používá okno knihy (Obálka), komiks, obrázkový film a hotová audiokniha (📝 Popis)."""
from __future__ import annotations

import io
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import book_images
import image_ai as iai
from i18n import tr
from qt_common import bridge, label, run_bg


def confirm_downloads(parent, cfg: dict, engine: str) -> bool:
    """Před prvním kreslením: Gemini potřebuje klíč, Stable Diffusion se poprvé stáhne."""
    if engine == "gemini":
        if not ((cfg.get("engines") or {}).get("gemini") or {}).get("api_key"):
            QtWidgets.QMessageBox.information(parent, tr("Obálka AI"), tr(
                "Pro kreslení přes Gemini zadejte klíč Gemini v Nastavení → Služby a klíče → Google Gemini, "
                "nebo zvolte Stable Diffusion (zdarma v počítači)."))
            return False
        return True
    need = []
    if not iai.sd_exe(engine):
        need.append(tr("program Stable Diffusion (asi 20–30 MB)"))
    if not iai.model_ready(cfg):
        need.append(tr("model pro kreslení (několik GB, jednou)"))
    if not need:
        return True
    return QtWidgets.QMessageBox.question(parent, tr("Obálka AI"), tr(
        "Poprvé se stáhne: {}. Pak se kreslí zdarma a bez internetu ve vašem počítači. Pokračovat?").format(
        ", ".join(need))) == QtWidgets.QMessageBox.Yes


COPILOT_URL = "https://copilot.microsoft.com/"
COPILOT = "copilot"  # kreslí Microsoft Copilot v prohlížeči, obrázek se přinese ze schránky nebo ze souboru


def copilot_prompt(prompt: str) -> str:
    return (prompt.strip() + "\n\nNakresli prosím tento obrázek jako obálku knihy na výšku (poměr 2:3), "
            "bez jakéhokoli textu a písmen.")


class CoverAIDialog(QtWidgets.QDialog):
    """Výsledek po ✔ Použít je v self.result (JPEG 2:3)."""

    def __init__(self, project: dict | None, cfg: dict, parent=None, title: str = "", author: str = ""):
        super().__init__(parent)
        self.project, self.cfg = project or {}, cfg
        self.cancel = threading.Event()
        self.busy = False
        self.raw: bytes | None = None      # nakreslený obrázek bez názvu
        self.result: bytes | None = None   # hotová obálka
        self.setWindowTitle(tr("🎨 Navrhnout obálku AI"))
        self.setWindowFlags(self.windowFlags() | QtCore.Qt.WindowMinMaxButtonsHint | QtCore.Qt.WindowCloseButtonHint)
        scr = QtGui.QGuiApplication.primaryScreen()
        av = scr.availableGeometry() if scr else QtCore.QRect(0, 0, 1280, 800)
        self.resize(min(900, av.width() - 40), min(640, av.height() - 60))
        o = self.project.get("outline") or {}

        lay = QtWidgets.QHBoxLayout(self)
        left = QtWidgets.QVBoxLayout()
        lay.addLayout(left, 3)
        left.addWidget(label(tr("AI nakreslí obrázek podle knihy. Název a autora na něj napíše program sám – AI "
                                "písmena (hlavně s háčky a čárkami) kreslí špatně. Popis můžete upravit."), "Hint"))
        form = QtWidgets.QFormLayout()
        self.engine = QtWidgets.QComboBox()
        for key, (text, tip) in iai.ENGINES.items():
            self.engine.addItem(tr(text), key)
            self.engine.setItemData(self.engine.count() - 1, tr(tip), QtCore.Qt.ToolTipRole)
        self.engine.addItem(tr("Microsoft Copilot – v prohlížeči (zdarma s účtem Microsoft)"), COPILOT)
        self.engine.setItemData(self.engine.count() - 1, tr(
            "Program zkopíruje popis obálky a otevře Copilot. Tam popis vložte (Ctrl+V), obrázek zkopírujte nebo "
            "stáhněte a vraťte se sem: 📋 Vložit ze schránky nebo 📂 Ze souboru…"), QtCore.Qt.ToolTipRole)
        sel = cfg.get("cover_engine") or cfg.get("draw_engine", "sd-gpu")
        self.engine.setCurrentIndex(max(0, self.engine.findData(sel)))
        self.engine.currentIndexChanged.connect(self._engine_changed)
        form.addRow(tr("Kreslí:"), self.engine)
        self.style = QtWidgets.QComboBox()
        self.style.setEditable(True)
        for s in iai.COVER_STYLES:
            self.style.addItem(tr(s))
        self.style.currentTextChanged.connect(self._style_changed)
        form.addRow(tr("Styl:"), self.style)
        self.title = QtWidgets.QLineEdit(title or o.get("title") or self.project.get("title") or "")
        self.author = QtWidgets.QLineEdit(author or self.project.get("author") or "")
        for e in (self.title, self.author):
            e.textChanged.connect(self._compose)
        form.addRow(tr("Název:"), self.title)
        form.addRow(tr("Autor:"), self.author)
        self.with_text = QtWidgets.QCheckBox(tr("Napsat název a autora na obálku"))
        self.with_text.setChecked(True)
        self.with_text.toggled.connect(self._compose)
        form.addRow("", self.with_text)
        left.addLayout(form)
        left.addWidget(QtWidgets.QLabel(tr("Popis obrázku:")))
        self.prompt = QtWidgets.QPlainTextEdit(iai.cover_prompt(self.project, self.style.currentText()))
        left.addWidget(self.prompt, 2)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        left.addWidget(self.log, 1)
        row = QtWidgets.QHBoxLayout()
        self.b_draw = QtWidgets.QPushButton(tr("🎨 Nakreslit"))
        self.b_draw.setDefault(True)
        self.b_draw.clicked.connect(self.draw)
        self.b_stop = QtWidgets.QPushButton(tr("■ Zastavit"))
        self.b_stop.setVisible(False)
        self.b_stop.clicked.connect(self.cancel.set)
        self.b_use = QtWidgets.QPushButton(tr("✔ Použít obálku"))
        self.b_use.setEnabled(False)
        self.b_use.clicked.connect(self.accept)
        b_cancel = QtWidgets.QPushButton(tr("Zrušit"))
        b_cancel.clicked.connect(self.reject)
        self.b_paste = QtWidgets.QPushButton(tr("📋 Vložit ze schránky"))
        self.b_paste.setToolTip(tr("Obrázek zkopírovaný v Copilotu nebo jinde (pravé tlačítko → Kopírovat obrázek)."))
        self.b_paste.clicked.connect(self.paste_image)
        self.b_file = QtWidgets.QPushButton(tr("📂 Ze souboru…"))
        self.b_file.setToolTip(tr("Stažený obrázek (třeba ze složky Stažené soubory)."))
        self.b_file.clicked.connect(self.load_image)
        for b in (self.b_draw, self.b_stop, self.b_paste, self.b_file):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.b_use)
        row.addWidget(b_cancel)
        left.addLayout(row)

        self.preview = QtWidgets.QLabel(tr("Tady bude\nnávrh obálky"))
        self.preview.setAlignment(QtCore.Qt.AlignCenter)
        self.preview.setMinimumSize(240, 360)
        self.preview.setObjectName("CoverThumb")
        lay.addWidget(self.preview, 2)
        self._engine_changed()

    def _engine_changed(self, *_):
        cop = self.engine.currentData() == COPILOT
        if not self.raw:
            self.b_draw.setText(tr("🌐 Otevřít Copilot") if cop else tr("🎨 Nakreslit"))
        self.b_draw.setToolTip(tr("Zkopíruje popis do schránky a otevře Copilot v prohlížeči.") if cop else "")

    def open_copilot(self):
        QtWidgets.QApplication.clipboard().setText(copilot_prompt(self.prompt.toPlainText()))
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(COPILOT_URL))
        self.cfg["cover_engine"] = COPILOT
        self.log.appendPlainText(tr(
            "🌐 Popis obálky je ve schránce a Copilot se otevírá v prohlížeči. Přihlaste se účtem Microsoft, "
            "vložte popis (Ctrl+V) a odešlete. Hotový obrázek zkopírujte (pravé tlačítko → Kopírovat obrázek) "
            "a klikněte na 📋 Vložit ze schránky – nebo ho stáhněte a použijte 📂 Ze souboru…"))

    def set_image(self, data: bytes, source: str) -> bool:
        try:
            from PIL import Image

            with Image.open(io.BytesIO(data)) as im:
                im.verify()
        except Exception:  # noqa: BLE001
            self.log.appendPlainText(tr("✗ {} není obrázek, který umím načíst.").format(source))
            return False
        self.raw = data
        self._compose()
        self.log.appendPlainText(tr("✓ Obrázek načten ({}) – oříznu ho na obálku na výšku a napíšu název. "
                                    "Můžete ho použít.").format(source))
        return True

    def paste_image(self):
        img = QtWidgets.QApplication.clipboard().image()
        if img.isNull():
            self.log.appendPlainText(tr("✗ Ve schránce není obrázek. V Copilotu klikněte na obrázek pravým "
                                        "tlačítkem → Kopírovat obrázek a zkuste to znovu."))
            return
        buf = QtCore.QBuffer()
        buf.open(QtCore.QIODevice.WriteOnly)
        img.save(buf, "PNG")
        self.set_image(bytes(buf.data()), tr("ze schránky"))

    def load_image(self):
        start = str(Path.home() / "Downloads")
        fn, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Obrázek obálky"), start,
                                                      tr("Obrázky (*.png *.jpg *.jpeg *.webp *.bmp)"))
        if fn:
            try:
                data = Path(fn).read_bytes()
            except OSError as e:
                self.log.appendPlainText("✗ " + str(e))
                return
            self.set_image(data, Path(fn).name)

    def _style_changed(self, style: str):
        """Popis, který uživatel neupravil, se přepíše podle stylu."""
        old = self.prompt.toPlainText()
        if any(old == iai.cover_prompt(self.project, s) for s in (*iai.COVER_STYLES, self._last_style)):
            self.prompt.setPlainText(iai.cover_prompt(self.project, style))
        self._last_style = style

    _last_style = ""

    def append(self, text: str):
        bridge().later(lambda: self.log.appendPlainText(text))

    def draw(self):
        if self.busy:
            return
        engine, prompt = self.engine.currentData(), self.prompt.toPlainText().strip()
        if engine == COPILOT:
            if prompt:
                self.open_copilot()
            return
        if not prompt or not confirm_downloads(self, self.cfg, engine):
            return
        self.cfg["draw_engine"] = self.cfg["cover_engine"] = engine
        self.busy = True
        self.cancel.clear()
        self.b_draw.setEnabled(False)
        self.b_stop.setVisible(True)
        self.log.appendPlainText(tr("🎨 Kreslím obálku ({})…").format(self.engine.currentText()))

        def done(data, err):
            self.busy = False
            self.b_draw.setEnabled(True)
            self.b_draw.setText(tr("🔄 Nakreslit jinou"))
            self.b_stop.setVisible(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                if getattr(err, "daily", False):
                    self.offer_fallback()
                return
            self.raw = data
            self._compose()
            self.log.appendPlainText(tr("✓ Hotovo – můžete obálku použít, nebo nakreslit jinou."))

        run_bg(lambda: iai.draw_cover(prompt, engine, self.cfg, self.project, self.append, self.cancel), done,
               owner=self)

    def offer_fallback(self):
        """Gemini vyčerpal denní limit: nabídne kreslení zdarma jinak (Copilot v prohlížeči, Stable Diffusion)."""
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(tr("Gemini – denní limit"))
        box.setIcon(QtWidgets.QMessageBox.Icon.Information)
        box.setText(tr("Gemini dnes už obrázky zdarma nenakreslí (limit se obnoví kolem 9:00 ráno)."))
        box.setInformativeText(tr("Chcete kreslit jinak? Microsoft Copilot kreslí zdarma v prohlížeči (stačí účet "
                                  "Microsoft), Stable Diffusion kreslí přímo v počítači i bez grafické karty "
                                  "(pomaleji, asi 1–5 minut)."))
        cop = box.addButton(tr("Microsoft Copilot"), QtWidgets.QMessageBox.AcceptRole)
        sd = box.addButton(tr("Stable Diffusion (procesor)"), QtWidgets.QMessageBox.ActionRole)
        box.addButton(tr("Zatím ne"), QtWidgets.QMessageBox.RejectRole)
        box.exec()
        pick = COPILOT if box.clickedButton() is cop else "sd-cpu" if box.clickedButton() is sd else None
        if pick:
            self.engine.setCurrentIndex(self.engine.findData(pick))
            self.log.appendPlainText(tr("Kreslení přepnuto na: {}").format(self.engine.currentText()))

    def _compose(self, *_):
        if not self.raw:
            return
        on = self.with_text.isChecked()
        try:
            self.result = book_images.title_cover(self.raw, self.title.text() if on else "",
                                                  self.author.text() if on else "")
        except Exception as e:  # noqa: BLE001
            self.log.appendPlainText("✗ " + str(e))
            return
        pm = QtGui.QPixmap()
        pm.loadFromData(self.result)
        self.preview.setPixmap(pm.scaled(self.preview.size(), QtCore.Qt.KeepAspectRatio,
                                         QtCore.Qt.SmoothTransformation))
        self.b_use.setEnabled(True)

    def reject(self):
        if self.busy:
            self.cancel.set()
        super().reject()


def ai_cover(parent, project: dict | None, cfg: dict, title: str = "", author: str = "",
             save_cfg=None) -> bytes | None:
    """Otevře okno 🎨 Navrhnout obálku AI; vrátí hotovou obálku (JPEG), nebo None."""
    dlg = CoverAIDialog(project, cfg, parent, title, author)
    ok = dlg.exec() == QtWidgets.QDialog.Accepted
    if save_cfg:
        save_cfg()
    return dlg.result if ok else None


def ai_book_cover(page) -> bool:
    """🎨 Obálka AI ze stránky komiksu nebo filmu: obálka se uloží do knihy v okně knihy (použijí ji komiks,
    film, audiokniha i e-kniha)."""
    ed = getattr(page.win, "editor", None)
    if ed is None:
        QtWidgets.QMessageBox.information(page, tr("Obálka AI"), tr(
            "Nejdřív otevřete knihu (📂 Otevřít knihu…) – obálka se uloží do ní."))
        return False
    data = ai_cover(page, ed.project, page.win.cfg, save_cfg=getattr(page.win, "save_cfg", None))
    if not data:
        return False
    ed.set_cover_data(data)
    return True
