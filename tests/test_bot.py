"""Render every embed the bot can send and check it against Discord's limits."""
import pytest

import bot
import data


@pytest.fixture(scope="module", autouse=True)
def loaded():
    data.load_all()


def _total(embeds):
    return sum(len(e) for e in embeds)


def _check(embeds):
    assert _total(embeds) <= 6000
    for e in embeds:
        assert len(e.description or "") <= 4096
        assert len(e.fields) <= 25
        for f in e.fields:
            assert 0 < len(f.value) <= 1024


def test_quickinfo_shows_full_talent():
    hero = data.HEROES["ilia"]
    e1 = bot._quickinfo_embeds(hero, data.BUILDS["ilia"])[0]
    assert data.BUILDS["ilia"]["talent_desc"] in e1.description


def test_every_hero_renders_within_limits():
    for key, hero in data.HEROES.items():
        _check(bot._quickinfo_embeds(hero, data.BUILDS.get(key)))
        if data.BUILDS.get(key, {}).get("rec"):
            _check([bot._gear_embed(hero, data.BUILDS[key]["rec"])])
        if data.SKILLS.get(key):
            _check([bot._skills_embed(hero, data.SKILLS[key])])


def test_every_soldier_item_enchant_renders():
    for s in data.SOLDIERS.values():
        _check([bot._soldier_embed(s)])
    for i in data.ITEMS.values():
        _check([bot._item_embed(i)])
    for c in data.ENCHANTS.values():
        _check([bot._enchant_embed(c)])


def test_gear_embed_shows_stars():
    rec = data.BUILDS["light of genesis"]["rec"]
    text = str(bot._gear_embed(data.HEROES["light of genesis"], rec).to_dict())
    assert "★★★★" in text and "Full Moon" in text


def test_refresh_interval_follows_load_state(monkeypatch):
    monkeypatch.setattr(data, "_load_ok", False)
    bot._set_refresh_interval()
    assert (bot.auto_refresh.hours, bot.auto_refresh.minutes) == (0, bot.RETRY_MINUTES)
    monkeypatch.setattr(data, "_load_ok", True)
    bot._set_refresh_interval()
    assert (bot.auto_refresh.hours, bot.auto_refresh.minutes) == (bot.REFRESH_HOURS, 0)
