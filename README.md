# LangrisserBot

A Discord bot for [Langrisser Mobile](https://langrisser.zlongame.com/main.html) that puts an entire game's hero database — stats, builds, factions, bond pairings — one slash command away, and keeps itself current automatically.

Game data is synced live from the community-maintained bannernews repository on a 4-hour polling loop, with optional auto-announcements when new heroes drop. No manual data entry, no stale lookups.

## Commands

| Command | Description |
|---|---|
| `/quickinfo [hero]` | Faction, rarity, full talent, exclusive item, soldier bonuses, recommended soldiers and gear restrictions. Heroes with an upgraded version get **Base** / **SP** buttons (**SSR** for R heroes) that switch to its talent and soldiers. Omit the hero to list all heroes. |
| `/gear <hero>` | BannerNews recommended build: enchantments, weapon, armor, helmet, accessory, soldiers, PvE/PvP rating. |
| `/skills <hero>` | A hero's personal skills with cost, cooldown, range and span. |
| `/build <hero>` | Community build image, where one exists. If there is also an SP image (`SP <hero>.png`), **Base** / **SP** buttons switch between them. |
| `/bonds <hero>` | A hero's DEF/ATK bond partners and who needs them. |
| `/faction <name>` | All heroes in a faction grouped by rarity. |
| `/soldier <name>` | Soldier stats, move type, description and the heroes who use it. |
| `/item <name>` | Common equipment stats and effect. |
| `/enchant <name>` | Enchantment 2-piece and 4-piece bonuses. |

Only the person who ran a command can press its buttons, and they keep working after the bot restarts.

## Setup

**Requirements:** Python 3.11+

1. Clone the repo and create a virtual environment:
   ```bash
   git clone https://github.com/SusanoKevin/LangrisserBot.git
   cd LangrisserBot
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

2. Create a `.env` file:
   ```
   DISCORD_TOKEN=your_token_here
   ANNOUNCE_CHANNEL_ID=0        # optional: channel ID for new-hero announcements
   ADMIN_CHANNEL_ID=0           # optional: channel ID for data health alerts
   CACHE_PATH=cache.json        # optional: where the last good data copy is saved
   OFFLINE=0                    # optional: 1 = answer only from the saved copy, never contact BannerNews
   GITHUB_TOKEN=                # optional: raises the GitHub API limit from 60 to 5,000 calls an hour
   BUILDS_DIR=builds            # optional: path to local build image overrides
   ```

3. Run:
   ```bash
   python bot.py
   ```

## Data source

All game data is fetched from the [bannernews/langrisser](https://github.com/bannernews/langrisser) repository and the [BannerNews site](https://bannernews.github.io/langrisser/index_en.html). The bot checks every 4 hours for upstream commits that change data files and reloads automatically. If `ANNOUNCE_CHANNEL_ID` is set, new heroes are announced in that channel when detected.

Each good load is saved to `CACHE_PATH`. If the site is unreachable when the bot starts, it answers from that copy and retries every 10 minutes until a fresh load succeeds. With `OFFLINE=1` the bot runs only from that copy and makes no BannerNews or GitHub calls; images are still loaded from the BannerNews site by Discord. Everything the bot shows is English: BannerNews links its records by Russian names, so `bannernews.py` translates those links and builds image URLs during a load, and nothing Russian is stored or shown. A name with no English entry is hidden rather than shown in Russian. After each reload the bot runs a data health check (hidden untranslated names, any Cyrillic left in the data, missing builds, leftover HTML, new upstream files); if `ADMIN_CHANNEL_ID` is set, changes in the result are posted there (the last report is kept in `health_report.json`, so a restart doesn't repost it).

Exclusive item names come from `game_item_names.json`, read from the game's own English data, because BannerNews shows a placeholder ("Global - dd.mm.yyyy") until it lists a name and has some typos. To refresh it after a game update, on a Mac with the game installed:

```bash
pip install -r tools/requirements.txt
python tools/extract_game_names.py   # defaults to /Applications/LANGRISSER.app
```

Then commit the updated `game_item_names.json`. The file can also be edited by hand; heroes not in it keep the BannerNews name.

Hero, soldier, item and skill names are also checked against the game. `game_name_fixes.json` maps BannerNews spellings to the game's (for example "Godlen Knight" to "Golden Knight", "Mjolnir" to "Mjölnir"), and the bot applies it when it loads data. Only certain matches go in: equal apart from case, punctuation or accents; the same exclusive item for heroes; a one- or two-letter typo for soldiers and items; a close name with a matching description for skills; or a pair checked by hand in the tool's `REVIEWED` list. To refresh it after a game update:

```bash
python tools/cross_check_game.py
```

It prints each fix and the names it could not match, which stay as BannerNews has them. Review the output, then commit `game_name_fixes.json`.

## Tests

```bash
pip install pytest
python -m pytest tests
```

`tests/test_offline.py` needs no network; the rest run against live BannerNews data, downloading each file once per run. A GitHub Action runs them on every push and once a day, so upstream format changes show up as a failed run.
