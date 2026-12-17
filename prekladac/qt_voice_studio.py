"""Nastavení → Součásti → Vlastní hlas: nahrávací studio, export pro trénování a import hotového hlasu Piper."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

import threading

import mic_led
import voice_studio as vs
from i18n import tr
from qt_common import bridge, label, run_bg

COLAB_URL = "https://colab.research.google.com/github/Micha741/Micha741/blob/main/prekladac/tools/vlastni_hlas_colab.ipynb"


class PitchView(QtWidgets.QWidget):
    """Živá křivka výšky hlasu při nahrávání (posledních pár sekund, osa 60–420 Hz)."""
    KEEP = 120  # tolik bodů (při 60 ms asi 7 s)

    def __init__(self):
        super().__init__()
        self.values: list[float | None] = []
        self.setMinimumHeight(80)
        self.setToolTip(tr("Výška hlasu při čtení – přirozené čtení má mírné vlnky, ne rovnou čáru ani velké skoky."))

    def clear(self):
        self.values = []
        self.update()

    def add(self, hz: float | None):
        self.values.append(hz)
        del self.values[:-self.KEEP]
        self.update()

    def _y(self, hz: float, h: int) -> float:
        import math

        lo, hi = math.log(vs.PITCH_MIN), math.log(vs.PITCH_MAX)
        return h - 4 - (math.log(max(vs.PITCH_MIN, min(vs.PITCH_MAX, hz))) - lo) / (hi - lo) * (h - 8)

    def paintEvent(self, _ev):
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), self.palette().base())
        p.setPen(QtGui.QPen(self.palette().mid().color(), 1, Qt.DotLine))
        small = p.font()
        small.setPointSize(7)
        p.setFont(small)
        for hz in (100, 200, 300):
            y = self._y(hz, h)
            p.drawLine(0, int(y), w, int(y))
            p.drawText(2, int(y) - 1, f"{hz} Hz")
        p.setPen(QtGui.QPen(QtGui.QColor("#2563eb"), 2))
        step = w / max(1, self.KEEP - 1)
        prev = None
        for i, v in enumerate(self.values):
            pt = QtCore.QPointF(i * step, self._y(v, h)) if v else None
            if pt is not None and prev is not None:
                p.drawLine(prev, pt)
            elif pt is not None:
                p.drawPoint(pt)
            prev = pt
        p.end()


class StudioDialog(QtWidgets.QDialog):
    def __init__(self, parent=None, name: str = "muj_hlas"):
        super().__init__(parent)
        self.setWindowTitle(tr("Nahrávací studio – vlastní hlas"))
        # okno jde zvětšit na celou obrazovku (tlačítko □) i roztáhnout za okraj
        self.setWindowFlags(self.windowFlags() | Qt.WindowMaximizeButtonHint | Qt.WindowMinimizeButtonHint)
        self.setSizeGripEnabled(True)
        self.resize(820, 560)
        self.ds = vs.Dataset(name)
        self.rec: vs.Recorder | None = None
        self.i = max(0, self.ds.next_missing())
        lay = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel(tr("Hlas:")))
        self.name = QtWidgets.QComboBox()
        self.name.setEditable(True)
        names = vs.voice_names() or [self.ds.name]
        self.name.addItems(names)
        self.name.setCurrentText(self.ds.name)
        self.name.lineEdit().editingFinished.connect(self.switch)
        self.name.activated.connect(lambda _i: self.switch())
        top.addWidget(self.name, 1)
        self.b_del_voice = QtWidgets.QToolButton()
        self.b_del_voice.setText("🗑")
        self.b_del_voice.setToolTip(tr("Odstranit tento hlas ze seznamu (jeho věty a nahrávky; jdou do koše). "
                                       "Natrénovaný hlas pro čtení zůstane."))
        self.b_del_voice.setFocusPolicy(Qt.NoFocus)  # mezerník dál nahrává
        self.b_del_voice.clicked.connect(self.delete_voice)
        top.addWidget(self.b_del_voice)
        self.progress = QtWidgets.QLabel()
        top.addWidget(self.progress)
        lay.addLayout(top)
        # velký nápis stavu: mezerník = nahrát / ● NAHRÁVÁM / uloženo
        self.state = QtWidgets.QLabel()
        self.state.setAlignment(Qt.AlignCenter)
        self.state_font = "font-size: 16pt; font-weight: bold;"
        self.state.setMinimumHeight(40)
        lay.addWidget(self.state)
        trow = QtWidgets.QHBoxLayout()
        self.text = QtWidgets.QLabel()
        self.text.setWordWrap(True)
        self.text.setAlignment(Qt.AlignCenter)
        self.text.setMinimumHeight(150)
        self.text.setFrameShape(QtWidgets.QFrame.StyledPanel)
        self.text.setTextInteractionFlags(Qt.NoTextInteraction)
        self.text.setToolTip(tr("Čtěte přirozeně a v klidu, jako byste předčítal knihu – vždy stejně daleko od "
                                "mikrofonu, v tiché místnosti. Nahrané věty se ukládají hned. Pro dobrý hlas nahrajte "
                                "aspoň 300 vět (asi 30–60 minut)."))
        trow.addWidget(self.text, 1)
        lay.addLayout(trow, 1)
        # velikost písma věty: posuvník (malé A … velké A)
        zrow = QtWidgets.QHBoxLayout()
        small, big = QtWidgets.QLabel("A"), QtWidgets.QLabel("A")
        small.setStyleSheet("font-size: 9pt;")
        big.setStyleSheet("font-size: 16pt; font-weight: bold;")
        self.zoom = QtWidgets.QSlider(Qt.Horizontal)
        self.zoom.setRange(14, 48)
        self.zoom.setSingleStep(1)
        self.zoom.setPageStep(4)
        self.zoom.setFocusPolicy(Qt.NoFocus)  # mezerník = nahrát, ne posuvník
        self.zoom.setToolTip(tr("Velikost písma věty (klávesy + a −)"))
        self.zoom.setMaximumWidth(260)
        self.zoom_label = QtWidgets.QLabel()
        self.zoom_label.setMinimumWidth(40)
        zrow.addStretch(1)
        zrow.addWidget(QtWidgets.QLabel(tr("Písmo (+ / −):")))
        zrow.addWidget(small)
        zrow.addWidget(self.zoom)
        zrow.addWidget(big)
        zrow.addWidget(self.zoom_label)
        lay.addLayout(zrow)
        self.font_size = self.ds.font_size
        self.set_font_size(self.font_size, save=False)
        self.zoom.valueChanged.connect(self.set_font_size)
        self.zoom.sliderReleased.connect(lambda: self.set_font_size(self.zoom.value()))
        self.level = QtWidgets.QProgressBar()
        self.level.setRange(0, 32767)
        self.level.setTextVisible(False)
        self.level.setMaximumHeight(10)
        lay.addWidget(self.level)
        prow = QtWidgets.QHBoxLayout()
        self.pitch_view = PitchView()
        prow.addWidget(self.pitch_view, 1)
        self.pitch_label = QtWidgets.QLabel()
        self.pitch_label.setMinimumWidth(190)
        self.pitch_label.setStyleSheet("font-size: 12pt; font-weight: bold;")
        self.pitch_label.setToolTip(tr("Výška hlasu (Hz): muži čtou obvykle kolem 85–180 Hz, ženy 165–255 Hz. Pro "
                                       "trénování hlasu je dobré číst pořád podobně vysoko – bez šeptání a křiku."))
        prow.addWidget(self.pitch_label)
        lay.addLayout(prow)
        self.speed = QtWidgets.QLabel()
        self.speed.setStyleSheet("font-size: 12pt;")
        self.speed.setToolTip(tr("Rychlost čtení poslední věty. Pro audioknihu a trénování hlasu je přirozené asi "
                                 "4,2–5,8 slabiky za sekundu – čtěte pořád podobně rychle."))
        lay.addWidget(self.speed)
        self.quality = label("", "Hint")
        lay.addWidget(self.quality)
        vol = QtWidgets.QHBoxLayout()
        self.norm = QtWidgets.QCheckBox(tr("🔊 Srovnat hlasitost (každá věta stejně nahlas)"))
        self.norm.setToolTip(tr("Tichou nahrávku zesílí a hlasitou ztiší na stejnou úroveň, špičky jemně stlačí, "
                                "aby nic nepřebuzelo. Platí i pro export pro trénování – hlas pak zní vyrovnaně."))
        self.norm.setChecked(self.ds.normalize)
        self.norm.toggled.connect(self._norm_toggled)
        vol.addWidget(self.norm)
        self.b_norm_all = QtWidgets.QPushButton(tr("Srovnat i už nahrané věty"))
        self.b_norm_all.setToolTip(tr("Upraví hlasitost všech dosud nahraných vět tohoto hlasu"))
        self.b_norm_all.clicked.connect(self.normalize_all)
        vol.addWidget(self.b_norm_all)
        vol.addStretch(1)
        self.led_cfg = mic_led.load_settings(self.LED_FILE())
        self.led_box = QtWidgets.QCheckBox(tr("💡 LED mikrofonu"))
        self.led_box.setToolTip(tr("Mikrofon Maono PD200X svítí podle toho, co děláte (výchozí: nenahrávám = "
                                   "zhasnuto, nahrávám = červená, přehrávám = zelená). Šipky ↑ ↓ mění barvu právě "
                                   "teď. Po zavření studia se vrátí původní světlo."))
        self.led_box.setFocusPolicy(Qt.NoFocus)
        self.led_box.setChecked(self.led_cfg["enabled"])
        self.led_box.toggled.connect(self._led_toggled)
        self.b_led = QtWidgets.QPushButton(tr("Barvy…"))
        self.b_led.setToolTip(tr("Barva LED pro nenahrávám / nahrávám / přehrávám"))
        self.b_led.setFocusPolicy(Qt.NoFocus)
        self.b_led.clicked.connect(self.led_colors)
        for w in (self.led_box, self.b_led):
            w.setVisible(False)  # ukáže se, jen když je mikrofon připojený
            vol.addWidget(w)
        lay.addLayout(vol)
        row = QtWidgets.QHBoxLayout()
        self.b_prev = QtWidgets.QPushButton("◀")
        self.b_prev.setToolTip(tr("Předchozí věta (šipka vlevo)"))
        self.b_prev.clicked.connect(lambda: self.go(self.i - 1))
        self.b_rec = QtWidgets.QPushButton(tr("🎙 Nahrát (mezerník)"))
        self.b_rec.setAutoDefault(False)  # Enter = přehrát, ne nahrát
        self.b_rec.clicked.connect(self.toggle)
        self.b_play = QtWidgets.QPushButton(tr("▶ Přehrát (Enter)"))
        self.b_play.setToolTip(tr("Přehrát nahrávku věty (Enter); šipky ◀ ▶ = předchozí / další věta"))
        self.b_play.clicked.connect(self.play)
        self.b_del = QtWidgets.QPushButton(tr("🗑 Smazat nahrávku"))
        self.b_del.clicked.connect(self.delete_take)
        self.b_next = QtWidgets.QPushButton("▶▶ " + tr("Další nenahraná"))
        self.b_next.clicked.connect(lambda: self.go(self.ds.next_missing(self.i + 1)))
        for b in (self.b_prev, self.b_rec, self.b_play, self.b_del, self.b_next):
            row.addWidget(b)
        lay.addLayout(row)
        row2 = QtWidgets.QHBoxLayout()
        b_add = QtWidgets.QPushButton(tr("➕ Přidat věty z knihy…"))
        b_add.setToolTip(tr("Vybere vhodné věty (5–22 slov, bez čísel a zkratek) z knihy v češtině"))
        b_add.clicked.connect(self.add_from_book)
        b_exp = QtWidgets.QPushButton(tr("📦 Export pro trénování…"))
        b_exp.clicked.connect(self.export)
        b_local = QtWidgets.QPushButton(tr("🖥 Trénovat v tomto počítači…"))
        b_local.setToolTip(tr("S grafikou NVIDIA (např. RTX 3050) přes WSL – bez Colabu a bez odpojování."))
        b_local.clicked.connect(lambda: LocalTrainDialog(self, self.ds.name).exec())
        b_help = QtWidgets.QPushButton(tr("📘 Jak natrénovat hlas"))
        b_help.clicked.connect(lambda: show_training_help(self))
        for b in (b_add, b_exp, b_local, b_help):
            row2.addWidget(b)
        row2.addStretch(1)
        close = QtWidgets.QPushButton(tr("Zavřít"))
        close.clicked.connect(self.reject)
        row2.addWidget(close)
        lay.addLayout(row2)
        self.timer = QtCore.QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._tick)
        for b in (self.b_prev, self.b_rec, self.b_play, self.b_del, self.b_next, self.norm, self.b_norm_all):
            b.setFocusPolicy(Qt.NoFocus)  # mezerník nesmí „kliknout“ na tlačítko s fokusem – jen nahrát / stop
        # Mezerník = nahrát / stop, ať je fokus kdekoli (dřív ho „snědlo“ pole s názvem hlasu nebo zaškrtávátko).
        # Jen když se právě píše název hlasu, mezera jde do názvu.
        self.text.setFocusPolicy(Qt.StrongFocus)
        self.name.lineEdit().returnPressed.connect(self.text.setFocus)
        QtWidgets.QApplication.instance().installEventFilter(self)
        self.led = None
        self.led_sent = None
        self.playing = False
        self.muted = False
        self.set_state("idle")
        self.show_sentence()
        threading.Thread(target=self._find_mic, daemon=True).start()

    # ------------------------------------------------------------ LED mikrofonu Maono PD200X
    def _find_mic(self):
        if mic_led.present():
            bridge().later(self._mic_found)

    @staticmethod
    def LED_FILE():
        return vs.voices_root() / "mic_led.json"

    def _mic_found(self):
        try:
            self.led_box.setVisible(True)
            self.b_led.setVisible(True)
        except RuntimeError:  # okno se mezitím zavřelo
            return
        if self.led_box.isChecked():
            self._led_start()

    def _led_start(self):
        if self.led is None:
            self.led = mic_led.MicLed()
            self.led.on_mute = lambda m: bridge().later(lambda: self._mute_changed(m))
            self.led_sent = None
            self._led_show()

    def _led_stop(self):
        if self.led is not None:
            self.led.close()  # vrátí původní světlo
            self.led = None

    MUTED_TEXT = "🔇 Mikrofon je ztlumený tlačítkem na mikrofonu – nic se nenahraje"
    MUTED_REC_TEXT = "🔇 Ztlumeno – odtlumením tlačítkem na mikrofonu začne nahrávání"

    def _mute_changed(self, muted: bool):
        """Tlačítko mute na mikrofonu (pozná se přes USB): LED zhasne a nápis upozorní."""
        try:
            changed = muted != getattr(self, "muted", False)
            self.muted = muted
            if changed and self.led_cfg.get("mute_rec"):  # tlačítko mute = mezerník
                if muted and self.rec is not None:
                    self.toggle()                          # ztlumit = stop a uložit
                elif not muted and self.rec is None:
                    self.toggle()                          # odtlumit = nahrávat
                    return
            if muted:
                self.quality.setText(tr(self.MUTED_REC_TEXT if self.led_cfg.get("mute_rec") else self.MUTED_TEXT))
            elif self.quality.text() in (tr(self.MUTED_TEXT), tr(self.MUTED_REC_TEXT)):
                self.quality.setText(tr("🎙 Mikrofon zase nahrává."))
            if self.rec is None:
                self.set_state(getattr(self, "state_kind", "idle") or "idle")
        except RuntimeError:  # okno se zavřelo
            pass

    def led_mode(self) -> str:
        if self.rec is not None:
            return "rec"
        return "play" if self.playing else "idle"

    def _led_show(self):
        if self.led is None:
            return
        color = self.led_cfg[self.led_mode()]
        if color != self.led_sent:  # při nahrávání se stav obnovuje stále – posílat jen změnu
            self.led_sent = color
            self.led.show_color(color)

    def _led_toggled(self, on: bool):
        self.led_cfg["enabled"] = on
        mic_led.save_settings(self.LED_FILE(), self.led_cfg)
        self._led_start() if on else self._led_stop()

    def led_step(self, step: int):
        """Šipky ↑ ↓: další / předchozí barva pro to, co se právě děje (nenahrávám / nahrávám / přehrávám)."""
        if self.led is None:
            return
        mode = self.led_mode()
        self.led_cfg[mode] = mic_led.next_color(self.led_cfg[mode], step)
        mic_led.save_settings(self.LED_FILE(), self.led_cfg)
        self._led_show()
        self.quality.setText(tr("💡 LED – {}: {}").format(tr(mic_led.MODES[mode]),
                                                         tr(mic_led.NAMES[self.led_cfg[mode]])))

    def led_colors(self):
        """Barvy LED pro jednotlivé stavy."""
        d = QtWidgets.QDialog(self)
        d.setWindowTitle(tr("Barvy LED mikrofonu"))
        form = QtWidgets.QFormLayout(d)
        boxes = {}
        for mode, text in mic_led.MODES.items():
            cb = QtWidgets.QComboBox()
            for key in mic_led.ORDER:
                cb.addItem(tr(mic_led.NAMES[key]), key)
            cb.setCurrentIndex(max(0, cb.findData(self.led_cfg[mode])))
            boxes[mode] = cb
            form.addRow(tr(text[:1].upper() + text[1:]) + ":", cb)
        mute_rec = QtWidgets.QCheckBox(tr("Tlačítko mute na mikrofonu ovládá nahrávání (jako mezerník)"))
        mute_rec.setToolTip(tr("Odtlumit = začít nahrávat, ztlumit = stop a uložit větu. Ruce zůstanou u textu."))
        mute_rec.setChecked(bool(self.led_cfg.get("mute_rec")))
        form.addRow(mute_rec)
        self._led_mute_rec = mute_rec  # pro testy
        bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel
                                        | QtWidgets.QDialogButtonBox.RestoreDefaults)
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        bb.button(QtWidgets.QDialogButtonBox.RestoreDefaults).clicked.connect(lambda: [
            cb.setCurrentIndex(cb.findData(mic_led.DEFAULTS[m])) for m, cb in boxes.items()]
            + [mute_rec.setChecked(mic_led.DEFAULTS["mute_rec"])])
        form.addRow(bb)
        self._led_dialog = d  # pro testy
        if d.exec() != QtWidgets.QDialog.Accepted:
            return
        for mode, cb in boxes.items():
            self.led_cfg[mode] = cb.currentData()
        self.led_cfg["mute_rec"] = mute_rec.isChecked()
        mic_led.save_settings(self.LED_FILE(), self.led_cfg)
        self._led_show()

    def showEvent(self, e):
        super().showEvent(e)
        self.text.setFocus()  # ne pole s názvem hlasu – jinak by mezerník psal mezery do názvu

    def eventFilter(self, obj, e):
        t = e.type()
        keys = {Qt.Key_Space: self.toggle,                       # nahrát / stop
                Qt.Key_Left: lambda: self.go(self.i - 1),        # předchozí věta (nahrávka)
                Qt.Key_Right: lambda: self.go(self.i + 1),       # další věta
                Qt.Key_Return: self.play, Qt.Key_Enter: self.play,  # přehrát nahrávku věty
                Qt.Key_Plus: lambda: self.set_font_size(self.font_size + 2),   # větší písmo
                Qt.Key_Minus: lambda: self.set_font_size(self.font_size - 2),  # menší písmo
                Qt.Key_Up: lambda: self.led_step(1), Qt.Key_Down: lambda: self.led_step(-1)}  # barva LED
        if t in (QtCore.QEvent.ShortcutOverride, QtCore.QEvent.KeyPress) and e.key() in keys \
                and not (e.modifiers() & ~Qt.KeypadModifier) and self.isActiveWindow():
            if QtWidgets.QApplication.focusWidget() is self.name.lineEdit():
                return False  # píše se název hlasu
            if t == QtCore.QEvent.KeyPress and (not e.isAutoRepeat() or e.key() not in (
                    Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Up, Qt.Key_Down)):
                keys[e.key()]()  # držený mezerník nepřepíná dokola; držená šipka listuje dál
            e.accept()
            return True
        return False

    def done(self, r):
        QtWidgets.QApplication.instance().removeEventFilter(self)
        self._led_stop()
        super().done(r)

    def set_font_size(self, size: int, save: bool = True):
        self.font_size = max(14, min(48, size))
        f = self.text.font()
        f.setPointSize(self.font_size)
        self.text.setFont(f)
        self.text.setStyleSheet(f"font-size: {self.font_size}pt; padding: 12px;")  # styl programu má vlastní velikost
        if hasattr(self, "zoom"):
            self.zoom.blockSignals(True)
            self.zoom.setValue(self.font_size)
            self.zoom.blockSignals(False)
            self.zoom_label.setText(f"{self.font_size} pt")
            if self.zoom.isSliderDown():
                save = False  # uloží se až po puštění posuvníku
        if save:
            self.ds.font_size = self.font_size
            self.ds.save()

    STATES = {
        "idle": ("🎙  Mezerník = nahrát", "#e5e7eb", "#111827"),
        "rec": ("●  NAHRÁVÁM…  {}   (mezerník = stop)", "#dc2626", "#ffffff"),
        "saved": ("✓  Uloženo – mezerník = nahrát další   (← zpět, Enter = poslechnout)", "#dcfce7", "#14532d"),
        "check": ("⚠  Uloženo, zkontrolujte – mezerník = nahrát znovu", "#fef3c7", "#78350f"),
    }

    def set_state(self, kind: str, extra: str = ""):
        text, bg, fg = self.STATES[kind]
        self.state_kind = kind
        text = tr(text).format(extra) if "{}" in text else tr(text)
        if getattr(self, "muted", False):  # tlačítko mute na mikrofonu
            text, bg, fg = tr("🔇  ZTLUMENO tlačítkem na mikrofonu") + ("   ·   " + text if kind == "rec" else ""), \
                "#6b7280", "#ffffff"
        self.state.setText(text)
        self.state.setStyleSheet(f"{self.state_font} background: {bg}; color: {fg}; border-radius: 8px; padding: 6px;")
        if getattr(self, "led", None) is not None:
            self._led_show()

    def _tick(self):
        rec = self.rec
        if rec is None:
            self.level.setValue(0)
            return
        self.level.setValue(rec.level)
        self.set_state("rec", f"{rec.seconds:.1f} s".replace(".", ","))
        f = vs.pitch_hz(rec.recent(0.05), rec.rate)
        self.pitch_view.add(f)
        if f:
            self._pitches.append(f)
            self.pitch_label.setText(tr("Výška hlasu: {} Hz").format(round(f)))

    # ---- věty
    def _norm_toggled(self, on: bool):
        self.ds.normalize = on
        self.ds.save()

    def normalize_all(self):
        rec = self.ds.recorded()
        if not rec:
            return
        if QtWidgets.QMessageBox.question(self, tr("Srovnat hlasitost"), tr(
                "Srovnat hlasitost všech {} nahraných vět? Soubory nahrávek se přepíšou upravenou verzí.").format(
                len(rec))) != QtWidgets.QMessageBox.Yes:
            return
        QtWidgets.QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            n = self.ds.normalize_all()
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        self.quality.setText(tr("✓ Hlasitost srovnána – upraveno {} z {} vět.").format(n, len(rec)))

    def switch(self):
        name = self.name.currentText().strip()
        if name and vs.safe(name) != self.ds.name:
            self.ds = vs.Dataset(name)
            self.norm.blockSignals(True)
            self.norm.setChecked(self.ds.normalize)
            self.norm.blockSignals(False)
            self.i = max(0, self.ds.next_missing())
            self.show_sentence()

    def delete_voice(self):
        """🗑 Odstranit hlas ze seznamu – po potvrzení; pak se otevře jiný hlas (nebo nový prázdný)."""
        if self.rec is not None:
            return
        name, n = self.ds.name, len(self.ds.recorded())
        if QtWidgets.QMessageBox.question(
                self, tr("Odstranit hlas"),
                tr("Odstranit hlas „{}“ ze seznamu? Smaže se i {} nahraných vět (přesunou se do koše). "
                   "Natrénovaný hlas pro čtení zůstane.").format(name, n),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No) != QtWidgets.QMessageBox.Yes:
            return
        if not vs.delete_voice(name):
            QtWidgets.QMessageBox.warning(self, tr("Odstranit hlas"),
                                          tr("Hlas se nepodařilo odstranit – nejsou jeho nahrávky otevřené jinde?"))
            return
        rest = vs.voice_names()
        self.ds = vs.Dataset(rest[0] if rest else "muj_hlas")
        self.name.blockSignals(True)
        self.name.clear()
        self.name.addItems(vs.voice_names())
        self.name.setCurrentText(self.ds.name)
        self.name.blockSignals(False)
        self.norm.blockSignals(True)
        self.norm.setChecked(self.ds.normalize)
        self.norm.blockSignals(False)
        self.i = max(0, self.ds.next_missing())
        self.quality.setText(tr("🗑 Hlas „{}“ je odstraněný.").format(name))
        self.show_sentence()
        self.text.setFocus()

    def go(self, i: int):
        if i < 0 or i >= len(self.ds.sentences) or self.rec:
            return
        self.i = i
        self.quality.setText("")
        self.set_state("idle")
        self.show_sentence()

    def show_sentence(self):
        done = self.ds.recorded()
        self.text.setText(self.ds.sentences[self.i])
        if self.rec is None and getattr(self, "state_kind", "") not in ("saved", "check"):
            self.set_state("idle")
        have = self.ds.wav_path(self.i).is_file()
        self.progress.setText(tr("Věta {} z {} · nahráno {} ({:.0f} min)").format(
            self.i + 1, len(self.ds.sentences), len(done), self.ds.minutes()) + (" · ✓" if have else ""))
        self.b_play.setEnabled(have)
        self.b_del.setEnabled(have)

    # ---- nahrávání
    def toggle(self):
        if self.rec is None:
            rec = vs.Recorder()
            try:
                rec.start()
            except vs.StudioError as e:
                QtWidgets.QMessageBox.warning(self, tr("Mikrofon"), str(e))
                return
            self.rec = rec
            self._pitches = []
            self.pitch_view.clear()
            self.b_rec.setText(tr("⏹ Stop (mezerník)"))
            self.set_state("rec", "0,0 s")
            self.timer.start()
            return
        pcm = self.rec.stop()
        self.rec = None
        self.timer.stop()
        self.level.setValue(0)
        self.b_rec.setText(tr("🎙 Nahrát (mezerník)"))
        self.store(pcm)

    def store(self, pcm: bytes):
        sentence = self.ds.sentences[self.i]
        q = self.ds.save_take(self.i, pcm)
        self.show_take_stats(sentence, q["seconds"], getattr(self, "_pitches", []))
        if q["ok"]:
            self.set_state("saved")
            self.quality.setText(tr("✓ Uloženo ({} s). Další věta…").format(q["seconds"]))
            nxt = self.ds.next_missing(self.i + 1)
            if nxt >= 0:
                self.i = nxt
        else:
            self.set_state("check")
            self.quality.setText("⚠ " + tr("Uloženo, ale zkontrolujte: ") + ", ".join(q["problems"]) +
                                 tr(" – nahrajte znovu, nebo pokračujte ▶▶."))
        self.show_sentence()

    def show_take_stats(self, sentence: str, seconds: float, pitches: list[float]):
        """Po nahrání: rychlost čtení a výška hlasu věty."""
        sp = vs.reading_speed(sentence, seconds)
        self.speed.setText(tr("⏱ Rychlost: {} slabik/s · {} slov/min – {}").format(
            str(sp["sps"]).replace(".", ","), sp["wpm"], tr(sp["verdict"])) if sp else "")
        ps = vs.pitch_summary(pitches)
        if ps:
            self.pitch_label.setText(tr("Výška: {} Hz ({}–{})").format(
                round(ps["median"]), round(ps["low"]), round(ps["high"])))

    def play(self):
        p = self.ds.wav_path(self.i)
        if p.is_file():
            try:
                import tts_win

                tts_win.WavPlayer().play(str(p))
            except Exception as e:  # noqa: BLE001 – přehrávání jen ve Windows
                self.quality.setText(tr("Nahrávku nejde přehrát: {}").format(e))
                return
            self._led_playing(p)

    def _led_playing(self, wav: Path):
        """LED v barvě „přehrávám“ po dobu nahrávky."""
        import wave

        try:
            with wave.open(str(wav), "rb") as w:
                ms = int(w.getnframes() / max(1, w.getframerate()) * 1000)
        except (OSError, EOFError, wave.Error):
            return
        self.playing = True
        self._play_id = getattr(self, "_play_id", 0) + 1
        pid = self._play_id
        self._led_show()

        def end():
            if getattr(self, "_play_id", 0) == pid:
                self.playing = False
                self._led_show()

        QtCore.QTimer.singleShot(ms + 150, self, end)

    def delete_take(self):
        self.ds.wav_path(self.i).unlink(missing_ok=True)
        self.show_sentence()

    def add_from_book(self):
        import book_import

        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Kniha v češtině (věty k nahrání)"), str(Path.home()),
                                                     book_import.OPEN_FILTER)
        if not f:
            return

        def work():
            import glossary

            return vs.sentences_from_text(glossary.sample_text(f), 800)

        def done(found, err):
            if err:
                QtWidgets.QMessageBox.warning(self, tr("Věty z knihy"), str(err))
                return
            n = self.ds.add_sentences(found)
            self.quality.setText(tr("Přidáno {} vět z knihy.").format(n))
            self.show_sentence()

        run_bg(work, done, owner=self)

    def export(self):
        f, _ = QtWidgets.QFileDialog.getSaveFileName(self, tr("Uložit data pro trénování"),
                                                     str(Path.home() / f"{self.ds.name}-hlas.zip"), "ZIP (*.zip)")
        if not f:
            return
        try:
            self.ds.export_zip(f)
        except vs.StudioError as e:
            QtWidgets.QMessageBox.warning(self, tr("Export"), str(e))
            return
        if QtWidgets.QMessageBox.question(self, tr("Export"), tr(
                "Data uložena ✓\n\n{}\n\nOtevřít teď sešit Google Colab pro trénování hlasu (v prohlížeči, zdarma)?")
                .format(f)) == QtWidgets.QMessageBox.Yes:
            import webbrowser

            webbrowser.open(COLAB_URL)

    def reject(self):
        if self.rec is not None:
            self.rec.stop()
            self.rec = None
        super().reject()


def show_training_help(parent):
    from guides import GUIDES
    from qt_common import guide_view

    d = QtWidgets.QDialog(parent)
    d.setWindowTitle(tr("Vlastní hlas – jak natrénovat"))
    d.resize(760, 560)
    lay = QtWidgets.QVBoxLayout(d)
    lay.addWidget(guide_view(GUIDES.get("vlastni_hlas", "")))
    b = QtWidgets.QPushButton(tr("Zavřít"))
    b.clicked.connect(d.accept)
    lay.addWidget(b, 0, Qt.AlignRight)
    d.exec()


def import_voice_dialog(parent) -> bool:
    f, _ = QtWidgets.QFileDialog.getOpenFileName(parent, tr("Importovat hlas Piper"), str(Path.home()),
                                                 tr("Hlas Piper (*.onnx)"))
    if not f:
        return False
    name, ok = QtWidgets.QInputDialog.getText(parent, tr("Název hlasu"), tr("Jak se má hlas jmenovat?"),
                                              text=Path(f).stem.split(".")[0])
    if not ok:
        return False
    try:
        vs.import_voice(f, name)
    except vs.StudioError as e:
        QtWidgets.QMessageBox.warning(parent, tr("Import hlasu"), str(e))
        return False
    QtWidgets.QMessageBox.information(parent, tr("Import hlasu"), tr(
        "Hlas „{}“ je připravený ✓\n\nNajdete ho ve čtečce (Čtení nahlas → hlas) i v audioknize. Funguje bez internetu.")
        .format(name))
    return True


class LocalTrainDialog(QtWidgets.QDialog):
    """Trénink hlasu v tomto počítači (WSL + grafika NVIDIA) – bez Colabu, bez limitů a odpojování."""

    def __init__(self, parent=None, name: str = ""):
        import voice_train_local as vt

        super().__init__(parent)
        self.vt = vt
        self.setWindowTitle(tr("Trénovat hlas v tomto počítači (NVIDIA)"))
        self.resize(640, 420)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(label(tr(
            "Hlas se dotrénuje z Jirky na vaší grafice NVIDIA (stačí GeForce s 6–8 GB, např. RTX 3050) ve WSL – "
            "Linuxu zabudovaném ve Windows. Trénink běží v samostatném okně, můžete ho kdykoli zavřít (Ctrl+C) "
            "a později pokračovat. Ukázku hlasu si poslechnete kdykoli během tréninku."), "Hint"))
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel(tr("Hlas:")))
        self.name = QtWidgets.QComboBox()
        names = sorted(p.name for p in vs.voices_root().iterdir() if p.is_dir() and (p / "wavs").is_dir())
        self.name.addItems(names or [vs.safe(name or "muj_hlas")])
        if name:
            self.name.setCurrentText(vs.safe(name))
        self.name.currentTextChanged.connect(lambda _t: self.refresh())
        top.addWidget(self.name, 1)
        lay.addLayout(top)
        self.info = label("", "Hint")
        lay.addWidget(self.info)
        grid = QtWidgets.QGridLayout()
        self.b_run = QtWidgets.QPushButton(tr("▶ Spustit / pokračovat v tréninku"))
        self.b_run.clicked.connect(lambda: self.start("trenovat.bat", fresh_zip=True))
        self.b_sample = QtWidgets.QPushButton(tr("🔊 Ukázka z průběhu"))
        self.b_sample.setToolTip(tr("Vytvoří hlas z dosavadního tréninku (trénink může dál běžet), pak ho načtěte."))
        self.b_sample.clicked.connect(lambda: self.start("ukazka.bat"))
        self.b_load = QtWidgets.QPushButton(tr("📥 Načíst natrénovaný hlas"))
        self.b_load.clicked.connect(self.load)
        self.b_again = QtWidgets.QPushButton(tr("🔁 Začít znovu od Jirky"))
        self.b_again.clicked.connect(self.again)
        self.b_folder = QtWidgets.QPushButton(tr("📂 Otevřít složku"))
        self.b_folder.clicked.connect(lambda: QtGui.QDesktopServices.openUrl(
            QtCore.QUrl.fromLocalFile(str(self.vt.train_dir(self.name.currentText())))))
        b_help = QtWidgets.QPushButton(tr("📘 Návod"))
        b_help.clicked.connect(lambda: show_training_help(self))
        for i, b in enumerate((self.b_run, self.b_sample, self.b_load, self.b_again, self.b_folder, b_help)):
            grid.addWidget(b, i // 2, i % 2)
        lay.addLayout(grid)
        lay.addStretch(1)
        close = QtWidgets.QPushButton(tr("Zavřít"))
        close.clicked.connect(self.accept)
        lay.addWidget(close, 0, Qt.AlignRight)
        self.timer = QtCore.QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(5000)
        self.refresh()

    def _dir(self) -> Path:
        return self.vt.train_dir(self.name.currentText())

    def refresh(self):
        vt = self.vt
        parts = []
        if not vt.wsl_available():
            parts.append(tr("⚠ WSL není nainstalované. Spusťte příkazový řádek jako správce, zadejte  wsl --install  "
                            "a restartujte počítač (podrobně v Návodu)."))
        ds = vs.Dataset(self.name.currentText())
        n = len(ds.recorded())
        parts.append(tr("Nahraných vět: {}").format(n) + ("" if n >= 300 else tr(" (doporučeno aspoň 300)")))
        st = vt.status(self._dir())
        if st["epoch"]:
            parts.append(tr("Trénink: epocha {} z {}").format(st["epoch"], st["epochs"]))
        if st["voice"] is not None:
            parts.append(tr("Připravený hlas: {}").format(st["voice"].name))
        self.info.setText("\n".join(parts))
        for b in (self.b_run, self.b_sample, self.b_again):
            b.setEnabled(vt.wsl_available() and n >= 50)
        self.b_load.setEnabled(st["voice"] is not None)

    def start(self, which: str, fresh_zip: bool = False):
        try:
            ds = vs.Dataset(self.name.currentText())
            d = self.vt.prepare(ds) if fresh_zip or not (self._dir() / self.vt.SCRIPT).is_file() else self._dir()
            self.vt.write_bats(d, ds.name)
            self.vt.launch(d, which)
        except (vs.StudioError, OSError) as e:
            QtWidgets.QMessageBox.warning(self, tr("Trénink hlasu"), str(e))
            return
        self.info.setText(self.info.text() + "\n" + tr("Otevřelo se okno s tréninkem – první spuštění instaluje "
                                                       "(asi 15 minut, stáhne se i Jirka 849 MB)."))

    def again(self):
        if QtWidgets.QMessageBox.question(self, tr("Začít znovu"), tr(
                "Smazat dosavadní průběh tréninku a začít znovu od Jirky?\n(Nahrávky zůstanou.)")) \
                == QtWidgets.QMessageBox.Yes:
            self.start("znovu_od_jirky.bat", fresh_zip=True)

    def load(self):
        try:
            dst = self.vt.load_voice(self._dir())
        except vs.StudioError as e:
            QtWidgets.QMessageBox.warning(self, tr("Načíst hlas"), str(e))
            return
        QtWidgets.QMessageBox.information(self, tr("Načíst hlas"), tr(
            "Hlas „{}“ je připravený ✓\n\nNajdete ho ve čtečce (Čtení nahlas → hlas) i v audioknize. "
            "Po dalším tréninku ho načtěte znovu – nahradí se.").format(dst.stem))
