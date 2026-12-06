"""Checks for data.py against the live bannernews data (needs network)."""
import re

import pytest

import data

CYRILLIC = re.compile("[а-яА-ЯёЁ]")


@pytest.fixture(scope="module", autouse=True)
def loaded():
    data.load_all()


def test_latinize_replaces_cyrillic_lookalikes():
    assert data._latinize("Neсroblade") == "Necroblade"
    assert data._latinize("Leon") == "Leon"


def test_hero_names_have_no_cyrillic():
    assert [n for n in data.HERO_NAMES if CYRILLIC.search(n)] == []


def test_bozena_necroblade_is_plain_latin():
    assert "bozena (necroblade)" in data.HEROES
    assert "bozena (necroblade)" in data.BUILDS


def test_sp_soldiers_are_translated():
    bad = {
        s for b in data.BUILDS.values()
        for s in b["soldiers"] + b["soldiers_sp"] if CYRILLIC.search(s)
    }
    assert bad == set()


def test_sp_soldier_stats_loaded():
    assert "wizard sp" in data.SOLDIERS


def test_brightsummoner_has_build():
    build = data.BUILDS["brightsummoner"]
    assert build["talent_name"] == "Brilliant Sacred Contract"
    assert build["soldiers"]


def test_talent_icon_uses_hero_talent_folder():
    url = data.get_talent_icon_url(data.HEROES["varna"])
    assert url == data._IMG + "heroes/talent/%D0%92%D0%B0%D1%80%D0%BD%D0%B0.png"


def test_every_hero_has_a_build():
    assert [k for k in data.HEROES if k not in data.BUILDS] == []


def test_laird_misspelling_translates():
    names = {h for s in data.SOLDIERS.values() for h in s["heroes"]}
    assert "Лейд" not in names
    assert "Laird" in names


def test_girl_in_the_shell_has_no_talent_icon():
    assert data.get_talent_icon_url(data.HEROES["girl in the shell"]) == ""


def test_clean_html_converts_tags():
    assert data._clean_html("a<br>b< br><b>c</b><i>d</i>") == "a\nb\n**c**d"


def test_descriptions_have_no_html():
    bad = [b["name"] for b in data.BUILDS.values()
           if re.search(r"<\s*/?[a-z]", b["talent_desc"] + b["item_desc"])]
    assert bad == []


def test_placeholder_item_name_shows_release_date():
    assert data.BUILDS["ilia"]["item_name"] == "Unnamed (global release Oct 8, 2026)"
    assert not [b["name"] for b in data.BUILDS.values() if b["item_name"].startswith("Global")]
