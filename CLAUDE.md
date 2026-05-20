# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the bot

```bash
source .venv/bin/activate
python bot.py
```

## Environment setup

```
DISCORD_TOKEN=your_token_here
ANNOUNCE_CHANNEL_ID=0    # optional: channel ID for new-hero announcements
```

## Installing dependencies

```bash
pip install -r requirements.txt
```

## Architecture

The bot has two modules: **`bot.py`** (Discord layer) and **`data.py`** (data layer).

**`bot.py`** — single file containing everything Discord-facing:
- Module-level constants: `RARITY_COLOR`, `RARITY_LABEL`, `BUILD_DIR`, `IMAGE_EXTS`
- Autocomplete callbacks: `_hero_ac`, `_build_ac`, `_faction_ac` — each returns up to 25 `Choice` objects; `_build_ac` derives candidates from filename stems in `builds/` only, not from `data.BUILDS`
- Embed builders: `_quickinfo_embeds`, `_bonds_embeds`, `_faction_embed`
- Slash commands registered directly on `tree` (no separate commands module): `/quickinfo`, `/build`, `/bonds`, `/faction`
- `auto_refresh` — a `@tasks.loop(hours=4)` that calls `data.check_for_updates()` and announces new heroes to `ANNOUNCE_CHANNEL_ID` if set

**`data.py`** — fetches and parses JS files from the bannernews GitHub repo:
- Module-level dicts: `HEROES`, `BONDS`, `SOLDIERS`, `BUILDS`, `HERO_NAMES` — all keyed by lowercase English name
- Translation maps `_RU_TO_EN` and `_SOLDIER_RU_EN` are populated by `load_heroes()` and `load_soldiers()` respectively; `load_bonds()` and `load_builds()` depend on them — **the order in `load_all()` is load-order-sensitive**
- All asset image URLs (portrait, chibi, item icon, talent icon, faction icon) are built from the hero's Russian name (`name_ru`) via URL helpers at the bottom of the file
- `check_for_updates()` polls the GitHub API for the latest commit SHA; the first call seeds the baseline and returns `(False, [])`, subsequent calls reload all data when the SHA changes

## Data source

All game data is fetched from `https://raw.githubusercontent.com/bannernews/langrisser/master/js/`. The `FACTION_MAP`, `STORY_MAP`, `_WEAPON_EN`, and `_ARMOR_EN` dicts in `data.py` translate Russian codes from that source into English labels. `_RU_SUPPLEMENT` hardcodes English names for heroes not yet in `heroesDat_en.js`.

## Local build image overrides

Drop an image file named after the hero (e.g., `builds/leon.png`) into `builds/`. The `/build` command uses this exclusively — its autocomplete is derived solely from filename stems in this directory. Supported extensions: `.png`, `.jpg`, `.jpeg`, `.webp`. The `/quickinfo` command also falls back to a local image when no structured build data exists.

## Adding a new slash command

Decorate a new async function with `@tree.command(...)` in `bot.py`. Reuse `_hero_ac`, `_build_ac`, or `_faction_ac` via `@app_commands.autocomplete(...)` for hero/build/faction arguments.
