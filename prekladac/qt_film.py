"""Levý panel → 🎬 Komiks a film: obrázkový film (obrázková audiokniha) z knihy otevřené v okně knihy.

Kapitola = jedno video MP4: obrázky z knihy s pomalým pohybem kamery, hlas vypravěče (i postavy jinými hlasy)
a titulky. Scény a jejich obrázky jde upravit; uloží se do knihy."""
from __future__ import annotations

import io
import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets

import audiobook as ab
import book_images
import cast as cs
import film
from i18n import tr
from qt_common import bridge, label, run_bg

THUMB = (192, 108)


def _pixmap(im) -> QtGui.QPixmap:
    buf = io.BytesIO()
    im.save(buf, "PNG")
    pm = QtGui.QPixmap()
    pm.loadFromData(buf.getvalue())
    return pm


class FilmPage(QtWidgets.QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.ed = None
        self.cancel = threading.Event()
        self.busy = False
        self.scenes: list[dict] = []
        self.ci = -1
        self._thumbs: dict = {}
        cfg = win.cfg

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(24, 18, 24, 12)
        outer.addWidget(label("🎬 " + tr("Komiks a film"), "PageTitle", wrap=False))
        outer.addWidget(label("Obrázkový film = audiokniha s obrázky: každá kapitola se uloží jako video MP4, ve kterém "
                              "vypravěč čte text, obrázky z knihy se pomalu přibližují a prolínají a dole běží titulky. "
                              "Přehrajete ho v televizi, v telefonu nebo nahrajete na YouTube.", "Hint"))
        book_row = QtWidgets.QHBoxLayout()
        self.book_info = label("", None)
        book_row.addWidget(self.book_info, 1)
        self.b_book = QtWidgets.QPushButton(tr("📂 Otevřít knihu…"))
        self.b_book.setToolTip(tr("Otevřít knihu (*.kniha.json, EPUB, DOCX…) – film se dělá z knihy v okně knihy"))
        self.b_book.clicked.connect(self.open_book)
        book_row.addWidget(self.b_book)
        outer.addLayout(book_row)

        self.body = QtWidgets.QWidget()
        outer.addWidget(self.body, 1)
        bl = QtWidgets.QVBoxLayout(self.body)
        bl.setContentsMargins(0, 0, 0, 0)

        # ---------- scény
        sbox = QtWidgets.QGroupBox(tr("Scény a obrázky"))
        sg = QtWidgets.QGridLayout(sbox)
        self.ch_list = QtWidgets.QListWidget()
        self.ch_list.setMaximumWidth(260)
        self.ch_list.currentRowChanged.connect(self.show_chapter)
        sg.addWidget(self.ch_list, 0, 0, 2, 1)
        self.scene_list = QtWidgets.QListWidget()
        self.scene_list.setIconSize(QtCore.QSize(*THUMB))
        self.scene_list.setWordWrap(True)
        self.scene_list.setSpacing(2)
        self.scene_list.setMinimumHeight(220)
        self.scene_list.itemDoubleClicked.connect(lambda _it: self.pick_image())
        sg.addWidget(self.scene_list, 0, 1)
        brow = QtWidgets.QHBoxLayout()
        self.b_image = QtWidgets.QPushButton(tr("🖼 Změnit obrázek…"))
        self.b_image.setToolTip(tr("Obrázek scény: z knihy, ze souboru, nebo titulní karta s názvem kapitoly"))
        self.b_image.clicked.connect(self.pick_image)
        self.b_add = QtWidgets.QPushButton(tr("➕ Nová scéna…"))
        self.b_add.setToolTip(tr("Nová scéna od zvoleného odstavce (např. tam, kde se děj přesune jinam)"))
        self.b_add.clicked.connect(self.add_scene)
        self.b_del = QtWidgets.QPushButton(tr("➖ Odebrat scénu"))
        self.b_del.clicked.connect(self.remove_scene)
        self.b_reset = QtWidgets.QPushButton(tr("↺ Navrhnout znovu"))
        self.b_reset.setToolTip(tr("Scény podle obrázků v kapitole (nová scéna u každého obrázku a asi po minutě)"))
        self.b_reset.clicked.connect(self.reset_scenes)
        for b in (self.b_image, self.b_add, self.b_del, self.b_reset):
            brow.addWidget(b)
        brow.addStretch(1)
        sg.addLayout(brow, 1, 1)
        sg.setColumnStretch(1, 1)
        bl.addWidget(sbox, 1)

        # ---------- nastavení
        form = QtWidgets.QFormLayout()
        self.voice = QtWidgets.QComboBox()
        for key, v in ab.all_voices().items():
            self.voice.addItem(f"{v['name']} – {tr(v['info'])}", key)
        self.voice.setCurrentIndex(max(0, self.voice.findData(cfg.get("audiobook_voice", "jirka"))))
        vrow = QtWidgets.QHBoxLayout()
        vrow.addWidget(self.voice, 1)
        self.multi = QtWidgets.QCheckBox(tr("postavy v dialozích jinými hlasy"))
        self.multi.setToolTip(tr("Hlasy postav se nastavují v okně knihy → Kniha → 🎧 Audiokniha"))
        vrow.addWidget(self.multi)
        form.addRow(tr("Vypravěč:"), vrow)
        orow = QtWidgets.QHBoxLayout()
        self.size = QtWidgets.QComboBox()
        self.size.addItem(tr("720p (1280×720) – rychlejší"), "720p")
        self.size.addItem(tr("1080p (1920×1080) – ostřejší"), "1080p")
        self.size.setCurrentIndex(max(0, self.size.findData(cfg.get("film_size", "720p"))))
        orow.addWidget(self.size)
        self.subs = QtWidgets.QCheckBox(tr("titulky"))
        self.subs.setToolTip(tr("Titulky v MP4 (zapnou se v přehrávači) a vedle i soubor .srt"))
        self.subs.setChecked(cfg.get("film_subtitles", True))
        orow.addWidget(self.subs)
        orow.addSpacing(16)
        orow.addWidget(QtWidgets.QLabel(tr("Kapitoly:")))
        self.ch_from, self.ch_to = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for sb in (self.ch_from, self.ch_to):
            sb.valueChanged.connect(self.update_info)
        orow.addWidget(self.ch_from)
        orow.addWidget(QtWidgets.QLabel(tr("až")))
        orow.addWidget(self.ch_to)
        orow.addStretch(1)
        form.addRow(tr("Video:"), orow)
        bl.addLayout(form)
        self.info = label("", "Hint")
        bl.addWidget(self.info)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        bl.addWidget(self.bar)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        bl.addWidget(self.log)
        run = QtWidgets.QHBoxLayout()
        run.addWidget(label("Připravujeme: 🖌 obrázky kreslené AI zdarma ve vašem počítači (Stable Diffusion) "
                            "a 💬 komiks s bublinami.", "Hint"), 1)
        self.b_open = QtWidgets.QPushButton(tr("📂 Otevřít složku"))
        self.b_open.setVisible(False)
        self.b_open.clicked.connect(self.open_folder)
        self.b_start = QtWidgets.QPushButton(tr("🎬 Vytvořit obrázkový film"))
        self.b_start.setObjectName("Primary")
        self.b_start.clicked.connect(self.start)
        run.addWidget(self.b_open)
        run.addWidget(self.b_start)
        bl.addLayout(run)
        self.folder: Path | None = None
        self.refresh()

    # ------------------------------------------------------------ kniha
    def refresh(self):
        """Kniha z okna knihy (pokud nějaká je otevřená)."""
        ed = getattr(self.win, "editor", None)  # při stavbě okna ještě není
        if ed is not None:
            ed.store_current()
        changed = ed is not self.ed
        self.ed = ed
        proj = ed.project if ed is not None else None
        has = bool(proj and proj.get("chapters"))
        self.body.setEnabled(has)
        if not has:
            self.book_info.setText(tr("Otevřete knihu – film se udělá z knihy, kterou máte v okně knihy "
                                      "(Napsat knihu nebo Čtečka)."))
            self.ch_list.clear()
            self.scene_list.clear()
            self.ci = -1
            return
        title = ed.outline.get("title") or tr("kniha")
        n_img = len(proj.get("images") or {})
        self.book_info.setText(f"<b>{title}</b> – " + tr("{} kapitol, {} obrázků").format(len(proj["chapters"]), n_img))
        names = [t for t, _p in ab.chapter_texts(proj)]
        cur = self.ch_list.currentRow() if not changed else 0
        self.ch_list.blockSignals(True)
        self.ch_list.clear()
        for i, t in enumerate(names):
            self.ch_list.addItem(f"{i + 1}. {t}")
        self.ch_list.blockSignals(False)
        for sb in (self.ch_from, self.ch_to):
            sb.blockSignals(True)
            sb.setRange(1, max(1, len(names)))
            sb.blockSignals(False)
        if changed:
            self.ch_from.setValue(1)
            self.ch_to.setValue(len(names))
            self.multi.setChecked(cs.state(proj)["enabled"])
            self._thumbs.clear()
        self.ci = -1
        self.ch_list.setCurrentRow(min(max(0, cur), len(names) - 1))
        self.update_info()

    def open_book(self):
        import book_import

        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Otevřít knihu"), str(self.win.book.book_dir()),
                                                     book_import.OPEN_FILTER)
        if not f:
            return
        self.win.reader_page.open_independent(f, read=False)
        if self.win.editor is not None and Path(self.win.editor.path) == Path(f):
            self.win.nav.setCurrentRow(self.win.FILM_ROW)  # hotovo hned (projekt knihy) → zpátky k filmu

    # ------------------------------------------------------------ scény
    @property
    def project(self) -> dict | None:
        return self.ed.project if self.ed is not None else None

    def show_chapter(self, ci: int):
        if ci < 0 or not self.project:
            return
        self.ci = ci
        self.scenes = film.scenes_for(self.project, ci)
        self.fill_scenes()

    def _thumb(self, name: str | None) -> QtGui.QIcon:
        title = ""
        if not name and self.ci >= 0:
            title = self.ch_list.item(self.ci).text() if self.ch_list.item(self.ci) else ""
        key = (name, title)
        if key not in self._thumbs:
            data = book_images.get_image(self.project, name) if name else None
            try:
                self._thumbs[key] = QtGui.QIcon(_pixmap(film.scene_picture(data, THUMB, title)))
            except Exception:  # noqa: BLE001 – poškozený obrázek
                self._thumbs[key] = QtGui.QIcon()
        return self._thumbs[key]

    def fill_scenes(self, select: int = 0):
        _t, paras, _i = film.chapter_items(self.project, self.ci)
        self.scene_list.clear()
        for k, s in enumerate(self.scenes):
            end = self.scenes[k + 1]["start"] if k + 1 < len(self.scenes) else len(paras)
            words = sum(len(p.split()) for p in paras[s["start"]:end])
            start = paras[s["start"]] if s["start"] < len(paras) else ""
            where = (tr("odstavec {}").format(end) if end - s["start"] <= 1
                     else tr("odstavce {}–{}").format(s["start"] + 1, end))
            text = (tr("Scéna {} · {} · asi {} s").format(k + 1, where, round(words / 2.3))
                    + "\n„" + (start[:110] + "…" if len(start) > 110 else start) + "“"
                    + ("" if s.get("image") else "\n" + tr("(titulní karta – bez obrázku)")))
            it = QtWidgets.QListWidgetItem(self._thumb(s.get("image")), text)
            self.scene_list.addItem(it)
        self.scene_list.setCurrentRow(min(select, len(self.scenes) - 1))

    def _save(self, select: int = 0):
        film.save_scenes(self.project, self.ci, self.scenes)
        self.ed.dirty = True
        self.fill_scenes(select)

    def pick_image(self):
        k = self.scene_list.currentRow()
        if k < 0 or not self.project:
            return
        menu = QtWidgets.QMenu(self)
        imgs = list((self.project.get("images") or {}).keys())
        sub = menu.addMenu(tr("Obrázek z knihy"))
        sub.setEnabled(bool(imgs))
        for name in imgs:
            a = sub.addAction(self._thumb(name), name)
            a.triggered.connect(lambda _=False, n=name: self._set_image(k, n))
        menu.addAction(tr("Ze souboru…"), lambda: self._image_from_file(k))
        menu.addAction(tr("Titulní karta (bez obrázku)"), lambda: self._set_image(k, None))
        menu.exec(QtGui.QCursor.pos())

    def _set_image(self, k: int, name: str | None):
        self.scenes[k]["image"] = name
        self._save(k)

    def _image_from_file(self, k: int):
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Obrázek scény"), self.win.cfg.get("last_dir", ""),
                                                     tr("Obrázky (*.png *.jpg *.jpeg *.webp *.bmp *.gif)"))
        if not f:
            return
        try:
            data, ext = book_images.shrink(Path(f).read_bytes())
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Obrázek"), tr("Obrázek nejde načíst: {}").format(e))
            return
        self._set_image(k, book_images.add_image(self.project, data, ext))

    def add_scene(self):
        if self.ci < 0 or not self.project:
            return
        _t, paras, _i = film.chapter_items(self.project, self.ci)
        k = max(0, self.scene_list.currentRow())
        cur = self.scenes[k]["start"] if self.scenes else 0
        n, ok = QtWidgets.QInputDialog.getInt(self, tr("Nová scéna"), tr("Od odstavce (1–{}):").format(len(paras)),
                                              min(len(paras), cur + 2), 1, max(1, len(paras)))
        if not ok:
            return
        start = n - 1
        if any(s["start"] == start for s in self.scenes):
            return
        prev = max((s for s in self.scenes if s["start"] < start), key=lambda s: s["start"], default=None)
        self.scenes.append({"start": start, "image": prev["image"] if prev else None})
        self.scenes.sort(key=lambda s: s["start"])
        self._save(next(i for i, s in enumerate(self.scenes) if s["start"] == start))

    def remove_scene(self):
        k = self.scene_list.currentRow()
        if k <= 0:  # první scéna začíná vždy na začátku kapitoly
            return
        del self.scenes[k]
        self._save(k - 1)

    def reset_scenes(self):
        if self.ci < 0 or not self.project:
            return
        _t, paras, images = film.chapter_items(self.project, self.ci)
        self.scenes = film.default_scenes(paras, images, self.project.get("cover"))
        self._save()

    # ------------------------------------------------------------ výroba
    def chapters(self) -> list[int]:
        a, b = sorted((self.ch_from.value(), self.ch_to.value()))
        return list(range(a - 1, b))

    def update_info(self, *_):
        if not self.project:
            return
        minutes = film.estimate_minutes(self.project, self.chapters())
        self.info.setText(tr("Film bude dlouhý asi {} h {} min. Výroba trvá zhruba stejně dlouho jako namluvení "
                             "audioknihy a k tomu skládání videa.").format(int(minutes // 60), int(minutes % 60)))

    def append(self, msg: str):
        bridge().later(lambda: self.log.appendPlainText(msg))

    def start(self):
        if self.busy:
            self.cancel.set()
            self.log.appendPlainText(tr("Zastavuji…"))
            return
        if not self.project:
            return
        self.ed.store_current()
        cfg = self.win.cfg
        cfg["audiobook_voice"] = self.voice.currentData()
        cfg["film_size"], cfg["film_subtitles"] = self.size.currentData(), self.subs.isChecked()
        self.win.save_cfg()
        try:
            synth, voices, plan = ab.voice_set(self.project, self.voice.currentData(),
                                               float(cfg.get("audiobook_rate", 1.0)), cfg.get("engines", {}),
                                               self.multi.isChecked(), cfg.get("audiobook_male", "antonin"),
                                               cfg.get("audiobook_female", "vlasta"))
        except ab.AudiobookError as e:
            QtWidgets.QMessageBox.warning(self, tr("Obrázkový film"), str(e))
            return
        proj, out_dir = self.project, self.ed.export_dir()
        size, subs, chapters = film.SIZES[self.size.currentData()], self.subs.isChecked(), self.chapters()
        self.busy = True
        self.cancel.clear()
        self.b_start.setText(tr("⏹ Zastavit"))
        self.b_open.setVisible(False)
        self.bar.setVisible(True)
        self.bar.setValue(0)
        self.log.clear()

        def work():
            return film.make_film(proj, out_dir, synth, chapters, size, subs, voices, plan, log=self.append,
                                  progress=lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000))),
                                  cancel=self.cancel)

        def done(files, err):
            self.busy = False
            self.b_start.setText(tr("🎬 Vytvořit obrázkový film"))
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            self.folder = files[0].parent
            self.log.appendPlainText(tr("✓ Hotovo: {} videí ve složce {}").format(len(files), self.folder))
            self.b_open.setVisible(True)

        run_bg(work, done, owner=self)

    def open_folder(self):
        if self.folder and hasattr(os, "startfile"):
            os.startfile(str(self.folder))
        elif self.folder:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.folder)))

