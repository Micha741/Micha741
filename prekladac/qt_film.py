"""Levý panel → 🎞 Média → 🎬 Obrázkový film: obrázkový film (obrázková audiokniha) z knihy otevřené v okně knihy.

Kapitola = jedno video MP4: obrázky z knihy s pomalým pohybem kamery, hlas vypravěče (i postavy jinými hlasy)
a titulky. Scény a jejich obrázky jde upravit; uloží se do knihy."""
from __future__ import annotations

import copy
import io
import os
import threading
from pathlib import Path

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt

import audiobook as ab
import book_images
import cast as cs
import film
import image_ai as iai
from i18n import tr
import qt_power
import qt_ribbon as rb
from qt_common import GpuLine, bridge, label, run_bg

THUMB = (192, 108)


def _pixmap(im) -> QtGui.QPixmap:
    buf = io.BytesIO()
    im.save(buf, "PNG")
    pm = QtGui.QPixmap()
    pm.loadFromData(buf.getvalue())
    return pm


def share_draw_engine(win, engine: str, source=None) -> None:
    """Na čem kreslit (grafická karta / procesor / Gemini) je jedno nastavení pro komiks, film i Nastavení:
    změna jinde se hned projeví všude. Běží-li kreslení Stable Diffusion a přepne se grafická karta ↔ procesor,
    rozkreslený obrázek se přeruší a nakreslí znovu na nové volbě (ne až po restartu programu)."""
    cfg = win.cfg
    old = cfg.get("draw_engine", "sd-gpu")
    cfg["draw_engine"] = engine
    win.save_cfg()
    media = getattr(win, "media_page", None)
    pages = [p for p in (getattr(media, "film", None), getattr(media, "comic", None)) if p is not None]
    for p in pages:
        if p is not source:
            p.set_draw_engine(engine)
    box = getattr(getattr(win, "settings", None), "sd_box", None)
    if box is not None and box is not source and engine in iai.SD_ASSET:
        box.set_engine(engine)
    if old != engine and old in iai.SD_ASSET and engine in iai.SD_ASSET:
        busy = [p for p in pages if p.busy]
        for p in busy:
            p._engine_switch = True
        if busy:
            iai.stop_all()  # rozkreslený obrázek se nakreslí znovu na nové volbě


class AiDraw:
    """Kreslení obrázků AI (Stable Diffusion / Gemini) – společné pro obrázkový film a komiks.
    Třída stránky dodá háčky _draw_items, _draw_current, _draw_text, _draw_missing, _draw_key, _draw_save
    a má atributy win, project, busy, cancel, bar, append(), _busy()."""
    DRAW_WHAT = "obrázek"
    DRAW_WHAT_4 = "obrázek"

    def _draw_context(self, k: int) -> str:
        """Děj před obrázkem k (pro AI, která píše popis) – stránka ho může dodat."""
        return ""

    SERVICES = {"Claude": "claude", "Google Gemini": "gemini", "OpenAI-kompatibilní": "openai",
                "Ollama (v počítači)": "ollama", "llama.cpp (v počítači)": "llamacpp"}

    def _ai_tabs(self, cfg) -> list[tuple[str, QtWidgets.QWidget]]:
        """Karty pásu „Kreslení AI“ a „Prostředí“ (společné pro komiks i film)."""
        self.draw_engine = QtWidgets.QComboBox()
        for key, (text, tip) in iai.ENGINES.items():
            self.draw_engine.addItem(tr(text), key)
            self.draw_engine.setItemData(self.draw_engine.count() - 1, tr(tip), Qt.ToolTipRole)
        self.draw_engine.setCurrentIndex(max(0, self.draw_engine.findData(cfg.get("draw_engine", "sd-gpu"))))
        self.draw_engine.currentIndexChanged.connect(self._engine_changed)
        self.draw_engine.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.draw_engine.setMinimumContentsLength(18)  # okno se vejde i na menší obrazovku
        self.style = QtWidgets.QComboBox()
        self.style.addItems(list(iai.STYLES))
        self.style.setCurrentText(cfg.get("draw_style", "Knižní ilustrace"))
        self.style.setToolTip(tr("Styl obrázků – pro celou knihu stejný, ať obrázky k sobě ladí"))
        self.style.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.style.setMinimumContentsLength(10)
        self.prompt_label = QtWidgets.QLabel(tr("popis píše:"))
        self.prompt_service = QtWidgets.QComboBox()
        for text, key in self.SERVICES.items():
            self.prompt_service.addItem(text, key)
        self.prompt_service.setCurrentIndex(max(0, self.prompt_service.findData(
            cfg.get("draw_prompt_service") or cfg.get("book_service", "claude"))))
        self.prompt_service.setToolTip(tr("AI, která z textu scény napíše popis obrázku (Ollama = zdarma "
                                          "v počítači)"))
        self.prompt_service.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.prompt_service.setMinimumContentsLength(10)
        self.b_prompt = QtWidgets.QPushButton(tr("✏ Popis…"))
        self.b_prompt.setToolTip(tr("Upravit popis obrázku (prázdný = napíše ho AI)"))
        self.b_prompt.clicked.connect(self.edit_prompt)
        self.b_draw = QtWidgets.QPushButton(tr("🖌 Nakreslit") + " " + tr(self.DRAW_WHAT_4))
        self.b_draw.setToolTip(tr("Nakreslí obrázek (znovu = jiný obrázek)"))
        self.b_draw.clicked.connect(lambda: self.draw_items(all_missing=False))
        self.b_draw_all = QtWidgets.QPushButton(tr("🖌 Nakreslit chybějící"))
        self.b_draw_all.setToolTip(tr("Nakreslí obrázky všude, kde chybí vlastní obrázek – v této kapitole, nebo v kapitolách od–do "
                                      "(pokračuje sama další kapitolou)"))
        self.b_draw_all.clicked.connect(lambda: self.draw_items(all_missing=True))
        self.b_describe = QtWidgets.QPushButton(tr("🤖 Napsat popisy"))
        self.b_describe.setToolTip(tr("AI napíše popis obrázku ke všem scénám / panelům, které ho ještě nemají – "
                                      "v této kapitole, nebo v kapitolách od–do. Uvidíte ho, můžete upravit a pak "
                                      "jen kreslit"))
        self.b_describe.clicked.connect(self.describe_all)
        self.b_test = QtWidgets.QPushButton(tr("🧪 Vyzkoušet"))
        self.b_test.setToolTip(tr("Nakreslí jeden zkušební obrázek zvolenou cestou (do knihy se nedá) a ukáže, "
                                  "jestli kreslení funguje a jak dlouho trvá"))
        self.b_test.clicked.connect(self.test_draw)
        self.b_model = QtWidgets.QPushButton(tr("🧩 Model…"))
        self.b_model.clicked.connect(self.choose_model)
        self._model_tip()
        self.auto_draw = QtWidgets.QCheckBox(tr("Pak rovnou kreslit"))
        self.auto_draw.setToolTip(tr("Až AI dopíše scénář nebo popisy obrázků, začne se samo kreslit (Ollama se "
                                     "uvolní z grafické karty a kreslí Stable Diffusion / FLUX) – nemusíte nic "
                                     "přepínat ani vypínat"))
        self.auto_draw.setChecked(bool(cfg.get("draw_auto_after_ai", True)))
        self.auto_draw.toggled.connect(self._auto_draw_toggled)
        lab = QtWidgets.QLabel(tr("🌍 Prostředí:"))
        lab.setToolTip(tr("Prostředí příběhu pro všechny obrázky knihy – doba, místo, roční období, oblečení, "
                          "atmosféra. AI ho přidá ke každému popisu obrázku, aby obrázky držely svět příběhu."))
        self.setting_edit = QtWidgets.QPlainTextEdit()
        self.setting_edit.setPlaceholderText(tr("Prostředí příběhu (např. středověká horská vesnice, zima, "
                                                "večer, lucerny) – u knihy napsané v programu se vezme shrnutí "
                                                "z osnovy, můžete ho upravit nebo doplnit"))
        self.setting_edit.setFixedHeight(58)
        self.setting_edit.setMinimumWidth(420)
        self.setting_edit.setToolTip(lab.toolTip())
        self.setting_edit.textChanged.connect(self._setting_edited)
        self.b_setting = QtWidgets.QPushButton(tr("↺ Z osnovy"))
        self.b_setting.setToolTip(tr("Vrátí prostředí podle shrnutí příběhu z osnovy knihy"))
        self.b_setting.clicked.connect(self.setting_from_outline)
        self.b_setting_ai = QtWidgets.QPushButton(tr("🤖 Z knihy"))
        self.b_setting_ai.setToolTip(tr("AI (zvolená u „popis píše“) přečte začátek knihy a napíše prostředí "
                                        "příběhu – hodí se hlavně u knih bez osnovy (EPUB, DOCX, přepis audioknihy)"))
        self.b_setting_ai.clicked.connect(self.setting_from_book)
        lab_l = QtWidgets.QLabel(tr("👤 Vzhled:"))
        lab_l.setToolTip(tr("Pevný vzhled postav pro všechny obrázky knihy – v popisu obrázku stačí napsat [Jméno] "
                            "a program místo něj vloží vždy stejný popis, ať je scéna jakákoli. Určí ho AI na "
                            "začátku, sám ho můžete upravit (jedna postava na řádek, anglicky: Jméno: postava | "
                            "obvyklé oblečení). Oblečení i pohyb rukou a nohou se mění podle scény – "
                            "[Jméno: hooded cloak] = jiné oblečení v této scéně."))
        self.looks_edit = QtWidgets.QPlainTextEdit()
        self.looks_edit.setPlaceholderText(tr("Jméno: postava | obvyklé oblečení – napište sami (i česky), nebo 📖 Z osnovy, "
                                              "🤖 Z knihy; AI ho jinak určí na začátku prvního scénáře"))
        self.looks_edit.setFixedHeight(58)
        self.looks_edit.setMinimumWidth(420)
        self.looks_edit.setToolTip(lab_l.toolTip())
        self.looks_edit.textChanged.connect(self._looks_edited)
        self.b_looks_ai = QtWidgets.QPushButton(tr("🤖 Z knihy"))
        self.b_looks_ai.setToolTip(tr("AI (zvolená u „popis píše“) přečte knihu a určí přesný vzhled každé postavy "
                                      "(věk, postava, vlasy, oči, oblečení) a místa děje – nahradí ty současné"))
        self.b_looks_ai.clicked.connect(self.looks_from_book)
        self.b_looks_outline = QtWidgets.QPushButton(tr("📖 Z osnovy"))
        self.b_looks_outline.setToolTip(tr("Bez AI: doplní postavy z osnovy knihy (jméno a popis) a jména z vícehlasé "
                                           "audioknihy – postavy, které už vzhled mají, se nezmění. Popis může být "
                                           "i česky, pro Stable Diffusion se přeloží sám."))
        self.b_looks_outline.clicked.connect(self.looks_from_outline)
        self.audience = QtWidgets.QComboBox()
        for key, text in iai.AUDIENCES.items():
            self.audience.addItem(tr(text), key)
        self.audience.setToolTip(tr("Pro koho jsou obrázky této knihy. Pro všechny = Stable Diffusion nekreslí nahotu. "
                                    "Pro dospělé = dospělé postavy smí být podle scény i svlečené (ne sexuálně "
                                    "explicitní). Děti a mladiství jsou vždy oblečení."))
        self.audience.currentIndexChanged.connect(self._audience_changed)
        lab_p = QtWidgets.QLabel(tr("🏠 Místa:"))
        lab_p.setToolTip(tr("Místa, kde se děj opakuje (pokoj, dům, ulice…) – v popisu obrázku stačí {Místo} nebo "
                            "{Místo: pohled od dveří, večer} a program vloží vždy stejný vzhled místa. Jedno místo "
                            "na řádek: Název: popis anglicky."))
        self.places_edit = QtWidgets.QPlainTextEdit()
        self.places_edit.setPlaceholderText(tr("Název: popis místa (anglicky) – určí ho AI spolu se vzhledem postav"))
        self.places_edit.setFixedHeight(58)
        self.places_edit.setMinimumWidth(360)
        self.places_edit.setToolTip(lab_p.toolTip())
        self.places_edit.textChanged.connect(self._places_edited)
        self.b_refs = QtWidgets.QPushButton(tr("🖼 Karty postav a míst…"))
        self.b_refs.setToolTip(tr("Postava se nakreslí jednou (zepředu, z boku, zezadu) a místo jednou (prázdné). "
                                  "Obrázky se pak kreslí podle těchto karet – postava i místnost zůstanou stejné, mění "
                                  "se jen postoj a úhel pohledu. Umí Gemini, FLUX.2 klein a FLUX.1 Kontext."))
        self.b_refs.clicked.connect(self.open_refs)
        self.b_place_add = QtWidgets.QPushButton(tr("➕ Přidat místo"))
        self.b_place_add.setToolTip(tr("Hotová místa děje (byt, kancelář, restaurace, park…), byt nebo dům "
                                       "s místnostmi a místnost k jakémukoli místu (Byt – koupelna, Dům – garáž). "
                                       "V popisu obrázku pak stačí {Byt – koupelna} nebo {Kancelář: u okna, večer}; "
                                       "místnost dostane i popis bytu, ke kterému patří. Popis jde dál upravit."))
        menu = QtWidgets.QMenu(self.b_place_add)
        menu.aboutToShow.connect(lambda m=menu: self._fill_place_menu(m))
        self.b_place_add.setMenu(menu)
        self.b_place_tree = QtWidgets.QPushButton(tr("🗂 Strom míst…"))
        self.b_place_tree.setToolTip(tr("Místa a jejich místnosti přehledně ve stromu (Byt ▸ Koupelna, Dům ▸ Koupelna). "
                                        "Místnost přetáhněte myší k jinému bytu či domu; místo přetáhněte na panel / "
                                        "scénu nebo do popisu obrázku – vloží se přesný název, koupelny se nespletou."))
        self.b_place_tree.clicked.connect(self.open_places)
        self.b_place_fill = QtWidgets.QPushButton(tr("📍 Doplnit místa"))
        self.b_place_fill.setToolTip(tr("AI (zvolená u „popis píše“) přečte scénář a ke každému panelu / scéně "
                                        "přiřadí místo ze stromu míst – Byt › koupelna, nebo Dům › koupelna. Text "
                                        "scénáře se nemění, ručně vybraná místa (📍 vpravo nad popisem) zůstanou."))
        self.b_place_fill.clicked.connect(lambda: self.fill_places())
        self.b_refs2 = QtWidgets.QPushButton(self.b_refs.text())
        self.b_refs2.setToolTip(self.b_refs.toolTip())
        self.b_refs2.clicked.connect(self.open_refs)
        self._engine_changed()
        draw_tab = rb.row(
            rb.group(tr("Kreslí"), [tr("🖌 Kreslit AI:"), self.draw_engine, self.b_model],
                     [tr("Styl:"), self.style, self.b_test]),
            rb.group(tr("Popisy obrázků"), [self.prompt_label, self.prompt_service],
                     [self.b_prompt, self.b_describe]),
            rb.group(tr("Kreslit"), [self.b_draw, self.b_draw_all], [self.auto_draw]))
        setting_tab = rb.row(
            rb.group(tr("Prostředí příběhu (pro všechny obrázky)"), [lab, self.setting_edit],
                     [None, self.b_setting_ai]),
            rb.group(tr("Obnovit"), [self.b_setting]))
        looks_tab = rb.row(
            rb.group(tr("Vzhled postav (stejný na všech obrázcích)"), [lab_l, self.looks_edit],
                     [None, self.b_looks_ai, self.b_looks_outline]),
            rb.group(tr("Pro koho"), [self.audience], [self.b_refs]))
        places_tab = rb.row(
            rb.group(tr("Místa děje (stejná na všech obrázcích)"), [lab_p, self.places_edit],
                     [None, self.b_place_add, self.b_place_tree, self.b_place_fill, self.b_refs2]))
        self.tempo_box = QtWidgets.QComboBox()
        for key, text in film.TEMPOS.items():
            self.tempo_box.addItem(tr(text), key)
        self.tempo_box.setToolTip(tr("⏩ Tempo děje pro komiks i obrázkový film této knihy. Vypnuto = jako dosud "
                                     "(podrobně, panel asi na 80–150 slov). Svižné / rychlé = méně panelů a scén a "
                                     "každý obrázek musí ukázat nový okamžik, který posouvá děj – nic se neopakuje. "
                                     "Platí pro nový scénář od AI, nové popisy obrázků a ↺ Navrhnout znovu."))
        self.tempo_box.currentIndexChanged.connect(self._tempo_changed)
        tempo_tab = rb.row(
            rb.group(tr("Tempo děje (komiks i film)"), [tr("⏩ Tempo:"), self.tempo_box],
                     [None, label(tr("méně opakování, děj jde dopředu"), "Hint", wrap=False)]),
            *self._tempo_groups())
        return [(tr("🖌 Kreslení AI"), draw_tab), (tr("🌍 Prostředí"), setting_tab), (tr("👤 Postavy"), looks_tab),
                (tr("🏠 Místa"), places_tab), (tr("⏩ Tempo"), tempo_tab)]

    def _tempo_groups(self) -> list:
        """Další skupiny na kartě ⏩ Tempo (obrázkový film přidá 📝 Zkrácený film)."""
        return []

    def _tempo_changed(self):
        proj = self.project
        if not proj:
            return
        key = self.tempo_box.currentData() or ""
        if key == film.tempo(proj):
            return
        if key:
            proj["tempo"] = key
        else:
            proj.pop("tempo", None)
        ed = getattr(self, "ed", None)
        if ed is not None:
            ed.mark_changed()
        self._looks_to_others()
        self.append(tr("⏩ Tempo: {} – platí pro nový scénář od AI, nové popisy obrázků a ↺ Navrhnout znovu; hotové "
                       "panely a scény zůstávají.").format(self.tempo_box.currentText()))

    def _enable(self, on: bool):
        """Bez knihy jde jen otevřít knihu – pracovní plocha a karty pro knihu jsou šedé."""
        self.body.setEnabled(on)
        for w in getattr(self, "_book_parts", []):
            w.setEnabled(on)

    def _auto_draw_toggled(self, on: bool):
        self.win.cfg["draw_auto_after_ai"] = bool(on)
        self.win.save_cfg()

    def _after_ai(self, chapters: list[int]):
        """Po scénáři / popisech od AI: kreslení se spustí samo (je-li zapnuté „Pak rovnou kreslit“)."""
        if not self.auto_draw.isChecked() or self.cancel.is_set():
            return
        self.append(tr("↪ Text je hotový – spouštím kreslení ({}).").format(self.draw_engine.currentText()))
        QtCore.QTimer.singleShot(0, lambda: self.draw_items(all_missing=True, chapters=chapters))

    def _missing_script(self, chapters: list[int]) -> list[int]:
        """Kapitoly bez napsaného scénáře (háček stránky – komiks)."""
        return []

    TEST_PROMPT = "a red apple on a wooden table, soft daylight, simple illustration"

    def test_draw(self):
        """🧪 Vyzkoušet: jeden zkušební obrázek – funguje Stable Diffusion / Gemini a jak rychle?"""
        import time

        if self.busy:
            return
        engine = self.draw_engine.currentData()
        name = self.draw_engine.currentText()
        if not self._confirm_downloads(engine):
            return
        cfg = self.win.cfg
        self._busy(True)
        self.append(tr("🧪 Zkouším kreslit: {}…").format(name))
        start = time.monotonic()

        def done(res, err):
            self._busy(False)
            secs = int(time.monotonic() - start)
            if err:
                self.append("✗ " + str(err))
                QtWidgets.QMessageBox.warning(self, tr("Vyzkoušet kreslení"), tr(
                    "Kreslení nefunguje ({}):\n{}").format(name, err))
                return
            self.append(tr("✓ Kreslení funguje: {} – obrázek za {} s.").format(name, secs))
            dlg = QtWidgets.QDialog(self)
            dlg.setWindowTitle(tr("Vyzkoušet kreslení"))
            lay = QtWidgets.QVBoxLayout(dlg)
            lay.addWidget(label(tr("✓ Kreslení funguje: <b>{}</b><br>Zkušební obrázek byl hotový za {} s "
                                   "(první obrázek trvá déle – načítá se model).").format(name, secs)))
            pic = QtWidgets.QLabel()
            pm = QtGui.QPixmap()
            pm.loadFromData(res[0])
            pic.setPixmap(pm.scaled(480, 320, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            pic.setAlignment(Qt.AlignCenter)
            lay.addWidget(pic)
            bb = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok)
            bb.accepted.connect(dlg.accept)
            lay.addWidget(bb)
            self._test_dialog = dlg  # pro testy
            dlg.exec()

        run_bg(lambda: iai.draw(self.TEST_PROMPT, engine, cfg, self.append, self.cancel), done, owner=self)

    def _model_tip(self):
        self.b_model.setToolTip(tr("Model Stable Diffusion: {}\nVýchozí sd-turbo je rychlý, ale složitější scény "
                                   "kreslí hůř. Můžete vybrat lepší stažený model (.safetensors, .gguf, .ckpt), "
                                   "např. DreamShaper 8.").format(iai.model_label(self.win.cfg)))

    def choose_model(self, path: str | None = None):
        """🧩 Model…: vlastní model Stable Diffusion ze souboru, nebo zpět výchozí sd-turbo."""
        cfg = self.win.cfg
        if path is None:
            menu = QtWidgets.QMenu(self)
            a_file = menu.addAction(tr("📂 Vybrat soubor modelu…"))
            a_flux = menu.addAction(tr("⚡ FLUX.1 schnell (kvalitnější, pomalejší, asi 12 GB)"))
            a_flux.setEnabled(cfg.get("sd_model") != iai.FLUX_KEY)
            a_kontext = menu.addAction(tr("🖼 FLUX.1 Kontext – kreslí podle karet postav a míst (asi 7 GB navíc)"))
            a_kontext.setToolTip(tr("Postava i místo zůstanou podle 🖼 karet stejné, mění se postoj a úhel pohledu. "
                                    "Pomalejší (asi 1–3 minuty na obrázek). Licence FLUX.1 [dev] Non-Commercial – "
                                    "jen pro nekomerční použití."))
            a_kontext.setEnabled(cfg.get("sd_model") != iai.KONTEXT_KEY)
            extra = {}
            for key, m in iai.EXTRA_MODELS.items():  # další modely (každý je jeden záznam v image_ai)
                a = menu.addAction(tr(m["menu"]))
                a.setToolTip(tr(m["tip"]))
                a.setEnabled(cfg.get("sd_model") != key)
                extra[a] = key
            menu.setToolTipsVisible(True)
            a_def = menu.addAction(tr("↺ Výchozí sd-turbo (rychlý)"))
            a_def.setEnabled(bool(cfg.get("sd_model")))
            act = menu.exec(self.b_model.mapToGlobal(self.b_model.rect().bottomLeft()))
            if act is a_def:
                path = ""
            elif act is a_flux:
                path = iai.FLUX_KEY
            elif act is a_kontext:
                path = iai.KONTEXT_KEY
            elif act in extra:
                path = extra[act]
            elif act is a_file:
                path, _f = QtWidgets.QFileDialog.getOpenFileName(
                    self, tr("Model Stable Diffusion"), str(Path(cfg.get("sd_model") or iai.sd_dir()).parent),
                    tr("Model Stable Diffusion (*.safetensors *.gguf *.ckpt)"))
                if not path:
                    return
            else:
                return
        if path:
            cfg["sd_model"] = path
        else:
            cfg.pop("sd_model", None)
        self.win.save_cfg()
        self._model_tip()
        self.append(tr("🧩 Model pro kreslení: {}").format(iai.model_label(cfg)))

    def set_draw_engine(self, engine: str):
        """Změna z jiné stránky nebo z Nastavení (bez dalšího šíření)."""
        i = self.draw_engine.findData(engine)
        if i >= 0 and i != self.draw_engine.currentIndex():
            self._engine_syncing = True
            try:
                self.draw_engine.setCurrentIndex(i)
            finally:
                self._engine_syncing = False

    def _engine_changed(self, *_):
        self.b_model.setVisible(self.draw_engine.currentData() in iai.SD_ASSET)
        if not getattr(self, "_engine_syncing", False) and hasattr(self, "win"):
            new = self.draw_engine.currentData()
            if new != self.win.cfg.get("draw_engine", "sd-gpu"):
                if self.busy and new in iai.SD_ASSET:
                    self.append(tr("↪ Přepnuto na {} – rozkreslený obrázek se nakreslí znovu.").format(
                        self.draw_engine.currentText()))
                share_draw_engine(self.win, new, source=self)
        try:
            k = self._draw_current()
        except AttributeError:  # stránka se ještě staví
            return
        if k >= 0:
            self._show_prompt(k)

    def describe_all(self, chapters: list[int] | None = None):
        """Popisy obrázků (jen kde chybí) – v této kapitole, nebo v kapitolách od–do. Píše je AI zvolená
        v „popis píše“. Pak (je-li zapnuté „Pak rovnou kreslit“) se samo kreslí."""
        if self.busy or not self.project or not self._draw_items():
            return
        chapters = chapters or self._ask_chapters(tr("🤖 Napsat popisy"))
        if not chapters:
            return
        kind = self._prompt_kind()
        # přeskočí, kde už je obrázek (nekreslí se) nebo jakýkoli popis (vlastní ani od AI se nepřepíše)
        todo, lists = self._chapter_jobs(chapters, lambda items, k: self._missing_of(items, k)
                                         and not (items[k].get("prompt") or "").strip())
        total = sum(len(v) for v in lists.values())
        skipped = total - len(todo)
        if not todo:
            QtWidgets.QMessageBox.information(self, tr("Popis obrázku"),
                                              tr("Všude už je obrázek nebo popis – není co psát."))
            return
        if skipped:
            self.append(tr("ℹ Přeskakuji {} s obrázkem nebo popisem, píšu {} popisů.").format(skipped, len(todo)))
        try:
            complete = self._ai_complete()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Popis obrázku"), str(e))
            return
        cfg = self.win.cfg
        cfg["draw_prompt_service"] = self.prompt_service.currentData()
        self.win.save_cfg()
        proj, style = self.project, self.style.currentText()
        texts = {(ci, k): self._text_of(ci, lists[ci], k) for ci, k in todo}
        ctxs = {(ci, k): self._context_of(ci, lists[ci], k) for ci, k in todo}
        many = len(chapters) > 1
        self._busy(True)

        def work():
            self._ensure_looks(complete, proj)
            for n, (ci, k) in enumerate(todo, 1):
                if self.cancel.is_set():
                    raise iai.ImageError(tr("Zastaveno."))
                self.append(self._chapter_prefix(ci, many) + tr("🤖 Popis {} {} ({} z {})…").format(
                    tr(self.DRAW_WHAT), k + 1, n, len(todo)))
                prompt = iai.scene_prompt(complete, texts[ci, k], proj, style, ctxs[ci, k])
                bridge().later(lambda ci=ci, k=k, prompt=prompt: self._update_item(
                    proj, ci, lists[ci], k, {"prompt": prompt, "prompt_for": kind, "prompt_ai": True}))
                bridge().later(lambda n=n: self.bar.setValue(int(n / len(todo) * 1000)))

        def done(_res, err):
            self._busy(False)
            if err:
                self.append("✗ " + str(err))
                return
            if self.auto_draw.isChecked():
                self.append(tr("✓ Popisy obrázků jsou hotové."))
                self._after_ai(chapters)
            else:
                self.append(tr("✓ Popisy obrázků jsou hotové – teď stačí 🖌 Nakreslit chybějící."))

        run_bg(work, done, owner=self)

    # ------------------------------------------------------------ víc kapitol najednou
    def _ask_chapters(self, title: str) -> list[int] | None:
        """Jen tato kapitola, nebo kapitoly od–do (kreslení a popisy pokračují samy další kapitolou)."""
        n = len(self.project.get("chapters") or [])
        if n <= 1 or self.ci < 0:
            return [self.ci]
        d = QtWidgets.QDialog(self)
        d.setWindowTitle(title)
        lay = QtWidgets.QVBoxLayout(d)
        row = QtWidgets.QHBoxLayout()
        a, b = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for w in (a, b):
            w.setRange(1, n)
        a.setValue(self.ci + 1)
        b.setValue(n)
        row.addWidget(QtWidgets.QLabel(tr("Kapitoly od:")))
        row.addWidget(a)
        row.addWidget(QtWidgets.QLabel(tr("do")))
        row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(label(tr("Program jde kapitolu po kapitole a přeskočí, co už je hotové – po zastavení stačí "
                               "spustit znovu a pokračuje, kde skončil."), "Hint"))
        # dvě jasná tlačítka místo přepínače (dřív zůstalo „jen tato kapitola“, i když se vyplnilo od–do)
        bb = QtWidgets.QDialogButtonBox()
        b_range = bb.addButton("", QtWidgets.QDialogButtonBox.AcceptRole)
        b_one = bb.addButton(tr("Jen kapitola {}").format(self.ci + 1), QtWidgets.QDialogButtonBox.ActionRole)
        bb.addButton(QtWidgets.QDialogButtonBox.Cancel)
        b_range.setDefault(True)

        def show_range(*_):
            lo, hi = sorted((a.value(), b.value()))
            b_range.setText(tr("Kapitoly {}–{}").format(lo, hi) if lo != hi else tr("Kapitola {}").format(lo))

        a.valueChanged.connect(show_range)
        b.valueChanged.connect(show_range)
        show_range()
        choice = []
        b_one.clicked.connect(lambda: (choice.append("one"), d.accept()))
        bb.accepted.connect(d.accept)
        bb.rejected.connect(d.reject)
        lay.addWidget(bb)
        self._chapters_dialog = d  # pro testy
        self._chapters_widgets = (b_one, b_range, a, b)
        if d.exec() != QtWidgets.QDialog.Accepted:
            return None
        if choice:
            return [self.ci]
        lo, hi = sorted((a.value(), b.value()))
        return list(range(lo - 1, hi))

    def _chapter_jobs(self, chapters: list[int], want) -> tuple[list[tuple[int, int]], dict[int, list[dict]]]:
        """[(kapitola, položka)] k udělání a seznamy scén / panelů těch kapitol (otevřená kapitola = živý seznam)."""
        jobs, lists = [], {}
        for ci in chapters:
            items = self._draw_items() if ci == self.ci else self._items_of(ci)
            lists[ci] = items
            jobs += [(ci, k) for k in range(len(items)) if want(items, k)]
        return jobs, lists

    def _chapter_prefix(self, ci: int, many: bool) -> str:
        return tr("Kapitola {} – ").format(ci + 1) if many else ""

    def _update_item(self, proj, ci: int, items: list[dict], k: int, upd: dict, drop=()):
        """Hotový popis / obrázek do scény / panelu – v otevřené kapitole i v ostatních (uloží se do knihy)."""
        if proj is not self.project:
            return
        if ci == self.ci:
            items = self._draw_items()
        else:
            # kapitola, která je zavřená (i když ji uživatel mezitím otevřel a zase přešel jinam):
            # vzít aktuální uložený stav, ať se nepřepíše starší kopií z doby spuštění
            fresh = self._items_of(ci)
            if len(fresh) == len(items):
                items = fresh
        if k >= len(items):
            return
        items[k].update(upd)
        for f in drop:
            items[k].pop(f, None)
        if ci == self.ci:
            cur = self._draw_current()
            self._draw_save(cur if cur >= 0 else k)
        else:
            self._store_of(ci, items)

    # háčky stránky pro libovolnou kapitolu (výchozí = jen otevřená kapitola)
    def _items_of(self, ci: int) -> list[dict]:
        return self._draw_items()

    def _text_of(self, ci: int, items: list[dict], k: int) -> str:
        return self._draw_text(k)

    def _context_of(self, ci: int, items: list[dict], k: int) -> str:
        return self._draw_context(k)

    def _missing_of(self, items: list[dict], k: int) -> bool:
        return self._draw_missing(k)

    def _store_of(self, ci: int, items: list[dict]) -> None:
        self._draw_save(k=0)

    def _prompt_kind(self) -> str:
        return "gemini" if self.draw_engine.currentData() == "gemini" else "sd"

    def _make_prompt_edit(self) -> QtWidgets.QPlainTextEdit:
        """Pole „Popis obrázku“ u vybrané scény / panelu – píše se rovnou, po kliknutí na další se ukáže jeho popis."""
        ed = QtWidgets.QPlainTextEdit()
        ed.setPlaceholderText(tr("🖼 Popis obrázku – pište rovnou sem (i česky). Prázdné = popis napíše AI z textu "
                                 "při kreslení."))
        ed.setToolTip(tr("Popis obrázku vybrané položky: co má být na obrázku. Ukládá se samo; ✏ Popis… nabídne "
                         "text z knihy a popis od AI."))
        ed.textChanged.connect(self._prompt_edited)
        self.prompt_edit = ed
        return ed

    def _text_and_prompt_tabs(self, text_widget: QtWidgets.QWidget, text_title: str) -> QtWidgets.QWidget:
        """Text (scénář panelu / text scény) a popis obrázku na dvou záložkách – každý má celé místo,
        i dlouhý popis jde pohodlně psát a číst. Na záložce popisu je vidět, jestli popis je (✓)."""
        tabs = QtWidgets.QTabWidget()
        tabs.setDocumentMode(True)
        tabs.addTab(text_widget, tr(text_title))
        tabs.addTab(self._make_prompt_edit(), tr("🖼 Popis obrázku"))
        tabs.setTabToolTip(1, tr("Co má být na obrázku – pište i česky; prázdné = popis napíše AI při kreslení"))
        self.text_tabs = tabs
        self.prompt_edit.textChanged.connect(self._prompt_tab_title)
        try:
            tabs.setCurrentIndex(int(self.win.cfg.get("draw_text_tab", 0) or 0))
        except (AttributeError, ValueError):
            pass
        tabs.currentChanged.connect(self._text_tab_changed)
        box = QtWidgets.QWidget()  # 📍 místo obrázku nad záložkami (v rohu by záložkám vzalo místo)
        vl = QtWidgets.QVBoxLayout(box)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(2)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(QtWidgets.QLabel(tr("Místo:")))
        row.addWidget(self._make_place_box(), 1)
        vl.addLayout(row)
        vl.addWidget(tabs, 1)
        return box

    # ------------------------------------------------------------ 📍 místo okénka (ze stromu míst)
    def _make_place_box(self) -> QtWidgets.QComboBox:
        box = QtWidgets.QComboBox()
        box.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        box.setMinimumContentsLength(12)
        box.setToolTip(tr("📍 Kde se tento obrázek odehrává – místo ze stromu míst (Byt › koupelna, Dům › "
                          "koupelna). AI pak při popisu obrázku místa nesplete. „Jako předchozí“ = platí místo "
                          "předchozího obrázku v kapitole (scéna pokračuje). Místa umí doplnit i 📍 Doplnit "
                          "místa na kartě 🏠 Místa a sama je určí i AI při psaní scénáře."))
        box.activated.connect(self._place_chosen)
        self.place_box = box
        return box

    def _show_place_box(self, k: int):
        box = getattr(self, "place_box", None)
        if box is None:
            return
        proj = self.project
        items = self._draw_items() if proj else []
        ok = bool(proj) and 0 <= k < len(items) and bool(iai.places(proj))
        box.blockSignals(True)
        box.clear()
        if ok:
            name, own = iai.item_place(proj, items, k)
            inherit = iai.item_place(proj, items, k - 1)[0] if k > 0 else None
            box.addItem(tr("📍 jako předchozí: {}").format(iai.place_label(inherit)) if inherit
                        else tr("📍 bez místa"), "")
            for text, n in iai.place_choices(proj):
                box.addItem(text, n)
            box.setCurrentIndex(max(0, box.findData(name)) if own else 0)
        else:
            box.addItem(tr("📍 místo") if not proj or iai.places(proj) else tr("📍 (kniha nemá místa)"), "")
        box.setEnabled(ok and not getattr(self, "busy", False))
        box.blockSignals(False)

    def _place_chosen(self, i: int):
        self.set_place(self._draw_current(), self.place_box.itemData(i) or None)

    def set_place(self, k: int, name: str | None):
        """📍 Místo okénka k vybrané ručně (None = jako předchozí okénko) – {místo} v popisu se upraví."""
        items = self._draw_items() if self.project and not self.busy else []
        if not iai.set_item_place(self.project, items, k, name, manual=True):
            return
        self._draw_save(k)
        self.append(tr("📍 {} {}: {}").format(tr(self.DRAW_WHAT).capitalize(), k + 1,
                                              iai.place_label(name) if name else tr("jako předchozí")))

    def _place_suffix(self, item: dict) -> str:
        """Do seznamu panelů / scén: „ · 📍 Dům › koupelna“ u okénka s vlastním místem."""
        name = iai.own_place(self.project, item) if self.project else None
        return " · 📍 " + iai.place_label(name) if name else ""

    def fill_places(self, chapters: list[int] | None = None):
        """📍 Doplnit místa: AI ke každému panelu / scéně přiřadí místo ze stromu míst. Text scénáře ani ručně
        vybraná místa se nemění; {místo} v popisech obrázků se upřesní."""
        proj = self.project
        if self.busy or not proj or not self._draw_items():
            return
        if not iai.places(proj):
            self.append(tr("📍 Kniha zatím nemá místa – přidejte je na kartě 🏠 Místa (➕ Přidat místo)."))
            return
        chapters = chapters or self._ask_chapters(tr("📍 Doplnit místa"))
        if not chapters:
            return
        try:
            complete = self._ai_complete()
        except Exception as e:  # noqa: BLE001
            self.append("✗ " + str(e))
            return
        self.win.cfg["draw_prompt_service"] = self.prompt_service.currentData()
        self.win.save_cfg()
        _todo, lists = self._chapter_jobs(chapters, lambda items, k: False)
        texts = {ci: [self._text_of(ci, items, k) for k in range(len(items))] for ci, items in lists.items()}
        self._busy(True)
        many = len(chapters) > 1

        def work():
            out = {}
            for ci in chapters:
                if self.cancel.is_set():
                    raise iai.ImageError(tr("Zastaveno."))
                self.append(self._chapter_prefix(ci, many) + tr("📍 Určuji místa ({} obrázků)…").format(
                    len(texts[ci])))
                out[ci] = iai.assign_places(complete, proj, texts[ci], self.append, self.cancel)
                bridge().later(lambda ci=ci, got=out[ci]: self._places_assigned(proj, ci, lists[ci], got))
            return out

        def done(_res, err):
            self._busy(False)
            self.append("✗ " + str(err) if err else tr("✓ Místa jsou doplněná – změnit je jde u každého "
                                                        "obrázku vpravo nahoře (📍)."))

        run_bg(work, done, owner=self)

    def _places_assigned(self, proj, ci: int, items: list[dict], got: list[str | None]) -> int:
        """Místa od AI do panelů / scén (ručně vybraná zůstanou). Vrátí, kolika se místo nastavilo."""
        if proj is not self.project:
            return 0
        if ci == self.ci:
            items = self._draw_items()
        n = 0
        for k, name in enumerate(got[:len(items)]):
            if items[k].get("place_manual"):
                continue
            if name and name != items[k].get("place"):
                iai.set_item_place(proj, items, k, name, manual=False)
                n += 1
            elif not name and items[k].get("place"):
                iai.set_item_place(proj, items, k, None)
        self._store_of(ci, items)
        if ci == self.ci:
            self._draw_save(max(0, self._draw_current()))
        self.append(tr("   📍 kapitola {}: místo u {} obrázků").format(ci + 1, n))
        return n

    def _prompt_tab_title(self):
        tabs = getattr(self, "text_tabs", None)
        if tabs is not None:
            have = bool(self.prompt_edit.toPlainText().strip())
            tabs.setTabText(1, tr("🖼 Popis obrázku") + (" ✓" if have else ""))

    def _text_tab_changed(self, i: int):
        self.win.cfg["draw_text_tab"] = i  # komiks i film otevřou stejnou záložku
        for p in (getattr(getattr(self.win, "media_page", None), n, None) for n in ("film", "comic")):
            tabs = getattr(p, "text_tabs", None)
            if p is not self and tabs is not None and tabs.currentIndex() != i:
                tabs.blockSignals(True)
                tabs.setCurrentIndex(i)
                tabs.blockSignals(False)

    # ------------------------------------------------------------ prostředí příběhu (pro všechny obrázky knihy)
    def _show_setting(self):
        proj = self.project
        self.setting_edit.blockSignals(True)
        self.setting_edit.setPlainText(iai.story_setting(proj) if proj else "")
        self.setting_edit.blockSignals(False)
        self.setting_edit.setEnabled(bool(proj))
        self.b_setting.setEnabled(bool(proj) and "picture_setting" in proj)

    def _setting_edited(self):
        proj = self.project
        if not proj:
            return
        text = self.setting_edit.toPlainText().strip()
        if text == iai.default_setting(proj).strip():
            proj.pop("picture_setting", None)  # beze změny = shrnutí z osnovy (i když se osnova později upraví)
        else:
            proj["picture_setting"] = text
        self.b_setting.setEnabled("picture_setting" in proj)
        ed = getattr(self, "ed", None)
        if ed is not None:
            ed.mark_changed()

    def setting_from_book(self):
        proj = self.project
        if self.busy or not proj:
            return
        try:
            complete = self._ai_complete()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Prostředí příběhu"), str(e))
            return
        self.win.cfg["draw_prompt_service"] = self.prompt_service.currentData()
        self.win.save_cfg()
        self._busy(True)
        self.append(tr("🤖 Píšu prostředí příběhu z textu knihy…"))

        def done(text, err):
            self._busy(False)
            if err:
                self.append("✗ " + str(err))
                return
            if self.project is proj:
                self.setting_edit.setPlainText(text)  # uloží se jako vlastní prostředí
            else:
                proj["picture_setting"] = text
            self.append(tr("✓ Prostředí příběhu je napsané – můžete ho upravit."))

        run_bg(lambda: iai.write_setting(complete, proj), done, owner=self)

    def setting_from_outline(self):
        proj = self.project
        if proj:
            proj.pop("picture_setting", None)
            self._show_setting()
            ed = getattr(self, "ed", None)
            if ed is not None:
                ed.mark_changed()

    # ------------------------------------------------------------ 👤 pevný vzhled postav (pro všechny obrázky knihy)
    def _show_looks(self):
        edit = getattr(self, "looks_edit", None)
        if edit is None:
            return
        text = iai.looks_text(self.project) if self.project else ""
        if edit.toPlainText().strip() != text:
            edit.blockSignals(True)
            edit.setPlainText(text)
            edit.blockSignals(False)
        edit.setEnabled(bool(self.project))
        self.b_looks_ai.setEnabled(bool(self.project) and not self.busy)
        text = iai.places_text(self.project) if self.project else ""
        if self.places_edit.toPlainText().strip() != text:
            self.places_edit.blockSignals(True)
            self.places_edit.setPlainText(text)
            self.places_edit.blockSignals(False)
        self.places_edit.setEnabled(bool(self.project))
        self._refresh_places_dlg()
        i = self.audience.findData(iai.audience(self.project))
        if self.audience.currentIndex() != i:
            self.audience.blockSignals(True)
            self.audience.setCurrentIndex(i)
            self.audience.blockSignals(False)
        self.audience.setEnabled(bool(self.project))
        i = max(0, self.tempo_box.findData(film.tempo(self.project)))
        if self.tempo_box.currentIndex() != i:
            self.tempo_box.blockSignals(True)
            self.tempo_box.setCurrentIndex(i)
            self.tempo_box.blockSignals(False)
        self._show_short()

    def _show_short(self):
        pass

    def _audience_changed(self):
        proj = self.project
        if not proj:
            return
        key = self.audience.currentData()
        if key == iai.audience(proj):
            return
        if key == "adults" and not self._adult_terms_ok():
            self._show_looks()  # nesouhlas = zůstane „Pro všechny“
            return
        if key == "all":
            proj.pop("audience", None)
        else:
            proj["audience"] = key
        ed = getattr(self, "ed", None)
        if ed is not None:
            ed.mark_changed()
        self._looks_to_others()

    ADULT_TERMS = 1  # verze podmínek v LICENCE.txt

    def _adult_terms_ok(self) -> bool:
        """„Pro dospělé“: autor potvrdí, že za obsah odpovídá on (jednou; znovu jen po změně podmínek)."""
        cfg = self.win.cfg
        if cfg.get("adult_terms") == self.ADULT_TERMS:
            return True
        msg = tr(
            "Obrázky pro dospělé – odpovědnost autora\n\n"
            "• Dospělé postavy smí být podle děje i svlečené; sexuálně explicitní obrázky program nevytváří.\n"
            "• Za obsah, který vytvoříte a komukoli zpřístupníte, odpovídáte vy – i za jeho právní důsledky. "
            "Obsah pro dospělé nezpřístupňujte dětem (§ 191 trestního zákoníku).\n"
            "• Děti a mladiství jsou vždy oblečení – to nejde vypnout. Pornografie zobrazující dítě nebo osobu, "
            "která se jako dítě jeví, je trestná i jako kresba nebo obrázek od AI (§ 192).\n"
            "• Skutečné osoby jen s jejich souhlasem (ochrana osobnosti, deepfake).\n\n"
            "Celé podmínky jsou v souboru LICENCE.txt ve složce programu a v Nápovědě → O programu.\n\n"
            "Souhlasíte a přepnout na „Pro dospělé“?")
        if QtWidgets.QMessageBox.question(self, tr("Pro dospělé"), msg) != QtWidgets.QMessageBox.Yes:
            return False
        cfg["adult_terms"] = self.ADULT_TERMS
        self.win.save_cfg()
        return True

    def _looks_edited(self):
        proj = self.project
        if not proj:
            return
        proj["looks"] = iai.parse_looks(self.looks_edit.toPlainText())
        ed = getattr(self, "ed", None)
        if ed is not None:
            ed.mark_changed()
        self._looks_to_others()

    def _places_edited(self):
        proj = self.project
        if not proj:
            return
        proj["places"] = iai.parse_places(self.places_edit.toPlainText())
        ed = getattr(self, "ed", None)
        if ed is not None:
            ed.mark_changed()
        self._looks_to_others()
        self._refresh_places_dlg()

    # ------------------------------------------------------------ 🗂 strom míst a přetažení místa na panel / scénu
    def open_places(self):
        if not self.project:
            return
        dlg = getattr(self, "_places_dlg", None)
        if dlg is None or dlg.project is not self.project:
            dlg = self._places_dlg = PlacesDialog(self)
        self._enable_place_drop()
        dlg.fill()
        dlg.show()
        dlg.raise_()

    def _refresh_places_dlg(self):
        dlg = getattr(self, "_places_dlg", None)
        if dlg is not None and dlg.project is self.project and dlg.isVisible():
            dlg.fill()

    def places_changed(self):
        """Strom míst změnil místa (přejmenování, přesun místnosti, odebrání) – uložit a ukázat všude."""
        self._show_looks()
        ed = getattr(self, "ed", None)
        if ed is not None:
            ed.mark_changed()
        self._looks_to_others()
        k = self._draw_current()
        if k >= 0:
            self._set_prompt_edit(k)  # {Místo} v popisu se mohlo přejmenovat

    def _enable_place_drop(self):
        """Seznam panelů / scén přijme místo přetažené ze stromu míst (popis obrázku do pole přijme i bez toho)."""
        lst = self._list_widget()
        if getattr(lst, "_place_drop", False):
            return
        lst._place_drop = True
        lst.setAcceptDrops(True)
        lst.viewport().setAcceptDrops(True)
        lst.viewport().installEventFilter(self)

    def eventFilter(self, obj, ev):
        lst = self._list_widget() if hasattr(self, "_list_widget") else None
        if lst is not None and obj is lst.viewport() and ev.type() in (
                QtCore.QEvent.DragEnter, QtCore.QEvent.DragMove, QtCore.QEvent.Drop):
            md = ev.mimeData()
            if not md.hasFormat(PLACE_MIME):
                return False
            if ev.type() != QtCore.QEvent.Drop:
                ev.acceptProposedAction()
                return True
            it = lst.itemAt(ev.position().toPoint())
            if it is not None:
                self.drop_place(lst.row(it), bytes(md.data(PLACE_MIME)).decode("utf-8"))
                ev.acceptProposedAction()
            return True
        return super().eventFilter(obj, ev)

    def drop_place(self, k: int, name: str):
        """Místo přetažené na panel / scénu k: do popisu obrázku se doplní {přesný název} (nahradí jiné místo
        se stejným jménem místnosti, třeba {Koupelna} → {Dům – Koupelna})."""
        items = self._draw_items() if self.project else []
        if not 0 <= k < len(items):
            return
        sc = items[k]
        token = "{" + name + "}"
        cur = (sc.get("prompt") or "").strip()
        room = iai._norm(iai.ROOM_SEP_RE.split(name, 1)[-1])
        replaced = [False]

        def sub(m):
            if not replaced[0] and iai._norm(iai.ROOM_SEP_RE.split(m.group(1), 1)[-1]) == room:
                replaced[0] = True
                return "{" + name + (":" + m.group(2) if m.group(2) is not None else "") + "}"
            return m.group(0)

        new = iai.PLACE_RE.sub(sub, cur)
        if not replaced[0]:
            new = f"{cur}, {token}" if cur else token
        if iai.places(self.project).get(name) is not None:
            sc["place"], sc["place_manual"] = name, True  # 📍 místo okénka
        if new != cur:
            sc["prompt"] = new
            sc.pop("prompt_ai", None)  # vlastní přání – AI ho při kreslení spojí s dějem
            sc.setdefault("prompt_for", self._prompt_kind())
        self._draw_save(k)
        self.append(tr("🏠 {} {}: místo {}").format(tr(self.DRAW_WHAT).capitalize(), k + 1, token))

    # ------------------------------------------------------------ ● neuloženo / ✓ uloženo
    def _save_row(self) -> QtWidgets.QWidget:
        """Řádek úplně dole vpravo (jako v editoru knihy): jestli je všechno uložené v souboru knihy."""
        self.save_state = label("", "Hint", wrap=False)
        self.save_state.setVisible(False)
        row = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(row)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(qt_power.ShutdownBox())
        hl.addStretch(1)
        hl.addWidget(self.save_state)
        return row

    def _watch_save(self, old, ed):
        """Ukazatel uložení sleduje editor knihy (změny se samy uloží asi za 1,5 s)."""
        if old is not None and old is not ed:
            try:
                old.dirty_changed.disconnect(self._show_save_state)
            except (RuntimeError, TypeError):
                pass
        if ed is not None and old is not ed:
            ed.dirty_changed.connect(self._show_save_state)
        if ed is None:
            self.save_state.setVisible(False)
        else:
            self._show_save_state(ed.dirty)

    def _show_save_state(self, dirty: bool):
        lb = self.save_state
        ed = self.ed
        if dirty:
            lb.setText(tr("● neuloženo"))
            lb.setObjectName("Warn")
            lb.setToolTip(tr("Změny se za chvilku samy uloží do souboru knihy."))
        else:
            lb.setText(tr("✓ uloženo"))
            lb.setObjectName("Ok")
            lb.setToolTip(tr("Všechno je uložené v souboru knihy:") + (f"\n{ed.path}" if ed is not None else ""))
        lb.style().unpolish(lb)
        lb.style().polish(lb)
        lb.setVisible(True)

    def _fill_place_menu(self, menu: QtWidgets.QMenu):
        """➕ Přidat místo: hotová místa, byt / dům s místnostmi a místnost k libovolnému místu."""
        menu.clear()
        menu.addAction(tr("➕ Základní: byt, kancelář, restaurace, park"),
                       lambda: self.add_places(iai.BASIC_PLACES))
        whole = menu.addMenu(tr("🏢 Místo s místnostmi"))
        for area in list(iai.HOMES) + list(iai.AREA_ROOMS):
            rooms = iai.area_default_rooms(area)
            whole.addAction(tr("{} ({})").format(tr(area), ", ".join(tr(r) for r in rooms)),
                            lambda h=area, r=rooms: self.add_rooms(h, r))
        sub = menu.addMenu(tr("🚪 Přidat místnost k…"))
        pl = iai.places(self.project) if self.project else {}
        homes = [k for k in pl if not iai.place_parent(k, pl) and len(iai.ROOM_SEP_RE.split(k, 1)) == 1]
        for h in list(iai.HOMES) + list(iai.AREA_ROOMS):
            if not any(iai._norm(h) == iai._norm(k) for k in homes):
                homes.append(h)
        for h in homes:
            hm = sub.addMenu(h)
            for r in iai.area_rooms(h):
                hm.addAction(tr(r), lambda h=h, r=r: self.add_rooms(h, [r]))
            hm.addSeparator()
            hm.addAction(tr("✏ Jiná místnost…"), lambda h=h: self.add_own_room(h))
        menu.addSeparator()
        for name in iai.PLACE_PRESETS:
            menu.addAction(tr(name), lambda n=name: self.add_places([n]))

    def add_rooms(self, parent: str, rooms) -> list[str]:
        """🚪 Místnosti bytu / domu („Byt – koupelna“) – ladí s popisem bytu, ke kterému patří."""
        if not self.project:
            return []
        added = iai.add_rooms(self.project, parent, rooms)
        self._places_added(added)
        return added

    def add_own_room(self, parent: str, room: str | None = None) -> list[str]:
        if room is None:
            room, ok = QtWidgets.QInputDialog.getText(
                self, tr("🚪 Jiná místnost"), tr("Název místnosti, která patří k místu {} (např. spíž, "
                                                 "šatna, terasa):").format(parent))
            if not ok:
                return []
        return self.add_rooms(parent, [room]) if room.strip() else []

    def _places_added(self, added: list[str]):
        if added:
            self._show_looks()
            ed = getattr(self, "ed", None)
            if ed is not None:
                ed.mark_changed()
            self._looks_to_others()
            self.append(tr("🏠 Přidána místa: {} – v popisu obrázku pište {{Název}}, u místnosti třeba "
                           "{{Byt – koupelna}}.").format(", ".join(added)))
        else:
            self.append(tr("🏠 Tato místa už kniha má."))

    def add_places(self, names) -> list[str]:
        """➕ Doplní hotová místa děje; ta, která kniha už má, se nezmění."""
        if not self.project:
            return []
        added = iai.add_place_presets(self.project, names)
        self._places_added(added)
        return added

    # ------------------------------------------------------------ 🖼 karty postav a míst
    def open_refs(self):
        if not self.project:
            return
        dlg = getattr(self, "_refs_dlg", None)
        if dlg is None or dlg.project is not self.project:
            dlg = self._refs_dlg = RefsDialog(self)
        dlg.fill()
        dlg.show()
        dlg.raise_()

    def draw_ref(self, kind: str, name: str, done_cb=None, edit: str = ""):
        """🎨 Nakreslí kartu postavy (zepředu, z boku, zezadu) nebo místa – zvoleným způsobem kreslení.
        edit = ✏ úprava hotové karty podle pokynu (jiné oblečení…); umí Gemini, FLUX.2 klein a FLUX.1 Kontext."""
        proj = self.project
        if self.busy or not proj:
            return False
        engine, style = self.draw_engine.currentData(), self.style.currentText()
        cfg = self.win.cfg
        old = iai.ref_images(proj, [(kind, name)]) if edit else []
        if edit and not iai.can_use_refs(engine, cfg):
            QtWidgets.QMessageBox.information(self, tr("Upravit kartu"), tr(
                "Upravit hotový obrázek umí jen Gemini, FLUX.2 klein a FLUX.1 Kontext – přepněte „Kreslit AI“ na Gemini, "
                "nebo 🧩 Model… → FLUX.2 klein 4B. Kartu můžete také 💾 uložit, upravit v jiném programu a vložit zpět "
                "přes 📄 Ze souboru."))
            return False
        if not self._confirm_downloads(engine):
            return False
        prompt = iai.ref_edit_prompt(edit, kind) if edit else iai.ref_prompt(kind, name, proj, style)
        self._busy(True)
        self.append((tr("✏ Upravuji kartu {}…") if edit else tr("🖼 Kreslím kartu {}…")).format(name))
        self.append("   " + prompt)

        def work():
            dcfg = {**cfg, "sd_negative": iai.sd_negative(prompt, proj)} if engine in iai.SD_ASSET else dict(cfg)
            if old:
                dcfg.update(refs=old, refs_edit=True)
            return iai.draw(prompt, engine, dcfg, self.append, self.cancel)

        def done(res, err):
            self._busy(False)
            if err:
                self.append("✗ " + str(err))
            elif proj is self.project:
                data, ext = res
                iai.set_ref(proj, kind, name, book_images.add_image(proj, data, ext))
                ed = getattr(self, "ed", None)
                if ed is not None:
                    ed.mark_changed()
                self.append(tr("✓ Karta {} je hotová.").format(name))
            if done_cb:
                done_cb(err)

        run_bg(work, done, owner=self)
        return True

    def _looks_to_others(self):
        for p in (getattr(getattr(self.win, "media_page", None), n, None) for n in ("film", "comic")):
            if p is not None and p is not self and getattr(p, "project", None) is self.project:
                p._show_looks()

    def _ensure_looks(self, complete, proj):
        """Na pozadí: na začátku prvního scénáře / popisů AI jednou určí pevný vzhled postav."""
        if iai.ensure_looks(complete, proj, self.append):
            bridge().later(lambda: self._looks_written(proj))

    def _looks_written(self, proj):
        if proj is not self.project:
            return
        self._show_looks()
        self._looks_to_others()
        ed = getattr(self, "ed", None)
        if ed is not None:
            ed.mark_changed()

    def looks_from_outline(self):
        """📖 Postavy z knihy bez AI (osnova, vícehlasá audiokniha) – doplní jen ty, které ještě vzhled nemají."""
        proj = self.project
        if not proj:
            return
        added, bare = iai.looks_from_outline(proj)
        if added:
            proj["looks"] = {**iai.looks(proj), **added}
            self._looks_written(proj)
            self.append(tr("📖 Z osnovy doplněno: {}").format(", ".join(added)))
        if bare:
            self.append(tr("ℹ Bez popisu (dopište vzhled na kartě 👤 Postavy jako „Jméno: vzhled | oblečení“, "
                           "nebo 🤖 Z knihy): {}").format(", ".join(bare)))
        if not added and not bare:
            QtWidgets.QMessageBox.information(self, tr("Postavy"), tr(
                "V osnově knihy ani ve vícehlasé audioknize nejsou žádné další postavy. Napište je sem sami "
                "(Jméno: vzhled | oblečení), nebo je nechte určit AI (🤖 Z knihy)."))

    def looks_from_book(self):
        proj = self.project
        if self.busy or not proj:
            return
        try:
            complete = self._ai_complete()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Vzhled postav"), str(e))
            return
        self.win.cfg["draw_prompt_service"] = self.prompt_service.currentData()
        self.win.save_cfg()
        self._busy(True)
        self.append(tr("👤 Určuji vzhled postav z textu knihy…"))

        def done(res, err):
            self._busy(False)
            if err:
                self.append("✗ " + str(err))
                return
            proj["looks"], pl = res
            if pl:
                proj["places"] = pl
            for line in iai.looks_text(proj).splitlines():
                self.append(f"   👤 {line}")
            for line in iai.places_text(proj).splitlines():
                self.append(f"   🏠 {line}")
            self.append(tr("✓ Vzhled postav je určený – na kartě 👤 Postavy ho můžete upravit."))
            self._looks_written(proj)

        run_bg(lambda: iai.write_cast(complete, proj), done, owner=self)

    @staticmethod
    def set_text_keep(ed: QtWidgets.QPlainTextEdit, text: str) -> None:
        """Text do pole bez skoku kurzoru: stejný text se nepřepisuje (obnovení seznamu, když AI na pozadí dopíše
        jiný popis nebo dokreslí obrázek); jiný text – kurzor a posun zůstanou, kde byly (jak to jde)."""
        if ed.toPlainText().strip() == text.strip():  # uložený popis je bez mezer na konci – i tak stejný
            return
        pos, bar = ed.textCursor().position(), ed.verticalScrollBar().value()
        ed.blockSignals(True)
        ed.setPlainText(text)
        ed.blockSignals(False)
        if ed.hasFocus():
            c = ed.textCursor()
            c.setPosition(min(pos, len(text)))
            ed.setTextCursor(c)
            ed.verticalScrollBar().setValue(bar)

    def _set_prompt_edit(self, k: int):
        self._show_setting()
        self._show_looks()
        items = self._draw_items() if self.project else []
        sc = items[k] if 0 <= k < len(items) else None
        self.set_text_keep(self.prompt_edit, self._prompt_of(sc) if sc else "")
        self.prompt_edit.setEnabled(sc is not None)
        self._prompt_tab_title()
        self._show_place_box(k)

    def _prompt_of(self, sc: dict, kind: str | None = None) -> str:
        """Popis obrázku pro zvolený způsob kreslení. Vlastní (ručně napsaný) popis platí pro všechny způsoby –
        po přepnutí ze Stable Diffusion na Gemini se převezme. Popis od AI je hotové zadání jen pro svůj způsob."""
        kind = kind or self._prompt_kind()
        p = sc.get("prompt") or ""
        if not p:
            return ""
        return p if sc.get("prompt_for") == kind or not iai.is_ai_prompt(sc) else ""

    def _prompt_edited(self):
        items = self._draw_items() if self.project else []
        k = self._draw_current()
        if not 0 <= k < len(items):
            return
        sc, kind = items[k], self._prompt_kind()
        text = self.prompt_edit.toPlainText().strip()
        if text:
            if text != sc.get("prompt"):
                sc.pop("prompt_ai", None)  # vlastní popis = přání, AI ho při kreslení spojí s dějem
            sc["prompt"], sc["prompt_for"] = text, kind
        elif self._prompt_of(sc, kind):
            for f in ("prompt", "prompt_for", "prompt_ai"):
                sc.pop(f, None)
        self._store_items()
        self._snap = copy.deepcopy(items)  # psaní popisu vrací Ctrl+Z v poli

    def edit_prompt(self):
        """Popis obrázku: nahoře text scény / panelu z knihy, pod ním popis – vložit text, nechat napsat AI, nakreslit."""
        k = self._draw_current()
        if k < 0 or not self.project:
            return
        kind = self._prompt_kind()
        items0 = self._draw_items()
        sc = items0[k]
        source = self._draw_text(k)
        context = self._draw_context(k)
        cur = self._prompt_of(sc, kind)
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(tr("Popis obrázku – {} {}").format(tr(self.DRAW_WHAT), k + 1))
        dlg.resize(640, 520)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(QtWidgets.QLabel(tr("Text z knihy (vypravěč a repliky):")))
        src = QtWidgets.QPlainTextEdit(source)
        src.setReadOnly(True)
        src.setMaximumHeight(160)
        lay.addWidget(src)
        lay.addWidget(QtWidgets.QLabel(tr("Co má být na obrázku:")))
        ed = QtWidgets.QPlainTextEdit(cur)
        ed.setPlaceholderText(tr("Prázdné = popis napíše AI z textu nahoře sama při kreslení."))
        lay.addWidget(ed, 1)
        lay.addWidget(label(tr("Můžete psát česky – pro Stable Diffusion se popis před kreslením sám přeloží do "
                               "angličtiny. Krátký popis (kdo, co dělá, kde) dává lepší obrázky než celý text.")
                            if kind == "sd" else tr("Gemini rozumí česky, popis může být i delší."), "Hint"))
        row = QtWidgets.QHBoxLayout()
        b_copy = QtWidgets.QPushButton(tr("📋 Vložit text z knihy"))
        b_copy.setToolTip(tr("Zkopíruje text nahoře do popisu – pak ho stačí zkrátit nebo upravit"))
        b_copy.clicked.connect(lambda: ed.setPlainText(source))
        b_ai = QtWidgets.QPushButton(tr("🤖 Napsat popis AI"))
        b_ai.setToolTip(tr("AI napíše popis obrázku z textu nahoře (s popisy postav z osnovy) – pak ho můžete upravit"))
        b_clear = QtWidgets.QPushButton(tr("Vymazat"))
        b_clear.clicked.connect(ed.clear)
        for b in (b_copy, b_ai, b_clear):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        bb = QtWidgets.QDialogButtonBox()
        b_draw = bb.addButton(tr("🖌 Uložit a nakreslit"), QtWidgets.QDialogButtonBox.AcceptRole)
        bb.addButton(tr("Uložit"), QtWidgets.QDialogButtonBox.ApplyRole)
        bb.addButton(QtWidgets.QDialogButtonBox.Cancel)
        result = {"draw": False}
        b_draw.clicked.connect(lambda: result.update(draw=True))
        bb.accepted.connect(dlg.accept)
        bb.rejected.connect(dlg.reject)
        bb.clicked.connect(lambda b: dlg.accept() if bb.buttonRole(b) == QtWidgets.QDialogButtonBox.ApplyRole
                           else None)
        lay.addWidget(bb)

        def write_ai():
            style = self.style.currentText()
            if kind == "gemini":
                ed.setPlainText(iai.gemini_scene_prompt(source, self.project, style, context,
                                                        place=iai.place_hint(self.project, items0, k, gemini=True)))
                return
            try:
                complete = self._ai_complete()
            except Exception as e:  # noqa: BLE001
                QtWidgets.QMessageBox.warning(dlg, tr("Popis obrázku"), str(e))
                return
            b_ai.setEnabled(False)
            b_ai.setText(tr("🤖 Píšu…"))
            proj = self.project

            def done(text, err):
                b_ai.setEnabled(True)
                b_ai.setText(tr("🤖 Napsat popis AI"))
                if err:
                    QtWidgets.QMessageBox.warning(dlg, tr("Popis obrázku"), str(err))
                else:
                    ed.setPlainText(text)
                    result["ai_text"] = text

            hint = iai.place_hint(proj, items0, k)
            run_bg(lambda: iai.fix_prompt_places(iai.scene_prompt(complete, source, proj, style, context,
                                                                  place=hint), proj, items0, k), done, owner=dlg)

        b_ai.clicked.connect(write_ai)
        self._prompt_dialog = dlg  # pro testy
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        items = self._draw_items()
        if k >= len(items) or items[k] is not sc:
            return  # mezitím se změnila kapitola
        text = ed.toPlainText().strip()
        if text:
            if text == result.get("ai_text", "").strip() or (text == sc.get("prompt") and iai.is_ai_prompt(sc)):
                sc["prompt_ai"] = True
            else:
                sc.pop("prompt_ai", None)  # vlastní popis = přání, AI ho při kreslení spojí s dějem
            sc["prompt"], sc["prompt_for"] = text, kind
        else:
            for f in ("prompt", "prompt_for", "prompt_ai"):
                sc.pop(f, None)
        self._draw_save(k)
        if result["draw"]:
            self.draw_items(all_missing=False)

    def _ai_complete(self):
        import app as core
        import book_writer as bw
        from claude_client import DEFAULT_MODEL

        cfg = self.win.cfg
        svc = self.prompt_service.currentData()
        engines = cfg.get("engines", {})
        if svc == "claude":
            c = engines.get("claude", {})
            key = c.get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
            if not key:
                raise iai.ImageError(tr("Chybí Claude API klíč – zadejte ho v Nastavení, nebo zvolte jinou AI pro "
                                        "popis obrázku (Ollama je zdarma)."))
            return bw.ClaudeBackend(key, c.get("model") or DEFAULT_MODEL, "čeština", self.append, self.cancel).complete
        eng = self._wire(core.make_engine(svc, "čeština", engines.get(svc, {}), ""))
        fn = lambda system, user, schema, max_tokens: eng._complete_json(  # noqa: E731
            system, [{"text": user}], schema, max_tokens=max_tokens, temperature=0.4)
        return fn if svc in ("ollama", "llamacpp") else self._with_ollama_fallback(fn)

    def _wire(self, eng):
        """⏹ Zastavit přeruší i rozepsanou odpověď Ollamy (a čekání na grafickou kartu nebo na restart Ollamy);
        čekání na grafickou kartu je vidět v záznamu."""
        eng.cancel_event = self.cancel
        eng.gpu_log = self.append
        if hasattr(eng, "on_log"):
            eng.on_log = self.append  # Ollama jednou napíše, kolik modelu se vešlo do grafické karty
        return eng

    def _ai_vision(self):
        """AI, která rozumí obrázkům (📝 Popis z obrázku): Gemini, Claude nebo Ollama s modelem pro obrázky.
        Vrátí fn(system, text, schema, max_tokens, image)."""
        import base64

        import app as core
        import book_writer as bw
        from claude_client import DEFAULT_MODEL

        cfg = self.win.cfg
        svc = self.prompt_service.currentData()
        engines = cfg.get("engines", {})
        if svc == "claude":
            c = engines.get("claude", {})
            key = c.get("api_key") or os.environ.get("ANTHROPIC_API_KEY")
            if not key:
                raise iai.ImageError(tr("Chybí Claude API klíč – zadejte ho v Nastavení, nebo zvolte Gemini či Ollamu."))
            backend = bw.ClaudeBackend(key, c.get("model") or DEFAULT_MODEL, "čeština", self.append, self.cancel)

            def claude(system, text, schema, max_tokens, image):
                img = {"type": "image", "source": {"type": "base64", "media_type": iai._mime(image),
                                                   "data": base64.b64encode(image).decode("ascii")}}
                return backend.claude._call([{"type": "text", "text": system}],
                                            [img, {"type": "text", "text": text}], schema, max_tokens=max_tokens)

            return claude
        if svc not in ("gemini", "ollama"):
            raise iai.ImageError(tr("Popsat obrázek umí Gemini, Claude a Ollama (s modelem pro obrázky, např. "
                                    "gemma3) – zvolte je v „popis píše“ (karta 🖌 Kreslení AI)."))
        eng = self._wire(core.make_engine(svc, "čeština", engines.get(svc, {}), ""))

        def other(system, text, schema, max_tokens, image):
            part = {"inline_data": {"mime_type": iai._mime(image), "data": base64.b64encode(image).decode("ascii")}}
            try:
                return eng._complete_json(system, [part, {"text": text}], schema, max_tokens=max_tokens,
                                          temperature=0.2)
            except Exception as e:  # noqa: BLE001
                if svc == "ollama" and "image" in str(e).lower():
                    raise iai.ImageError(tr("Model Ollamy „{}“ obrázkům nerozumí – stáhněte model, který je umí "
                                            "(příkazem  ollama pull gemma3:4b ) a zvolte ho v Nastavení → Ollama, "
                                            "nebo popis napište přes Gemini.").format(getattr(eng, "model", ""))) from e
                raise

        return other

    def describe_ref(self, kind: str, name: str, done_cb=None, who: str = ""):
        """📝 Popis z obrázku karty: AI z obrázku napíše vzhled postavy (| oblečení) nebo místa."""
        proj = self.project
        imgs = iai.ref_images(proj, [(kind, name)]) if proj else []
        if self.busy or not imgs:
            return False
        try:
            vision = self._ai_vision()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Popis z obrázku"), str(e))
            return False
        self._busy(True)
        self.append(tr("📝 Popisuji {} z obrázku karty…").format(name))
        data = imgs[0][2]

        def done(res, err):
            self._busy(False)
            if err:
                self.append("✗ " + str(err))
            elif proj is self.project:
                key = "looks" if kind == "char" else "places"
                proj[key] = {**(proj.get(key) or {}), name: res}
                self.append(f"   {'👤' if kind == 'char' else '🏠'} {name}: {res['look']}"
                            + (f" | {res['clothes']}" if res.get("clothes") else ""))
                self.append(tr("✓ Popis je na kartě {} – můžete ho upravit.").format(
                    tr("👤 Postavy") if kind == "char" else tr("🏠 Místa")))
                self._looks_written(proj)
            if done_cb:
                done_cb(err)

        run_bg(lambda: iai.describe_card(vision, kind, name, data, who), done, owner=self)
        return True

    def _ollama_complete(self):
        """Ollama v počítači pro popisy obrázků – None, když neběží nebo nemá žádný model."""
        import free_engines as fe

        o = (self.win.cfg.get("engines") or {}).get("ollama") or {}
        url = (o.get("url") or "http://localhost:11434").rstrip("/")
        try:
            models = fe.ollama_models(url)
        except Exception:  # noqa: BLE001 – Ollama neběží
            return None
        if not models:
            return None
        model = o.get("model") if o.get("model") in models else models[0]
        eng = self._wire(fe.OllamaEngine("čeština", url, model))
        fn = lambda system, user, schema, max_tokens: eng._complete_json(  # noqa: E731
            system, [{"text": user}], schema, max_tokens=max_tokens, temperature=0.4)
        fn.model = model
        return fn

    def _with_ollama_fallback(self, primary):
        """Když služba omezí požadavky (Gemini HTTP 429, denní limit…), další popisy napíše Ollama v počítači."""
        import free_engines as fe

        state = {"fn": primary, "switched": False}

        def call(system, user, schema, max_tokens):
            try:
                return state["fn"](system, user, schema, max_tokens)
            except fe.RateLimited as e:
                if state["switched"]:
                    raise
                fb = self._ollama_complete()
                if fb is None:
                    raise fe.RateLimited(str(e) + " " + tr("Popisy umí psát i Ollama v počítači zdarma – spusťte ji "
                                                           "(Nastavení → Služby a klíče → Ollama) a zkuste to znovu."),
                                         e.daily, e.model) from e
                state.update(fn=fb, switched=True)
                self.append("⚠ " + str(e))
                self.append(tr("↪ Další popisy obrázků píše Ollama v počítači ({}).").format(fb.model))
                return fb(system, user, schema, max_tokens)

        return call

    def _confirm_downloads(self, engine: str) -> bool:
        if engine == "gemini":
            if not ((self.win.cfg.get("engines") or {}).get("gemini") or {}).get("api_key"):
                QtWidgets.QMessageBox.information(self, tr("Kreslit AI"), tr(
                    "Pro kreslení přes Gemini zadejte klíč Gemini v Nastavení → Služby a klíče → Google Gemini."))
                return False
            return True
        need = []
        if not iai.sd_exe(engine):
            need.append(tr("program Stable Diffusion (asi 20–30 MB)"))
        if not iai.model_ready(self.win.cfg):
            key = self.win.cfg.get("sd_model")
            ek = iai.extra_key(self.win.cfg)
            need.append(tr("model {} (asi {} GB, jednou; licence {})").format(
                iai.EXTRA_MODELS[ek]["name"], f"{iai.extra_download_gb(ek):.0f}", iai.EXTRA_MODELS[ek]["license"])
                if ek else tr("model FLUX.1 Kontext (asi 7 GB, s kodéry až 12 GB, jednou; licence jen pro nekomerční "
                           "použití)") if key == iai.KONTEXT_KEY else
                        tr("model FLUX.1 schnell (asi 12 GB, jednou)") if key == iai.FLUX_KEY
                        else tr("model SD-Turbo (několik GB, jednou)"))
        if not need:
            return True
        return QtWidgets.QMessageBox.question(self, tr("Kreslit AI"), tr(
            "Poprvé se stáhne: {}. Pak se kreslí zdarma a bez internetu ve vašem počítači. Pokračovat?").format(
            ", ".join(need))) == QtWidgets.QMessageBox.Yes

    def draw_items(self, all_missing: bool, chapters: list[int] | None = None):
        if self.busy or not self.project or not self._draw_items():
            return
        if all_missing:
            asked = chapters is None
            chapters = chapters or self._ask_chapters(tr("🖌 Nakreslit chybějící"))
            if not chapters:
                return
            missing = self._missing_script(chapters) if asked else []
            if missing:
                what = self._script_question(missing)
                if what == "cancel":
                    return
                if what == "write":
                    self.write_scripts(missing, then_draw=chapters)
                    return
            todo, lists = self._chapter_jobs(chapters, self._missing_of)
            if not todo:
                if asked:
                    QtWidgets.QMessageBox.information(self, tr("Kreslit AI"), tr("Všude už je vlastní obrázek."))
                else:
                    self.append(tr("✓ Všude už je vlastní obrázek – není co kreslit."))
                return
            if not asked:
                self.append(tr("🧹 Ollama se uvolní z grafické karty, kreslí {}.").format(self.draw_engine.currentText()))
        else:
            chapters = [self.ci]
            todo, lists = [(self.ci, max(0, self._draw_current()))], {self.ci: self._draw_items()}
        engine, style, kind = self.draw_engine.currentData(), self.style.currentText(), self._prompt_kind()
        cfg = self.win.cfg
        cfg["draw_engine"], cfg["draw_style"] = engine, style
        cfg["draw_prompt_service"] = self.prompt_service.currentData()
        self.win.save_cfg()
        if not self._confirm_downloads(engine):
            return

        def item(j):
            ci, k = j
            return lists[ci][k]

        def ready(j):  # hotové zadání od AI pro tento způsob kreslení – kreslí se rovnou
            return bool(self._prompt_of(item(j), kind)) and iai.is_ai_prompt(item(j))

        def own(j):  # vlastní popis = přání čtenáře (platí pro Stable Diffusion i Gemini)
            return bool(self._prompt_of(item(j), kind)) and not iai.is_ai_prompt(item(j))

        complete = None
        if kind == "sd" and not all(ready(j) for j in todo):
            try:
                complete = self._ai_complete()
            except Exception as e:  # noqa: BLE001
                if not all(ready(j) or own(j) for j in todo):
                    QtWidgets.QMessageBox.warning(self, tr("Kreslit AI"), str(e))
                    return
                # bez AI pro popisy se kreslí jen podle vlastního popisu
        proj = self.project
        texts = {(ci, k): self._text_of(ci, lists[ci], k) for ci, k in todo}
        ctxs = {(ci, k): self._context_of(ci, lists[ci], k) for ci, k in todo}
        wishes = {j: (item(j).get("prompt") if own(j) else "") for j in todo}
        readies = {j: (item(j).get("prompt") if ready(j) else "") for j in todo}
        many = len(chapters) > 1
        self._engine_switch = False
        self._busy(True)

        def write_prompt(ci, k):
            prompt, wish = readies[ci, k], wishes[ci, k]
            if prompt:
                return prompt
            if kind == "sd" and wish and complete is None:
                return wish
            if wish:
                self.append(tr("   🤖 popis podle vašeho přání a děje z knihy…"))
            if kind == "gemini":
                return iai.gemini_scene_prompt(texts[ci, k], proj, style, ctxs[ci, k], wish,
                                               place=iai.place_hint(proj, lists[ci], k, gemini=True))
            try:
                prompt = iai.scene_prompt(complete, texts[ci, k], proj, style, ctxs[ci, k], wish,
                                          place=iai.place_hint(proj, lists[ci], k))
                prompt = iai.fix_prompt_places(prompt, proj, lists[ci], k)
            except Exception as e:  # noqa: BLE001
                if not wish or self.cancel.is_set():
                    raise
                # AI popis nenapsala – kreslí se přímo podle vlastního popisu
                self.append(tr("   ⚠ AI popis nenapsala ({}) – kreslím přímo podle vašeho popisu").format(e))
                return iai.with_style(wish, style)
            self.append("   " + prompt)
            return prompt

        def work():
            engine_now = engine
            if any(not readies[j] for j in todo):
                self._ensure_looks(complete, proj)
                self._auto_places(complete, proj, todo, lists, readies, many)
            # 1) nejdřív všechny chybějící popisy (AI v jednom kuse – Ollama se nestřídá s kreslením u každého
            #    obrázku), hotový popis od AI se hned uloží, takže po zastavení zůstane
            prompts = {}
            need = [j for j in todo if not readies[j] and kind == "sd" and complete is not None]
            for n, (ci, k) in enumerate(need, 1):
                if self.cancel.is_set():
                    raise iai.ImageError(tr("Zastaveno."))
                self.append(self._chapter_prefix(ci, many) + tr("🤖 Popis: {} {} ({} z {})…").format(
                    tr(self.DRAW_WHAT).capitalize(), k + 1, n, len(need)))
                prompts[ci, k] = write_prompt(ci, k)
                if not wishes[ci, k]:
                    bridge().later(lambda ci=ci, k=k, pr=prompts[ci, k]: self._prompt_written(proj, ci, lists[ci],
                                                                                            k, pr, kind))
            if need:
                self.append(tr("✓ Popisy hotové – teď se jen kreslí."))
            # 2) kreslení
            for n, (ci, k) in enumerate(todo, 1):
                if self.cancel.is_set():
                    raise iai.ImageError(tr("Zastaveno."))
                self.append(self._chapter_prefix(ci, many) + tr("🖌 {} {} ({} z {})…").format(
                    tr(self.DRAW_WHAT).capitalize(), k + 1, n, len(todo)))
                wish = wishes[ci, k]
                prompt = prompts.get((ci, k)) or write_prompt(ci, k)
                if kind == "sd":
                    prompt = iai.fix_prompt_places(prompt, proj, lists[ci], k)  # 📍 místo okénka platí
                for name, rooms in iai.ambiguous_places(prompt, proj):
                    self.append(tr("   ⚠ {{{}}} je v {} – vyberte 📍 místo vpravo nad popisem (nebo 📍 Doplnit "
                                   "místa na kartě 🏠 Místa), jinak se nakreslí bez svého popisu.").format(
                        name, tr(" i v ").join(iai.place_parent(r, iai.places(proj)) or r for r in rooms)))
                while True:
                    cur = cfg.get("draw_engine", engine_now)
                    if cur != engine_now and cur in iai.SD_ASSET and engine_now in iai.SD_ASSET:
                        engine_now = cur  # přepnuto grafická karta ↔ procesor během kreslení
                        self.append(tr("   ↪ kreslí {}").format(iai.ENGINES[cur][0]))
                    try:
                        final = iai.prepare_prompt(prompt, engine_now, cfg, proj, self.append)
                        dcfg = dict(cfg)
                        if engine_now in iai.SD_ASSET:
                            dcfg["sd_negative"] = iai.sd_negative(final, proj)  # pro koho je kniha
                        refs = iai.ref_images(proj, iai.ref_targets(prompt, texts[ci, k], proj))
                        if refs:  # 🖼 karty postav a míst
                            dcfg["refs"] = refs
                        data, ext = iai.draw(final, engine_now, dcfg, self.append, self.cancel)
                        if dcfg.get("gemini_image_model"):
                            cfg["gemini_image_model"] = dcfg["gemini_image_model"]
                        break
                    except iai.ImageError:
                        switched = getattr(self, "_engine_switch", False)
                        self._engine_switch = False
                        if self.cancel.is_set() or not switched or cfg.get("draw_engine") == engine_now:
                            raise
                        self.append(tr("   ↻ přepnuto – kreslím obrázek znovu"))
                keep = wish or prompt  # vlastní popis (přání) zůstane v poli, jinak hotové zadání od AI
                bridge().later(lambda ci=ci, k=k, data=data, ext=ext, keep=keep, ai=not wish:
                               self._drawn(proj, ci, lists[ci], k, data, ext, keep, kind, ai))
                bridge().later(lambda n=n: self.bar.setValue(int(n / len(todo) * 1000)))

        def done(_res, err):
            self._busy(False)
            self.append("✗ " + str(err) if err else tr("✓ Obrázky jsou hotové."))
            qt_power.finished(self, not err, tr("Obrázky"), self.append)

        self._follow_row = self._draw_current()  # seznam jde za právě dokresleným obrázkem (viz _follow)
        run_bg(work, done, owner=self)

    def _auto_places(self, complete, proj, todo, lists, readies, many: bool):
        """📍 Před psaním popisů: kapitolám, kde žádný obrázek nemá místo a kniha má víc míst, je AI přiřadí
        (jeden dotaz na kapitolu) – aby nespletla koupelnu v bytě a v domě. Chyba nevadí, kreslí se dál."""
        if complete is None or self._prompt_kind() != "sd" or len(iai.places(proj)) < 2:
            return
        for ci in dict.fromkeys(ci for ci, k in todo if not readies[ci, k]):
            items = lists[ci]
            if any(it.get("place") for it in items):
                continue
            if self.cancel.is_set():
                return
            self.append(self._chapter_prefix(ci, many) + tr("📍 Určuji, kde se obrázky odehrávají…"))
            try:
                got = iai.assign_places(complete, proj, [self._text_of(ci, items, k) for k in range(len(items))],
                                        self.append, self.cancel)
            except Exception as e:  # noqa: BLE001
                self.append(tr("   ⚠ místa se nepodařilo určit ({}) – kreslím dál").format(e))
                continue
            for k, name in enumerate(got[:len(items)]):
                if name and not items[k].get("place"):
                    items[k]["place"] = name
            if any(got):
                bridge().later(lambda ci=ci, items=items: self._store_of(ci, items))

    def _prompt_written(self, proj, ci: int, items: list[dict], k: int, prompt: str, kind: str):
        """Popis od AI napsaný před kreslením – uloží se hned (po ⏹ Zastavit se nemusí psát znovu)."""
        if proj is not self.project or k >= len(items) or items[k].get("image"):
            return
        if ci == self.ci and k < len(cur := self._draw_items()) and (cur[k].get("prompt") or "").strip() \
                and not cur[k].get("prompt_ai"):
            return  # mezitím jste popis napsali sami – váš popis platí, AI ho nepřepíše
        items[k].update(prompt=prompt, prompt_for=kind, prompt_ai=True)
        self._store_of(ci, items)

    def _script_question(self, missing: list[int]) -> str:
        """Některé kapitoly nemají scénář: write = napsat ho AI a pak kreslit, draw = kreslit i tak, cancel."""
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle(tr("Kreslit AI"))
        box.setText(tr("Kapitoly {} ještě nemají scénář od AI – panely jsou jen automaticky rozdělený text.")
                    .format(", ".join(str(c + 1) for c in missing)))
        box.setInformativeText(tr("Napsat nejdřív scénář (AI rozdělí děj do panelů a popíše obrázky) a pak "
                                  "rovnou kreslit?"))
        b_write = box.addButton(tr("🤖 Napsat scénář a kreslit"), QtWidgets.QMessageBox.AcceptRole)
        b_draw = box.addButton(tr("Kreslit i tak"), QtWidgets.QMessageBox.ActionRole)
        box.addButton(QtWidgets.QMessageBox.Cancel)
        box.setDefaultButton(b_write)
        self._script_box = box  # pro testy
        box.exec()
        return "write" if box.clickedButton() is b_write else "draw" if box.clickedButton() is b_draw else "cancel"

    def write_scripts(self, chapters: list[int], then_draw: list[int] | None = None):
        """Háček stránky: napsat scénář AI v kapitolách (komiks)."""

    def _drawn(self, proj, ci: int, items: list[dict], k: int, data: bytes, ext: str, prompt: str, kind: str,
               ai: bool = True):
        if proj is not self.project:
            return
        name = book_images.add_image(proj, data, ext)
        upd = {"image": name, "prompt": prompt, "prompt_for": kind}
        if ai:
            upd["prompt_ai"] = True
        self._update_item(proj, ci, items, k, upd, () if ai else ("prompt_ai",))
        self._follow(ci, k)

    def _follow(self, ci: int, k: int):
        """Kreslení více obrázků: seznam se posune na právě dokreslený obrázek, ať je vidět, co je hotové.
        Když si mezitím vyberete jiný panel / scénu nebo píšete do pole, seznam se nehýbe (nepřekáží vám)."""
        if ci != self.ci:
            return
        lst = self._list_widget()
        if lst.currentRow() != getattr(self, "_follow_row", None) or not 0 <= k < lst.count():
            return
        if any(getattr(self, n, None) is not None and getattr(self, n).hasFocus() for n in ("prompt_edit", "text")):
            return
        lst.setCurrentRow(k)
        lst.scrollToItem(lst.item(k))
        self._follow_row = k


PLACE_MIME = "application/x-prekladac-place"


class PlaceTree(QtWidgets.QTreeWidget):
    """Strom míst: přetažení místnosti na jiné místo ji přesune (Byt – Koupelna → Dům – Koupelna); místo jde
    přetáhnout i ven – na panel / scénu nebo do popisu obrázku (vloží se {přesný název})."""

    def __init__(self, dlg):
        super().__init__(dlg)
        self.dlg = dlg
        self.setHeaderLabels([tr("Místo"), tr("Popis")])
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QtWidgets.QAbstractItemView.DragDrop)
        self.setDefaultDropAction(QtCore.Qt.MoveAction)
        self.setSelectionMode(QtWidgets.QAbstractItemView.SingleSelection)

    def mimeTypes(self):
        return [PLACE_MIME, "text/plain"]

    def mimeData(self, items):
        md = QtCore.QMimeData()
        if items:
            name = items[0].data(0, QtCore.Qt.UserRole)
            md.setData(PLACE_MIME, name.encode("utf-8"))
            md.setText("{" + name + "}")  # do popisu obrázku (textového pole) se vloží {přesný název}
        return md

    def supportedDropActions(self):
        return QtCore.Qt.MoveAction | QtCore.Qt.CopyAction

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(PLACE_MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(PLACE_MIME):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dropEvent(self, e):
        md = e.mimeData()
        if not md.hasFormat(PLACE_MIME):
            e.ignore()
            return
        name = bytes(md.data(PLACE_MIME)).decode("utf-8")
        it = self.itemAt(e.position().toPoint())
        while it is not None and it.parent() is not None:
            it = it.parent()  # puštěno na místnost = k jejímu bytu / domu
        target = it.data(0, QtCore.Qt.UserRole) if it is not None else None
        e.setDropAction(QtCore.Qt.IgnoreAction)  # strom se znovu naplní sám (výchozí přesun Qt nechceme)
        e.accept()
        if target and target != name:
            QtCore.QTimer.singleShot(0, lambda: self.dlg.move(name, target))


class PlacesDialog(QtWidgets.QDialog):
    """🗂 Strom míst: byt, dům, restaurace… a jejich místnosti. Přehledně, s přetahováním."""

    def __init__(self, page):
        super().__init__(page)
        self.page, self.project = page, page.project
        self.setWindowTitle(tr("🗂 Místa děje"))
        self.resize(560, 420)
        lay = QtWidgets.QVBoxLayout(self)
        info = QtWidgets.QLabel(tr(
            "Místnost přetáhněte myší k jinému bytu nebo domu. Místo přetáhněte na panel / scénu v seznamu nebo do "
            "popisu obrázku – vloží se přesný název, např. {Dům – Koupelna}, takže dvě koupelny se nespletou. "
            "Dvojklik = upravit popis, pravé tlačítko = další možnosti."))
        info.setWordWrap(True)
        lay.addWidget(info)
        self.tree = PlaceTree(self)
        self.tree.itemDoubleClicked.connect(lambda it, _c: self.edit_look(it.data(0, QtCore.Qt.UserRole)))
        self.tree.setContextMenuPolicy(QtCore.Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.tree.itemSelectionChanged.connect(self._buttons)
        lay.addWidget(self.tree, 1)
        row = QtWidgets.QHBoxLayout()
        self.b_add = QtWidgets.QPushButton(tr("➕ Místo"))
        m = QtWidgets.QMenu(self.b_add)
        m.aboutToShow.connect(lambda: self.page._fill_place_menu(m))
        self.b_add.setMenu(m)
        self.b_room = QtWidgets.QPushButton(tr("🚪 Místnost"))
        self.b_room.setToolTip(tr("Přidat místnost k vybranému místu"))
        rm = QtWidgets.QMenu(self.b_room)
        rm.aboutToShow.connect(lambda: self._fill_room_menu(rm, self._top_selected()))
        self.b_room.setMenu(rm)
        self.b_look = QtWidgets.QPushButton(tr("✏ Popis…"))
        self.b_look.clicked.connect(lambda: self.edit_look(self.selected()))
        self.b_rename = QtWidgets.QPushButton(tr("✏ Přejmenovat…"))
        self.b_rename.clicked.connect(lambda: self.rename(self.selected()))
        self.b_del = QtWidgets.QPushButton(tr("🗑 Odebrat"))
        self.b_del.clicked.connect(lambda: self.remove(self.selected()))
        for b in (self.b_add, self.b_room, self.b_look, self.b_rename, self.b_del):
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.fill()

    def fill(self):
        sel = self.selected()
        self.tree.clear()
        icons = {**{h: "🏢" for h in iai.HOMES}, "Dům": "🏠", "Park": "🌳"}
        for k, rooms in iai.place_tree(self.project):
            pl = iai.places(self.project)
            top = QtWidgets.QTreeWidgetItem([f"{icons.get(k, '📍')} {k}", pl[k]["look"]])
            top.setData(0, QtCore.Qt.UserRole, k)
            top.setToolTip(1, pl[k]["look"])
            for r in rooms:
                ch = QtWidgets.QTreeWidgetItem([f"🚪 {iai.ROOM_SEP_RE.split(r, 1)[1]}", pl[r]["look"]])
                ch.setData(0, QtCore.Qt.UserRole, r)
                ch.setToolTip(0, "{" + r + "}")
                ch.setToolTip(1, pl[r]["look"])
                top.addChild(ch)
            self.tree.addTopLevelItem(top)
            top.setExpanded(True)
            if sel in [k, *rooms]:
                self.tree.setCurrentItem(top if sel == k else top.child(rooms.index(sel)))
        self.tree.resizeColumnToContents(0)
        self._buttons()

    def selected(self) -> str | None:
        it = self.tree.currentItem()
        return it.data(0, QtCore.Qt.UserRole) if it is not None else None

    def _top_selected(self) -> str | None:
        it = self.tree.currentItem()
        while it is not None and it.parent() is not None:
            it = it.parent()
        return it.data(0, QtCore.Qt.UserRole) if it is not None else None

    def _buttons(self):
        on = self.selected() is not None
        for b in (self.b_room, self.b_look, self.b_rename, self.b_del):
            b.setEnabled(on)

    def _fill_room_menu(self, menu: QtWidgets.QMenu, parent: str | None):
        menu.clear()
        if not parent:
            return
        for r in iai.area_rooms(parent):
            menu.addAction(tr(r), lambda r=r: (self.page.add_rooms(parent, [r]), self.fill()))
        menu.addSeparator()
        menu.addAction(tr("✏ Jiná místnost…"), lambda: (self.page.add_own_room(parent), self.fill()))

    def _context_menu(self, pos):
        it = self.tree.itemAt(pos)
        menu = QtWidgets.QMenu(self)
        if it is not None:
            self.tree.setCurrentItem(it)
            name = it.data(0, QtCore.Qt.UserRole)
            self._fill_room_menu(menu.addMenu(tr("🚪 Přidat místnost")), self._top_selected())
            menu.addAction(tr("✏ Upravit popis…"), lambda: self.edit_look(name))
            menu.addAction(tr("✏ Přejmenovat…"), lambda: self.rename(name))
            if it.parent() is not None:
                mv = menu.addMenu(tr("↪ Přesunout k…"))
                for k, _r in iai.place_tree(self.project):
                    if k != it.parent().data(0, QtCore.Qt.UserRole):
                        mv.addAction(k, lambda k=k: self.move(name, k))
            menu.addAction(tr("🗑 Odebrat"), lambda: self.remove(name))
            menu.addSeparator()
        self.page._fill_place_menu(menu.addMenu(tr("➕ Přidat místo")))
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _changed(self):
        self.page.places_changed()
        self.fill()

    def move(self, name: str, parent: str) -> str | None:
        new = iai.move_room(self.project, name, parent)
        if new is None:
            QtWidgets.QMessageBox.information(self, tr("Místa"), tr("{} už místnost {} má.").format(
                parent, iai.ROOM_SEP_RE.split(name, 1)[-1]))
            return None
        self.page.append(tr("🚪 {} → {} (popisy obrázků upraveny)").format(name, new))
        self._changed()
        return new

    def edit_look(self, name: str | None, text: str | None = None) -> bool:
        if not name:
            return False
        pl = dict(self.project.get("places") or {})
        if name not in pl:
            return False
        if text is None:
            text, ok = QtWidgets.QInputDialog.getMultiLineText(
                self, tr("Popis místa"), tr("{} – jak místo vypadá (anglicky, pro kreslení):").format(name),
                iai.places(self.project).get(name, {}).get("look", ""))
            if not ok:
                return False
        if not text.strip():
            return False
        pl[name] = {"look": text.strip()}
        self.project["places"] = pl
        self._changed()
        return True

    def rename(self, name: str | None, new: str | None = None) -> bool:
        if not name:
            return False
        parts = iai.ROOM_SEP_RE.split(name, 1)
        short = parts[-1]
        if new is None:
            new, ok = QtWidgets.QInputDialog.getText(self, tr("Přejmenovat místo"), tr("Nový název:"), text=short)
            if not ok:
                return False
        new = new.strip()
        full = iai.room_name(parts[0], new) if len(parts) == 2 else new
        if not new or not iai.rename_place(self.project, name, full):
            if new and new != short:
                QtWidgets.QMessageBox.information(self, tr("Místa"), tr("Místo {} už je.").format(full))
            return False
        self.page.append(tr("✏ {} → {} (popisy obrázků upraveny)").format(name, full))
        self._changed()
        return True

    def remove(self, name: str | None, ask: bool = True) -> bool:
        if not name:
            return False
        rooms = [r for k, rs in iai.place_tree(self.project) if k == name for r in rs]
        if ask and QtWidgets.QMessageBox.question(
                self, tr("Odebrat místo"), tr("Odebrat {}?").format(name) + (
                    "\n" + tr("Odeberou se i jeho místnosti: {}").format(
                        ", ".join(iai.ROOM_SEP_RE.split(r, 1)[1] for r in rooms)) if rooms else "")) \
                != QtWidgets.QMessageBox.Yes:
            return False
        iai.remove_place(self.project, name)
        self._changed()
        return True


class RefsDialog(QtWidgets.QDialog):
    """🖼 Karty postav a míst: jednou nakreslená postava (zepředu, z boku, zezadu) a prázdné místo. Obrázky komiksu
    a filmu se pak kreslí podle nich (Gemini, FLUX.2 klein, FLUX.1 Kontext) – postava i místo zůstanou stejné."""

    ICON = QtCore.QSize(192, 108)

    def __init__(self, page):
        super().__init__(page)
        self.page, self.project = page, page.project
        self.setWindowTitle(tr("🖼 Karty postav a míst"))
        self.resize(640, 520)
        lay = QtWidgets.QVBoxLayout(self)
        info = QtWidgets.QLabel(tr(
            "Každá postava se nakreslí jednou – zepředu, z boku a zezadu – a každé místo jednou, prázdné. Když se "
            "karta líbí, nechte ji; když ne, nakreslete ji znovu nebo vložte vlastní obrázek. Obrázky se pak kreslí "
            "podle karet: postava i místnost zůstanou stejné, mění se postoj a úhel pohledu. Kreslit podle karet umí "
            "Gemini, FLUX.2 klein a FLUX.1 Kontext (🧩 Model…); ostatní modely karty přeskočí."))
        info.setWordWrap(True)
        lay.addWidget(info)
        self.list = QtWidgets.QListWidget()
        self.list.setIconSize(self.ICON)
        self.list.itemSelectionChanged.connect(self._buttons)
        lay.addWidget(self.list, 1)
        row = QtWidgets.QHBoxLayout()
        self.b_draw = QtWidgets.QPushButton(tr("🎨 Nakreslit kartu"))
        self.b_draw.clicked.connect(self.draw_selected)
        self.b_missing = QtWidgets.QPushButton(tr("🎨 Nakreslit chybějící"))
        self.b_missing.clicked.connect(self.draw_missing)
        self.b_file = QtWidgets.QPushButton(tr("📄 Ze souboru…"))
        self.b_file.clicked.connect(self.from_file)
        self.b_del = QtWidgets.QPushButton(tr("🗑 Odebrat kartu"))
        self.b_del.clicked.connect(self.remove)
        self.b_edit = QtWidgets.QPushButton(tr("✏ Upravit kartu…"))
        self.b_edit.setToolTip(tr("Napište, co na kartě změnit (např. „red winter coat instead of the dress“, "
                                  "„short hair“) – AI upraví jen to, zbytek zůstane. Umí Gemini, FLUX.2 klein a FLUX.1 Kontext."))
        self.b_edit.clicked.connect(self.edit)
        self.b_save = QtWidgets.QPushButton(tr("💾 Uložit kartu…"))
        self.b_save.setToolTip(tr("Uloží kartu jako obrázek – můžete ji upravit v jiném programu a vložit zpět "
                                  "přes 📄 Ze souboru"))
        self.b_save.clicked.connect(self.save)
        self.b_describe = QtWidgets.QPushButton(tr("📝 Popis z obrázku"))
        self.b_describe.setToolTip(tr("AI si obrázek karty prohlédne a napíše popis postavy (vzhled | oblečení) nebo "
                                      "místa na kartu 👤 Postavy / 🏠 Místa – hodí se po vložení vlastního obrázku. "
                                      "Umí Gemini, Claude a Ollama s modelem pro obrázky (gemma3, llava)."))
        self.b_describe.clicked.connect(self.describe)
        for b in (self.b_draw, self.b_missing, self.b_edit, self.b_describe):
            row.addWidget(b)
        row.addStretch(1)
        row2 = QtWidgets.QHBoxLayout()
        for b in (self.b_file, self.b_save, self.b_del):
            row2.addWidget(b)
        row2.addStretch(1)
        b_close = QtWidgets.QPushButton(tr("Zavřít"))
        b_close.clicked.connect(self.close)
        row2.addWidget(b_close)
        lay.addLayout(row)
        lay.addLayout(row2)
        self._queue: list[tuple[str, str]] = []

    def entries(self) -> list[tuple[str, str]]:
        return ([("char", k) for k in iai.looks(self.project)] + [("place", k) for k in iai.places(self.project)])

    def fill(self):
        cur = self.current()
        self.list.clear()
        for kind, name in self.entries():
            img = iai.refs(self.project, kind).get(name)
            data = book_images.get_image(self.project, img) if img else None
            pm = QtGui.QPixmap()
            if data:
                pm.loadFromData(data)
            icon = QtGui.QIcon(pm.scaled(self.ICON, Qt.KeepAspectRatio, Qt.SmoothTransformation)) if data else QtGui.QIcon()
            it = QtWidgets.QListWidgetItem(icon, ("👤 " if kind == "char" else "🏠 ") + name + "\n"
                                           + (tr("✓ karta je") if data else tr("karta zatím není")))
            it.setData(Qt.UserRole, (kind, name))
            self.list.addItem(it)
            if (kind, name) == cur:
                self.list.setCurrentItem(it)
        if not self.list.count():
            self.list.addItem(tr("Zatím nejsou žádné postavy ani místa – určí je AI na začátku scénáře / popisů "
                                 "obrázků, nebo karta 👤 Postavy → 🤖 Z knihy."))
        self._buttons()

    def current(self):
        it = self.list.currentItem()
        return it.data(Qt.UserRole) if it is not None else None

    def _buttons(self):
        busy, cur = self.page.busy, self.current()
        self.b_draw.setEnabled(not busy and cur is not None)
        self.b_missing.setEnabled(not busy and any(not iai.refs(self.project, k).get(n) for k, n in self.entries()))
        self.b_file.setEnabled(not busy and cur is not None)
        have = cur is not None and bool(iai.refs(self.project, cur[0]).get(cur[1]))
        self.b_del.setEnabled(not busy and have)
        self.b_edit.setEnabled(not busy and have)
        self.b_describe.setEnabled(not busy and have)
        self.b_save.setEnabled(have)

    def _run(self):
        if not self._queue:
            self.fill()
            return
        kind, name = self._queue.pop(0)

        def done(err):
            if err:
                self._queue.clear()
            self._run()

        if not self.page.draw_ref(kind, name, done):
            self._queue.clear()
        self.fill()

    def draw_selected(self):
        cur = self.current()
        if cur:
            self._queue = [cur]
            self._run()

    def draw_missing(self):
        self._queue = [(k, n) for k, n in self.entries() if not iai.refs(self.project, k).get(n)]
        self._run()

    def edit(self, text: str | None = None):
        cur = self.current()
        if not cur:
            return
        if text is None:
            text, ok = QtWidgets.QInputDialog.getText(
                self, tr("✏ Upravit kartu"), tr("Co na kartě {} změnit? (nejlépe anglicky, např. „red winter coat "
                                                "instead of the dress“)").format(cur[1]))
            if not ok:
                return
        if text.strip():
            self.page.draw_ref(cur[0], cur[1], lambda _err: self.fill(), edit=text.strip())
            self.fill()

    def describe(self, who: str | None = None):
        cur = self.current()
        if not cur:
            return
        if who is None and cur[0] == "char":
            who, ok = QtWidgets.QInputDialog.getText(
                self, tr("📝 Popis z obrázku"), tr("Je na obrázku víc lidí? Napište, kterou osobu popsat jako {} "
                                                  "(např. „žena vlevo“, „muž s kloboukem“) – prázdné = hlavní "
                                                  "osoba.").format(cur[1]))
            if not ok:
                return
        if self.page.describe_ref(cur[0], cur[1], lambda _err: self.fill(), who or ""):
            self.fill()

    def save(self):
        cur = self.current()
        img = iai.refs(self.project, cur[0]).get(cur[1]) if cur else None
        data = book_images.get_image(self.project, img) if img else None
        if not data:
            return None
        ext = Path(img).suffix or ".jpg"
        f, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Uložit kartu"), str(Path(self.page.win.cfg.get("last_dir", "")) / f"karta {cur[1]}{ext}"),
            tr("Obrázek (*{})").format(ext))
        if not f:
            return None
        Path(f).write_bytes(data)
        return Path(f)

    def from_file(self):
        cur = self.current()
        if not cur:
            return
        f, _ = QtWidgets.QFileDialog.getOpenFileName(self, tr("Karta"), self.page.win.cfg.get("last_dir", ""),
                                                     tr("Obrázky (*.png *.jpg *.jpeg *.webp *.bmp)"))
        if not f:
            return
        try:
            data, ext = book_images.shrink(Path(f).read_bytes())
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Karta"), tr("Obrázek nejde načíst: {}").format(e))
            return
        iai.set_ref(self.project, cur[0], cur[1], book_images.add_image(self.project, data, ext))
        self._changed()

    def remove(self):
        cur = self.current()
        if cur:
            iai.set_ref(self.project, cur[0], cur[1], None)
            self._changed()

    def _changed(self):
        ed = getattr(self.page, "ed", None)
        if ed is not None:
            ed.mark_changed()
        self.fill()


class ItemEditMixin:
    """↶ Zpět (i Ctrl+Z) a nabídka na pravém tlačítku myši pro seznam scén / panelů.
    Stránka dodá: _list_widget(), _set_items(seznam), _image_actions(menu, k), _item_actions(menu, k), b_undo."""
    UNDO_LIMIT = 30

    def _edit_setup(self):
        lst = self._list_widget()
        lst.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollPerPixel)  # neposkakuje po celých položkách
        lst.verticalScrollBar().setSingleStep(24)
        lst.setContextMenuPolicy(Qt.CustomContextMenu)
        lst.customContextMenuRequested.connect(self._context_menu)
        sc = QtGui.QShortcut(QtGui.QKeySequence.Undo, lst)
        sc.setContext(Qt.WidgetShortcut)
        sc.activated.connect(self.undo)
        self.b_undo.setToolTip(tr("Vrátit poslední změnu obrázků a scén (Ctrl+Z)"))
        self.b_undo.clicked.connect(self.undo)
        self._undo, self._snap = [], []
        self.b_undo.setEnabled(False)

    def _keep_scroll(self, fill, select: int):
        """Znovu naplní seznam po změně (obrázek, popis…) a nechá ho na stejném místě – neposkočí nahoru."""
        lst = self._list_widget()
        bar = lst.verticalScrollBar()
        pos = bar.value()
        lst.setAutoScroll(False)
        try:
            fill(select)
        finally:
            lst.setAutoScroll(True)
        lst.doItemsLayout()
        bar.setValue(pos)
        it = lst.currentItem()
        if it is not None and not lst.visualItemRect(it).intersects(lst.viewport().rect()):
            lst.scrollToItem(it)  # vybraná položka mimo dohled (např. nový panel na konci)

    def _undo_reset(self):
        self._undo = []
        self._snap = copy.deepcopy(self._draw_items())
        self._undo_buttons()

    def _undo_record(self):
        """Volá se před uložením změny: předchozí stav jde vrátit."""
        cur = self._draw_items()
        if cur != self._snap:
            self._undo.append(self._snap)
            del self._undo[:-self.UNDO_LIMIT]
        self._snap = copy.deepcopy(cur)
        self._undo_buttons()

    def _undo_buttons(self):
        self.b_undo.setEnabled(bool(self._undo) and not self.busy)

    def undo(self):
        if not self._undo or self.busy:
            return
        k = self._list_widget().currentRow()
        items = self._undo.pop()
        self._snap = copy.deepcopy(items)
        self._set_items(items, max(0, min(k, len(items) - 1)))
        self._undo_buttons()

    def _image_menu(self, menu, k: int, none_text: str):
        imgs = list((self.project.get("images") or {}).keys())
        sub = menu.addMenu(tr("🖼 Obrázek z knihy"))
        sub.setEnabled(bool(imgs))
        for name in imgs:
            sub.addAction(self._thumb(name), name).triggered.connect(lambda _=False, n=name: self._set_image(k, n))
        menu.addAction(tr("📄 Ze souboru…"), lambda: self._image_from_file(k))
        a = menu.addAction(none_text, lambda: self._set_image(k, None))
        cur = self._draw_items()[k].get("image")
        have = bool(cur)
        a.setEnabled(have)
        a = menu.addAction(tr("🗑 Smazat tento obrázek z knihy…"), lambda: self.delete_book_image(cur))
        a.setToolTip(tr("Obrázek zmizí ze všech panelů komiksu i scén filmu a z nabídky „Obrázek z knihy“"))
        a.setEnabled(have)
        dsub = menu.addMenu(tr("🗑 Smazat obrázek z knihy"))
        dsub.setEnabled(bool(imgs))
        for name in imgs:
            dsub.addAction(self._thumb(name), name).triggered.connect(
                lambda _=False, n=name: self.delete_book_image(n))
        menu.addSeparator()
        a = menu.addAction(tr("💾 Uložit obrázek…"), lambda: self.save_item_image(k))
        a.setToolTip(tr("Uloží nakreslený obrázek do souboru (JPG / PNG)"))
        a.setEnabled(have)

    def delete_book_image(self, name: str | None) -> bool:
        """🗑 Smaže obrázek z knihy – po potvrzení; zmizí ze všech panelů komiksu i scén filmu."""
        if not name or not self.project:
            return False
        uses = sum(it.get("image") == name for it in book_images._panels_and_scenes(self.project))
        text = book_images.in_text(self.project, name)
        msg = tr("Smazat obrázek {} z knihy?").format(name)
        if uses:
            msg += "\n\n" + tr("Je použitý na {} místech (panely komiksu, scény filmu) – všude zmizí.").format(uses)
        if text:
            msg += "\n\n" + tr("Je i v textu knihy ({}) – tam zůstane, z textu ho smažete v editoru.").format(
                ", ".join(text))
        if QtWidgets.QMessageBox.question(self, tr("Smazat obrázek"), msg) != QtWidgets.QMessageBox.Yes:
            return False
        book_images.delete_image(self.project, name)
        for items in [*self._undo, self._snap or []]:  # ↶ Zpět už smazaný obrázek nevrátí
            for it in items:
                if it.get("image") == name:
                    it["image"] = None
        self._thumbs.clear()
        self._set_items(self._draw_items(), max(0, self._list_widget().currentRow()))
        return True

    def _item_image_name(self, k: int, suffix: str = "") -> str:
        import audiobook as ab

        book = (self.project.get("outline") or {}).get("title") or tr("kniha")
        return ab.safe_name(f"{book} – kapitola {self.ci + 1} – {tr(self.DRAW_WHAT)} {k + 1}{suffix}")

    def _save_bytes_as(self, data: bytes, ext: str, name: str) -> Path | None:
        """Okno Uložit jako… (složka exportu knihy) a zápis souboru; vrátí cestu."""
        ed = getattr(self, "ed", None)
        folder = Path(ed.export_dir()) if ed is not None else Path(self.win.cfg.get("last_dir", "") or Path.home())
        f, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, tr("Uložit obrázek"), str(folder / f"{name}.{ext}"),
            tr("Obrázek JPG (*.jpg);;Obrázek PNG (*.png)") if ext == "jpg" else tr("Obrázek PNG (*.png);;Obrázek JPG (*.jpg)"))
        if not f:
            return None
        path = Path(f)
        want = path.suffix.lower().lstrip(".").replace("jpeg", "jpg")
        if want in ("jpg", "png") and want != ext:  # převést na zvolený formát
            from PIL import Image
            import io

            with Image.open(io.BytesIO(data)) as im:
                buf = io.BytesIO()
                (im.convert("RGB") if want == "jpg" else im).save(buf, "JPEG" if want == "jpg" else "PNG", quality=92)
                data = buf.getvalue()
        elif want not in ("jpg", "png"):
            path = path.with_suffix("." + ext)
        path.write_bytes(data)
        self.append(tr("💾 Obrázek uložen: {}").format(path))
        return path

    def save_item_image(self, k: int) -> Path | None:
        """💾 Uložit nakreslený obrázek scény / panelu (bez textu) do souboru."""
        items = self._draw_items()
        name = items[k].get("image") if 0 <= k < len(items) else None
        data = book_images.get_image(self.project, name) if name else None
        if not data:
            return None
        ext = name.rsplit(".", 1)[-1].lower().replace("jpeg", "jpg") if "." in name else "png"
        return self._save_bytes_as(data, ext if ext in ("jpg", "png") else "png", self._item_image_name(k))

    def _context_menu(self, pos):
        if self.busy or not self.project:
            return
        lst = self._list_widget()
        it = lst.itemAt(pos)
        if it is not None:
            lst.setAutoScroll(False)  # seznam se pod myší neposune – položka zůstane, kde je
            lst.setCurrentItem(it)
            lst.setAutoScroll(True)
        self.context_menu(lst.currentRow()).exec(lst.viewport().mapToGlobal(pos))

    def context_menu(self, k: int) -> QtWidgets.QMenu:
        menu = QtWidgets.QMenu(self)
        if 0 <= k < len(self._draw_items()):
            what = tr(self.DRAW_WHAT_4)
            a = menu.addAction(tr("🖌 Nakreslit {} (AI)").format(what), lambda: self.draw_items(all_missing=False))
            a.setToolTip(tr("Nakreslí obrázek podle popisu – nebo podle textu z knihy, když popis chybí"))
            f = a.font()
            f.setBold(True)
            a.setFont(f)
            missing = sum(1 for i in range(len(self._draw_items())) if self._draw_missing(i))
            b = menu.addAction(tr("🖌 Nakreslit všechny chybějící ({})").format(missing),
                               lambda: self.draw_items(all_missing=True))
            b.setEnabled(missing > 0)
            menu.addAction(tr("✏ Popis obrázku…"), self.edit_prompt)
            menu.addSeparator()
            self._image_actions(menu, k)
            menu.addSeparator()
        self._item_actions(menu, k)
        menu.addSeparator()
        a = menu.addAction(tr("↶ Zpět"), self.undo)
        a.setShortcut(QtGui.QKeySequence.Undo)
        a.setEnabled(bool(self._undo))
        return menu


class PhotoFolderMixin:
    """Připravené fotky ze složky a FFmpeg na požádání – pro komiks a film z audioknihy."""

    def choose_photos(self) -> list[Path]:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Složka s fotkami či obrázky"),
                                                            self.win.cfg.get("last_dir", ""))
        if not folder:
            return []
        photos = film.list_photos(folder)
        if not photos:
            QtWidgets.QMessageBox.information(self, tr("Fotky"), tr("Ve složce nejsou obrázky (JPG, PNG, WebP, BMP)."))
        return photos

    def _add_photo(self, path: Path) -> str | None:
        """Fotka do knihy (zmenšená) → název obrázku."""
        try:
            data, ext = book_images.shrink(Path(path).read_bytes())
        except Exception as e:  # noqa: BLE001
            self.log.appendPlainText(tr("✗ Obrázek {} nejde načíst: {}").format(Path(path).name, e))
            return None
        return book_images.add_image(self.project, data, ext)

    def with_ffmpeg(self, then):
        """FFmpeg připravený (případně stáhnout na pozadí) → then(cesta)."""
        ff = film.ffmpeg_exe()
        if ff:
            then(ff)
            return
        if QtWidgets.QMessageBox.question(self, tr("FFmpeg"), tr(
                "Je potřeba program FFmpeg – stáhnout ho teď (jednou, asi 100–150 MB)?")) != QtWidgets.QMessageBox.Yes:
            return
        self._busy(True)

        def done(ff, err):
            self._busy(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            then(ff)

        run_bg(lambda: film.download_ffmpeg(self.append), done, owner=self)


class PhotoFilmBox(PhotoFolderMixin, QtWidgets.QGroupBox):
    """Film z hotové audioknihy a složky fotek: fotky rovnoměrně po celé délce, pohyb kamery, prolínání,
    titulky volitelně z přepisu řeči (Whisper). Nepotřebuje text knihy."""

    def __init__(self, win):
        super().__init__(tr("Film z hotové audioknihy a fotek (bez textu knihy)"))
        self.win = win
        self.cancel = threading.Event()
        self.busy = False
        self.audio_dir: Path | None = None
        self.photos: list[Path] = []
        self.on_done = None
        lay = QtWidgets.QVBoxLayout(self)
        r1 = QtWidgets.QHBoxLayout()
        self.b_audio = QtWidgets.QPushButton(tr("🎧 Audiokniha…"))
        self.b_audio.setToolTip(tr("Složka se soubory audioknihy (MP3, M4B, WAV…) – každý soubor bude jedno video"))
        self.b_audio.clicked.connect(self.choose_audio)
        self.b_pics = QtWidgets.QPushButton(tr("🖼 Fotky…"))
        self.b_pics.setToolTip(tr("Složka s fotkami či obrázky – rozdělí se rovnoměrně po celé audioknize "
                                  "(v pořadí podle názvu)"))
        self.b_pics.clicked.connect(self.choose_pics)
        self.info = label("", "Hint")
        for w in (self.b_audio, self.b_pics):
            r1.addWidget(w)
        r1.addWidget(self.info, 1)
        lay.addLayout(r1)
        r2 = QtWidgets.QHBoxLayout()
        self.size = QtWidgets.QComboBox()
        for key in film.SIZES:
            self.size.addItem(key, key)
        self.subs = QtWidgets.QCheckBox(tr("titulky z přepisu řeči (Whisper)"))
        self.subs.setToolTip(tr("Řeč se přepíše na text ve vašem počítači (zdarma); trvá to déle"))
        r2.addWidget(self.size)
        r2.addWidget(self.subs)
        r2.addStretch(1)
        self.b_start = QtWidgets.QPushButton(tr("🎬 Vytvořit film z fotek"))
        self.b_start.clicked.connect(self.start)
        r2.addWidget(self.b_start)
        lay.addLayout(r2)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        lay.addWidget(self.bar)
        lay.addWidget(GpuLine(self.bar))  # využití grafické karty při práci
        lay.addWidget(qt_power.ShutdownBox())
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(80)
        lay.addWidget(self.log, 1)
        self._info()

    def _info(self):
        a = self.audio_dir.name if self.audio_dir else tr("audiokniha nevybrána")
        self.info.setText(f"{a} · " + tr("{} fotek").format(len(self.photos)))
        self.b_start.setEnabled(self.busy or bool(self.audio_dir and self.photos))

    def choose_audio(self):
        d = QtWidgets.QFileDialog.getExistingDirectory(self, tr("Složka s audioknihou"),
                                                       self.win.cfg.get("last_dir", ""))
        if d:
            self.audio_dir = Path(d)
            self._info()

    def choose_pics(self):
        photos = self.choose_photos()
        if photos:
            self.photos = photos
            self._info()

    def append(self, msg: str):
        bridge().later(lambda: self.log.appendPlainText(msg))

    def _busy(self, on: bool):
        self.busy = on
        if on:
            self.cancel.clear()
            self.bar.setValue(0)
        self.bar.setVisible(on)
        self.log.setVisible(True)
        for w in (self.b_audio, self.b_pics, self.size, self.subs):
            w.setEnabled(not on)
        self.b_start.setText(tr("⏹ Zastavit") if on else tr("🎬 Vytvořit film z fotek"))

    def start(self):
        if self.busy:
            self.cancel.set()
            self.log.appendPlainText(tr("Zastavuji…"))
            return
        self.with_ffmpeg(self._run)

    def _run(self, ff: str):
        import media
        import transcribe as tsc

        try:
            tracks = media.load_folder(self.audio_dir, "audio", ff)
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Film z fotek"), str(e))
            return
        if not tracks:
            QtWidgets.QMessageBox.information(self, tr("Film z fotek"), tr("Ve složce nejsou zvukové soubory."))
            return
        size, photos, book = film.SIZES[self.size.currentData()], list(self.photos), self.audio_dir.name
        segments = ((lambda t: tsc.transcribe(t.path, ff, "small", self.append, self.cancel))
                    if self.subs.isChecked() else None)
        self._busy(True)
        self.log.clear()

        def work():
            return film.photo_film(ff, tracks, photos, self.audio_dir.parent, size, book, segments, self.append,
                                   lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000))), self.cancel)

        def done(files, err):
            self._busy(False)
            if qt_power.finished(self, not err, tr("Film z fotek"), self.log.appendPlainText):
                return
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            self.log.appendPlainText(tr("✓ Hotovo: {} videí ve složce {}").format(len(files), files[0].parent))
            if self.on_done:
                self.on_done(files[0].parent)

        run_bg(work, done, owner=self)


class FilmPage(AiDraw, ItemEditMixin, QtWidgets.QWidget):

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

        hint = ("Obrázkový film = audiokniha s obrázky: každá kapitola se uloží jako video MP4, ve kterém vypravěč čte "
                "text, obrázky z knihy se pomalu přibližují a prolínají a dole běží titulky. Přehrajete ho v televizi, "
                "v telefonu nebo nahrajete na YouTube.")
        self.b_book = QtWidgets.QPushButton(tr("📂 Otevřít knihu…"))
        self.b_book.setToolTip(tr("Otevřít knihu (*.kniha.json, EPUB, DOCX…) – film se dělá z knihy v okně knihy"))
        self.b_book.clicked.connect(self.open_book)
        self.b_cover_ai = QtWidgets.QPushButton(tr("🎨 Obálka AI…"))
        self.b_cover_ai.setToolTip(tr("AI navrhne obálku knihy s názvem a autorem – film jí začíná (uloží se do knihy)"))
        self.b_cover_ai.clicked.connect(lambda: __import__("qt_cover").ai_book_cover(self))
        self.ch_list = QtWidgets.QListWidget()
        self.ch_list.setMaximumWidth(150)  # úzký – víc místa pro panely; celý název ukáže bublina
        self.ch_list.setTextElideMode(Qt.ElideRight)
        self.ch_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.ch_list.currentRowChanged.connect(self.show_chapter)
        self.scene_list = QtWidgets.QListWidget()
        self.scene_list.setIconSize(QtCore.QSize(*THUMB))
        self.scene_list.setWordWrap(True)
        self.scene_list.setSpacing(2)
        self.scene_list.setMinimumHeight(120)
        self.scene_list.itemDoubleClicked.connect(lambda _it: self.pick_image())
        self.scene_list.currentRowChanged.connect(self.show_scene)
        self.scene_info = QtWidgets.QPlainTextEdit()
        self.scene_info.setReadOnly(True)
        self.scene_info.setMaximumHeight(110)
        self.scene_info.setToolTip(tr("Text scény z knihy – z něj AI napíše popis obrázku, když pole Popis "
                                      "obrázku necháte prázdné"))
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
        self.b_undo = QtWidgets.QPushButton(tr("↶ Zpět"))
        self.scene_count = QtWidgets.QSpinBox()
        self.scene_count.setRange(0, 200)
        self.scene_count.setSpecialValueText(tr("podle textu"))
        self.scene_count.setValue(int(cfg.get("film_scene_count", 0) or 0))
        self.scene_count.setToolTip(tr("Kolik scén (obrázků) má mít kapitola při „↺ Navrhnout znovu“. „podle textu“ = "
                                       "u každého obrázku z knihy a asi po minutě řeči. Číslo = právě tolik stejně "
                                       "dlouhých scén (nejvýš tolik, kolik má kapitola odstavců)."))
        self.scene_count.valueChanged.connect(self._scene_count_changed)
        self.voice = QtWidgets.QComboBox()
        for key, v in ab.all_voices().items():
            self.voice.addItem(f"{v['name']} – {tr(v['info'])}", key)
        self.voice.setCurrentIndex(max(0, self.voice.findData(cfg.get("audiobook_voice", "jirka"))))
        self.multi = QtWidgets.QCheckBox(tr("postavy v dialozích jinými hlasy"))
        self.multi.setToolTip(tr("Hlasy postav se nastavují v okně knihy → Kniha → 🎧 Audiokniha"))
        self.size = QtWidgets.QComboBox()
        self.size.addItem(tr("720p (1280×720) – rychlejší"), "720p")
        self.size.addItem(tr("1080p (1920×1080) – ostřejší"), "1080p")
        self.size.setCurrentIndex(max(0, self.size.findData(cfg.get("film_size", "720p"))))
        self.size.setSizeAdjustPolicy(QtWidgets.QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.size.setMinimumContentsLength(17)
        self.subs = QtWidgets.QCheckBox(tr("titulky"))
        self.subs.setToolTip(tr("Titulky v MP4 (zapnou se v přehrávači) a vedle i soubor .srt"))
        self.subs.setChecked(cfg.get("film_subtitles", True))
        self.ch_from, self.ch_to = QtWidgets.QSpinBox(), QtWidgets.QSpinBox()
        for sb in (self.ch_from, self.ch_to):
            sb.valueChanged.connect(self.update_info)
        self.b_open = QtWidgets.QPushButton(tr("📂 Otevřít složku"))
        self.b_open.setVisible(False)
        self.b_open.clicked.connect(self.open_folder)
        self.b_start = QtWidgets.QPushButton(tr("🎬 Vytvořit obrázkový film"))
        self.b_start.setObjectName("Primary")
        self.b_start.clicked.connect(self.start)
        self.photo_box = PhotoFilmBox(win)

        # ---------- pás karet (jako ve Wordu)
        tabs = [(tr("Domů"), rb.row(
            rb.group(tr("Kniha"), [self.b_book], [self.b_cover_ai]),
            rb.group(tr("Scény"), [self.b_add, self.b_del, self.b_undo], [self.b_reset, tr("Scén:"), self.scene_count]),
            rb.group(tr("Obrázek"), [self.b_image])))]
        tabs += self._ai_tabs(cfg)
        tabs.append((tr("🎬 Video"), rb.row(
            rb.group(tr("Vypravěč"), [self.voice], [self.multi]),
            rb.group(tr("Video"), [self.size], [self.subs]),
            rb.group(tr("Kapitoly"), [self.ch_from, tr("až"), self.ch_to]))))
        pb = self.photo_box
        tabs.append((tr("📷 Film z fotek"), rb.row(
            rb.group(tr("Audiokniha a fotky"), [pb.b_audio], [pb.b_pics]),
            rb.group(tr("Video"), [pb.size], [pb.subs]))))
        top, self.ribbon = rb.bar(tabs, tr("Vytvořit"), [self.b_start, self.b_open, pb.b_start])
        pb.b_start.setVisible(False)
        self._book_parts = [self.ribbon.widget(i) for i in range(1, self.ribbon.count() - 1)] + [
            self.b_add, self.b_del, self.b_reset, self.b_undo, self.b_image, self.b_start, self.scene_count]
        self.photo_tab = self.ribbon.count() - 1

        # ---------- pracovní plocha: kapitoly | scény | popis a text scény
        self.book_info = label("", None)
        self.hint = label(hint, "Hint")
        self.hint.setVisible(False)  # bez popisu nahoře – vysvětlení je v bublině
        self.book_info.setToolTip(tr(hint))
        self.body = QtWidgets.QSplitter(Qt.Horizontal)
        self.body.setChildrenCollapsible(False)
        self.body.addWidget(self.ch_list)
        self.body.addWidget(self.scene_list)
        right = QtWidgets.QWidget()
        rl = QtWidgets.QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        self.scene_info.setMaximumHeight(16777215)
        rl.addWidget(self._text_and_prompt_tabs(self.scene_info, "📖 Text scény"), 1)
        self.body.addWidget(right)
        self.body.setStretchFactor(1, 3)
        self.body.setStretchFactor(2, 2)
        self.body.setSizes([150, 520, 360])
        book_page = QtWidgets.QWidget()
        bl = QtWidgets.QVBoxLayout(book_page)
        bl.setContentsMargins(10, 6, 10, 0)
        bl.addWidget(self.book_info)
        bl.addWidget(self.hint)
        bl.addWidget(self.body, 1)
        self.work = QtWidgets.QStackedWidget()
        self.work.addWidget(book_page)
        photo_page = QtWidgets.QScrollArea()
        photo_page.setWidgetResizable(True)
        photo_page.setFrameShape(QtWidgets.QFrame.NoFrame)
        photo_page.setWidget(self.photo_box)
        self.work.addWidget(photo_page)
        self.ribbon.currentChanged.connect(self._ribbon_tab)

        # ---------- průběh a záznam dole
        self.info = label("", "Hint")
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setVisible(False)
        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(50)
        split = QtWidgets.QSplitter(Qt.Vertical)
        split.setChildrenCollapsible(False)
        split.addWidget(self.work)
        self.bottom = rb.bottom(self.info, self.bar, GpuLine(self.bar), self.log, self._save_row())
        split.addWidget(self.bottom)
        split.setStretchFactor(0, 5)
        split.setStretchFactor(1, 1)
        split.setSizes([520, 120])
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(top)
        root.addWidget(split, 1)
        self._edit_setup()
        self.folder: Path | None = None
        self.on_done = None  # hotový film → záložka Hotový film (úpravy, jiný formát)
        self.refresh()

    def _ribbon_tab(self, i: int):
        """Karta „Film z fotek“ ukáže pod pásem film z fotek (bez knihy), ostatní karty film z knihy."""
        photos = i == self.photo_tab
        self.work.setCurrentIndex(1 if photos else 0)
        self.bottom.setVisible(not photos)
        self.b_start.setVisible(not photos)
        self.photo_box.b_start.setVisible(photos)
        if photos:
            self.b_open.setVisible(False)

    # ------------------------------------------------------------ kniha
    def refresh(self):
        """Kniha z okna knihy (pokud nějaká je otevřená)."""
        ed = getattr(self.win, "editor", None)  # při stavbě okna ještě není
        if ed is not None:
            ed.store_current()
        changed = ed is not self.ed
        old, self.ed = self.ed, ed
        self._watch_save(old, ed)
        proj = ed.project if ed is not None else None
        has = bool(proj and proj.get("chapters"))
        self._enable(has)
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
            self.ch_list.item(i).setToolTip(f"{i + 1}. {t}")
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

    # ------------------------------------------------------------ 📝 zkrácený film
    def _tempo_groups(self) -> list:
        self.short_check = QtWidgets.QCheckBox(tr("📝 Zkrácený film"))
        self.short_check.setToolTip(tr("Vypravěč nečte celou kapitolu, ale zkrácené převyprávění od AI (jde upravit) – "
                                       "film je kratší a děj jde rychleji. Vypnuto = celý text jako dosud. Scény "
                                       "celého a zkráceného filmu se ukládají zvlášť – přepnutím se nic neztratí."))
        self.short_check.toggled.connect(self._short_toggled)
        self.short_len = QtWidgets.QComboBox()
        for r, text in film.SHORT_RATIOS.items():
            self.short_len.addItem(tr(text), r)
        self.short_len.setToolTip(tr("Jak moc AI text zkrátí (platí pro nové zkrácení)"))
        self.short_len.currentIndexChanged.connect(self._short_len_changed)
        self.b_short_ai = QtWidgets.QPushButton(tr("🤖 Zkrátit text"))
        self.b_short_ai.setToolTip(tr("AI (zvolená u „popis píše“) napíše zkrácené převyprávění této kapitoly nebo "
                                      "kapitol od–do – nahradí to současné. Chybějící se zkrátí i samy při "
                                      "🎬 Vytvořit."))
        self.b_short_ai.clicked.connect(self.short_from_ai)
        self.b_short_edit = QtWidgets.QPushButton(tr("✏ Upravit zkrácený text…"))
        self.b_short_edit.setToolTip(tr("Zkrácený text této kapitoly – co v něm napíšete, to vypravěč přečte "
                                        "(odstavce oddělte prázdným řádkem)"))
        self.b_short_edit.clicked.connect(lambda: self.edit_short())
        return [rb.group(tr("Zkrácený film"), [self.short_check, self.short_len],
                         [self.b_short_ai, self.b_short_edit])]

    def _show_short(self):
        if not hasattr(self, "short_check"):
            return
        proj = self.project
        on = film.short_on(proj)
        for w, val in ((self.short_check, on),):
            if w.isChecked() != val:
                w.blockSignals(True)
                w.setChecked(val)
                w.blockSignals(False)
        i = max(0, self.short_len.findData(film.short_ratio(proj)))
        if self.short_len.currentIndex() != i:
            self.short_len.blockSignals(True)
            self.short_len.setCurrentIndex(i)
            self.short_len.blockSignals(False)
        self.short_len.setEnabled(bool(proj))
        self.b_short_ai.setEnabled(bool(proj) and not self.busy)
        self.b_short_edit.setEnabled(bool(proj) and on and self.ci >= 0)

    def _short_toggled(self, on: bool):
        proj = self.project
        if not proj or on == film.short_on(proj):
            return
        if on:
            proj.setdefault("film", {})["short"] = True
        else:
            (proj.get("film") or {}).pop("short", None)
        self.ed.mark_changed()
        self._show_short()
        self.show_chapter(self.ci)
        self.update_info()
        if on and self.ci >= 0:
            miss = film.missing_short(proj, self.chapters())
            self.append(tr("📝 Zkrácený film zapnutý.") + (" " + tr("Kapitoly {} ještě zkrácený text nemají – "
                                                               "🤖 Zkrátit text, nebo se zkrátí samy při "
                                                               "🎬 Vytvořit.").format(", ".join(str(c + 1) for c in miss))
                                                      if miss else ""))

    def _short_len_changed(self):
        proj = self.project
        if not proj:
            return
        proj.setdefault("film", {})["short_ratio"] = self.short_len.currentData()
        self.ed.mark_changed()
        self.update_info()

    def short_from_ai(self):
        if self.busy or self.ci < 0 or not self.project:
            return
        chapters = self._ask_chapters(tr("🤖 Zkrátit text"))
        if chapters:
            self.make_short(chapters)

    def make_short(self, chapters: list[int], then=None):
        """📝 Zkrácené převyprávění kapitol od AI (na pozadí); then = co udělat potom (třeba 🎬 Vytvořit)."""
        try:
            complete = self._ai_complete()
        except Exception as e:  # noqa: BLE001
            QtWidgets.QMessageBox.warning(self, tr("Obrázkový film"), str(e))
            return
        proj, ratio = self.project, film.short_ratio(self.project)
        # rozepsaná zkrácení (zastavená uprostřed kapitoly) – pokračuje se od hotové části
        resumes = {ci: film.short_partial(proj, ci, ratio) for ci in chapters}
        self._busy(True)

        def work():
            for n, ci in enumerate(chapters, 1):
                if self.cancel.is_set():
                    raise film.FilmError(tr("Zastaveno."))
                self.append(tr("📝 Zkracuji kapitolu {}…").format(ci + 1)
                            + (f" ({n}/{len(chapters)})" if len(chapters) > 1 else ""))
                paras = film.ai_short(proj, ci, complete, ratio, self.append, self.cancel, resume=resumes[ci],
                                      on_part=lambda ps, d, t, ci=ci: bridge().later(
                                          lambda: self._short_part(proj, ci, ps, d, t, ratio)))
                bridge().later(lambda ci=ci, paras=paras: self._short_done(proj, ci, paras))

        def done(_res, err):
            self._busy(False)
            if err:
                self.log.appendPlainText("✗ " + str(err))
                if any(film.short_partial(proj, c) for c in chapters):
                    self.log.appendPlainText(tr("ℹ Hotové části zkrácení zůstaly uložené – 🤖 Zkrátit text "
                                                "příště pokračuje od místa, kde se skončilo."))
                qt_power.finished(self, False, tr("Zkrácení textu"), self.append)
                return
            if then is not None:
                then()
            else:
                qt_power.finished(self, True, tr("Zkrácení textu"), self.append)

        run_bg(work, done, owner=self)

    def _short_part(self, proj, ci: int, paras: list[str], done: int, total: int, ratio: int):
        """Hotová část zkrácení: hned se uloží a ukáže – po zastavení zůstane a AI na ni příště naváže."""
        if proj is not self.project:
            return
        film.set_short_partial(proj, ci, paras, done, total, ratio)
        self.ed.mark_changed()
        self.log.appendPlainText(tr("   ✓ část {}/{} zkrácena (uloženo)").format(done, total))
        if ci == self.ci and film.short_on(proj):
            self.show_chapter(ci)

    def _short_done(self, proj, ci: int, paras: list[str]):
        if proj is not self.project:
            return
        before = sum(len(p.split()) for p in ab.chapter_texts(proj)[ci][1])
        film.set_short(proj, ci, paras)
        self.ed.mark_changed()
        self.log.appendPlainText(tr("✓ Kapitola {} zkrácena: {} → {} slov.").format(
            ci + 1, before, sum(len(p.split()) for p in paras)))
        if ci == self.ci and film.short_on(proj):
            self.show_chapter(ci)
        self.update_info()

    def edit_short(self, text: str | None = None) -> bool:
        """✏ Zkrácený text kapitoly ručně (text = bez okna, pro testy)."""
        if self.ci < 0 or not self.project:
            return False
        if text is None:
            cur = "\n\n".join(film.short_paras(self.project, self.ci))
            text, ok = QtWidgets.QInputDialog.getMultiLineText(
                self, tr("✏ Zkrácený text kapitoly {}").format(self.ci + 1),
                tr("Co tu napíšete, to vypravěč ve zkráceném filmu přečte. Odstavce oddělte prázdným řádkem; "
                   "prázdné = kapitola se zkrátí znovu pomocí AI."), cur)
            if not ok:
                return False
        import re as _re

        film.set_short(self.project, self.ci, _re.split(r"\n\s*\n", text))
        self.ed.mark_changed()
        self.show_chapter(self.ci)
        self.update_info()
        return True

    def show_chapter(self, ci: int):
        if ci < 0 or not self.project:
            return
        self.ci = ci
        self.scenes = film.scenes_for(self.project, ci)
        self.fill_scenes()
        self._undo_reset()
        self._show_short()
        if film.short_on(self.project) and film.short_outdated(self.project, ci):
            self.append(tr("ℹ Text kapitoly {} se od zkrácení změnil – zkrácený text zůstal. Nové zkrácení: "
                           "⏩ Tempo → 🤖 Zkrátit text.").format(ci + 1))
        if film.scenes_outdated(self.project, ci):
            self.append(tr("ℹ Text kapitoly {} se od scén změnil – scény s popisy a obrázky zůstaly. Nové "
                           "rozdělení podle textu: ↺ Navrhnout znovu.").format(ci + 1))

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
            text = (tr("Scéna {} · {} · asi {} s").format(k + 1, where, round(words / 2.3)) + self._place_suffix(s)
                    + "\n„" + (start[:110] + "…" if len(start) > 110 else start) + "“"
                    + ("" if s.get("image") else "\n" + tr("(titulní karta – bez obrázku)")))
            it = QtWidgets.QListWidgetItem(self._thumb(s.get("image")), text)
            self.scene_list.addItem(it)
        self.scene_list.setCurrentRow(min(select, len(self.scenes) - 1))

    def _show_prompt(self, k: int):
        self.show_scene(k)

    def show_scene(self, k: int):
        self._set_prompt_edit(k)
        if not (0 <= k < len(self.scenes)) or not self.project:
            self.scene_info.clear()
            return
        self.scene_info.setPlainText(tr("📖 Text scény z knihy:") + "\n" + film.scene_text(self.project, self.ci,
                                                                                         self.scenes, k))

    def _save(self, select: int = 0):
        self._undo_record()
        film.save_scenes(self.project, self.ci, self.scenes)
        self.ed.mark_changed()
        self._keep_scroll(self.fill_scenes, select)

    def pick_image(self):
        k = self.scene_list.currentRow()
        if k < 0 or not self.project:
            return
        menu = QtWidgets.QMenu(self)
        self._image_actions(menu, k)
        menu.exec(QtGui.QCursor.pos())

    # háčky pro ItemEditMixin
    def _list_widget(self):
        return self.scene_list

    def _store_items(self):
        film.save_scenes(self.project, self.ci, self.scenes)
        self.ed.mark_changed()

    def _set_items(self, items: list[dict], select: int = 0):
        self.scenes = items
        film.save_scenes(self.project, self.ci, self.scenes)
        self.ed.mark_changed()
        self._keep_scroll(self.fill_scenes, select)

    def _image_actions(self, menu, k: int):
        self._image_menu(menu, k, tr("🗑 Odebrat obrázek (titulní karta)"))

    def _item_actions(self, menu, k: int):
        menu.addAction(tr("➕ Nová scéna…"), self.add_scene)
        a = menu.addAction(tr("➖ Odebrat scénu"), self.remove_scene)
        a.setEnabled(k > 0)
        menu.addAction(tr("↺ Navrhnout znovu"), self.reset_scenes)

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

    def _scene_count_changed(self, n: int):
        self.win.cfg["film_scene_count"] = n
        self.win.save_cfg()

    def _new_scenes(self, ci: int) -> list[dict]:
        _t, paras, images = film.chapter_items(self.project, ci)
        n = self.scene_count.value()
        cover = self.project.get("cover")
        return film.even_scenes(paras, images, n, cover) if n else film.default_scenes(paras, images, cover)

    def reset_scenes(self):
        """↺ Navrhnout znovu: scény v této kapitole, nebo v kapitolách od–do (podle „Scén:“)."""
        if self.busy or self.ci < 0 or not self.project:
            return
        chapters = self._ask_chapters(tr("↺ Navrhnout scény znovu"))
        if not chapters:
            return
        lost = [c for c in chapters if any((sc.get("prompt") or "").strip() or iai.is_ai_prompt(sc)
                                           for sc in self._items_of(c))]
        if lost and QtWidgets.QMessageBox.question(
                self, tr("Obrázkový film"),
                tr("Kapitoly {} mají popisy nebo obrázky od AI – po novém rozdělení scén se z nich nepoužijí. "
                   "Navrhnout scény znovu?").format(", ".join(str(c + 1) for c in lost))) != QtWidgets.QMessageBox.Yes:
            return
        for ci in chapters:
            if ci == self.ci:
                self.scenes = self._new_scenes(ci)
                self._save()
            else:
                film.save_scenes(self.project, ci, self._new_scenes(ci))
                self.ed.mark_changed()
        self.append(tr("✓ Scény navrženy znovu: {} kapitol.").format(len(chapters)))

    # ------------------------------------------------------------ kreslení AI (háčky pro AiDraw)
    DRAW_WHAT = "scéna"
    DRAW_WHAT_4 = "scénu"

    def _draw_items(self) -> list[dict]:
        return self.scenes

    def _draw_current(self) -> int:
        return self.scene_list.currentRow()

    def _draw_text(self, k: int) -> str:
        return self._text_of(self.ci, self.scenes, k)

    def _draw_context(self, k: int) -> str:
        return self._context_of(self.ci, self.scenes, k)

    def _draw_missing(self, k: int) -> bool:
        return film.needs_picture(self.scenes, k)

    def _items_of(self, ci: int) -> list[dict]:
        return self.scenes if ci == self.ci else film.scenes_for(self.project, ci)

    def _text_of(self, ci: int, items: list[dict], k: int) -> str:
        return film.scene_text(self.project, ci, items, k)

    def _context_of(self, ci: int, items: list[dict], k: int) -> str:
        return (film.scene_text(self.project, ci, items, k - 1)[-1500:] if k > 0 else "") \
            + film.prev_picture_hint(self.project, items, k)

    def _missing_of(self, items: list[dict], k: int) -> bool:
        return film.needs_picture(items, k)

    def _store_of(self, ci: int, items: list[dict]) -> None:
        film.save_scenes(self.project, ci, items)
        self.ed.mark_changed()

    def _draw_key(self):
        return self.ci

    def _draw_save(self, k: int):
        self._save(k)

    def draw_scenes(self, all_missing: bool):
        self.draw_items(all_missing)

    def _busy(self, on: bool):
        self.busy = on
        if on:
            self.cancel.clear()
            self.bar.setValue(0)
        self.bar.setVisible(on)
        for w in (self.b_draw, self.b_draw_all, self.b_prompt, self.b_describe, self.b_test, self.b_add, self.b_del, self.b_reset,
                  self.b_image, self.b_short_ai, self.b_short_edit):
            w.setEnabled(not on)  # seznam kapitol zůstává – při kreslení jde nahlížet do hotových kapitol
        self.b_place_fill.setEnabled(not on)
        self._show_place_box(self._draw_current())
        self._undo_buttons()
        self.b_start.setText(tr("⏹ Zastavit") if on else tr("🎬 Vytvořit obrázkový film"))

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

    def start(self, *_a, _keep_log: bool = False):
        if self.busy:
            self.cancel.set()
            self.log.appendPlainText(tr("Zastavuji…"))
            return
        if not self.project:
            return
        self.ed.store_current()
        miss = film.missing_short(self.project, self.chapters()) if film.short_on(self.project) else []
        if miss:  # 📝 zkrácený film: chybějící zkrácené texty nejdřív napíše AI, pak se film vytvoří
            self.append(tr("📝 Zkrácený film: nejdřív zkrátím kapitoly {}.").format(", ".join(str(c + 1) for c in miss)))
            self.make_short(miss, then=lambda: self.start(_keep_log=True))
            return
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
        self._busy(True)
        self.b_open.setVisible(False)
        if not _keep_log:  # po 📝 zkrácení zůstane záznam, kolik slov měly kapitoly
            self.log.clear()

        def work():
            return film.make_film(proj, out_dir, synth, chapters, size, subs, voices, plan, log=self.append,
                                  progress=lambda f: bridge().later(lambda: self.bar.setValue(int(f * 1000))),
                                  cancel=self.cancel)

        def done(files, err):
            self._busy(False)
            if qt_power.finished(self, not err, tr("Film"), self.log.appendPlainText):
                return
            if err:
                self.log.appendPlainText("✗ " + str(err))
                return
            self.folder = files[0].parent
            self.log.appendPlainText(tr("✓ Hotovo: {} videí ve složce {}").format(len(files), self.folder))
            self.b_open.setVisible(True)
            if self.on_done:
                self.on_done(self.folder)

        run_bg(work, done, owner=self)

    def open_folder(self):
        if self.folder and hasattr(os, "startfile"):
            os.startfile(str(self.folder))
        elif self.folder:
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(self.folder)))

