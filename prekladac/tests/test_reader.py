"""Čtečka ve Windows (režim Čtení v okně knihy) – běží bez obrazovky (offscreen)."""

import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui  # noqa: E402

LOREM = "Příliš žluťoučký kůň úpěl ďábelské ódy, když se večer vracel domů přes louku plnou rosy. "


def project(n=3, paras=14):
    chapters, outline = [], []
    for c in range(n):
        text = "\n\n".join(f"Odstavec {c + 1}.{p + 1}. " + LOREM * 3 for p in range(paras))
        chapters.append({"text": text, "summary": ""})
        outline.append({"title": f"Cesta číslo {c + 1}", "summary": ""})
    return {"outline": {"title": "Kůň a louka", "chapters": outline}, "chapters": chapters, "author": "Autor",
            "language": "čeština", "format": {"font": "Georgia", "size": 12}}


def settle(app, w):
    """Počkat, až okno dostane konečnou velikost (ve Windows chodí změna velikosti se zpožděním)."""
    from PySide6.QtTest import QTest

    QTest.qWaitForWindowExposed(w, 2000)
    w.layout().activate()
    w.grab()  # první vykreslení (ve Windows může změnit měření písma)
    for _ in range(10):
        app.processEvents()
        QTest.qWait(10)


@pytest.fixture()
def qapp(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    from qt_reader import Reader

    for w in app.topLevelWidgets():  # jen okna z testu (ne vnitřní okna Qt jako bublina nápovědy)
        if isinstance(w, (QtWidgets.QMainWindow, QtWidgets.QDialog, Reader)):
            w.blockSignals(True)
            w.hide()
            w.deleteLater()
    QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
    app.processEvents()


def test_reader_pages_turn_search_marks_and_state(qapp):
    from qt_reader import Reader

    cfg = {}
    r = Reader(project(), cfg)
    r.resize(700, 900)  # na výšku → jedna strana
    r.show()
    settle(qapp, r)
    v = r.view
    assert not v.two and v.pages > 5
    assert [n for n, _p in r.chapters] == ["Cesta číslo 1", "Cesta číslo 2", "Cesta číslo 3"]
    # Ve Windows se sazba ustálí až po zpracování událostí okna – číslo stránky se pak může posunout,
    # místo čtení (kotva) ale zůstává. Test proto hlídá místo čtení, ne pevné číslo stránky.
    def settled():
        qapp.processEvents()
        assert v.turning is None and v.page == v._norm(v.page_of(v.anchor))
        return v.anchor

    a0 = settled()
    v.turn(1, animate=False)
    a1 = settled()
    assert a1 > a0
    # animace otočení stránky doběhne a místo čtení se posune dál
    v.turn(1)
    assert v.turning is not None
    v.grab()  # vykreslení rozpracované animace
    v.finish_turn()  # jako po doběhnutí animace (nezávisle na časovačích Qt)
    a2 = settled()
    assert a2 > a1
    # tažení myší: krátké se vrátí, dlouhé otočí
    for dx, moves in ((-40, False), (-500, True)):
        before = settled()
        start = QtCore.QPointF(v.width() * 0.8, 400)
        ev = lambda t, p: QtGui.QMouseEvent(t, p, p, Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)  # noqa: E731
        v.mousePressEvent(ev(QtCore.QEvent.MouseButtonPress, start))
        v.mouseMoveEvent(ev(QtCore.QEvent.MouseMove, start + QtCore.QPointF(dx / 2, 0)))
        v.mouseMoveEvent(ev(QtCore.QEvent.MouseMove, start + QtCore.QPointF(dx, 0)))
        v.grab()
        v.mouseReleaseEvent(ev(QtCore.QEvent.MouseButtonRelease, start + QtCore.QPointF(dx, 0)))
        v.finish_turn()
        after = settled()
        assert (after > before) if moves else (after == before), dx
    # kapitoly
    names = [n for n, _p in r.chapters]
    i = names.index(r.chapter_at(v.first_pos()))
    r.go_chapter(1)
    assert r.chapter_at(v.first_pos()) == names[i + 1]
    r.go_chapter(-1)
    assert r.chapter_at(v.first_pos()) == names[i]
    # hledání bez ohledu na diakritiku a velikost písmen
    hits = r.find_all("ZLUTOUCKY KUN")
    assert len(hits) == 3 * 14 * 3 and "【žluťoučký kůň】" in hits[0][2]
    r.goto_pos(hits[5][0], hits[5][1])
    assert v.page_of(hits[5][0]) in (v.page, v.page + 1)
    # označení barvou s poznámkou, záložka – uložené zvlášť od knihy
    pos = hits[0][0]
    r.mark(pos, "g", "důležité")
    r.add_bookmark()
    assert r.state.highlights[0]["color"] == "g" and r.state.bookmarks
    assert any(s.format.background().color().name() == "#c9f2c7" for s in r.selections())
    saved = json.loads(r.state.path.read_text(encoding="utf-8"))
    assert saved["highlights"][0]["note"] == "důležité"
    # vzhled: dvě strany vedle sebe, noc, větší písmo – místo čtení zůstane
    keep = v.anchor
    r.set_pref("spread", "2")
    assert v.two and v.page % 2 == 0
    r.set_pref("theme", "night")
    r.set_pref("size", 16.0)
    assert v.page <= v.page_of(keep) <= v.page + 1  # rozečtené místo je pořád na obrazovce
    assert cfg["reader"]["size"] == 16.0
    v.turn(1)
    v.grab()
    v.finish_turn()  # jako po doběhnutí animace (nezávisle na časovačích Qt)
    qapp.processEvents()
    assert v.page % 2 == 0
    # znovu otevřená kniha pokračuje na stejném místě a má označení
    pos_saved = r.state.pos
    r.state.save()
    r2 = Reader(project(), cfg)
    r2.resize(700, 900)
    assert r2.state.pos == pos_saved and r2.state.highlights[0]["color"] == "g"


def test_editor_switches_to_reading_mode(qapp, tmp_path):
    from qt_editor import BookEditor

    proj = project(2, 6)
    p = tmp_path / "k.kniha.json"
    p.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
    cfg = {}
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg=cfg)
    ed.show()
    qapp.processEvents()
    visible = lambda: [ed.ribbon.tabText(i) for i in range(ed.ribbon.count()) if ed.ribbon.isTabVisible(i)]  # noqa: E731
    assert "Čtení" not in visible()
    ed.b_mode_read.click()
    qapp.processEvents()
    assert ed.reading() and visible() == ["Soubor", "Čtení", "Vzhled"] and ed.ribbon.currentIndex() == ed.read_tab
    assert ed.reader.view.pages >= 2 and not ed.chapters_dock.isVisible()
    ed.open_find()  # Ctrl+F ve čtečce = hledání v celé knize
    assert ed.reader.panel.currentIndex() == 1
    ed.b_mode_edit.click()
    qapp.processEvents()
    assert not ed.reading() and "Čtení" not in visible() and "Domů" in visible()
    ed.dirty = False
    ed.close()


def test_vocab_and_translation_saved(qapp, monkeypatch):
    import qt_reader
    from qt_reader import Reader, add_vocab, load_vocab, vocab_text

    add_vocab({"word": "Pferd", "translation": "kůň", "sentence": "Das Pferd.", "book": "K", "to": "čeština", "at": 1})
    add_vocab({"word": "pferd", "translation": "kůň", "sentence": "", "book": "K", "to": "čeština", "at": 2})
    assert [v["at"] for v in load_vocab()] == [2]
    assert vocab_text(load_vocab()) == "pferd\tkůň\n"

    class Fake:
        def translate_segments(self, segs, markup, progress=None, context=""):
            return [f"<{s}>" for s in segs]

    r = Reader(project(1, 3), {})
    r.resize(600, 800)
    r.translator = Fake()
    shown = {}
    monkeypatch.setattr(QtWidgets.QToolTip, "showText", lambda *a, **k: shown.setdefault("tip", a[1]))
    pos = r.find_all("ďábelské")[0][0]
    r.word_at(pos + 2, QtCore.QPoint(10, 10))
    r.translator_thread.join(5)
    qapp.processEvents()
    QtCore.QCoreApplication.sendPostedEvents()
    qapp.processEvents()
    assert load_vocab()[0]["word"] == "ďábelské" and load_vocab()[0]["translation"] == "<ďábelské>"
    assert "kůň úpěl ďábelské ódy" in load_vocab()[0]["sentence"]
    dlg = qt_reader.VocabDialog()
    assert dlg.table.rowCount() == 2


Qt = QtCore.Qt


def test_pdf_with_password_and_protected(tmp_path):
    import ebook
    import ebook_more

    fx = Path(__file__).resolve().parents[2] / "prekladac-android" / "tests" / "fixtures"
    # chráněné jen proti tisku/kopírování → otevře se bez dotazu
    b = ebook.read_book(str(fx / "chranene-aes256.pdf"))
    assert len(b.chapters) == 3
    src = tmp_path / "heslo.pdf"
    src.write_bytes((fx / "heslo-aes256.pdf").read_bytes())
    assert ebook_more.pdf_needs_password(str(src))
    with pytest.raises(ebook_more.PdfPasswordRequired):
        ebook.read_book(str(src))
    assert not ebook_more.set_pdf_password(str(src), "nevim")
    assert ebook_more.set_pdf_password(str(src), "Žluťoučký kůň")
    assert len(ebook.read_book(str(src)).chapters) == 3
    rc4 = tmp_path / "rc4.pdf"
    rc4.write_bytes((fx / "heslo-rc4.pdf").read_bytes())
    assert ebook_more.set_pdf_password(str(rc4), "majitel")  # heslo vlastníka
    assert len(ebook.read_book(str(rc4)).chapters) == 3


def test_read_aloud_pause_resume_stop_and_voice(qapp, monkeypatch):
    import tts_win
    from qt_editor import BookEditor

    calls = []

    class FakeSpeaker:
        def speak(self, text, lang, rate, on_done=None, voice_name=None):
            calls.append(("speak", text[:12], lang, voice_name))
            self.on_done = on_done

        def pause(self):
            calls.append(("pause",))

        def resume(self):
            calls.append(("resume",))

        def stop(self):
            calls.append(("stop",))

    monkeypatch.setattr(tts_win, "available", lambda: True)
    monkeypatch.setattr(tts_win, "Speaker", FakeSpeaker)
    monkeypatch.setattr(tts_win, "list_voices", lambda: [{"name": "Microsoft Jakub", "lang": "cs", "gender": "muž"},
                                                          {"name": "Microsoft Zira", "lang": "en", "gender": "žena"}])
    proj = project(1, 4)
    ed = BookEditor(proj, Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.set_mode(True)
    r = ed.reader
    vc = [c for c in ed.findChildren(QtWidgets.QComboBox) if c.findData("Microsoft Jakub") >= 0][0]
    assert "Microsoft Jakub (muž, cs)" in [vc.itemText(i) for i in range(vc.count())]
    vc.setCurrentIndex(vc.findData("Microsoft Jakub"))
    assert r.prefs["tts_voice"] == "Microsoft Jakub"
    r.b_speak.click()  # číst
    assert r.speaking and calls[-1][0] == "speak" and calls[-1][2] == "cs" and calls[-1][3] == "Microsoft Jakub"
    assert r.b_speak.text() == "Pozastavit" and r.b_stop.isEnabled()
    r.b_speak.click()  # pozastavit
    assert calls[-1] == ("pause",) and r.b_speak.text() == "Pokračovat"
    r.b_speak.click()  # pokračovat
    assert calls[-1] == ("resume",) and r.b_speak.text() == "Pozastavit"
    first = r.speak_block
    r.speaker.on_done()  # odstavec dočten → další
    qapp.processEvents()
    QtCore.QCoreApplication.sendPostedEvents()
    qapp.processEvents()
    assert r.speak_block > first
    r.b_stop.click()
    assert not r.speaking and calls[-1] == ("stop",) and r.b_speak.text() == "Číst nahlas" and not r.b_stop.isEnabled()

    # klik do textu označí větu, od které se bude číst (zezelená); čtení pak začne přesně od ní
    from qt_reader import sentence_bounds

    b = r.doc.findBlockByNumber(r.speak_block if r.speak_block >= 0 else 2)
    b = next(x for x in (r.doc.findBlockByNumber(i) for i in range(r.doc.blockCount())) if x.text().count(". ") >= 2)
    second = b.position() + b.text().index(". ") + 2           # začátek 2. věty odstavce
    r.click_text(second + 5)
    assert r.read_start == second and sentence_bounds(r.doc, second + 5)[0] == second
    assert any(sel.cursor.selectionStart() == second for sel in r.selections())
    r.click_text(second + 3)                                    # klik na tutéž větu = zrušit označení
    assert r.read_start is None
    r.click_text(second + 5)
    r.b_speak.click()
    assert r.speaking and r.read_start is None and r.speak_from == second
    assert calls[-1][1] == b.text()[second - b.position():][:12]
    # během čtení klik jinam = přeskočit tam (předchozí věta se zastaví)
    n = len(calls)
    r.click_text(b.position() + 1)
    assert calls[n] == ("stop",) and calls[n + 1][0] == "speak" and r.speak_from == b.position()
    r.stop_speaking()

    # bez zvoleného hlasu a s hlasem Windows pro jazyk knihy: čte hned (žádná nabídka stažení)
    monkeypatch.setattr(tts_win, "has_voice", lambda lang: True)
    r.set_pref("tts_voice", "")
    r.start_speaking()
    assert r.speaking and calls[-1][0] == "speak" and calls[-1][3] is None
    r.stop_speaking()
    # bez českého hlasu: nabídne stažení; „Číst hlasem Windows“ čte dál bez stahování
    monkeypatch.setattr(tts_win, "has_voice", lambda lang: False)
    asked = []
    monkeypatch.setattr(r, "offer_voice_download", lambda lang, ask=True: asked.append(lang) or False)
    r.start_speaking()
    assert asked == ["cs"] and r.speaking
    r.stop_speaking()

    # myší: klik doprostřed textu označí větu, klik k pravému okraji otočí stránku
    from PySide6.QtTest import QTest

    ed.show()
    settle(qapp, ed)
    v = r.view
    slot = v.slots()[0]
    mid = QtCore.QPoint(int(v.width() / 2) if not v.two else int(slot.center().x()), int(slot.top() + 30))
    assert v._edge(QtCore.QPointF(mid)) == 0 and v.hit(QtCore.QPointF(mid)) is not None
    QTest.mouseClick(v, QtCore.Qt.LeftButton, pos=mid)
    assert r.read_start is not None
    page = v.page
    QTest.mouseClick(v, QtCore.Qt.LeftButton, pos=QtCore.QPoint(v.width() - 3, int(v.height() / 2)))
    v.finish_turn()
    assert v.page > page
    ed.dirty = False
    ed.close()


def test_reader_cover_and_images_fit_page(qapp):
    """Obálka celá na první stránce a žádný obrázek větší než stránka (jinak by se ořízl)."""
    import io as _io

    import book_images
    from PIL import Image
    from qt_reader import Reader

    def pic(w, h):
        b = _io.BytesIO()
        Image.new("RGB", (w, h), (120, 30, 60)).save(b, "PNG")
        return b.getvalue()

    proj = project(1, 6)
    proj["images"] = {}
    proj["cover"] = book_images.add_image(proj, pic(1024, 1536), "png")
    wide = book_images.add_image(proj, pic(1600, 1000), "png")
    small = book_images.add_image(proj, pic(800, 600), "png")
    text = proj["chapters"][0]["text"].replace("\n\n", "</p><p>")
    proj["chapters"][0] = {"html": f'<p>{text}</p><p><img src="{wide}" width="800"/></p>'
                                   f'<p><img src="{small}" width="280"/></p><p>{text}</p>', "summary": ""}
    r = Reader(proj, {})
    for w in (700, 1500):  # jedna stránka i dvě vedle sebe
        r.resize(w, 600)
        r.show()
        settle(qapp, r)
        r.view.relayout()
        v, doc = r.view, r.doc
        m = doc.documentMargin()
        sizes = {}
        b = doc.begin()
        while b.isValid():
            for it in b:
                f = it.fragment()
                if f.isValid() and f.charFormat().isImageFormat():
                    im = f.charFormat().toImageFormat()
                    sizes[im.name()] = (im.width(), im.height(), v.page_of(f.position()))
                    assert b.blockFormat().alignment() & QtCore.Qt.AlignHCenter
            b = b.next()
        for name, (iw, ih, _p) in sizes.items():
            assert iw <= v.pw - 2 * m + 0.5 and ih <= v.ph - 2 * m, (name, iw, ih, v.pw, v.ph)
        cw, ch, cpage = sizes[proj["cover"]]
        assert cpage == 0 and abs(cw / ch - 1024 / 1536) < 0.01
        assert ch >= (v.ph - 2 * m) * 0.85 or cw >= (v.pw - 2 * m) * 0.95  # obálka co největší
        assert sizes[small][0] < sizes[wide][0]


def test_reader_fullscreen_and_settings(qapp, tmp_path, monkeypatch):
    """Čtečka na celé obrazovce (F11 / tlačítko, Esc zpět) a volby čtečky v Nastavení."""
    import qt_main

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    win = qt_main.MainWindow()
    win.show()
    proj = project(1, 8)
    p = tmp_path / "k.kniha.json"
    p.write_text(json.dumps(proj, ensure_ascii=False), encoding="utf-8")
    win.reader_page.open_path(str(p))
    ed = win.editor
    assert ed.reading()
    r = ed.reader
    full = next(b for b in ed.findChildren(QtWidgets.QToolButton) if b.text().replace("\n", " ") == "Celá obrazovka")
    full.click()
    qapp.processEvents()
    assert ed.is_fullscreen() and win.isFullScreen() and r.fullscreen
    assert not ed.ribbon.isVisible() and not win.side.isVisible() and not r.panel.isVisible()
    assert r.b_exit_full.isVisible()
    r.b_exit_full.click()                                   # tlačítko „Ukončit celou obrazovku“
    qapp.processEvents()
    assert not ed.is_fullscreen() and not win.isFullScreen() and ed.ribbon.isVisible() and win.side.isVisible()
    ed.set_fullscreen(True)
    ed.set_mode(False)                                      # přepnutí na úpravy celou obrazovku ukončí
    assert not ed.is_fullscreen() and not win.isFullScreen()
    ed.set_fullscreen(True)                                 # mimo čtení se nezapne
    assert not ed.is_fullscreen()
    # Nastavení: stránky a čtení na celé obrazovce
    st = win.settings
    st.r_spread.setCurrentIndex(st.r_spread.findData("1"))
    st.r_full.setChecked(True)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    st.save()
    assert win.cfg["reader"]["spread"] == "1" and win.cfg["reader_fullscreen"] is True
    ed.set_mode(True)
    qapp.processEvents()
    QtCore.QCoreApplication.sendPostedEvents()
    qapp.processEvents()
    assert ed.is_fullscreen() and not r.view.two
    ed.set_fullscreen(False)
    ed.dirty = False
    ed.close()
    win.close()


def test_reader_voice_error_stops_and_cloud_help(qapp, monkeypatch):
    from qt_editor import BookEditor
    import tts_win

    monkeypatch.setattr(tts_win, "list_voices", lambda: [])
    monkeypatch.setattr(tts_win, "cloud_voices", lambda lang=None: [])
    ed = BookEditor(project(1, 3), Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.set_mode(True)
    r = ed.reader
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))

    class Broken:
        error = "Hlas není k dispozici: bez internetu"

        def stop(self):
            pass

    r.speaker, r.speaking = Broken(), True
    r.speak_next(1)
    assert not r.speaking and shown == ["Hlas není k dispozici: bez internetu"]
    vc = [c for c in ed.findChildren(QtWidgets.QComboBox) if c.findData("cloud_help") >= 0][0]
    vc.setCurrentIndex(vc.findData("cloud_help"))  # nápověda, jak nastavit přirozené hlasy; výběr se vrátí
    assert "Vlasta" in shown[-1] and vc.currentData() != "cloud_help"
    ed.dirty = False
    ed.close()


def test_reader_look_tab(qapp):
    from qt_editor import BookEditor

    cfg = {}
    ed = BookEditor(project(1, 4), Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg=cfg)
    ed.set_mode(True)
    r = ed.reader
    assert ed.ribbon.tabText(ed.look_tab) == "Vzhled" and ed.ribbon.isTabVisible(ed.look_tab)
    b = r.look_buttons
    b["theme"]["night"].click()
    assert r.prefs["theme"] == "night" and cfg["reader"]["theme"] == "night" and b["theme"]["night"].isChecked()
    assert not b["theme"]["day"].isChecked()
    b["spread"]["2"].click()
    assert r.prefs["spread"] == "2" and r.view.two
    b["spread"]["1"].click()
    assert not r.view.two
    b["font"]["sans"].click()
    assert r.prefs["font"] == "sans"
    size = float(r.prefs["size"])
    bigger = next(x for x in ed.findChildren(QtWidgets.QToolButton) if x.text() == "Větší")
    bigger.click()
    assert float(r.prefs["size"]) == size + 1
    ed.set_mode(False)
    assert not ed.ribbon.isTabVisible(ed.look_tab) and not ed.ribbon.isTabVisible(ed.read_tab)
    ed.dirty = False
    ed.close()


def test_reader_panel_hide_like_editor(qapp):
    from PySide6.QtTest import QTest
    from qt_editor import BookEditor

    cfg = {}
    ed = BookEditor(project(1, 4), Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg=cfg)
    ed.show()
    ed.set_mode(True)
    qapp.processEvents()
    r = ed.reader
    assert r.panel.isVisible() and r.b_panel.isChecked() and r.panel_buttons[0].isChecked()
    r.panel.cornerWidget(QtCore.Qt.TopRightCorner).click()      # ✕ v rohu panelu
    assert not r.panel.isVisible() and not r.b_panel.isChecked() and cfg["reader_panel"] is False
    assert not r.panel_buttons[0].isChecked()
    r.b_panel.click()                                             # tlačítko na spodní liště
    assert r.panel.isVisible() and cfg["reader_panel"] is True
    QTest.keyClick(r.view, QtCore.Qt.Key_F9)                      # F9 ve čtečce = panel čtečky
    assert not r.panel.isVisible() and ed.chapters_dock.isHidden()
    r.panel_buttons[0].click()                                    # karta Vzhled → Postranní panel
    assert r.panel.isVisible()
    ed.set_mode(False)
    QTest.keyClick(ed.text, QtCore.Qt.Key_F9)                     # v úpravách F9 = panel kapitol
    assert not ed.chapters_dock.isVisible()
    ed.dirty = False
    ed.close()


def test_reader_cloud_sync_continue_from_phone(qapp, monkeypatch):
    """Google Disk: čtečka otevře knihu tam, kde se četlo v telefonu, převezme označené a nahraje knihu jako EPUB."""
    from PySide6.QtTest import QTest

    import cloud_sync as cs
    import qt_cloud
    from qt_reader import Reader
    from test_cloud_sync import FakeGoogle

    g = FakeGoogle()
    g.pending = 0
    phone = cs.GoogleDrive("cid", "secret", "RT", opener=g)
    key = cs.book_key("Kůň a louka", "Autor")
    far = cs.now_ms() - 60_000  # telefon četl před minutou, v počítači se kniha otevírá poprvé
    phone.sync({"books": {key: {"title": "Kůň a louka", "author": "Autor",
                                "pos": {"chapter": 2, "fraction": 0.5, "at": far, "device": "Android"},
                                "bookmarks": [{"chapter": 1, "fraction": 0.0, "label": "Z telefonu", "at": far}],
                                "highlights": [{"chapter": 1, "text": "Odstavec 2.3. " + LOREM, "color": "g",
                                                "note": "z mobilu", "at": far}], "gone": {}, "file": None}}})
    monkeypatch.setattr(qt_cloud, "storage_from_cfg", lambda cfg: cs.GoogleDrive("cid", "secret", "RT", opener=g))
    r = Reader(project(), {"engines": {"gdrive": {"client_id": "cid", "refresh_token": "RT"}}})
    r.resize(700, 900)
    r.show()
    settle(qapp, r)
    for _ in range(1500):  # stažení stavu a nahrání knihy běží ve vlákně (EPUB se zapíše asi za 1 s)
        qapp.processEvents()
        QTest.qWait(10)
        if r.cloud and not r.cloud._busy:
            break
    assert r.cloud and not r.cloud._busy
    assert r.chapter_index(r.view.anchor) == 2, "pokračuje se ve 3. kapitole jako v telefonu"
    for _ in range(30):  # ve Windows se stránky po otevření ještě přepočítají – zpráva musí zůstat vidět
        qapp.processEvents()
        QTest.qWait(10)
    r.page_changed()
    assert "Pokračujete" in r.info.text()
    assert [b["label"] for b in r.state.bookmarks] == ["Z telefonu"]
    h = r.state.highlights[0]
    assert h["color"] == "g" and h["note"] == "z mobilu" and h["text"].startswith("Odstavec 2.3.")
    # kniha se nahrála na Disk jako EPUB a je v sync.json
    state, _ = phone.get_state()
    f = state["books"][key]["file"]
    assert f and f["name"].endswith(".epub") and g.files[f["id"]]["data"][:2] == b"PK"
    # smazání označení v počítači zmizí i v telefonu
    r.remove_mark("h", h)
    r.cloud.push()
    for _ in range(1500):
        qapp.processEvents()
        QTest.qWait(10)
        if not r.cloud._busy:
            break
    assert phone.get_state()[0]["books"][key]["highlights"] == []


def test_editor_search_loose_counter_undo_and_reader_place(qapp):
    """Hledání bez diakritiky + počítadlo, Vrátit poslední úpravu napříč kapitolami, čtečka → Úpravy na stejném místě."""
    from qt_editor import BookEditor

    proj = project(3, 4)
    proj["chapters"][1]["text"] += "\n\nTady je v domě Žlutý kůň."
    ed = BookEditor(proj, Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.show()
    st = ed.search_tab
    ed.open_find()
    st.find.setText("zlutoucky kun")
    assert st.loose.isChecked() and st.find_next()
    assert ed.text.textCursor().selectedText() == "žluťoučký kůň"
    assert st.info.text() == "1 / 36"                       # 3 kapitoly × 4 odstavce × 3
    assert len(ed.text.extraSelections()) == 12             # žlutě všechny výskyty v kapitole
    st.find.setText("v domě zluty")                         # mezera najde i pevnou mezeru
    st.find_next()
    assert ed.cur == 1 and ed.text.textCursor().selectedText() == "v domě Žlutý"
    st.loose.setChecked(False)
    assert st.info.text() == "Nenalezeno."
    st.loose.setChecked(True)

    # Nahradit vše v celé knize → jedním tlačítkem zpět
    before = [c["text"] for c in proj["chapters"]]
    st.find.setText("kůň")
    st.repl.setText("osel")
    st.replace_all()
    assert all("kůň" not in c["text"] for c in proj["chapters"]) and "Nahrazeno 37×" in st.info.text()
    ed.undo_last()
    while ed.text.document().isUndoAvailable():
        ed.undo_last()
    ed.store_current()
    assert [c["text"] for c in proj["chapters"]] == before

    # úprava kapitoly 1, přepnutí na kapitolu 3 → Vrátit vrátí i úpravu v kapitole 1
    ed.select_chapter(0)
    ed.text.textCursor().insertText("NOVÝ ZAČÁTEK ")
    ed.select_chapter(2)
    assert "kapitole 1." in ed.b_undo_last.toolTip()
    ed.undo_last()
    assert ed.cur == 0 and "NOVÝ ZAČÁTEK" not in ed.text.toPlainText()
    ed.undo_last()  # není co vrátit – nic nespadne
    assert ed.cur == 0

    # čtečka: označený odstavec v kapitole 2 → Úpravy otevřou kapitolu 2 s označeným textem
    ed.set_mode(True)
    settle(qapp, ed)
    r = ed.reader
    pos = r.doc.find("Odstavec 2.3.").position()
    r.goto_pos(pos)
    r.mark(pos, "y")
    ed.set_mode(False)
    qapp.processEvents()
    assert ed.cur == 1 and ed.text.textCursor().selectedText().startswith("Odstavec 2.3.")
    # bez označení: první věta zobrazené stránky, kurzor bez výběru
    ed.set_mode(True)
    settle(qapp, ed)
    r.touch = None
    r.goto_pos(r.doc.find("Odstavec 3.2.").position())
    first = r.view.first_pos()
    want_ch, want_fr = r.pos_to_sync(first)
    ed.set_mode(False)
    qapp.processEvents()
    c = ed.text.textCursor()
    assert ed.cur == want_ch and not c.hasSelection()
    frac = c.position() / max(1, ed.text.document().characterCount())
    assert abs(frac - want_fr) < 0.15                        # stejné místo, ne první výskyt opakované věty
    ed.dirty = False
    ed.close()


def test_editor_arrange_merge_split_chapters(qapp, monkeypatch):
    """Kapitoly ze stránek: uspořádat do N kapitol, sloučit s další, rozdělit u kurzoru – a vrátit ↩️."""
    from qt_editor import BookEditor

    proj = project(9, 1)
    ed = BookEditor(proj, Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.show()
    before = [c["text"].strip() for c in proj["chapters"]]
    # sloučit s následující
    ed.select_chapter(2)
    ed.merge_with_next()
    assert len(proj["chapters"]) == 8 and ed.cur == 2
    assert "Odstavec 3.1." in proj["chapters"][2]["text"] and "Odstavec 4.1." in proj["chapters"][2]["text"]
    assert "Odstavec 4.1." in ed.text.toPlainText()
    ed.undo_last()
    assert [c["text"].strip() for c in proj["chapters"]] == before
    # uspořádat: 3 kapitoly po třech stránkách, přečíslovat
    def accept(dlg):
        spins = dlg.findChildren(QtWidgets.QSpinBox)
        spins[0].setValue(3)
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda self: accept(self))
    ed.arrange_chapters()
    assert len(proj["chapters"]) == 3
    assert [c["title"] for c in proj["outline"]["chapters"]] == ["Kapitola 1", "Kapitola 2", "Kapitola 3"]
    assert all(f"Odstavec {k}.1." in proj["chapters"][(k - 1) // 3]["text"] for k in range(1, 10))
    ed.undo_last()
    assert len(proj["chapters"]) == 9
    # rozdělit u kurzoru
    ed.select_chapter(0)
    c = ed.text.textCursor()
    c.setPosition(ed.text.toPlainText().index("Příliš", 30))
    ed.text.setTextCursor(c)
    ed.split_at_cursor()
    assert len(proj["chapters"]) == 10 and ed.cur == 1
    assert proj["outline"]["chapters"][1]["title"].endswith("pokračování")
    assert proj["chapters"][1]["text"].startswith("Příliš") and "Odstavec 1.1." in proj["chapters"][0]["text"]
    ed.undo_last()
    while ed.text.document().isUndoAvailable():
        ed.undo_last()
    ed.store_current()
    assert [c["text"].strip() for c in proj["chapters"]] == before
    ed.dirty = False
    ed.close()


def test_my_dictionary_dialog_edit_add(qapp, monkeypatch):
    import qt_reader as qr

    qr.save_vocab([{"word": "smial", "translation": "smial", "sentence": "", "book": "B", "to": "čeština", "at": 1}])
    d = qr.VocabDialog(None, "čeština")
    assert d.table.rowCount() == 1 and d.table.item(0, 2).checkState() == QtCore.Qt.Unchecked
    d.table.item(0, 1).setText("nora")                     # vlastní překlad → používat při překladu
    v = qr.load_vocab()[0]
    assert v["translation"] == "nora" and v["use"] and v["own"]
    assert qr.own_translation("Smial", "čeština") == "nora" and qr.own_translation("smial", "němčina") is None
    d.table.item(0, 2).setCheckState(QtCore.Qt.Unchecked)
    assert not qr.load_vocab()[0]["use"]
    answers = iter([("hobit", True), ("půlčík", True)])
    monkeypatch.setattr(QtWidgets.QInputDialog, "getText", lambda *a, **k: next(answers))
    d.add()
    assert d.table.rowCount() == 2 and qr.load_vocab()[0]["word"] == "hobit" and qr.load_vocab()[0]["use"]
    d.close()


def test_editor_a4_page_marks_match_print(qapp, tmp_path):
    """Stránky A4 v editoru: hranice stran jako při tisku (počet stran kapitoly ≈ tisk do PDF)."""
    from pypdf import PdfReader
    from qt_editor import BookEditor

    proj = project(1, 40)
    opts = {}
    ed = BookEditor(proj, Path("x.kniha.json"), None, text_assist=opts, save_options=lambda: None, app_cfg={})
    ed.show()
    assert not ed.b_a4.isChecked() and ed.text.page_marks == []
    ed.set_a4(True)
    assert opts["a4_pages"] is True and ed.a4_pages >= 3 and len(ed.text.page_marks) == ed.a4_pages - 1
    assert "stran A4" in ed.stats.text()
    ed.text.grab()  # vykreslení s čárami nespadne
    pdf = tmp_path / "k.pdf"
    ed.print_to_pdf(pdf, whole=False)
    printed = len(PdfReader(str(pdf)).pages)
    assert abs(printed - ed.a4_pages) <= 1, (printed, ed.a4_pages)
    # ruční zalomení stránky přidá stranu
    before = ed.a4_pages
    c = ed.text.textCursor()
    c.movePosition(QtGui.QTextCursor.Start)
    c.movePosition(QtGui.QTextCursor.NextBlock)
    ed.text.setTextCursor(c)
    ed._page_break()
    ed.update_a4()
    assert ed.a4_pages == before + 1
    ed.set_a4(False)
    assert ed.text.page_marks == [] and "stran A4" not in ed.stats.text()
    ed.dirty = False
    ed.close()


def test_editor_delete_chapter_or_only_title(qapp, monkeypatch):
    """Smazat kapitolu: „jen název“ ponechá text (připojí k předchozí), „celou“ smaže i text."""
    from qt_editor import BookEditor

    proj = project(3, 1)
    ed = BookEditor(proj, Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.show()

    def click(label_start):
        def run(box):
            box.done(0)
            btn = next(b for b in box.buttons() if b.text().startswith(label_start))
            monkeypatch.setattr(box, "clickedButton", lambda: btn)
            return 0
        monkeypatch.setattr(QtWidgets.QMessageBox, "exec", run)

    ed.select_chapter(1)
    click("✂")
    ed.delete_chapter()                                   # jen název → text 2. kapitoly u 1. kapitoly
    assert len(proj["chapters"]) == 2 and ed.cur == 0
    assert "Odstavec 1.1." in proj["chapters"][0]["text"] and "Odstavec 2.1." in proj["chapters"][0]["text"]
    assert [c["title"] for c in proj["outline"]["chapters"]] == ["Cesta číslo 1", "Cesta číslo 3"]
    ed.undo_last()
    assert len(proj["chapters"]) == 3
    ed.select_chapter(0)
    ed.remove_chapter_title()                             # první kapitola → k následující, s jejím názvem
    assert [c["title"] for c in proj["outline"]["chapters"]] == ["Cesta číslo 2", "Cesta číslo 3"]
    assert proj["chapters"][0]["text"].index("Odstavec 1.1.") < proj["chapters"][0]["text"].index("Odstavec 2.1.")
    ed.undo_last()
    ed.select_chapter(2)
    click("🗑")
    ed.delete_chapter()                                   # celou kapitolu i s textem
    assert len(proj["chapters"]) == 2 and all("Odstavec 3.1." not in c["text"] for c in proj["chapters"])
    click("Zrušit")
    ed.delete_chapter()
    assert len(proj["chapters"]) == 2
    ed.dirty = False
    ed.close()


def test_new_chapter_from_selection_cursor_pages(qapp):
    """➕ Nová kapitola: z označeného názvu, z označeného obsahu (i v půlce stránky), přejmenovat, ze stran od–do."""
    from qt_editor import BookEditor

    proj = project(1, 30)
    proj["chapters"][0]["text"] = proj["chapters"][0]["text"].replace("Odstavec 1.10.", "DRUHÁ ČÁST\n\nOdstavec 1.10.")
    ed = BookEditor(proj, Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.show()

    def select(text):
        doc = ed.text.document()
        c = doc.find(text)
        assert not c.isNull()
        ed.text.setTextCursor(c)

    # označený nadpis „DRUHÁ ČÁST“ → nová kapitola s tímto názvem, začíná odstavcem 1.10
    select("DRUHÁ ČÁST")
    ed.chapter_action("sel_title")
    assert [c["title"] for c in proj["outline"]["chapters"]] == ["Cesta číslo 1", "DRUHÁ ČÁST"]
    assert proj["chapters"][1]["text"].lstrip().startswith("Odstavec 1.10.") and ed.cur == 1
    assert "DRUHÁ ČÁST" not in proj["chapters"][0]["text"] + proj["chapters"][1]["text"]
    ed.undo_last()
    assert len(proj["chapters"]) == 1
    # označený úsek v půlce textu = obsah nové kapitoly, zbytek pokračuje
    select("Odstavec 1.5.")
    c = ed.text.textCursor()
    c.setPosition(c.selectionStart())
    c.setPosition(ed.text.document().find("Odstavec 1.7.").selectionStart(), QtGui.QTextCursor.KeepAnchor)
    ed.text.setTextCursor(c)
    ed.chapter_action("sel_body", "Vložená")
    assert [c["title"] for c in proj["outline"]["chapters"]] == ["Cesta číslo 1", "Vložená",
                                                                  "Cesta číslo 1 – pokračování"]
    assert proj["chapters"][1]["text"].startswith("Odstavec 1.5.") and "Odstavec 1.7." in proj["chapters"][2]["text"]
    ed.undo_last()
    # přejmenovat označeným textem
    select("DRUHÁ ČÁST")
    ed.chapter_action("sel_rename")
    assert proj["outline"]["chapters"][0]["title"] == "DRUHÁ ČÁST"
    ed.undo_last()
    # kapitola ze stran 2–3 (A4)
    ed.select_chapter(0)
    starts = ed.page_starts()
    assert len(starts) >= 2
    ed.chapter_action("pages", "Strana dvě", (2, 2))
    assert [c["title"] for c in proj["outline"]["chapters"]][1] == "Strana dvě" and len(proj["chapters"]) == 3
    ed.undo_last()
    # nová prázdná kapitola
    ed.chapter_action("new", "Epilog")
    assert proj["outline"]["chapters"][-1]["title"] == "Epilog" and proj["chapters"][-1]["text"] == ""
    ed.dirty = False
    ed.close()


def test_new_chapter_dialog_options(qapp, monkeypatch):
    from qt_editor import BookEditor

    proj = project(1, 6)
    ed = BookEditor(proj, Path("x.kniha.json"), None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.show()
    seen = []

    def run(dlg):
        seen.append(sorted(ed._new_chapter_opts))
        ed._new_chapter_opts["rename"].setChecked(True) if "rename" in ed._new_chapter_opts else \
            ed._new_chapter_opts["sel_delete"].setChecked(True)
        ed._new_chapter_name.setText("Úvod do louky")
        return QtWidgets.QDialog.Accepted

    monkeypatch.setattr(QtWidgets.QDialog, "exec", run)
    ed.new_chapter_dialog()                                # bez označení
    assert seen[0] == ["cursor", "new", "pages", "rename"]
    assert proj["outline"]["chapters"][0]["title"] == "Úvod do louky"
    c = ed.text.document().find("Odstavec 1.2.")
    ed.text.setTextCursor(c)
    ed.new_chapter_dialog()                                # s označením → smazat označený text
    assert seen[1] == ["sel_body", "sel_delete", "sel_rename", "sel_title"]
    assert "Odstavec 1.2." not in ed.text.toPlainText()
    ed.dirty = False
    ed.close()
