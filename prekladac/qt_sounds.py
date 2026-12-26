"""🔉 Zvuky na pozadí (✂ střih filmu i hotová audiokniha): zvuky vybrané kapitoly a hudba celého díla.

Knihovna je otevřená – vlastní zvuky se přidají tlačítkem nebo prostým zkopírováním do složky „vlastní“."""
from __future__ import annotations

from pathlib import Path

from PySide6 import QtCore, QtWidgets

import film
import sounds
from i18n import tr
from qt_common import label, run_bg

AI_SERVICES = {"Claude": "claude", "Google Gemini": "gemini", "OpenAI-kompatibilní": "openai",
               "Ollama (v počítači)": "ollama", "llama.cpp (v počítači)": "llamacpp"}


def _open(path):
    from qt_media import _open_path

    _open_path(path)


def _player():
    """Přehrávač WAV přímo v programu (Windows) – bez otevírání jiné aplikace."""
    from tts_win import WavPlayer

    return WavPlayer()


def wav_seconds(path) -> float:
    import wave

    try:
        with wave.open(str(path), "rb") as w:
            return w.getnframes() / float(w.getframerate() or 1)
    except Exception:  # noqa: BLE001
        return 0.0


def preview_wav(ffmpeg: str, key: str) -> Path:
    """Zvuk k poslechu jako WAV (vlastní MP3/OGG… se převede do dočasného souboru)."""
    path = Path(sounds.sound_path(ffmpeg, key))
    if path.suffix.lower() == ".wav":
        return path
    import subprocess

    out = sounds.sounds_dir() / "náhled-poslech.wav"
    out.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run([ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(path), "-t", "60",
                        "-ac", "2", "-ar", "44100", "-c:a", "pcm_s16le", str(out)],
                       capture_output=True, creationflags=film._NO_WINDOW)
    if r.returncode or not out.is_file():
        raise RuntimeError("Zvuk se nepodařilo připravit k poslechu: " + r.stderr.decode("utf-8", "replace")[-300:])
    return out


class SoundBox(QtWidgets.QGroupBox):
    """on_change("items") = změnily se zvuky kapitoly, on_change("music") = hudba celého díla."""

    def __init__(self, on_change, music_hint: str = "", own: bool = True, on_suggest=None, ribbon: bool = False):
        """own=False (audiokniha): jen vestavěné zvuky, aby zněly jednotně, a bez hudby celého díla;
        on_suggest(all_chapters) = 🤖 AI navrhne zvuky podle textu kapitoly."""
        super().__init__(tr("🔉 Zvuky na pozadí"))
        self.on_change = on_change
        self.own = own
        self._items: list[dict] = []
        self._loading = False
        g = QtWidgets.QGridLayout(self)
        g.setVerticalSpacing(4)
        hint = label(tr("Déšť, vítr, kroky, hrom… pod vybranou kapitolu. Vestavěné zvuky vyrobí program sám, "
                        "vlastní (MP3, WAV, OGG…) přidáte tlačítkem 🎵 nebo do složky zvuků.") if own else
                     tr("Déšť, vítr, kroky, hrom… pod vybranou kapitolu – jen vestavěné zvuky, aby audiokniha "
                        "zněla jednotně. 🤖 AI najde v textu jen místa, kde se zvuk opravdu hodí."), "Hint")
        g.addWidget(hint, 0, 0, 1, 4)
        self.list = QtWidgets.QListWidget()
        self.list.setMaximumHeight(64)
        g.addWidget(self.list, 1, 0, 1, 4)

        self.sound = QtWidgets.QComboBox()
        self.sound.setToolTip(tr("Zvuk z knihovny"))
        self.start = QtWidgets.QDoubleSpinBox()
        self.start.setRange(0, 36000)
        self.start.setSuffix(" s")
        self.start.setToolTip(tr("Od které sekundy kapitoly zvuk hraje"))
        self.dur = QtWidgets.QDoubleSpinBox()
        self.dur.setRange(0, 36000)
        self.dur.setSuffix(" s")
        self.dur.setSpecialValueText(tr("do konce"))
        self.dur.setToolTip(tr("Jak dlouho zvuk hraje (0 = do konce kapitoly)"))
        self.vol = QtWidgets.QSpinBox()
        self.vol.setRange(1, 200)
        self.vol.setValue(30)
        self.vol.setSingleStep(5)
        self.vol.setSuffix(" %")
        self.vol.setToolTip(tr("Hlasitost zvuku – aby nepřehlušil hlas, stačí obvykle 20–40 %"))
        row = QtWidgets.QHBoxLayout()
        for w in (self.sound, QtWidgets.QLabel(tr("od:")), self.start, QtWidgets.QLabel(tr("na:")), self.dur,
                  self.vol):
            row.addWidget(w)
        row.addStretch(1)
        g.addLayout(row, 2, 0, 1, 4)

        brow = QtWidgets.QHBoxLayout()
        self.b_add = QtWidgets.QPushButton(tr("➕ Přidat zvuk"))
        self.b_add.clicked.connect(self.add)
        self.b_del = QtWidgets.QPushButton(tr("🗑 Odebrat"))
        self.b_del.clicked.connect(self.remove)
        self.b_listen = QtWidgets.QPushButton(tr("▶ Poslech"))
        self.b_listen.setToolTip(tr("Přehraje vybraný zvuk (déšť, hrom, kroky…) přímo v programu; "
                                    "dalším kliknutím se zastaví"))
        self._play = None  # přehrávač, když zrovna hraje
        self._play_timer = QtCore.QTimer(self)
        self._play_timer.setSingleShot(True)
        self._play_timer.timeout.connect(self._played)
        self.b_listen.clicked.connect(self.listen)
        self.b_own = QtWidgets.QPushButton(tr("🎵 Vlastní zvuk…"))
        self.b_own.setToolTip(tr("Přidá do knihovny vlastní zvuk nebo hudbu (MP3, WAV, OGG, FLAC, M4A)"))
        self.b_own.clicked.connect(self.choose_own)
        self.b_dir = QtWidgets.QPushButton(tr("📂 Složka zvuků"))
        self.b_dir.setToolTip(tr("Otevře složku vlastních zvuků – co do ní nakopírujete, objeví se v nabídce"))
        self.b_dir.clicked.connect(lambda: _open(sounds.own_dir()))
        self.b_ai = QtWidgets.QPushButton(tr("🤖 Navrhnout podle textu"))
        self.b_ai.setToolTip(tr("AI přečte kapitolu v okně knihy a dá zvuk jen tam, kde ho text popisuje (déšť, bouřka, "
                                "cval…) – nejvýš pár zvuků, ruční zvuky zůstanou"))
        menu = QtWidgets.QMenu(self.b_ai)
        menu.addAction(tr("Pro vybranou kapitolu"), lambda: on_suggest and on_suggest(False))
        menu.addAction(tr("Pro všechny kapitoly"), lambda: on_suggest and on_suggest(True))
        self.b_ai.setMenu(menu)
        self.b_ai.setVisible(on_suggest is not None)
        self.ai_service = QtWidgets.QComboBox()  # kterou AI se zvuky navrhnou (bez klíče Claude třeba Ollama)
        self.ai_service.setToolTip(tr("Kterou AI se zvuky navrhnou – Ollama běží v počítači zdarma, Gemini má "
                                      "bezplatný limit; klíče se zadávají v Nastavení"))
        for text, key in AI_SERVICES.items():
            self.ai_service.addItem(tr(text), key)
        self.ai_service.setVisible(on_suggest is not None)
        self.b_own.setVisible(own)
        self.b_dir.setVisible(own)
        for b in (self.b_add, self.b_del, self.b_listen, self.b_ai, self.b_own, self.b_dir):
            brow.addWidget(b)
            if b is self.b_ai:
                brow.addWidget(self.ai_service)
        brow.addStretch(1)
        g.addLayout(brow, 3, 0, 1, 4)

        mrow = QtWidgets.QHBoxLayout()
        mrow.addWidget(QtWidgets.QLabel(tr("Hudba celého díla:")))
        self.music = QtWidgets.QComboBox()
        self.music.setToolTip(music_hint or tr("Hraje pod celým dílem dokola, na konci se ztlumí"))
        self.music_vol = QtWidgets.QSpinBox()
        self.music_vol.setRange(1, 200)
        self.music_vol.setValue(15)
        self.music_vol.setSingleStep(5)
        self.music_vol.setSuffix(" %")
        self.duck = QtWidgets.QCheckBox(tr("ztišit, když se mluví"))
        self.duck.setChecked(True)
        for w in (self.music, self.music_vol, self.duck):
            mrow.addWidget(w)
        if not own:
            for k in range(mrow.count()):
                if mrow.itemAt(k).widget():
                    mrow.itemAt(k).widget().hide()
        mrow.addStretch(1)
        g.addLayout(mrow, 4, 0, 1, 4)
        self.ribbon_groups = []
        if ribbon:  # ovládání do karty pásu „🔉 Zvuky na pozadí“, tady zůstane jen seznam zvuků kapitoly
            import qt_ribbon as rb

            self.setTitle(tr("Zvuky vybrané kapitoly"))
            hint.setText(tr("Zvuky přidáte v kartě 🔉 Zvuky nahoře."))
            for lay in (row, brow):  # popisky „od:“, „na:“ zůstaly v prázdných řádcích
                for k in range(lay.count()):
                    w = lay.itemAt(k).widget()
                    if isinstance(w, QtWidgets.QLabel):
                        w.hide()
            self.sound.setMaximumWidth(170)
            self.list.setMaximumHeight(16777215)
            g.setRowStretch(1, 1)
            self.ribbon_groups = [
                rb.group(tr("Zvuk"), [tr("Zvuk:"), self.sound, tr("Hlasitost:"), self.vol],
                         [tr("Od:"), self.start, tr("Délka:"), self.dur]),
                rb.group(tr("Úpravy"), [self.b_add, self.b_listen], [self.b_del, None]),
                rb.group(tr("AI"), [self.b_ai], [self.ai_service])]
            self.b_ai.setText(tr("🤖 Navrhnout AI"))
            for w in (self.start, self.dur):
                w.setMaximumWidth(110)
        self.music.currentIndexChanged.connect(lambda *_: self._music_changed())
        self.music_vol.valueChanged.connect(lambda *_: self._music_changed())
        self.duck.toggled.connect(lambda *_: self._music_changed())
        self.fill_library()

    # ------------------------------------------------------------ knihovna
    def set_ai_service(self, key: str):
        self.ai_service.setCurrentIndex(max(0, self.ai_service.findData(key or "claude")))

    def fill_library(self, select: str = ""):
        lib = sounds.library() if self.own else {k: v[0] for k, v in sounds.BUILTIN.items()}
        cur, mus = select or self.sound.currentData(), self.music.currentData()
        self._loading = True
        self.sound.clear()
        self.music.clear()
        self.music.addItem(tr("— bez hudby —"), "")
        for key, name in lib.items():
            self.sound.addItem(tr(name) if not key.startswith("own:") else name, key)
            self.music.addItem(tr(name) if not key.startswith("own:") else name, key)
        self.sound.setCurrentIndex(max(0, self.sound.findData(cur)))
        self.music.setCurrentIndex(max(0, self.music.findData(mus)))
        self._loading = False

    def choose_own(self):
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, tr("Vlastní zvuk"), "", tr("Zvuk") + " (" + " ".join("*" + e for e in sounds.AUDIO_EXT) + ")")
        key = ""
        for p in paths:
            try:
                key = sounds.add_own(p)
            except OSError as e:
                QtWidgets.QMessageBox.warning(self, tr("Vlastní zvuk"), str(e))
        if key:
            self.fill_library(key)

    def listen(self, ask: bool = True):
        """▶ Poslech: vybraný zvuk (déšť, hrom…) samostatně v přehrávači. Vestavěné zvuky vyrobí FFmpeg –
        když chybí, nabídne stažení (dřív tlačítko jen mlčelo)."""
        if self._play is not None:  # ■ Zastavit
            self.stop_listen()
            return
        key = self.sound.currentData()
        if not key:
            return
        ff = film.ffmpeg_exe()
        if not ff:
            if not ask or QtWidgets.QMessageBox.question(self, tr("Poslech zvuku"), tr(
                    "Zvuky se vyrábějí programem FFmpeg – stáhnout ho teď (jednou, asi 100–150 MB)?")) \
                    != QtWidgets.QMessageBox.Yes:
                return
            self.b_listen.setEnabled(False)

            def got(ff2, err):
                self.b_listen.setEnabled(True)
                if err:
                    QtWidgets.QMessageBox.warning(self, tr("Zvuk"), str(err))
                else:
                    self.listen(ask=False)

            run_bg(lambda: film.download_ffmpeg(lambda m: None), got, owner=self)
            return
        self.b_listen.setEnabled(False)

        def done(path, err):
            self.b_listen.setEnabled(True)
            if err:
                QtWidgets.QMessageBox.warning(self, tr("Zvuk"), str(err))
            else:
                self.play_file(path)

        run_bg(lambda: preview_wav(ff, key), done, owner=self)

    def play_file(self, path):
        """Zahraje WAV přímo v programu; tlačítko se změní na ■ Zastavit a po dohrání zpět."""
        try:
            player = _player()
            player.play(str(path))
        except Exception:  # noqa: BLE001 – přehrávání v programu nejde (jiný systém) → jiná aplikace
            _open(path)
            return
        self._play = player
        self.b_listen.setText(tr("■ Zastavit"))
        self._play_timer.start(int(max(1.0, wav_seconds(path)) * 1000) + 300)

    def hideEvent(self, e):  # zavření okna nebo přepnutí karty → zvuk nehraje dál
        if self._play is not None:
            self.stop_listen()
        super().hideEvent(e)

    def stop_listen(self):
        p, self._play = self._play, None
        self._play_timer.stop()
        if p is not None:
            try:
                p.stop()
            except Exception:  # noqa: BLE001
                pass
        self.b_listen.setText(tr("▶ Poslech"))

    def _played(self):
        self._play = None
        self.b_listen.setText(tr("▶ Poslech"))

    # ------------------------------------------------------------ zvuky kapitoly
    def set_items(self, items, seconds: float = 0.0):
        self._items = [it for it in sounds.clean_items(items) if self.own or it["key"] in sounds.BUILTIN]
        if seconds:
            self.start.setMaximum(max(0.0, seconds - 0.5))
            self.dur.setMaximum(seconds)
        self._fill()

    def items(self) -> list[dict]:
        return [dict(it) for it in self._items]

    def _fill(self):
        self.list.clear()
        lib = sounds.library()
        for it in self._items:
            name = lib.get(it["key"], it["key"])
            name = name if it["key"].startswith("own:") else tr(name)
            when = (tr("od {} s").format(sounds._n(it["start"])) + ", "
                    + (tr("{} s").format(sounds._n(it["dur"])) if it["dur"] else tr("do konce")))
            self.list.addItem(("🤖 " if it.get("ai") else "") + f"{name} – {when}, {it['vol']} %"
                              + (" ⟳" if it["loop"] else ""))

    def add(self):
        key = self.sound.currentData()
        if not key:
            return
        self._items.append({"key": key, "start": self.start.value(), "dur": self.dur.value(),
                            "vol": self.vol.value(), "loop": sounds.is_loop(key)})
        self._fill()
        self.on_change("items")

    def remove(self):
        r = self.list.currentRow()
        if 0 <= r < len(self._items):
            self._items.pop(r)
            self._fill()
            self.on_change("items")

    # ------------------------------------------------------------ hudba
    def music_opts(self) -> dict:
        key = (self.music.currentData() or "") if self.own else ""
        return {"music": key, "music_vol": self.music_vol.value(), "duck": self.duck.isChecked()} if key else {}

    def set_music_opts(self, opts: dict):
        self._loading = True
        key = opts.get("music") or ""
        if key and self.music.findData(key) < 0:  # vlastní soubor mezitím zmizel
            key = ""
        self.music.setCurrentIndex(max(0, self.music.findData(key)))
        self.music_vol.setValue(int(opts.get("music_vol") or 15))
        self.duck.setChecked(bool(opts.get("duck", True)))
        self._loading = False

    def _music_changed(self):
        if not self._loading:
            self.on_change("music")
