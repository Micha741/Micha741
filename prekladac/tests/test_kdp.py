"""Vydání na Amazon KDP: rozměry, tiskové PDF, obálka s hřbetem, popis pro Amazon, rozbor recenzí."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import kdp  # noqa: E402


@pytest.fixture(autouse=True, scope="module")
def _qapp():
    """Qt tiskne PDF – plnou aplikaci (QApplication), ať ji později mohou použít i testy oken."""
    from PySide6 import QtWidgets

    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def project(chapters=12, paras=25):
    para = "<p>" + "Slunce zapadalo nad lesem a Jirka šel pomalu domů. " * 12 + "</p>"
    return {"outline": {"title": "Hlad a tma", "synopsis": "Jirka hledá cestu domů.",
                        "characters": [{"name": "Jirka", "description": "kluk"}],
                        "chapters": [{"title": f"Kapitola {i}", "summary": f"děj {i}"} for i in range(chapters)]},
            "author": "Michal Test", "language": "čeština", "style": "dobrodružný",
            "chapters": [{"title": f"Kapitola {i}", "text": "", "html": para * paras} for i in range(chapters)]}


def test_margins_and_spine_follow_kdp_tables():
    assert kdp.inside_margin(24) == 0.375 and kdp.inside_margin(151) == 0.5 and kdp.inside_margin(301) == 0.625
    assert kdp.inside_margin(800) == 0.875
    w, h, spine = kdp.cover_size("6x9", 200, "white")
    assert spine == pytest.approx(0.4504) and w == pytest.approx(0.25 + 12 + 0.4504) and h == pytest.approx(9.25)
    assert kdp.spine_width(100, "cream") == pytest.approx(0.25)


def test_interior_pdf_has_trim_size_and_page_count(tmp_path):
    import ebook
    from pypdf import PdfReader

    b = ebook.from_project(project())
    b.cover = None
    dst = tmp_path / "vnitrek.pdf"
    res = kdp.write_interior_pdf(b, dst, "6x9")
    r = PdfReader(str(dst))
    box = r.pages[0].mediabox
    assert len(r.pages) == res["pages"] > kdp.MIN_PAGES
    assert float(box.width) / 72 == pytest.approx(6.0, abs=0.01) and float(box.height) / 72 == pytest.approx(9.0, abs=0.01)
    def text(i):
        return " ".join(r.pages[i].extract_text().split())

    if text(0):  # PDF z Qt ve Windows nemá text čitelný pro pypdf – tam stačí rozměry a počet stran
        assert "Hlad a tma" in text(0) and "Všechna práva vyhrazena" in text(1)
        assert "Kapitola 0" in text(2)
    assert res["inside"] == kdp.inside_margin(res["pages"])


def test_short_book_warns_about_minimum(tmp_path):
    import ebook

    b = ebook.from_project(project(chapters=1, paras=2))
    res = kdp.write_interior_pdf(b, tmp_path / "k.pdf", "5x8")
    assert res["pages"] < kdp.MIN_PAGES and any("nejméně" in w for w in res["warnings"])


def test_cover_pdf_size_and_spine_text(tmp_path):
    import book_images
    from pypdf import PdfReader

    dst = tmp_path / "obalka.pdf"
    res = kdp.write_cover_pdf(dst, "6x9", 300, "cream", book_images.text_cover("A", "B"), "Hlad a tma", "Michal",
                              "Anotace knihy. " * 30)
    box = PdfReader(str(dst)).pages[0].mediabox
    assert float(box.width) / 72 == pytest.approx(res["width"], abs=0.01) == pytest.approx(12.25 + 0.75, abs=0.01)
    assert float(box.height) / 72 == pytest.approx(9.25, abs=0.01)
    text = " ".join(PdfReader(str(dst)).pages[0].extract_text().split())
    if text:  # (ve Windows bez čitelného textu)
        assert "Anotace knihy" in text and "Hlad a tma" in text  # zadní strana + hřbet
    thin = kdp.write_cover_pdf(tmp_path / "t.pdf", "6x9", 40, "white", None, "Hlad", "Michal")
    assert any("bez textu" in w for w in thin["warnings"])
    with pytest.raises(kdp.KdpError):
        kdp.write_cover_pdf(tmp_path / "x.pdf", "6x9", 10)


class FakeBackend:
    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def complete(self, system, user, schema, max_tokens, cache=False):
        self.calls.append((system, user))
        return self.answer


def test_listing_is_cleaned_for_kdp():
    be = FakeBackend({"subtitle": "Dobrodružství  v lese",
                      "description": '<p onclick="x">Silný <b>háček</b></p><script>bad()</script><a href="u">odkaz</a>',
                      "keywords": ["dobrodružství pro děti", "BESTSELLER thriller", "kniha zdarma", "les, tma",
                                   "dobrodružství pro děti", "x" * 80, "návrat domů", "kluk v lese", "noc", "deváté"],
                      "categories": ["Kniha › Beletrie › Dobrodružné", "Kniha › Děti", "c", "d"]})
    res = kdp.make_listing(be, project())
    assert res["description"] == "<p>Silný <b>háček</b></p>bad()odkaz"
    assert res["subtitle"] == "Dobrodružství v lese"
    assert res["keywords"][:2] == ["dobrodružství pro děti", "les tma"] and len(res["keywords"]) == 7
    assert all(len(k) <= kdp.KEYWORD_MAX for k in res["keywords"]) and len(res["categories"]) == 3
    system, user = be.calls[0]
    assert "Hlad a tma" in user and "děj 3" in user and "Slunce zapadalo" not in user  # ne celý text knihy
    warn = kdp.listing_warnings({"description": "x", "keywords": ["hlad v lese"]}, "Hlad a tma")
    assert any("Klíčových slov je 1" in w for w in warn) and any("z názvu" in w for w in warn)


def test_reviews_analysis():
    be = FakeBackend({"praised": ["napětí"], "missing": ["mapa"], "complaints": ["chyby"], "suggestions": ["přidat mapu"]})
    with pytest.raises(kdp.KdpError):
        kdp.analyze_reviews(be, "krátké")
    res = kdp.analyze_reviews(be, "Recenze: kniha byla napínavá, ale chyběla mi mapa a bylo tam dost chyb. " * 3,
                              project())
    assert res["suggestions"] == ["přidat mapu"] and "OSNOVA NOVÉ KNIHY" in be.calls[0][1]
    text = kdp.reviews_text(res)
    assert "Čtenářům chybělo" in text and "• mapa" in text


def test_back_text_from_listing_html():
    p = project()
    p["kdp"] = {"description": "<p>První <b>věta</b>.</p><ul><li>bod</li></ul>"}
    assert kdp.plain_back_text(p) == "První věta.\n• bod"
    assert kdp.plain_back_text(project()) == "Jirka hledá cestu domů."
