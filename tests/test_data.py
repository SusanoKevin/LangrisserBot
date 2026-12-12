"""Checks for data.py against the live bannernews data (needs network)."""
import re

import pytest

import bannernews
import data

CYRILLIC = re.compile("[а-яА-ЯёЁ]")

# Problems in BannerNews's own data as of 2026-12-12; the health report is right to list them
KNOWN_UPSTREAM = ("SP heroes without an SP talent: Jugler", "Scott's SP talent text")


def new_problems() -> list[str]:
    return [p for p in data.health_report() if not any(k in p for k in KNOWN_UPSTREAM)]


@pytest.fixture(scope="module", autouse=True)
def loaded():
    data.load_all()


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
    url = data.HEROES["varna"]["talent_icon"]
    assert url == bannernews._IMG + "heroes/talent/%D0%92%D0%B0%D1%80%D0%BD%D0%B0.png"


def test_every_hero_has_a_build():
    assert [k for k in data.HEROES if k not in data.BUILDS] == []


def test_laird_misspelling_translates():
    names = {h for s in data.SOLDIERS.values() for h in s["heroes"]}
    assert "Лейд" not in names
    assert "Laird" in names


def test_girl_in_the_shell_has_no_talent_icon():
    assert data.HEROES["girl in the shell"]["talent_icon"] == ""


def test_descriptions_have_no_html():
    bad = [b["name"] for b in data.BUILDS.values()
           if re.search(r"<\s*/?[a-z]", b["talent_desc"] + b["item_desc"])]
    assert bad == []


def test_placeholder_item_name_shows_release_date():
    assert data.BUILDS["laird"]["item_name"] == "Unnamed (global release Feb 25, 2027)"
    assert not [b["name"] for b in data.BUILDS.values() if b["item_name"].startswith("Global")]


# --- load lifecycle -------------------------------------------------------

def test_load_all_reports_success():
    assert data.load_all() is True
    assert data._load_ok is True


def test_cache_restores_data_when_site_is_down(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "_CACHE_PATH", str(tmp_path / "cache.json"))
    assert data.load_all() is True
    heroes = dict(data.HEROES)
    for name in ("HEROES", "BUILDS", "BONDS", "SOLDIERS"):
        monkeypatch.setattr(data, name, {})

    def offline(*args, **kwargs):
        raise OSError("offline")
    monkeypatch.setattr(data, "_fetch", offline)
    monkeypatch.setattr(data, "_fetch_url", offline)

    assert data.load_all() is False
    assert data.HEROES == heroes
    assert data._load_ok is False


# --- new data -------------------------------------------------------------

def test_recommended_build_light_of_genesis():
    rec = data.BUILDS["light of genesis"]["rec"]
    assert rec["enchants"] == ["Full Moon", "Breeze"]
    assert rec["pve"] == "4" and rec["pvp"] == "4"
    assert rec["weapon"] and rec["soldiers"]


def test_recommended_builds_are_english():
    names = [n for b in data.BUILDS.values() if b.get("rec")
             for k in ("enchants", "weapon", "armor", "helmet", "accessory", "soldiers")
             for n in b["rec"][k]]
    assert len(names) > 2000
    assert [n for n in names if CYRILLIC.search(n)] == []


def test_chibi_uses_letter_from_class_stats():
    assert data.HEROES["aaron"]["chibi"].endswith("/Chibi/0B.png")


def test_misspelled_skill_owners_get_their_skills():
    assert data.SKILLS["dieharte"] and data.SKILLS["excella"]


def test_items_enchants_and_skills_loaded():
    assert data.ITEMS["angel feather"]["desc"].startswith("HP +10%")
    assert len(data.ENCHANTS) >= 19
    assert data.ENCHANTS["full moon"]["four"]
    skills = data.SKILLS["light of genesis"]
    assert skills[0]["name"] == "Holy Illumination"
    assert skills[0]["type"] == "magical damage"


def test_health_report_is_clean():
    assert new_problems() == []


def _no_file_list():
    raise OSError("rate limit exceeded")


def test_chibi_without_file_list_or_saved_copy_uses_letter_rule(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "_CACHE_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setattr(data, "_repo_files", _no_file_list)
    monkeypatch.setattr(data, "HEROES", {})  # fresh process
    data.load_all()
    assert data.HEROES["erza"]["chibi"].endswith("/Chibi/0.png")   # blank letter
    assert data.HEROES["aaron"]["chibi"].endswith("/Chibi/0B.png")
    data.load_all()


def _erza_only_tree() -> list[str]:
    return [f"{bannernews.CHIBI_DIR}{data._names.hero_ru['erza']}/Chibi/0.png"]


def test_hero_without_chibi_file_gets_portrait(monkeypatch):
    monkeypatch.setattr(data, "HEROES", {k: dict(h) for k, h in data.HEROES.items()})
    monkeypatch.setattr(data, "_repo_files", _erza_only_tree)
    data._attach_chibis(data.HEROES, {})
    assert data.HEROES["erza"]["chibi"].endswith("/Chibi/0.png")
    assert data.HEROES["aaron"]["chibi"] == data.HEROES["aaron"]["portrait"]


def test_every_hero_has_an_existing_chibi():
    assert [h["name"] for h in data.HEROES.values() if h["chibi"] == h["portrait"]] == []


# --- offline mode ---------------------------------------------------------

def test_offline_mode_uses_only_the_saved_copy(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "_CACHE_PATH", str(tmp_path / "cache.json"))
    assert data.load_all() is True          # online load writes the copy
    heroes = dict(data.HEROES)

    def no_network(*args, **kwargs):
        raise AssertionError("offline mode must not touch the network")
    for fn in ("_fetch", "_fetch_url", "_api_get"):
        monkeypatch.setattr(data, fn, no_network)
    monkeypatch.setattr(data, "_OFFLINE", True)
    monkeypatch.setattr(data, "HEROES", {})

    assert data.load_all() is True
    assert data.HEROES == heroes and data._load_ok
    assert data.check_for_updates() == (False, [])
    assert new_problems() == []


def test_offline_mode_without_saved_copy_fails_cleanly(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "_CACHE_PATH", str(tmp_path / "missing.json"))
    monkeypatch.setattr(data, "_OFFLINE", True)
    assert data.load_all() is False


def test_chibi_list_survives_github_api_failure(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(data, "_repo_files", _erza_only_tree)
    assert data.load_all()                       # saves a copy with the chibi links
    erza = data.HEROES["erza"]["chibi"]
    assert erza.endswith("/Chibi/0.png")

    monkeypatch.setattr(data, "_repo_files", _no_file_list)
    monkeypatch.setattr(data, "HEROES", {})      # fresh process
    assert data.load_all()
    assert data.HEROES["erza"]["chibi"] == erza
    assert data.HEROES["aaron"]["chibi"] == data.HEROES["aaron"]["portrait"]
    data.load_all()


# --- exclusive item names read from the game client -----------------------

@pytest.mark.parametrize("hero,item", [
    ("ilia", "Hierophant's Diadem"),          # BannerNews: "Global - 08.10.2026"
    ("abishai", "Idol's Shackles"),
    ("rapier", "Neo-Imperial Warcleaver"),
    ("roland", "Clandestine Dawn"),           # BannerNews: "Clanderstine Dawn"
    ("lucretia", "Coronet of Redemption"),    # BannerNews: "Coronet of redempton"
    ("wandering duelist", "Duelist's Garb"),
])
def test_game_item_names_win(hero, item):
    assert data.BUILDS[hero]["item_name"] == item


def test_every_game_hero_matches_a_bannernews_hero():
    names = data._load_game_item_names()
    assert len(names) > 150
    assert sorted(set(names) - {data._game_hero_key(k) for k in data.BUILDS}) == []


def test_heroes_without_a_game_name_keep_the_placeholder():
    assert data.BUILDS["laird"]["item_name"].startswith("Unnamed")


def test_hero_names_use_the_game_spelling():
    for wrong, right in (("serene", "Serena"), ("wandering dualist", "Wandering Duelist")):
        assert wrong not in data.HEROES and wrong not in data.BUILDS
        assert data.HEROES[right.lower()]["name"] == right
        assert data.BUILDS[right.lower()]["name"] == right
    assert data.BUILDS["serena"]["item_name"] == "Dawnguard"
    assert "Serene" not in data.HERO_NAMES


# --- names checked against the game client (game_name_fixes.json) ---------

@pytest.mark.parametrize("table,wrong,right", [
    ("SOLDIERS", "godlen knight", "Golden Knight"),
    ("SOLDIERS", "fang subjugator", "Fang Subjugator"),
    ("SOLDIERS", "cyclope", "Cyclops"),
    ("ITEMS", "mjolnir", "Mjölnir"),
    ("ITEMS", "utlimate ear muffs", "Ultimate Ear Muffs"),
    ("ITEMS", "demon hunter`s hat", "Demon Hunter's Hat"),
])
def test_soldier_and_item_names_use_the_game_spelling(table, wrong, right):
    table = getattr(data, table)
    assert table[right.lower()]["name"] == right
    assert wrong == right.lower() or wrong not in table   # case-only fixes keep the same key


def test_sp_soldiers_keep_their_suffix_after_a_fix():
    sp = [s["name"] for s in data.SOLDIERS.values() if s["name"].endswith(" SP")]
    assert sp and not any(n.lower().startswith(("godlen", "cyclope ")) for n in sp)


def test_skill_and_talent_names_use_the_game_spelling():
    shown = {s["name"] for lst in data.SKILLS.values() for s in lst}
    shown |= {b["talent_name"] for b in data.BUILDS.values()}
    assert "Summon skelet" not in shown and "Summon Skeleton" in shown
    assert "Spirit gun" not in shown and "Spirit Gun" in shown


def test_recommended_gear_uses_fixed_item_names():
    rec = [i for b in data.BUILDS.values() for k in ("weapon", "armor", "helmet", "accessory")
           for i in (b.get("rec") or {}).get(k, [])]
    assert rec and not any(n in ("Mjolnir", "Utlimate Ear Muffs") for n in rec)


def test_faction_names_match_the_game():
    assert set(data.FACTION_NAMES) == {
        "Dark Reincarnation", "Empire's Honor", "Heroes of Time", "Langrisser Re:Incarnation Tensei",
        "Legion of Glory", "Meteor Strike", "Mythical Realm", "Origins of Light", "Princess Alliance",
        "Protagonists", "Strategic Masters", "Yeless Legends"}


# --- English only ---------------------------------------------------------

def test_saved_copy_has_no_russian(tmp_path, monkeypatch):
    path = tmp_path / "cache.json"
    monkeypatch.setattr(data, "_CACHE_PATH", str(path))
    assert data.load_all()
    assert not CYRILLIC.search(path.read_text(encoding="utf-8"))
    assert data._cyrillic_entries() == []


def test_heroes_carry_no_russian_name():
    assert not any("name_ru" in h or "faction_codes" in h for h in data.HEROES.values())
    assert not any("name_ru" in t for t in (*data.SOLDIERS.values(), *data.ITEMS.values()))


# --- SP talents -----------------------------------------------------------

def test_sp_heroes_have_english_sp_talents():
    sp = {k: b["sp_talent"] for k, b in data.BUILDS.items() if b.get("sp_talent")}
    assert len(sp) >= 25
    assert sp["leon"]["name"] == "Return of the Blue Dragon"
    assert sp["leon"]["icon"].endswith("SP.png")
    assert not [k for k, t in sp.items() if CYRILLIC.search(t["name"] + t["desc"])]


def test_untranslated_sp_talent_text_is_hidden_and_reported():
    assert data.BUILDS["scott"]["sp_talent"]["desc"] == ""
    assert any("Scott's SP talent text" in p for p in data.health_report())


def test_sp_talent_is_matched_by_hero_not_by_the_broken_index():
    # Jugler's index column points at Bozena's talent upstream
    assert data.BUILDS["jugler"]["sp_talent"] is None
