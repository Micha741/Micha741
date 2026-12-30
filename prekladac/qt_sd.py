"""Nastavení → Součásti → Stable Diffusion: stažení, model a zkouška kreslení na jednom místě (jako u Ollamy)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import image_ai as iai
from qt_common import bridge, label, run_bg

TEST_PROMPT = "a red apple on a wooden table, soft daylight, simple illustration"


class SdBox(QtWidgets.QGroupBox):
    """Stable Diffusion v Nastavení: stav, výběr grafická karta / procesor, model, stáhnout, vyzkoušet."""

    def __init__(self, win, parent=None):
        super().__init__("Stable Diffusion – kreslení obrázků v počítači (zdarma, bez internetu)", parent)
        self.win = win
        self.busy = False
        self.cancel = threading.Event()
        g = QtWidgets.QGridLayout(self)
        g.addWidget(label("Kreslí obrázky do knih, komiksů a obrázkových filmů přímo ve vašem počítači. Stačí "
                          "grafická karta se 4 GB a víc (NVIDIA, AMD i Intel); bez ní kreslí procesor, pomaleji. "
                          "Program má asi 30 MB, model několik GB – stáhnou se jednou.", "Hint"), 0, 0, 1, 2)
        self.status = label("")
        g.addWidget(self.status, 1, 0, 1, 2)
        g.addWidget(QtWidgets.QLabel("Kreslit na:"), 2, 0)
        self.engine = QtWidgets.QComboBox()
        for k in ("sd-gpu", "sd-cpu"):
            self.engine.addItem(iai.ENGINES[k][0], k)
            self.engine.setItemData(self.engine.count() - 1, iai.ENGINES[k][1], QtCore.Qt.ToolTipRole)
        start = win.cfg.get("draw_engine", "sd-gpu")
        self.engine.setCurrentIndex(max(0, self.engine.findData(start if start in iai.SD_ASSET else "sd-gpu")))
        self.engine.currentIndexChanged.connect(self._engine_changed)
        g.addWidget(self.engine, 2, 1)
        g.addWidget(QtWidgets.QLabel("Model:"), 3, 0)
        mrow = QtWidgets.QHBoxLayout()
        self.model_name = label("", wrap=True)
        self.b_own = QtWidgets.QPushButton("📂 Vlastní model…")
        self.b_own.setToolTip("Lepší stažený model (.safetensors, .gguf, .ckpt), např. DreamShaper 8 – výchozí "
                              "sd-turbo je rychlý, ale složitější scény kreslí hůř")
        self.b_own.clicked.connect(self.choose_own)
        self.b_default = QtWidgets.QPushButton("↺ Výchozí sd-turbo")
        self.b_default.clicked.connect(lambda: self.set_model(""))
        self.b_flux = QtWidgets.QPushButton("⚡ FLUX")
        self.b_flux.setToolTip("FLUX.1 schnell: kvalitnější obrázky, lépe drží popis i postavy, ale kreslí "
                               "pomaleji a stahuje se asi 12 GB (grafická karta s 8 GB, v počítači aspoň 16 GB paměti)")
        self.b_flux.clicked.connect(lambda: self.set_model(iai.FLUX_KEY))
        self.b_more = QtWidgets.QToolButton()
        self.b_more.setText("🌟 Další…")
        self.b_more.setToolTip("Novější modely s licencí i pro komerční použití: Z-Image-Turbo (obálky a ilustrace) "
                               "a FLUX.2 klein 4B (kreslí podle karet postav a míst)")
        self.b_more.setPopupMode(QtWidgets.QToolButton.InstantPopup)
        more = QtWidgets.QMenu(self.b_more)
        more.setToolTipsVisible(True)
        for key, m in iai.EXTRA_MODELS.items():  # každý model je jeden záznam v image_ai.EXTRA_MODELS
            a = more.addAction(m["menu"])
            a.setToolTip(m["tip"])
            a.triggered.connect(lambda _c=False, k=key: self.set_model(k))
        self.b_more.setMenu(more)
        mrow.addWidget(self.model_name, 1)
        mrow.addWidget(self.b_own)
        mrow.addWidget(self.b_flux)
        if iai.EXTRA_MODELS:
            mrow.addWidget(self.b_more)
        mrow.addWidget(self.b_default)
        g.addLayout(mrow, 3, 1)
        self.lite = QtWidgets.QCheckBox("úsporný FLUX – menší textový kodér (o 2 GB méně paměti počítače)")
        ram = iai.ram_gb()
        self.lite.setToolTip("Pro počítače s méně než 16 GB paměti" + (f" (tento má {ram:.0f} GB)" if ram else "")
                             + ": plný textový kodér FLUX si vezme asi 5 GB a spolu s Windows se nemusí vejít – "
                             "počítač se pak zasekne. Úsporný má asi 2,8 GB, obrázky jsou skoro stejné.")
        self.lite.toggled.connect(self._lite_changed)
        self.auto = QtWidgets.QCheckBox("když na FLUX zrovna nestačí paměť, nakreslit obrázek sd-turbo")
        self.auto.setToolTip("Před každým obrázkem se zjistí volná paměť počítače a grafické karty. Když by se FLUX "
                             "nevešel (běží jiné programy), obrázek nakreslí rychlé sd-turbo místo zaseknutého "
                             "počítače – a další obrázek zase FLUX, až bude paměť volná.")
        self.auto.toggled.connect(self._auto_changed)
        self.machine = label("", "Hint")
        fl = QtWidgets.QVBoxLayout()
        fl.setSpacing(2)
        for w in (self.lite, self.auto, self.machine):
            fl.addWidget(w)
        g.addLayout(fl, 4, 1)
        row = QtWidgets.QHBoxLayout()
        self.b_get = QtWidgets.QPushButton("📥 Stáhnout a připravit")
        self.b_get.setToolTip("Stáhne program Stable Diffusion a model (co chybí); přerušené stahování příště naváže")
        self.b_get.clicked.connect(self.prepare)
        self.b_test = QtWidgets.QPushButton("✔ Otestovat")
        self.b_test.setToolTip("Nakreslí zkušební obrázek a ukáže, na čem kreslí (grafická karta / procesor) "
                               "a jak dlouho to trvá")
        self.b_test.clicked.connect(self.test)
        self.b_stop = QtWidgets.QPushButton("⏹ Zastavit")
        self.b_stop.clicked.connect(self.cancel.set)
        self.b_stop.hide()
        b_dir = QtWidgets.QPushButton("📂 Složka")
        b_dir.setToolTip("Otevře složku se staženým programem a modelem")
        b_dir.clicked.connect(self.open_dir)
        for b in (self.b_get, self.b_test, self.b_stop, b_dir):
            row.addWidget(b)
        row.addStretch(1)
        g.addLayout(row, 5, 0, 1, 2)
        self.progress = label("", "Hint")
        self.progress.hide()
        g.addWidget(self.progress, 6, 0, 1, 2)
        self.refresh()

    # ------------------------------------------------------------------ stav
    def showEvent(self, e):  # model mohl změnit i 🧩 Model… u kreslení
        self.refresh()
        super().showEvent(e)

    def refresh(self):
        cfg = self.win.cfg
        self.status.setText(iai.sd_status(cfg))
        self.model_name.setText(iai.model_label(cfg))
        self.b_default.setEnabled(bool(cfg.get("sd_model")) and not self.busy)
        self.b_flux.setEnabled(cfg.get("sd_model") != iai.FLUX_KEY and not self.busy)
        self.lite.blockSignals(True)
        self.lite.setChecked(iai.flux_lite(cfg))
        self.lite.blockSignals(False)
        flux = iai.is_flux(iai.model_path(cfg))
        self.lite.setVisible(flux)
        self.auto.blockSignals(True)
        self.auto.setChecked(cfg.get("flux_auto", True))
        self.auto.blockSignals(False)
        self.auto.setVisible(flux or bool(iai.extra_key(cfg)))
        if flux and not self.machine.text():
            self.machine.setText(iai.machine_note(cfg))
        self.machine.setVisible(flux and bool(self.machine.text()))

    def set_engine(self, engine: str):
        """Změna v komiksu nebo filmu (bez dalšího šíření)."""
        i = self.engine.findData(engine)
        if i >= 0:
            self.engine.blockSignals(True)
            self.engine.setCurrentIndex(i)
            self.engine.blockSignals(False)

    def _engine_changed(self, *_):
        """Grafická karta / procesor: platí hned pro kreslení v komiksu i filmu."""
        from qt_film import share_draw_engine

        share_draw_engine(self.win, self.engine.currentData(), source=self)

    def _auto_changed(self, on: bool):
        self.win.cfg["flux_auto"] = on
        self.win.save_cfg()

    def _lite_changed(self, on: bool):
        self.win.cfg["flux_lite"] = on
        self.win.save_cfg()
        self.refresh()

    def set_model(self, path: str):
        cfg = self.win.cfg
        if path:
            cfg["sd_model"] = path
        else:
            cfg.pop("sd_model", None)
        self.win.save_cfg()
        self.refresh()

    def choose_own(self):
        cfg = self.win.cfg
        path, _f = QtWidgets.QFileDialog.getOpenFileName(
            self, "Model Stable Diffusion", str(Path(cfg.get("sd_model") or iai.sd_dir() / "models").parent),
            "Model Stable Diffusion (*.safetensors *.gguf *.ckpt)")
        if path:
            self.set_model(path)

    def open_dir(self):
        d = iai.sd_dir()
        d.mkdir(parents=True, exist_ok=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(d)))

    # ------------------------------------------------------------------ práce na pozadí
    def _show(self, text: str):
        """Řádek průběhu pod tlačítky (jen v okenním vlákně)."""
        from shiboken6 import isValid

        if isValid(self.progress):
            self.progress.setText(text.strip())
            self.progress.show()

    def _log(self, text: str):
        """Záznam z práce na pozadí."""
        bridge().later(lambda: self._show(text))

    def _set_busy(self, on: bool):
        self.busy = on
        for b in (self.b_get, self.b_test, self.b_own, self.b_flux, self.engine):
            b.setEnabled(not on)
        self.b_stop.setVisible(on)
        if on:
            self.cancel.clear()
            self.b_stop.setEnabled(True)
        self.refresh()

    def prepare(self):
        engine = self.engine.currentData()
        cfg = self.win.cfg
        if iai.sd_exe(engine) and iai.model_ready(cfg):
            self._show("✓ Program i model jsou připravené – vyzkoušejte je tlačítkem ✔ Otestovat.")
            return
        self._set_busy(True)

        def done(_res, err):
            self._set_busy(False)
            self._show(f"✗ {err}" if err else "✓ Stable Diffusion je připravený – vyzkoušejte ho tlačítkem ✔ Otestovat.")

        run_bg(lambda: iai.ensure_sd(engine, cfg, self._log, self.cancel), done, owner=self)

    def test(self):
        engine = self.engine.currentData()
        cfg = self.win.cfg
        if not (iai.sd_exe(engine) and iai.model_ready(cfg)) and QtWidgets.QMessageBox.question(
                self, "Stable Diffusion", "Nejdřív se stáhne, co chybí (program asi 30 MB, model několik GB, FLUX asi 12 GB). "
                                          "Pokračovat?") != QtWidgets.QMessageBox.Yes:
            return
        self._set_busy(True)
        device: list[str] = []

        def log(text):
            if text.lstrip().startswith("🖥"):
                device.append(text.strip())
            self._log(text)

        start = time.monotonic()

        def done(res, err):
            self._set_busy(False)
            if err:
                self._show(f"✗ Kreslení nefunguje: {err}")
                return
            secs = int(time.monotonic() - start)
            msg = f"✓ Kreslení funguje – obrázek za {secs} s (první trvá déle, načítá se model)."
            if device:
                msg += "\n" + device[0]
            self._show(msg)
            self._show_picture(res[0], msg)

        run_bg(lambda: iai.draw(TEST_PROMPT, engine, cfg, log, self.cancel), done, owner=self)

    def _show_picture(self, data: bytes, msg: str):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle("Stable Diffusion – zkouška")
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(label(msg))
        pic = QtWidgets.QLabel()
        pm = QtGui.QPixmap()
        pm.loadFromData(data)
        pic.setPixmap(pm.scaled(480, 320, QtCore.Qt.KeepAspectRatio, QtCore.Qt.SmoothTransformation))
        pic.setAlignment(QtCore.Qt.AlignCenter)
        lay.addWidget(pic)
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
        bb.accepted.connect(dlg.accept)
        lay.addWidget(bb)
        self._test_dialog = dlg  # pro testy
        dlg.open()
