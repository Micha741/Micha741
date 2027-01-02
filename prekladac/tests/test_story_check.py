"""🧭 Souvislost a děj: časová osa, mapa postav, rozpory a jen změněné kapitoly při další kontrole."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pytest  # noqa: E402
import book_writer as bw  # noqa: E402
import story_check as sc  # noqa: E402


class Fake:
    name = "Fake"

    def __init__(self):
        self.calls = []

    def complete(self, system, user, schema, max_tokens, cache=False):
        self.calls.append(user)
        if schema is sc.THREADS_SCHEMA:
            return {"issues": [{"kind": "děj", "quote": "", "problem": "Ztracený klíč z kap. 1 se nevyřešil.",
                                "fix": "Vysvětlit v poslední kapitole."}]}
        n = user.count("Kap. ") + 1  # kolik kapitol už je v přehledu
        if "KAPITOLA 1:" in user:
            return {"when": "pondělí ráno", "place": "mlýn", "characters": ["Anna", "Petr (mlynář)"],
                    "events": ["Anna najde klíč"], "details": ["Anna má modré oči"], "opened": ["Čí je klíč?"],
                    "closed": [], "issues": []}
        return {"when": "neděle předtím", "place": "les", "characters": ["anna"], "events": [f"událost {n}"],
                "details": [], "opened": [], "closed": [],
                "issues": [{"kind": "postava", "quote": "hnědýma očima", "problem": "V kap. 1 má Anna modré oči.",
                            "fix": "Změnit na modré."}, {"kind": "nesmysl", "quote": "", "problem": "x", "fix": ""}]}


def project():
    return {"language": "čeština", "outline": {"title": "Mlýn", "synopsis": "Příběh o mlýně.",
                                               "chapters": [{"title": "Klíč"}, {"title": "Les"}, {"title": "Konec"}]},
            "facts": "- Anna: dcera mlynáře", "chapters": [{"text": "Anna našla klíč."},
                                                          {"text": "Anna se dívala hnědýma očima."},
                                                          {"text": "Konec příběhu."}]}


def test_run_builds_map_issues_and_threads():
    p, b = project(), Fake()
    m = sc.run(b, p, log=lambda m: None)
    assert len(b.calls) == 4 and len(m["chapters"]) == 3
    assert "Anna má modré oči" in b.calls[1] and "pondělí ráno" in b.calls[1]          # fakta jdou dál
    assert "dcera mlynáře" in b.calls[0] and "Příběh o mlýně" in b.calls[0]
    issues = sc.all_issues(p)
    assert [x["chapter"] for x in issues] == [1, 1, 2, 2, -1]
    assert issues[1]["kind"] == "jiné" and issues[-1]["kind"] == "děj"
    names, seen = sc.characters_map(p)
    assert names == ["Anna", "Petr"] and seen["Anna"] == {0, 1, 2}                       # „anna“ = „Anna“
    assert sc.stale_from(p) == 3
    html = sc.report_html(p)
    assert "pondělí ráno" in html and "Možné rozpory (5)" in html and "●" in html


def test_only_changed_chapters_are_rechecked():
    p, b = project(), Fake()
    sc.run(b, p, log=lambda m: None)
    b.calls.clear()
    sc.run(b, p, log=lambda m: None)
    assert b.calls == []                                                                # nic se nezměnilo
    p["chapters"][1]["text"] = "Anna se dívala modrýma očima."
    assert sc.stale_from(p) == 1
    sc.run(b, p, log=lambda m: None)
    assert len(b.calls) == 3 and "KAPITOLA 2:" in b.calls[0]                            # kap. 2, 3 a linky
    b.calls.clear()
    sc.run(b, p, full=True, log=lambda m: None)
    assert len(b.calls) == 4


def test_cancel_keeps_finished_chapters():
    import threading

    import pytest

    p, b, cancel = project(), Fake(), threading.Event()
    orig = b.complete

    def stop_after_first(*a, **k):
        cancel.set()
        return orig(*a, **k)

    b.complete = stop_after_first
    with pytest.raises(sc.Cancelled):
        sc.run(b, p, log=lambda m: None, cancel=cancel)
    assert sc.story_map(p)[0]["when"] == "pondělí ráno" and sc.stale_from(p) == 1


def test_empty_book_raises():
    import pytest

    import book_writer as bw

    with pytest.raises(bw.BookError):
        sc.run(Fake(), {"chapters": [{"text": " "}]})


@pytest.mark.parametrize("ctx", [8192, 16384])
def test_llamacpp_prompt_fits_context(ctx):
    """llama.cpp (pevný kontext): dlouhá kapitola, fakta a časová osa se zkrátí, ať se zadání i odpověď vejdou
    (dřív „request (19030 tokens) exceeds the available context size (16384 tokens)“)."""
    import free_engines as fe
    import llama_local

    seen = []

    class B:
        engine = fe.LlamaCppEngine("čeština", "", {})

        def complete(self, system, user, schema, max_tokens, cache=False):
            seen.append((system, user, max_tokens))
            return {"when": "", "place": "", "characters": [], "events": [], "details": [], "opened": [],
                    "closed": [], "issues": []}

    long = "Anna šla lesem a potkala Petra u staré studny. " * 1500
    proj = {"outline": {"synopsis": "Příběh. " * 100, "chapters": [{"title": f"K{i}"} for i in range(12)]},
            "facts": "- Anna Nováková: hrdinka, sestra Petra\n" * 400,
            "chapters": [{"text": long} for _ in range(12)]}
    earlier = [{"when": "ráno " * 20, "place": "les " * 20, "characters": ["Anna"] * 10, "events": ["děj " * 40] * 6,
                "details": ["fakt " * 30] * 10, "opened": [], "closed": []} for _ in range(11)]
    llama_local.SETTINGS["ctx"] = str(ctx)
    try:
        sc.check_chapter(B(), proj, 11, earlier)
        system, user, answer = seen[-1]
        assert (len(system) + len(user)) / bw.CHARS_PER_TOKEN + answer <= ctx
        assert "KAPITOLA 12" in user and "Anna šla lesem" in user and "ÚKOL" in user
        sc.check_threads(B(), proj, earlier)
        system, user, answer = seen[-1]
        assert (len(system) + len(user)) / bw.CHARS_PER_TOKEN + answer <= ctx
    finally:
        llama_local.SETTINGS["ctx"] = "8192"
