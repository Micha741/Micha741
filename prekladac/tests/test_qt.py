"""Testy nového okna (Qt) a převodu formátování do Wordu – běží bez obrazovky (offscreen)."""

import json
import os
import sys
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

import book_writer as bw  # noqa: E402
import html_docx  # noqa: E402
from test_book_writer import OUTLINE  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.fixture(autouse=True)
def appdata(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    yield
    # okna z testu se zruší (bez closeEvent), aby jejich časovače a úlohy na pozadí neuložily staré
    # nastavení do složky dalšího testu – ve skutečném programu je okno jen jedno
    app = QtWidgets.QApplication.instance()
    if app is not None:
        from PySide6 import QtCore
        for w in app.topLevelWidgets():
            if isinstance(w, (QtWidgets.QMainWindow, QtWidgets.QDialog)):
                w.blockSignals(True)
                w.hide()
                w.deleteLater()
        QtCore.QCoreApplication.sendPostedEvents(None, QtCore.QEvent.DeferredDelete)
        app.processEvents()


def test_html_to_docx_keeps_formatting(qapp):
    import docx

    e = QtWidgets.QTextEdit()
    e.setHtml('<p>A <b>tučně</b> <i>kurzíva</i> <u>pod</u> <span style="color:#c00000">červená</span> '
              'x<sup>2</sup></p><p align="center">Na střed</p><h2>Nadpis</h2><ul><li>bod</li></ul>'
              '<ol><li>jedna</li></ol><p>[[STRANA]]</p><p align="justify">Blok</p>')
    d = docx.Document()
    html_docx.add_html(d, e.document().toHtml())
    paras = {p.text: p for p in d.paragraphs}
    runs = {r.text: r for p in d.paragraphs for r in p.runs}
    assert runs["tučně"].bold and runs["kurzíva"].italic and runs["pod"].underline
    assert str(runs["červená"].font.color.rgb) == "C00000" and runs["2"].font.superscript
    assert paras["Na střed"].alignment == 1 and paras["Blok"].alignment == 3
    assert paras["Nadpis"].style.name == "Heading 2"
    assert paras["bod"].style.name == "List Bullet" and paras["jedna"].style.name == "List Number"
    assert any(br.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}type") == "page"
               for br in d.element.body.iter("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}br"))


def test_plain_to_html_roundtrip(qapp):
    from qt_editor import document_to_plain

    doc = QtGui.QTextDocument()
    doc.setHtml(html_docx.plain_to_html("První odstavec.\n\nDruhý\nřádek & <x>."))
    assert document_to_plain(doc) == "První odstavec.\n\nDruhý\nřádek & <x>."


def test_editor_edit_save_export(qapp, tmp_path):
    import docx
    from qt_editor import BookEditor

    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bouře zuřila nad mořem.", "summary": ""},
                         {"text": "Druhá kapitola.", "summary": ""}]}
    path = tmp_path / "k.kniha.json"
    bw.save_project(path, proj)
    ed = BookEditor(proj, path, None)
    # označit slovo „Bouře“ a nastavit tučné + na střed
    c = ed.text.textCursor()
    c.movePosition(QtGui.QTextCursor.Start)
    c.movePosition(QtGui.QTextCursor.EndOfWord, QtGui.QTextCursor.KeepAnchor)
    ed.text.setTextCursor(c)
    ed._merge(bold=True)
    ed._align(QtGui.Qt.AlignHCenter)
    ed._page_break()
    assert ed.dirty
    ed.title_edit.setText("Nový název")
    ed.select_chapter(1)
    ed.ch_title.setText("Mapa 2")
    ed._title_edited("Mapa 2")
    ed.save()
    saved = bw.load_project(path)
    assert saved["outline"]["title"] == "Nový název" and saved["outline"]["chapters"][1]["title"] == "Mapa 2"
    assert "html" in saved["chapters"][0] and saved["chapters"][0]["text"].startswith("Bouře zuřila")
    out = bw.export(saved, tmp_path / "out", ["docx"], log=lambda *_: None)[0]
    d = docx.Document(out)
    bold = [r.text for p in d.paragraphs for r in p.runs if r.bold]
    assert "Bouře" in bold
    centered = [p.text for p in d.paragraphs if p.alignment == 1]
    assert any("Bouře" in t for t in centered)
    heads = [p.text for p in d.paragraphs if p.style.name == "Heading 1"]
    assert "2. Mapa 2" in heads
    ed.dirty = False
    ed.close()


def test_main_window_builds(qapp):
    import qt_main

    w = qt_main.MainWindow()
    for i in range(w.nav.count()):
        w.nav.setCurrentRow(i)
    assert w.stack.currentIndex() == 5
    w.book.desc.setPlainText("krátce")
    w.close()


def _editor_with(tmp_path, autosave):
    from qt_editor import BookEditor

    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Začátek.", "summary": ""}]}
    path = tmp_path / "a.kniha.json"
    bw.save_project(path, proj)
    ed = BookEditor(proj, path, None, autosave=autosave, text_assist={"capitalize": False})
    ed.show()  # psaní z klávesnice jde jen do zobrazeného okna
    ed.text.setFocus()
    ed.text.moveCursor(QtGui.QTextCursor.End)
    return ed, path


def _type(qapp, ed, text):
    from PySide6 import QtCore, QtTest

    QtTest.QTest.keyClicks(ed.text, text)
    for _ in range(5):
        qapp.processEvents()
        QtCore.QThread.msleep(20)


@pytest.mark.parametrize("mode,typed,saved", [
    ("sentence", " Ahoj svete.", True),
    ("sentence", " Ahoj svete", False),   # věta ještě neskončila
    ("word", " Ahoj ", True),
    ("chars", " abcdefghij", True),       # 11 znaků ≥ limit 10
    ("off", " Ahoj svete.", False),
])
def test_autosave_modes(qapp, tmp_path, mode, typed, saved):
    ed, path = _editor_with(tmp_path, {"mode": mode, "chars": 10})
    _type(qapp, ed, typed)
    on_disk = bw.load_project(path)["chapters"][0]["text"]
    assert (typed.strip() in on_disk) is saved
    if saved:
        assert (tmp_path / "a.kniha.json.bak").exists()  # předchozí verze zůstala jako záloha
        assert not ed.dirty
    ed.dirty = False
    ed.close()


def test_autosave_is_throttled(qapp, tmp_path):
    ed, path = _editor_with(tmp_path, {"mode": "word"})
    _type(qapp, ed, " jedna ")
    first = path.stat().st_mtime_ns
    _type(qapp, ed, "dva ")  # do 2 s se znovu neukládá, jen se naplánuje
    assert path.stat().st_mtime_ns == first and ed._pending_timer.isActive()
    ed.dirty = False
    ed._pending_timer.stop()
    ed.close()


def test_update_dialog_and_setting(qapp, monkeypatch):
    import qt_main
    from PySide6 import QtWidgets
    opened = []
    monkeypatch.setattr(qt_main.webbrowser, "open", opened.append)
    win = qt_main.MainWindow()
    assert win.settings.check_updates.isChecked()

    def fake_exec(box):
        box.button = [b for b in box.buttons() if "Stáhnout" in b.text()][0]
        return 0
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", fake_exec)
    monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda box: box.button)
    win.offer_update({"version": "1.0.99", "setup_url": "https://example/setup.exe"})
    assert opened == ["https://example/setup.exe"]

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec",
                        lambda box: setattr(box, "button", [b for b in box.buttons()
                                                            if "přeskočit" in b.text()][0]))
    win.offer_update({"version": "1.0.99", "setup_url": "x"})
    assert win.cfg["skip_version"] == "1.0.99"
    win.settings.check_updates.setChecked(False)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    win.settings.save()
    assert win.cfg["check_updates"] is False
    win.close()


def test_update_notice_bar_and_lazy_components(qapp, monkeypatch, tmp_path):
    """Kontrola nové verze po spuštění: jen upozornění nahoře v okně (nic nevyskakuje). Calibre a Tesseract
    se zjistí až na kartě Nastavení → Součásti, ne při každém spuštění."""
    import qt_main
    import updater
    from PySide6 import QtWidgets

    win = qt_main.MainWindow()
    assert win.UPDATE_DELAY_MS >= 5000
    called = []
    monkeypatch.setattr(win.settings, "refresh_components", lambda: called.append(1))
    win.show()
    for _ in range(40):
        qapp.processEvents()
        QtCore.QThread.msleep(10)
    assert called == []                                       # při spuštění se Calibre nespouští
    win.nav.setCurrentRow(win.SETTINGS_ROW)
    win.settings.tabs.setCurrentWidget(win.settings.components_page)
    win.settings.tabs.setCurrentIndex(0)
    win.settings.tabs.setCurrentWidget(win.settings.components_page)
    assert called == [1]                                      # jen jednou, po otevření karty
    assert not win.settings.comp_log.isVisible()               # prázdný záznam se neukazuje
    win.settings.comp_log.log("Stahuji…")
    qapp.processEvents()
    assert win.settings.comp_log.isVisible()
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda box: (_ for _ in ()).throw(AssertionError("dialog")))
    win.offer_update({"version": "1.0.99", "setup_url": "x"}, auto=True)
    assert win.notice.isVisible() and "1.0.99" in win.notice.text.text()
    next(b for b in win.notice.buttons if "přeskočit" in b.text()).click()
    assert win.cfg["skip_version"] == "1.0.99" and not win.notice.isVisible()
    setup = tmp_path / "Prekladac-Setup.exe"
    win._update_ready({"version": "1.0.99"}, setup, None)     # stažená verze: instalace po zavření
    assert win.notice.isVisible() and "stažená" in win.notice.text.text()
    assert win._install_on_close == (setup, False)
    next(b for b in win.notice.buttons if "neinstalovat" in b.text()).click()
    assert win._install_on_close is None
    monkeypatch.setattr(updater, "start_install", lambda *a: None)
    win.close()


def test_startup_time_record(monkeypatch, tmp_path):
    import startup_time

    monkeypatch.setenv("APPDATA", str(tmp_path))
    assert startup_time.last() == ""
    for i in range(12):
        startup_time.record(3.0 + i, 1.25)
    assert "celkem 15.2 s (načtení programu 14.0 s, okno 1.2 s)" in startup_time.last() or \
        "načtení programu 14.0 s" in startup_time.last()
    lines = (tmp_path / "Prekladac" / "spusteni.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == startup_time.KEEP
    assert startup_time.summary(None, 2.0) == "okno 2.0 s"
    c = startup_time.Clock()
    assert "okno" in c.done()


@pytest.fixture
def tiny_speller(tmp_path, monkeypatch):
    import spell
    from test_spell import make_dict
    base = make_dict(tmp_path / "dict")
    sp = spell.Speller(base)
    monkeypatch.setitem(spell._state, "speller", sp)
    return sp


def test_text_assist_menu_and_completion(qapp, tiny_speller):
    from PySide6 import QtCore, QtGui, QtTest, QtWidgets
    from qt_textassist import TextAssist
    edit = QtWidgets.QTextEdit()
    edit.setPlainText("Drak knyha přijel. ")
    opts = {"capitalize": False}
    saved = []
    assist = TextAssist(edit, opts, lambda: saved.append(1))
    edit.show()
    assist.highlighter.rehighlight()
    # pravé tlačítko na chybném slově nabídne opravu
    cur = edit.document().find("knyha")
    menu = assist.build_menu(edit.cursorRect(cur).center())
    texts = [a.text() for a in menu.actions()]
    assert "kniha" in texts and "➕ Přidat do slovníku" in texts and "↶ Zpět" in texts
    next(a for a in menu.actions() if a.text() == "kniha").trigger()
    assert "Drak kniha přijel." in edit.toPlainText()
    # T9: po 3 písmenech nabídka, Tab vloží první návrh
    edit.activateWindow()
    edit.setFocus()
    qapp.processEvents()
    c = edit.textCursor()
    c.movePosition(QtGui.QTextCursor.End)
    edit.setTextCursor(c)
    QtTest.QTest.keyClicks(edit, "knihov")
    assist.update_completion()
    popup = assist.completer.popup()
    assert popup.isVisible() and assist.model.stringList()[0] == "knihovna"
    QtTest.QTest.keyClick(popup, QtCore.Qt.Key_Tab)
    assert edit.toPlainText().endswith("knihovna")
    # Enter bez vybraného návrhu = nový řádek, ne doplnění
    QtTest.QTest.keyClicks(edit, " knih")
    assist.update_completion()
    assert popup.isVisible()
    QtTest.QTest.keyClick(popup, QtCore.Qt.Key_Return)
    assert edit.toPlainText().endswith("knih\n") or edit.toPlainText().endswith("knih ")
    # vypnutí v menu se uloží
    assist.set_option("complete", False)
    assert opts["complete"] is False and saved


def test_slow_suggestions_do_not_freeze_menu(qapp, tiny_speller, monkeypatch):
    """Hledání návrhů oprav dlouhého neznámého slova trvá i sekundy – menu se otevře hned a návrhy doplní."""
    import time
    from PySide6 import QtWidgets
    from qt_textassist import TextAssist

    def slow(word, limit=6, max_seconds=5.0):
        time.sleep(1.0)
        return ["kniha"]

    monkeypatch.setattr(tiny_speller, "suggest", slow)
    edit = QtWidgets.QTextEdit()
    edit.setPlainText("Drak knyha přijel. ")
    assist = TextAssist(edit, {"capitalize": False})
    edit.show()
    t = time.monotonic()
    menu = assist.build_menu(edit.cursorRect(edit.document().find("knyha")).center())
    assert time.monotonic() - t < 0.8
    texts = [a.text() for a in menu.actions()]
    assert "🔍 Hledám návrhy oprav…" in texts and "kniha" not in texts
    end = time.monotonic() + 5
    while "kniha" not in [a.text() for a in menu.actions()] and time.monotonic() < end:
        qapp.processEvents()
        time.sleep(0.05)
    texts = [a.text() for a in menu.actions()]
    assert "kniha" in texts and "🔍 Hledám návrhy oprav…" not in texts
    assert texts.index("kniha") < texts.index("➕ Přidat do slovníku")
    next(a for a in menu.actions() if a.text() == "kniha").trigger()
    assert "Drak kniha přijel." in edit.toPlainText()


def test_editor_spellcheck_does_not_mark_dirty(qapp, tiny_speller, tmp_path):
    import book_writer as bw
    from qt_editor import BookEditor
    proj = {"title": "T", "language": "čeština",
            "outline": {"title": "T", "chapters": [{"title": "K1", "summary": ""}]},
            "chapters": [{"title": "K1", "text": "Drak knyha přijel."}]}
    p = tmp_path / "t.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None)
    ed.assist.on_dictionary_ready()
    ed.assist.highlighter.rehighlight()
    qapp.processEvents()
    assert not ed.dirty
    menu = ed.assist.build_menu(ed.text.cursorRect(ed.text.document().find("knyha")).center())
    assert any("Formát písma" in a.text() for a in menu.actions())
    # kniha v angličtině: bez kontroly pravopisu
    proj2 = dict(proj, language="angličtina")
    ed2 = BookEditor(proj2, p, None, text_assist={}, save_options=lambda: None)
    assert not ed2.assist.spell_on()
    ed.dirty = ed2.dirty = False
    ed.close()
    ed2.close()


def test_sidebar_collapse_and_section_order(qapp):
    import qt_main
    win = qt_main.MainWindow()
    win.set_sidebar_collapsed(True)
    assert win.side.width() == 72 and win.nav.item(0).text() == "" and win.nav.item(0).toolTip() == "Překlad"
    assert win.cfg["sidebar_collapsed"] is True
    win2 = qt_main.MainWindow()  # stav se pamatuje
    assert win2.sidebar_collapsed
    win2.set_sidebar_collapsed(False)
    assert win2.nav.item(0).text() == "Překlad"
    ribbon = win.book.findChild(qt_main.QtWidgets.QTabWidget, "Ribbon")
    assert [ribbon.tabText(i) for i in range(ribbon.count())] == ["Soubor", "Kniha", "Žánr a styl", "Rozsah a služba",
                                                                    "Výstupní formáty", "Zobrazení"]
    assert ribbon.currentIndex() == 1                               # karta Kniha
    b = win.book
    for w in (b.b_outline, b.b_write, b.b_stop, b.b_edit):
        assert w.isVisibleTo(ribbon.widget(1))
    assert not b.b_edit.isEnabled()                               # bez napsaného textu nejde upravit
    assert b.cats["genre"].isVisibleTo(ribbon.widget(2)) and b.desc.objectName() == "DocText"
    assert b.service.isVisibleTo(ribbon.widget(3)) and b.nchap.isVisibleTo(ribbon.widget(3))
    assert b.bdir.isVisibleTo(ribbon.widget(4)) and all(cb.isVisibleTo(ribbon.widget(4)) for cb in b.fmts.values())
    assert not win.windowIcon().isNull()
    win.close()
    win2.close()


def test_file_list_select_add_remove(qapp, tmp_path):
    import qt_main
    from PySide6 import QtCore, QtTest
    for n in ("a.txt", "b.docx", "c.epub", "x.xyz"):
        (tmp_path / n).write_text("x", encoding="utf-8")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "d.pdf").write_text("x", encoding="utf-8")
    win = qt_main.MainWindow()
    page = win.translate
    assert page.files.add([tmp_path / "a.txt", tmp_path / "x.xyz"]) == 1
    assert page.files.skipped == ["x.xyz"]
    assert page.files.add([tmp_path]) == 3          # složka i s podsložkou, bez duplicit a .xyz
    assert page.files.count() == 4
    assert not page.b_remove.isEnabled()
    page.files.item(0).setSelected(True)
    page.files.item(1).setSelected(True)
    assert page.b_remove.text() == "➖ Odebrat vybrané (2)" and "vybráno 2" in page.files_info.text()
    page.files.selectAll()                           # Ctrl+A
    assert page.b_remove.text() == "🗑 Odebrat vše" and page.b_selall.text() == "☐ Zrušit výběr"
    page.b_selall.click()
    assert not page.files.selectedItems()
    page.files.item(0).setSelected(True)
    QtTest.QTest.keyClick(page.files, QtCore.Qt.Key_Delete)
    assert page.files.count() == 3 and len(page.files.files) == 3
    page.files.selectAll()
    page.b_remove.click()
    assert page.files.count() == 0 and page.files.files == [] and page.files_info.text() == ""
    win.close()


@pytest.mark.parametrize("before,expected", [
    ("", True), ("Ahoj světe. ", True), ("Kde je? ", True), ("Pozor! ", True), ("Řekl: „Jdu.“ ", True),
    ("Ahoj světe.", False), ("Ahoj ", False), ("Viz např. ", False), ("Bylo to 5. ", False),
    ("1. ", True), ("Tzv. ", False), ("A pak... ", False),
])
def test_should_capitalize(before, expected):
    from qt_textassist import should_capitalize
    assert should_capitalize(before) is expected


def test_auto_capitalize_typing(qapp):
    from PySide6 import QtTest, QtWidgets
    from qt_textassist import TextAssist
    edit = QtWidgets.QPlainTextEdit()
    opts = {"complete": False}
    TextAssist(edit, opts, lambda: None)
    edit.show()
    QtTest.QTest.keyClicks(edit, "drak letel. pak spal atd. tady. konec")
    assert edit.toPlainText() == "Drak letel. Pak spal atd. tady. Konec"
    edit.clear()
    opts["capitalize"] = False
    QtTest.QTest.keyClicks(edit, "drak. pes")
    assert edit.toPlainText() == "drak. pes"


def test_book_scope_is_remembered_and_applied(qapp, tmp_path, monkeypatch):
    import book_writer as bw
    import qt_main
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    b = win.book
    b.nchap.setValue(20)
    b.nwords.setValue(1200)
    b.remember_scope()
    win2 = qt_main.MainWindow()                       # po novém spuštění zůstane
    assert (win2.book.nchap.value(), win2.book.nwords.value()) == (20, 1200)
    # osnova vznikla s 2500 slovy, pak uživatel změní délku na 1200 → při psaní se použije 1200
    outline = {"title": "T", "synopsis": "", "characters": [],
               "chapters": [{"title": f"K{i}", "summary": ""} for i in range(20)]}
    b.bdir.setText(str(tmp_path))
    win.cfg.setdefault("engines", {})["gemini"] = {"api_key": "test"}
    b.service.setCurrentIndex(b.service.findData("gemini"))
    for name in ("critical", "warning", "information"):
        monkeypatch.setattr(QtWidgets.QMessageBox, name, lambda *a, **k: (_ for _ in ()).throw(
            AssertionError(f"neočekávané okno: {a[2] if len(a) > 2 else a}")))
    b.nwords.setValue(2500)
    b.new_project(outline)
    b.outline.setPlainText(bw.outline_to_text(outline))
    b.nwords.setValue(1200)
    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or QtWidgets.QMessageBox.No)
    b.do_write()
    assert b.project["words"] == 1200 and bw.load_project(b.path)["words"] == 1200
    assert asked and "Napsat 20 kapitol" in asked[-1]
    # nesoulad počtu kapitol se ohlásí
    b.nchap.setValue(25)
    asked.clear()
    b.do_write()
    assert "Osnova má 20 kapitol" in asked[0]
    win.close()
    win2.close()


def test_rulers_toggle_and_indent(qapp, tmp_path):
    import book_writer as bw
    import docx
    from html_docx import add_html
    from qt_editor import BookEditor
    proj = {"title": "T", "language": "čeština",
            "outline": {"title": "T", "chapters": [{"title": "K1", "summary": ""}]},
            "chapters": [{"title": "K1", "text": "Prvni odstavec.\n\nDruhy odstavec."}]}
    p = tmp_path / "t.kniha.json"
    bw.save_project(p, proj)
    opts, saved = {}, []
    ed = BookEditor(proj, p, None, text_assist=opts, save_options=lambda: saved.append(1))
    ed.resize(1200, 800)
    ed.show()
    qapp.processEvents()
    assert ed.hruler.isVisible() and ed.vruler.isVisible()     # výchozí: zapnuto
    cm = ed.hruler.logicalDpiX() / 2.54
    m = ed.hruler.markers()
    ed.hruler.apply("left", m["left"] + 2 * cm + 3)              # posun o 2 cm (přichytí se)
    f = ed.text.textCursor().blockFormat()
    assert abs(f.leftMargin() - 2 * cm) < 0.5 and abs(f.textIndent() + 2 * cm) < 0.5  # první řádek zůstal
    ed.hruler.apply("first", ed.hruler.markers()["left"] + 1 * cm)
    assert abs(ed.text.textCursor().blockFormat().textIndent() - 1 * cm) < 0.5
    ed.hruler.apply("right", ed.hruler.markers()["right"] - 1.5 * cm)
    assert abs(ed.text.textCursor().blockFormat().rightMargin() - 1.5 * cm) < 0.5
    # odsazení se přenese do DOCX
    d = docx.Document()
    add_html(d, ed.text.toHtml())
    pf = d.paragraphs[0].paragraph_format
    assert pf.left_indent and pf.first_line_indent and pf.right_indent
    ed.b_ruler.click()
    assert not ed.hruler.isVisible() and opts["ruler"] is False and saved
    ed2 = BookEditor(proj, p, None, text_assist=opts, save_options=lambda: None)
    ed2.show()
    assert not ed2.hruler.isVisible() and not ed2.b_ruler.isChecked()
    for e in (ed, ed2):
        e.dirty = False
        e.close()


def test_print_book_to_pdf(qapp, tmp_path):
    import book_writer as bw
    from pypdf import PdfReader
    from qt_editor import BookEditor
    long = "\n\n".join(["Dlouhy odstavec textu kapitoly, ktery se opakuje. " * 8] * 40)
    proj = {"title": "Kniha", "language": "čeština",
            "outline": {"title": "Kniha", "chapters": [{"title": "Prvni", "summary": ""},
                                                       {"title": "Druha", "summary": ""}]},
            "chapters": [{"title": "Prvni", "text": long + "\n\n[[STRANA]]\n\nPo zalomeni."},
                         {"title": "Druha", "text": "Kratka kapitola."}]}
    p = tmp_path / "k.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={"spell": False})
    doc = ed.print_document(True)
    assert "[[STRANA]]" not in doc.toPlainText() and "1. Prvni" in doc.toPlainText()
    out = tmp_path / "tisk.pdf"
    ed.print_to_pdf(out, whole=True)
    whole = len(PdfReader(str(out)).pages)
    ed.dirty = False
    ed.close()
    # srovnání počtu stran (čtení textu z PDF od Qt není na Windows spolehlivé):
    # stejná kniha jen s dlouhou kapitolou bez zalomení = titulní strana + kapitola
    base = dict(proj, chapters=[{"title": "Prvni", "text": long}],
                outline={"title": "Kniha", "chapters": [{"title": "Prvni", "summary": ""}]})
    p2 = tmp_path / "base.kniha.json"
    bw.save_project(p2, base)
    ed2 = BookEditor(base, p2, None, text_assist={"spell": False})
    ref = tmp_path / "ref.pdf"
    ed2.print_to_pdf(ref, whole=True)
    first_only = len(PdfReader(str(ref)).pages)
    assert first_only >= 3                       # titulní strana + dlouhá kapitola na víc stran
    assert whole == first_only + 2               # + strana po [[STRANA]] + druhá kapitola od nové strany
    one = tmp_path / "kapitola.pdf"
    ed2.print_to_pdf(one, whole=False)
    assert len(PdfReader(str(one)).pages) == first_only - 1   # bez titulní strany
    ed2.dirty = False
    ed2.close()


def test_outline_change_keeps_written_chapters(qapp, tmp_path, monkeypatch):
    import book_writer as bw
    import qt_main
    from PySide6 import QtGui, QtWidgets
    win = qt_main.MainWindow()
    b = win.book
    b.bdir.setText(str(tmp_path))
    win.cfg.setdefault("engines", {})["gemini"] = {"api_key": "test"}
    b.service.setCurrentIndex(b.service.findData("gemini"))
    outline = {"title": "T", "synopsis": "", "characters": [],
               "chapters": [{"title": f"K{i}", "summary": f"obsah {i}"} for i in range(1, 4)]}
    b.nchap.setValue(3)
    b.new_project(outline)
    b.project["chapters"].append({"text": "napsano", "summary": "s"})   # 1. kapitola už je napsaná
    text = bw.outline_to_text(outline)
    b.outline.setPlainText(text)
    # délka 3. kapitoly přes menu osnovy
    block = b.outline.document().findBlock(text.index("3. K3"))
    b.set_chapter_words(block, 5000)
    assert "3. K3 [5000 slov] — obsah 3" in b.outline.toPlainText()
    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or QtWidgets.QMessageBox.No)
    path = b.path
    b.do_write()                       # změna jen nenapsané kapitoly → pokračuje, nic se nemaže
    assert b.path == path and len(b.project["chapters"]) == 1
    assert b.project["outline"]["chapters"][2]["words"] == 5000
    assert "Napsat 2 kapitol" in asked[-1]
    qapp.processEvents()
    assert "Osnova upravena" in b.logv.toPlainText()
    # menu pravého tlačítka nabízí délku kapitoly
    menu = QtWidgets.QMenu()
    c = QtGui.QTextCursor(b.outline.document().findBlock(b.outline.toPlainText().index("2. K2")))
    b._outline_menu(menu, c)
    assert any("Délka kapitoly „K2“" in a.text() for a in menu.actions())
    win.close()



def test_book_file_tab_save_open_recent(qapp, tmp_path, monkeypatch):
    import book_writer as bw
    import qt_main
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    b = win.book
    b.bdir.setText(str(tmp_path))
    b.desc.setPlainText("Drak Ferda chce byt knihovnikem.")
    b.cats["genre"].setCurrentText("Pohádka")
    b.outline.setPlainText("NÁZEV: Ferda\n\nKAPITOLY:\n1. Jeskyně [3000 slov] — Ferda se probudí.\n2. Rozepsán")
    target = tmp_path / "Ferda.kniha.json"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target)[:-5], ""))
    assert b.save_book(False)                       # nová kniha → zeptá se na jméno, doplní příponu
    saved = bw.load_project(target)
    assert saved["description"].startswith("Drak") and saved["style_parts"]["genre"] == "Pohádka"
    assert saved["outline"]["chapters"][0]["words"] == 3000
    assert "Rozepsán" in saved["outline_text"]
    assert win.cfg["recent_books"][0] == str(target)
    b.outline.setPlainText(b.outline.toPlainText() + "\n3. Konec — vse dobre dopadne.")
    assert b.save_book(False) and "3. Konec" in bw.load_project(target)["outline_text"]  # bez dotazu
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    b.new_book()
    assert b.project is None and not b.desc.toPlainText() and "neuložená" in b.path_info.text()
    win2 = qt_main.MainWindow()                     # naposledy otevřené zůstanou
    btns = win2.book.recent_grp.findChildren(QtWidgets.QToolButton, "RecentBook")
    assert btns and "Ferda" in btns[0].text()
    btns[0].click()
    assert win2.book.path == target and win2.book.desc.toPlainText().startswith("Drak")
    assert "3. Konec" in win2.book.outline.toPlainText() and win2.book.cats["genre"].currentText() == "Pohádka"
    win.close()
    win2.close()


def test_settings_info_tab_and_notes(qapp, monkeypatch):
    import qt_main
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    tabs = win.settings.findChild(QtWidgets.QTabWidget)
    assert tabs.tabText(tabs.count() - 1) == "Info"
    text = win.settings.changelog.toPlainText()
    assert "Co program umí" in text and "Historie verzí" in text and "Plánované a nápady" in text
    win.settings.my_notes.setPlainText("Přidat přepis kapitoly")
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    win.settings.save()
    assert win.cfg["my_notes"] == "Přidat přepis kapitoly"
    win2 = qt_main.MainWindow()
    assert win2.settings.my_notes.toPlainText() == "Přidat přepis kapitoly"
    win.close()
    win2.close()


def test_version_info_resource():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
    import make_version_info as m
    out = m.render("1.0.38")
    assert "filevers=(1, 0, 38, 0)" in out and "'FileVersion', '1.0.38.0'" in out
    assert "LegalCopyright" in out and "Micha741" in out
    assert m.version_tuple("vývojová verze") == (0, 0, 0, 0)


def test_editor_file_tab_save_as_and_panel(qapp, tmp_path, monkeypatch):
    import book_writer as bw
    from PySide6 import QtWidgets
    from qt_editor import BookEditor
    proj = {"title": "T", "language": "čeština", "words": 100,
            "outline": {"title": "T", "chapters": [{"title": "K1", "summary": ""}]},
            "chapters": [{"title": "K1", "text": "Text kapitoly."}]}
    p = tmp_path / "t.kniha.json"
    bw.save_project(p, proj)
    opts = {}
    ed = BookEditor(proj, p, None, text_assist=opts, save_options=lambda: None)
    ed.show()
    assert [ed.ribbon.tabText(i) for i in range(ed.ribbon.count()) if ed.ribbon.isTabVisible(i)] == [
        "Soubor", "Domů", "Hledání", "Kniha", "Metadata", "Export", "Zobrazení"]  # karta Čtení je jen v režimu čtení
    assert ed.ribbon.currentIndex() == 1
    # panel kapitol
    assert ed.chapters_dock.isVisible()
    ed.b_panel.click()
    assert not ed.chapters_dock.isVisible() and opts["chapters_panel"] is False
    ed2 = BookEditor(proj, p, None, text_assist=opts, save_options=lambda: None)
    ed2.show()
    assert not ed2.chapters_dock.isVisible()
    ed2.set_chapters_panel(True)
    # uložit jako TXT (bez přípony – doplní se podle typu)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (str(tmp_path / "vystup"), bw.SAVE_FORMATS["txt"]))
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    ed.save_as()
    for _ in range(200):
        qapp.processEvents()
        if "Uloženo" in ed.statusBar().currentMessage():  # až doběhne i done() na pozadí
            break
        import time
        time.sleep(0.02)
    assert "Text kapitoly." in (tmp_path / "vystup.txt").read_text(encoding="utf-8")
    # uložit jako ODT (v okenním vlákně)
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (str(tmp_path / "kniha.odt"), bw.SAVE_FORMATS["odt"]))
    ed.save_as()
    assert (tmp_path / "kniha.odt").exists()
    # uložit jako projekt → editor pracuje s novým souborem
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (str(tmp_path / "kopie"), f"Projekt knihy (*{bw.PROJECT_SUFFIX})"))
    ed.save_as()
    assert ed.path == tmp_path / "kopie.kniha.json" and ed.path.exists()
    for e in (ed, ed2):
        e.dirty = False
        e.close()


def _png_bytes(w=300, h=200, color="red"):
    import io
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def test_editor_images_and_cover(qapp, tmp_path, monkeypatch):
    import zipfile

    import book_images
    import book_writer as bw
    import converters
    import docx
    from PySide6 import QtCore, QtGui, QtWidgets
    from qt_editor import BookEditor
    proj = {"title": "T", "language": "čeština", "words": 100,
            "outline": {"title": "Kniha", "chapters": [{"title": "K1", "summary": ""}]},
            "chapters": [{"title": "K1", "text": "Prvni odstavec."}]}
    p = tmp_path / "t.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={"spell": False})
    ed.show()
    c = ed.text.textCursor()
    c.movePosition(QtGui.QTextCursor.End)
    ed.text.setTextCursor(c)
    name = ed.insert_image_data(_png_bytes())
    assert name in proj["images"] and ed.dirty
    # vložení ze schránky (obrázek bez textu) a obrázek se v editoru načte z knihy
    md = QtCore.QMimeData()
    md.setImageData(QtGui.QImage.fromData(_png_bytes(100, 100, "blue")))
    ed.text.insertFromMimeData(md)
    assert len(proj["images"]) == 2
    assert not ed.text.loadResource(QtGui.QTextDocument.ImageResource, QtCore.QUrl(name)).isNull()
    # pravé tlačítko na obrázku: šířka 50 %
    doc = ed.text.document()
    pos = next(i for i in range(doc.characterCount()) if doc.characterAt(i) == "￼")
    cur = QtGui.QTextCursor(doc)
    cur.setPosition(pos)
    img_c = ed.image_at(cur)
    assert img_c is not None
    menu = QtWidgets.QMenu()
    ed._extra_menu(menu, cur)
    assert any("Obrázek" in a.text() for a in menu.actions())
    ed.set_image_width(img_c, 50)
    assert 'width="400"' in doc.toHtml()
    assert "[obrázek]" in __import__("qt_editor").document_to_plain(doc)
    # obálka
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName",
                        lambda *a, **k: (str(tmp_path / "cover.png"), ""))
    (tmp_path / "cover.png").write_bytes(_png_bytes(600, 900, "green"))
    ed.pick_cover()
    assert proj["cover"] in proj["images"] and ed.cover_thumb.pixmap() is not None
    ed.save()
    saved = bw.load_project(p)
    assert set(saved["images"]) == book_images.used_names(saved) and len(saved["images"]) == 3
    # export DOCX: obálka + 2 obrázky v textu
    out = bw.export(saved, tmp_path / "out", ["docx"], lambda *_: None)[0]
    d = docx.Document(out)
    assert len(d.inline_shapes) == 3
    assert d.paragraphs[0].runs and d.inline_shapes[0].width > d.inline_shapes[1].width  # obálka první, velká
    # ODT a tisk s obrázky
    odt = bw.save_as(saved, tmp_path / "k.odt", lambda *_: None)
    names = zipfile.ZipFile(odt).namelist()
    assert any(n.startswith("Pictures/") for n in names)
    # EPUB bez Calibre: obálka jako obálka e-knihy, v textu kapitol se neopakuje
    calls = []
    monkeypatch.setattr(converters, "calibre_convert", lambda *a, **k: calls.append(a))
    epub = bw.save_as(saved, tmp_path / "k.epub", lambda *_: None)
    assert not calls, "EPUB se má uložit bez Calibre"
    z = zipfile.ZipFile(epub)
    assert 'properties="cover-image"' in z.read("OEBPS/content.opf").decode()
    chapters = "".join(z.read(n).decode() for n in z.namelist() if n.startswith("OEBPS/ch"))
    assert chapters.count("<img") == 2  # obrázky v textu, obálka ne
    mobi = bw.save_as(saved, tmp_path / "k.mobi", lambda *_: None)
    assert Path(mobi).read_bytes()[60:68] == b"BOOKMOBI" and not calls
    # smazání obrázku z textu → po uložení zmizí i ze souboru
    ed.text.selectAll()
    ed.text.textCursor().insertText("Bez obrazku.")
    ed.remove_cover()
    ed.save()
    assert bw.load_project(p).get("images") == {}
    ed.dirty = False
    ed.close()


def test_save_as_to_other_disk_keeps_scenes(qapp, tmp_path, monkeypatch):
    """Popisy scén (film, komiks, místa) z editoru se uloží i přes „Uložit knihu jako“ na kartě Napsat knihu
    (třeba na jiný disk) a editor pak ukládá do nového souboru, ne do starého."""
    import qt_main
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    b = win.book
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bouře zuřila nad mořem.", "summary": ""}]}
    old = tmp_path / "C" / "k.kniha.json"
    old.parent.mkdir()
    bw.save_project(old, proj)
    b.project, b.path = json.loads(json.dumps(proj)), old       # karta Napsat knihu má vlastní (starší) kopii
    from qt_editor import BookEditor
    ed = BookEditor(bw.load_project(old), old, None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    ed.project["film"] = {"scenes": {"0": {"hash": "x", "list": [{"start": 0, "prompt": "storm at sea"}]}}}
    ed.project["places"] = {"Byt": {"look": "small flat"}}
    new = tmp_path / "D" / "k.kniha.json"
    new.parent.mkdir()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(new), ""))
    assert b.save_book(True)
    got = bw.load_project(new)
    assert got["film"]["scenes"]["0"]["list"][0]["prompt"] == "storm at sea" and "Byt" in got["places"]
    assert ed.path == new and b.project is ed.project
    ed.project["comic"] = {"chapters": {}}
    ed.mark_changed()
    ed._autosave_now()
    assert "comic" in bw.load_project(new) and "comic" not in bw.load_project(old)
    other = tmp_path / "E" / "k.kniha.json"                     # Uložit jako v editoru → karta jde s ním
    other.parent.mkdir()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName",
                        lambda *a, **k: (str(other), "Projekt knihy (*.kniha.json)"))
    ed.save_as()
    assert b.path == other and win.cfg["recent_books"][0] == str(other)
    ed.dirty = False
    ed.close()
    assert b.project is ed.project
    win.close()


def test_editor_opens_inside_main_window(qapp, tmp_path):
    import qt_main
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    win.show()
    b = win.book
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bouře zuřila nad mořem.", "summary": ""}]}
    path = tmp_path / "k.kniha.json"
    bw.save_project(path, proj)
    b.project, b.path = proj, path
    b.open_editor()
    ed = win.editor
    assert ed is not None and ed.window() is win            # žádné druhé okno
    assert win.stack.currentWidget() is ed and win.nav.currentRow() == 1
    assert "Upravit knihu" in win.windowTitle()
    assert QtWidgets.QApplication.topLevelWidgets().count(ed) == 0
    win.nav.setCurrentRow(0)                                # přepnout na Překlad a zase zpět
    assert win.stack.currentIndex() == 0 and "Upravit knihu" not in win.windowTitle()
    win.nav.setCurrentRow(1)
    assert win.stack.currentWidget() is ed
    b.open_editor()                                         # znovu otevřít = jen přepnout
    assert win.editor is ed
    ed.text.insertPlainText("Nový začátek. ")
    assert ed.dirty
    ed.b_back.click()                                       # ← Zpět uloží bez dotazu
    assert win.editor is None and win.stack.currentIndex() == 1
    assert "Nový začátek" in bw.load_project(path)["chapters"][0]["text"]
    assert win.windowTitle() == win.title()
    win.close()


def _widest(win, limit=350):
    """Pro chybovou hlášku: které prvky drží okno široké."""
    from PySide6 import QtCore, QtWidgets
    out = []

    def walk(w, depth):
        for c in w.findChildren(QtWidgets.QWidget, options=QtCore.Qt.FindDirectChildrenOnly):
            m = c.minimumSizeHint().width()
            if m >= limit and not c.isWindow():
                out.append(f"{'  ' * depth}{type(c).__name__} {c.objectName()!r} {m}")
                walk(c, depth + 1)
    for i in range(win.stack.count()):
        out.append(f"PAGE {i}: {win.stack.widget(i).minimumSizeHint().width()}")
        walk(win.stack.widget(i), 1)
    return "\n".join(out)


def test_main_window_fits_small_screen_and_remembers_size(qapp):
    import qt_main
    win = qt_main.MainWindow()
    for i in range(win.stack.count()):                       # pás karet se posouvá, okno se neroztáhne
        assert win.stack.widget(i).minimumSizeHint().width() <= 1366 - 260, i
    assert win.minimumSizeHint().width() <= 1000, _widest(win)  # i notebook 1366 px se zvětšením 125 %
    win.resize(1000, 700)
    win.move(30, 20)
    win.close()                                              # velikost se uloží
    assert win.cfg.get("window_geometry")
    win2 = qt_main.MainWindow()
    assert win2.size().width() == 1000 or win2.isMaximized() is False
    win2.cfg["window_geometry"] = "nesmysl"                  # poškozený údaj nesmí vadit
    win2._restore_geometry()
    win2.close()


def test_view_full_width_and_hidden_log(qapp):
    import qt_main
    win = qt_main.MainWindow()
    win.show()
    b = win.book
    win.nav.setCurrentRow(1)
    qapp.processEvents()
    assert b.work.logv.isVisible() and b.view.show_log.isChecked()
    b.view.full_width.setChecked(True)
    b.view.show_log.setChecked(False)
    qapp.processEvents()
    assert not b.work.isVisible()                              # záznam i proužek skryté
    b.set_busy(True)
    qapp.processEvents()
    assert b.work.isVisible() and not b.work.logv.isVisible()  # při práci jen proužek
    b.logv.log("Píšu kapitolu 3")
    qapp.processEvents()
    assert "kapitolu 3" in b.work.msg.text() and b.work.msg.isVisible()
    assert b.work.bar.format() == ""                           # emoji nesmí prosvítat z proužku
    b.logv.log("⚠ Model vrátil neúplnou odpověď – opakuji")
    qapp.processEvents()
    assert b.work.msg.text().startswith("⚠ Model vrátil") and not b.work.logv.isVisible()
    b.logv.log("✗ Chyba spojení")
    qapp.processEvents()
    assert b.work.logv.isVisible()                             # chyba záznam ukáže
    b.set_busy(False)
    assert win.cfg["view"]["book"] == {"full_width": True, "log": False}
    import app as core
    disk = core.load_config().get("view")
    assert disk and disk.get("book") == {"full_width": True, "log": False}, (disk, win.translate.logv.toPlainText())
    win2 = qt_main.MainWindow()                                # pamatuje se
    assert win2.book.view.full_width.isChecked(), (win2.cfg.get("view"), win2.book.view.full_width.isChecked())
    assert not win2.book.view.show_log.isChecked()
    assert win2.translate.view.show_log.isChecked()            # Překlad má vlastní nastavení
    win.close()
    win2.close()


def test_editor_statusbar_panel_and_chapter_arrows(qapp, tmp_path):
    from qt_editor import BookEditor, HScroll
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Jedna.", "summary": ""}, {"text": "Dva.", "summary": ""}]}
    p = tmp_path / "k.kniha.json"
    bw.save_project(p, proj)
    opts = {}
    ed = BookEditor(proj, p, None, text_assist=opts, save_options=lambda: None)
    ed.resize(900, 600)
    ed.show()
    qapp.processEvents()
    assert ed.sb_panel.isChecked()
    ed.sb_panel.click()                                   # skrýt panel kapitol ze stavového řádku
    assert not ed.chapters_dock.isVisible() and opts["chapters_panel"] is False and not ed.b_panel.isChecked()
    ed.sb_next.click()
    assert ed.cur == 1 and "Dva." in ed.text.toPlainText()
    ed.sb_next.click()                                    # za poslední kapitolu se nejde
    assert ed.cur == 1
    ed.sb_prev.click()
    assert ed.cur == 0
    home = ed.ribbon.widget(1)                            # karta Domů: bez skupiny Soubor, bez posuvníku
    assert isinstance(home, HScroll)
    assert "Soubor" not in [g.findChild(qt_editor_label()).text() for g in home.widget().findChildren(
        __import__("qt_editor").RibbonGroup)]
    assert home.horizontalScrollBarPolicy() == QtGui.Qt.ScrollBarAlwaysOff
    right = home.arrows[1]
    assert right.isVisible() == (home.horizontalScrollBar().maximum() > 0)
    if right.isVisible():
        right.click()
        assert home.horizontalScrollBar().value() > 0 and home.arrows[0].isVisible()
    ed.dirty = False
    ed.close()


def qt_editor_label():
    from PySide6 import QtWidgets
    return QtWidgets.QLabel


def test_editor_full_width_remembered(qapp, tmp_path):
    from qt_editor import BookEditor
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Jedna.", "summary": ""}]}
    p = tmp_path / "k.kniha.json"
    bw.save_project(p, proj)
    opts = {}
    ed = BookEditor(proj, p, None, text_assist=opts, save_options=lambda: None)
    assert not ed.b_wide.isChecked() and ed.sheet.maximumWidth() == 1002
    ed.b_wide.click()
    assert opts["editor_full_width"] is True and ed.sheet.maximumWidth() > 5000
    assert ed.page_layout.contentsMargins().left() == 0
    ed2 = BookEditor(proj, p, None, text_assist=opts, save_options=lambda: None)
    assert ed2.b_wide.isChecked() and ed2.sheet.maximumWidth() > 5000
    for e in (ed, ed2):
        e.dirty = False
        e.close()


def test_open_finished_docx_book(qapp, tmp_path, monkeypatch):
    import qt_main
    from PySide6 import QtWidgets
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": f"Text kapitoly {i}.", "summary": ""} for i in range(3)]}
    src = tmp_path / "Hotova.docx"
    bw.build_docx(proj, src)
    win = qt_main.MainWindow()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.No)
    monkeypatch.setattr(win.book, "choose_open_kind", lambda f: "book")
    assert win.book.load_path(str(src))
    import time
    for _ in range(300):
        qapp.processEvents()
        if win.book.project and win.book.project.get("imported_from"):
            break
        time.sleep(0.02)
    b = win.book
    assert b.path == tmp_path / "Hotova.kniha.json" and b.path.exists()
    assert len(b.project["chapters"]) == 3 and "1. Bouře" in b.outline.toPlainText()
    assert b.b_edit.isEnabled() and win.cfg["recent_books"][0] == str(b.path)
    win.close()


def test_pdf_from_background_thread(qapp, tmp_path):
    import threading
    import time
    import ebook
    b = ebook.RichBook(title="Kniha", chapters=[ebook.Chapter("Jedna", "<h2>Jedna</h2><p>Ahoj <b>světe</b>.</p>")])
    dst = tmp_path / "k.pdf"
    err = []
    def work():
        try:
            ebook.write_book(b, dst)
        except Exception as e:  # noqa: BLE001
            err.append(e)

    t = threading.Thread(target=work)
    t.start()
    for _ in range(500):  # hlavní vlákno musí zpracovávat události
        qapp.processEvents()
        if not t.is_alive():
            break
        time.sleep(0.01)
    t.join(5)
    assert not err and dst.read_bytes()[:5] == b"%PDF-"


def test_stale_calibre_path_is_forgotten(qapp, monkeypatch):
    import app as core
    import qt_main
    cfg = core.load_config()
    cfg.setdefault("paths", {})["ebook_convert"] = r"C:\neexistuje\Calibre2\ebook-convert.exe"
    core.save_config(cfg)
    monkeypatch.setattr(qt_main, "find_ebook_convert", lambda *a: None)
    win = qt_main.MainWindow()
    assert win.cfg["paths"]["ebook_convert"] == ""
    win.close()


def test_reader_in_sidebar_opens_book_for_reading(qapp, tmp_path):
    """Levý panel → Čtečka: otevřít knihu rovnou ke čtení; Napsat knihu / Čtečka přepíná úpravy a čtení."""
    import qt_main
    win = qt_main.MainWindow()
    win.show()
    texts = [win.nav.item(i).text() for i in range(win.nav.count())]
    assert [t.strip() for t in texts] == ["Překlad", "Napsat knihu", "Čtečka", "Média", "Audiokniha", "Obrázkový film",
                                          "Hotový film", "Komiks", "Nastavení", "Nápověda"]
    win.nav.setCurrentRow(win.READER_ROW)
    assert win.stack.currentWidget().findChild(qt_main.ReaderPage) is win.reader_page
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bouře zuřila nad mořem. " * 40, "summary": ""}]}
    path = tmp_path / "k.kniha.json"
    bw.save_project(path, proj)
    win.reader_page.open_path(str(path))
    ed = win.editor
    assert ed is not None and win.stack.currentWidget() is ed and ed.reading()
    assert win.nav.currentRow() == win.READER_ROW
    win.nav.setCurrentRow(win.BOOK_ROW)                     # Napsat knihu = úpravy téže knihy
    assert win.stack.currentWidget() is ed and not ed.reading()
    ed.b_mode_read.click()                                  # přepínač v okně knihy označí Čtečku v panelu
    assert win.nav.currentRow() == win.READER_ROW and ed.reading()
    win.nav.setCurrentRow(0)
    win.nav.setCurrentRow(win.READER_ROW)
    assert win.stack.currentWidget() is ed and ed.reading()
    win.reader_page.open_path(str(path))                    # tatáž kniha = jen přepnout
    assert win.editor is ed
    ed.dirty = False
    ed.b_back.click()
    assert win.editor is None and win.stack.currentIndex() == win.READER_ROW
    win.reader_page.rebuild_recent()
    assert any(str(path) == w.toolTip() for w in win.reader_page.recent_box.findChildren(QtWidgets.QToolButton))
    win.close()


def test_guide_links_are_clickable(qapp):
    from guides import GUIDES
    from qt_common import guide_view, linkify

    h = linkify("1. Otevřete https://portal.azure.com, pak (https://www.python.org).\n   http://localhost:5000 a "
                "https://...cognitiveservices.azure.com/ a https://api.openai.com/v1 <b>")
    assert '<a href="https://portal.azure.com">https://portal.azure.com</a>,' in h
    assert '<a href="https://www.python.org">https://www.python.org</a>).' in h
    assert h.count("<a ") == 2 and "&lt;b&gt;" in h and "&nbsp;&nbsp;&nbsp;http://localhost:5000" in h
    t = guide_view(GUIDES["microsoft"])
    assert t.openExternalLinks() and "https://portal.azure.com" in t.toPlainText()
    assert 'href="https://azure.microsoft.com/free"' in t.toHtml()


def test_search_tab_and_cover_in_chapters_panel(qapp, tmp_path):
    import book_images
    from qt_editor import BookEditor
    proj = {"language": "čeština", "outline": {"title": "Kůň", "chapters": [
        {"title": "Jedna", "summary": ""}, {"title": "Dvě", "summary": ""}, {"title": "Tři", "summary": ""}]},
        "chapters": [{"text": "Pes běžel. Kočka spala.", "summary": ""},
                     {"text": "Žádné zvíře tu není.", "summary": ""},
                     {"text": "Kočka a kočkovitá šelma. Kočka!", "summary": ""}]}
    p = tmp_path / "s.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None)
    ed.show()
    st = ed.search_tab
    assert [st.go.itemText(i) for i in range(st.go.count())] == ["1. Jedna", "2. Dvě", "3. Tři"]
    ed.open_find()  # Ctrl+F = karta Hledání
    assert ed.ribbon.currentIndex() == ed.search_tab_index
    st.find.setText("kočka")
    st.words.setChecked(True)
    assert [(j, k) for j, k, _s in st.all_hits()] == [(0, 0), (2, 0), (2, 1)]  # „kočkovitá“ ne (celá slova)
    assert st.find_next() and ed.cur == 0 and ed.text.textCursor().selectedText() == "Kočka"
    assert st.find_next() and ed.cur == 2                          # přeskočí kapitolu bez výskytu
    assert st.go.currentIndex() == 2
    assert st.find_prev() is True and ed.cur == 0                  # zpět do 1. kapitoly
    st.show_all()
    lst = st.hits_dialog.findChild(QtWidgets.QListWidget)
    assert lst.count() == 3 and "Kočka spala" in lst.item(0).text()
    st.goto_hit(2, 1)
    assert ed.cur == 2 and ed.text.textCursor().selectionStart() > 10
    st.hits_dialog.close()
    st.repl.setText("Myš")
    st.replace_all()
    assert "Myš a kočkovitá šelma. Myš!" == ed.project["chapters"][2]["text"].strip()
    st.go.activated.emit(1)
    assert ed.cur == 1
    # obálka v panelu kapitol: bez obrázku obálka s názvem, po nastavení obrázku jeho náhled
    assert not ed.dock_cover.icon().isNull() and "jen s názvem" in ed.dock_cover_info.text()
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (100, 150), (200, 0, 0)).save(buf, "PNG")
    ed.set_cover_data(buf.getvalue())
    assert ed.dock_cover_info.text() == "vlastní obrázek" and not ed.dock_cover.icon().isNull()
    assert book_images.get_image(ed.project, ed.project["cover"])
    ed.dirty = False
    ed.close()


def test_export_tab(qapp, tmp_path, monkeypatch):
    from PySide6 import QtCore
    from qt_editor import BookEditor
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bouře zuřila nad mořem.", "summary": ""}]}
    p = tmp_path / "k.kniha.json"
    bw.save_project(p, proj)
    cfg = {}
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg=cfg)
    ed.show()
    assert ed.ribbon.tabText(ed.export_tab_index) == "Export"
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    saved = []
    monkeypatch.setattr(bw, "save_as", lambda project, dst, log=None, conv=None: saved.append(str(dst)) or str(dst))

    def wait(cond):
        for _ in range(300):
            qapp.processEvents()
            QtCore.QCoreApplication.sendPostedEvents()
            if cond():
                return True
            import time
            time.sleep(0.01)
        return False

    ed.export(["epub"])                                   # rychlý export jednoho formátu
    assert wait(lambda: shown) and saved == [str(tmp_path / f"{bw.safe_name(OUTLINE['title'])}.epub")]
    for f, cb in ed.fmt_checks.items():
        cb.setChecked(f in ("pdf", "odt", "txt"))
    assert cfg["export_formats"] == ["pdf", "odt", "txt"]  # volba formátů se pamatuje
    out = tmp_path / "vystup"
    out.mkdir()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *a, **k: str(out))
    ed.pick_export_dir()
    assert ed.project["export_dir"] == str(out) and ed.export_dir_lb.toolTip() == str(out)
    saved.clear()
    shown.clear()
    ed.export()
    assert wait(lambda: shown)
    assert sorted(Path(x).suffix for x in saved) == [".odt", ".pdf", ".txt"] and all(str(out) in x for x in saved)
    opened = []
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", lambda u: opened.append(u.toLocalFile()))
    ed.export_after.setChecked(True)
    assert cfg["export_open_folder"] is True
    ed.export(["docx"])
    assert wait(lambda: opened) and [Path(x) for x in opened] == [out]  # Qt vrací cestu s „/“
    ed.dirty = False
    ed.close()


def test_images_one_or_many_choice(qapp):
    import qt_main
    win = qt_main.MainWindow()
    t = win.translate
    assert t.merge.isChecked() and not t.merge_separate.isChecked()   # výchozí: jeden dokument
    t.merge_separate.setChecked(True)
    assert not t.merge.isChecked()                                    # přepínač: jen jedna možnost
    t.merge.setChecked(True)
    assert not t.merge_separate.isChecked()
    win.close()



def test_help_page(qapp):
    from PySide6 import QtCore
    from PySide6.QtTest import QTest
    import help_content
    import qt_main
    win = qt_main.MainWindow()
    win.show()
    f1 = [sc for sc in win.findChildren(QtGui.QShortcut) if sc.key().toString() == "F1"]
    assert len(f1) == 1
    f1[0].activated.emit()                                         # F1 = Nápověda
    assert win.nav.currentRow() == win.HELP_ROW
    hp = win.help_page
    assert "Překladač knih a dokumentů" in hp.about.toPlainText() and "Čtečka" in hp.about.toPlainText()
    text = hp.keys.toPlainText()
    for key in ("F1", "F3", "F6", "F9", "F11", "Ctrl+F", "Ctrl+H", "Ctrl+S", "Ctrl+Shift+S", "Ctrl+P", "Ctrl+Enter",
                "Ctrl+PgUp / Ctrl+PgDown", "Alt+←", "Esc"):
        assert key in text, key
    hp.key_filter.setText("celá obrazovka")
    assert "F11" in hp.keys.toPlainText() and "Ctrl+P" not in hp.keys.toPlainText()
    hp.key_filter.setText("xyz nic")
    assert "Nic nenalezeno" in hp.keys.toPlainText()
    assert help_content.shortcuts_html().count("<h3>") == len(help_content.SHORTCUTS)
    win.close()


def test_translate_engine_tab(qapp):
    import qt_main
    win = qt_main.MainWindow()
    t = win.translate
    tabs = [t.ribbon.tabText(i) for i in range(t.ribbon.count())]
    assert tabs[:4] == ["Soubory", "Překlad", "Překladač", "Obrázky a OCR"]
    assert t.engine.isVisibleTo(t.ribbon.widget(t.engine_tab_index))
    assert not t.engine.isVisibleTo(t.ribbon.widget(1)) and t.lang.isVisibleTo(t.ribbon.widget(1))
    win.open_services()
    assert win.nav.currentRow() == win.SETTINGS_ROW and win.settings.tabs.tabText(win.settings.tabs.currentIndex()) == "Služby a klíče"
    win.close()


def test_notes_hide_and_after_translation_read_or_edit(qapp, tmp_path, monkeypatch):
    import qt_main
    win = qt_main.MainWindow()
    win.show()
    t = win.translate
    assert t.notes.isVisible() and t.b_notes.isChecked()
    t.b_notes.setChecked(False)                                   # skrýt pokyny pro překlad
    assert not t.notes.isVisible() and not t.notes_head.isVisible() and win.cfg["show_notes"] is False
    win2 = qt_main.MainWindow()
    assert not win2.translate.b_notes.isChecked() and win2.translate.notes.isHidden()   # pamatuje se
    win2.close()
    t.b_notes.setChecked(True)
    assert t.notes.isVisible()
    # po překladu: tlačítka Číst / Upravit u výsledku
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bouře zuřila nad mořem. " * 30, "summary": ""}]}
    res = tmp_path / "k.kniha.json"
    bw.save_project(res, proj)
    opened = []
    monkeypatch.setattr(win.reader_page, "open_independent", lambda f, read=True: opened.append((f, read)))
    for want in ("📖 Číst", "✏️ Upravit"):
        monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda self: 0)
        monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton",
                            lambda self, w=want: next(b for b in self.buttons() if b.text() == w))
        t.finished_dialog([str(tmp_path / "kniha (čeština).epub")])
    assert opened == [(str(tmp_path / "kniha (čeština).epub"), True), (str(tmp_path / "kniha (čeština).epub"), False)]
    win.close()


def test_read_other_book_while_ai_writes(qapp, tmp_path):
    import qt_main
    win = qt_main.MainWindow()
    win.show()
    b = win.book
    writing = tmp_path / "pise.kniha.json"
    other = tmp_path / "jina.kniha.json"
    for p, text in ((writing, "Rozepsaná kniha."), (other, "Jiná kniha ke čtení. " * 30)):
        bw.save_project(p, {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
                            "chapters": [{"text": text, "summary": ""}]})
    b.show_project(bw.load_project(writing), writing)
    b.busy = True                                                 # jako když AI píše knihu
    win.reader_page.open_path(str(other))
    ed = win.editor
    assert ed is not None and ed.reading() and Path(ed.path) == other
    assert Path(b.path) == writing                                # psaná kniha zůstala na stránce Napsat knihu
    shown = []
    import pytest
    mp = pytest.MonkeyPatch()
    mp.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    win.reader_page.open_independent(str(writing))                # tu, kterou AI píše, otevřít nejde
    mp.undo()
    assert shown and "píše AI" in shown[0] and Path(win.editor.path) == other
    b.busy = False
    ed.dirty = False
    ed.close()
    win.close()


def test_export_with_watermark_and_pdf_password(qapp, tmp_path, monkeypatch):
    """Ochrana vlastní knihy: vodoznak „Licence pro“ ve všech formátech, PDF s heslem bez tisku a kopírování."""
    import time
    from PySide6 import QtCore
    from pypdf import PdfReader
    from pypdf.constants import UserAccessPermissions as P
    import book_protect
    from qt_editor import BookEditor

    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bouře zuřila nad mořem. " * 20, "summary": ""}]}
    wm = book_protect.watermark_project(proj, "Jan Novák, jan@example.cz")
    assert "Licence pro: Jan Novák, jan@example.cz" in wm["chapters"][0]["text"]
    assert "Licence pro" not in proj["chapters"][0]["text"]                # originál se nemění
    p = tmp_path / "k.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={})
    ed.show()
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))
    ed.pdf_lock.setChecked(True)
    ed.export(["pdf"])                                                      # bez hesla nejde
    assert shown and "heslo" in shown[-1].lower()
    ed.wm_text.setText("Jan Novák")
    ed.wm_check.setChecked(True)
    ed.pdf_pw.setText("tajne")
    shown.clear()
    real_save, used = bw.save_as, {}

    def spy(project, dst, *a, **k):  # kniha, ze které vzniká každý formát
        used[Path(dst).suffix] = project
        return real_save(project, dst, *a, **k)

    monkeypatch.setattr(bw, "save_as", spy)
    ed.export(["pdf", "txt"])
    for _ in range(600):
        qapp.processEvents()
        QtCore.QCoreApplication.sendPostedEvents()
        if shown:
            break
        time.sleep(0.02)
    base = bw.safe_name(OUTLINE["title"])
    txt = (tmp_path / f"{base}.txt").read_text(encoding="utf-8")
    assert "Licence pro: Jan Novák" in txt
    r = PdfReader(str(tmp_path / f"{base}.pdf"))
    assert r.is_encrypted and not r.decrypt("spatne") and r.decrypt("tajne")
    perms = int(r.trailer["/Encrypt"]["/P"])
    assert not perms & int(P.PRINT) and not perms & int(P.EXTRACT)
    assert "Licence pro: Jan Novák" in used[".pdf"]["chapters"][0]["html"]
    pdf_text = " ".join("".join(pg.extract_text() or "" for pg in r.pages).split())
    if pdf_text:  # PDF z Qt ve Windows nemá text čitelný pro pypdf – tam stačí kontrola knihy výše
        assert "Licence pro: Jan Novák" in pdf_text
    assert "Licence pro" not in ed.project["chapters"][0]["text"]           # kniha sama zůstala bez vodoznaku
    ed.dirty = False
    ed.close()


def test_editor_file_tab_has_export_folder_no_duplicates(qapp, tmp_path):
    from qt_editor import BookEditor
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Text.", "summary": ""}]}
    p = tmp_path / "k.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={})
    file_tab, export_tab = ed.ribbon.widget(0), ed.ribbon.widget(ed.export_tab_index)
    assert ed.export_dir_lb.isVisibleTo(file_tab) and not ed.export_dir_lb.isVisibleTo(export_tab)
    names = [b.text() for b in export_tab.findChildren(QtWidgets.QToolButton)]
    assert "Uložit jako…" not in names and "Tisk" not in names       # jen v kartě Soubor
    assert "Uložit jako…" in [b.text() for b in file_tab.findChildren(QtWidgets.QToolButton)]
    ed.dirty = False
    ed.close()


def test_metadata_tab_and_export(qapp, tmp_path, monkeypatch):
    """Karta Metadata: údaje se uloží do knihy a do EPUB, MOBI a Wordu."""
    import zipfile
    import docx
    import ebook
    from qt_editor import BookEditor
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Text kapitoly.", "summary": ""}]}
    p = tmp_path / "m.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={})
    mt = ed.ribbon.widget(ed.meta_tab_index)
    assert ed.title_edit.isVisibleTo(mt) and ed.author_edit.isVisibleTo(mt)
    assert not ed.title_edit.isVisibleTo(ed.ribbon.widget(3))           # už ne v kartě Kniha
    assert "Exportovat" not in [b.text() for b in ed.ribbon.widget(0).findChildren(QtWidgets.QToolButton)]
    vals = {"subtitle": "Obrazy venkovského života", "publisher": "Nakladatel & syn", "date": "2026-11-15",
            "isbn": "978-80-000-0000-0", "subjects": "román, venkov", "series": "Klasika", "series_index": "2",
            "rights": "© 2026 Autor"}
    for k, v in vals.items():
        ed.meta_edits[k].setText(v)
        ed.meta_edits[k].textEdited.emit(v)
    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda self: (ed._desc_dialog[1].setPlainText("Krásná kniha."), 1)[1])
    ed.edit_description()
    ed.save()
    meta = bw.load_project(p)["metadata"]
    assert meta == {**vals, "description": "Krásná kniha."}
    ed.meta_edits["rights"].setText("")
    ed.meta_edits["rights"].textEdited.emit("")
    assert "rights" not in ed.project["metadata"]
    book = ebook.from_project(ed.project)
    epub = tmp_path / "m.epub"
    ebook.write_book(book, epub)
    opf = zipfile.ZipFile(epub).read("OEBPS/content.opf").decode("utf-8")
    for part in ("<dc:publisher>Nakladatel &amp; syn</dc:publisher>", "<dc:date>2026-11-15</dc:date>",
                 "urn:isbn:978-80-000-0000-0", "<dc:subject>román</dc:subject>", "<dc:subject>venkov</dc:subject>",
                 "<dc:description>Krásná kniha.</dc:description>", 'calibre:series" content="Klasika"',
                 'calibre:series_index" content="2"', "Obrazy venkovského života"):
        assert part in opf, part
    mobi = ebook.write_mobi(book)
    assert "Nakladatel & syn".encode() in mobi and b"978-80-000-0000-0" in mobi
    d = tmp_path / "m.docx"
    bw.save_as(ed.project, d, lambda *_: None)
    cp = docx.Document(str(d)).core_properties
    assert cp.keywords == "román, venkov" and cp.comments == "Krásná kniha." and cp.category == "Klasika 2"
    ed.dirty = False
    ed.close()


def test_sequel_from_book_brief(qapp, tmp_path, monkeypatch):
    """Další díl: zadání podle hotové knihy (zadání, děj, postavy, kapitoly), nový díl jako nová kniha se sérií."""
    import qt_main
    win = qt_main.MainWindow()
    b = win.book
    b.bdir.setText(str(tmp_path))
    proj = {"language": "čeština", "description": "Drak Ferda chce být knihovníkem.", "words": 1000,
            "style_parts": {"genre": "Pohádka"},
            "outline": {"title": "Ferda", "synopsis": "Ferda najde knihovnu a stane se knihovníkem.",
                        "characters": [{"name": "Ferda", "description": "mladý drak"}],
                        "chapters": [{"title": "Jeskyně", "summary": "plán"}, {"title": "Město", "summary": "plán"}]},
            "chapters": [{"text": "…", "summary": "Ferda opustí jeskyni."},
                         {"text": "…", "summary": "Ve městě najde knihovnu."}]}
    path = tmp_path / "Ferda.kniha.json"
    bw.save_project(path, proj)
    b.show_project(bw.load_project(path), path)
    assert b.b_sequel.isEnabled()
    b.start_sequel()
    brief = b.desc.toPlainText()
    for part in ("Pokračování knihy „Ferda“ – 2. díl", "Drak Ferda chce být knihovníkem.",
                 "Ferda najde knihovnu", "1. Jeskyně – Ferda opustí jeskyni.", "2. Město – Ve městě najde knihovnu.",
                 "- Ferda: mladý drak", "O čem má být nový díl"):
        assert part in brief, part
    assert b.project is None and b.path is None and not b.outline.toPlainText()
    assert b.cats["genre"].currentText() == "Pohádka"                  # styl zůstal
    assert bw.load_project(path)["outline"]["title"] == "Ferda"         # původní kniha beze změny
    b.new_project({"title": "Ferda a drak z hor", "synopsis": "", "characters": [], "chapters": []})
    new = bw.load_project(b.path)
    assert b.path != path and new["metadata"] == {"series": "Ferda", "series_index": "2"}
    assert new["previous_part"] == str(path) and new["description"].startswith("Pokračování")
    _brief3, meta3 = bw.sequel_brief(new)                              # 3. díl ze 2. dílu
    assert meta3 == {"series": "Ferda", "series_index": "3"}
    win.close()


def test_description_from_synopsis_or_brief(qapp, tmp_path, monkeypatch):
    """Anotace jde převzít ze shrnutí děje (osnova) nebo z popisu zadání pro AI."""
    from qt_editor import BookEditor
    outline = json.loads(json.dumps(OUTLINE))
    outline["synopsis"] = "Dívka najde v lese koně."
    proj = {"language": "čeština", "outline": outline, "words": 1000, "description": "Kniha o koni a louce.",
            "chapters": [{"text": "Text kapitoly.", "summary": ""}]}
    p = tmp_path / "d.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={})

    def run(key):
        def ex(dlg):
            ed._desc_sources[key].click()
            return 1
        monkeypatch.setattr(QtWidgets.QDialog, "exec", ex)
        ed.edit_description()
        return ed.project["metadata"]["description"]

    assert run("synopsis") == "Dívka najde v lese koně."
    assert run("brief") == "Kniha o koni a louce."
    ed.project.pop("description")
    monkeypatch.setattr(QtWidgets.QDialog, "exec", lambda dlg: 0)
    ed.edit_description()
    assert not ed._desc_sources["brief"].isEnabled() and ed._desc_sources["synopsis"].isEnabled()
    ed.dirty = False
    ed.close()


def test_update_installs_on_close(qapp, monkeypatch, tmp_path):
    """Aktualizace: „Nainstalovat teď“ zavře okno a spustí instalaci s novým spuštěním, jinak až při zavření."""
    import qt_main
    import updater

    calls = []
    monkeypatch.setattr(updater, "start_install", lambda path, relaunch=True: calls.append((path, relaunch)))
    win = qt_main.MainWindow()
    win.show()
    win.install_update(tmp_path / "s.exe", now=False)
    assert calls == [] and win.isVisible()      # při zavření programu
    win.close()
    assert calls == [(tmp_path / "s.exe", False)]
    win2 = qt_main.MainWindow()
    win2.show()
    win2.install_update(tmp_path / "t.exe", now=True)
    assert calls[-1] == (tmp_path / "t.exe", True) and not win2.isVisible()


def test_rewrite_chapter_dialog_apply_and_undo(qapp, tmp_path, monkeypatch):
    """Přepsat kapitolu: AI dostane text a pokyn, nová verze se ukáže, po Použít je v kapitole a Ctrl+Z ji vrátí."""
    import base64
    from qt_editor import BookEditor
    from qt_rewrite import RewriteDialog

    seen = {}

    class Fake:
        name = "Fake"

        def complete(self, system, user, schema, max_tokens, cache=False):
            seen["user"] = user
            return {"text": "Nová první věta.\n\nNový druhý odstavec.", "summary": "Nové shrnutí."}

    monkeypatch.setattr(bw, "make_backend", lambda *a, **k: Fake())
    png = base64.b64encode(bytes.fromhex("89504e470d0a1a0a0000000d4948445200000001000000010806000000"
                                         "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")).decode()
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000, "images": {"obr.png": png},
            "chapters": [{"text": "Stará věta.", "html": '<p><img src="obr.png" width="100"/></p><p>Stará věta.</p>',
                          "summary": "Staré."}]}
    p = tmp_path / "r.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    dlg = RewriteDialog(ed)
    dlg.mode_buttons["tension"].setChecked(True)
    dlg.extra.setText("víc dialogů")
    dlg.run()
    for _ in range(200):
        qapp.processEvents()
        if dlg.b_use.isEnabled():
            break
        QtCore.QThread.msleep(10)
    assert dlg.b_use.isEnabled() and "Nový druhý odstavec" in dlg.new.toPlainText()
    assert "Stará věta." in seen["user"] and "napětí" in seen["user"] and "víc dialogů" in seen["user"]
    assert "[obrázek]" not in seen["user"]
    dlg.use()
    ch = ed.project["chapters"][0]
    assert "Nový druhý odstavec" in ch["text"] and ch["summary"] == "Nové shrnutí."
    assert 'src="obr.png"' in ch["html"], "obrázek v kapitole zůstal"
    ed.text.undo()
    assert "Stará věta." in ed.text.toPlainText()
    ed.dirty = False
    ed.close()


def test_rewrite_chapter_prompt_lengths():
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)),
            "chapters": [{"text": " ".join(["slovo"] * 400), "summary": ""}]}
    assert bw.rewrite_words(proj, 0, "longer") == 600 and bw.rewrite_words(proj, 0, "shorter") == 200
    with pytest.raises(bw.BookError):
        bw.rewrite_chapter(None, proj, 0, "custom", "")


def test_glossary_dialog_suggest_and_save(qapp, tmp_path):
    """Překlad → Glosář knihy: návrh jmen z knihy (bez AI), úprava a uložení ke knize a jazyku."""
    import glossary
    from qt_glossary import GlossaryDialog

    book = tmp_path / "pribeh.txt"
    book.write_text("It was late. Harry looked at Hermione. Then Hermione smiled at Harry. "
                    "Later Ron said hello to Harry. Hermione laughed. Ron ran. Ron sat.", encoding="utf-8")
    dlg = GlossaryDialog([str(book)], {"lang": "čeština", "engine": "google", "engines": {}})
    dlg.suggest()
    for _ in range(200):
        qapp.processEvents()
        if dlg.b_suggest.isEnabled() and dlg.table.rowCount():
            break
        QtCore.QThread.msleep(10)
    names = [dlg.table.item(r, 0).text() for r in range(dlg.table.rowCount())]
    assert {"Harry", "Hermione", "Ron"} <= set(names)
    dlg.table.item(names.index("Hermione"), 1).setText("Hermiona")
    dlg.save_and_close()
    saved = {t["src"]: t["dst"] for t in glossary.load(book, "čeština")}
    assert saved["Hermione"] == "Hermiona" and saved["Harry"] == "Harry"


def test_audiobook_dialog_records_chapters(qapp, tmp_path, monkeypatch):
    """Okno knihy → Audiokniha: vybraný hlas a kapitoly, MP3 ve složce exportu, limit Azure ve zprávě."""
    import audiobook as ab
    from qt_audiobook import AudiobookDialog
    from qt_editor import BookEditor

    pytest.importorskip("lameenc")
    import test_audiobook as ta

    seen = []
    monkeypatch.setattr(ab, "make_synth", lambda voice, rate=1.0, engines=None: ta.tone_synth(seen))
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "První kapitola.", "summary": ""}, {"text": "Druhá kapitola.", "summary": ""}]}
    proj["outline"]["chapters"] = proj["outline"]["chapters"][:2]
    p = tmp_path / "a.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    dlg = AudiobookDialog(ed)
    dlg.voice_buttons["vlasta"].setChecked(True)
    assert "500 000" in dlg.info.text()
    dlg.ch_from.setValue(2)
    dlg.start()
    for _ in range(300):
        qapp.processEvents()
        if not dlg.busy:
            break
        QtCore.QThread.msleep(10)
    assert not dlg.busy and len(dlg.files) == 1 and dlg.files[0].name.startswith("02 ")
    assert dlg.files[0].parent.parent == tmp_path
    assert ed.app_cfg["audiobook_voice"] == "vlasta"
    ed.dirty = False
    ed.close()


def test_audiobook_dialog_chirp_voice_info(qapp, tmp_path):
    """Audiokniha: hlasy Google Chirp 3 HD ve výběru s upozorněním na ceník."""
    from qt_audiobook import AudiobookDialog
    from qt_editor import BookEditor

    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Text.", "summary": ""}]}
    proj["outline"]["chapters"] = proj["outline"]["chapters"][:1]
    p = tmp_path / "c.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    dlg = AudiobookDialog(ed)
    assert {"chirp_kore", "chirp_charon"} <= set(dlg.voice_buttons)
    dlg.voice_buttons["chirp_kore"].setChecked(True)
    assert "Chirp 3 HD" in dlg.info.text() and "1 milionu znaků" in dlg.info.text()
    ed.dirty = False
    ed.close()


def test_voice_studio_dialog_records_with_fake_mic(qapp, monkeypatch):
    """Nahrávací studio: nahrát větu (mezerník), uložit a přejít na další; kontrola kvality."""
    import voice_studio as vs
    from qt_voice_studio import StudioDialog
    from test_voice_studio import speech

    import numpy as np

    class FakeRec:
        level = 1000
        rate = vs.SAMPLE_RATE
        seconds = 1.5

        def start(self):
            pass

        def recent(self, seconds=0.05):                         # hlas 150 Hz
            t = np.arange(int(self.rate * seconds)) / self.rate
            return (6000 * np.sin(2 * np.pi * 150 * t)).astype(np.int16).tobytes()

        def stop(self):
            return speech(2.5)

    monkeypatch.setattr(vs, "Recorder", FakeRec)
    dlg = StudioDialog(name="zkouska")
    assert dlg.text.font().pointSize() >= 26 and "26pt" in dlg.text.styleSheet()
    assert "Mezerník = nahrát" in dlg.state.text()
    dlg.zoom.setValue(30)                                       # posuvník písma
    assert vs.Dataset("zkouska").font_size == 30 and "30pt" in dlg.text.styleSheet()  # písmo se pamatuje u hlasu
    assert dlg.zoom_label.text() == "30 pt"
    first = dlg.i
    dlg.toggle()
    assert "Stop" in dlg.b_rec.text() and "NAHRÁVÁM" in dlg.state.text()
    for _ in range(8):
        dlg._tick()
    assert "1,5 s" in dlg.state.text() and "150 Hz" in dlg.pitch_label.text()
    assert any(v and abs(v - 150) < 2 for v in dlg.pitch_view.values)
    dlg.toggle()
    assert dlg.ds.wav_path(first).is_file() and dlg.i == first + 1 and "Uloženo" in dlg.quality.text()
    assert "nahrát další" in dlg.state.text() or "zkontrolujte" in dlg.state.text()
    assert "slabik/s" in dlg.speed.text() and "slov/min" in dlg.speed.text()
    assert "Výška: 150 Hz" in dlg.pitch_label.text()
    dlg.go(first)
    assert dlg.b_play.isEnabled()
    dlg.delete_take()
    assert not dlg.ds.wav_path(first).is_file()
    # mezerník funguje, ať je fokus kdekoli (ne jen na tlačítku); držený mezerník nepřepíná dokola
    from PySide6 import QtCore, QtGui
    assert dlg.windowFlags() & QtCore.Qt.WindowMaximizeButtonHint and dlg.isSizeGripEnabled()
    monkeypatch.setattr(dlg, "isActiveWindow", lambda: True)
    toggles = []
    monkeypatch.setattr(dlg, "toggle", lambda: toggles.append(1))
    space = lambda rep=False: QtGui.QKeyEvent(QtCore.QEvent.KeyPress, QtCore.Qt.Key_Space, QtCore.Qt.NoModifier, " ", rep)
    assert dlg.eventFilter(dlg.norm, space()) and toggles == [1]
    assert dlg.eventFilter(dlg.norm, space(True)) and toggles == [1]
    over = QtGui.QKeyEvent(QtCore.QEvent.ShortcutOverride, QtCore.Qt.Key_Space, QtCore.Qt.NoModifier, " ")
    assert dlg.eventFilter(dlg.name, over) and toggles == [1]
    # šipky ← → = předchozí / další věta, Enter = přehrát
    key = lambda k, mod=QtCore.Qt.NoModifier: QtGui.QKeyEvent(QtCore.QEvent.KeyPress, k, mod)
    played = []
    monkeypatch.setattr(dlg, "play", lambda: played.append(dlg.i))
    dlg.go(3)
    assert dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Left)) and dlg.i == 2
    assert dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Right)) and dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Right))
    assert dlg.i == 4
    assert dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Return)) and played == [4]
    assert dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Enter, QtCore.Qt.KeypadModifier)) and played == [4, 4]
    dlg.go(0)
    dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Left))
    assert dlg.i == 0                                           # před první větou už nic není
    size = dlg.font_size                                        # + / − = větší / menší písmo
    assert dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Plus)) and dlg.font_size == size + 2
    assert dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Minus, QtCore.Qt.KeypadModifier)) and dlg.font_size == size
    assert dlg.zoom.value() == size
    focus = QtWidgets.QApplication.focusWidget
    monkeypatch.setattr(QtWidgets.QApplication, "focusWidget", staticmethod(lambda: dlg.name.lineEdit()))
    assert not dlg.eventFilter(dlg.name, key(QtCore.Qt.Key_Left)) and dlg.i == 0  # v názvu hlasu šipky posouvají kurzor
    monkeypatch.setattr(QtWidgets.QApplication, "focusWidget", focus)
    # LED mikrofonu Maono: jen s mikrofonem; nenahrávám = zhasnuto, nahrávám = červená, přehrávám = zelená
    import mic_led
    shown = []

    class FakeLed:
        def __init__(self):
            pass

        def show_color(self, name):
            shown.append(name)

        def close(self):
            shown.append("close")

    monkeypatch.setattr(mic_led, "MicLed", FakeLed)
    assert dlg.led_box.isHidden() and dlg.b_led.isHidden()
    dlg.led_cfg = dict(mic_led.DEFAULTS)
    dlg._mic_found()
    assert not dlg.led_box.isHidden() and shown == ["off"]
    dlg.rec = object()
    dlg.set_state("rec", "1 s")
    dlg.set_state("rec", "2 s")
    assert shown == ["off", "red"]                              # barva jen při změně
    assert dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Up)) and dlg.led_cfg["rec"] == "orange"   # ↑ = další barva
    assert shown[-1] == "orange" and "nahrávám: oranžová" in dlg.quality.text()
    dlg.eventFilter(dlg.norm, key(QtCore.Qt.Key_Down))
    assert dlg.led_cfg["rec"] == "red" and mic_led.load_settings(dlg.LED_FILE())["rec"] == "red"
    dlg.rec = None
    dlg.set_state("saved")
    assert shown[-1] == "off"
    dlg.playing = True                                          # přehrávání
    dlg._led_show()
    assert shown[-1] == "green"
    dlg.playing = False
    dlg._led_show()
    QtCore.QTimer.singleShot(0, lambda: (dlg._led_dialog.findChildren(QtWidgets.QComboBox)[0].setCurrentIndex(
        mic_led.ORDER.index("blue")), dlg._led_dialog.accept()))
    dlg.led_colors()                                            # Barvy…: nenahrávám = modrá
    assert dlg.led_cfg["idle"] == "blue" and shown[-1] == "blue"
    dlg._mute_changed(True)                                     # tlačítko mute na mikrofonu
    assert "ZTLUMENO" in dlg.state.text() and "ztlumený" in dlg.quality.text()
    dlg._mute_changed(False)
    assert "ZTLUMENO" not in dlg.state.text() and "zase nahrává" in dlg.quality.text()
    monkeypatch.setattr(dlg, "toggle", StudioDialog.toggle.__get__(dlg))  # zpět skutečné toggle (výše podvržené)
    dlg.led_cfg["mute_rec"] = True                              # tlačítko mute = mezerník
    dlg._mute_changed(False)
    assert dlg.rec is None                                      # bez změny stavu se nic neděje
    dlg._mute_changed(True)
    assert dlg.rec is None and "odtlumením" in dlg.quality.text()
    dlg._mute_changed(False)                                    # odtlumit = nahrávat
    assert dlg.rec is not None and "NAHRÁVÁM" in dlg.state.text()
    dlg._mute_changed(True)                                     # ztlumit = stop a uložit
    assert dlg.rec is None and "Nahrát" in dlg.b_rec.text()
    QtCore.QTimer.singleShot(0, lambda: (dlg._led_mute_rec.setChecked(False), dlg._led_dialog.accept()))
    dlg.led_colors()
    assert mic_led.load_settings(dlg.LED_FILE())["mute_rec"] is False
    dlg._mute_changed(False)
    dlg.led_box.setChecked(False)                               # vypnout = vrátit původní světlo
    assert shown[-1] == "close" and dlg.led is None and mic_led.load_settings(dlg.LED_FILE())["enabled"] is False
    mic_led.save_settings(dlg.LED_FILE(), mic_led.DEFAULTS)
    dlg.reject()


def test_settings_fill_scheme_and_google_client_id(qapp, monkeypatch):
    import qt_main
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    f = win.settings.fields
    dav, cid, sec = f["webdav"]["url"], f["gdrive"]["client_id"], f["gdrive"]["client_secret"]
    dav.setText("192.168.1.20:5005/home")
    dav.editingFinished.emit()
    assert dav.text() == "http://192.168.1.20:5005/home"
    cid.setText("123456789012-abcdefghijklmnopqrstuvwxyz012345")
    cid.editingFinished.emit()
    assert cid.text().endswith(".apps.googleusercontent.com")
    texts = [w.text() for w in win.settings.findChildren(QtWidgets.QLabel)]
    assert not any("pomlčkou" in t or "Konec ID" in t for t in texts)
    cid.setText("123456789012-abcdefghijklmnopqrstuvwxyz0123" + ".apps.googleuser" + "content.com")
    assert any("chybí 2 znaky" in w.text() for w in win.settings.findChildren(QtWidgets.QLabel))
    sec.setText("GOCSPX-abc")
    assert any("chybí 25 znaků" in w.text() for w in win.settings.findChildren(QtWidgets.QLabel))
    f["openai"]["url"].setText("openrouter.ai/api/v1")  # bez opuštění pole – doplní se při uložení
    win.settings.collect()
    assert win.cfg["engines"]["openai"]["url"] == "https://openrouter.ai/api/v1"
    batch = f["ollama"]["batch"]                                    # Ollama: velikost dávky překladu
    assert isinstance(batch, QtWidgets.QComboBox) and batch.currentData() == "auto"
    batch.setCurrentIndex(batch.findData("1000"))
    win.settings.collect()
    assert win.cfg["engines"]["ollama"]["batch"] == "1000"
    win.close()


def test_transfer_to_phone_qr(qapp, monkeypatch):
    import qt_main
    import settings_transfer
    from PySide6 import QtWidgets
    from qt_cloud import TransferDialog
    win = qt_main.MainWindow()
    f = win.settings.fields
    f["webdav"]["url"].setText("192.168.1.20:5005/home")
    f["webdav"]["user"].setText("jan")
    win.settings.collect()
    d = TransferDialog(win.cfg, win)
    data = settings_transfer.decode(d.link)
    assert data["w"]["u"] == "http://192.168.1.20:5005/home" and data["w"]["n"] == "jan"
    assert not d.qr.pixmap().isNull() and d.qr.pixmap().width() >= 300
    assert any("Synology" in w.text() for w in d.findChildren(QtWidgets.QLabel))
    d.close()
    win.cfg["engines"]["webdav"] = {}
    win.cfg["engines"]["gdrive"] = {}
    shown = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: shown.append(a[2]))
    from qt_cloud import show_transfer
    assert show_transfer(win.cfg, win) is False and "Nejdřív nastavte" in shown[0]
    win.close()


def test_settings_pages_per_chapter(qapp, monkeypatch):
    import ebook
    import qt_main
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    st = win.settings
    assert not st.page_chapters.isChecked() and not st.pages_per_chapter.isEnabled()  # výchozí: nedělit
    assert ebook.PAGES_PER_CHAPTER == 0
    st.page_chapters.setChecked(True)
    assert st.pages_per_chapter.isEnabled()
    st.pages_per_chapter.setValue(10)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    st.save()
    assert win.cfg["pages_per_chapter"] == 10 and ebook.PAGES_PER_CHAPTER == 10
    win2 = qt_main.MainWindow()
    assert win2.settings.page_chapters.isChecked() and win2.settings.pages_per_chapter.value() == 10
    win2.settings.page_chapters.setChecked(False)
    win2.settings.save()
    assert win2.cfg["pages_per_chapter"] == 0 and ebook.PAGES_PER_CHAPTER == 0
    win.close()
    win2.close()


def test_eta_text():
    from qt_main import WorkPanel

    assert WorkPanel.eta_text(10, 0.5) == ""          # příliš brzy
    assert WorkPanel.eta_text(100, 0.01) == ""        # málo hotovo
    assert WorkPanel.eta_text(60, 0.5) == "zbývá asi 1 min"
    assert WorkPanel.eta_text(30, 0.9) == "zbývá méně než minuta"
    assert WorkPanel.eta_text(600, 0.1) == "zbývá asi 1 h 30 min"


def test_book_model_row_follows_service(qapp):
    import qt_main

    win = qt_main.MainWindow()
    b = win.book
    b.service.setCurrentIndex(b.service.findData("claude"))
    assert b.model_label.text() == "Model Claude:" and b.model_stack.currentWidget() is b.model
    b.service.setCurrentIndex(b.service.findData("ollama"))
    assert b.model_label.text() == "Model Ollama:" and b.model_stack.currentWidget() is b.omodel
    assert b.omodel.currentData() == qt_main.OllamaEngine.DEFAULT_MODEL
    assert b.omodel.currentText().startswith("⬇ ")                          # jako v Nastavení
    b.omodel.setCurrentText("gemma3:4b")                                   # vlastní název jde napsat
    b.on_other_model()
    assert win.cfg["engines"]["ollama"]["model"] == "gemma3:4b"
    assert win.settings.fields["ollama"]["model"].text() == "gemma3:4b"   # Nastavení ukazuje totéž
    assert "gemma3:4b" in b.svc_status.text()
    b.service.setCurrentIndex(b.service.findData("gemini"))
    assert b.model_label.text() == "Model Gemini:" and b.omodel.currentText() == qt_main.GeminiEngine.DEFAULT_MODEL


def test_open_document_as_book_description(qapp, tmp_path, monkeypatch):
    """Otevřít → „Jako popis knihy“: text jde do Popisu knihy (zadání), osnova se vyprázdní."""
    import time

    import book_import
    import qt_main
    from PySide6 import QtWidgets

    src = tmp_path / "zadani.txt"
    src.write_text("Drak Kazimír hledá ztracený poklad.\n\n1. Začátek\n\nKniha pro děti, veselý konec.",
                   encoding="cp1250")
    assert book_import.looks_like_description(src)
    win = qt_main.MainWindow()
    b = win.book
    b.outline.setPlainText("STARÁ OSNOVA")
    b.cats["genre"].setCurrentText("Pohádka")
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    monkeypatch.setattr(b, "choose_open_kind", lambda f: "desc")
    assert b.load_path(str(src))
    for _ in range(300):
        qapp.processEvents()
        if b.desc.toPlainText():
            break
        time.sleep(0.02)
    assert b.desc.toPlainText().startswith("Drak Kazimír") and "veselý konec" in b.desc.toPlainText()
    assert not b.outline.toPlainText() and b.project is None and b.path is None
    assert b.cats["genre"].currentText() == "Pohádka"          # žánr zůstal – stejné zadání, jiný model
    win.close()


def test_description_from_docx(tmp_path):
    import book_import

    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": f"Text kapitoly {i}.", "summary": ""} for i in range(3)]}
    src = tmp_path / "zadani.docx"
    bw.build_docx(proj, src)
    text = book_import.description_from_file(src)
    assert "Text kapitoly 0." in text and "Text kapitoly 2." in text and "Bouře" in text


def test_audiobook_dialog_cast_with_ai(qapp, tmp_path, monkeypatch):
    """Audiokniha → Postavy jinými hlasy: postavy z osnovy, AI určí mluvčí, MP3 namluví více hlasů."""
    import audiobook as ab
    import cast as cs
    from qt_audiobook import AudiobookDialog
    from qt_editor import BookEditor

    pytest.importorskip("lameenc")
    import test_audiobook as ta

    used = []

    def fake_synth(voice, rate=1.0, engines=None):
        inner = ta.tone_synth([])
        return lambda text, out: (used.append(voice), inner(text, out))

    monkeypatch.setattr(ab, "make_synth", fake_synth)
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "Bylo ráno.\n\n– Kam jdeš? – zeptala se Rozárka.\n\n– Domů.", "summary": ""}]}
    proj["outline"]["chapters"] = proj["outline"]["chapters"][:1]
    proj["outline"]["characters"] = [{"name": "Rozárka", "description": "statečná dívka"},
                                     {"name": "Kazimír", "description": "malý drak"}]
    p = tmp_path / "d.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    dlg = AudiobookDialog(ed)
    names = [dlg.table.item(r, 0).text() for r in range(dlg.table.rowCount())]
    assert set(names) == {"Rozárka", "Kazimír"}                       # postavy z osnovy
    assert not dlg.cast_box.isChecked()
    monkeypatch.setattr(dlg, "_ai_complete", lambda: (lambda system, user, schema, max_tokens: {
        "lines": [{"id": "1:0", "speaker": "Rozárka", "gender": "f"}, {"id": "2:0", "speaker": "Kazimír", "gender": "m"}]}))
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    dlg.ai_cast()
    for _ in range(300):
        qapp.processEvents()
        if not dlg.busy:
            break
        QtCore.QThread.msleep(10)
    assert dlg.cast_box.isChecked() and ed.project["audio_cast"]["ai"]["0"]["map"] == {"1:0": "Rozárka", "2:0": "Kazimír"}
    assert "Kapitol s mluvčími od AI: 1" in dlg.cast_info.text()
    dlg.voice_buttons["jirka"].setChecked(True)
    dlg.male.setCurrentIndex(dlg.male.findData("antonin"))
    dlg.female.setCurrentIndex(dlg.female.findData("vlasta"))
    dlg.start()
    for _ in range(300):
        qapp.processEvents()
        if not dlg.busy:
            break
        QtCore.QThread.msleep(10)
    assert len(dlg.files) == 1 and {"jirka", "vlasta", "antonin"} <= set(used)
    assert cs.state(ed.project)["enabled"] and ed.app_cfg["audiobook_male"] == "antonin"
    ed.dirty = False
    ed.close()


def test_film_page_scenes_and_video(qapp, tmp_path, monkeypatch):
    """Levý panel → Média → Obrázkový film: scény z obrázků knihy v okně knihy, změna obrázku, výroba videa."""
    import shutil

    import audiobook as ab
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    monkeypatch.setattr(ab, "make_synth", lambda v, rate=1.0, engines=None: tf.silent_synth)
    win = qt_main.MainWindow()
    win.nav.setCurrentRow(win.FILM_ROW)
    page = win.film_page
    assert not page.body.isEnabled()                                # bez knihy nic
    proj, a, b = tf.book()
    proj.update({"language": "čeština", "words": 1000})
    path = tmp_path / "f.kniha.json"
    bw.save_project(path, proj)
    ed = BookEditor(proj, path, None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.FILM_ROW)
    assert page.body.isEnabled() and page.scene_list.count() == 3
    assert "titulní karta" in page.scene_list.item(0).text()
    page._set_image(0, b)
    assert ed.project["film"]["scenes"]["0"]["list"][0]["image"] == b and ed.dirty
    page.undo()                                                     # ↶ Zpět
    assert ed.project["film"]["scenes"]["0"]["list"][0]["image"] is None and not page.b_undo.isEnabled()
    page.scene_list.setCurrentRow(1)
    assert "Druhý odstavec" in page.scene_info.toPlainText() and page.prompt_edit.toPlainText() == ""
    page.prompt_edit.setPlainText("vlastní popis")                  # popis se píše rovnou do pole
    assert ed.project["film"]["scenes"]["0"]["list"][1]["prompt"] == "vlastní popis"
    page.scene_list.setCurrentRow(2)
    assert page.prompt_edit.isEnabled() and page.prompt_edit.toPlainText() == ""   # další scéna: pole je aktivní
    page.scene_list.setCurrentRow(1)
    assert page.prompt_edit.toPlainText() == "vlastní popis"
    page.prompt_edit.clear()
    assert "prompt" not in ed.project["film"]["scenes"]["0"]["list"][1]

    def fill_prompt():                                              # ✏ Popis…: vložit text z knihy a uložit
        dlg = page._prompt_dialog
        buttons = {b.text(): b for b in dlg.findChildren(QtWidgets.QPushButton)}
        assert "Druhý odstavec" in dlg.findChildren(QtWidgets.QPlainTextEdit)[0].toPlainText()
        buttons["📋 Vložit text z knihy"].click()
        buttons["Uložit"].click()

    QtCore.QTimer.singleShot(0, fill_prompt)
    page.edit_prompt()
    sc = ed.project["film"]["scenes"]["0"]["list"][1]
    assert sc["prompt"].startswith("Druhý odstavec") and sc["prompt_for"] == page._prompt_kind()
    assert page.prompt_edit.toPlainText().startswith("Druhý odstavec")
    page.scene_list.setCurrentRow(0)
    page._set_image(0, b)
    page.remove_scene()                                             # první scénu odebrat nejde
    page.scene_list.setCurrentRow(2)
    page.remove_scene()
    assert page.scene_list.count() == 2
    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: (asked.append(a[2]),
                                                                           QtWidgets.QMessageBox.Yes)[1])
    page.reset_scenes()
    assert page.scene_list.count() == 3 and asked and "popisy" in asked[0]      # popis od AI se ztratí → zeptá se
    page.scene_count.setValue(2)                                     # pevný počet scén
    page.reset_scenes()
    assert page.scene_list.count() == 2 and win.cfg["film_scene_count"] == 2
    page.scene_count.setValue(0)
    page.reset_scenes()
    assert page.scene_list.count() == 3
    assert page._draw_context(0) == "" and "Druhý odstavec" in page._draw_context(2)   # děj předchozí scény pro AI
    page.choose_model(str(tmp_path / "DreamShaper_8.safetensors"))  # 🧩 Model…: vlastní model Stable Diffusion
    assert win.cfg["sd_model"].endswith("DreamShaper_8.safetensors") and "DreamShaper_8" in page.b_model.toolTip()
    page.choose_model("")
    assert "sd_model" not in win.cfg and "sd-turbo" in page.b_model.toolTip()
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("gemini"))
    assert page.b_model.isHidden()                                 # Gemini model ze souboru nebere
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-gpu"))
    assert not page.b_model.isHidden()
    if not shutil.which("ffmpeg"):
        return
    monkeypatch.setattr(ed, "export_dir", lambda: tmp_path)
    monkeypatch.setitem(film_sizes := __import__("film").SIZES, "720p", (320, 180))
    page.start()
    for _ in range(1000):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    assert "✓ Hotovo: 1 videí" in page.log.toPlainText(), page.log.toPlainText()
    assert (tmp_path / "Zkušební kniha – film" / "01 Začátek.mp4").is_file() and film_sizes
    ed.dirty = False
    win.close()


def test_film_page_draws_missing_pictures(qapp, tmp_path, monkeypatch):
    """Média → Obrázkový film → 🖌 Nakreslit chybějící: AI napíše popis, Stable Diffusion / Gemini nakreslí, obrázek do scény."""
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, a, b = tf.book()
    proj.update({"language": "čeština", "words": 1000})
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.FILM_ROW)
    page = win.film_page
    drawn = []
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log=None, cancel=None: (
        drawn.append((prompt, engine)), (tf._img((0, 200, 0), (96, 54)), "jpg"))[1])
    monkeypatch.setattr(page, "_confirm_downloads", lambda engine: True)
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: {"prompt": "a forest"}))
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-cpu"))
    page.style.setCurrentText("Komiks")
    assert page.prompt_service.isVisibleTo(page.ribbon.widget(1))
    page.draw_scenes(all_missing=True)
    for _ in range(500):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert drawn == [("a forest, comic book art, bold ink outlines, flat vivid colors, dynamic composition", "sd-cpu")]
    sc = ed.project["film"]["scenes"]["0"]["list"][0]
    assert sc["image"] not in (a, b) and sc["image"] in ed.project["images"] and sc["prompt_for"] == "sd"
    assert sc.get("prompt_ai")
    seen = []                                                       # vlastní popis = přání + děj z knihy
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: (
        seen.append(u), {"prompt": "a girl with a lantern"})[1]))
    page.scene_list.setCurrentRow(0)
    page.prompt_edit.setPlainText("dívka s lucernou")
    assert not sc.get("prompt_ai")
    page.draw_scenes(all_missing=False)
    for _ in range(500):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert "dívka s lucernou" in seen[-1] and "CURRENT scene text" in seen[-1]
    assert drawn[-1][0].startswith("a girl with a lantern, comic book art")
    assert sc["prompt"] == "dívka s lucernou" and not sc.get("prompt_ai")   # přání zůstalo v poli
    assert "podle vašeho přání" in page.log.toPlainText()
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: {"prompt": "a forest"}))
    n_images = len(ed.project["images"])
    closer = QtCore.QTimer()                                        # 🧪 Vyzkoušet: zkušební obrázek v okně
    closer.timeout.connect(lambda: getattr(page, "_test_dialog", None) and page._test_dialog.accept())
    closer.start(20)
    page.test_draw()
    for _ in range(500):
        qapp.processEvents()
        if not page.busy and getattr(page, "_test_dialog", None):
            break
        QtCore.QThread.msleep(10)
    closer.stop()
    assert drawn[-1] == (page.TEST_PROMPT, "sd-cpu") and "Kreslení funguje" in page.log.toPlainText()
    assert len(ed.project["images"]) == n_images                    # do knihy se nic nepřidalo
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("gemini"))   # Gemini: popis z českého textu
    assert page.prompt_service.isVisibleTo(page.ribbon.widget(1))                    # AI píše i hromadné popisy
    page.scene_list.setCurrentRow(1)
    page.draw_scenes(all_missing=False)
    for _ in range(500):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    assert drawn[-1][1] == "gemini" and "Druhý odstavec" in drawn[-1][0]
    for f in ("image", "prompt", "prompt_for", "prompt_ai"):        # 2. scéna bez obrázku i popisu
        page.scenes[1].pop(f, None)
    page.scenes[0].pop("image", None)                               # 1. scéna: jen vlastní popis
    third = dict(page.scenes[2])                                    # 3. scéna: obrázek už má
    page.describe_all()                                             # 🤖 Napsat popisy celé kapitoly
    for _ in range(500):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    # vlastní popis („dívka s lucernou“, psaný u Stable Diffusion) platí i pro Gemini a AI ho nepřepíše
    assert page.scenes[0]["prompt"] == "dívka s lucernou" and not page.scenes[0].get("prompt_ai")
    assert page.scenes[1].get("prompt_for") == "gemini" and page.scenes[1].get("prompt_ai")
    assert page.scenes[2] == third and third.get("image")                          # s obrázkem se přeskočí
    assert "Přeskakuji 2" in page.log.toPlainText()
    page.scene_list.setCurrentRow(0)
    assert page.prompt_edit.toPlainText() == "dívka s lucernou"
    assert win.cfg["draw_engine"] == "gemini" and win.cfg["draw_style"] == "Komiks"
    ed.dirty = False
    win.close()


def test_media_page_audiobook_edit_and_export(qapp, tmp_path, monkeypatch):
    """Levý panel → Média → Audiokniha: hotovou audioknihu otevřít, přejmenovat, přeuspořádat a uložit jinak."""
    import shutil

    import qt_main
    import test_media as tm

    folder = tm.audiobook_folder(tmp_path)
    win = qt_main.MainWindow()
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page
    assert [page.tabs.tabText(i) for i in range(page.tabs.count())] == [
        "🎧 Audiokniha", "🎬 Obrázkový film", "✂ Hotový film", "💬 Komiks"]
    assert not page.b_audio.isEnabled()                                    # bez knihy v okně knihy
    panel = page.audio_panel
    panel.load(folder)
    assert panel.table.rowCount() == 2 and panel.book.text() == "Zkušební kniha" and panel.cover
    panel.table.item(0, 1).setText("Úvod")                                 # přejmenovat dvojklikem
    panel.table.selectRow(1)
    panel.move(-1)
    assert [t.title for t in panel.tracks] == ["Druhá", "Úvod"]

    def wait():
        for _ in range(1500):
            qapp.processEvents()
            if not panel.busy:
                break
            QtCore.QThread.msleep(10)
        qapp.processEvents()

    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    sb = panel.soundbox                                                   # 🔉 zvuky na pozadí audioknihy
    panel.table.selectRow(1)
    sb.fill_library()
    sb.sound.setCurrentIndex(sb.sound.findData("kroky"))
    sb.start.setValue(0.2)
    sb.add()
    assert sb.list.count() == 1 and panel.sound_items == {"01 Začátek.mp3": sb.items()}
    panel.table.selectRow(0)
    assert sb.list.count() == 0
    panel.save_changes()
    wait()
    assert sorted(p.name for p in folder.glob("*.mp3")) == ["01 Druhá.mp3", "02 Úvod.mp3"]
    import video_edit as ve

    assert ve.load_edits(folder)[0]["02 Úvod.mp3"]["sounds"][0]["key"] == "kroky"   # i po přejmenování
    assert not sb.b_own.isVisible() and sb.sound.findData("own:x") < 0 and not sb.music_opts()  # jen vestavěné
    import sounds

    class FakeEd:
        project = {"language": "čeština", "service": "gemini", "outline": {"chapters": [{"title": "Druhá"},
                                                                                       {"title": "Úvod"}]},
                   "chapters": [{"text": "Pršelo.\n\nKonec."}, {"text": "Ticho."}]}

        def store_current(self):
            pass

    monkeypatch.setattr(win, "editor", FakeEd(), raising=False)
    monkeypatch.setattr(bw, "make_backend", lambda *a, **k: object())
    monkeypatch.setattr(sounds, "suggest", lambda b, title, paras, sec, lang: [
        {"key": "dest", "start": 0, "dur": 2, "vol": 20, "ai": True}] if "Pršelo." in paras else [])
    panel.table.selectRow(1)
    panel.suggest_sounds(True)
    wait()
    assert [it["key"] for it in panel.sound_items["01 Druhá.mp3"]] == ["dest"]
    assert [it["key"] for it in panel.sound_items["02 Úvod.mp3"]] == ["kroky"]    # ruční zvuk zůstal
    monkeypatch.setattr(win, "editor", None, raising=False)
    if not shutil.which("ffmpeg"):
        return
    monkeypatch.setattr("film.ffmpeg_exe", lambda: shutil.which("ffmpeg"))
    panel.fmt.setCurrentIndex(panel.fmt.findData("m4b"))
    assert panel.single.isChecked() and not panel.single.isEnabled()
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path / "ven"))
    (tmp_path / "ven").mkdir()
    panel.export()
    wait()
    assert (tmp_path / "ven" / "Zkušební kniha – M4B" / "Zkušební kniha.m4b").is_file(), panel.log.toPlainText()
    assert "🔉" in panel.log.toPlainText()
    win.close()


def test_media_page_video_editing(qapp, tmp_path, monkeypatch):
    """Média → Hotový film: střih a úpravy kapitoly, jazyková stopa, uložení změn i upraveného filmu."""
    import shutil

    import qt_main
    import test_video_edit as tv
    import video_edit as ve

    if not shutil.which("ffmpeg"):
        pytest.skip("chybí FFmpeg")
    monkeypatch.setattr("film.ffmpeg_exe", lambda: shutil.which("ffmpeg"))
    cz, en = tv.film_folders(tmp_path)
    win = qt_main.MainWindow()
    panel = win.media_page.video_panel
    panel.load(cz)
    from PySide6 import QtTest

    box = panel.editbox
    tl = box.timeline
    panel.table.selectRow(0)
    box.set_chapter(0, transition="wipeleft")
    box.set_chapter(0, filter="vintage")
    monkeypatch.setattr(QtWidgets.QInputDialog, "getMultiLineText", lambda *a, **k: ("Úvod", True))
    assert box.ask_text_box(0, 0.0, 3.0)
    assert panel.table.item(0, 4).text() == "🎨 ▭ ⇢"
    box.apply_to_all(0)
    assert box.edit_for(panel.tracks[1]).filter == "vintage"
    box.undo()
    assert box.edit_for(panel.tracks[1]).filter == "none"
    box.apply_to_all(0)
    # myší: tažení po obraze 1. kapitoly označí úsek, Delete ho vystřihne
    tl.resize(800, tl.height())
    y = tl.RULER + 10
    QtTest.QTest.mousePress(tl, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(int(tl.x_of(0, 1.0)), y))
    QtTest.QTest.mouseMove(tl, QtCore.QPoint(int(tl.x_of(0, 2.0)), y))
    QtTest.QTest.mouseRelease(tl, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, QtCore.QPoint(int(tl.x_of(0, 2.0)), y))
    assert tl.selection and tl.selection[0] == 0 and abs(tl.selection[2] - tl.selection[1] - 1.0) < 0.1
    QtTest.QTest.keyClick(tl, QtCore.Qt.Key_Delete)
    assert len(box.edit_for(panel.tracks[0]).cuts) == 1 and "✂" in panel.table.item(0, 4).text()
    # pravé tlačítko ve vystřiženém místě nabídne vrácení, v obraze titulky, políčka, zvuky, přechod a filtr
    m = tl.menu_at(QtCore.QPoint(int(tl.x_of(0, 1.5)), y))
    texts = [a.text() for a in m.actions()]
    assert any("Vrátit" in t for t in texts) and any("titulek" in t for t in texts)
    assert any("Přechod" in t for t in texts) and any("Filtr" in t for t in texts)
    m = tl.menu_at(QtCore.QPoint(int(tl.x_of(0, 3.0)), y))
    next(a for a in m.actions() if "titulek" in a.text()).trigger()          # titulek „Úvod“ od 3 s
    assert abs(box.edit_for(panel.tracks[0]).subs[0]["start"] - 3.0) < 0.1
    box.frame.resize(320, 200)
    box.frame.update()
    tl.grab()
    box.frame.grab()                                                          # kreslení bez chyb
    # políčko v obraze: posun myší
    tl.set_playhead(0, 1.0)
    b0 = dict(box.edit_for(panel.tracks[0]).boxes[0])
    r = box.frame.box_rect(b0).center().toPoint()
    QtTest.QTest.mousePress(box.frame, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, r)
    QtTest.QTest.mouseMove(box.frame, r + QtCore.QPoint(0, -30))
    QtTest.QTest.mouseRelease(box.frame, QtCore.Qt.LeftButton, QtCore.Qt.NoModifier, r + QtCore.QPoint(0, -30))
    assert box.edit_for(panel.tracks[0]).boxes[0]["y"] < b0["y"]
    assert box.edit_for(panel.tracks[1]).summary() == "🎨"                  # poslední kapitola: bez přechodu
    assert box.add_language(en, "eng") and len(box.langs) == 1
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    m = tl.menu_at(QtCore.QPoint(int(tl.x_of(0, 0.2)), y))
    snd = next(a for a in m.actions() if a.menu() and "zvuk" in a.text()).menu()
    next(a for a in snd.actions() if a.data() is None and "Déšť" in a.text()).trigger()   # 🔉 déšť od začátku
    assert box.edit_for(panel.tracks[0]).sounds[0]["key"] == "dest"
    m = tl.menu_at(QtCore.QPoint(int(tl.x_of(0, 0.2)), tl.lane_y("sounds") + 5))      # zvuk na své stopě
    assert any("Poslech" in a.text() for a in m.actions())
    m = tl.menu_at(QtCore.QPoint(int(tl.x_of(0, 3.0)), y))
    whole = next(a for a in m.actions() if a.menu() and "Celý film" in a.text()).menu()
    music = next(a for a in whole.actions() if a.menu() and "Hudba" in a.text()).menu()
    next(a for a in music.actions() if "Vítr" in a.text()).trigger()
    fade = next(a for a in whole.actions() if "černé" in a.text())
    fade.trigger()
    assert box.fade_ends and "Vítr" in box.film_label.text() and "Angličtina" in box.film_label.text()
    rm = next(a for a in whole.actions() if a.menu() and "Odebrat" in a.text()).menu()
    assert len(rm.actions()) == 1
    assert panel.table.item(0, 4).text() == "✂ 🎨 ▭ 💬 🔉 ⇢"
    assert ve.load_edits(cz)[2]["music"] == "vitr" and box.music_kw()["music_vol"] == 15
    assert ve.load_edits(cz)[0]["01 Začátek.mp4"]["boxes"][0]["text"] == "Úvod"

    def wait():
        for _ in range(3000):
            qapp.processEvents()
            if not panel.busy:
                break
            QtCore.QThread.msleep(10)
        qapp.processEvents()

    panel.table.item(0, 1).setText("Úvod filmu")                               # přejmenování → úpravy jdou s ním
    panel.save_changes()
    wait()
    assert "01 Úvod filmu.mp4" in ve.load_edits(cz)[0]
    assert panel.editbox.edit_for(panel.tracks[0]).boxes[0]["text"] == "Úvod" and panel.editbox.langs
    box.open_preview = False
    box.preview()
    wait()
    assert Path(box.preview_path).is_file(), panel.log.toPlainText()
    panel.single.setChecked(True)
    panel.fmt.setCurrentIndex(panel.fmt.findData("mkv"))
    monkeypatch.setattr(QtWidgets.QFileDialog, "getExistingDirectory", lambda *a, **k: str(tmp_path / "ven"))
    (tmp_path / "ven").mkdir()
    panel.export()
    wait()
    out = next((tmp_path / "ven").rglob("*.mkv"), None)
    assert out is not None, panel.log.toPlainText()
    text = tv.info(out)
    assert "(eng): Audio" in text and text.count("Chapter #") == 2
    win.close()


def test_comic_page_script_pictures_and_export(qapp, tmp_path, monkeypatch):
    """Média → Komiks: panely z textu, úprava bublin, fotky ze složky, uložení PDF a scény filmu z obrázků."""
    import comic
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, a, b = tf.book()
    proj.update({"language": "čeština", "words": 1000})
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    assert page.body.isEnabled() and page.panel_list.count() >= 1
    page.panel_list.setCurrentRow(0)
    page.text.setPlainText("Vypravěč: Ráno ve městě.\nPetr: Ahoj!")
    saved = ed.project["comic"]["chapters"]["0"]["panels"][0]
    assert saved["caption"] == "Ráno ve městě." and saved["bubbles"] == [{"who": "Petr", "text": "Ahoj!"}]
    page.add_panel()
    assert page.panel_list.count() == len(page.panels) and page.panel_list.currentRow() == 1
    page.prompt_edit.setPlainText("hrad v mlze")                    # popis obrázku rovnou u panelu
    assert page.panels[1]["prompt"] == "hrad v mlze" and page.panels[1]["prompt_for"] == page._prompt_kind()
    page.panel_list.setCurrentRow(0)
    assert page.prompt_edit.isEnabled() and page.prompt_edit.toPlainText() == ""
    page.panel_list.setCurrentRow(1)
    assert page.prompt_edit.toPlainText() == "hrad v mlze"
    ed.project["outline"]["synopsis"] = "Horská vesnice v zimě."    # 🌍 prostředí ze shrnutí osnovy
    page.panel_list.setCurrentRow(0)
    page.panel_list.setCurrentRow(1)
    assert page.setting_edit.toPlainText() == "Horská vesnice v zimě." and not page.b_setting.isEnabled()
    page.setting_edit.setPlainText("Horská vesnice v zimě. Večer, lucerny.")
    assert ed.project["picture_setting"].endswith("lucerny.") and page.b_setting.isEnabled()
    page.setting_from_outline()
    assert "picture_setting" not in ed.project and page.setting_edit.toPlainText() == "Horská vesnice v zimě."
    monkeypatch.setattr(page, "_ai_complete", lambda: lambda system, user, schema, mt: {"setting": "Hrad v mlze."})
    page.setting_from_book()                                        # 🤖 Z knihy
    for _ in range(300):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    assert ed.project["picture_setting"] == "Hrad v mlze." and page.setting_edit.toPlainText() == "Hrad v mlze."
    page.setting_from_outline()
    sd = page.draw_engine.currentIndex()
    page.panels[0].update(prompt="a castle, comic book art, bold ink outlines", prompt_for="sd", prompt_ai=True)
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("gemini"))
    assert page.prompt_edit.toPlainText() == "hrad v mlze"           # vlastní popis platí i pro Gemini
    page.panel_list.setCurrentRow(0)
    assert page.prompt_edit.toPlainText() == ""                     # zadání od AI pro SD ne – Gemini popíše děj
    page.draw_engine.setCurrentIndex(sd)
    assert page.prompt_edit.toPlainText().startswith("a castle")
    page.panels[0] = {k: v for k, v in page.panels[0].items() if not k.startswith("prompt")}
    page.panel_list.setCurrentRow(1)
    for _ in range(300):                                            # komiks se uloží sám (bez tlačítka Uložit)
        qapp.processEvents()
        if not ed.dirty:
            break
        QtCore.QThread.msleep(10)
    assert not ed.dirty and bw.load_project(ed.path)["comic"]["chapters"]["0"]["panels"][1]["prompt"] == "hrad v mlze"
    photos = tmp_path / "fotky"
    photos.mkdir()
    for n in ("1.jpg", "2.jpg"):
        (photos / n).write_bytes(tf._img((10, 200, 10), (300, 200)))
    monkeypatch.setattr(page, "choose_photos", lambda: sorted(photos.iterdir()))
    page.panel_list.setCurrentRow(0)
    page.photos_to_panels()
    assert all(p.get("image") for p in page.panels[:2]) and "2 fotek" in page.log.toPlainText()
    page.undo()                                                     # ↶ Zpět: fotky zase pryč
    n = len(page.panels)
    assert not any(p.get("image") for p in page.panels)
    page.undo()                                                     # i přidaný panel
    assert len(page.panels) == n - 1 and not page.b_undo.isEnabled()
    page.add_panel()
    assert ed.project["comic"]["chapters"]["0"]["panels"][0]["caption"] == "Ráno ve městě."
    page.panel_list.setCurrentRow(0)
    page.photos_to_panels()
    menu = page.context_menu(0)                                     # pravé tlačítko myši na panelu
    texts = [x.text() for x in menu.actions() if x.text()]
    assert "🗑 Odebrat obrázek" in texts and "↶ Zpět" in texts and texts[0] == "🖌 Nakreslit panel (AI)"
    assert any(t.startswith("🖌 Nakreslit všechny chybějící") for t in texts)
    page._set_image(0, None)                                        # pravé tlačítko → Odebrat obrázek
    assert not page.panels[0].get("image")
    page.undo()
    assert page.panels[0].get("image")
    page.move_panel(1)
    assert page.panel_list.currentRow() == 1
    for _ in range(6):                                              # víc panelů = víc stránek náhledu
        page.add_panel()
    seen = []

    def browse():                                                   # 👁 Náhled: listování ◀ ▶
        dlg = page._preview
        seen.append(dlg.where.text())
        assert not dlg.b_prev.isEnabled() and dlg.b_next.isEnabled()
        dlg.b_next.click()
        seen.append(dlg.where.text())
        assert dlg.b_prev.isEnabled()
        dlg.accept()

    page.panel_list.setCurrentRow(0)
    QtCore.QTimer.singleShot(0, browse)
    page.preview()
    assert "stránka 1 z 2" in seen[0] and "stránka 2 z 2" in seen[1]
    assert page.panel_list.currentRow() > 0                         # vybraný panel z poslední stránky
    moved = []
    page.to_film = lambda: moved.append(True)
    page.make_film_scenes()
    assert moved and ed.project["film"]["scenes"]["0"]["list"][0]["image"] == page.panels[0]["image"]
    monkeypatch.setattr(ed, "export_dir", lambda: tmp_path)
    monkeypatch.setattr(comic, "PAGE", (300, 424))
    page.fmt.setCurrentIndex(page.fmt.findData("pdf"))
    page.start()
    for _ in range(1000):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    assert "✓ Hotovo" in page.log.toPlainText(), page.log.toPlainText()
    assert (tmp_path / "Zkušební kniha – komiks.pdf").read_bytes().startswith(b"%PDF")
    ed.dirty = False
    win.close()


def test_film_from_audiobook_and_photos(qapp, tmp_path, monkeypatch):
    """Média → Obrázkový film → Film z hotové audioknihy a fotek (bez textu knihy)."""
    import shutil
    import subprocess

    import film
    import qt_main
    import test_film as tf

    if not shutil.which("ffmpeg"):
        pytest.skip("chybí FFmpeg")
    monkeypatch.setattr(film, "ffmpeg_exe", lambda: shutil.which("ffmpeg"))
    monkeypatch.setitem(film.SIZES, "720p", (320, 180))
    win = qt_main.MainWindow()
    box = win.film_page.photo_box
    assert not box.b_start.isEnabled()
    audio = tmp_path / "Moje audiokniha"
    audio.mkdir()
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=2", "-c:a", "libmp3lame",
                    str(audio / "01 Začátek.mp3")], check=True)
    pics = tmp_path / "fotky"
    pics.mkdir()
    (pics / "a.jpg").write_bytes(tf._img((200, 10, 10), (400, 300)))
    box.audio_dir = audio
    monkeypatch.setattr(box, "choose_photos", lambda: film.list_photos(pics))
    box.choose_pics()
    assert box.b_start.isEnabled() and "1 fotek" in box.info.text()
    loaded = []
    box.on_done = loaded.append
    box.start()
    for _ in range(1000):
        qapp.processEvents()
        if not box.busy:
            break
        QtCore.QThread.msleep(10)
    assert "✓ Hotovo: 1 videí" in box.log.toPlainText(), box.log.toPlainText()
    assert (tmp_path / "Moje audiokniha – film" / "01 Začátek.mp4").is_file() and loaded
    win.close()


def test_comic_list_keeps_scroll(qapp, tmp_path):
    """Pravé tlačítko ani vložení obrázku neposune seznam panelů – pod myší zůstane stejný panel."""
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    win.resize(1000, 560)
    win.show()
    proj, _a, b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    page.panels = [{"caption": f"Panel {i}", "bubbles": [], "image": None} for i in range(12)]
    page.fill(0)
    lst = page.panel_list
    lst.doItemsLayout()
    lst.verticalScrollBar().setValue(150)
    qapp.processEvents()
    pos = QtCore.QPoint(80, lst.viewport().height() - 8)
    k = lst.row(lst.itemAt(pos))
    page.context_menu = lambda _k: type("M", (), {"exec": lambda self, p: None})()
    page._context_menu(pos)
    assert lst.currentRow() == k and lst.verticalScrollBar().value() == 150
    page._set_image(k, b)
    qapp.processEvents()
    assert lst.verticalScrollBar().value() == 150 and lst.row(lst.itemAt(pos)) == k
    page.b_up.click()                                               # ⬆ posune panel o jedno místo, seznam stojí
    assert lst.currentRow() == k - 1 and page.panels[k - 1]["image"] == b and lst.verticalScrollBar().value() == 150
    lst.setCurrentRow(0)
    assert not page.b_up.isEnabled() and page.b_down.isEnabled()
    lst.setCurrentRow(len(page.panels) - 1)
    assert page.b_up.isEnabled() and not page.b_down.isEnabled()
    ed.dirty = False
    win.close()


def test_close_while_working_asks_and_stops_everything(qapp, monkeypatch):
    """Zavření programu během psaní knihy: zeptá se; po potvrzení zastaví práci a uvolní Ollamu."""
    import free_engines
    import qt_main

    w = qt_main.MainWindow()
    w.show()
    w.book.busy = True
    answers = [QtWidgets.QMessageBox.No, QtWidgets.QMessageBox.Yes]
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: answers.pop(0))
    unloaded = []
    monkeypatch.setattr(free_engines, "ollama_unload", lambda: unloaded.append(1))
    assert not w.close() and w.isVisible() and not w.book.cancel.is_set()   # „Ne“ = pracuje dál
    assert w.close() and w.book.cancel.is_set() and w.translate.cancel.is_set() and unloaded


def test_settings_stable_diffusion_box(qapp, monkeypatch, tmp_path):
    """Nastavení → Součásti → Stable Diffusion: stav, vlastní model, zkouška kreslení s výpisem grafické karty."""
    import image_ai
    import qt_main

    w = qt_main.MainWindow()
    box = w.settings.sd_box
    assert "nestaženo" in box.status.text() and "sd-turbo" in box.model_name.text()
    box.engine.setCurrentIndex(box.engine.findData("sd-cpu"))       # procesor – platí hned i v komiksu a filmu
    assert w.cfg["draw_engine"] == "sd-cpu" and w.media_page.comic.draw_engine.currentData() == "sd-cpu"
    w.media_page.film.draw_engine.setCurrentIndex(w.media_page.film.draw_engine.findData("sd-gpu"))
    assert box.engine.currentData() == "sd-gpu" and w.media_page.comic.draw_engine.currentData() == "sd-gpu"
    own = tmp_path / "dreamshaper_8.safetensors"
    own.write_bytes(b"x" * 1000)
    box.set_model(str(own))
    assert w.cfg["sd_model"] == str(own) and "dreamshaper_8" in box.status.text() and box.b_default.isEnabled()
    box.b_flux.click()                                              # ⚡ FLUX.1 schnell
    assert w.cfg["sd_model"] == image_ai.FLUX_KEY and "FLUX" in box.model_name.text()
    assert "staženo 0 ze 4" in box.status.text() and not box.b_flux.isEnabled()
    assert not box.lite.isHidden()
    box.lite.setChecked(True)                                       # úsporný textový kodér
    assert w.cfg["flux_lite"] is True and "úsporný" in box.status.text()
    box.lite.setChecked(False)
    assert w.cfg["flux_lite"] is False and "úsporný" not in box.status.text()
    assert not box.auto.isHidden() and box.auto.isChecked()
    box.auto.setChecked(False)
    assert w.cfg["flux_auto"] is False
    box.set_model(str(own))
    assert box.lite.isHidden() and box.auto.isHidden()

    exe = tmp_path / "sd-cli.exe"
    monkeypatch.setattr(image_ai, "sd_exe", lambda eng: exe)

    def fake_draw(prompt, engine, cfg, log, cancel):
        log("🖥 Stable Diffusion: grafická karta NVIDIA GeForce RTX 3050 – model 2,3 GB, 100 % v grafické kartě ✓")
        from PySide6 import QtCore, QtGui
        img = QtGui.QImage(8, 8, QtGui.QImage.Format_RGB32)
        buf = QtCore.QBuffer()
        buf.open(QtCore.QIODevice.WriteOnly)
        img.save(buf, "PNG")
        return bytes(buf.data()), ".png"

    monkeypatch.setattr(image_ai, "draw", fake_draw)
    box.test()
    import time
    for _ in range(100):
        qapp.processEvents()
        if getattr(box, "_test_dialog", None) is not None:
            break
        time.sleep(0.02)
    assert box._test_dialog is not None and not box.busy
    assert "RTX 3050" in box.progress.text() and "Kreslení funguje" in box.progress.text()
    box._test_dialog.reject()
    box.set_model("")
    assert "sd_model" not in w.cfg


def test_work_panel_gpu_indicator(qapp, monkeypatch):
    import gpu_monitor
    import qt_main

    monkeypatch.setattr(gpu_monitor, "status_line", lambda: "🦙 aya-expanse:8b 100 % GPU")
    p = qt_main.WorkPanel()
    p.set_busy(True)
    p._hw_tick()
    import time
    for _ in range(100):
        qapp.processEvents()
        if p.hw.text():
            break
        time.sleep(0.02)
    assert p.hw.text() == "🦙 aya-expanse:8b 100 % GPU" and not p.hw.isHidden()
    p.set_busy(False)
    assert p.hw.isHidden() and not p._hw_timer.isActive()


def test_story_check_dialog(qapp, tmp_path, monkeypatch):
    """Kniha → 🧭 Souvislost a děj: kontrola, tabulky rozporů, časové osy a postav, skok na citované místo."""
    from qt_editor import BookEditor
    from qt_storycheck import StoryCheckDialog

    import test_story_check as tsc

    monkeypatch.setattr(bw, "make_backend", lambda *a, **k: tsc.Fake())
    proj = tsc.project()
    proj["outline"]["characters"] = []
    p = tmp_path / "s.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    dlg = StoryCheckDialog(ed)
    assert dlg.issues.rowCount() == 0 and "nebyla" in dlg.status.text()
    dlg.run()
    for _ in range(300):
        qapp.processEvents()
        if not dlg.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert dlg.issues.rowCount() == 5 and dlg.timeline.rowCount() == 3 and dlg.people.rowCount() == 2
    assert dlg.timeline.item(0, 2).text() == "pondělí ráno" and dlg.people.item(0, 1).text() == "●"
    assert ed.project["story_map"]["threads"] and ed.dirty                           # uloží se s knihou
    dlg.store_in_book()                                                              # 💾 Uložit do knihy
    assert not ed.dirty and bw.load_project(p)["story_map"]["threads"] and "Uloženo" in dlg.status.text()
    dlg.go(dlg.issues, 0, 3)                                                         # skok na „hnědýma očima“
    assert ed.cur == 1 and ed.text.textCursor().selectedText() == "hnědýma očima"
    out = tmp_path / "prehled.html"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(out), ""))
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", lambda *a: True)
    dlg.save_report()
    assert "Časová osa" in out.read_text(encoding="utf-8")
    dlg.close()
    ed.dirty = False
    ed.close()


def test_picture_prompts_fall_back_to_ollama(qapp, monkeypatch):
    """Gemini omezí požadavky (HTTP 429) → další popisy obrázků napíše Ollama v počítači; bez Ollamy rada."""
    import free_engines as fe
    import qt_main

    win = qt_main.MainWindow()
    page = win.film_page
    calls = []

    def gemini(s, u, schema, m):
        calls.append("gemini")
        raise fe.RateLimited("Gemini: služba dočasně omezila počet požadavků (HTTP 429)")

    monkeypatch.setattr(fe, "ollama_models", lambda url: ["gemma3:4b"])
    monkeypatch.setattr(fe.OllamaEngine, "_complete_json",
                        lambda self, *a, **k: (calls.append(self.model), {"prompt": "a forest"})[1])
    fn = page._with_ollama_fallback(gemini)
    assert fn("s", "u", {}, 100) == {"prompt": "a forest"} and fn("s", "u", {}, 100) == {"prompt": "a forest"}
    assert calls == ["gemini", "gemma3:4b", "gemma3:4b"]                  # po přepnutí už jen Ollama
    qapp.processEvents()
    assert "Ollama v počítači (gemma3:4b)" in page.log.toPlainText()
    monkeypatch.setattr(fe, "ollama_models", lambda url: (_ for _ in ()).throw(fe.EngineError("neběží")))
    with pytest.raises(fe.RateLimited, match="Ollama"):
        page._with_ollama_fallback(gemini)("s", "u", {}, 100)
    win.close()


def test_draw_and_describe_continue_to_next_chapters(qapp, tmp_path, monkeypatch):
    """🖌 Nakreslit chybějící a 🤖 Napsat popisy v kapitolách od–do: pokračují samy další kapitolou (komiks i film)."""
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    proj.update({"language": "čeština", "words": 1000})
    for n in (2, 3):
        proj["chapters"].append({"text": f"Kapitola číslo {n}. Drak letí nad horami.", "html": ""})
        proj["outline"]["chapters"].append({"title": f"Díl {n}"})
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    drawn = []
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log=None, cancel=None: (
        drawn.append(prompt), (tf._img((0, 200, 0), (96, 54)), "jpg"))[1])

    def answer(page, rng):
        def go():
            d = getattr(page, "_chapters_dialog", None)
            if d is not None and d.isVisible():
                b_one, b_range, a, b = page._chapters_widgets
                a.setValue(rng[0])
                b.setValue(rng[1])
                assert b_range.text() == f"Kapitoly {rng[0]}–{rng[1]}" and b_range.isDefault()
                b_range.click()
        t = QtCore.QTimer()
        t.timeout.connect(go)
        t.start(20)
        return t

    def wait(page):
        for _ in range(800):
            qapp.processEvents()
            if not page.busy:
                break
            QtCore.QThread.msleep(10)
        qapp.processEvents()

    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    for p in (page, win.film_page):
        monkeypatch.setattr(p, "_confirm_downloads", lambda engine: True)
        monkeypatch.setattr(p, "_ai_complete", lambda: (lambda s, u, schema, m: {"prompt": "a dragon"}))
        p.draw_engine.setCurrentIndex(p.draw_engine.findData("sd-cpu"))
    page.ch_list.setCurrentRow(1)
    page.auto_draw.setChecked(False)                        # tady jen popisy (kreslení zvlášť níž)
    t = answer(page, (2, 3))
    page.describe_all()                                     # popisy v kapitolách 2–3
    wait(page)
    t.stop()
    comic_store = ed.project["comic"]["chapters"]
    assert all(p.get("prompt_ai") for ci in ("1", "2") for p in comic_store[ci]["panels"])
    assert "0" not in comic_store                            # kapitola 1 mimo rozsah
    assert "Kapitola 3 –" in page.log.toPlainText()
    t = answer(page, (2, 3))
    page.draw_items(all_missing=True)                        # obrázky v kapitolách 2–3
    wait(page)
    t.stop()
    assert all(p.get("image") in ed.project["images"] for ci in ("1", "2") for p in comic_store[ci]["panels"])
    n = len(drawn)
    from PySide6 import QtWidgets
    infos = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: infos.append(a[2]))
    t = answer(page, (2, 3))
    page.draw_items(all_missing=True)                        # všude hotovo → nic dalšího se nekreslí
    t.stop()
    assert len(drawn) == n and infos == ["Všude už je vlastní obrázek."] and not page.busy
    # obrázkový film: kapitoly 2–3
    win.nav.setCurrentRow(win.FILM_ROW)
    fp = win.film_page
    fp.ch_list.setCurrentRow(1)
    t = answer(fp, (2, 3))
    fp.draw_scenes(all_missing=True)
    wait(fp)
    t.stop()
    scenes = ed.project["film"]["scenes"]
    assert scenes["1"]["list"][0].get("image") and scenes["2"]["list"][0].get("image")
    assert "Kapitola 3 –" in fp.log.toPlainText()
    ed.dirty = False
    win.close()


def test_gpu_line_under_progress_bar(qapp, monkeypatch):
    """Média (komiks, film, audiokniha): při práci je pod průběhem vidět využití grafické karty."""
    import gpu_monitor
    from PySide6 import QtWidgets
    from qt_common import GpuLine

    monkeypatch.setattr(gpu_monitor, "status_line", lambda: "🖥 karta 87 % · 6,1/8,0 GB")
    w = QtWidgets.QWidget()
    lay = QtWidgets.QVBoxLayout(w)
    bar = QtWidgets.QProgressBar()
    bar.setVisible(False)
    lay.addWidget(bar)
    gpu = GpuLine(bar)
    lay.addWidget(gpu)
    w.show()
    assert not gpu.isVisible()
    bar.setVisible(True)
    for _ in range(300):
        qapp.processEvents()
        if gpu.isVisible():
            break
        QtCore.QThread.msleep(10)
    assert gpu.isVisible() and gpu.text() == "🖥 karta 87 % · 6,1/8,0 GB"
    bar.setVisible(False)
    qapp.processEvents()
    assert not gpu.isVisible() and not gpu._timer.isActive()
    w.close()


def test_comic_script_then_draws_by_itself(qapp, tmp_path, monkeypatch):
    """🖌 Nakreslit chybějící bez scénáře → upozornění „Napsat scénář a kreslit“; AI napíše scénář ve všech
    kapitolách a kreslení se spustí samo (Ollama se uvolní, nemusí se nic přepínat)."""
    import comic
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    proj.update({"language": "čeština", "words": 1000})
    proj["chapters"].append({"text": "Kapitola číslo 2. Drak letí nad horami.", "html": ""})
    proj["outline"]["chapters"].append({"title": "Díl 2"})
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    drawn, asked = [], []
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log=None, cancel=None: (
        drawn.append(prompt), (tf._img((0, 200, 0), (96, 54)), "jpg"))[1])
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    monkeypatch.setattr(page, "_confirm_downloads", lambda engine: True)
    monkeypatch.setattr(page, "_ask_chapters", lambda title: [0, 1])
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: (
        asked.append(u), {"panels": [{"caption": "Drak letí.", "prompt": "a dragon over mountains"}]})[1]))
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-cpu"))
    assert page.auto_draw.isChecked()                        # výchozí: po scénáři rovnou kreslit
    page.ch_list.setCurrentRow(0)
    assert page._missing_script([0, 1]) == [0, 1]

    def click():
        box = getattr(page, "_script_box", None)
        if box is not None and box.isVisible():
            box.buttons()[0].click()                         # 🤖 Napsat scénář a kreslit
    t = QtCore.QTimer()
    t.timeout.connect(click)
    t.start(20)
    page.draw_items(all_missing=True)
    for _ in range(1500):
        qapp.processEvents()
        if len(drawn) >= 2 and not page.busy:
            break
        QtCore.QThread.msleep(10)
    t.stop()
    log = page.log.toPlainText()
    assert "Kapitoly 1, 2 ještě nemají scénář" in page._script_box.text()
    assert len(asked) == 2 and comic.has_script(ed.project, 0) and comic.has_script(ed.project, 1)
    store = ed.project["comic"]["chapters"]
    assert "spouštím kreslení" in log and len(drawn) == sum(len(store[ci]["panels"]) for ci in ("0", "1"))
    assert all(p.get("image") in ed.project["images"] for ci in ("0", "1") for p in store[ci]["panels"])
    assert page._missing_script([0, 1]) == []
    ed.dirty = False
    win.close()


def test_comic_script_shows_parts_and_continues_after_stop(qapp, tmp_path, monkeypatch):
    """🤖 Scénář dlouhé kapitoly: panely přibývají po každé části (hned uložené); Zastavit je nechá a příští
    🤖 Scénář pomocí AI pokračuje od další části."""
    import comic
    import qt_main
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj = {"outline": {"title": "T", "characters": [], "chapters": [{"title": "K"}]}, "language": "čeština",
            "chapters": [{"text": "\n\n".join(f"slovo{i} " * 900 for i in range(4)), "html": ""}]}
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    page.auto_draw.setChecked(False)
    page.ch_list.setCurrentRow(0)
    asked, seen = [], []

    def complete(s, u, schema, m):
        asked.append(u)
        if len(asked) == 2:
            page.cancel.set()                                # Zastavit během druhé části
        return {"panels": [{"caption": f"Panel {len(asked)}.", "prompt": "a hill"}]}

    monkeypatch.setattr(page, "_ai_complete", lambda: complete)
    monkeypatch.setattr(page, "_ask_chapters", lambda title: [0])
    page.write_scripts([0])
    for _ in range(500):
        qapp.processEvents()
        if "část 1/4 hotová" in page.log.toPlainText() and not seen:
            seen.append(page.panel_list.count())             # panely první části už jsou vidět
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert seen and seen[0] in (1, 2) and "část 1/4 hotová" in page.log.toPlainText()
    part = comic.script_partial(ed.project, 0, page.panel_count.value())
    assert part and part["done"] == 2 and not comic.has_script(ed.project, 0)
    assert page.panel_list.count() == 2
    assert "zůstaly uložené" in page.log.toPlainText()
    page.show_chapter(0)
    qapp.processEvents()
    assert "je rozepsaný (2 z 4 částí)" in page.log.toPlainText()
    asked.clear()
    page.ai_script()                                         # pokračuje od 3. části
    for _ in range(500):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert len(asked) == 2 and "pokračuji od části 3/4" in page.log.toPlainText()
    assert comic.has_script(ed.project, 0) and page.panel_list.count() == 4
    ed.dirty = False
    win.close()


def test_editing_keeps_cursor_while_ai_works_in_background(qapp, tmp_path):
    """Psaní popisu obrázku / textu panelu: když AI na pozadí dopíše jiný popis nebo dokreslí obrázek,
    kurzor nesmí skočit na začátek a rozepsaný text zůstane."""
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    page.ch_list.setCurrentRow(0)
    page.add_panel()
    page.panel_list.setCurrentRow(0)
    for field in (page.prompt_edit, page.text):
        field.setFocus()
        c = field.textCursor()
        c.movePosition(QtGui.QTextCursor.End)
        field.setTextCursor(c)
        field.insertPlainText(" a dragon")
        end = field.textCursor().position()
        assert end > 0
        page._update_item(page.project, page.ci, page.panels, 1, {"prompt": "AI popis", "prompt_ai": True})
        qapp.processEvents()
        assert field.textCursor().position() == end and field.toPlainText().endswith(" a dragon")
        assert page.panel_list.currentRow() == 0
    # AI nepřepíše popis, který jste mezitím napsali sami
    page._prompt_written(page.project, page.ci, page.panels, 0, "AI prompt", "sd")
    assert page.panels[0]["prompt"].endswith("a dragon")
    ed.dirty = False
    win.close()


def test_drawing_list_follows_the_drawn_picture(qapp, tmp_path, monkeypatch):
    """🖌 Nakreslit chybějící: seznam panelů jde za právě dokresleným obrázkem (ne zpátky na začátek);
    když si vyberete jiný panel, seznam se už nehýbe."""
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    page.ch_list.setCurrentRow(0)
    for _ in range(4):
        page.add_panel()
    for p in page.panels:
        p.update(prompt="a hill, comic book art", prompt_for="sd", prompt_ai=True, image=None)
    page._store_items()
    page.panel_list.setCurrentRow(0)
    n = len(page.panels)
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log=None, cancel=None: (tf._img((0, 200, 0), (96, 54)), "jpg"))
    monkeypatch.setattr(page, "_confirm_downloads", lambda engine: True)
    monkeypatch.setattr(page, "_ask_chapters", lambda title: [0])
    monkeypatch.setattr(page, "_missing_script", lambda chapters: [])
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-cpu"))
    page.draw_items(all_missing=True)
    for _ in range(1000):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert all(p.get("image") for p in page.panels)
    assert page.panel_list.currentRow() == n - 1                        # seznam došel až k poslednímu obrázku
    page._follow_row = 0
    page.panel_list.setCurrentRow(1)                                     # vybrali jste si jiný panel
    page._follow(page.ci, 2)
    assert page.panel_list.currentRow() == 1
    ed.dirty = False
    win.close()


def test_places_tree_and_drop_place_on_panel(qapp, tmp_path, monkeypatch):
    """🗂 Strom míst: byt a dům s místnostmi, přesun / přejmenování / popis / odebrání; místo přetažené na panel
    doplní {přesný název} (i místo nejasné {Koupelna}); při kreslení upozornění na nejasné místo."""
    import image_ai as iai
    import qt_film
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    page.ch_list.setCurrentRow(0)
    page.add_rooms("Byt", ["Koupelna", "Kuchyň"])
    page.add_rooms("Dům", ["Koupelna"])
    page.open_places()
    dlg = page._places_dlg
    tops = {dlg.tree.topLevelItem(i).data(0, QtCore.Qt.UserRole): dlg.tree.topLevelItem(i)
            for i in range(dlg.tree.topLevelItemCount())}
    assert set(tops) == {"Byt", "Dům"} and tops["Byt"].childCount() == 2 and tops["Dům"].childCount() == 1
    md = dlg.tree.mimeData([tops["Dům"].child(0)])
    assert md.text() == "{Dům – Koupelna}" and bytes(md.data(qt_film.PLACE_MIME)).decode() == "Dům – Koupelna"
    # přetažení na panel: {Koupelna} se upřesní, jinak se místo doplní na konec
    page.panels[0].update(prompt="Petr in {Koupelna: at the mirror}", prompt_ai=True)
    page._store_items()
    page.drop_place(0, "Dům – Koupelna")
    assert page.panels[0]["prompt"] == "Petr in {Dům – Koupelna: at the mirror}" and not page.panels[0].get("prompt_ai")
    page.drop_place(1, "Byt – Kuchyň")
    assert page.panels[1]["prompt"].endswith("{Byt – Kuchyň}")
    assert iai.ambiguous_places("{Koupelna}", page.project)
    # skutečné puštění myší: na panel v seznamu a na dům ve stromu
    page.panel_list.setCurrentRow(len(page.panels) - 1)
    page.add_panel()
    tops = {dlg.tree.topLevelItem(i).data(0, QtCore.Qt.UserRole): dlg.tree.topLevelItem(i)
            for i in range(dlg.tree.topLevelItemCount())}                        # strom se po změně naplnil znovu
    lst = page.panel_list
    last = len(page.panels) - 1
    lst.scrollToItem(lst.item(last))
    pt = lst.visualItemRect(lst.item(last)).center()
    md1 = dlg.tree.mimeData([tops["Byt"]])                                     # událost data nevlastní – držet
    drop = QtGui.QDropEvent(QtCore.QPointF(pt), QtCore.Qt.CopyAction, md1, QtCore.Qt.LeftButton,
                            QtCore.Qt.NoModifier)
    assert page.eventFilter(lst.viewport(), drop) and page.panels[last]["prompt"] == "{Byt}"
    tops = {dlg.tree.topLevelItem(i).data(0, QtCore.Qt.UserRole): dlg.tree.topLevelItem(i)
            for i in range(dlg.tree.topLevelItemCount())}                        # strom se po změně naplnil znovu
    dlg.tree.scrollToItem(tops["Dům"])
    pt = dlg.tree.visualItemRect(tops["Dům"]).center()
    md2 = dlg.tree.mimeData([tops["Byt"].child(0)])
    drop = QtGui.QDropEvent(QtCore.QPointF(pt), QtCore.Qt.MoveAction, md2, QtCore.Qt.LeftButton,
                            QtCore.Qt.NoModifier)
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    dlg.tree.dropEvent(drop)
    qapp.processEvents()
    assert "Byt – Koupelna" in iai.places(page.project)                         # dům koupelnu už má – nic se nezměnilo
    # přesun místnosti a přejmenování – i v popisu obrázku
    assert dlg.move("Byt – Kuchyň", "Dům") == "Dům – Kuchyň"
    assert page.panels[1]["prompt"].endswith("{Dům – Kuchyň}")
    assert "Dům – Kuchyň: " in page.places_edit.toPlainText()                  # pole na kartě Místa se obnovilo
    assert dlg.move("Byt – Koupelna", "Dům") is None                           # dům už koupelnu má
    assert dlg.rename("Dům – Koupelna", "Lázeň")
    assert page.panels[0]["prompt"] == "Petr in {Dům – Lázeň: at the mirror}"
    assert dlg.edit_look("Dům – Lázeň", text="old tiled bathroom")
    assert iai.places(page.project)["Dům – Lázeň"]["look"] == "old tiled bathroom"
    assert dlg.remove("Byt", ask=False) and "Byt – Koupelna" not in iai.places(page.project)
    assert dlg.tree.topLevelItemCount() == 1
    dlg.close()
    ed.dirty = False
    win.close()


def test_film_writes_all_prompts_then_draws_and_stop_reaches_ollama(qapp, tmp_path, monkeypatch):
    """🖌 Nakreslit chybějící: nejdřív všechny popisy (AI v jednom kuse, hned se uloží), pak jen kreslení –
    Ollama se nestřídá s FLUX u každého obrázku. Ollama dostane ⏹ Zastavit i záznam pro čekání na grafiku."""
    import app as core
    import free_engines as fe
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.FILM_ROW)
    page = win.media_page.film
    page.refresh()
    page.scenes = [{"start": 0, "image": None}, {"start": 1, "image": None}, {"start": 2, "image": None}]
    page._save()
    order = []
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log=None, cancel=None: (
        order.append("draw"), (tf._img((0, 200, 0), (96, 54)), "jpg"))[1])
    monkeypatch.setattr(page, "_confirm_downloads", lambda engine: True)
    monkeypatch.setattr(page, "_ask_chapters", lambda title: [0])
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: (
        order.append("prompt"), {"prompt": f"a scene number {order.count('prompt')}"})[1]))
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-cpu"))
    page.draw_items(all_missing=True)
    for _ in range(1500):
        qapp.processEvents()
        if order.count("draw") >= 3 and not page.busy:
            break
        QtCore.QThread.msleep(10)
    assert order == ["prompt"] * 3 + ["draw"] * 3, order
    assert "Popisy hotové" in page.log.toPlainText()
    assert all(s.get("image") and s.get("prompt", "").startswith("a scene number") for s in page.scenes)
    eng = fe.OllamaEngine("čeština", model="m")
    monkeypatch.setattr(core, "make_engine", lambda *a, **k: eng)
    page.prompt_service.setCurrentIndex(page.prompt_service.findData("ollama"))
    type(page)._ai_complete(page)                           # opravdová cesta: Ollama dostane Zastavit
    assert eng.cancel_event is page.cancel and eng.gpu_log == page.append
    ed.dirty = False
    win.close()


def test_comic_and_film_have_ribbon(qapp):
    """Komiks a obrázkový film mají pás karet jako okno knihy (Domů, Kreslení AI, Prostředí…)."""
    import qt_main

    win = qt_main.MainWindow()
    comic, film = win.media_page.comic, win.film_page
    names = lambda r: [r.tabText(i) for i in range(r.count())]
    assert names(comic.ribbon)[:3] == ["Domů", "🖌 Kreslení AI", "🌍 Prostředí"] and "💾 Uložit" in names(comic.ribbon)
    assert "🎬 Video" in names(film.ribbon) and "📷 Film z fotek" in names(film.ribbon)
    assert comic.b_ai.isVisibleTo(comic.ribbon.widget(0)) and comic.draw_engine.isVisibleTo(comic.ribbon.widget(1))
    assert comic.auto_draw.isVisibleTo(comic.ribbon.widget(1)) and comic.setting_edit.isVisibleTo(comic.ribbon.widget(2))
    assert not comic.b_ai.isEnabled()                         # bez knihy jen „Otevřít knihu“
    assert comic.b_book.isEnabled()
    film.ribbon.setCurrentIndex(film.photo_tab)              # film z fotek: vlastní plocha i tlačítko
    assert film.work.currentIndex() == 1 and not film.photo_box.b_start.isHidden() and film.b_start.isHidden()
    film.ribbon.setCurrentIndex(0)
    assert film.work.currentIndex() == 0 and not film.b_start.isHidden()
    win.close()


def test_media_parts_in_sidebar(qapp):
    """Média se rozbalí v levém panelu: Audiokniha, Obrázkový film, Hotový film, Komiks – bez řady záložek."""
    import qt_main

    win = qt_main.MainWindow()
    m = win.media_page
    hidden = lambda: [win.nav.item(r).isHidden() for r in win.MEDIA_ROWS]
    assert hidden() == [True] * 4 and m.tabs.tabBar().isHidden()
    win.nav.setCurrentRow(win.MEDIA_ROW)                     # Média = rozbalit a otevřít první část
    assert hidden() == [False] * 4 and win.nav.currentRow() == win.AUDIOBOOK_ROW
    assert win.stack.currentIndex() == 3 and m.tabs.currentIndex() == 0
    win.nav.setCurrentRow(win.COMIC_ROW)
    assert m.tabs.currentWidget() is m.comic and "Komiks" in m.title.text()
    m.comic.to_film()                                         # komiks → obrázkový film: označí se i vlevo
    assert win.nav.currentRow() == win.FILM_ROW and m.tabs.currentWidget() is m.film
    win.nav.setCurrentRow(win.SETTINGS_ROW)
    assert hidden() == [True] * 4 and win.stack.currentIndex() == 4
    win.nav.setCurrentRow(win.MEDIA_ROW)                      # znovu Média → naposledy použitá část
    assert win.nav.currentRow() == win.FILM_ROW
    win.close()


def test_can_browse_chapters_while_drawing(qapp, tmp_path, monkeypatch):
    """Při kreslení více kapitol jde přepínat kapitoly a dívat se na hotové obrázky; nic se nepřepíše."""
    import threading
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    proj.update({"language": "čeština", "words": 1000})
    for n in (2, 3):
        proj["chapters"].append({"text": f"Kapitola číslo {n}. Drak letí nad horami.", "html": ""})
        proj["outline"]["chapters"].append({"title": f"Díl {n}"})
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    go, calls = threading.Event(), []

    def draw(prompt, engine, cfg, log=None, cancel=None):
        calls.append(prompt)
        if len(calls) == 2:
            go.wait(10)                                      # kreslí se dál, uživatel zatím listuje
        return tf._img((0, 200, 0), (96, 54)), "jpg"

    monkeypatch.setattr(iai, "draw", draw)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page = win.media_page.comic
    monkeypatch.setattr(page, "_confirm_downloads", lambda engine: True)
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: {"prompt": "a dragon"}))
    monkeypatch.setattr(page, "_ask_chapters", lambda title: [0, 1, 2])
    monkeypatch.setattr(page, "_missing_script", lambda chapters: [])
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-cpu"))
    page.ch_list.setCurrentRow(0)
    page.draw_items(all_missing=True)
    for _ in range(500):
        qapp.processEvents()
        if len(calls) >= 2:
            break
        QtCore.QThread.msleep(10)
    assert page.busy and page.ch_list.isEnabled()            # kapitoly jdou přepínat i při kreslení
    page.ch_list.setCurrentRow(2)                             # nahlédnout dopředu…
    qapp.processEvents()
    page.ch_list.setCurrentRow(0)                             # …a zpět na hotovou kapitolu
    qapp.processEvents()
    assert page.ci == 0 and any(p.get("image") for p in page.panels)
    go.set()
    for _ in range(800):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    store = ed.project["comic"]["chapters"]
    assert all(p.get("image") in ed.project["images"] for ci in ("0", "1", "2") for p in store[ci]["panels"])
    assert all(p.get("image") for p in page.panels)
    ed.dirty = False
    win.close()


def test_comic_text_format_size_and_panel_count(qapp, tmp_path):
    """Komiks: B / I obalí označený text značkami, velikost písma panelu, pevný počet okýnek bez AI."""
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page = win.media_page.comic
    page.panel_list.setCurrentRow(0)
    page.text.setPlainText("Marie: Pozor drak")
    c = page.text.textCursor()
    c.setPosition(7)
    c.setPosition(12, QtGui.QTextCursor.KeepAnchor)          # „Pozor“
    page.text.setTextCursor(c)
    page.format_text("**")
    assert page.text.toPlainText() == "Marie: **Pozor** drak"
    assert page.panels[0]["bubbles"][0]["text"] == "**Pozor** drak"
    c = page.text.textCursor()
    c.setPosition(7)
    c.setPosition(16, QtGui.QTextCursor.KeepAnchor)          # „**Pozor**“ → znovu = bez značek
    page.text.setTextCursor(c)
    page.format_text("**")
    assert page.text.toPlainText() == "Marie: Pozor drak"
    page.text_size.setCurrentIndex(page.text_size.findData(1.5))
    page._size_chosen()
    assert ed.project["comic"]["chapters"]["0"]["panels"][0]["text_size"] == 1.5
    page.panel_list.setCurrentRow(1)
    assert page.text_size.currentData() == 1.0
    page.panel_list.setCurrentRow(0)
    assert page.text_size.currentData() == 1.5
    page._size_all()
    assert all(p.get("text_size") == 1.5 for p in page.panels)
    page.panel_count.setValue(1)
    from PySide6 import QtWidgets as W
    import unittest.mock as m
    with m.patch.object(W.QMessageBox, "question", return_value=W.QMessageBox.Yes):
        page.auto_script()
    assert len(page.panels) == 1 and win.cfg["comic_panel_count"] == 1
    ed.dirty = False
    win.close()


def test_draw_engine_shared_and_switch_while_drawing(qapp, tmp_path, monkeypatch):
    """Grafická karta / procesor: jedno nastavení pro komiks, film i Nastavení. Přepnutí během kreslení
    platí hned – rozkreslený obrázek se nakreslí znovu na nové volbě (dřív až po restartu programu)."""
    import threading

    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page, film = win.media_page.comic, win.media_page.film
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-cpu"))
    assert win.cfg["draw_engine"] == "sd-cpu" and film.draw_engine.currentData() == "sd-cpu"  # hned všude
    started, switched, engines = threading.Event(), threading.Event(), []
    killed = []
    monkeypatch.setattr(iai, "stop_all", lambda: killed.append(1) or 1)

    def draw(prompt, engine, cfg, log=None, cancel=None):
        engines.append(engine)
        if len(engines) == 1:
            started.set()
            switched.wait(10)
            raise iai.ImageError("Stable Diffusion skončil chybou: ukončeno")  # proces ukončen přepnutím
        return tf._img((0, 200, 0), (96, 54)), "jpg"

    monkeypatch.setattr(iai, "draw", draw)
    monkeypatch.setattr(page, "_confirm_downloads", lambda engine: True)
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: {"prompt": "a dragon"}))
    monkeypatch.setattr(page, "_ask_chapters", lambda title: [0])
    monkeypatch.setattr(page, "_missing_script", lambda chapters: [])
    page.ch_list.setCurrentRow(0)
    page.draw_items(all_missing=True)
    for _ in range(500):
        qapp.processEvents()
        if started.is_set():
            break
        QtCore.QThread.msleep(10)
    film.draw_engine.setCurrentIndex(film.draw_engine.findData("sd-gpu"))  # přepnuto jinde (ve filmu)
    assert page.draw_engine.currentData() == "sd-gpu" and killed == [1]
    switched.set()
    for _ in range(800):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    assert engines[0] == "sd-cpu" and set(engines[1:]) == {"sd-gpu"} and len(engines) > 1
    assert all(p.get("image") for p in page.panels)
    ed.dirty = False
    win.close()


def test_ask_chapters_buttons(qapp, tmp_path):
    """Výběr kapitol: tlačítko „Kapitoly od–do“ (výchozí, Enter) a „Jen kapitola N“ – žádný přepínač,
    který by zůstal na jedné kapitole, i když se vyplnilo od–do."""
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    for n in (2, 3, 4):
        proj["chapters"].append({"text": f"Kapitola {n}. Drak.", "html": ""})
        proj["outline"]["chapters"].append({"title": f"Díl {n}"})
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page = win.media_page.comic
    page.ch_list.setCurrentRow(1)
    QtCore.QTimer.singleShot(0, lambda: page._chapters_widgets[1].click())
    assert page._ask_chapters("x") == [1, 2, 3]                 # výchozí: od této kapitoly do konce
    QtCore.QTimer.singleShot(0, lambda: page._chapters_widgets[0].click())
    assert page._ask_chapters("x") == [1]
    QtCore.QTimer.singleShot(0, lambda: (page._chapters_widgets[3].setValue(3), page._chapters_dialog.accept()))
    assert page._ask_chapters("x") == [1, 2]
    QtCore.QTimer.singleShot(0, lambda: page._chapters_dialog.reject())
    assert page._ask_chapters("x") is None
    ed.dirty = False
    win.close()


def test_voice_studio_delete_voice(qapp, monkeypatch):
    """Nahrávací studio: 🗑 odstraní hlas ze seznamu (po potvrzení) a otevře jiný."""
    import voice_studio as vs
    from qt_voice_studio import StudioDialog

    vs.Dataset("jiny")
    dlg = StudioDialog(name="smazat")
    assert dlg.name.findText("smazat") >= 0 and dlg.b_del_voice.focusPolicy() == QtCore.Qt.NoFocus
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.No)
    dlg.delete_voice()
    assert "smazat" in vs.voice_names()                         # bez potvrzení nic
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    dlg.delete_voice()
    assert "smazat" not in vs.voice_names() and dlg.name.findText("smazat") < 0
    assert dlg.ds.name == "jiny" and dlg.name.currentText() == "jiny" and "odstraněný" in dlg.quality.text()
    dlg.close()


def test_text_and_prompt_tabs(qapp, tmp_path):
    """Scénář panelu / text scény a popis obrázku jsou na dvou záložkách (celé místo pro dlouhý popis);
    záložka popisu ukáže ✓, volba záložky platí v komiksu i filmu."""
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    comic, film = win.media_page.comic, win.media_page.film
    assert comic.text_tabs.widget(0) is comic.text and comic.text_tabs.widget(1) is comic.prompt_edit
    assert film.text_tabs.widget(0) is film.scene_info and film.text_tabs.widget(1) is film.prompt_edit
    comic.panel_list.setCurrentRow(0)
    comic.text_tabs.setCurrentIndex(1)
    assert film.text_tabs.currentIndex() == 1 and win.cfg["draw_text_tab"] == 1
    comic.prompt_edit.setPlainText("drak nad hradem")
    assert comic.text_tabs.tabText(1).endswith("✓") and comic.panels[0]["prompt"] == "drak nad hradem"
    comic.prompt_edit.setPlainText("")
    assert not comic.text_tabs.tabText(1).endswith("✓")
    ed.dirty = False
    win.close()


def test_comic_save_single_picture(qapp, tmp_path, monkeypatch):
    """Komiks: pravé tlačítko na panelu → 💾 Uložit obrázek (nakreslený obrázek) a 💬 panel s textem a bublinami."""
    from PIL import Image

    import book_images
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page = win.media_page.comic
    page.panels[0]["image"] = book_images.add_image(ed.project, tf._img((0, 200, 0), (320, 180)), "jpg")
    page.panels[0]["bubbles"] = [{"who": "Marie", "text": "Pozor, drak!"}]
    page.panel_list.setCurrentRow(0)
    menu = page.context_menu(0)
    texts = [a.text() for a in menu.actions()] + [a.text() for m in menu.findChildren(QtWidgets.QMenu)
                                                    for a in m.actions()]
    assert any("Uložit obrázek" in t for t in texts) and any("s textem" in t for t in texts)
    target = tmp_path / "obr.jpg"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    assert page.save_item_image(0) == target and Image.open(target).size == (320, 180)
    png = tmp_path / "panel.png"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(png), ""))
    assert page.save_panel_picture(0) == png
    with Image.open(png) as im:
        assert im.size == (1600, 900)
    ed.dirty = False
    win.close()


def test_character_looks_tab(qapp, tmp_path, monkeypatch):
    """Karta 👤 Postavy: vzhled postav jde upravit (Jméno: popis), komiks i film ho sdílejí; 🤖 Z knihy ho určí AI."""
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    comic_page, film_page = win.media_page.comic, win.media_page.film
    tabs = [comic_page.ribbon.tabText(i) for i in range(comic_page.ribbon.count())]
    assert any("Postavy" in t for t in tabs)
    comic_page.looks_edit.setPlainText("Petr: a tall young man, black curly hair | red scarf")
    assert ed.project["looks"] == {"Petr": {"look": "a tall young man, black curly hair", "clothes": "red scarf"}}
    assert "red scarf" in film_page.looks_edit.toPlainText()
    ed.project.setdefault("outline", {})["characters"] = [{"name": "Eva", "description": "vysoká žena"}]
    comic_page.looks_from_outline()
    assert ed.project["looks"]["Eva"] == {"look": "vysoká žena", "clothes": ""} and "Petr" in ed.project["looks"]
    assert "vysoká žena" in film_page.looks_edit.toPlainText()
    assert comic_page.audience.currentData() == "all"
    win.cfg.pop("adult_terms", None)
    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: asked.append(a[2]) or QtWidgets.QMessageBox.No)
    comic_page.audience.setCurrentIndex(comic_page.audience.findData("adults"))  # bez souhlasu nic
    assert "audience" not in ed.project and comic_page.audience.currentData() == "all" and "§ 192" in asked[0]
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    comic_page.audience.setCurrentIndex(comic_page.audience.findData("adults"))
    assert win.cfg["adult_terms"] == comic_page.ADULT_TERMS
    assert ed.project["audience"] == "adults" and film_page.audience.currentData() == "adults"
    comic_page.audience.setCurrentIndex(comic_page.audience.findData("all"))
    assert "audience" not in ed.project
    monkeypatch.setattr(type(comic_page), "_ai_complete", lambda self: lambda *a: {
        "characters": [{"name": "Petr", "look": "a short boy, blond hair", "clothes": "grey hoodie"}]})
    comic_page.looks_from_book()
    for _ in range(100):
        qapp.processEvents()
        if not comic_page.busy:
            break
        QtCore.QThread.msleep(20)
    assert ed.project["looks"] == {"Petr": {"look": "a short boy, blond hair", "clothes": "grey hoodie"}}
    assert "blond" in comic_page.looks_edit.toPlainText() and "blond" in film_page.looks_edit.toPlainText()
    assert iai.apply_looks("[Petr] waves", ed.project) == "(a short boy, blond hair, wearing grey hoodie) waves"
    ed.dirty = False
    win.close()


def test_place_presets_button(qapp, tmp_path):
    """➕ Přidat místo: hotová místa (byt, kancelář, restaurace, park…) – už zadaná se nezmění."""
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    proj["places"] = {"byt": {"look": "my own flat"}}
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    comic_page, film_page = win.media_page.comic, win.media_page.film
    menu = comic_page.b_place_add.menu()
    comic_page._fill_place_menu(menu)
    acts = [a.text() for a in menu.actions()]
    assert any("Základní" in t for t in acts) and "Restaurace" in acts and "Kino" in acts
    whole, sub = [a.menu() for a in menu.actions() if a.menu() is not None][:2]
    assert any(t.startswith("Kino (") for t in (a.text() for a in whole.actions()))
    rooms = {a.text(): a.menu() for a in sub.actions() if a.menu()}
    assert "byt" in rooms and "Nemocnice" in rooms and "operační sál" in [a.text() for a in rooms["Nemocnice"].actions()]
    assert "garáž" in [a.text() for a in rooms["byt"].actions()]
    assert comic_page.add_places(iai.BASIC_PLACES) == ["Kancelář", "Restaurace", "Park"]
    assert ed.project["places"]["byt"]["look"] == "my own flat" and "restaurant" in ed.project["places"]["Restaurace"]["look"]
    assert "Restaurace:" in film_page.places_edit.toPlainText() and ed.dirty
    film_page.refresh()
    for page in (comic_page, film_page):                        # ukazatel uložení v Komiksu i ve Filmu
        assert page.save_state.text() == "● neuloženo" and not page.save_state.isHidden()
    ed._autosave_now()
    for page in (comic_page, film_page):
        assert page.save_state.text() == "✓ uloženo" and str(ed.path) in page.save_state.toolTip()
    assert comic_page.add_places(["Park"]) == []
    assert comic_page.add_rooms("Dům", ["garáž", "chodba"]) == ["Dům", "Dům – garáž", "Dům – chodba"]
    assert comic_page.add_own_room("byt", "spíž") == ["byt – spíž"]          # k místu, které už kniha má
    assert "Dům – garáž:" in film_page.places_edit.toPlainText()
    drawn = iai.apply_looks("{Dům – garáž: večer}", ed.project)
    assert "family house" in drawn and "garage" in drawn and "večer" in drawn
    assert "my own flat" in iai.apply_looks("{spíž}", ed.project)
    assert "city park" in iai.apply_looks("{Park: evening}", ed.project)
    ed.dirty = False
    ed.close()
    win.close()


def test_tempo_tab_and_short_film(qapp, tmp_path, monkeypatch):
    """⏩ Tempo pro komiks i film (vypnuto = jako dosud) a 📝 zkrácený film – AI zkrátí chybějící kapitoly
    sama při 🎬 Vytvořit, text jde upravit, vypnutím se vrátí celý film."""
    import audiobook as ab
    import film
    import qt_main
    import test_film as tf
    from PySide6 import QtCore
    from qt_editor import BookEditor

    def wait(page):
        for _ in range(300):
            qapp.processEvents()
            if not page.busy:
                return
            QtCore.QThread.msleep(10)

    win = qt_main.MainWindow()
    proj, a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.FILM_ROW if hasattr(win, "FILM_ROW") else win.COMIC_ROW)
    comic_page, page = win.media_page.comic, win.media_page.film
    page.refresh()
    tabs = [page.ribbon.tabText(i) for i in range(page.ribbon.count())]
    assert any("Tempo" in t for t in tabs) and any("Tempo" in comic_page.ribbon.tabText(i)
                                                  for i in range(comic_page.ribbon.count()))
    assert page.tempo_box.currentData() == "" and not page.short_check.isChecked()
    comic_page.tempo_box.setCurrentIndex(comic_page.tempo_box.findData("fast"))
    assert ed.project["tempo"] == "fast" and page.tempo_box.currentData() == "fast"
    page.tempo_box.setCurrentIndex(0)
    assert "tempo" not in ed.project and comic_page.tempo_box.currentData() == ""
    page.short_check.setChecked(True)
    assert film.short_on(ed.project) and page.b_short_edit.isEnabled()
    calls = []

    def complete(system, user, schema, max_tokens):
        calls.append(user)
        return {"paragraphs": ["Petr přišel.", "„Ahoj,“ řekl Petr.", "Konec."]}

    monkeypatch.setattr(page, "_ai_complete", lambda: complete)
    monkeypatch.setattr(ab, "voice_set", lambda *a, **k: (None, None, None))
    made = []
    monkeypatch.setattr(film, "make_film", lambda proj, *a, **k: made.append(film.chapter_items(proj, 0)[1])
                        or [tmp_path / "x.mp4"])
    page.on_done = None
    page.start()                                         # chybí zkrácený text → AI zkrátí, pak film
    wait(page)
    wait(page)
    assert len(calls) == 1 and made == [["Petr přišel.", "„Ahoj,“ řekl Petr.", "Konec."]]
    assert page.scene_list.count() >= 1 and "slov" in page.log.toPlainText()
    assert page.edit_short("Jedna věta.\n\nDruhá věta.")
    assert film.short_paras(ed.project, 0) == ["Jedna věta.", "Druhá věta."]
    assert "Druhá věta" in page.scene_info.toPlainText() or page.scene_list.count() >= 1
    page.short_check.setChecked(False)                   # vypnuto = celý text jako dosud
    assert not film.short_on(ed.project) and len(film.chapter_items(ed.project, 0)[1]) == 3
    assert film.short_paras(ed.project, 0)              # zkrácený text zůstal pro příště
    ed.dirty = False
    ed.close()
    win.close()


def test_reference_cards_dialog_and_drawing(qapp, tmp_path, monkeypatch):
    """🖼 Karty postav a míst: nakreslit, upravit (Gemini), uložit, odebrat; kreslení panelu dostane karty."""
    import book_images
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    def wait(page):
        for _ in range(200):
            qapp.processEvents()
            if not page.busy:
                return
            QtCore.QThread.msleep(10)

    win = qt_main.MainWindow()
    win.cfg.setdefault("engines", {})["gemini"] = {"api_key": "x"}
    proj, _a, _b = tf.book()
    proj["looks"] = {"Marie": {"look": "a tall woman, black bob hair", "clothes": "red coat"}}
    proj["places"] = {"Kuchyně": {"look": "a small rustic kitchen"}}
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page = win.media_page.comic
    assert "Kuchyně" in page.places_edit.toPlainText()
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("gemini"))
    calls = []
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log=None, cancel=None: (
        calls.append((prompt, engine, cfg.get("refs"), cfg.get("refs_edit"))), (tf._img((0, 200, 0), (160, 90)), "jpg"))[1])
    page.open_refs()
    dlg = page._refs_dlg
    assert dlg.list.count() == 2
    dlg.draw_missing()
    for _ in range(3):
        wait(page)
    assert set(iai.refs(ed.project, "char")) == {"Marie"} and set(iai.refs(ed.project, "place")) == {"Kuchyně"}
    assert "back view" in calls[0][0] and "no people" in calls[1][0]
    dlg.list.setCurrentRow(0)
    dlg.edit("green coat instead of the red one")
    wait(page)
    assert calls[-1][0].startswith("Edit this image: green coat") and calls[-1][3] and calls[-1][2][0][1] == "Marie"
    # 📝 popis z obrázku karty → karta 👤 Postavy
    seen_text = []
    monkeypatch.setattr(type(page), "_ai_vision", lambda self: lambda *a: seen_text.append(a[1]) or {
        "look": "a short man, bald", "clothes": "blue overalls"})
    dlg.list.setCurrentRow(0)
    dlg.describe("muž vpravo")
    wait(page)
    assert ed.project["looks"]["Marie"] == {"look": "a short man, bald", "clothes": "blue overalls"}
    assert "blue overalls" in page.looks_edit.toPlainText() and "ONLY this one" in seen_text[0] \
        and "muž vpravo" in seen_text[0]
    target = tmp_path / "karta.jpg"
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), ""))
    assert dlg.save() == target and target.stat().st_size > 0
    # kreslení panelu podle karet
    page.panels[0].update(prompt="[Marie] cooking, {Kuchyně: seen from the door}", prompt_for="gemini",
                          prompt_ai=True, image=None)
    monkeypatch.setattr(type(page), "_prompt_kind", lambda self: "gemini")
    page.panel_list.setCurrentRow(0)
    page.draw_items(all_missing=False)
    wait(page)
    prompt, engine, refs, _e = calls[-1]
    assert engine == "gemini" and [(k, n) for k, n, _d in refs] == [("char", "Marie"), ("place", "Kuchyně")]
    assert "a short man, bald" in prompt and "seen from the door" in prompt
    dlg.list.setCurrentRow(0)
    dlg.remove()
    assert "Marie" not in iai.refs(ed.project, "char")
    # bez Gemini / Kontextu úprava karty jen poradí
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-gpu"))
    told = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    dlg.list.setCurrentRow(1)
    assert not page.draw_ref("place", "Kuchyně", edit="night")
    assert "Kontext" in told[0]
    dlg.close()
    ed.dirty = False
    win.close()


def test_comic_delete_book_image(qapp, tmp_path, monkeypatch):
    """Pravé tlačítko na panelu → 🗑 Smazat obrázek z knihy: zmizí ze všech panelů, scén filmu i z nabídky;
    obrázek v textu kapitoly v knize zůstane (smaže ho jen editor)."""
    import book_images
    import film
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page = win.media_page.comic
    img = book_images.add_image(ed.project, tf._img((0, 200, 0), (320, 180)), "jpg")
    other = book_images.add_image(ed.project, tf._img((200, 0, 0), (320, 180)), "jpg")
    assert len(page.panels) >= 2
    page.panels[0]["image"] = page.panels[1]["image"] = img
    page._save(0)
    scenes = film.scenes_for(ed.project, 0)
    scenes[0]["image"] = img
    film.save_scenes(ed.project, 0, scenes)
    menu = page.context_menu(0)
    texts = [a.text() for a in menu.actions()] + [a.text() for m in menu.findChildren(QtWidgets.QMenu)
                                                    for a in m.actions()]
    assert any("Smazat tento obrázek" in t for t in texts)
    asked = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or QtWidgets.QMessageBox.No)
    assert not page.delete_book_image(img) and img in ed.project["images"]
    assert "3" in asked[0]
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes)
    assert page.delete_book_image(img)
    assert img not in ed.project["images"] and other in ed.project["images"]
    assert not page.panels[0].get("image") and not page.panels[1].get("image")
    assert not film.scenes_for(ed.project, 0)[0].get("image")
    page.undo()
    assert all(p.get("image") != img for p in page.panels)
    # obrázek v textu kapitoly: z panelů zmizí, v knize zůstane
    ed.project["chapters"][0]["html"] = (ed.project["chapters"][0].get("html") or "") + f'<img src="{other}">'
    page.panels[0]["image"] = other
    page._save(0)
    assert page.delete_book_image(other)
    assert other in ed.project["images"] and not page.panels[0].get("image")
    ed.dirty = False
    win.close()


def test_comic_preview_move_bubble_and_tail(qapp, tmp_path):
    """Náhled komiksu: bublinu jde přetáhnout myší, ocásek natočit k postavě a vrátit automaticky; při psaní
    textu panelu se posunutí neztratí."""
    import comic
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.COMIC_ROW)
    page = win.media_page.comic
    page.panel_list.setCurrentRow(0)
    page.text.setPlainText("Marie: Pozor, drak!")

    def mouse(dlg, kind, pt, button=QtCore.Qt.LeftButton):
        pm = dlg.image.pixmap()
        ox, oy = (dlg.image.width() - pm.width()) / 2, (dlg.image.height() - pm.height()) / 2
        pos = QtCore.QPointF(ox + pt[0] * dlg.ratio, oy + pt[1] * dlg.ratio)
        ev = QtGui.QMouseEvent(kind, pos, dlg.image.mapToGlobal(pos.toPoint()).toPointF(), button,
                               button if kind != QtCore.QEvent.MouseButtonRelease else QtCore.Qt.NoButton,
                               QtCore.Qt.NoModifier)
        return dlg.eventFilter(dlg.image, ev)

    done = []

    def work():
        dlg = page._preview
        try:
            _work(dlg)
        except BaseException as e:  # noqa: BLE001 – okno se musí zavřít, jinak test visí
            done.append(e)
            dlg.reject()

    def _work(dlg):
        dlg.resize(900, dlg.h + 120)
        qapp.processEvents()
        b = next(h for h in dlg.hits if h["kind"] == "b" and h["panel"] == 0)
        x, y, w, h = b["rect"]
        start = (x + w / 2, y + h / 2)
        assert mouse(dlg, QtCore.QEvent.MouseButtonPress, start)
        assert dlg.drag["what"] == "move"
        mouse(dlg, QtCore.QEvent.MouseMove, (start[0] + 200, start[1] + 150))
        mouse(dlg, QtCore.QEvent.MouseButtonRelease, (start[0] + 200, start[1] + 150))
        pos = page.panels[0]["bubbles"][0]["pos"]
        moved = next(h for h in dlg.hits if h["kind"] == "b" and h["panel"] == 0)
        assert abs(moved["rect"][0] - (x + 200)) <= 2 and abs(moved["rect"][1] - (y + 150)) <= 2 and pos
        tip = moved["tip"]                                           # ocásek k postavě vlevo dole
        x0, y0, x1, y1 = moved["box"]
        assert mouse(dlg, QtCore.QEvent.MouseButtonPress, tip)
        mouse(dlg, QtCore.QEvent.MouseButtonRelease, (x0 + 30, y1 - 30))
        tail = page.panels[0]["bubbles"][0]["tail"]
        assert tail[0] < 0.2 and tail[1] > 0.8
        done.append(pos)
        dlg._reset(0, next(h for h in dlg.hits if h["kind"] == "b" and h["panel"] == 0))
        assert "pos" not in page.panels[0]["bubbles"][0] and "tail" not in page.panels[0]["bubbles"][0]
        page.panels[0]["bubbles"][0].update(pos=pos, tail=tail)
        dlg.accept()

    QtCore.QTimer.singleShot(0, work)
    page.preview()
    assert done and not isinstance(done[0], BaseException), done
    page.text.setPlainText("Marie: Pozor, drak letí!")          # psaní textu posunutí nesmaže
    b = page.panels[0]["bubbles"][0]
    assert b["text"] == "Pozor, drak letí!" and b["pos"] == done[0] and "tail" in b
    assert comic.has_script(ed.project, 0)
    ed.dirty = False
    win.close()


def test_panel_place_box_fill_places_and_draw(qapp, tmp_path, monkeypatch):
    """📍 Místo panelu: výběr vpravo nad popisem, v seznamu panelů, 📍 Doplnit místa od AI (ruční výběr zůstane)
    a při kreslení: místa se samy určí, AI popisu dostane místo a {Koupelna} se upřesní."""
    import image_ai as iai
    import qt_main
    import test_film as tf
    from qt_editor import BookEditor

    win = qt_main.MainWindow()
    proj, _a, _b = tf.book()
    ed = BookEditor(proj, tmp_path / "f.kniha.json", None, text_assist={}, save_options=lambda: None, app_cfg=win.cfg)
    win.show_editor(ed)
    win.nav.setCurrentRow(win.MEDIA_ROW)
    page = win.media_page.comic
    page.ch_list.setCurrentRow(0)
    page.panel_list.setCurrentRow(0)
    assert not page.place_box.isEnabled()                                   # kniha zatím nemá místa
    page.add_rooms("Byt", ["Koupelna"])
    page.add_rooms("Dům", ["Koupelna"])
    while len(page.panels) < 3:
        page.add_panel()
    for p in page.panels:
        p.update(prompt="", image=None)
        p.pop("prompt", None)
    page._store_items()
    page.panel_list.setCurrentRow(0)
    box = page.place_box
    assert box.isEnabled() and box.itemData(0) == "" and box.findData("Dům – Koupelna") > 0
    box.setCurrentIndex(box.findData("Dům – Koupelna"))
    box.activated.emit(box.currentIndex())
    assert page.panels[0]["place"] == "Dům – Koupelna" and page.panels[0]["place_manual"]
    assert "📍 Dům › Koupelna" in page.panel_list.item(0).text()
    page.panel_list.setCurrentRow(1)
    assert page.place_box.currentIndex() == 0 and "jako předchozí: Dům › Koupelna" in page.place_box.itemText(0)
    # 📍 Doplnit místa: AI přiřadí místa, ručně vybrané zůstane
    monkeypatch.setattr(page, "_ai_complete", lambda: (lambda s, u, schema, m: {"places": [
        {"n": i + 1, "place": "Byt – Koupelna"} for i in range(len(page.panels))]}))
    page.fill_places([0])
    for _ in range(500):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert page.panels[0]["place"] == "Dům – Koupelna" and page.panels[1]["place"] == "Byt – Koupelna"
    assert "place_manual" not in page.panels[1]
    assert ed.project["comic"]["chapters"]["0"]["panels"][1]["place"] == "Byt – Koupelna"   # uloženo v knize
    # kreslení: kapitola bez míst → AI je určí sama, popis dostane místo
    for p in page.panels:
        p.pop("place", None)
        p.pop("place_manual", None)
    page._store_items()
    users = []

    def complete(s, u, schema, m):
        if "places" in schema["properties"]:
            return {"places": [{"n": 1, "place": "Dům – Koupelna"}]}
        users.append(u)
        return {"prompt": "a boy at the mirror in {Koupelna}"}

    drawn = []
    monkeypatch.setattr(page, "_ai_complete", lambda: complete)
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log=None, cancel=None: (
        drawn.append(prompt), (tf._img((0, 200, 0), (96, 54)), "jpg"))[1])
    monkeypatch.setattr(page, "_confirm_downloads", lambda engine: True)
    monkeypatch.setattr(page, "_missing_script", lambda chapters: [])
    monkeypatch.setattr(iai, "sd_prompt", lambda prompt, log=None, cfg=None: prompt)
    page.draw_engine.setCurrentIndex(page.draw_engine.findData("sd-cpu"))
    page.draw_items(all_missing=True, chapters=[0])
    for _ in range(1000):
        qapp.processEvents()
        if not page.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert page.panels[0]["place"] == "Dům – Koupelna" and "PLACE of this picture (fixed): {Dům – Koupelna}" in users[0]
    assert "The previous picture happened in {Dům – Koupelna}" in users[1]
    assert all("{Dům – Koupelna}" in p["prompt"] for p in page.panels)
    assert drawn and "{" not in drawn[0]                                   # místo se rozbalilo do popisu domu
    ed.dirty = False
    win.close()


def test_settings_components_has_ffmpeg(qapp, monkeypatch, tmp_path):
    """Nastavení → Součásti: FFmpeg má svůj rámeček se stavem a tlačítkem ke stažení."""
    import film
    import qt_main

    win = qt_main.MainWindow()
    page = win.settings
    monkeypatch.setattr(film, "ffmpeg_exe", lambda: None)
    page.refresh_ffmpeg()
    assert "není stažený" in page.ff_status.text() and page.b_ffmpeg.text() == "⬇ Stáhnout FFmpeg"
    exe = tmp_path / "ffmpeg.exe"
    monkeypatch.setattr(film, "download_ffmpeg", lambda log=print: (log("stahuji"), str(exe))[1])
    monkeypatch.setattr(film, "ffmpeg_exe", lambda: str(exe))
    page.download_ffmpeg()
    for _ in range(300):
        qapp.processEvents()
        if page.b_ffmpeg.isEnabled():
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert "připravený" in page.ff_status.text() and "stažený" in page.comp_log.toPlainText()
    win.close()


def test_settings_libre_install_button(qapp, monkeypatch):
    """Nastavení → LibreTranslate → ⬇ Nainstalovat a spustit: použije nalezený server a spustí ho, průběh pod tlačítky."""
    import libre_launcher
    import qt_main

    win = qt_main.MainWindow()
    page = win.settings
    installed = []
    monkeypatch.setattr(libre_launcher, "find_exe", lambda search_python=True: None)
    monkeypatch.setattr(libre_launcher, "install", lambda log: (installed.append(1), log("✓ nainstalováno"))[0])
    monkeypatch.setattr(libre_launcher, "ensure_running", lambda url, log=None, cancel=None, force=False: force)
    page.install_libre()
    for _ in range(300):
        qapp.processEvents()
        if page.b_libre.isEnabled():
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    text = page.libre_log.toPlainText()
    assert installed and "nainstalováno" in text and "připravený" in text
    assert page.b_libre.text() == "✓ Nainstalováno a běží"
    page._close_libre_log()                         # po 8 s se výpis sám zavře
    assert page.libre_log.isHidden() and not page.libre_log.toPlainText()
    win.close()


def test_settings_libre_pick_languages(qapp, monkeypatch):
    """🌐 Vybrat jazyky…: zaškrtnuté jazyky se zapíšou do pole (angličtina vždy) a uloží."""
    import libre_launcher
    import qt_main

    win = qt_main.MainWindow()
    page = win.settings
    monkeypatch.setattr(libre_launcher, "needs_restart", lambda: False)
    page.pick_libre_langs(["cs", "uk", "pl"])
    assert page.fields["libre"]["langs"].text() == "en,cs,uk,pl"
    assert win.cfg["engines"]["libre"]["langs"] == "en,cs,uk,pl"
    qapp.processEvents()
    assert "stáhnou se při dalším spuštění" in page.libre_log.toPlainText()
    win.close()


def test_sound_listen_plays_inside_program(qapp, monkeypatch, tmp_path):
    """▶ Poslech: zvuk zahraje program sám (bez jiné aplikace), tlačítko ■ Zastavit ho zastaví."""
    import wave

    import film
    import qt_sounds

    wav = tmp_path / "déšť.wav"
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * 8000)
    played, opened = [], []

    class Player:
        def play(self, p):
            played.append(p)

        def stop(self):
            played.append("stop")

    monkeypatch.setattr(qt_sounds, "_player", Player)
    monkeypatch.setattr(qt_sounds, "_open", opened.append)
    monkeypatch.setattr(film, "ffmpeg_exe", lambda: "ffmpeg")
    monkeypatch.setattr(qt_sounds, "preview_wav", lambda ff, key: wav)
    box = qt_sounds.SoundBox(lambda what: None)
    assert box.sound.count() and box.sound.currentData()
    box.listen()
    for _ in range(300):
        qapp.processEvents()
        if played:
            break
        QtCore.QThread.msleep(10)
    assert played == [str(wav)] and not opened and box.b_listen.text() == "■ Zastavit"
    assert 1000 <= box._play_timer.interval() <= 1500  # 1 s zvuku → tlačítko se samo vrátí
    box.listen()  # ■ Zastavit
    assert played[-1] == "stop" and box.b_listen.text() == "▶ Poslech"
    box.deleteLater()


def test_media_audiobook_page_is_ribbon_with_narration(qapp, tmp_path, monkeypatch):
    """Média → Audiokniha jako Word: karty Namluvit / Postavy / Uložení MP3 i Hotová audiokniha / Uložit jako
    v jednom pásu; namluvení proběhne přímo na stránce a hotová audiokniha se hned otevře k úpravám."""
    import audiobook as ab
    import qt_main
    from qt_editor import BookEditor

    pytest.importorskip("lameenc")
    import test_audiobook as ta

    monkeypatch.setattr(ab, "make_synth", lambda voice, rate=1.0, engines=None: ta.tone_synth([]))
    win = qt_main.MainWindow()
    page = win.media_page.audio_page
    names = [page.ribbon.tabText(i) for i in range(page.ribbon.count())]
    assert names == ["🎙 Namluvit", "👥 Postavy", "💾 MP3", "🎧 Hotová", "🔉 Zvuky", "📝 Popis", "📤 Uložit jako"]
    assert page.narrator is None and not win.media_page.b_audio.isEnabled()
    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "words": 1000,
            "chapters": [{"text": "První kapitola.", "summary": ""}, {"text": "Druhá kapitola.", "summary": ""}]}
    proj["outline"]["chapters"] = proj["outline"]["chapters"][:2]
    p = tmp_path / "a.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    monkeypatch.setattr(win, "editor", ed, raising=False)
    win.media_page.refresh()
    nar = page.narrator
    assert nar is not None and nar.embedded and win.media_page.b_audio is nar.b_start and nar.b_start.isEnabled()
    assert page.ribbon.count() == 7 and page.stack.currentIndex() == 0
    page.ribbon.setCurrentIndex(3)
    assert page.stack.currentIndex() == 1          # karta hotové audioknihy → její kapitoly
    page.ribbon.setCurrentIndex(0)
    nar.reject()                                    # Esc nic nezavře
    assert page.narrator is nar
    nar.start()
    assert nar.busy and not nar.b_close.isHidden() and nar.b_close.text() == "■ Zastavit"  # jde zastavit
    for _ in range(500):
        qapp.processEvents()
        if not nar.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert page.panel.table.rowCount() == 2 and page.ribbon.currentIndex() == 3
    assert nar.b_close.isHidden()
    sb = page.panel.soundbox                        # 🤖 Navrhnout AI jde i jinou AI než Claude
    assert sb.ai_service.count() == 5 and not sb.ai_service.isHidden()
    sb.set_ai_service("ollama")
    assert sb.ai_service.currentData() == "ollama"
    win.media_page.refresh()                        # stejná kniha → namlouvání zůstane
    assert page.narrator is nar
    monkeypatch.setattr(win, "editor", None, raising=False)
    win.media_page.refresh()
    assert page.narrator is None and not win.media_page.b_audio.isEnabled()
    assert page.ribbon.count() == 7 and "otevřete knihu" in page.ribbon.widget(0).text().lower()
    ed.dirty = False
    ed.close()
    win.close()


def _png(w=640, h=480, color=(40, 90, 160)):
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


def test_title_cover_crops_to_2_3_and_writes_title():
    import io

    import book_images
    from PIL import Image

    plain = book_images.title_cover(_png(), "", "")
    titled = book_images.title_cover(_png(), "Strážce majáku", "Jan Novák")
    for data in (plain, titled):
        with Image.open(io.BytesIO(data)) as im:
            assert im.size == (1200, 1800)
    assert plain != titled


def test_cover_prompt_from_book_without_text():
    import image_ai as iai

    proj = {"outline": json.loads(json.dumps(OUTLINE))}
    p = iai.cover_prompt(proj, "akvarel")
    assert "Strážce majáku" in p and "mapu" in p and "akvarel" in p and "Bez textu" in p


def test_draw_cover_is_portrait(monkeypatch):
    import image_ai as iai

    seen = {}
    monkeypatch.setattr(iai, "draw", lambda prompt, engine, cfg, log, cancel: (seen.update(cfg), (b"x", ".png"))[1])
    assert iai.draw_cover("obálka", "sd-gpu", {"draw_engine": "sd-gpu"}, {}) == b"x"
    assert seen["portrait"] and seen["aspect"] == "2:3" and "text" in seen["sd_negative"]
    cmd = iai.sd_command(Path("sd"), Path("sd_turbo.safetensors"), "p", Path("o.png"), "sd-gpu", 1,
                         cfg={"portrait": True})
    w, h = int(cmd[cmd.index("-W") + 1]), int(cmd[cmd.index("-H") + 1])
    assert h > w


def test_editor_cover_menu_ai_cover(qapp, tmp_path, monkeypatch):
    import image_ai as iai
    import qt_cover
    from qt_editor import BookEditor

    proj = {"language": "čeština", "outline": json.loads(json.dumps(OUTLINE)), "author": "Jan Novák",
            "chapters": [{"text": "Text.", "summary": ""} for _ in OUTLINE["chapters"]]}
    path = tmp_path / "k.kniha.json"
    bw.save_project(path, proj)
    ed = BookEditor(proj, path, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    names = [a.text() for a in ed.cover_menu.actions()]
    assert names == ["🖼️ Vložit obrázek…", "🎨 Navrhnout obálku AI…"]
    monkeypatch.setattr(qt_cover, "confirm_downloads", lambda *a: True)
    monkeypatch.setattr(iai, "draw_cover", lambda *a, **k: _png())
    dlg = qt_cover.CoverAIDialog(ed.project, ed.app_cfg)
    assert dlg.title.text() == "Strážce majáku" and dlg.author.text() == "Jan Novák"
    assert not dlg.b_use.isEnabled()
    dlg.draw()
    for _ in range(300):
        qapp.processEvents()
        if not dlg.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert dlg.b_use.isEnabled() and dlg.result
    with_title = dlg.result
    dlg.with_text.setChecked(False)
    assert dlg.result != with_title
    ed.set_cover_data(dlg.result)
    assert ed.project.get("cover")
    dlg.deleteLater()
    ed.dirty = False
    ed.close()


def test_reader_scales_pixel_fonts_and_forces_theme_color(qapp):
    from qt_reader import THEMES, build_reader_doc

    para = "Kde jsi byla? zeptala se Emma tiše. " * 10
    html = f'<p><span style="font-size:16px; color:#f5ecd9; background-color:#f5ecd9">{para}</span></p>'
    proj = {"outline": json.loads(json.dumps(OUTLINE)), "chapters": [{"text": "x", "html": html}]}
    sizes = []
    for size in (9, 20):
        doc, _ = build_reader_doc(proj, {"size": size, "theme": "sepia"})
        b = doc.begin()
        while b.isValid() and "Emma" not in b.text():
            b = b.next()
        cf = b.begin().fragment().charFormat()
        sizes.append(cf.fontPointSize())
        assert cf.foreground().color() == QtGui.QColor(THEMES["sepia"][2])  # text nesplyne s pozadím
        assert cf.background().style() == QtCore.Qt.NoBrush
    assert sizes[1] > sizes[0] > 0                       # písmo v pixelech se mění s velikostí ve čtečce


@pytest.mark.parametrize("html", ['<p style="margin-left:2000px">{}</p>', '<p style="white-space:nowrap">{}</p>',
                                  '<pre>{}</pre>'])
def test_reader_keeps_indented_or_unwrapped_text_on_page(qapp, html):
    """Velké odsazení nebo řádky bez zalamování z úprav nesmí text odsunout mimo stránku čtečky."""
    from qt_reader import Reader

    para = "Kde jsi byla? zeptala se Emma tiše a dívala se z okna na déšť. " * 8
    proj = {"outline": json.loads(json.dumps(OUTLINE)), "chapters": [{"text": "", "html": html.format(para) * 8}]}
    r = Reader(proj, {"reader": {}}, lambda: None)
    r.resize(1000, 700)
    r.show()
    qapp.processEvents()
    v = r.view
    img = v.render(v.page_of(r.chapters[0][1]) + 1 if v.pages > 2 else 1).toImage()
    dark = sum(1 for y in range(0, img.height(), 8) for x in range(0, img.width(), 8)
               if QtGui.QColor(img.pixel(x, y)).lightness() < 120)
    assert dark > 200                                   # na stránce je vidět text
    r.close()


def test_reader_diagnosis_has_no_book_text(qapp, monkeypatch):
    from qt_reader import Reader

    secret = "Tajemná věta knihy, která nesmí do zprávy. " * 20
    proj = {"outline": json.loads(json.dumps(OUTLINE)),
            "chapters": [{"text": "", "html": f'<p style="margin-left:300px">{secret}</p>' * 5}]}
    r = Reader(proj, {"reader": {}}, lambda: None)
    r.resize(1000, 700)
    r.show()
    qapp.processEvents()
    rep = r.diagnosis()
    assert "Kapitola 1:" in rep and "max odsazení vlevo': 300" in rep and "prázdné strany: žádné" in rep
    assert "Tajemná" not in rep and "Strážce" not in rep
    r.show_diagnosis()
    assert QtWidgets.QApplication.clipboard().text() == rep
    r._diag_dialog.close()
    r.close()


def test_reader_rebuilds_once_after_first_show(qapp, monkeypatch):
    """Po prvním zobrazení se kniha sestaví znovu (jako změna písma) – kapitoly pak nezůstanou prázdné."""
    from qt_reader import Reader

    proj = {"outline": json.loads(json.dumps(OUTLINE)), "chapters": [{"text": "Bouře zuřila nad mořem. " * 50}]}
    r = Reader(proj, {"reader": {}}, lambda: None)
    calls = []
    orig = r.rebuild
    monkeypatch.setattr(r, "rebuild", lambda *a, **k: (calls.append(1), orig(*a, **k)))
    r.resize(900, 700)
    r.show()
    for _ in range(5):
        qapp.processEvents()
    r.hide()
    r.show()
    for _ in range(5):
        qapp.processEvents()
    assert calls == [1]
    r.close()


def test_reader_lays_out_every_paragraph_for_any_font(qapp, tmp_path):
    """Po úpravě obrázků na stránku zůstávala část odstavců nevysázená (prázdná stránka podle písma a velikosti)."""
    import random

    import book_images
    from qt_editor import BookEditor
    from qt_reader import Reader

    rnd = random.Random(1)
    words = "Emma Kira krabice sterilní laboratoř dveře chodba světlo tma ticho zeptala odpověděla".split()
    o = json.loads(json.dumps(OUTLINE))
    o["chapters"] = [{"title": f"Kapitola {i}"} for i in range(3)]
    proj = {"language": "čeština", "outline": o, "chapters": [
        {"text": "\n\n".join(" ".join(rnd.choice(words) for _ in range(rnd.randint(8, 120))) + "."
                             for _ in range(60))} for _ in range(3)]}
    proj["cover"] = book_images.add_image(proj, book_images.text_cover("X", "Y"), ".jpg")
    path = tmp_path / "k.kniha.json"
    bw.save_project(path, proj)
    ed = BookEditor(proj, path, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    for i in range(3):
        ed.select_chapter(i)
    ed.store_current()
    r = Reader(ed.project, {"reader": {}}, lambda: None)
    r.resize(1200, 820)
    r.show()
    qapp.processEvents()
    for font, size in (("serif", 9), ("serif", 13), ("sans", 11), ("sans", 16)):
        r.set_pref("font", font)
        r.set_pref("size", float(size))
        qapp.processEvents()
        b, unlaid = r.doc.begin(), 0
        while b.isValid():
            unlaid += b.length() > 1 and b.layout().lineCount() == 0
            b = b.next()
        assert unlaid == 0, (font, size, unlaid)
        assert all(r._page_has_ink(n) for n in range(1, r.view.pages - 1)), (font, size)
    r.close()
    ed.dirty = False
    ed.close()


def test_cover_dialog_copilot_clipboard_and_file(qapp, tmp_path, monkeypatch):
    """Copilot: popis do schránky + otevřít prohlížeč; obrázek zpět ze schránky nebo ze souboru → obálka."""
    import qt_cover

    opened = []
    monkeypatch.setattr(QtGui.QDesktopServices, "openUrl", lambda url: opened.append(url.toString()))
    cfg = {}
    dlg = qt_cover.CoverAIDialog({"outline": json.loads(json.dumps(OUTLINE)), "author": "Jan Novák"}, cfg)
    dlg.engine.setCurrentIndex(dlg.engine.findData(qt_cover.COPILOT))
    assert dlg.b_draw.text() == "🌐 Otevřít Copilot"
    dlg.draw()
    assert opened == [qt_cover.COPILOT_URL] and cfg["cover_engine"] == qt_cover.COPILOT
    clip = QtWidgets.QApplication.clipboard().text()
    assert "Strážce majáku" in clip and "2:3" in clip and "bez jakéhokoli textu" in clip
    dlg.paste_image()  # ve schránce je text, ne obrázek
    assert not dlg.b_use.isEnabled() and "Ve schránce není obrázek" in dlg.log.toPlainText()
    img = QtGui.QImage(512, 512, QtGui.QImage.Format_RGB32)
    img.fill(QtGui.QColor("#335577"))
    QtWidgets.QApplication.clipboard().setImage(img)
    dlg.paste_image()
    assert dlg.b_use.isEnabled() and dlg.result
    from PIL import Image
    import io as _io
    assert Image.open(_io.BytesIO(dlg.result)).size == (1200, 1800)
    bad = tmp_path / "x.png"
    bad.write_bytes(b"neni obrazek")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *a, **k: (str(bad), ""))
    first = dlg.result
    dlg.load_image()
    assert dlg.result == first and "není obrázek" in dlg.log.toPlainText()
    good = tmp_path / "y.png"
    good.write_bytes(_png())
    monkeypatch.setattr(QtWidgets.QFileDialog, "getOpenFileName", lambda *a, **k: (str(good), ""))
    dlg.load_image()
    assert dlg.result != first
    dlg2 = qt_cover.CoverAIDialog({}, cfg)  # volba se pamatuje
    assert dlg2.engine.currentData() == qt_cover.COPILOT
    dlg.deleteLater()
    dlg2.deleteLater()


def test_openrouter_login_and_pick_free_model(qapp, monkeypatch):
    """Nastavení → OpenAI-kompatibilní → 🔑 Přihlásit k OpenRouteru: klíč a adresa se vyplní a uloží,
    pak nabídka modelů zdarma nastaví Model."""
    import openrouter_auth as ora
    import qt_main

    w = qt_main.MainWindow()
    page = w.settings
    f = page.fields["openai"]
    f["model"].setText("")
    monkeypatch.setattr(ora, "login", lambda open_browser, cancel=None, log=None: "sk-or-v1-abc")
    monkeypatch.setattr(ora, "free_models", lambda: [("google/gemma-4-31b-it:free", "Gemma 4 31B"),
                                                     ("x/small:free", "Small")])
    monkeypatch.setattr(qt_main.SettingsPage, "_exec_menu", staticmethod(
        lambda menu, pos: next(a for a in menu.actions() if a.data() == "google/gemma-4-31b-it:free")))
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: None)
    page.openrouter_login(open_browser=lambda url: None)
    import time
    for _ in range(200):
        qapp.processEvents()
        if page.b_or_login.text().startswith("🔑") and w.cfg["engines"]["openai"].get("model"):
            break
        time.sleep(0.01)
    sect = w.cfg["engines"]["openai"]
    assert sect["api_key"] == "sk-or-v1-abc" and sect["url"] == ora.API_URL
    assert sect["model"] == "google/gemma-4-31b-it:free" and f["model"].text() == sect["model"]


def test_openrouter_paste_code_from_browser(qapp, monkeypatch):
    """Prohlížeč ukázal „localhost odmítl připojení“: vložená adresa s ?code=… dokončí přihlášení."""
    import openrouter_auth as ora
    import qt_main

    w = qt_main.MainWindow()
    page = w.settings
    page.fields["openai"]["model"].setText("x/model:free")
    monkeypatch.setattr(ora, "_pending_verifier", "VER")
    got = {}
    monkeypatch.setattr(ora, "exchange_code", lambda code, ver: got.update(code=code, ver=ver) or "sk-or-v1-z")
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    page.openrouter_paste_code("http://localhost:3000/?code=060ef8c0-c541-4d55-8185-6e33cb90226c")
    import time
    for _ in range(200):
        qapp.processEvents()
        if w.cfg["engines"]["openai"].get("api_key") == "sk-or-v1-z":
            break
        time.sleep(0.01)
    assert got == {"code": "060ef8c0-c541-4d55-8185-6e33cb90226c", "ver": "VER"}
    assert w.cfg["engines"]["openai"]["url"] == ora.API_URL


def test_gemini_pick_model(qapp, monkeypatch):
    """Nastavení → Gemini → 📋 Vybrat model…: vybraný model se nastaví a uloží."""
    import qt_main

    w = qt_main.MainWindow()
    page = w.settings
    monkeypatch.setattr(qt_main.SettingsPage, "_exec_menu", staticmethod(
        lambda menu, pos: next(a for a in menu.actions() if a.data() == "gemini-3.8-pro")))
    assert page.gemini_pick_model(models=[("gemini-3.8-flash", "Flash"), ("gemini-3.8-pro", "Pro")]) == "gemini-3.8-pro"
    assert w.cfg["engines"]["gemini"]["model"] == "gemini-3.8-pro"
    assert page.fields["gemini"]["model"].text() == "gemini-3.8-pro"


def test_work_panel_eta_after_resume(qapp, monkeypatch):
    """Navázání na rozepsanou knihu (proužek začíná na 50 %): odhad času jen z tempa tohoto běhu."""
    import time
    import qt_main

    p = qt_main.WorkPanel(show_log=False)
    now = [1000.0]
    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    p.set_busy(True)
    p.bar.setValue(500)          # 50 % hned na začátku (dřívější kapitoly)
    now[0] += 600
    p.bar.setValue(600)          # za 10 min dalších 10 % → zbývá 40 % ≈ 40 min
    assert p._eta == "zbývá asi 40 min" and "zbývá asi 40 min" in p.msg.text()


def test_book_info_bar_hides_and_returns_on_edit(qapp):
    """Napsat knihu: řádek se službou a odhadem se po pár sekundách skryje; úprava osnovy ho ukáže znovu.
    Když chybí klíč (⚠), zůstane."""
    import qt_main

    w = qt_main.MainWindow()
    b = w.book
    b.svc_status.setText("✓ klíč nastaven · model: x")
    b.flash_info()
    assert not b.info.isHidden() and b._info_timer.isActive()
    b._hide_info()
    assert b.info.isHidden()
    b.outline.setPlainText("1. Začátek — něco se stane")
    assert not b.info.isHidden()
    b.svc_status.setText("⚠ chybí klíč – otevřete ⚙ Nastavení")
    b._hide_info()
    assert not b.info.isHidden()


def test_kdp_dialog_print_cover_listing_reviews(qapp, tmp_path, monkeypatch):
    """📦 Vydat na Amazon KDP: tiskové PDF → počet stran → obálka; AI popis a rozbor recenzí se uloží ke knize."""
    import book_writer as bw
    import qt_kdp
    import qt_main
    from PySide6 import QtWidgets

    w = qt_main.MainWindow()
    b = w.book
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: None)
    b.open_kdp()  # bez knihy jen upozornění
    para = "<p>" + "Slunce zapadalo nad lesem a Jirka šel pomalu domů. " * 12 + "</p>"
    proj = {"outline": {"title": "Hlad a tma", "synopsis": "Jirka hledá cestu.",
                        "chapters": [{"title": f"K{i}", "summary": "s"} for i in range(8)]},
            "author": "Michal", "language": "čeština",
            "chapters": [{"title": f"K{i}", "text": "", "html": para * 25} for i in range(8)]}
    path = tmp_path / "kniha.kniha.json"
    bw.save_project(path, proj)
    b.project, b.path = proj, path
    b.bdir.setText(str(tmp_path))
    d = qt_kdp.KdpDialog(b)
    assert "Nejdřív uložte tiskové PDF" in d.cover_size.text()
    names = iter([str(tmp_path / "tisk"), str(tmp_path / "obalka.pdf")])
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (next(names), ""))
    f = d.save_interior()
    assert f.endswith("tisk.pdf") and d.pages > 24 and "stran" in d.print_info.text()
    assert "hřbet" in d.cover_size.text()
    assert d.save_cover().endswith("obalka.pdf") and "Uloženo" in d.cover_info.text()
    saved = bw.load_project(path)["kdp"]
    assert saved["pages"] == d.pages and saved["trim"] == "6x9"

    class FakeWriter:
        class backend:  # noqa: N801
            @staticmethod
            def complete(system, user, schema, max_tokens, cache=False):
                if "praised" in schema["properties"]:
                    return {"praised": ["napětí"], "missing": ["mapa"], "complaints": [], "suggestions": ["mapa lesa"]}
                return {"subtitle": "Noc v lese", "description": "<p>Háček.</p>",
                        "keywords": [f"slovo {i}" for i in range(7)], "categories": ["Kniha › Beletrie"]}

    def qt_wait(cond, secs=10):
        import time
        end = time.time() + secs
        while not cond() and time.time() < end:
            qapp.processEvents()
            time.sleep(0.02)
        assert cond()

    monkeypatch.setattr(b, "writer", lambda: FakeWriter())
    d.make_listing()
    qt_wait(lambda: d.subtitle.text() == "Noc v lese")
    assert d.kws[6].text() == "slovo 6" and "Háček." in d.back.toPlainText()
    assert bw.load_project(path)["kdp"]["keywords"][0] == "slovo 0"
    d.reviews.setPlainText("Kniha byla napínavá, ale chyběla mi mapa lesa a postavy byly ploché. " * 3)
    d.analyze()
    qt_wait(lambda: "Čtenářům chybělo" in d.review_out.toPlainText())
    d.suggestions_to_desc()
    assert "mapa lesa" in b.desc.toPlainText()


def test_book_reviewer_second_model(qapp, tmp_path, monkeypatch):
    """Redaktor: na kartě Rozsah a služba se vybere druhý model; 🧑‍🏫 Zkontrolovat kapitoly opraví napsané kapitoly."""
    import time

    import book_writer as bw
    import qt_main
    from PySide6 import QtWidgets

    w = qt_main.MainWindow()
    b = w.book
    w.cfg["engines"].setdefault("claude", {})["api_key"] = "sk-test"
    assert b.writer().reviewer is None and not b.review_mode.isEnabled()
    infos = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda *a, **k: infos.append(a[2]))
    proj = {"language": "čeština", "outline": {"title": "T", "chapters": [{"title": "A", "summary": "a"}]},
            "chapters": [{"text": "Odstavec chyba.", "summary": "a"}]}
    path = tmp_path / ("t" + bw.PROJECT_SUFFIX)
    bw.save_project(path, proj)
    b.project, b.path = proj, path
    b.update_buttons()
    assert b.b_review.isEnabled()
    b.do_review()  # bez redaktora → upozornění a přepnutí na kartu Rozsah a služba
    assert infos and b.ribbon.currentIndex() == b.scope_tab_index

    class Rev:
        name = "Gemini"

        def complete(self, system, user, schema, max_tokens, cache=False):
            return {"text": "Odstavec oprava.", "notes": ["chyba → oprava"]}

        def cost_summary(self):
            return "Gemini: hotovo"

    assert b.review_mode.currentData() == "suggest"  # výchozí: jen návrhy, rozhoduje autor
    b.reviewer.setCurrentIndex(b.reviewer.findData("gemini"))
    assert b.review_mode.isEnabled() and w.cfg["book_reviewer"] == "gemini"
    b.review_mode.setCurrentIndex(b.review_mode.findData("fix"))
    monkeypatch.setattr(b, "reviewer_backend", lambda lang: Rev())
    assert isinstance(b.writer().reviewer, Rev)
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda self: next(
        x for x in self.buttons() if self.buttonRole(x) == QtWidgets.QMessageBox.AcceptRole))
    monkeypatch.setattr(bw, "export", lambda *a, **k: [])
    b.do_review()
    end = time.time() + 10
    while b.busy and time.time() < end:
        qapp.processEvents()
        time.sleep(0.02)
    saved = bw.load_project(path)["chapters"][0]
    assert saved["text"] == "Odstavec oprava." and saved["original"] == "Odstavec chyba."
    assert saved["review"]["notes"] == ["chyba → oprava"]


def test_review_suggestions_in_editor(qapp, tmp_path, monkeypatch):
    """🧑‍🏫 Návrhy redaktora: návrhy podtržené v textu (vrstva, text se nemění), přijmout / odmítnout, Ctrl+Z."""
    from qt_editor import BookEditor
    from qt_review import ReviewDialog

    class Rev:
        name = "Gemini"

        def complete(self, system, user, schema, max_tokens, cache=False):
            assert schema is bw.REVIEW_SUGGEST_SCHEMA
            return {"suggestions": [
                {"kind": "překlep", "quote": "pes štěkal", "replacement": "pes štěkal", "reason": "x"},
                {"kind": "překlep", "quote": "kočka mňoukal", "replacement": "kočka mňoukala", "reason": "rod"},
                {"kind": "opakování", "quote": "velmi velmi", "replacement": "velmi", "reason": "dvakrát"},
                {"kind": "paradox", "quote": "Jan spal", "replacement": "Jan bděl", "reason": "v kap. 1 odjel"}]}

        def cost_summary(self):
            return ""

    monkeypatch.setattr(bw, "make_backend", lambda *a, **k: Rev())
    proj = {"language": "čeština", "outline": {"title": "T", "chapters": [{"title": "A", "summary": "a"}]},
            "chapters": [{"text": "Ráno pes štěkal a kočka mňoukal.\n\nBylo to velmi velmi divné. Jan spal.",
                          "summary": "a"}]}
    p = tmp_path / "r.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    ed.show()
    dlg = ReviewDialog(ed)
    dlg.show()
    assert dlg.list.count() == 0 and "žádné návrhy" in dlg.status.text()
    dlg.run(False)
    for _ in range(300):
        qapp.processEvents()
        if not dlg.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert dlg.list.count() == 4 and "4 návrhů čeká" in dlg.status.text()
    assert len(ed.text.extraSelections()) == 4                                   # vrstva nad textem
    assert "mňoukal." in ed.text.toPlainText()                                    # text se sám nezměnil
    dlg.list.setCurrentRow(1)
    assert ed.text.textCursor().position() == ed.text.toPlainText().index("kočka")
    assert dlg.accept_current()
    assert "kočka mňoukala." in ed.text.toPlainText() and ed.dirty
    assert ed.project["chapters"][0]["review"]["suggestions"][1]["status"] == "accepted"
    assert len(ed.text.extraSelections()) == 3
    ed.text.undo()                                                                 # Ctrl+Z vrátí přijatou opravu
    assert "kočka mňoukal." in ed.text.toPlainText()
    dlg.list.setCurrentRow(3)
    dlg.reject_current()
    assert ed.project["chapters"][0]["review"]["suggestions"][3]["status"] == "rejected"
    dlg.accept_all()
    assert "velmi divné" in ed.text.toPlainText() and "velmi velmi" not in ed.text.toPlainText()
    assert "Jan spal" in ed.text.toPlainText() and bw.open_suggestions(ed.project) == 0
    dlg.close()
    assert ed.text.extraSelections() == []
    ed.dirty = False
    ed.close()


def test_cover_daily_limit_offers_copilot(qapp, monkeypatch):
    """Obálka: Gemini vyčerpal denní limit → okno nabídne Microsoft Copilot nebo Stable Diffusion (procesor)."""
    import image_ai as iai
    import qt_cover

    cfg = {"engines": {"gemini": {"api_key": "k"}}, "cover_engine": "gemini"}
    dlg = qt_cover.CoverAIDialog({"outline": {"title": "T", "chapters": []}}, cfg)
    dlg.engine.setCurrentIndex(dlg.engine.findData("gemini"))
    monkeypatch.setattr(qt_cover, "confirm_downloads", lambda *a: True)
    monkeypatch.setattr(iai, "draw_cover", lambda *a, **k: (_ for _ in ()).throw(
        iai.ImageError("Gemini: vyčerpaný denní limit\n\n" + iai.DAILY_ADVICE, daily=True)))
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda self: next(
        x for x in self.buttons() if self.buttonRole(x) == QtWidgets.QMessageBox.AcceptRole))
    dlg.prompt.setPlainText("hrad v mlze")
    dlg.draw()
    for _ in range(300):
        qapp.processEvents()
        if not dlg.busy:
            break
        QtCore.QThread.msleep(10)
    qapp.processEvents()
    assert dlg.engine.currentData() == qt_cover.COPILOT and "Copilot" in dlg.log.toPlainText()


def test_check_fonts_unifies_by_first_chapter(qapp, tmp_path, monkeypatch):
    """🔤 Kontrola písma: vzor je 1. kapitola; jiné písmo jinde ukáže a sjednotí (tučné zůstane, ↩️ vrátí)."""
    from qt_editor import BookEditor, chapter_fonts

    proj = {"language": "čeština", "outline": {"title": "T", "chapters": [{"title": "A"}, {"title": "B"}, {"title": "C"}]},
            "chapters": [
                {"text": "a", "html": '<p><span style="font-family:Georgia; font-size:12pt">Prvni kapitola text.</span></p>'},
                {"text": "b", "html": '<p><span style="font-family:Georgia; font-size:12pt">Druha stejne.</span></p>'},
                {"text": "c", "html": '<h2>Nadpis</h2><p><span style="font-family:Arial; font-size:15pt">Treti </span>'
                                      '<span style="font-family:Arial; font-size:15pt; font-weight:700">tucne</span></p>'}]}
    p = tmp_path / "f.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    ref, bad = ed.font_report()
    assert ref == ("Georgia", 12.0) and [i for i, _ in bad] == [2]
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", lambda self: 0)
    monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda self: next(
        (x for x in self.buttons() if self.buttonRole(x) == QtWidgets.QMessageBox.AcceptRole), None))
    ed.check_fonts()
    html = ed.project["chapters"][2]["html"]
    assert set(chapter_fonts(html)) == {("Georgia", 12.0)} and "font-weight:700" in html and ed.dirty
    assert ed.font_report()[1] == []
    ed.undo_last()
    assert ("Arial", 15.0) in chapter_fonts(ed.project["chapters"][2]["html"])
    ed.dirty = False
    ed.close()


def test_book_write_waits_on_overload_then_offers_written(qapp, tmp_path, monkeypatch):
    """Napsat knihu: Gemini přetížená (HTTP 503) → počká a píše dál; když to vzdá, nabídne napsané kapitoly."""
    import book_writer as bw
    import qt_main

    win = qt_main.MainWindow()
    b = win.book
    outline = {"title": "T", "synopsis": "", "characters": [],
               "chapters": [{"title": f"K{i}", "summary": ""} for i in range(3)]}
    b.bdir.setText(str(tmp_path))
    b.nchap.setValue(3)
    b.new_project(outline)
    b.outline.setPlainText(bw.outline_to_text(outline))
    calls = []

    class W:
        reviewer = None

        class backend:
            @staticmethod
            def cost_summary():
                return "Google Gemini: 1 vstupních + 1 výstupních tokenů"

        def estimate(self, *a):
            return "odhad"

        def write(self, proj, path, progress):
            calls.append(1)
            if len(proj["chapters"]) < 1:
                proj["chapters"].append({"text": "Kapitola jedna.", "summary": "a"})
            if len(calls) < 3 or len(calls) > 3:
                raise bw.BookError("Gemini: služba je přetížená nebo mimo provoz (HTTP 503).")
            proj["chapters"] += [{"text": "Dva.", "summary": "b"}, {"text": "Tři.", "summary": "c"}]

    monkeypatch.setattr(b, "writer", lambda *a, **k: W())
    monkeypatch.setattr(qt_main.BookPage, "OVERLOAD_WAITS", (0, 0))
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", lambda *a, **k: QtWidgets.QMessageBox.Yes
                        if "Napsat" in str(a[2]) else QtWidgets.QMessageBox.No)
    monkeypatch.setattr(bw, "export", lambda proj, *a, **k: [str(tmp_path / f"T{len(proj['chapters'])}.docx")])

    def wait():
        for _ in range(500):
            qapp.processEvents()
            if not b.busy:
                break
            QtCore.QThread.msleep(10)
        qapp.processEvents()

    b.do_write()
    wait()
    log = b.logv.toPlainText()
    assert len(calls) == 3 and log.count("zkusím psát dál") == 2 and "T3.docx" in log
    # znovu: přetížení nepřestane → po čekání okno s napsanými kapitolami → Uložit napsané
    b.project["chapters"] = b.project["chapters"][:1]
    calls[:] = [1, 1, 1]
    shown = []

    def pick(self):
        shown.append(self.text())
        return 0

    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", pick)
    monkeypatch.setattr(QtWidgets.QMessageBox, "clickedButton", lambda self: next(
        x for x in self.buttons() if "Uložit napsané" in x.text()))
    b.do_write()
    wait()
    assert shown and "1 z 3 kapitol" in shown[0] and "Uloženo (1 z 3 kapitol)" in b.logv.toPlainText()
    win.close()


def test_send_voice_to_phone_button(qapp, monkeypatch, tmp_path):
    import cloud_sync
    import qt_cloud
    import qt_main
    import tts_win
    from PySide6 import QtWidgets
    win = qt_main.MainWindow()
    st = win.settings
    msgs = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "information", lambda _p, _t, text, *a, **k: msgs.append(text))
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda _p, _t, text, *a, **k: msgs.append("⚠" + text))
    monkeypatch.setattr(tts_win, "piper_installed", lambda lang=None: [])
    st.send_voice_to_phone()
    assert "Zatím tu není žádný hlas" in msgs[-1]
    model = tmp_path / "muj.onnx"
    model.write_bytes(b"ONNX")
    (tmp_path / "muj.onnx.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr(tts_win, "piper_installed", lambda lang=None: [{"label": "Muj (vlastní hlas)", "model": str(model)}])
    monkeypatch.setattr(qt_cloud, "storage_from_cfg", lambda cfg: None)
    st.send_voice_to_phone()
    assert "Google Disk nebo Synology" in msgs[-1]
    sent = []

    class Store:
        name = "Google Disk"

    monkeypatch.setattr(qt_cloud, "storage_from_cfg", lambda cfg: Store())
    monkeypatch.setattr(cloud_sync, "send_voice", lambda s, m, prog=None: (sent.append(m), prog(4, 4)))
    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *a, **k: (a[3][0], True))
    monkeypatch.setattr(qt_main, "run_bg", lambda fn, done, owner=None: done(fn(), None))
    st.send_voice_to_phone()
    qapp.processEvents()
    assert sent == [str(model)] and "Z Disku / Synology" in msgs[-1]
    assert st.b_phone_voice.isEnabled()


def test_service_key_is_saved_right_after_pasting(qapp, monkeypatch, tmp_path):
    """Klíč vložený do Nastavení se uloží hned (i bez „Uložit nastavení“) – po zavření nebo aktualizaci zůstane."""
    import app as core
    import qt_main
    monkeypatch.setattr(core, "config_path", lambda: tmp_path / "config.json")
    win = qt_main.MainWindow()
    key = win.settings.fields["azure_speech"]["api_key"]
    key.setText("abc123klic")
    key.editingFinished.emit()
    assert core.load_config()["engines"]["azure_speech"]["api_key"] == "abc123klic"
    assert "abc123klic" not in core.config_path().read_text(encoding="utf-8")  # uložený zašifrovaně / zakódovaně
    win.close()


def test_repeated_paragraph_found_and_deleted_in_editor(qapp, tmp_path):
    """🔁 Najít opakování: odstavec napsaný dvakrát (i v jiné kapitole) se označí; Přijmout smaže druhý výskyt
    i s prázdným řádkem, první zůstane; Ctrl+Z vrátí."""
    from qt_editor import BookEditor
    from qt_review import ReviewDialog

    a = "Anna vyšla z domu a zamířila k přístavu, kde na ni čekal Petr s lodí. Moře bylo klidné."
    b = "Vítr se zvedl a racci křičeli nad hlavou, když loď vyplouvala z přístavu ven na moře."
    proj = {"language": "čeština", "outline": {"title": "T", "chapters": [{"title": "A"}, {"title": "B"}]},
            "chapters": [{"text": f"{a}\n\n{b}\n\n{a}\n\nKonec první.", "summary": "a"},
                         {"text": f"Začátek druhé kapitoly je tady a je dost dlouhý na odstavec.\n\n{b}",
                          "summary": "b"}]}
    p = tmp_path / "r.kniha.json"
    bw.save_project(p, proj)
    ed = BookEditor(proj, p, None, text_assist={}, save_options=lambda: None, app_cfg={"engines": {}})
    ed.show()
    dlg = ReviewDialog(ed)
    dlg.show()
    dlg.find_repeats()
    assert "2×" in dlg.status.text() and "1, 2" in dlg.status.text()
    assert dlg.list.count() == 1 and "smazat" in dlg.list.item(0).text()
    text = ed.text.toPlainText()
    sels = ed.text.extraSelections()
    assert sels[0].cursor.selectionStart() == text.index(a, 1)            # označený je DRUHÝ výskyt
    assert dlg.accept_current()
    assert ed.text.toPlainText().count(a) == 1 and "\n\n\n" not in ed.text.toPlainText()
    assert ed.text.toPlainText().split("\n") == [a, b, "Konec první."]
    ed.text.undo()
    assert ed.text.toPlainText().count(a) == 2
    dlg.find_repeats()                                                    # znovu se nepřidá
    assert sum(1 for s in proj["chapters"][0]["review"]["suggestions"] if s["kind"] == "opakování") == 1
    ed.chapters.setCurrentRow(1)
    qapp.processEvents()
    assert dlg.list.count() == 1 and "kapitole 1" in dlg.list.item(0).text()
    dlg.accept_all()
    assert b not in ed.text.toPlainText()
    dlg.close()
    ed.dirty = False
    ed.close()


def _wait(qapp, cond, n=200):
    import time
    for _ in range(n):
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_local_models_same_picker_for_ollama_and_llamacpp(qapp, monkeypatch):
    """Ollama i llama.cpp: stejný rozbalovací seznam (✓ stažené, ⬇ ke stažení) a ⬇ Stáhnout; Ollama ukáže
    i modely stažené příkazem (hf.co/…) a seznam kvůli tomu Ollamu nespouští."""
    import free_engines
    import llama_local
    import qt_main
    from qt_models import ModelPicker

    q3 = "hf.co/unsloth/gemma-3-12b-it-GGUF:Q3_K_M"
    monkeypatch.setattr(free_engines, "ollama_models", lambda url: ["gemma3:4b", q3])
    w = qt_main.MainWindow()
    po, pl = w.settings.fields["ollama"]["model"], w.settings.fields["llamacpp"]["model"]
    assert isinstance(po, ModelPicker) and isinstance(pl, ModelPicker)
    po.refresh()
    assert _wait(qapp, lambda: po.combo.findData(q3) >= 0)
    texts = [po.combo.itemText(i) for i in range(po.combo.count())]
    assert "✓ gemma3:4b" in texts and any(t.startswith("⬇ gemma4:12b") for t in texts)
    po.combo.setCurrentIndex(po.combo.findData(q3))
    po.combo.activated.emit(po.combo.currentIndex())
    assert w.cfg["engines"]["ollama"]["model"] == q3 and po.b_dl.text() == "✓ Staženo"
    po.combo.setEditText("muj-model:7b")                                 # vlastní název jde napsat
    po.combo.lineEdit().editingFinished.emit()
    assert w.cfg["engines"]["ollama"]["model"] == "muj-model:7b"
    w.settings.collect()
    assert w.cfg["engines"]["ollama"]["model"] == "muj-model:7b"
    # llama.cpp: stažený soubor = ✓
    f = llama_local.models_dir() / llama_local.MODELS["qwen3-8b"][2]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_bytes(b"x")
    pl.refresh()
    i = pl.combo.findData("qwen3-8b")
    assert pl.combo.itemText(i).startswith("✓") and pl.combo.itemText(pl.combo.findData("eurollm-9b")).startswith("⬇")
    pl.combo.setCurrentIndex(i)
    pl.combo.activated.emit(i)
    assert w.cfg["engines"]["llamacpp"]["model"] == "qwen3-8b" and not pl.b_dl.isEnabled()
    # Psaní knihy: stejný model
    b = w.book
    b.service.setCurrentIndex(b.service.findData("llamacpp"))
    assert b.omodel.currentData() == "qwen3-8b" and b.omodel.currentText().startswith("✓ Qwen 3 8B")
    i = b.omodel.findData("eurollm-9b")                                    # EuroLLM jde vybrat i u psaní knihy
    assert b.omodel.itemText(i).startswith("⬇ EuroLLM 9B")
    b.omodel.setCurrentIndex(i)
    b.omodel.activated.emit(i)
    assert w.cfg["engines"]["llamacpp"]["model"] == "eurollm-9b" and pl.value() == "eurollm-9b"


def test_download_console_closes_after_success(qapp, monkeypatch):
    """⬇ Stáhnout: výpis jako příkazový řádek pod tlačítky v Nastavení; po stažení se schová a model je ✓
    a nastavený. Při chybě zůstane s chybou."""
    import free_engines
    import qt_main
    import qt_models

    monkeypatch.setattr(qt_models, "HIDE_AFTER_MS", 10)
    monkeypatch.setattr(free_engines, "ollama_models", lambda url: [])
    pulled = []

    def pull(url, m, prog, cancel=None):
        pulled.append(m)
        for st, f in (("pulling manifest", None), ("pulling abc", 0.5), ("pulling abc", 1.0), ("success", None)):
            prog(st, f)

    monkeypatch.setattr(free_engines, "ollama_pull", pull)
    w = qt_main.MainWindow()
    po = w.settings.fields["ollama"]["model"]
    po.refresh()
    po.set_value("gemma4:12b")
    dlg = po.download()
    assert not dlg.isHidden() and dlg.window() is w.settings.window()        # v Nastavení, ne zvláštní okno
    assert _wait(qapp, lambda: dlg.isHidden())
    out = dlg.out.toPlainText()
    assert "> ollama pull gemma4:12b" in out and "pulling abc (50 %)" in out and "pulling abc (100 %)" in out
    assert "✓ gemma4:12b" in out
    assert pulled == ["gemma4:12b"] and dlg.ok and w.cfg["engines"]["ollama"]["model"] == "gemma4:12b"
    assert po.b_dl.text() == "✓ Staženo"

    def broken(url, m, prog, cancel=None):
        raise free_engines.EngineError("Ollama: model nenalezen")

    monkeypatch.setattr(free_engines, "ollama_pull", broken)
    po.set_value("gemma3:4b")
    dlg = po.download()
    assert _wait(qapp, lambda: "✗" in dlg.out.toPlainText())
    qapp.processEvents()
    assert not dlg.isHidden() and dlg.b_stop.text() == "Zavřít" and not dlg.ok
    dlg.b_stop.click()
    assert dlg.isHidden()
