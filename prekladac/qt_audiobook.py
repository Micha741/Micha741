"""Okno knihy → Kniha → 🎧 Audiokniha: kapitoly do MP3 hlasem Jirka, Vlasta nebo Antonín – volitelně více hlasy
(vypravěč + postavy v dialozích, mluvčí určí program nebo AI)."""
from __future__ import annotations

import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

import audiobook as ab
import book_images
import cast as cs
from i18n import tr
from qt_common import GpuLine, label, run_bg
from qt_common import bridge
import qt_power
import qt_ribbon as rb


class AudiobookDialog(QtWidgets.QDialog):
    def __init__(self, editor, parent=None, embedded: bool = False, on_done=None):
        """embedded=True: část stránky Média → Audiokniha – bez vlastního okna; karty pásu (ribbon_pages)
        a hlavní tlačítka (actions) si stránka vloží do svého pásu karet. on_done(soubory) po namluvení."""
        super().__init__(parent or editor)
        self.editor = editor
        self.embedded = embedded
        self.on_done = on_done
        self.cancel = threading.Event()
        self.busy = False
        editor.store_current()
        proj = editor.project
        self.setWindowTitle(tr("Audiokniha – {}").format(editor.outline.get("title") or tr("kniha")))
        if embedded:
            self.setWindowFlags(Qt.Widget)
            self._avail = QtGui.QGuiApplication.primaryScreen().availableGeometry()
        else:
            # na menší obrazovce posuvník, tlačítko Maximalizovat roztáhne okno na celou obrazovku
            # Windows u dialogu tlačítko Maximalizovat neukáže – okno se proto chová jako běžné okno
            self.setWindowFlags(Qt.Window | Qt.WindowTitleHint | Qt.WindowSystemMenuHint
                                | Qt.WindowMinMaxButtonsHint | Qt.WindowCloseButtonHint)
            self.setWindowModality(Qt.ApplicationModal)
            screen = (parent or editor).screen() if (parent or editor) is not None else None
            self._avail = (screen or QtGui.QGuiApplication.primaryScreen()).availableGeometry()
            self.resize(min(760, self._avail.width() - 40), min(700, self._avail.height() - 80))
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        # ---- hlasy vypravěče (vlevo) – přepínače pod sebou, s posuvníkem
        vbox = QtWidgets.QGroupBox(tr("Hlas vypravěče"))
        vg = QtWidgets.QVBoxLayout(vbox)
        vlist = QtWidgets.QWidget()
        grid = QtWidgets.QGridLayout(vlist)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setVerticalSpacing(2)
        vscroll = QtWidgets.QScrollArea()
        vscroll.setWidgetResizable(True)
        vscroll.setFrameShape(QtWidgets.QFrame.NoFrame)
        vscroll.setWidget(vlist)
        vg.addWidget(vscroll, 1)
        self.voice_buttons: dict[str, QtWidgets.QRadioButton] = {}
        self.voice_grid = grid
        self.voices = {}
        self._add_voices(ab.all_voices())
        grid.setRowStretch(len(self.voice_buttons) + 50, 1)
        last = (editor.app_cfg or {}).get("audiobook_voice", "jirka")
        self.voice_buttons.get(last, self.voice_buttons["jirka"]).setChecked(True)
        self.b_sample = QtWidgets.QPushButton(tr("▶ Ukázka hlasu"))
        self.b_sample.setToolTip(tr("Přehraje krátkou větu zvoleným hlasem a rychlostí"))
        self.b_sample.clicked.connect(self.play_sample)
        self.b_import = QtWidgets.QPushButton(tr("📥 Přidat hlas Piper…"))
        self.b_import.setToolTip(tr("Hotový hlas Piper (soubor .onnx a vedle něj .onnx.json) – pak je tady, ve čtečce "
                                    "i u postav; funguje bez internetu"))
        self.b_import.clicked.connect(self.import_voice)
        # ---- nastavení do pásu karet
        self.rate = QtWidgets.QDoubleSpinBox()
        self.rate.setRange(0.7, 1.5)
        self.rate.setSingleStep(0.05)
        self.rate.setValue(float((editor.app_cfg or {}).get("audiobook_rate", 1.0)))
        self.rate.setSuffix(" ×")
        self.rate.setToolTip(tr("Rychlost řeči (1 × = běžná)"))
        n = len(proj["chapters"])
        self.ch_from, self.ch_to = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for sb in (self.ch_from, self.ch_to):
            sb.setRange(1, max(1, n))
            sb.valueChanged.connect(self.update_info)
        self.ch_to.setValue(n)
        self.bitrate = QtWidgets.QComboBox()
        for kbps, text in ((64, "64 kb/s – nejmenší soubory"), (96, "96 kb/s – doporučeno pro řeč"), (128, "128 kb/s")):
            self.bitrate.addItem(tr(text), kbps)
        self.bitrate.setCurrentIndex(1)
        self.folder = QtWidgets.QLabel(str(editor.export_dir()))
        self.folder.setObjectName("Hint")
        self.folder.setToolTip(self.folder.text())
        self.folder.setMaximumWidth(320)
        self.cache_info = QtWidgets.QLabel()
        self.cache_info.setObjectName("Hint")
        self.cache_info.setToolTip(tr("Každá namluvená věta se uloží. Po úpravě knihy se namluví jen změněné věty a "
                                      "obrázkový film použije hotové namluvení – limit Azure / Google se nečerpá "
                                      "znovu. Věty nepoužité {} dní se mažou samy.").format(ab.CACHE_DAYS))
        b_clear = QtWidgets.QPushButton(tr("🗑 Smazat uložené"))
        b_clear.setToolTip(tr("Smaže uložené namluvené věty (uvolní místo na disku; další namluvení pak čerpá limit "
                              "služby znovu)"))
        b_clear.clicked.connect(self.clear_cache)
        cast = self._cast_box(proj)
        self.b_start = QtWidgets.QPushButton(tr("🎧 Namluvit"))
        self.b_start.setDefault(True)
        self.b_start.clicked.connect(self.start)
        self.b_open = QtWidgets.QPushButton(tr("📂 Otevřít složku"))
        self.b_open.setVisible(False)
        self.b_close = QtWidgets.QPushButton(tr("Zavřít"))
        self.b_close.clicked.connect(self.reject)
        self.b_full = QtWidgets.QPushButton(tr("⛶ Na celou obrazovku"))
        self.b_full.setToolTip(tr("Roztáhnout okno na celou obrazovku (znovu = původní velikost)"))
        self.b_full.clicked.connect(self.toggle_full)
        home = rb.row(
            rb.group(tr("Kapitoly"), [tr("Od:"), self.ch_from], [tr("Do:"), self.ch_to]),
            rb.group(tr("Vypravěč"), [tr("Rychlost:"), self.rate], [self.b_sample, self.b_import]),
            rb.group(tr("Postavy"), [self.cast_on, self.b_cast_sample]))
        cast_tab = rb.row(
            rb.group(tr("Hlasy postav"), [tr("Mužské:"), self.male], [tr("Ženské:"), self.female]),
            rb.group(tr("Kdo mluví"), [self.b_find, None], [self.b_ai, self.ai_service]),
            rb.group(tr("Poslech"), [self.b_cast_sample2]))
        save_tab = rb.row(
            rb.group(tr("Soubor MP3"), [tr("Kvalita:"), self.bitrate], [tr("Uloží se do:"), self.folder]),
            rb.group(tr("Uložené věty"), [self.cache_info], [b_clear]))
        if embedded:  # pás karet má stránka Média → Audiokniha (spolu s kartami hotové audioknihy)
            self.ribbon_pages = [(tr("🎙 Namluvit"), home), (tr("👥 Postavy"), cast_tab),
                                 (tr("💾 MP3"), save_tab)]
            self.b_close.setText(tr("■ Zastavit"))
            self.b_close.setVisible(False)
            self.b_full.setVisible(False)
            self.actions = [self.b_start, self.b_close, self.b_open]
            self.ribbon = None
        else:
            top, self.ribbon = rb.bar([(tr("Domů"), home), (tr("👥 Postavy"), cast_tab),
                                       (tr("💾 Uložení"), save_tab)],
                                      tr("Audiokniha"), [self.b_start, self.b_open, self.b_close, self.b_full])
            outer.addWidget(top)
        # ---- pracovní plocha: hlasy vlevo, postavy vpravo
        split = QtWidgets.QSplitter(Qt.Horizontal)
        split.setChildrenCollapsible(False)
        split.addWidget(vbox)
        split.addWidget(cast)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        body = QtWidgets.QWidget()
        bl = QtWidgets.QVBoxLayout(body)
        bl.setContentsMargins(8, 6, 8, 0)
        bl.addWidget(split, 1)
        outer.addWidget(body, 1)
        self.info = label("", "Hint")
        for b in self.voice_buttons.values():
            b.toggled.connect(self.update_info)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumHeight(110)
        outer.addWidget(rb.bottom(self.info, self.bar, GpuLine(self.bar), qt_power.ShutdownBox(), self.log))
        self.rate.valueChanged.connect(self.update_info)
        self._show_cache()
        self.update_info()

    def _add_voices(self, voices: dict) -> list[str]:
        """Přidá hlasy, které v nabídce ještě nejsou (přepínač vypravěče); vrátí jejich klíče."""
        new = [k for k in voices if k not in self.voices]
        for key in new:
            v = voices[key]
            self.voices[key] = v
            n = len(self.voice_buttons)
            rb = QtWidgets.QRadioButton(f"{v['name']} – {tr(v['info'])}")
            rb.setToolTip(rb.text())
            self.voice_grid.addWidget(rb, n, 0)  # pod sebou (vedle tabulky postav)
            self.voice_buttons[key] = rb
            if hasattr(self, "info"):
                rb.toggled.connect(self.update_info)
        return new

    def import_voice(self):
        from qt_voice_studio import import_voice_dialog

        if not import_voice_dialog(self):
            return
        new = self._add_voices(ab.all_voices())
        for key in new:
            for cb in (self.male, self.female):
                cb.addItem(self.voices[key]["name"], key)
        if new:
            self.voice_buttons[new[-1]].setChecked(True)
            self.fill_table()

    def toggle_full(self):
        if self.isMaximized():
            self.showNormal()
        else:
            self.showMaximized()

    def changeEvent(self, e):
        super().changeEvent(e)
        if e.type() == QtCore.QEvent.WindowStateChange:
            self.b_full.setText(tr("🗗 Zmenšit") if self.isMaximized() else tr("⛶ Na celou obrazovku"))

    def showEvent(self, e):
        super().showEvent(e)
        if not self.embedded and not self.isMaximized():  # celé okno i s tlačítky na obrazovce (ne pod hlavním panelem Windows)
            g, a = self.frameGeometry(), self._avail
            x = min(max(g.left(), a.left()), max(a.left(), a.right() - g.width()))
            y = min(max(g.top(), a.top()), max(a.top(), a.bottom() - g.height()))
            if (x, y) != (g.left(), g.top()):
                self.move(x, y)

    # ------------------------------------------------------------ více hlasů
    SERVICES = {"Claude": "claude", "Google Gemini": "gemini", "OpenAI-kompatibilní": "openai",
                "Ollama (v počítači)": "ollama", "llama.cpp (v počítači)": "llamacpp"}

    def _cast_box(self, proj) -> QtWidgets.QGroupBox:
        cfg = self.editor.app_cfg or {}
        self.cast = cs.state(proj)
        box = QtWidgets.QGroupBox(tr("Postavy v dialozích jinými hlasy  "))
        box.setCheckable(True)
        box.setChecked(self.cast["enabled"])
        box.toggled.connect(self._cast_toggled)
        self.cast_box = box
        # zapnutí i na pásu karet (Domů) – stejné jako zaškrtnutí u rámečku
        self.cast_on = QtWidgets.QCheckBox(tr("👥 Postavy jinými hlasy"))
        self.cast_on.setToolTip(tr("Vypravěč čte text, postavy svoje repliky (hlasy na kartě 👥 Postavy)"))
        self.cast_on.setChecked(self.cast["enabled"])
        self.cast_on.toggled.connect(box.setChecked)
        box.toggled.connect(lambda on: self.cast_on.isChecked() != on and self.cast_on.setChecked(on))
        g = QtWidgets.QGridLayout(box)
        g.addWidget(label("Vypravěč čte text, postavy svoje repliky. Kdo mluví, pozná program podle uvozovací věty "
                          "(„řekla Marie“) – přesněji to určí AI (👥 Postavy → Kdo mluví). Postavy z osnovy knihy "
                          "se načtou samy.", "Hint"), 0, 0, 1, 4)
        self.male, self.female = QtWidgets.QComboBox(), QtWidgets.QComboBox()
        for cb, key, default in ((self.male, "male", "antonin"), (self.female, "female", "vlasta")):
            for k, v in self.voices.items():
                cb.addItem(v["name"], k)
            cb.setCurrentIndex(max(0, cb.findData(self.cast[key] or cfg.get(f"audiobook_{key}", default))))
            cb.currentIndexChanged.connect(self._cast_changed)
        self.table = QtWidgets.QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels([tr("Postava"), tr("Pohlaví"), tr("Replik"), tr("Hlas")])
        self.table.verticalHeader().setVisible(False)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QtWidgets.QHeaderView.Stretch)
        hh.setSectionResizeMode(1, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(2, QtWidgets.QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QtWidgets.QHeaderView.Fixed)
        self.table.setColumnWidth(3, 160)
        self.table.setMinimumHeight(140)
        g.addWidget(self.table, 1, 0, 1, 4)
        g.setRowStretch(1, 1)
        self.b_find = QtWidgets.QPushButton(tr("🔍 Najít postavy"))
        self.b_find.setToolTip(tr("Najde postavy v textu podle uvozovacích vět (zdarma, bez internetu)"))
        self.b_find.clicked.connect(self.find_cast)
        self.b_ai = QtWidgets.QPushButton(tr("🤖 Určit mluvčí pomocí AI"))
        self.b_ai.setToolTip(tr("AI projde zvolené kapitoly a ke každé replice určí postavu – i tam, kde chybí "
                                "„řekl“. Výsledek se uloží do knihy."))
        self.b_ai.clicked.connect(self.ai_cast)
        self.ai_service = QtWidgets.QComboBox()
        for text, key in self.SERVICES.items():
            self.ai_service.addItem(text, key)
        self.ai_service.setCurrentIndex(max(0, self.ai_service.findData(cfg.get("book_service", "claude"))))
        self.b_cast_sample = QtWidgets.QPushButton(tr("▶ Ukázka s postavami"))
        self.b_cast_sample.setToolTip(tr("Přečte první rozhovor ve zvolených kapitolách všemi hlasy"))
        self.b_cast_sample.clicked.connect(self.play_cast_sample)
        self.b_cast_sample2 = QtWidgets.QPushButton(self.b_cast_sample.text())
        self.b_cast_sample2.setToolTip(self.b_cast_sample.toolTip())
        self.b_cast_sample2.clicked.connect(self.play_cast_sample)
        self.cast_info = label("", "Hint")
        g.addWidget(self.cast_info, 2, 0, 1, 4)
        self.fill_table()
        return box

    def _chapter_list(self):
        chs = ab.chapter_texts(self.editor.project)
        return [p for _t, p in chs]

    def fill_table(self):
        chapters = self._chapter_list()
        ai = {ci: m for ci in range(len(chapters)) if (m := cs.ai_map_for(self.cast, ci, chapters[ci]))}
        st = cs.stats(chapters, self.cast["chars"], ai)
        self.table.blockSignals(True)
        self.table.setRowCount(0)
        names = sorted(self.cast["chars"], key=lambda n: -st["by"].get(n, 0))
        for name in names:
            info = self.cast["chars"][name]
            r = self.table.rowCount()
            self.table.insertRow(r)
            it = QtWidgets.QTableWidgetItem(name)
            it.setFlags(it.flags() & ~QtCore.Qt.ItemIsEditable)
            self.table.setItem(r, 0, it)
            gcb = QtWidgets.QComboBox()
            for text, key in ((tr("muž"), "m"), (tr("žena"), "f"), ("?", "?")):
                gcb.addItem(text, key)
            gcb.setCurrentIndex(max(0, gcb.findData(info.get("gender", "?"))))
            gcb.currentIndexChanged.connect(lambda _i, n=name, w=gcb: self._set_char(n, "gender", w.currentData()))
            self.table.setCellWidget(r, 1, gcb)
            cnt = QtWidgets.QTableWidgetItem(str(st["by"].get(name, 0)))
            cnt.setFlags(cnt.flags() & ~QtCore.Qt.ItemIsEditable)
            self.table.setItem(r, 2, cnt)
            vcb = QtWidgets.QComboBox()
            vcb.addItem(tr("podle pohlaví"), "")
            vcb.addItem(tr("vypravěč"), cs.NARRATOR)
            for k, v in self.voices.items():
                vcb.addItem(v["name"], k)
            vcb.setCurrentIndex(max(0, vcb.findData(info.get("voice", ""))))
            vcb.currentIndexChanged.connect(lambda _i, n=name, w=vcb: self._set_char(n, "voice", w.currentData()))
            self.table.setCellWidget(r, 3, vcb)
        self.table.blockSignals(False)
        generic = st["by"].get("@m", 0) + st["by"].get("@f", 0)
        self.cast_info.setText(tr("Přímá řeč: {} replik – {} postavám, {} jen podle pohlaví, {} neurčených (čte "
                                  "vypravěč). Kapitol s mluvčími od AI: {}.").format(
            st["lines"], st["lines"] - generic - st["unknown"], generic, st["unknown"], len(ai)))

    def _set_char(self, name, key, value):
        self.cast["chars"].setdefault(name, {})[key] = value
        self._cast_changed()

    def _cast_toggled(self, on):
        self.cast["enabled"] = on
        self._cast_changed()

    def _cast_changed(self, *_):
        self.cast["male"], self.cast["female"] = self.male.currentData(), self.female.currentData()
        cs.save_state(self.editor.project, self.cast)
        self.editor.mark_changed()
        if hasattr(self, "info"):
            self.update_info()

    def find_cast(self):
        self.cast["chars"] = cs.find_characters(self._chapter_list(), self.cast["chars"])
        self._cast_changed()
        self.fill_table()
        self.append(tr("✓ Postavy nalezené ({}) a uložené v knize.").format(len(self.cast["chars"])))

    def _ai_complete(self):
        import app as core
        import book_writer as bw
        from claude_client import DEFAULT_MODEL

        cfg = self.editor.app_cfg or {}
        svc = self.ai_service.currentData()
        engines = cfg.get("engines", {})
        if svc == "claude":
            c = engines.get("claude", {})
            key = c.get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
            if not key:
                raise ab.AudiobookError(tr("Chybí Claude API klíč – zadejte ho v Nastavení, nebo vedle tlačítka vyberte jinou AI (Ollama, Gemini)."))
            backend = bw.ClaudeBackend(key, c.get("model") or DEFAULT_MODEL, "čeština", self.append, self.cancel)
            return backend.complete
        eng = core.make_engine(svc, "čeština", engines.get(svc, {}), "")
        return lambda system, user, schema, max_tokens: eng._complete_json(
            system, [{"text": user}], schema, max_tokens=max_tokens, temperature=0.1)

    def ai_cast(self):
        try:
            complete = self._ai_complete()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Určit mluvčí"), str(e))
            return
        chapters = self._chapter_list()
        idx = [i for i in self.chapters() if i < len(chapters) and chapters[i]]
        todo = [i for i in idx if cs.ai_map_for(self.cast, i, chapters[i]) is None]
        if not todo:
            QtWidgets.QMessageBox.information(self, tr("Určit mluvčí"), tr(
                "Zvolené kapitoly už mají mluvčí určené pomocí AI (a jejich text se od té doby nezměnil)."))
            return
        chars = sum(len(p) for i in todo for p in chapters[i])
        if QtWidgets.QMessageBox.question(self, tr("Určit mluvčí"), tr(
                "AI projde {} kapitol (asi {} znaků textu) službou {}.\nU placené služby se platí podle "
                "množství textu (zhruba jako překlad stejného textu). Pokračovat?").format(
                len(todo), f"{chars:,}".replace(",", " "), self.ai_service.currentText())) \
                != QtWidgets.QMessageBox.Yes:
            return
        self.busy = True
        self.cancel.clear()
        self.b_ai.setEnabled(False)
        self.b_start.setEnabled(False)
        self._show_stop(True)
        self.bar.setVisible(True)
        self.bar.setValue(0)
        cast_now = dict(self.cast["chars"])

        def work():
            results = {}
            for k, i in enumerate(todo):
                if self.cancel.is_set():
                    break
                self.append(tr("🤖 Kapitola {}: určuji mluvčí…").format(i + 1))
                amap, new = cs.ai_attribute(chapters[i], cast_now, complete, self.append, self.cancel)
                cast_now.update(new)
                results[i] = amap
                # hotová kapitola se hned uloží do knihy – po zastavení nebo chybě se nic neztratí
                bridge().later(lambda i=i, amap=amap, new=dict(new): self._ai_chapter_done(chapters, i, amap, new))
                bridge().later(lambda f=(k + 1) / len(todo): self.bar.setValue(int(f * 1000)))
            return results, cast_now

        def done(res, err):
            self.busy = False
            self.b_ai.setEnabled(True)
            self.b_start.setEnabled(True)
            self._show_stop(False)
            n = self._ai_done_count
            if err:
                self.log.appendPlainText("✗ " + str(err) + (tr(" – mluvčí z {} hotových kapitol zůstali uložení v "
                                                            "knize.").format(n) if n else ""))
            elif res:
                self.log.appendPlainText(tr("✓ Mluvčí určeni v {} kapitolách a uloženi v knize – zkontrolujte hlasy "
                                            "postav.").format(n))

        self._ai_done_count = 0

        run_bg(work, done, owner=self)

    def _ai_chapter_done(self, chapters, i: int, amap: dict, new: dict):
        """Mluvčí jedné kapitoly od AI: hned do knihy (sama se uloží), tabulka postav se obnoví."""
        self.cast["ai"][str(i)] = {"hash": cs.text_hash(chapters[i]), "map": amap}
        for n, v in new.items():
            self.cast["chars"].setdefault(n, v)
        self._ai_done_count = getattr(self, "_ai_done_count", 0) + 1
        if not self.cast_box.isChecked():
            self.cast_box.setChecked(True)  # uloží i zapnutí
        else:
            self._cast_changed()
        self.fill_table()
        self.append(tr("   ✓ kapitola {}: mluvčí uloženi").format(i + 1))

    def voice_set(self, cfg, force: bool = False):
        """(synth vypravěče, {klíč: synth} pro všechny použité hlasy, plán) – plán None = jeden hlas."""
        narrator, rate = self.voice(), self.rate.value()
        synth = ab.make_synth(narrator, rate, cfg.get("engines", {}))
        if not (force or self.cast_box.isChecked()):
            return synth, None, None
        roles = cs.roles_for(self.cast, narrator)
        keys = {roles["male"], roles["female"], *roles["chars"].values()} - {narrator, cs.NARRATOR, ""}
        voices = {narrator: synth}
        for k in keys:
            voices[k] = ab.make_synth(k, rate, cfg.get("engines", {}))
        return synth, voices, cs.make_plan(self.cast, narrator)

    def play_cast_sample(self):
        import tempfile
        import wave

        cfg = self.editor.app_cfg if self.editor.app_cfg is not None else {}
        try:
            synth, voices, plan = self.voice_set(cfg, force=True)
        except ab.AudiobookError as e:
            QtWidgets.QMessageBox.warning(self, tr("Ukázka"), str(e))
            return
        chapters = self._chapter_list()
        pick = None
        for ci in self.chapters():
            paras = chapters[ci] if ci < len(chapters) else []
            first = next((k for k, p in enumerate(paras) if any(s["k"] == "s" for s in cs.split_paragraph(p))), None)
            if first is not None:
                pick = (ci, paras[max(0, first - 1):first + 5])
                break
        if pick is None:
            QtWidgets.QMessageBox.information(self, tr("Ukázka"), tr("Ve zvolených kapitolách není přímá řeč."))
            return
        ci, paras = pick
        out = str(Path(tempfile.gettempdir()) / "prekladac-ukazka-postavy.wav")
        for b in (self.b_cast_sample, self.b_cast_sample2):
            b.setEnabled(False)

        def work():
            params, pcm = ab.chapter_pcm("", paras, synth, 0, self.cancel, plan(ci, paras), voices)
            with wave.open(out, "wb") as w:
                w.setnchannels(params[0])
                w.setsampwidth(params[1])
                w.setframerate(params[2])
                w.writeframes(pcm)

        def done(_res, err):
            for b in (self.b_cast_sample, self.b_cast_sample2):
                b.setEnabled(True)
            if err:
                QtWidgets.QMessageBox.warning(self, tr("Ukázka"), str(err))
                return
            try:
                import tts_win

                tts_win.WavPlayer().play(out)
            except Exception as e:  # noqa: BLE001 – přehrávání jen ve Windows
                self.log.appendPlainText(tr("Ukázku nejde přehrát: {}").format(e))

        run_bg(work, done, owner=self)

    def voice(self) -> str:
        return next(k for k, rb in self.voice_buttons.items() if rb.isChecked())

    def chapters(self) -> list[int]:
        a, b = sorted((self.ch_from.value(), self.ch_to.value()))
        return list(range(a - 1, b))

    def _show_cache(self):
        mb = ab.cache_size() / 1e6
        self.cache_info.setText(tr("{} MB na disku – hotové věty se znovu nenamlouvají").format(
            f"{mb:,.0f}".replace(",", " ")))

    def clear_cache(self):
        if QtWidgets.QMessageBox.question(self, tr("Audiokniha"), tr(
                "Smazat uložené namluvené věty? Další namluvení (i obrázkový film) pak bude znovu čerpat limit Azure / "
                "Google.")) != QtWidgets.QMessageBox.Yes:
            return
        ab.clear_cache()
        self._show_cache()
        self.update_info()

    def update_info(self, *_):
        if not hasattr(self, "info"):  # volá se už při stavbě okna (rozsah kapitol)
            return
        chars = ab.count_chars(self.editor.project, self.chapters())
        minutes = chars / 15 / 60  # asi 15 znaků za sekundu
        text = tr("{} znaků, asi {} h {} min poslechu.").format(f"{chars:,}".replace(",", " "), int(minutes // 60),
                                                               int(minutes % 60))
        kind = self.voices[self.voice()]["kind"]
        new = ab.new_chars(self.editor.project, self.chapters(), self.voice(), self.rate.value())
        if new is not None and new < chars:
            text += " " + tr("Už namluveno a uložené: {} znaků – nově se namluví jen asi {} znaků.").format(
                f"{chars - new:,}".replace(",", " "), f"{new:,}".replace(",", " "))
            chars = new
        if kind == "google":
            text += " " + (tr("Google Chirp 3 HD je zdarma do 1 milionu znaků měsíčně (pak asi 30 USD za milion) – "
                              "tahle část se do limitu vejde, pokud jste ho tento měsíc nevyčerpali jinde.")
                           if chars <= ab.GOOGLE_FREE_CHARS else
                           tr("⚠ Víc než 1 milion znaků – nad bezplatný měsíční limit Google Chirp 3 HD se platí asi "
                              "30 USD za každý další milion znaků (tahle část asi {} USD).").format(
                               f"{(chars - ab.GOOGLE_FREE_CHARS) * 30 / 1_000_000:.0f}"))
        if kind == "azure":
            text += " " + (tr("Azure je zdarma do 500 000 znaků měsíčně – tahle část se do limitu vejde.")
                           if chars <= ab.AZURE_FREE_CHARS else
                           tr("⚠ Víc než 500 000 znaků – překročí bezplatný měsíční limit Azure (F0 pak přestane "
                              "fungovat do konce měsíce). Zvolte méně kapitol nebo hlas Jirka."))
        self.info.setText(text)

    def play_sample(self):
        """Krátká ukázka zvoleného hlasu (Windows přehraje WAV)."""
        import tempfile

        cfg = self.editor.app_cfg if self.editor.app_cfg is not None else {}
        try:
            synth = ab.make_synth(self.voice(), self.rate.value(), cfg.get("engines", {}))
        except ab.AudiobookError as e:
            QtWidgets.QMessageBox.warning(self, tr("Audiokniha"), str(e))
            return
        title = self.editor.outline.get("title") or tr("kniha")
        text = tr("Dobrý den, takhle bude znít audiokniha {}. Příjemný poslech.").format(title)
        out = str(Path(tempfile.gettempdir()) / "prekladac-ukazka-hlasu.wav")
        self.b_sample.setEnabled(False)

        def done(_res, err):
            self.b_sample.setEnabled(True)
            if err:
                QtWidgets.QMessageBox.warning(self, tr("Ukázka hlasu"), str(err))
                return
            try:
                import tts_win

                tts_win.WavPlayer().play(out)
            except Exception as e:  # noqa: BLE001 – přehrávání jen ve Windows
                self.log.appendPlainText(tr("Ukázku nejde přehrát: {}").format(e))

        run_bg(lambda: synth(text, out), done, owner=self)

    def append(self, msg: str):
        bridge().later(lambda: self.log.appendPlainText(msg))

    def start(self):
        cfg = self.editor.app_cfg if self.editor.app_cfg is not None else {}
        voice, rate = self.voice(), self.rate.value()
        cfg["audiobook_voice"], cfg["audiobook_rate"] = voice, rate
        cfg["audiobook_male"], cfg["audiobook_female"] = self.male.currentData(), self.female.currentData()
        try:
            synth, voices, plan = self.voice_set(cfg)
        except ab.AudiobookError as e:
            QtWidgets.QMessageBox.warning(self, tr("Audiokniha"), str(e))
            return
        proj = self.editor.project
        cover = book_images.get_image(proj, proj.get("cover") or "") if proj.get("cover") else None
        self.busy = True
        self.cancel.clear()
        self.b_start.setEnabled(False)
        self._show_stop(True)
        self.bar.setVisible(True)
        self.bar.setValue(0)
        out_dir = self.editor.export_dir()

        def work():
            return ab.make_audiobook(proj, out_dir, synth, self.chapters(), self.bitrate.currentData(), cover,
                                     log=self.append, progress=lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000))),
                                     cancel=self.cancel, voices=voices, plan=plan)

        def done(files, err):
            self.busy = False
            self.b_start.setEnabled(True)
            self._show_stop(False)
            if qt_power.finished(self, not err, tr("Audiokniha"), self.log.appendPlainText):
                return
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            self.files = files
            self.log.appendPlainText(tr("✓ Hotovo: {} souborů ve složce {}").format(len(files), files[0].parent))
            self._show_cache()
            self.update_info()
            self.b_open.setVisible(True)
            try:
                self.b_open.clicked.disconnect()
            except (RuntimeError, TypeError):
                pass
            self.b_open.clicked.connect(lambda: os.startfile(str(files[0].parent)) if hasattr(os, "startfile") else None)
            if self.on_done is not None:
                self.on_done(files)

        run_bg(work, done, owner=self)

    def _show_stop(self, on: bool):
        """Během namlouvání nebo určování mluvčích: tlačítko ■ Zastavit (ve stránce se ukáže, v okně Zavřít →
        Zastavit)."""
        if self.embedded:
            self.b_close.setVisible(on)
        else:
            self.b_close.setText(tr("■ Zastavit") if on else tr("Zavřít"))

    def reject(self):
        if self.busy:
            self.cancel.set()
            self.log.appendPlainText(tr("Zastavuji po dokončení věty…"))
            return
        if self.embedded:  # Esc ve stránce nic nezavírá
            return
        super().reject()
