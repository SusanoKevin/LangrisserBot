"""Call every slash command's real handler with a stand-in Discord interaction."""
import asyncio
import time

import pytest

import bot
import data

HANDLER_BUDGET_SECONDS = 0.25   # Discord allows 3 s before the reply must start


class FakeResponse:
    def __init__(self):
        self.sent = []
        self.edited = []

    async def send_message(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})

    async def edit_message(self, **kwargs):
        self.edited.append(kwargs)


class FakeUser:
    def __init__(self, user_id):
        self.id = user_id


class FakeInteraction:
    def __init__(self, user_id=42):
        self.response = FakeResponse()
        self.user = FakeUser(user_id)


@pytest.fixture(scope="module", autouse=True)
def loaded():
    data.load_all()


def run(command: str, *args) -> dict:
    """Run a command handler; return its single reply and how long it took."""
    interaction = FakeInteraction()
    callback = bot.tree.get_command(command).callback
    start = time.perf_counter()
    asyncio.run(callback(interaction, *args))
    elapsed = time.perf_counter() - start
    assert len(interaction.response.sent) == 1, f"/{command} {args} sent {interaction.response.sent}"
    reply = interaction.response.sent[0]
    reply["elapsed"] = elapsed
    return reply


def is_answer(reply: dict) -> bool:
    return bool(reply.get("embed") or reply.get("embeds"))


@pytest.mark.parametrize("command", ["quickinfo", "gear", "skills", "bonds"])
def test_hero_commands_answer_every_hero(command):
    slow, answered = [], 0
    for name in data.HERO_NAMES:
        reply = run(command, name)
        answered += is_answer(reply)
        if not is_answer(reply):
            assert reply.get("ephemeral"), f"/{command} {name}: {reply}"
        if reply["elapsed"] > HANDLER_BUDGET_SECONDS:
            slow.append((name, round(reply["elapsed"], 3)))
    assert slow == []
    # quickinfo and gear cover (almost) everyone; skills and bonds most heroes
    assert answered >= {"quickinfo": 270, "gear": 250, "skills": 200, "bonds": 220}[command]


@pytest.mark.parametrize("command,table", [
    ("soldier", "SOLDIERS"), ("item", "ITEMS"), ("enchant", "ENCHANTS"),
])
def test_lookup_commands_answer_every_entry(command, table):
    for entry in getattr(data, table).values():
        reply = run(command, entry["name"])
        assert is_answer(reply), f"/{command} {entry['name']}: {reply}"
        assert reply["elapsed"] <= HANDLER_BUDGET_SECONDS


def test_faction_and_build_commands():
    for name in data.FACTION_NAMES:
        assert is_answer(run("faction", name)), name
    for stem in sorted(bot._build_stems()):
        reply = run("build", stem)
        assert reply.get("file") and is_answer(reply), stem


def test_quickinfo_without_hero_lists_everyone():
    reply = run("quickinfo", None)
    assert reply.get("file") and str(len(data.HERO_NAMES)) in reply["embed"].title


@pytest.mark.parametrize("command,arg", [
    ("quickinfo", "zzzz"), ("gear", "zzzz"), ("skills", "zzzz"), ("bonds", "zzzz"),
    ("soldier", "zzzz"), ("item", "zzzz"), ("enchant", "zzzz"), ("faction", "zzzz"),
])
def test_unknown_names_get_a_private_not_found(command, arg):
    reply = run(command, arg)
    assert reply.get("ephemeral") and "found" in reply["content"].lower()


def test_typos_still_find_the_right_entry():
    assert run("quickinfo", "Leonhart")["embeds"][0].title.startswith("Leonhardt")
    assert run("soldier", "wizzard sp")["embed"].title == "Wizard SP"
    assert run("enchant", "fullmoon")["embed"].title == "Full Moon"


@pytest.mark.parametrize("ac", ["_hero_ac", "_soldier_ac", "_item_ac", "_enchant_ac", "_faction_ac", "_build_ac"])
def test_autocomplete_is_fast_and_capped(ac):
    fn = getattr(bot, ac)
    for text in ("", "a", "le", "wizzard", "zzzz"):
        start = time.perf_counter()
        choices = asyncio.run(fn(None, text))
        assert time.perf_counter() - start < 0.1
        assert len(choices) <= 25


@pytest.mark.parametrize("ac,typed,best", [
    ("_soldier_ac", "wizzard sp", "Wizard SP"),   # typo: closest name first, not alphabetical
    ("_hero_ac", "Ilia", "Ilia"),                 # exact name beats "Emilia"
    ("_hero_ac", "leon", "Leon"),
    ("_hero_ac", "leonhart", "Leonhardt"),
    ("_item_ac", "dragonslayer gram", "Dragonslayer Gram"),
    ("_enchant_ac", "fullmoon", "Full Moon"),
    ("_item_ac", "bathory", "Báthory, the Seductress"),   # accents are optional
    ("_item_ac", "mjolnir", "Mjölnir"),
])
def test_autocomplete_puts_the_best_match_first(ac, typed, best):
    choices = asyncio.run(getattr(bot, ac)(None, typed))
    assert choices and choices[0].value == best, [c.value for c in choices[:5]]


# --- Base / SP tabs -------------------------------------------------------

def press(button_custom_id: str, user_id: int = 42) -> FakeResponse:
    """Press a button the way Discord does after a restart: rebuilt from its custom ID."""
    match = bot.TabButton.__discord_ui_compiled_template__.fullmatch(button_custom_id)
    assert match, button_custom_id
    item = asyncio.run(bot.TabButton.from_custom_id(None, None, match))
    interaction = FakeInteraction(user_id)
    asyncio.run(item.callback(interaction))
    return interaction.response


def buttons(reply: dict) -> dict[str, object]:
    return {b.item.label: b.item for b in reply["view"].children}


def test_sp_hero_quickinfo_has_base_and_sp_tabs():
    reply = run("quickinfo", "Leon")
    tabs = buttons(reply)
    assert set(tabs) == {"Base", "SP"}
    assert tabs["Base"].disabled and not tabs["SP"].disabled      # Base shown first
    assert "Talent:" in reply["embeds"][0].description
    assert "SP Talent" not in reply["embeds"][0].description


def test_sp_tab_shows_sp_talent_and_all_soldiers():
    reply = run("quickinfo", "Leon")
    response = press(buttons(reply)["SP"].custom_id)
    edit = response.edited[0]
    e1 = edit["embeds"][0]
    build = data.BUILDS["leon"]
    assert e1.title.startswith("Leon SP")
    assert "SP Talent: Return of the Blue Dragon" in e1.description
    assert e1.image.url == build["sp_talent"]["icon"]
    soldiers = next(f.value for f in e1.fields if f.name == "Recommended Soldiers")
    assert all(s in soldiers for s in build["soldiers_sp"])
    assert "SP Soldiers" not in [f.name for f in e1.fields]
    tabs = {b.item.label: b.item for b in edit["view"].children}
    assert tabs["SP"].disabled and not tabs["Base"].disabled

    back = press(tabs["Base"].custom_id).edited[0]["embeds"][0]
    assert back.title.startswith("Leon  ") and "SP Talent" not in back.description


def test_only_the_caller_can_switch_tabs():
    reply = run("quickinfo", "Leon")
    response = press(buttons(reply)["SP"].custom_id, user_id=7)
    assert response.edited == []
    assert response.sent[0]["ephemeral"] and "Only the person" in response.sent[0]["content"]


def test_heroes_without_sp_talent_get_no_tabs():
    assert "view" not in run("quickinfo", "Ilia")
    assert "view" not in run("quickinfo", "Jugler")       # flagged SP, no SP talent upstream


def test_r_hero_upgrade_tab_is_ssr_not_sp():
    reply = run("quickinfo", "Scott")
    tabs = buttons(reply)
    assert set(tabs) == {"Base", "SSR"}
    assert reply["embeds"][0].title.startswith("Scott  ★★ R")
    e1 = press(tabs["SSR"].custom_id).edited[0]["embeds"][0]
    assert e1.title == "Scott  ★★★★ SSR"
    assert e1.color.value == bot.RARITY_COLOR["SSR"]
    assert e1.description.startswith("**SSR Talent: ")
    assert "not translated" in e1.description               # Scott's text is Russian-only upstream
    assert set(buttons(run("quickinfo", "Laird"))) == {"Base", "SSR"}


def test_r_and_n_heroes_flagged_sp_keep_the_sp_tab():
    assert set(buttons(run("quickinfo", "Lewin"))) == {"Base", "SP"}     # R, but flagged SP
    assert set(buttons(run("quickinfo", "Matthew"))) == {"Base", "SP"}   # N, flagged SP


def test_every_sp_tab_renders_within_limits():
    for key, build in data.BUILDS.items():
        if build.get("sp_talent"):
            embeds = bot._quickinfo_embeds(data.HEROES[key], build, sp=True)
            assert sum(len(e) for e in embeds) <= 6000
            assert all(0 < len(f.value) <= 1024 for e in embeds for f in e.fields)


def test_build_sp_images_are_one_entry_with_tabs():
    stems = bot._build_stems()
    assert {"rachel", "omega", "shelfaniel"} <= stems
    assert not any(s.startswith("sp ") and s[3:] in stems for s in stems)
    reply = run("build", "rachel")
    tabs = buttons(reply)
    assert tabs["Base"].disabled
    edit = press(tabs["SP"].custom_id).edited[0]
    upload = edit["attachments"][0].filename                     # case follows the file on disk
    assert upload.lower() == "sp_rachel.png"                      # Discord would swap the space anyway
    assert edit["embed"].title == "SP Rachel"
    assert edit["embed"].image.url == f"attachment://{upload}"


def test_every_build_image_url_matches_its_upload():
    for stem in bot._all_build_stems():
        reply_file = bot._build_file(bot.find_image(stem))
        embed = bot._build_embed(stem, bot.find_image(stem))
        assert " " not in reply_file.filename
        assert embed.image.url == f"attachment://{reply_file.filename}"


def test_build_without_sp_image_has_no_tabs():
    assert "view" not in run("build", "leon")


def test_custom_ids_fit_discord_limit():
    longest = max([*data.HEROES, *bot._build_stems()], key=len)
    view = bot._tabs("qi", longest, 10**19)
    assert view and all(len(b.item.custom_id) <= 100 for b in view.children)
