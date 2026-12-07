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

    async def send_message(self, content=None, **kwargs):
        self.sent.append({"content": content, **kwargs})


class FakeInteraction:
    def __init__(self):
        self.response = FakeResponse()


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
    for code, name in data.FACTION_MAP.items():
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
