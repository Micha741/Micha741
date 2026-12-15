"""Levý panel → 🎞 Média: audioknihy a obrázkové filmy – výroba z knihy i úpravy hotových (pořadí, názvy,
odebrání, obálka, namluvit / vytvořit kapitolu znovu) a uložení do jiných formátů; komiks s bublinami (PDF, CBZ, obrázky)."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import audiobook as ab
import cast as cs
import film
import media
from i18n import tr
from qt_common import GpuLine, bridge, label, run_bg
from qt_comic import ComicPage
from qt_film import FilmPage


def _scroll(w: QtWidgets.QWidget) -> QtWidgets.QScrollArea:
    sa = QtWidgets.QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QtWidgets.QFrame.NoFrame)
    sa.setWidget(w)
    return sa


def _open_path(p: Path):
    if hasattr(os, "startfile"):
        os.startfile(str(p))
    else:
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(p)))


class MediaPanel(QtWidgets.QWidget):
    """Hotová audiokniha (kind="audio") nebo hotový film (kind="video") ve složce: úpravy a uložení jinak."""

    def __init__(self, win, kind: str):
        super().__init__()
        self.win, self.kind = win, kind
        self.audio = kind == "audio"
        self.folder: Path | None = None
        self.tracks: list[media.Track] = []
        self.removed: list[media.Track] = []
        self.cover: bytes | None = None
        self.cover_changed = False
        self.cancel = threading.Event()
        self.busy = False
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        top = QtWidgets.QHBoxLayout()
        self.b_folder = QtWidgets.QPushButton(tr("📂 Otevřít hotovou audioknihu…") if self.audio
                                              else tr("📂 Otevřít hotový film…"))
        self.b_folder.setToolTip(tr("Vyberte složku se soubory kapitol (MP3, M4B, WAV… / MP4, MKV, WebM)"))
        self.b_folder.clicked.connect(self.choose_folder)
        top.addWidget(self.b_folder)
        self.folder_label = label(tr("Zatím není otevřená žádná složka."), "Hint")
        top.addWidget(self.folder_label, 1)
        lay.addLayout(top)

        self.table = QtWidgets.QTableWidget(0, 4 if self.audio else 5)
        self.table.setHorizontalHeaderLabels(["#", tr("Název kapitoly (dvojklikem upravíte)"), tr("Délka"),
                                              tr("Soubor")] + ([] if self.audio else [tr("Úpravy")]))
        self.table.verticalHeader().setVisible(False)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QtWidgets.QHeaderView.Interactive)
        self.table.setColumnWidth(3, 160)
        if not self.audio:
            hh.setSectionResizeMode(4, QtWidgets.QHeaderView.ResizeToContents)
        self.table.setMinimumHeight(180)
        self.table.itemChanged.connect(self._title_edited)
        lay.addWidget(self.table, 1)
        row = QtWidgets.QHBoxLayout()
        self.b_play = QtWidgets.QPushButton(tr("▶ Přehrát"))
        self.b_play.clicked.connect(self.play)
        self.b_up = QtWidgets.QPushButton("⬆")
        self.b_up.setToolTip(tr("Posunout kapitolu nahoru"))
        self.b_up.clicked.connect(lambda: self.move(-1))
        self.b_down = QtWidgets.QPushButton("⬇")
        self.b_down.setToolTip(tr("Posunout kapitolu dolů"))
        self.b_down.clicked.connect(lambda: self.move(1))
        self.b_remove = QtWidgets.QPushButton(tr("🗑 Odebrat"))
        self.b_remove.setToolTip(tr("Odebere kapitolu – soubor se smaže až po Uložit změny"))
        self.b_remove.clicked.connect(self.remove)
        self.b_redo = QtWidgets.QPushButton(tr("🎙 Namluvit znovu") if self.audio else tr("🎬 Vytvořit znovu"))
        self.b_redo.setToolTip(tr("Kapitolu znovu z knihy, která je otevřená v okně knihy (třeba po opravě textu "
                                  "nebo jiným hlasem) – nahradí soubor"))
        self.b_redo.clicked.connect(self.redo)
        for b in (self.b_play, self.b_up, self.b_down, self.b_remove, self.b_redo):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.editbox = None
        if not self.audio:
            from qt_video_edit import EditBox

            self.editbox = EditBox(self)
            lay.addWidget(self.editbox)
            self.table.itemSelectionChanged.connect(self.editbox.show_track)
        self.soundbox = None
        self.sound_items: dict[str, list] = {}    # audiokniha: název souboru → zvuky na pozadí
        if self.audio:
            from qt_sounds import SoundBox

            self.soundbox = SoundBox(self._audio_sounds_changed, own=False, on_suggest=self.suggest_sounds)
            lay.addWidget(self.soundbox)
            self.table.itemSelectionChanged.connect(self._show_sounds)

        form = QtWidgets.QFormLayout()
        self.book = QtWidgets.QLineEdit()
        form.addRow(tr("Název knihy:"), self.book)
        self.author = QtWidgets.QLineEdit()
        crow = QtWidgets.QHBoxLayout()
        self.cover_view = QtWidgets.QLabel()
        self.cover_view.setFixedSize(48, 64)
        self.cover_view.setScaledContents(True)
        crow.addWidget(self.cover_view)
        b_cover = QtWidgets.QPushButton(tr("Změnit obálku…"))
        b_cover.clicked.connect(self.choose_cover)
        crow.addWidget(b_cover)
        crow.addStretch(1)
        if self.audio:
            form.addRow(tr("Autor:"), self.author)
            form.addRow(tr("Obálka:"), crow)
        else:
            self.cover_view.hide()
            b_cover.hide()
        lay.addLayout(form)
        srow = QtWidgets.QHBoxLayout()
        self.b_save = QtWidgets.QPushButton(tr("💾 Uložit změny"))
        self.b_save.setToolTip(tr("Pořadí, názvy, odebrané kapitoly" + (" a obálku" if self.audio else "")
                                  + " uloží přímo do souborů ve složce"))
        self.b_save.clicked.connect(self.save_changes)
        srow.addWidget(self.b_save)
        srow.addStretch(1)
        lay.addLayout(srow)

        ebox = QtWidgets.QGroupBox(tr("Uložit jako jiný formát"))
        eg = QtWidgets.QGridLayout(ebox)
        self.fmt = QtWidgets.QComboBox()
        for key, v in (media.AUDIO_FORMATS if self.audio else media.VIDEO_FORMATS).items():
            self.fmt.addItem(tr(v[0]), key)
        self.fmt.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.fmt.setMinimumContentsLength(24)
        eg.addWidget(QtWidgets.QLabel(tr("Formát:")), 0, 0)
        eg.addWidget(self.fmt, 0, 1, 1, 2)
        self.quality = QtWidgets.QComboBox()
        if self.audio:
            for kb in media.AUDIO_BITRATES:
                self.quality.addItem(f"{kb} kb/s" + (tr(" – doporučeno pro řeč") if kb == 96 else ""), kb)
            self.quality.setCurrentIndex(1)
        else:
            for h in media.VIDEO_HEIGHTS:
                self.quality.addItem(tr("původní rozlišení") if not h else f"{h}p", h)
        eg.addWidget(QtWidgets.QLabel(tr("Kvalita:") if self.audio else tr("Rozlišení:")), 1, 0)
        eg.addWidget(self.quality, 1, 1)
        self.single = QtWidgets.QCheckBox(tr("vše do jednoho souboru (s kapitolami)"))
        eg.addWidget(self.single, 2, 0, 1, 3)
        self.burn = QtWidgets.QCheckBox(tr("vypálit titulky do obrazu (uvidí je každý přehrávač)"))
        self.use_edits = QtWidgets.QCheckBox(tr("se zvuky na pozadí") if self.audio else
                                             tr("se střihem a úpravami (přechody, filtry, text, jazyky)"))
        self.use_edits.setChecked(True)
        if not self.audio:
            eg.addWidget(self.burn, 3, 0, 1, 3)
            eg.addWidget(self.use_edits, 5, 0, 1, 3)
        else:
            eg.addWidget(self.use_edits, 3, 0, 1, 3)
        self.fmt.currentIndexChanged.connect(self._fmt_changed)
        self.b_export = QtWidgets.QPushButton(tr("📤 Uložit jako…"))
        self.b_export.clicked.connect(self.export)
        eg.addWidget(self.b_export, 6 if not self.audio else 4, 2)
        eg.setColumnStretch(1, 1)
        lay.addWidget(ebox)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        lay.addWidget(GpuLine(self.bar))  # využití grafické karty při práci
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(90)
        lay.addWidget(self.log)
        self.out_folder: Path | None = None
        self.b_out = QtWidgets.QPushButton(tr("📂 Otevřít uloženou složku"))
        self.b_out.setVisible(False)
        self.b_out.clicked.connect(lambda: self.out_folder and _open_path(self.out_folder))
        lay.addWidget(self.b_out, 0, QtCore.Qt.AlignRight)
        self._fmt_changed()
        self._update_buttons()

    # ------------------------------------------------------------ načtení
    def choose_folder(self):
        start = str(self.folder or self.win.cfg.get("media_dir_" + self.kind) or Path.home())
        d = QtWidgets.QFileDialog.getExistingDirectory(self, self.b_folder.text().strip("📂 …"), start)
        if d:
            self.load(d)

    def load(self, folder):
        folder = Path(folder)
        ffmpeg = film.ffmpeg_exe()
        try:
            tracks = media.load_folder(folder, self.kind, ffmpeg)
        except (media.MediaError, OSError) as e:
            QtWidgets.QMessageBox.warning(self, tr("Média"), str(e))
            return
        self.folder, self.tracks, self.removed = folder, tracks, []
        self.win.cfg["media_dir_" + self.kind] = str(folder.parent)
        self.folder_label.setText(str(folder))
        first = tracks[0]
        self.book.setText(first.meta.get("album") or folder.name.replace(" – audiokniha", "").replace(" – film", ""))
        self.author.setText(first.meta.get("artist") or first.meta.get("album_artist") or "")
        self.cover = media.mp3_cover(first.path) if first.path.suffix.lower() == ".mp3" else None
        self.cover_changed = False
        self._show_cover()
        if self.editbox is not None:
            self.editbox.load(folder)
        if self.soundbox is not None:
            import video_edit as ve

            clips, _langs, opts = ve.load_edits(folder)
            self.sound_items = {k: v.get("sounds") or [] for k, v in clips.items() if v.get("sounds")}
            self.soundbox.fill_library()
            self.soundbox.set_music_opts(opts)
        self.fill()
        self.log.clear()
        if not ffmpeg:
            self.log.appendPlainText(tr("Délky kapitol se ukážou, až bude stažený FFmpeg (stáhne se sám při prvním "
                                        "uložení do jiného formátu)."))

    def _show_cover(self):
        if self.cover:
            pm = QtGui.QPixmap()
            pm.loadFromData(self.cover)
            self.cover_view.setPixmap(pm)
        else:
            self.cover_view.clear()

    def fill(self, select: int = 0):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.tracks))
        for r, t in enumerate(self.tracks):
            items = [str(r + 1), t.title, media.fmt_time(t.seconds) if t.seconds else "?", t.path.name]
            for c, text in enumerate(items):
                it = QtWidgets.QTableWidgetItem(text)
                if c != 1:
                    it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
                self.table.setItem(r, c, it)
        self.table.blockSignals(False)
        self.refresh_edit_column()
        if self.tracks:
            self.table.selectRow(min(select, len(self.tracks) - 1))
        total = sum(t.seconds for t in self.tracks)
        self.folder_label.setText(f"{self.folder} · " + tr("{} kapitol").format(len(self.tracks))
                                  + (f" · {media.fmt_time(total)}" if total else ""))
        self._update_buttons()

    def refresh_edit_column(self):
        if self.editbox is None:
            return
        self.table.blockSignals(True)
        for r, t in enumerate(self.tracks[:self.table.rowCount()]):
            it = QtWidgets.QTableWidgetItem(self.editbox.edit_for(t).summary())
            it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
            it.setToolTip(tr("✂ střih · 🎨 filtr · ▭ políčko v obraze · 💬 vlastní titulky · 🔊 hlasitost · 🔉 zvuky na pozadí · ⇢ přechod do další"))
            self.table.setItem(r, 4, it)
        self.table.blockSignals(False)

    # ------------------------------------------------------------ zvuky na pozadí audioknihy
    def _show_sounds(self):
        r = self.row()
        if self.soundbox is not None and 0 <= r < len(self.tracks):
            t = self.tracks[r]
            self.soundbox.set_items(self.sound_items.get(t.path.name, []), t.seconds)

    def _audio_sounds_changed(self, what: str):
        r = self.row()
        if what == "items" and 0 <= r < len(self.tracks):
            items = self.soundbox.items()
            name = self.tracks[r].path.name
            if items:
                self.sound_items[name] = items
            else:
                self.sound_items.pop(name, None)
        self.save_sounds()

    def suggest_sounds(self, all_chapters: bool):
        """🤖 AI navrhne zvuky podle textu kapitol knihy v okně knihy (kapitola podle čísla v názvu souboru)."""
        ed = self.win.editor
        proj = ed.project if ed is not None else None
        chs = ab.chapter_texts(proj) if proj else []
        rows = range(len(self.tracks)) if all_chapters else [self.row()]
        jobs = [(t, chs[t.number - 1]) for t in (self.tracks[r] for r in rows if 0 <= r < len(self.tracks))
                if t.number and 0 < t.number <= len(chs)]
        if not jobs:
            QtWidgets.QMessageBox.information(self, tr("Média"), tr(
                "Otevřete v okně knihy knihu, ze které je tato audiokniha – kapitola se pozná podle čísla na začátku "
                "názvu souboru."))
            return
        ed.store_current()
        svc = proj.get("service") or "claude"
        engines, lang, model = self.win.cfg.get("engines", {}), proj.get("language") or "čeština", proj.get("model", "")
        ff = film.ffmpeg_exe()
        self._busy(True)
        self.log.clear()

        def work():
            import book_writer as bw
            import sounds

            backend = bw.make_backend(svc, engines, lang, lambda *_: None, self.cancel, model)
            out = {}
            for k, (t, (title, paras)) in enumerate(jobs):
                if self.cancel.is_set():
                    break
                if not t.seconds and ff:
                    t.seconds, t.meta = media.probe(ff, t.path)
                self.append(tr("🤖 Hledám místa pro zvuky: {}").format(t.path.name))
                try:
                    out[t.path.name] = sounds.suggest(backend, title, paras, t.seconds, lang)
                except bw.ModelError as e:
                    self.append("⚠ " + str(e))
                bridge().later(lambda f=(k + 1) / len(jobs): self.bar.setValue(int(f * 1000)))
            return out

        def done(res, err):
            self._busy(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            n = 0
            for name, items in res.items():
                keep = [it for it in self.sound_items.get(name, []) if not it.get("ai")]  # ruční zůstanou
                if keep or items:
                    self.sound_items[name] = keep + items
                else:
                    self.sound_items.pop(name, None)
                n += len(items)
            self.save_sounds()
            self._show_sounds()
            self.log.appendPlainText(tr("✓ AI navrhla {} zvuků v {} kapitolách – poslechněte si je a upravte nebo "
                                        "odeberte, co se nehodí.").format(n, len(res)))

        run_bg(work, done, owner=self)

    def save_sounds(self, folder: Path | None = None, names: dict[str, str] | None = None):
        import video_edit as ve

        folder = folder or self.folder
        if self.soundbox is None or not folder:
            return
        if names is not None:
            self.sound_items = {names[k]: v for k, v in self.sound_items.items() if k in names}
        try:
            ve.save_edits(folder, {k: {"sounds": v} for k, v in self.sound_items.items()}, [],
                          self.soundbox.music_opts())
        except OSError:
            pass

    def _has_sounds(self) -> bool:
        return self.soundbox is not None and (any(self.sound_items.get(t.path.name) for t in self.tracks)
                                              or bool(self.soundbox.music_opts()))

    def _title_edited(self, it: QtWidgets.QTableWidgetItem):
        if it.column() == 1 and 0 <= it.row() < len(self.tracks):
            self.tracks[it.row()].title = it.text().strip() or self.tracks[it.row()].title

    def _update_buttons(self):
        has = bool(self.tracks) and not self.busy
        for b in (self.b_play, self.b_up, self.b_down, self.b_remove, self.b_redo, self.b_save, self.b_export):
            b.setEnabled(has)
        self.b_folder.setEnabled(not self.busy)
        if self.editbox is not None:
            self.editbox.show_track()

    def _fmt_changed(self, *_):
        key = self.fmt.currentData()
        if self.audio:
            self.single.setEnabled(key != "m4b")
            if key == "m4b":
                self.single.setChecked(True)
            self.quality.setEnabled(key not in ("flac", "wav"))

    def row(self) -> int:
        return self.table.currentRow()

    # ------------------------------------------------------------ úpravy
    def play(self):
        r = self.row()
        if 0 <= r < len(self.tracks):
            _open_path(self.tracks[r].path)

    def move(self, d: int):
        r = self.row()
        if 0 <= r < len(self.tracks) and 0 <= r + d < len(self.tracks):
            self.tracks[r], self.tracks[r + d] = self.tracks[r + d], self.tracks[r]
            self.fill(r + d)

    def remove(self):
        r = self.row()
        if 0 <= r < len(self.tracks):
            self.removed.append(self.tracks.pop(r))
            self.fill(r)

    def choose_cover(self):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Obálka"), str(self.folder or Path.home()),
                                                     tr("Obrázky (*.jpg *.jpeg *.png)"))
        if not f:
            return
        import book_images

        data, _ext = book_images.shrink(Path(f).read_bytes())
        self.cover, self.cover_changed = data, True
        self._show_cover()

    def _ffmpeg(self, then):
        """FFmpeg připravený (případně stáhnout na pozadí) → then(cesta)."""
        ff = film.ffmpeg_exe()
        if ff:
            then(ff)
            return
        if QtWidgets.QMessageBox.question(self, tr("FFmpeg"), tr(
                "K převodu formátů je potřeba program FFmpeg – stáhnout ho teď (jednou, asi 100–150 MB)?")) \
                != QtWidgets.QMessageBox.Yes:
            return
        self._busy(True)

        def done(ff, err):
            self._busy(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            then(ff)

        run_bg(lambda: film.download_ffmpeg(self.append), done, owner=self)

    def save_changes(self):
        if not self.folder:
            return
        if self.removed and QtWidgets.QMessageBox.question(self, tr("Uložit změny"), tr(
                "Smazat soubory odebraných kapitol ({})?").format(", ".join(t.path.name for t in self.removed))) \
                != QtWidgets.QMessageBox.Yes:
            return
        titles = [t.title for t in self.tracks]
        folder, tracks, removed = self.folder, list(self.tracks), list(self.removed)
        book, author, cover, changed = self.book.text().strip(), self.author.text().strip(), self.cover, \
            self.cover_changed
        ff = film.ffmpeg_exe()
        self._busy(True)

        def done(files, err):
            self._busy(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            names = {t.path.name: f.name for t, f in zip(tracks, files)}
            if self.editbox is not None:  # úpravy patří k přejmenovaným souborům
                self.editbox.save(folder, names)
            self.save_sounds(folder, names)
            self.log.appendPlainText(tr("✓ Změny jsou uložené."))
            self.load(folder)

        run_bg(lambda: media.apply_changes(ff, folder, tracks, titles, removed, self.kind, book, author, cover,
                                           changed), done, owner=self)

    def export(self):
        if not self.tracks:
            return
        start = str(self.folder.parent if self.folder else Path.home())
        d = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Kam uložit"), start)
        if not d:
            return
        self._ffmpeg(lambda ff: self._export(ff, Path(d)))

    def _export(self, ff: str, target: Path):
        for t in self.tracks:  # délky jsou potřeba pro kapitoly a průběh
            if not t.seconds:
                t.seconds, t.meta = media.probe(ff, t.path)
        key = self.fmt.currentData()
        book = self.book.text().strip() or tr("Kniha")
        suffix = key.upper() if self.audio else f"{key.upper()}" + (f" {self.quality.currentData()}p"
                                                                     if self.quality.currentData() else "")
        out_dir = target / f"{ab.safe_name(book)} – {suffix}"
        tracks, titles = list(self.tracks), [t.title for t in self.tracks]
        single, q = self.single.isChecked(), self.quality.currentData()
        author, cover, burn = self.author.text().strip(), self.cover, self.burn.isChecked()
        edited = (self.editbox is not None and self.use_edits.isChecked() and self.editbox.has_edits())
        if edited:
            edits, langs = self.editbox.edit_list(), list(self.editbox.langs)
            main_lang, fade = self.editbox.main_language(), self.editbox.fade_ends
            music = self.editbox.music_kw()
        mixed = self.audio and self.use_edits.isChecked() and self._has_sounds()
        if mixed:
            items = [self.sound_items.get(t.path.name, []) for t in tracks]
            mopts = self.soundbox.music_opts()
        if burn and not media.has_libass(ff):
            QtWidgets.QMessageBox.warning(self, tr("Titulky"), tr("Tento FFmpeg neumí vypálit titulky do obrazu."))
            return
        self._busy(True)
        self.log.clear()
        prog = lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000)))  # noqa: E731

        def work():
            if edited:
                import video_edit as ve

                kw = dict(height=q, burn=burn, main_lang=main_lang, langs=langs, log=self.append, progress=prog,
                          cancel=self.cancel, **music)
                if single:
                    out = out_dir / (ab.safe_name(book) + media.VIDEO_FORMATS[key][1])
                    return [ve.export_edited(ff, tracks, titles, edits, out, key, book=book, fade_ends=fade, **kw)]
                return ve.export_edited_parts(ff, tracks, titles, edits, out_dir, key, **kw)
            if self.audio and mixed:
                import dataclasses
                import tempfile

                import sounds

                with tempfile.TemporaryDirectory() as tmp:
                    mixed_tracks = []
                    for k, (t, its) in enumerate(zip(tracks, items), 1):
                        if not its and not mopts:
                            mixed_tracks.append(t)
                            continue
                        self.append(tr("🔉 Zvuky na pozadí: {}").format(t.path.name))
                        out = sounds.mix_file(ff, t.path, its, Path(tmp) / f"{k:03d}.flac", t.seconds,
                                              mopts.get("music", ""), mopts.get("music_vol", 15),
                                              mopts.get("duck", True), self.cancel)
                        mixed_tracks.append(dataclasses.replace(t, path=out))
                        prog(0.3 * k / len(tracks))
                    return media.export_audio(ff, mixed_tracks, titles, out_dir, key, q, single, book, author, cover,
                                              self.append, lambda f: prog(0.3 + 0.7 * f), self.cancel)
            if self.audio:
                return media.export_audio(ff, tracks, titles, out_dir, key, q, single, book, author, cover,
                                          self.append, prog, self.cancel)
            return media.export_video(ff, tracks, titles, out_dir, key, q, single, burn, book, self.append, prog,
                                      self.cancel)

        def done(files, err):
            self._busy(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            self.out_folder = out_dir
            self.log.appendPlainText(tr("✓ Uloženo: {} souborů ve složce {}").format(len(files), out_dir))
            self.b_out.setVisible(True)

        run_bg(work, done, owner=self)

    def redo(self):
        """Kapitolu znovu z knihy v okně knihy (číslo kapitoly podle názvu souboru „NN …“)."""
        r = self.row()
        if not (0 <= r < len(self.tracks)):
            return
        t = self.tracks[r]
        ed = self.win.editor
        proj = ed.project if ed is not None else None
        chs = ab.chapter_texts(proj) if proj else []
        ci = (t.number or 0) - 1
        if not proj or not (0 <= ci < len(chs)):
            QtWidgets.QMessageBox.information(self, tr("Média"), tr(
                "Otevřete v okně knihy knihu, ze které je tato " + ("audiokniha" if self.audio else "film")
                + " – kapitola se pozná podle čísla na začátku názvu souboru."))
            return
        if QtWidgets.QMessageBox.question(self, tr("Média"), tr(
                "Nahradit soubor {} kapitolou {} „{}“ z knihy „{}“?").format(
                t.path.name, ci + 1, chs[ci][0], ed.outline.get("title") or "")) != QtWidgets.QMessageBox.Yes:
            return
        ed.store_current()
        cfg = self.win.cfg
        try:
            synth, voices, plan = ab.voice_set(proj, cfg.get("audiobook_voice", "jirka"),
                                               float(cfg.get("audiobook_rate", 1.0)), cfg.get("engines", {}),
                                               cs.state(proj)["enabled"], cfg.get("audiobook_male", "antonin"),
                                               cfg.get("audiobook_female", "vlasta"))
        except ab.AudiobookError as e:
            QtWidgets.QMessageBox.warning(self, tr("Média"), str(e))
            return
        if self.audio:
            self._redo_audio(t, proj, ci, synth, voices, plan)
        else:
            self._ffmpeg(lambda ff: self._redo_video(ff, t, proj, ci, synth, voices, plan))

    def _redo_audio(self, t, proj, ci, synth, voices, plan):
        title, paras = ab.chapter_texts(proj)[ci]
        book = self.book.text().strip() or (proj.get("outline") or {}).get("title", "")
        author, total, cover = self.author.text().strip(), len(self.tracks), self.cover
        k = self.tracks.index(t) + 1
        self._busy(True)

        def work():
            import tempfile
            import wave

            self.append(tr("🎙 Namlouvám kapitolu {}…").format(ci + 1))
            rows = plan(ci, paras) if plan else None
            params, pcm = ab.chapter_pcm(title, paras, synth, ci + 1, self.cancel, rows, voices)
            if t.path.suffix.lower() == ".mp3" and (mp3 := ab.encode_mp3(params, pcm, 96)) is not None:
                t.path.write_bytes(ab.id3_tag(f"{k}. {t.title}", author, book, k, total, cover) + mp3)
                return
            with tempfile.TemporaryDirectory() as tmp:
                wav = Path(tmp) / "kapitola.wav"
                with wave.open(str(wav), "wb") as w:
                    w.setnchannels(params[0])
                    w.setsampwidth(params[1])
                    w.setframerate(params[2])
                    w.writeframes(pcm)
                if t.path.suffix.lower() == ".wav":
                    wav.replace(t.path)
                    return
                ff = film.ffmpeg_exe() or film.download_ffmpeg(self.append)
                out = Path(tmp) / ("nova" + t.path.suffix)
                media.run_ffmpeg(ff, ["-i", str(wav)] + media._meta_args(f"{k}. {t.title}", author, book) + [str(out)])
                out.replace(t.path)

        run_bg(work, lambda _r, err: self._redone(t, err), owner=self)

    def _redo_video(self, ff, t, proj, ci, synth, voices, plan):
        cfg = self.win.cfg
        size = film.SIZES.get(cfg.get("film_size", "720p"), (1280, 720))
        subs = cfg.get("film_subtitles", True)
        self._busy(True)

        def work():
            self.append(tr("🎬 Vytvářím kapitolu {} znovu…").format(ci + 1))
            _title, paras = ab.chapter_texts(proj)[ci]
            rows = plan(ci, paras) if plan else None
            out = t.path.with_suffix(".mp4")
            film.render_chapter(proj, ci, out, synth, size=size, voices=voices, rows=rows, subtitles=subs,
                                ffmpeg=ff, cancel=self.cancel, log=self.append,
                                progress=lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000))))
            if out != t.path:
                t.path.unlink(missing_ok=True)
                t.path = out

        run_bg(work, lambda _r, err: self._redone(t, err), owner=self)

    def _redone(self, t, err):
        self._busy(False)
        if err:
            self.log.appendPlainText("✗ " + str(err))
            return
        t.seconds, _meta = media.probe(film.ffmpeg_exe(), t.path)
        self.log.appendPlainText(tr("✓ Kapitola je hotová: {}").format(t.path.name))
        self.fill(self.tracks.index(t))

    # ------------------------------------------------------------ společné
    def append(self, msg: str):
        bridge().later(lambda: self.log.appendPlainText(msg))

    def _busy(self, on: bool):
        self.busy = on
        if on:
            self.cancel.clear()
            self.bar.setValue(0)
        self.bar.setVisible(on)
        self._update_buttons()


class MediaPage(QtWidgets.QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)  # bez nadpisu, pás karet až nahoru – jako Překlad
        self.title = label("🎞 " + tr("Média"), "PageTitle", wrap=False)  # jen pro název okna, nezobrazuje se
        # části se přepínají v levém panelu pod „Média“ – řada záložek nahoře je skrytá
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.tabBar().hide()
        self.tabs.setDocumentMode(True)
        outer.addWidget(self.tabs, 1)

        # ---------- audiokniha
        aw = QtWidgets.QWidget()
        al = QtWidgets.QVBoxLayout(aw)
        al.setContentsMargins(8, 10, 8, 8)
        nbox = QtWidgets.QGroupBox(tr("Nová audiokniha z knihy"))
        nl = QtWidgets.QHBoxLayout(nbox)
        self.audio_book = label("", None)
        nl.addWidget(self.audio_book, 1)
        self.b_audio = QtWidgets.QPushButton(tr("🎧 Namluvit audioknihu…"))
        self.b_audio.setToolTip(tr("Hlas, postavy jinými hlasy, kapitoly a kvalita – každá kapitola jako MP3"))
        self.b_audio.clicked.connect(self.make_audiobook)
        nl.addWidget(self.b_audio)
        b_open = QtWidgets.QPushButton(tr("📂 Otevřít knihu…"))
        b_open.clicked.connect(lambda: self.film.open_book())
        nl.addWidget(b_open)
        al.addWidget(nbox)
        ebox = QtWidgets.QGroupBox(tr("Hotová audiokniha – úpravy a uložení do jiného formátu"))
        el = QtWidgets.QVBoxLayout(ebox)
        self.audio_panel = MediaPanel(win, "audio")
        el.addWidget(self.audio_panel)
        al.addWidget(ebox, 1)
        self.tabs.addTab(_scroll(aw), tr("🎧 Audiokniha"))

        # ---------- obrázkový film
        self.film = FilmPage(win)
        self.film.on_done = lambda folder: self.video_panel.load(folder)
        self.film.photo_box.on_done = lambda folder: self.video_panel.load(folder)
        self.tabs.addTab(self.film, tr("🎬 Obrázkový film"))
        vw = QtWidgets.QWidget()
        vl = QtWidgets.QVBoxLayout(vw)
        vl.setContentsMargins(8, 10, 8, 8)
        self.video_panel = MediaPanel(win, "video")
        self.video_panel.setToolTip(tr("Hotový obrázkový film (nebo jiná videa po kapitolách): pořadí, názvy kapitol, "
                                       "střih s přechody, filtry, text v obraze, další jazykové stopy a uložení jako "
                                       "MP4, MKV nebo WebM"))
        vl.addWidget(self.video_panel, 1)
        self.tabs.addTab(_scroll(vw), tr("✂ Hotový film"))

        # ---------- komiks
        self.comic = ComicPage(win)
        self.comic.to_film = lambda: (self.tabs.setCurrentWidget(self.film), self.film.refresh())
        self.tabs.addTab(self.comic, tr("💬 Komiks"))
        self.show_part(0)
        self.refresh()

    def show_part(self, i: int):
        """Nadpis stránky podle zvolené části (Média › Komiks)."""
        name = self.tabs.tabText(i) if 0 <= i < self.tabs.count() else ""
        self.title.setText("🎞 " + tr("Média") + (f"  ›  {name}" if name else ""))

    @property
    def busy(self) -> bool:
        return (self.film.busy or self.film.photo_box.busy or self.comic.busy or self.audio_panel.busy
                or self.video_panel.busy)

    def refresh(self):
        self.film.refresh()
        self.comic.refresh()
        ed = getattr(self.win, "editor", None)
        has = bool(ed is not None and ed.project.get("chapters"))
        self.b_audio.setEnabled(has)
        self.audio_book.setText(f"<b>{ed.outline.get('title') or tr('kniha')}</b> – "
                                + tr("{} kapitol").format(len(ed.project['chapters'])) if has else
                                tr("Otevřete knihu – audiokniha se namluví z knihy v okně knihy (napsané, "
                                   "přeložené i otevřené z EPUB, DOCX…)."))

    def make_audiobook(self):
        ed = self.win.editor
        if ed is None or not ed.project.get("chapters"):
            return
        from qt_audiobook import AudiobookDialog

        dlg = AudiobookDialog(ed, self)
        dlg.exec()
        files = getattr(dlg, "files", None)
        if files:
            self.audio_panel.load(files[0].parent)  # hotovou audioknihu jde hned upravit / uložit jinak

