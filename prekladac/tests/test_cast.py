"""Vícehlasá audiokniha: přímá řeč, mluvčí, pohlaví, hlasy postav a AI."""
import math
import struct
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audiobook as ab  # noqa: E402
import cast as cs  # noqa: E402

PARAS = ["Bylo ráno.", "– Kam jdeš? – zeptala se Marie. – Domů.", "– Proč? – řekl Petr.", "– Protože musím.",
         "– To nechápu.", "„Pojď sem,“ zavolal táta. „Hned!“", "Marie řekla: „Dobře.“", "Pak odešli."]
CAST = {"Marie": {"gender": "f"}, "Petr": {"gender": "m"}}
ROLES = {"narrator": "jirka", "male": "antonin", "female": "vlasta"}


def test_split_dash_and_quotes():
    assert cs.split_paragraph("– Pojď sem, – řekl Petr, – hned!") == [
        {"k": "s", "t": "Pojď sem,"}, {"k": "n", "t": "řekl Petr,"}, {"k": "s", "t": "hned!"}]
    assert cs.split_paragraph("„Ahoj,“ řekla. »Nazdar.«") == [
        {"k": "s", "t": "Ahoj,"}, {"k": "n", "t": "řekla."}, {"k": "s", "t": "Nazdar."}]
    assert cs.split_paragraph("Jen vypravěč – a pomlčka uprostřed.") == [
        {"k": "n", "t": "Jen vypravěč – a pomlčka uprostřed."}]


def test_attribute_names_gender_and_turns():
    rows = cs.attribute(PARAS, CAST)
    who = [[s.get("who") for s in r if s["k"] == "s"] for r in rows]
    assert who == [[], ["Marie", "Marie"], ["Petr"], ["Marie"], ["Petr"], ["@m", "@m"], ["Marie"], []]
    plan = cs.plan_paragraphs(PARAS, CAST, ROLES)
    assert plan[1] == [("Kam jdeš?", "vlasta"), ("zeptala se Marie.", "jirka"), ("Domů.", "vlasta")]
    assert plan[0] == [("Bylo ráno.", "jirka")]
    # vlastní hlas postavy, postava čtená vypravěčem
    roles = dict(ROLES, chars={"Petr": "chirp_puck", "Marie": cs.NARRATOR})
    assert cs.voice_for("Petr", CAST, roles) == "chirp_puck" and cs.voice_for("Marie", CAST, roles) == "jirka"
    assert cs.voice_for(None, CAST, roles) == "jirka" and cs.voice_for("@f", CAST, roles) == "vlasta"


def test_gender_and_cast_from_outline_and_text():
    assert cs.gender_of("Babička", "stará moudrá žena") == "f"
    assert cs.gender_of("Kazimír", "drak, který neumí létat") == "m"
    assert cs.gender_of("Jana Nováková") == "f" and cs.gender_of("Honza") == "m" and cs.gender_of("Eliška") == "f"
    proj = {"outline": {"characters": [{"name": "Kazimír", "description": "malý drak"},
                                       {"name": "Rozárka", "description": "statečná dívka"}]}}
    assert cs.cast_from_outline(proj) == {"Kazimír": {"gender": "m"}, "Rozárka": {"gender": "f"}}
    found = cs.find_characters([PARAS * 3])
    assert found["Marie"]["gender"] == "f" and found["Petr"]["gender"] == "m"


def test_ai_attribute_uses_backend_and_keeps_names():
    calls = []

    def complete(system, user, schema, max_tokens):
        calls.append(user)
        return {"lines": [{"id": "1:0", "speaker": "Marie", "gender": "f"},
                          {"id": "3:0", "speaker": "Marii", "gender": "f"},     # jiný pád → stejná postava
                          {"id": "4:0", "speaker": "strážný", "gender": "m"},
                          {"id": "99:0", "speaker": "Nikdo", "gender": "m"}]}  # neexistující replika

    amap, new = cs.ai_attribute(PARAS, CAST, complete)
    assert amap == {"1:0": "Marie", "3:0": "Marie", "4:0": "strážný"} and new == {"strážný": {"gender": "m"}}
    assert "[R 1:0] „Kam jdeš?“" in calls[0] and "Marie (žena)" in calls[0]
    rows = cs.attribute(PARAS, {**CAST, **new}, amap)
    assert rows[4][0]["who"] == "strážný" and rows[3][0]["who"] == "Marie"


def test_state_roundtrip_and_ai_invalidated_by_edit():
    proj = {"outline": {"characters": [{"name": "Marie", "description": "dívka"}]}}
    st = cs.state(proj)
    st["chars"]["Petr"] = {"gender": "m", "voice": "chirp_puck"}
    st["ai"]["0"] = {"hash": cs.text_hash(PARAS), "map": {"4:0": "Petr"}}
    st["enabled"] = True
    cs.save_state(proj, st)
    st2 = cs.state(proj)
    assert st2["enabled"] and st2["chars"]["Marie"]["gender"] == "f" and st2["chars"]["Petr"]["voice"] == "chirp_puck"
    assert cs.ai_map_for(st2, 0, PARAS) == {"4:0": "Petr"}
    assert cs.ai_map_for(st2, 0, PARAS + ["Nový odstavec."]) is None  # text se změnil → AI znovu


def _synth(rate, amp, seen, tag):
    def synth(text, out):
        seen.append((tag, text))
        with wave.open(out, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(b"".join(struct.pack("<h", int(amp * math.sin(t / 6))) for t in range(rate // 5)))
    return synth


def test_multivoice_chapter_mixes_rates_and_levels():
    seen = []
    narr = _synth(22050, 3000, seen, "jirka")
    voices = {"jirka": narr, "vlasta": _synth(24000, 15000, seen, "vlasta"), "antonin": _synth(16000, 800, seen, "antonin")}
    rows = cs.plan_paragraphs(PARAS[:3], CAST, ROLES)
    params, pcm = ab.chapter_pcm("Začátek", PARAS[:3], narr, 1, rows=rows, voices=voices)
    assert params == (1, 2, 22050)
    assert [t for t, _ in seen] == ["jirka", "jirka", "vlasta", "jirka", "vlasta", "antonin", "jirka"]
    import numpy as np
    a = np.frombuffer(pcm, dtype="<i2").astype(float)
    assert np.abs(a).max() < 32767  # hlasitý hlas ztlumen, žádné přebuzení
    # jeden hlas: beze změny chování (stejný formát povinný)
    seen.clear()
    p1, _ = ab.chapter_pcm("Začátek", PARAS[:2], narr, 1)
    assert p1 == (1, 2, 22050) and len(seen) == 3


def test_make_audiobook_with_plan(tmp_path):
    import pytest

    pytest.importorskip("lameenc")
    seen = []
    voices = {"jirka": _synth(22050, 3000, seen, "jirka"), "vlasta": _synth(24000, 9000, seen, "vlasta"),
              "antonin": _synth(24000, 9000, seen, "antonin")}
    proj = {"outline": {"title": "Kniha", "chapters": [{"title": "Jedna"}]}, "chapters": [{"text": "\n\n".join(PARAS)}]}
    st = cs.state(proj)
    st["chars"] = dict(CAST)
    st["male"], st["female"] = "antonin", "vlasta"
    files = ab.make_audiobook(proj, tmp_path, voices["jirka"], log=lambda *_: None, voices=voices,
                              plan=cs.make_plan(st, "jirka"))
    assert files[0].suffix == ".mp3" and {"vlasta", "antonin", "jirka"} == {t for t, _ in seen}
