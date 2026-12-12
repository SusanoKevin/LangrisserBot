"""Checks that need no network: pure helpers and load/update logic with stand-in loaders."""
import asyncio
import json

import pytest

import bannernews
import data


SAMPLE_TREE = [
    "images/heroes/heroes_list/Эрза/Chibi/0.png",
    "images/heroes/heroes_list/Эрза/Chibi/2.png",
    "images/heroes/heroes_list/Аарон/Chibi/0B.png",
    "images/heroes/heroes_list/Метью Ас/Chibi/0B.png",
    "images/heroes/heroes_list/Метью Конь/Chibi/0A.png",
    "images/head/Метью.png",
]


def test_latinize_replaces_cyrillic_lookalikes():
    assert bannernews.latinize("Neсroblade") == "Necroblade"
    assert bannernews.latinize("Leon") == "Leon"


def test_clean_html_converts_tags():
    assert data._clean_html("a<br>b< br><b>c</b><i>d</i>") == "a\nb\n**c**d"


def test_failed_load_is_retried_even_without_new_commit(monkeypatch):
    monkeypatch.setattr(data, "_latest_data_sha", lambda: "abc")
    monkeypatch.setattr(data, "_last_commit_sha", "abc")
    monkeypatch.setattr(data, "_load_ok", False)
    calls = []
    monkeypatch.setattr(data, "load_all", lambda: calls.append(1) or True)
    updated, _ = data.check_for_updates()
    assert calls and updated
    assert data._last_commit_sha == "abc"


def test_commit_not_recorded_when_reload_fails(monkeypatch):
    monkeypatch.setattr(data, "_latest_data_sha", lambda: "new")
    monkeypatch.setattr(data, "_last_commit_sha", "old")
    monkeypatch.setattr(data, "_load_ok", True)
    monkeypatch.setattr(data, "load_all", lambda: False)
    updated, _ = data.check_for_updates()
    assert not updated
    assert data._last_commit_sha == "old"


def test_first_check_after_good_load_only_seeds(monkeypatch):
    monkeypatch.setattr(data, "_latest_data_sha", lambda: "seed")
    monkeypatch.setattr(data, "_last_commit_sha", "")
    monkeypatch.setattr(data, "_load_ok", True)
    monkeypatch.setattr(data, "load_all", lambda: pytest.fail("should not reload"))
    assert data.check_for_updates() == (False, [])
    assert data._last_commit_sha == "seed"


def test_clean_html_decodes_entities_and_mixed_script_typos():
    assert data._clean_html("(Conditions&nbsp;SP)") == "(Conditions SP)"
    assert data._clean_html("DEF, МDEF +5%, 1.6х damage") == "DEF, MDEF +5%, 1.6x damage"
    assert data._clean_html("physical вamage") == "physical damage"


def test_chibi_paths_follow_real_files():
    names = bannernews.Names()
    for ru, en, letter in [("Эрза", "Erza", ""), ("Аарон", "Aaron", "B"),
                           ("Метью", "Matthew", ""), ("Нет такого", "Nobody", "")]:
        names.add_hero(ru, en)
        names.add_chibi_letter(ru, letter)
    paths = bannernews.chibi_paths(SAMPLE_TREE, names)
    assert paths == {
        "erza": bannernews.chibi_url("Эрза/Chibi/0.png"),
        "aaron": bannernews.chibi_url("Аарон/Chibi/0B.png"),
        "matthew": bannernews.chibi_url("Метью Ас/Chibi/0B.png"),   # folder named after a class variant
    }


def test_untranslated_names_are_hidden_and_reported():
    names = bannernews.Names()
    names.add_soldier("Служанка", "Maid")
    assert names.soldiers_in("Служанка,Неизвестный,Lancer") == ["Maid", "Lancer"]
    assert names.enchants_in("Сплоченность") == []
    assert names.reported_gaps() == ["Неизвестный"]   # known upstream gaps stay quiet


def test_faction_icon_by_english_name():
    assert data.get_faction_icon_url("Legion of Glory").endswith("/hero_filter/factions/%D0%9B%D0%A1.png")
    assert data.get_faction_icon_url("Nope") == ""


# --- reloads go live all at once ------------------------------------------

def _hero(name):
    return {"name": name, "factions": [], "portrait": f"p/{name}", "chibi": "", "sp": False}


def _stub_loaders(monkeypatch, heroes, fail=None):
    """Loaders that return fixed tables; `fail` names one that raises."""
    tables = {
        "load_heroes":   lambda: {"HEROES": heroes, "HERO_NAMES": sorted(h["name"] for h in heroes.values())},
        "load_bonds":    lambda: {"BONDS": {"x": {}}},
        "load_soldiers": lambda: {"SOLDIERS": {"x": {}}},
        "load_items":    lambda: {"ITEMS": {"x": {}}},
        "load_enchants": lambda: {"ENCHANTS": {"x": {}}},
        "load_builds":   lambda: {"BUILDS": {"x": {}}, "SKILLS": {}},
    }

    def boom():
        raise OSError("site down")
    for name, fn in tables.items():
        monkeypatch.setattr(data, name, boom if name == fail else fn)
    monkeypatch.setattr(data, "_repo_files", lambda: [])


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(data, "_CACHE_PATH", str(tmp_path / "cache.json"))
    monkeypatch.setattr(data, "_OFFLINE", False)
    for name in data._CACHE_KEYS:
        monkeypatch.setattr(data, name, type(getattr(data, name))())


def test_failed_reload_keeps_every_table_as_it_was(isolated, monkeypatch):
    _stub_loaders(monkeypatch, {"leon": _hero("Leon")})
    assert data.load_all()
    before = {k: getattr(data, k) for k in data._CACHE_KEYS}

    _stub_loaders(monkeypatch, {"leon": _hero("Leon"), "new": _hero("New")}, fail="load_builds")
    assert not data.load_all()
    assert {k: getattr(data, k) for k in data._CACHE_KEYS} == before


def test_chibis_are_set_before_heroes_go_live(isolated, monkeypatch):
    _stub_loaders(monkeypatch, {"leon": _hero("Leon")})
    live_at_attach = []
    real = data._attach_chibis

    def spy(heroes, previous):
        live_at_attach.append(dict(data.HEROES))
        real(heroes, previous)
    monkeypatch.setattr(data, "_attach_chibis", spy)
    assert data.load_all()
    assert live_at_attach == [{}]                        # nothing was live yet
    assert data.HEROES["leon"]["chibi"] == "p/Leon"     # no chibi file: the portrait


def test_first_load_failure_without_saved_copy_uses_what_loaded(isolated, monkeypatch):
    _stub_loaders(monkeypatch, {"leon": _hero("Leon")}, fail="load_enchants")
    assert not data.load_all()
    assert "leon" in data.HEROES and data.ENCHANTS == {}


# --- new-hero announcements -----------------------------------------------

def _reload_to(monkeypatch, heroes):
    monkeypatch.setattr(data, "BUILDS", {})           # upgrades come from the SP flag here
    monkeypatch.setattr(data, "_latest_data_sha", lambda: "new")
    monkeypatch.setattr(data, "_last_commit_sha", "old")
    monkeypatch.setattr(data, "_load_ok", True)
    monkeypatch.setattr(data, "load_all", lambda: data.__dict__.update(HEROES=heroes) or True)
    return data.check_for_updates()


def test_renamed_hero_is_not_announced(monkeypatch):
    monkeypatch.setattr(data, "HEROES", {"serene": _hero("Serene") | {"portrait": "p/1"}})
    renamed = {"serena": _hero("Serena") | {"portrait": "p/1"}, "ilia": _hero("Ilia")}
    assert _reload_to(monkeypatch, renamed) == (True, ["Ilia"])


def test_old_cache_without_portraits_announces_only_new_names(monkeypatch):
    monkeypatch.setattr(data, "HEROES", {"leon": {"name": "Leon", "factions": []}})
    assert _reload_to(monkeypatch, {"leon": _hero("Leon"), "ilia": _hero("Ilia")}) == (True, ["Ilia"])


def test_new_sp_version_is_announced_once(monkeypatch):
    monkeypatch.setattr(data, "HEROES", {"leon": _hero("Leon") | {"sp": False}, "lana": _hero("Lana") | {"sp": True}})
    after = {"leon": _hero("Leon") | {"sp": True}, "lana": _hero("Lana") | {"sp": True},
             "ilia": _hero("Ilia") | {"sp": True}}            # a brand-new hero is announced by name only
    assert _reload_to(monkeypatch, after) == (True, ["Ilia", "Leon SP"])
    monkeypatch.setattr(data, "HEROES", after)
    assert _reload_to(monkeypatch, dict(after)) == (True, [])


def test_r_hero_upgrade_is_announced_as_ssr(monkeypatch):
    scott = _hero("Scott") | {"rarity": "R"}
    monkeypatch.setattr(data, "HEROES", {"scott": scott})
    monkeypatch.setattr(data, "BUILDS", {"scott": {"sp_talent": None}})

    def reload():
        data.__dict__.update(HEROES={"scott": dict(scott)}, BUILDS={"scott": {"sp_talent": {"name": "Shining Vow"}}})
        return True
    monkeypatch.setattr(data, "_latest_data_sha", lambda: "new")
    monkeypatch.setattr(data, "_last_commit_sha", "old")
    monkeypatch.setattr(data, "_load_ok", True)
    monkeypatch.setattr(data, "load_all", reload)
    assert data.check_for_updates() == (True, ["Scott SSR"])


@pytest.mark.parametrize("hero,label", [
    ({"rarity": "R", "sp": False}, "SSR"), ({"rarity": "R", "sp": True}, "SP"),
    ({"rarity": "N", "sp": True}, "SP"), ({"rarity": "SR", "sp": True}, "SP"), ({"rarity": "SSR", "sp": True}, "SP"),
])
def test_upgrade_label(hero, label):
    assert data.upgrade_label(hero) == label


def test_renamed_sp_hero_is_not_announced_again(monkeypatch):
    monkeypatch.setattr(data, "HEROES", {"serene": _hero("Serene") | {"portrait": "p/1", "sp": True}})
    after = {"serena": _hero("Serena") | {"portrait": "p/1", "sp": True}}
    assert _reload_to(monkeypatch, after) == (True, [])


# --- health report is posted once per change, across restarts -------------

def test_health_report_is_not_reposted_after_restart(tmp_path, monkeypatch):
    import bot
    monkeypatch.setattr(bot, "_HEALTH_PATH", str(tmp_path / "health_report.json"))
    monkeypatch.setattr(bot, "ADMIN_CHANNEL_ID", 1)
    sent = []

    class Channel:
        async def send(self, text):
            sent.append(text)
    monkeypatch.setattr(bot.client, "get_channel", lambda _id: Channel())
    monkeypatch.setattr(data, "health_report", lambda: ["1 heroes without a build: X"])

    asyncio.run(bot._report_health())
    asyncio.run(bot._report_health())        # same problems, e.g. after a restart
    assert len(sent) == 1
    assert json.loads((tmp_path / "health_report.json").read_text()) == ["1 heroes without a build: X"]

    monkeypatch.setattr(data, "health_report", lambda: [])
    asyncio.run(bot._report_health())
    assert len(sent) == 2 and "pass again" in sent[1]


def test_refresh_interval_follows_load_state(monkeypatch):
    import bot
    monkeypatch.setattr(data, "_load_ok", False)
    bot._set_refresh_interval()
    assert (bot.auto_refresh.hours, bot.auto_refresh.minutes) == (0, bot.RETRY_MINUTES)
    monkeypatch.setattr(data, "_load_ok", True)
    bot._set_refresh_interval()
    assert (bot.auto_refresh.hours, bot.auto_refresh.minutes) == (bot.REFRESH_HOURS, 0)
