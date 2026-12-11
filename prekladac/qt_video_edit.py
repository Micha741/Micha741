"""✂ Hotový film → Střih: náhled snímku a časová osa celého filmu (střih myší, titulky, políčka s textem
nebo obrázkem, zvuky, přechody, filtry – vše přes pravé tlačítko), náhled a další jazykové stopy. Úpravy se ukládají do strih.json ve složce filmu a použijí se při „Uložit jako…“."""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import film
import media
import sounds
import video_edit as ve
from i18n import tr
from qt_common import bridge, label, run_bg
from qt_timeline import fmt_time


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

        from qt_timeline import FrameView, Timeline

        self.undo_stack: list[dict] = []
        self._subs_cache: dict[str, list] = {}
        box = QtWidgets.QGroupBox(tr("✂ Střih filmu"))
        g = QtWidgets.QVBoxLayout(box)
        g.setSpacing(4)
        self.timeline = Timeline(self)
        self.frame = FrameView(self)
        g.addWidget(self.frame)
        trow = QtWidgets.QHBoxLayout()
        lanes = QtWidgets.QWidget()
        ll = QtWidgets.QVBoxLayout(lanes)
        ll.setContentsMargins(0, 0, 4, 0)
        ll.setSpacing(0)
        for text, h in ((tr("čas"), Timeline.RULER), (tr("🎬 obraz"), Timeline.VIDEO),
                        (tr("💬 titulky"), Timeline.LANE), (tr("▭ políčka"), Timeline.LANE),
                        (tr("🔉 zvuky"), Timeline.LANE)):
            lb = QtWidgets.QLabel(text)
            lb.setObjectName("Hint")
            lb.setFixedHeight(h)
            ll.addWidget(lb)
        ll.addStretch(1)
        trow.addWidget(lanes)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidget(self.timeline)
        self.scroll.setWidgetResizable(False)
        self.scroll.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.scroll.setFixedHeight(self.timeline.height() + self.scroll.horizontalScrollBar().sizeHint().height() + 4)
        self.scroll.viewport().installEventFilter(self)
        trow.addWidget(self.scroll, 1)
        g.addLayout(trow)

        self.pos_label = QtWidgets.QLabel()
        g.addWidget(self.pos_label)
        brow = QtWidgets.QHBoxLayout()
        self.b_undo = QtWidgets.QPushButton(tr("↶ Zpět"))
        self.b_undo.setToolTip(tr("Vrátí poslední úpravu (Ctrl+Z)"))
        self.b_undo.clicked.connect(self.undo)
        QtGui.QShortcut(QtGui.QKeySequence.Undo, self, self.undo, context=QtCore.Qt.WidgetWithChildrenShortcut)
        self.b_zoom_out = QtWidgets.QPushButton("🔍−")
        self.b_zoom_out.clicked.connect(lambda: self.timeline.zoom(0.66))
        self.b_zoom_in = QtWidgets.QPushButton("🔍+")
        self.b_zoom_in.setToolTip(tr("Přiblížit časovou osu (také Ctrl + kolečko myši)"))
        self.b_zoom_in.clicked.connect(lambda: self.timeline.zoom(1.5))
        self.b_fit = QtWidgets.QPushButton(tr("⤢ Celý film"))
        self.b_fit.clicked.connect(lambda: self.timeline.zoom(None))
        self.b_preview = QtWidgets.QPushButton(tr("▶ Náhled úprav"))
        self.b_preview.setToolTip(tr("Rychle vytvoří a přehraje kapitolu pod kurzorem s úpravami (i s přechodem "
                                     "do další) v nízkém rozlišení"))
        self.b_preview.clicked.connect(lambda: self.preview())
        for w in (self.b_undo, self.b_zoom_out, self.b_zoom_in, self.b_fit, self.b_preview):
            brow.addWidget(w)
        brow.addStretch(1)
        g.addLayout(brow)
        g.addWidget(label(tr("Táhnutím myší po filmu označte úsek – klávesa Delete ho vystřihne. Pravé tlačítko "
                             "nabídne titulek, políčko s textem nebo obrázkem, zvuk, přechod, filtr a hlasitost. "
                             "Položky na osách jdou posouvat myší, dvojklik je upraví; políčka posunete "
                             "a zvětšíte přímo v obraze."), "Hint"))
        self.film_label = label("", "Hint")
        g.addWidget(self.film_label)
        lay.addWidget(box)
        self.fade_ends = False                      # film začne z černé a skončí do černé
        self.music: dict = {}                       # hudba celého filmu {music, music_vol, duck}
        self.main_lang = "cze"
        self._frame_want = None
        self._frame_busy = False
        self._frame_timer = QtCore.QTimer(self, singleShot=True, interval=120)
        self._frame_timer.timeout.connect(self._load_frame)

        self.set_enabled(False)

    # ------------------------------------------------------------ data
    def track(self) -> media.Track | None:
        r = self.panel.row()
        return self.panel.tracks[r] if 0 <= r < len(self.panel.tracks) else None

    def edit_for(self, t: media.Track) -> ve.ClipEdit:
        return self.edits.get(t.path.name) or ve.ClipEdit()

    def track_at(self, i: int) -> media.Track | None:
        return self.panel.tracks[i] if 0 <= i < len(self.panel.tracks) else None

    def edit_at(self, i: int) -> ve.ClipEdit | None:
        t = self.track_at(i)
        if t is None:
            return None
        if t.path.name not in self.edits:
            self.edits[t.path.name] = ve.ClipEdit()
        return self.edits[t.path.name]

    def file_subs(self, i: int) -> list[tuple[float, float, str]]:
        """Titulky kapitoly ze souboru .srt vedle videa (z knihy) – jen ke zobrazení."""
        t = self.track_at(i)
        if t is None:
            return []
        srt = t.path.with_suffix(".srt")
        key = str(srt)
        try:
            stamp = srt.stat().st_mtime
        except OSError:
            return []
        if self._subs_cache.get(key, (None,))[0] != stamp:
            try:
                items = media._shift_srt(srt.read_text(encoding="utf-8", errors="replace"), 0.0)
            except OSError:
                items = []
            self._subs_cache[key] = (stamp, items)
        return self._subs_cache[key][1]

    def edit_list(self) -> list[ve.ClipEdit]:
        return [self.edit_for(t) for t in self.panel.tracks]

    def has_edits(self) -> bool:
        return (any(not e.is_empty() for e in self.edit_list()) or bool(self.langs) or self.fade_ends
                or bool(self.music_kw()))

    def music_kw(self) -> dict:
        """Hudba celého filmu pro ve.export_edited."""
        key = self.music.get("music") or ""
        if not key:
            return {}
        return {"music": key, "music_vol": int(self.music.get("music_vol") or 15),
                "duck": bool(self.music.get("duck", True))}

    def main_language(self) -> str:
        return self.main_lang

    def load(self, folder: Path):
        clips, langs, opts = ve.load_edits(folder)
        self.edits = {k: ve.text_box(ve.ClipEdit.from_dict(v)) for k, v in clips.items()}
        self.undo_stack.clear()
        self.timeline.thumbs = {}
        self.timeline.playhead, self.timeline.selection, self.timeline.item = (0, 0.0), None, None
        self.langs = []
        ff = film.ffmpeg_exe()
        for d in langs:
            try:
                self.langs.append(ve.load_language(ff, Path(d["folder"]), d.get("lang", "eng"), d.get("audio", True),
                                                   d.get("subs", True)))
            except (media.MediaError, OSError, KeyError):
                continue
        self.fade_ends = bool(opts.get("fade_ends"))
        self.main_lang = opts.get("main_lang") if opts.get("main_lang") in ve.LANGUAGES else "cze"
        key = opts.get("music") or ""
        self.music = ({"music": key, "music_vol": int(opts.get("music_vol") or 15),
                       "duck": bool(opts.get("duck", True))} if key in sounds.library() else {})
        self._fill_langs()
        self.timeline.relayout()
        self.show_track()
        ff = film.ffmpeg_exe()
        if ff and self.panel.tracks:
            from qt_timeline import start_thumbs

            start_thumbs(self, ff, self.panel.tracks)

    def save(self, folder: Path | None = None, names: dict[str, str] | None = None):
        """Úpravy do strih.json; names = přejmenování souborů (starý název → nový) po Uložit změny."""
        folder = folder or self.panel.folder
        if not folder:
            return
        if names is not None:
            self.edits = {names[k]: v for k, v in self.edits.items() if k in names}
        clips = {k: v.to_dict() for k, v in self.edits.items() if not v.is_empty()}
        try:
            ve.save_edits(folder, clips, [lt.to_dict() for lt in self.langs],
                          {"fade_ends": self.fade_ends,
                           "main_lang": self.main_language() if self.main_language() != "cze" else "",
                           **self.music_kw()})
        except OSError:
            pass

    # ------------------------------------------------------------ ovládání
    def set_enabled(self, on: bool):
        for w in self.findChildren(QtWidgets.QWidget):
            if isinstance(w, (QtWidgets.QAbstractSpinBox, QtWidgets.QComboBox, QtWidgets.QLineEdit,
                              QtWidgets.QAbstractButton, QtWidgets.QListWidget)):
                w.setEnabled(on)
        self.timeline.setEnabled(on)
        self.frame.setEnabled(on)
        self.b_undo.setEnabled(on and bool(self.undo_stack))

    def eventFilter(self, obj, ev):
        if obj is self.scroll.viewport() and ev.type() == QtCore.QEvent.Resize:
            self.timeline.relayout()
        return False

    def show_track(self):
        """Vybraná kapitola v tabulce → kurzor na její začátek (když tam už není) a její zvuky."""
        t = self.track()
        self.set_enabled(t is not None and not self.panel.busy)
        if t is None:
            self.timeline.update()
            self.frame.update()
            return
        r = self.panel.row()
        if self.timeline.playhead[0] != r:
            self.timeline.selection = None
            self.timeline.set_playhead(r, 0.0, scroll=True)
        self.timeline.update()

    def playhead_moved(self, i: int, scroll: bool = False):
        if i != self.panel.row() and 0 <= i < len(self.panel.tracks):
            self.panel.table.selectRow(i)
        i, t = self.timeline.playhead
        tr_ = self.track_at(i)
        if tr_ is not None:
            e = self.edit_at(i)
            out = ve.out_time(ve.keep_ranges(self.timeline.seconds(i), e), t)
            self.pos_label.setText(tr("Kapitola {}: {} / {} (po střihu {})").format(
                i + 1, fmt_time(t), fmt_time(self.timeline.seconds(i)), fmt_time(out)))
        if scroll:
            self.scroll_to_playhead()
        self._frame_want = (i, t)
        self._frame_timer.start()
        self.frame.sel = None if self.frame.sel not in self.frame.active() else self.frame.sel
        self.frame.update()

    def scroll_to_playhead(self):
        i, t = self.timeline.playhead
        self.scroll.ensureVisible(int(self.timeline.x_of(i, t)), 10, 60, 0)

    # ------------------------------------------------------------ snímek pod kurzorem
    def frame_note(self) -> str:
        if not self.panel.tracks:
            return tr("Načtěte složku s filmem")
        if not film.ffmpeg_exe():
            return tr("Náhled snímků potřebuje FFmpeg (Nastavení → Součásti)")
        return tr("Načítám snímek…")

    def _load_frame(self):
        if self._frame_busy or self._frame_want is None:
            return
        ff = film.ffmpeg_exe()
        want = self._frame_want
        t = self.track_at(want[0])
        if not ff or t is None:
            return
        self._frame_busy = True
        from qt_timeline import _image, grab_frame

        h = max(180, self.frame.height())

        def done(data, err):
            self._frame_busy = False
            im = None if err else _image(data)
            if im is not None:
                self.frame.image = im
                self.frame.update()
            if self._frame_want != want:
                self._load_frame()

        run_bg(lambda: grab_frame(ff, t.path, want[1], h), done, owner=self)

    # ------------------------------------------------------------ změny (všechny jdou přes _apply kvůli „Zpět“)
    def _snapshot(self) -> dict:
        return {k: v.to_dict() for k, v in self.edits.items()}

    def _apply(self, i: int, change) -> bool:
        t = self.track_at(i)
        if t is None:
            return False
        snap = self._snapshot()
        try:
            new = change(ve.ClipEdit.from_dict(self.edit_for(t).to_dict()))
        except ValueError as e:
            self.panel.log.appendPlainText("⚠ " + tr(str(e)))
            return False
        self.undo_stack.append(snap)
        del self.undo_stack[:-50]
        self.edits[t.path.name] = ve.ClipEdit.from_dict(new.to_dict())
        self._after_change()
        return True

    def _after_change(self):
        self.panel.refresh_edit_column()
        self.save()
        self.b_undo.setEnabled(bool(self.undo_stack) and not self.panel.busy)
        self.timeline.update()
        self.frame.update()
        self.playhead_moved(self.timeline.playhead[0])

    def undo(self):
        if not self.undo_stack:
            return
        self.edits = {k: ve.ClipEdit.from_dict(v) for k, v in self.undo_stack.pop().items()}
        self.timeline.item = None
        self.frame.sel = None
        self._after_change()

    def set_film(self, **opts):
        """Nastavení celého filmu: fade_ends, main_lang, music (klíč), music_vol, duck."""
        if "fade_ends" in opts:
            self.fade_ends = bool(opts["fade_ends"])
        if "main_lang" in opts:
            self.main_lang = opts["main_lang"]
        if "music" in opts:
            self.music = {**self.music, "music": opts["music"]} if opts["music"] else {}
        for k in ("music_vol", "duck"):
            if k in opts and self.music:
                self.music[k] = opts[k]
        self.save()
        self._fill_langs()

    def ask_music_vol(self) -> bool:
        v, ok = QtWidgets.QInputDialog.getInt(self, tr("Hudba"), tr("Hlasitost hudby pod filmem (%):"),
                                              int(self.music.get("music_vol") or 15), 1, 200, 5)
        if ok:
            self.set_film(music_vol=v)
        return ok

    def add_own_sound(self, i: int, a: float, dur: float) -> bool:
        """🎵 Vlastní zvuk ze souboru: přidá ho do knihovny a hned vloží do kapitoly."""
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, tr("Vlastní zvuk"), "", tr("Zvuk") + " (" + " ".join("*" + e for e in sounds.AUDIO_EXT) + ")")
        key = ""
        for p in paths:
            try:
                key = sounds.add_own(p)
            except OSError as e:
                QtWidgets.QMessageBox.warning(self, tr("Vlastní zvuk"), str(e))
        return bool(key) and self.add_sound(i, key, a, dur)

    def listen(self, key: str):
        ff = film.ffmpeg_exe()
        if not key or not ff:
            return

        def done(path, err):
            if err:
                QtWidgets.QMessageBox.warning(self, tr("Zvuk"), str(err))
            else:
                from qt_media import _open_path

                _open_path(path)

        run_bg(lambda: sounds.sound_path(ff, key), done, owner=self)

    def cut(self, i: int, a: float, b: float) -> bool:
        return self._apply(i, lambda e: ve.cut(e, self.timeline.seconds(i), a, b))

    def uncut(self, i: int, t: float) -> bool:
        return self._apply(i, lambda e: ve.uncut(e, self.timeline.seconds(i), t))

    def set_chapter(self, i: int, **ch) -> bool:
        return self._apply(i, lambda e: ve.ClipEdit.from_dict({**e.to_dict(), **ch}))

    def add_item(self, i: int, lane: str, item: dict) -> bool:
        def ch(e):
            d = e.to_dict()
            d[lane] = list(getattr(e, lane)) + [item]
            return ve.ClipEdit.from_dict(d)

        ok = self._apply(i, ch)
        if ok:
            lst = getattr(self.edit_at(i), lane)
            n = next((k for k in range(len(lst) - 1, -1, -1) if all(lst[k].get(x) == item.get(x)
                                                                    for x in ("start", "text", "key", "image"))),
                     len(lst) - 1)
            self.timeline.select_item(lane, i, n)
            if lane == "boxes":
                self.frame.sel = n
                self.frame.update()
        return ok

    def update_item(self, i: int, lane: str, n: int, **ch) -> bool:
        def change(e):
            d = e.to_dict()
            lst = [dict(x) for x in getattr(e, lane)]
            lst[n].update(ch)
            d[lane] = lst
            return ve.ClipEdit.from_dict(d)

        return self._apply(i, change)

    def remove_item(self, i: int, lane: str, n: int) -> bool:
        def change(e):
            d = e.to_dict()
            d[lane] = [x for k, x in enumerate(getattr(e, lane)) if k != n]
            return ve.ClipEdit.from_dict(d)

        self.timeline.item = None
        self.frame.sel = None
        return self._apply(i, change)

    def move_item(self, i: int, lane: str, n: int, a: float, b: float) -> bool:
        """Položka posunutá nebo natažená na časové ose (od, do v originálu kapitoly)."""
        if lane != "sounds":
            return self.update_item(i, lane, n, start=round(a, 3), dur=round(b - a, 3))
        rg = ve.keep_ranges(self.timeline.seconds(i), self.edit_at(i))
        s = self.edit_at(i).sounds[n]
        start = ve.out_time(rg, a)
        dur = 0.0 if (not s["dur"] and b >= rg[-1][1] - 0.05) else max(0.2, ve.out_time(rg, b) - start)
        return self.update_item(i, lane, n, start=round(start, 3), dur=round(dur, 3))

    def add_sound(self, i: int, key: str, a: float, dur: float = 0.0) -> bool:
        rg = ve.keep_ranges(self.timeline.seconds(i), self.edit_at(i))
        start = ve.out_time(rg, a)
        d = max(0.2, ve.out_time(rg, a + dur) - start) if dur else 0.0
        if key == "hrom" and not dur:
            d = 0.0
        return self.add_item(i, "sounds", {"key": key, "start": round(start, 3), "dur": round(d, 3),
                                           "vol": 35 if key == "hrom" else 30, "loop": sounds.is_loop(key)})

    # ------------------------------------------------------------ dialogy
    def _text(self, title: str, prompt: str, text: str = "") -> str | None:
        value, ok = QtWidgets.QInputDialog.getMultiLineText(self, title, prompt, text)
        return value.strip() if ok and value.strip() else None

    def ask_sub(self, i: int, a: float, dur: float) -> bool:
        text = self._text(tr("Titulek"), tr("Text titulku:"))
        return bool(text) and self.add_item(i, "subs", {"start": round(a, 3), "dur": round(dur, 3), "text": text})

    def ask_text_box(self, i: int, a: float, dur: float, rect: dict | None = None) -> bool:
        text = self._text(tr("Políčko s textem"), tr("Text v políčku (v obraze):"))
        rect = rect or {"x": 0.1, "y": 0.72, "w": 0.8, "h": 0.18}
        return bool(text) and self.add_item(i, "boxes", {"kind": "text", "start": round(a, 3),
                                                         "dur": round(dur, 3), "text": text, "bg": True, **rect})

    def _choose_image(self) -> str | None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Obrázek do filmu"), str(Path.home()),
                                                        tr("Obrázky") + " (*.png *.jpg *.jpeg *.webp *.bmp *.gif)")
        if not path:
            return None
        return self.keep_image(Path(path))

    def keep_image(self, src: Path) -> str:
        """Obrázek zkopíruje do složky filmu (strih-obrazky), aby film šel přenést; vrátí cestu vůči složce."""
        folder = self.panel.folder
        if not folder:
            return str(src)
        d = Path(folder) / "strih-obrazky"
        try:
            if src.resolve().parent == d.resolve():
                return f"strih-obrazky/{src.name}"
            d.mkdir(exist_ok=True)
            dst = d / src.name
            k = 2
            while dst.exists() and dst.read_bytes() != src.read_bytes():
                dst = d / f"{src.stem}-{k}{src.suffix}"
                k += 1
            if not dst.exists():
                shutil.copy2(src, dst)
            return f"strih-obrazky/{dst.name}"
        except OSError:
            return str(src)

    def ask_image_box(self, i: int, a: float, dur: float, rect: dict | None = None) -> bool:
        image = self._choose_image()
        rect = rect or {"x": 0.6, "y": 0.05, "w": 0.35, "h": 0.35}
        return bool(image) and self.add_item(i, "boxes", {"kind": "image", "start": round(a, 3),
                                                          "dur": round(dur, 3), "image": image, "bg": False, **rect})

    def edit_item(self, i: int, lane: str, n: int) -> bool:
        e = self.edit_at(i)
        if e is None or not (0 <= n < len(getattr(e, lane))):
            return False
        it = getattr(e, lane)[n]
        if lane == "subs":
            text = self._text(tr("Titulek"), tr("Text titulku:"), it["text"])
            return bool(text) and self.update_item(i, lane, n, text=text)
        if lane == "boxes":
            if it["kind"] == "image":
                image = self._choose_image()
                return bool(image) and self.update_item(i, lane, n, image=image)
            text = self._text(tr("Políčko s textem"), tr("Text v políčku (v obraze):"), it["text"])
            return bool(text) and self.update_item(i, lane, n, text=text)
        vol, ok = QtWidgets.QInputDialog.getInt(self, tr("Zvuk"), tr("Hlasitost zvuku (%):"), it["vol"], 0, 200, 5)
        return ok and self.update_item(i, lane, n, vol=vol)

    def ask_trans_dur(self, i: int) -> bool:
        e = self.edit_at(i)
        v, ok = QtWidgets.QInputDialog.getDouble(self, tr("Přechod"), tr("Délka přechodu (s):"), e.trans_dur,
                                                 0.25, 5, 2)
        return ok and self.set_chapter(i, trans_dur=v)

    def ask_volume(self, i: int) -> bool:
        e = self.edit_at(i)
        v, ok = QtWidgets.QInputDialog.getInt(self, tr("Hlasitost"), tr("Hlasitost zvuku kapitoly (0 % = ztlumit):"),
                                              e.volume, 0, 300, 10)
        return ok and self.set_chapter(i, volume=v)

    def apply_to_all(self, i: int | None = None):
        i = self.panel.row() if i is None else i
        src = self.edit_at(i)
        if src is None:
            return
        self.undo_stack.append(self._snapshot())
        last = len(self.panel.tracks) - 1
        for k, o in enumerate(self.panel.tracks):
            e = self.edit_for(o)
            ch = {"filter": src.filter} if k == last else {"transition": src.transition, "trans_dur": src.trans_dur,
                                                           "filter": src.filter}
            self.edits[o.path.name] = ve.ClipEdit.from_dict({**e.to_dict(), **ch})
        self._after_change()

    def reset(self, i: int | None = None):
        i = self.panel.row() if i is None else i
        self._apply(i, lambda e: ve.ClipEdit())

    # ------------------------------------------------------------ jazyky
    def lang_desc(self, lt: ve.LangTrack) -> str:
        what = tr("zvuk + titulky") if lt.audio and lt.subs else tr("jen zvuk") if lt.audio else tr("jen titulky")
        return f"{tr(lt.name)} – {what} – {lt.folder.name} ({len(lt.tracks)})"

    def _fill_langs(self):
        """Souhrn nastavení celého filmu pod časovou osou (mění se pravým tlačítkem → 🎬 Celý film)."""
        parts = [tr("🌐 Jazyk: {}").format(tr(ve.LANGUAGES.get(self.main_lang, self.main_lang)))
                 + "".join(f" + {tr(lt.name)}" for lt in self.langs)]
        key = self.music.get("music")
        if key:
            name = sounds.library().get(key, key)
            parts.append(tr("🎵 Hudba: {} ({} %)").format(name if key.startswith("own:") else tr(name),
                                                         self.music_kw()["music_vol"]))
        if self.fade_ends:
            parts.append(tr("⬛ začátek a konec z černé"))
        self.film_label.setText(" · ".join(parts) + " – " + tr("mění se pravým tlačítkem → 🎬 Celý film"))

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

    def remove_language(self, r: int):
        if 0 <= r < len(self.langs):
            self.langs.pop(r)
            self._fill_langs()
            self.save()

    # ------------------------------------------------------------ náhled
    def preview(self, r: int | None = None):
        r = self.timeline.playhead[0] if r is None else r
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

