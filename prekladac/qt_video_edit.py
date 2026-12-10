"""✂ Hotový film → Střih a úpravy: ovládání pro vybranou kapitolu (oříznutí, přechod, filtr, text, hlasitost),
náhled a další jazykové stopy. Úpravy se ukládají do strih.json ve složce filmu a použijí se při „Uložit jako…“."""
from __future__ import annotations

import tempfile
from pathlib import Path

from PySide6 import QtWidgets

import film
import media
import video_edit as ve
from i18n import tr
from qt_common import bridge, label, run_bg


def _spin(maximum: float, step: float = 0.5, suffix: str = " s", decimals: int = 1) -> QtWidgets.QDoubleSpinBox:
    s = QtWidgets.QDoubleSpinBox()
    s.setRange(0, maximum)
    s.setSingleStep(step)
    s.setDecimals(decimals)
    s.setSuffix(suffix)
    return s


class EditBox(QtWidgets.QWidget):
    """Úpravy kapitol a jazyky pro MediaPanel(kind="video")."""

    def __init__(self, panel):
        super().__init__()
        self.panel = panel
        self.edits: dict[str, ve.ClipEdit] = {}     # název souboru → úpravy
        self.langs: list[ve.LangTrack] = []
        self._loading = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)

        box = QtWidgets.QGroupBox(tr("✂ Střih a úpravy vybrané kapitoly"))
        g = QtWidgets.QGridLayout(box)
        g.setVerticalSpacing(4)
        self.cut_start, self.cut_end = _spin(3600), _spin(3600)
        self.cut_start.setToolTip(tr("Kolik sekund odstřihnout ze začátku kapitoly"))
        self.cut_end.setToolTip(tr("Kolik sekund odstřihnout z konce kapitoly"))
        g.addWidget(QtWidgets.QLabel(tr("Oříznout začátek:")), 0, 0)
        g.addWidget(self.cut_start, 0, 1)
        g.addWidget(QtWidgets.QLabel(tr("konec:")), 0, 2)
        g.addWidget(self.cut_end, 0, 3)

        self.transition = QtWidgets.QComboBox()
        for key, desc in ve.TRANSITIONS.items():
            self.transition.addItem(tr(desc), key)
        self.transition.setToolTip(tr("Jak se tato kapitola prolne s další"))
        self.trans_dur = _spin(5, 0.25, decimals=2)
        self.trans_dur.setMinimum(0.25)
        g.addWidget(QtWidgets.QLabel(tr("Přechod do další:")), 1, 0)
        g.addWidget(self.transition, 1, 1)
        g.addWidget(QtWidgets.QLabel(tr("délka:")), 1, 2)
        g.addWidget(self.trans_dur, 1, 3)

        self.filter = QtWidgets.QComboBox()
        for key, (desc, _fx) in ve.FILTERS.items():
            self.filter.addItem(tr(desc), key)
        self.volume = QtWidgets.QSpinBox()
        self.volume.setRange(0, 300)
        self.volume.setSingleStep(10)
        self.volume.setSuffix(" %")
        self.volume.setToolTip(tr("Hlasitost zvuku kapitoly (0 % = ztlumit)"))
        g.addWidget(QtWidgets.QLabel(tr("Filtr obrazu:")), 2, 0)
        g.addWidget(self.filter, 2, 1)
        g.addWidget(QtWidgets.QLabel(tr("hlasitost:")), 2, 2)
        g.addWidget(self.volume, 2, 3)

        self.text = QtWidgets.QLineEdit()
        self.text.setPlaceholderText(tr("Text v obraze (např. název kapitoly, místo, datum) – nepovinné"))
        g.addWidget(QtWidgets.QLabel(tr("Text:")), 3, 0)
        g.addWidget(self.text, 3, 1, 1, 3)
        trow = QtWidgets.QHBoxLayout()
        self.text_pos = QtWidgets.QComboBox()
        for key, desc in ve.TEXT_POSITIONS.items():
            self.text_pos.addItem(tr(desc), key)
        self.text_start, self.text_dur = _spin(3600), _spin(3600)
        self.text_dur.setMinimum(0.5)
        for w in (QtWidgets.QLabel(tr("pozice:")), self.text_pos, QtWidgets.QLabel(tr("od:")), self.text_start,
                  QtWidgets.QLabel(tr("na:")), self.text_dur):
            trow.addWidget(w)
        trow.addStretch(1)
        g.addLayout(trow, 4, 1, 1, 3)
        g.setColumnStretch(1, 1)

        brow = QtWidgets.QHBoxLayout()
        self.b_preview = QtWidgets.QPushButton(tr("▶ Náhled úprav"))
        self.b_preview.setToolTip(tr("Rychle vytvoří a přehraje tuto kapitolu s úpravami (i s přechodem do další) "
                                     "v nízkém rozlišení"))
        self.b_preview.clicked.connect(self.preview)
        self.b_all = QtWidgets.QPushButton(tr("📋 Přechod a filtr všem"))
        self.b_all.setToolTip(tr("Použije přechod, jeho délku a filtr této kapitoly i u všech ostatních"))
        self.b_all.clicked.connect(self.apply_to_all)
        self.b_reset = QtWidgets.QPushButton(tr("↺ Bez úprav"))
        self.b_reset.setToolTip(tr("Zruší úpravy vybrané kapitoly"))
        self.b_reset.clicked.connect(self.reset)
        for b in (self.b_preview, self.b_all, self.b_reset):
            brow.addWidget(b)
        brow.addStretch(1)
        g.addLayout(brow, 5, 0, 1, 4)
        self.fade_ends = QtWidgets.QCheckBox(tr("film začne z černé a skončí do černé (i zvuk)"))
        self.fade_ends.toggled.connect(lambda *_: self._changed())
        g.addWidget(self.fade_ends, 6, 0, 1, 4)
        lay.addWidget(box)

        from qt_sounds import SoundBox

        self.sounds = SoundBox(self._sounds_changed, tr("Hraje pod celým filmem dokola, na konci se ztlumí"))
        lay.addWidget(self.sounds)

        lbox = QtWidgets.QGroupBox(tr("🌐 Jazykové stopy"))
        lg = QtWidgets.QGridLayout(lbox)
        lg.addWidget(label(tr("Přidejte stejný film v jiném jazyce (složku se stejnými kapitolami, např. vytvořenou "
                              "z přeložené knihy) – do filmu se přidá jeho zvuk a titulky jako další stopy, mezi "
                              "kterými se v přehrávači přepíná."), "Hint"), 0, 0, 1, 3)
        lg.addWidget(QtWidgets.QLabel(tr("Jazyk tohoto filmu:")), 1, 0)
        self.main_lang = QtWidgets.QComboBox()
        for code, name in ve.LANGUAGES.items():
            self.main_lang.addItem(tr(name), code)
        self.main_lang.currentIndexChanged.connect(lambda *_: self._changed())
        lg.addWidget(self.main_lang, 1, 1)
        self.lang_list = QtWidgets.QListWidget()
        self.lang_list.setMaximumHeight(80)
        lg.addWidget(self.lang_list, 2, 0, 1, 3)
        lrow = QtWidgets.QHBoxLayout()
        self.b_lang_add = QtWidgets.QPushButton(tr("➕ Přidat jazyk z jiné složky…"))
        self.b_lang_add.clicked.connect(self.choose_language)
        self.b_lang_del = QtWidgets.QPushButton(tr("🗑 Odebrat jazyk"))
        self.b_lang_del.clicked.connect(self.remove_language)
        lrow.addWidget(self.b_lang_add)
        lrow.addWidget(self.b_lang_del)
        lrow.addStretch(1)
        lg.addLayout(lrow, 3, 0, 1, 3)
        lg.setColumnStretch(2, 1)
        lay.addWidget(lbox)

        for w in (self.cut_start, self.cut_end, self.trans_dur, self.text_start, self.text_dur):
            w.valueChanged.connect(lambda *_: self._changed())
        self.volume.valueChanged.connect(lambda *_: self._changed())
        for w in (self.transition, self.filter, self.text_pos):
            w.currentIndexChanged.connect(lambda *_: self._changed())
        self.text.textChanged.connect(lambda *_: self._changed())
        self.set_enabled(False)

    # ------------------------------------------------------------ data
    def track(self) -> media.Track | None:
        r = self.panel.row()
        return self.panel.tracks[r] if 0 <= r < len(self.panel.tracks) else None

    def edit_for(self, t: media.Track) -> ve.ClipEdit:
        return self.edits.get(t.path.name) or ve.ClipEdit()

    def edit_list(self) -> list[ve.ClipEdit]:
        return [self.edit_for(t) for t in self.panel.tracks]

    def has_edits(self) -> bool:
        return (any(not e.is_empty() for e in self.edit_list()) or bool(self.langs)
                or self.fade_ends.isChecked() or bool(self.sounds.music_opts()))

    def music_kw(self) -> dict:
        """Hudba celého filmu pro ve.export_edited."""
        return self.sounds.music_opts()

    def main_language(self) -> str:
        return self.main_lang.currentData()

    def load(self, folder: Path):
        clips, langs, opts = ve.load_edits(folder)
        self.edits = {k: ve.ClipEdit.from_dict(v) for k, v in clips.items()}
        self.langs = []
        ff = film.ffmpeg_exe()
        for d in langs:
            try:
                self.langs.append(ve.load_language(ff, Path(d["folder"]), d.get("lang", "eng"), d.get("audio", True),
                                                   d.get("subs", True)))
            except (media.MediaError, OSError, KeyError):
                continue
        self._loading = True
        self.fade_ends.setChecked(bool(opts.get("fade_ends")))
        i = self.main_lang.findData(opts.get("main_lang", "cze"))
        self.main_lang.setCurrentIndex(max(0, i))
        self.sounds.fill_library()
        self.sounds.set_music_opts(opts)
        self._loading = False
        self._fill_langs()
        self.show_track()

    def save(self, folder: Path | None = None, names: dict[str, str] | None = None):
        """Úpravy do strih.json; names = přejmenování souborů (starý název → nový) po Uložit změny."""
        folder = folder or self.panel.folder
        if not folder:
            return
        if names is not None:
            self.edits = {names[k]: v for k, v in self.edits.items() if k in names}
        clips = {k: v.to_dict() for k, v in self.edits.items()}
        try:
            ve.save_edits(folder, clips, [lt.to_dict() for lt in self.langs],
                          {"fade_ends": self.fade_ends.isChecked(),
                           "main_lang": self.main_language() if self.main_language() != "cze" else "",
                           **self.sounds.music_opts()})
        except OSError:
            pass

    # ------------------------------------------------------------ ovládání
    def set_enabled(self, on: bool):
        for w in self.findChildren(QtWidgets.QWidget):
            if isinstance(w, (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox, QtWidgets.QLineEdit,
                              QtWidgets.QAbstractButton, QtWidgets.QListWidget)):
                w.setEnabled(on)

    def show_track(self):
        t = self.track()
        self.set_enabled(t is not None and not self.panel.busy)
        if t is None:
            return
        e = self.edit_for(t)
        self._loading = True
        mx = max(0.0, t.seconds - 0.5) if t.seconds else 3600
        for s in (self.cut_start, self.cut_end, self.text_start):
            s.setMaximum(mx)
        self.cut_start.setValue(e.cut_start)
        self.cut_end.setValue(e.cut_end)
        self.transition.setCurrentIndex(self.transition.findData(e.transition))
        self.trans_dur.setValue(e.trans_dur)
        self.filter.setCurrentIndex(self.filter.findData(e.filter))
        self.volume.setValue(e.volume)
        self.text.setText(e.text)
        self.text_pos.setCurrentIndex(self.text_pos.findData(e.text_pos))
        self.text_start.setValue(e.text_start)
        self.text_dur.setValue(e.text_dur)
        self.sounds.set_items(e.sounds, t.seconds)
        last = self.panel.row() == len(self.panel.tracks) - 1
        self.transition.setEnabled(not last and not self.panel.busy)
        self.trans_dur.setEnabled(not last and not self.panel.busy)
        self._loading = False

    def _changed(self):
        if self._loading:
            return
        t = self.track()
        if t is not None:
            self.edits[t.path.name] = ve.ClipEdit(
                cut_start=self.cut_start.value(), cut_end=self.cut_end.value(),
                transition=self.transition.currentData(), trans_dur=self.trans_dur.value(),
                filter=self.filter.currentData(), volume=self.volume.value(), text=self.text.text(),
                text_pos=self.text_pos.currentData(), text_start=self.text_start.value(),
                text_dur=self.text_dur.value(), sounds=self.sounds.items())
            self.panel.refresh_edit_column()
        self.save()

    def _sounds_changed(self, what: str):
        if self._loading:
            return
        if what == "items":
            self._changed()
        else:
            self.save()

    def apply_to_all(self):
        t = self.track()
        if t is None:
            return
        src = self.edit_for(t)
        for o in self.panel.tracks:
            e = self.edit_for(o)
            e = ve.ClipEdit.from_dict({**e.to_dict(), "transition": src.transition, "trans_dur": src.trans_dur,
                                       "filter": src.filter})
            self.edits[o.path.name] = e
        self.panel.refresh_edit_column()
        self.save()

    def reset(self):
        t = self.track()
        if t is not None:
            self.edits.pop(t.path.name, None)
            self.show_track()
            self.panel.refresh_edit_column()
            self.save()

    # ------------------------------------------------------------ jazyky
    def _fill_langs(self):
        self.lang_list.clear()
        for lt in self.langs:
            what = (tr("zvuk + titulky") if lt.audio and lt.subs else tr("jen zvuk") if lt.audio
                    else tr("jen titulky"))
            self.lang_list.addItem(f"{tr(lt.name)} – {what} – {lt.folder.name} ({len(lt.tracks)})")

    def choose_language(self):
        start = str(self.panel.folder.parent if self.panel.folder else Path.home())
        d = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Stejný film v jiném jazyce"), start)
        if not d:
            return
        names = [tr(n) for n in ve.LANGUAGES.values()]
        used = {self.main_language()} | {lt.lang for lt in self.langs}
        default = next((i for i, c in enumerate(ve.LANGUAGES) if c not in used), 0)
        name, ok = QtWidgets.QInputDialog.getItem(self, tr("Jazyk"), tr("Jazyk filmu ve složce:"), names, default,
                                                  False)
        if not ok:
            return
        code = list(ve.LANGUAGES)[names.index(name)]
        kinds = [tr("zvuk + titulky"), tr("jen zvuk"), tr("jen titulky")]
        what, ok = QtWidgets.QInputDialog.getItem(self, tr("Jazyk"), tr("Co z filmu přidat:"), kinds, 0, False)
        if ok:
            self.add_language(Path(d), code, what != kinds[2], what != kinds[1])

    def add_language(self, folder: Path, code: str, audio: bool = True, subs: bool = True) -> bool:
        try:
            lt = ve.load_language(film.ffmpeg_exe(), folder, code, audio, subs)
        except (media.MediaError, OSError) as e:
            QtWidgets.QMessageBox.warning(self, tr("Jazyk"), str(e))
            return False
        n, m = len(lt.tracks), len(self.panel.tracks)
        if n != m:
            self.panel.log.appendPlainText(tr("⚠ Film v jiném jazyce má {} kapitol, tento {} – kapitoly se párují "
                                              "podle čísla na začátku názvu souboru.").format(n, m))
        self.langs = [x for x in self.langs if x.lang != code] + [lt]
        self._fill_langs()
        self.save()
        return True

    def remove_language(self):
        r = self.lang_list.currentRow()
        if 0 <= r < len(self.langs):
            self.langs.pop(r)
            self._fill_langs()
            self.save()

    # ------------------------------------------------------------ náhled
    def preview(self):
        r = self.panel.row()
        if not (0 <= r < len(self.panel.tracks)):
            return
        self.panel._ffmpeg(lambda ff: self._preview(ff, r))

    def _preview(self, ff: str, r: int):
        tracks = self.panel.tracks[r:r + 2]
        edits = [self.edit_for(t) for t in tracks]
        if edits[0].transition == "none":
            tracks, edits = tracks[:1], edits[:1]
        out = Path(tempfile.gettempdir()) / f"prekladac-nahled-{r + 1}.mp4"
        p = self.panel
        music = self.music_kw()
        p._busy(True)
        p.log.clear()
        prog = lambda f: bridge().later(lambda: p.bar.setValue(int(f * 1000)))  # noqa: E731

        def work():
            for t in tracks:
                if not t.seconds:
                    t.seconds, t.meta = media.probe(ff, t.path)
            return ve.export_edited(ff, tracks, [t.title for t in tracks], edits, out, "mp4", fast=True,
                                    main_lang=self.main_language(), book=tr("Náhled"), log=p.append, **music,
                                    progress=prog, cancel=p.cancel)

        def done(path, err):
            p._busy(False)
            if err:
                p.log.appendPlainText("✗ " + str(err))
                return
            p.log.appendPlainText(tr("▶ Náhled: {}").format(path))
            self.preview_path = path
            if getattr(self, "open_preview", True):
                from qt_media import _open_path

                _open_path(path)

        run_bg(work, done, owner=p)

