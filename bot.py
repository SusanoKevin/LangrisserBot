import asyncio
import io
import json
import logging
import os
import difflib
import unicodedata

import discord
from discord import app_commands
from discord.ext import tasks
from dotenv import load_dotenv

import data

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

token = os.getenv("DISCORD_TOKEN")
if not token:
    raise RuntimeError("DISCORD_TOKEN is not set. Add it to your .env file.")

ANNOUNCE_CHANNEL_ID = int(os.getenv("ANNOUNCE_CHANNEL_ID", "0"))
ADMIN_CHANNEL_ID    = int(os.getenv("ADMIN_CHANNEL_ID", "0"))   # optional: data health alerts

REFRESH_HOURS = 4
RETRY_MINUTES = 10   # while the last load failed

BUILD_DIR = "builds"
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

RARITY_COLOR = {
    "LLR": 0xFF4500,
    "SSR": 0xFFD700,
    "SR":  0xA8A8C8,
    "R":   0xCD7F32,
    "N":   0x808080,
}

RARITY_LABEL = {
    "LLR": "★★★★★ LLR",
    "SSR": "★★★★ SSR",
    "SR":  "★★★ SR",
    "R":   "★★ R",
    "N":   "★ N",
}

_FOOTER     = "Data: bannernews.github.io/langrisser"
_SITE_URL   = "https://bannernews.github.io/langrisser/heroes_en.html"
_NOT_LOADED = "Game data is still loading — try again in a moment."
_TALENT_MAX = 2500   # leaves room for the rest of the 6,000-character message
_EMBED_BUDGET = 5500
_GEAR_NOTE  = "Build made when the hero was released; reference only."

intents = discord.Intents.default()
client  = discord.Client(intents=intents)
tree    = app_commands.CommandTree(client)


# ---------------------------------------------------------------------------
# Local image helpers (kept for /quickinfo fallback)
# ---------------------------------------------------------------------------

def find_image(hero_key: str) -> str | None:
    if not os.path.isdir(BUILD_DIR):
        return None
    no_sp = hero_key.replace(" ", "")
    and_form = hero_key.lower().replace(" & ", "and").replace(" ", "")
    # Build a set of lowercase candidate stems to match against (case-insensitive)
    candidates = {hero_key.lower(), no_sp.lower(), no_sp.replace("&", "").lower(), and_form}
    for fn in os.listdir(BUILD_DIR):
        base, ext = os.path.splitext(fn)
        if ext.lower() in IMAGE_EXTS and base.lower() in candidates:
            return os.path.join(BUILD_DIR, fn)
    return None


# ---------------------------------------------------------------------------
# Autocomplete callbacks
# ---------------------------------------------------------------------------

async def _hero_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _name_choices(data.HERO_NAMES, current)


def _all_build_stems() -> set[str]:
    if not os.path.isdir(BUILD_DIR):
        return set()
    return {os.path.splitext(fn)[0].lower() for fn in os.listdir(BUILD_DIR)
            if os.path.splitext(fn)[1].lower() in IMAGE_EXTS}


def _build_stems() -> set[str]:
    """Lowercased filename stems in the builds folder, one per hero: an "sp <hero>"
    image is reached through the SP button on "<hero>" when both exist."""
    stems = _all_build_stems()
    return {s for s in stems if not (s.startswith("sp ") and s[3:] in stems)}


def _has_sp_build(stem: str) -> bool:
    return f"sp {stem}" in _all_build_stems()


def _stem_display(stem: str) -> str:
    """Title-case a filename stem, uppercasing short tokens like 'sp'."""
    return " ".join(p.upper() if len(p) <= 2 else p.title() for p in stem.split())


async def _build_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    q = current.lower()
    stems = _build_stems()
    results: list[app_commands.Choice[str]] = []

    for stem in sorted(stems):
        if q in stem:
            results.append(app_commands.Choice(name=_stem_display(stem), value=stem))
        if len(results) >= 25:
            return results

    if q and len(results) < 25:
        for stem in sorted(stems):
            if q not in stem and difflib.SequenceMatcher(None, q, stem).ratio() > 0.45:
                results.append(app_commands.Choice(name=_stem_display(stem), value=stem))
            if len(results) >= 25:
                break

    return results


async def _faction_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    q = current.lower()
    seen: set[str] = set()
    for hero in data.HEROES.values():
        for f in hero["factions"]:
            if f not in seen and q in f.lower():
                seen.add(f)
    return [app_commands.Choice(name=f, value=f) for f in sorted(seen)][:25]


def _fold(s: str) -> str:
    """Lowercase without accents, so "mjolnir" finds "Mjölnir"."""
    return "".join(c for c in unicodedata.normalize("NFKD", s.lower()) if not unicodedata.combining(c))


def _name_choices(names: list[str], current: str) -> list[app_commands.Choice[str]]:
    """Up to 25 names, best match first: exact, starts with, contains, then close typos."""
    q = _fold(current.strip())
    if not q:
        return [app_commands.Choice(name=n, value=n) for n in names[:25]]
    ranked = []
    for n in names:
        low = _fold(n)
        tier = 0 if low == q else 1 if low.startswith(q) else 2 if q in low else 3
        ratio = difflib.SequenceMatcher(None, q, low).ratio()
        if tier < 3 or ratio > 0.45:
            ranked.append((tier, -ratio, n))
    ranked.sort()
    return [app_commands.Choice(name=n, value=n) for _, _, n in ranked[:25]]


async def _soldier_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _name_choices(sorted(s["name"] for s in data.SOLDIERS.values()), current)


async def _item_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _name_choices(sorted(i["name"] for i in data.ITEMS.values()), current)


async def _enchant_ac(interaction: discord.Interaction, current: str) -> list[app_commands.Choice[str]]:
    return _name_choices(sorted(e["name"] for e in data.ENCHANTS.values()), current)


# ---------------------------------------------------------------------------
# Embed builders
# ---------------------------------------------------------------------------

def _quickinfo_embeds(hero: dict, build: dict | None, sp: bool = False) -> list[discord.Embed]:
    """The hero's card; sp=True shows the upgraded version (SP, or SSR for R heroes):
    its talent, and all soldiers in one field."""
    sp = sp and bool(build and build.get("sp_talent"))
    upgrade = data.upgrade_label(hero) if sp else ""
    rarity = "SSR" if upgrade == "SSR" else hero.get("rarity", "")
    suffix = " SP" if upgrade == "SP" else ""
    color    = RARITY_COLOR.get(rarity, 0x4169E1)
    hero_page = hero.get("page") or _SITE_URL
    portrait  = hero.get("portrait", "")
    factions  = hero.get("factions", [])
    faction_icon = data.get_faction_icon_url(factions[0]) if factions else ""

    e1 = discord.Embed(
        title=f"{hero['name']}{suffix}  {RARITY_LABEL.get(rarity, rarity)}",
        color=color,
        url=hero_page,
    )
    if portrait:
        e1.set_thumbnail(url=portrait)

    factions_str = ", ".join(hero["factions"]) if hero.get("factions") else "Unknown"
    e1.add_field(name="Faction(s)", value=factions_str, inline=True)
    if hero.get("gender"):
        e1.add_field(name="Gender", value=hero["gender"], inline=True)
    if hero.get("story"):
        e1.add_field(name="Story", value=hero["story"], inline=True)
    tags = []
    if hero.get("forge"):
        tags.append("Forge")
    if hero.get("sp"):
        tags.append("SP")
    if tags:
        e1.add_field(name="Tags", value=", ".join(tags), inline=True)

    if not build:
        chibi = hero.get("chibi", "")
        if chibi:
            e1.set_image(url=chibi)
        e1.description = f"No build data found.\n[View on bannernews]({_SITE_URL})"
        if faction_icon:
            e1.set_footer(text=_FOOTER, icon_url=faction_icon)
        else:
            e1.set_footer(text=_FOOTER)
        return [e1]

    if sp:
        talent = build["sp_talent"]
        desc = talent["desc"] or "*BannerNews has not translated this talent yet.*"
        e1.description = f"**{upgrade} Talent: {talent['name']}**\n" + _clip(desc, _TALENT_MAX)
        talent_icon = talent["icon"]
    else:
        if build.get("talent_name"):
            # The description holds 4,096 characters, so long talents are not cut mid-sentence
            e1.description = f"**Talent: {build['talent_name']}**\n" + _clip(build.get("talent_desc", ""), _TALENT_MAX)
        talent_icon = hero.get("talent_icon", "")
    if talent_icon:
        e1.set_image(url=talent_icon)
    else:
        chibi = hero.get("chibi", "")
        if chibi:
            e1.set_image(url=chibi)

    bonuses = []
    for label, key in [("HP", "sold_hp"), ("ATK", "sold_atk"), ("DEF", "sold_def"), ("MDEF", "sold_mdef")]:
        if build.get(key):
            bonuses.append(f"{label} {build[key]}")
    if bonuses:
        e1.add_field(name="Soldier Bonuses", value="  ".join(bonuses), inline=True)

    gear_parts = []
    if build.get("weapons"):
        gear_parts.append("**Weapons:** " + ", ".join(build["weapons"]))
    if build.get("armor"):
        gear_parts.append("**Armor:** " + build["armor"])
    if gear_parts:
        e1.add_field(name="Equipment Restrictions", value="\n".join(gear_parts), inline=True)

    soldiers = build.get("soldiers", []) + (build.get("soldiers_sp", []) if sp else [])
    if soldiers:
        e1.add_field(name="Recommended Soldiers", value=_clip(", ".join(soldiers), 1024), inline=False)
    if build.get("soldiers_sp") and not sp:
        e1.add_field(name="SP Soldiers", value=_clip(", ".join(build["soldiers_sp"]), 1024), inline=False)

    if faction_icon:
        e1.set_footer(text=_FOOTER, icon_url=faction_icon)
    else:
        e1.set_footer(text=_FOOTER)

    if not build.get("item_name"):
        return [e1]

    e2 = discord.Embed(color=color)
    item_val = f"**{build['item_name']}**"
    if build.get("item_stats"):
        item_val += f"\n{build['item_stats']}"
    if build.get("item_desc"):
        desc = build["item_desc"]
        if len(desc) > 300:
            desc = desc[:297] + "…"
        item_val += f"\n{desc}"
    e2.add_field(name="Exclusive Equipment", value=item_val, inline=False)
    item_icon = hero.get("item_icon", "")
    if item_icon:
        e2.set_thumbnail(url=item_icon)

    return [e1, e2]


def _bonds_embeds(hero_name: str, bond: dict, hero: dict) -> list[discord.Embed]:
    def_partner = bond.get("def_bond")
    atk_partner = bond.get("atk_bond")

    embed = discord.Embed(title=hero_name, color=0x00BFFF)
    portrait = hero.get("portrait", "")
    if portrait:
        embed.set_thumbnail(url=portrait)

    if def_partner:
        embed.add_field(name="DEF Bond Partner", value=def_partner, inline=True)
    if atk_partner:
        embed.add_field(name="ATK Bond Partner", value=atk_partner, inline=True)
    if bond.get("needed_for_def"):
        embed.add_field(name="Needed for DEF bonds by", value=", ".join(bond["needed_for_def"])[:1024], inline=False)
    if bond.get("needed_for_atk"):
        embed.add_field(name="Needed for ATK bonds by", value=", ".join(bond["needed_for_atk"])[:1024], inline=False)
    if not any([def_partner, atk_partner, bond.get("needed_for_def"), bond.get("needed_for_atk")]):
        embed.description = "No bond information available."
    embed.set_footer(text=_FOOTER)

    return [embed]


def _faction_embed(faction_name: str, heroes: list[dict]) -> discord.Embed:
    embed = discord.Embed(title=faction_name, color=0x2E8B57)
    if icon := data.get_faction_icon_url(faction_name):
        embed.set_thumbnail(url=icon)
    by_rarity: dict[str, list[str]] = {}
    for h in heroes:
        by_rarity.setdefault(h["rarity"], []).append(h["name"])
    for rarity in ["LLR", "SSR", "SR", "R", "N"]:
        if rarity not in by_rarity:
            continue
        embed.add_field(
            name=RARITY_LABEL.get(rarity, rarity),
            value=", ".join(sorted(by_rarity[rarity]))[:1024],
            inline=False,
        )
    embed.set_footer(text=f"{len(heroes)} heroes total • {_FOOTER}")
    return embed


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _stars(n: str) -> str:
    return f"{'★' * int(n)} ({n})" if n.isdigit() else (n or "?")


def _gear_embed(hero: dict, rec: dict) -> discord.Embed:
    embed = discord.Embed(title=f"Recommended build: {hero['name']}",
                          color=RARITY_COLOR.get(hero.get("rarity", ""), 0x4169E1),
                          url=hero.get("page") or _SITE_URL)
    if portrait := hero.get("portrait"):
        embed.set_thumbnail(url=portrait)
    if rec["pve"] or rec["pvp"]:
        embed.add_field(name="Rating", value=f"PvE {_stars(rec['pve'])}\nPvP {_stars(rec['pvp'])}", inline=False)
    for label, key in [("Enchantments", "enchants"), ("Weapon", "weapon"), ("Armor", "armor"),
                       ("Helmet", "helmet"), ("Accessory", "accessory"), ("Soldiers", "soldiers")]:
        if rec.get(key):
            embed.add_field(name=label, value=_clip(", ".join(rec[key]), 1024), inline=key != "soldiers")
    embed.set_footer(text=f"{_GEAR_NOTE} • {_FOOTER}")
    return embed


def _skills_embed(hero: dict, skills: list[dict]) -> discord.Embed:
    embed = discord.Embed(title=f"Skills: {hero['name']}", color=0x8A2BE2,
                          url=hero.get("page") or _SITE_URL)
    if portrait := hero.get("portrait"):
        embed.set_thumbnail(url=portrait)
    shown = skills[:25]
    per_skill = min(1024, _EMBED_BUDGET // max(1, len(shown)))
    for sk in shown:
        facts = [sk["type"].capitalize()] + [f"{lbl} {v}" for lbl, v in
                 [("Cost", sk["cost"]), ("CD", sk["cd"]), ("Range", sk["range"]), ("Span", sk["span"])] if v]
        header = "*" + " · ".join(f for f in facts if f) + "*\n"
        embed.add_field(name=_clip(sk["name"], 256),
                        value=header + _clip(sk["desc"] or "-", max(1, per_skill - len(header))),
                        inline=False)
    embed.set_footer(text=_FOOTER)
    return embed


def _soldier_embed(sold: dict) -> discord.Embed:
    embed = discord.Embed(title=sold["name"], description=_clip(sold.get("desc", ""), 2000),
                          color=0xB8860B)
    if icon := sold.get("icon"):
        embed.set_thumbnail(url=icon)
    for label, key in [("HP", "hp"), ("ATK", "atk"), ("DEF", "def"), ("MDEF", "mdef"),
                       ("Mobility", "mobility"), ("Range", "range"),
                       ("Class", "troop_class"), ("Move type", "move_type")]:
        if sold.get(key):
            embed.add_field(name=label, value=str(sold[key]).title() if key == "troop_class" else sold[key])
    if sold.get("heroes"):
        embed.add_field(name="Heroes", value=_clip(", ".join(sold["heroes"]), 1024), inline=False)
    embed.set_footer(text=_FOOTER)
    return embed


def _item_embed(item: dict) -> discord.Embed:
    embed = discord.Embed(title=item["name"], description=_clip(item.get("desc", ""), 2000), color=0x708090)
    if icon := item.get("icon"):
        embed.set_thumbnail(url=icon)
    if item.get("slot"):
        embed.add_field(name="Slot", value=item["slot"])
    if item.get("stats"):
        embed.add_field(name="Stats", value=item["stats"])
    embed.set_footer(text=_FOOTER)
    return embed


def _enchant_embed(ench: dict) -> discord.Embed:
    embed = discord.Embed(title=ench["name"], color=0x20B2AA)
    embed.set_thumbnail(url=ench["icon"])
    for line in (ench.get("two"), ench.get("four")):
        if line:
            pieces, _, effect = line.partition(":")
            embed.add_field(name=f"{pieces.strip()} pieces", value=_clip(effect.strip() or line, 1024), inline=False)
    embed.set_footer(text=_FOOTER)
    return embed


# ---------------------------------------------------------------------------
# Auto-refresh loop
# ---------------------------------------------------------------------------

# The last report posted, kept next to the data cache so a restart doesn't repeat it
_HEALTH_PATH = os.path.join(os.path.dirname(data._CACHE_PATH), "health_report.json")


def _last_health() -> list[str]:
    try:
        with open(_HEALTH_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return []


def _save_health(problems: list[str]) -> None:
    try:
        with open(_HEALTH_PATH, "w", encoding="utf-8") as fh:
            json.dump(problems, fh)
    except OSError as e:
        logger.warning(f"Could not save health report: {e}")


async def _report_health() -> None:
    """Log data problems, and post them to ADMIN_CHANNEL_ID when they change."""
    problems = await asyncio.to_thread(data.health_report)
    if problems == _last_health():
        return
    _save_health(problems)
    for p in problems:
        logger.warning(f"Data health: {p}")
    channel = client.get_channel(ADMIN_CHANNEL_ID) if ADMIN_CHANNEL_ID else None
    if channel:
        text = "\n".join(f"• {p}" for p in problems) or "All data checks pass again."
        try:
            await channel.send(f"**BannerNews data health**\n{text}"[:2000])
        except discord.HTTPException as e:
            logger.error(f"Failed to send health report: {e}")


def _set_refresh_interval() -> None:
    """Retry every few minutes while the last load failed, else check every few hours."""
    want = (0, RETRY_MINUTES) if not data._load_ok else (REFRESH_HOURS, 0)
    if (auto_refresh.hours, auto_refresh.minutes) != want:
        auto_refresh.change_interval(hours=want[0], minutes=want[1])


@tasks.loop(hours=REFRESH_HOURS)
async def auto_refresh():
    try:
        updated, new_heroes = await asyncio.to_thread(data.check_for_updates)
    except Exception as e:
        logger.error(f"Update check failed: {e}")
        updated, new_heroes = False, []
    _set_refresh_interval()

    if not updated:
        return

    logger.info(f"Data refreshed. {len(new_heroes)} new hero(es): {new_heroes}")
    await _report_health()

    if new_heroes and ANNOUNCE_CHANNEL_ID:
        channel = client.get_channel(ANNOUNCE_CHANNEL_ID)
        if channel:
            hero_list = ", ".join(f"**{h}**" for h in new_heroes)
            embed = discord.Embed(
                title="New heroes added!",
                description=hero_list,
                color=0x00FF7F,
            )
            embed.set_footer(text="Use /quickinfo <name> to look them up")
            try:
                await channel.send(embed=embed)
            except discord.HTTPException as e:
                logger.error(f"Failed to send new-hero announcement: {e}")


@auto_refresh.before_loop
async def before_refresh():
    await client.wait_until_ready()


# ---------------------------------------------------------------------------
# Base / SP tabs
# ---------------------------------------------------------------------------

class TabButton(discord.ui.DynamicItem[discord.ui.Button],
                template=r"tab:(?P<cmd>qi|bd):(?P<tab>base|sp):(?P<user>\d+):(?P<key>.+)"):
    """A Base or SP button. Everything it needs is in its custom ID, so buttons on
    old messages keep working after the bot restarts. Only the person who ran the
    command can switch tabs."""

    def __init__(self, cmd: str, tab: str, user_id: int, key: str, active: bool = False):
        upgrade = data.upgrade_label(data.HEROES[key]) if cmd == "qi" and key in data.HEROES else "SP"
        super().__init__(discord.ui.Button(
            label=upgrade if tab == "sp" else "Base",
            style=discord.ButtonStyle.primary if active else discord.ButtonStyle.secondary,
            disabled=active,
            custom_id=f"tab:{cmd}:{tab}:{user_id}:{key}",
        ))
        self.cmd, self.tab, self.user_id, self.key = cmd, tab, user_id, key

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match):
        return cls(match["cmd"], match["tab"], int(match["user"]), match["key"])

    async def callback(self, interaction: discord.Interaction) -> None:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                "Only the person who ran this command can switch tabs. Run it yourself to get your own.",
                ephemeral=True)
            return
        if self.cmd == "qi":
            hero, build = data.HEROES.get(self.key), data.BUILDS.get(self.key)
            if not hero:
                await interaction.response.send_message("That hero is no longer in the data.", ephemeral=True)
                return
            await interaction.response.edit_message(
                embeds=_quickinfo_embeds(hero, build, sp=self.tab == "sp"),
                view=_tabs("qi", self.key, self.user_id, self.tab))
            return
        stem = f"sp {self.key}" if self.tab == "sp" else self.key
        if not (path := find_image(stem)):
            await interaction.response.send_message("That build image is no longer available.", ephemeral=True)
            return
        await interaction.response.edit_message(
            embed=_build_embed(stem, path), attachments=[_build_file(path)],
            view=_tabs("bd", self.key, self.user_id, self.tab))


def _tabs(cmd: str, key: str, user_id: int, active: str = "base") -> discord.ui.View | None:
    """Base and SP buttons, the shown tab highlighted; None if the ID would be too long."""
    if len(f"tab:{cmd}:base:{user_id}:{key}") > 100:   # Discord's custom ID limit
        return None
    view = discord.ui.View(timeout=None)
    for tab in ("base", "sp"):
        view.add_item(TabButton(cmd, tab, user_id, key, active=tab == active))
    return view


client.add_dynamic_items(TabButton)


def _upload_name(path: str) -> str:
    """Discord turns spaces in uploaded file names into underscores; match it so
    attachment:// finds the image ("SP Rachel.png")."""
    return os.path.basename(path).replace(" ", "_")


def _build_file(path: str) -> discord.File:
    return discord.File(path, filename=_upload_name(path))


def _build_embed(stem: str, path: str) -> discord.Embed:
    embed = discord.Embed(title=_stem_display(stem), color=0x4169E1)
    embed.set_image(url=f"attachment://{_upload_name(path)}")
    embed.set_footer(text=_FOOTER)
    return embed


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@tree.command(name="quickinfo", description="Hero info + build for a Langrisser hero, or list all heroes")
@app_commands.describe(hero="Hero name (leave blank to list all heroes)")
@app_commands.autocomplete(hero=_hero_ac)
async def quickinfo(interaction: discord.Interaction, hero: str = None):
    if not data.HEROES:
        await interaction.response.send_message(_NOT_LOADED, ephemeral=True)
        return

    if hero is None:
        hero_list = "\n".join(data.HERO_NAMES)
        file = discord.File(io.BytesIO(hero_list.encode()), filename="heroes.txt")
        embed = discord.Embed(
            title=f"Langrisser Heroes — {len(data.HERO_NAMES)} total",
            description="Full list attached. Use `/quickinfo <name>` for details.",
            color=0x4169E1,
        )
        preview = "\n".join(f"• {n}" for n in data.HERO_NAMES[:20])
        if len(data.HERO_NAMES) > 20:
            preview += f"\n… and {len(data.HERO_NAMES) - 20} more"
        embed.add_field(name="Preview", value=preview, inline=False)
        embed.set_footer(text=_FOOTER)
        await interaction.response.send_message(embed=embed, file=file)
        return

    hero_key = data.find_hero(hero)
    if hero_key is None:
        await interaction.response.send_message(f"Hero `{hero}` not found.", ephemeral=True)
        return

    hero_info = data.HEROES[hero_key]
    build_info = data.BUILDS.get(hero_key)
    embeds = _quickinfo_embeds(hero_info, build_info)

    if not build_info:
        local_img = find_image(hero_key)
        if local_img:
            await interaction.response.send_message(embeds=embeds, file=discord.File(local_img))
            return

    if build_info and build_info.get("sp_talent") and (view := _tabs("qi", hero_key, interaction.user.id)):
        await interaction.response.send_message(embeds=embeds, view=view)
        return
    await interaction.response.send_message(embeds=embeds)


@tree.command(name="build", description="Show the build image for a Langrisser hero")
@app_commands.describe(hero="Hero name")
@app_commands.autocomplete(hero=_build_ac)
async def cmd_build(interaction: discord.Interaction, hero: str):
    stem = hero.lower()
    img_path = find_image(stem)
    if not img_path:
        await interaction.response.send_message(
            f"No build image available for **{_stem_display(stem)}**.", ephemeral=True
        )
        return
    kwargs = {"embed": _build_embed(stem, img_path), "file": _build_file(img_path)}
    if _has_sp_build(stem) and (view := _tabs("bd", stem, interaction.user.id)):
        kwargs["view"] = view
    await interaction.response.send_message(**kwargs)


@tree.command(name="bonds", description="Show bond information for a hero")
@app_commands.describe(hero="Hero name")
@app_commands.autocomplete(hero=_hero_ac)
async def bonds(interaction: discord.Interaction, hero: str):
    if not data.BONDS:
        await interaction.response.send_message(_NOT_LOADED, ephemeral=True)
        return
    key = data.find_hero(hero)
    if key is None:
        await interaction.response.send_message(f"Hero `{hero}` not found.", ephemeral=True)
        return
    hero_info = data.HEROES[key]
    bond = data.BONDS.get(key)
    if bond is None:
        await interaction.response.send_message(
            f"No bond data found for **{hero_info['name']}**.", ephemeral=True
        )
        return
    await interaction.response.send_message(embeds=_bonds_embeds(hero_info["name"], bond, hero_info))


@tree.command(name="faction", description="List all heroes in a faction")
@app_commands.describe(name="Faction name")
@app_commands.autocomplete(name=_faction_ac)
async def faction(interaction: discord.Interaction, name: str):
    if not data.HEROES:
        await interaction.response.send_message(_NOT_LOADED, ephemeral=True)
        return
    q = name.lower().strip()
    matched = [h for h in data.HEROES.values() if any(q in f.lower() for f in h["factions"])]
    if not matched:
        await interaction.response.send_message(f"No heroes found for faction `{name}`.", ephemeral=True)
        return
    faction_display = next((f for h in matched for f in h["factions"] if q in f.lower()), name.title())
    await interaction.response.send_message(embed=_faction_embed(faction_display, matched))


async def _hero_or_reply(interaction: discord.Interaction, hero: str) -> dict | None:
    """Resolve a hero name, replying with an error when it can't be used."""
    if not data.HEROES:
        await interaction.response.send_message(_NOT_LOADED, ephemeral=True)
        return None
    key = data.find_hero(hero)
    if key is None:
        await interaction.response.send_message(f"Hero `{hero}` not found.", ephemeral=True)
        return None
    return data.HEROES[key]


@tree.command(name="gear", description="BannerNews recommended gear, enchantments and soldiers for a hero")
@app_commands.describe(hero="Hero name")
@app_commands.autocomplete(hero=_hero_ac)
async def gear(interaction: discord.Interaction, hero: str):
    if not (hero_info := await _hero_or_reply(interaction, hero)):
        return
    rec = (data.BUILDS.get(hero_info["name"].lower()) or {}).get("rec")
    if not rec:
        await interaction.response.send_message(
            f"BannerNews has no recommended build for **{hero_info['name']}** yet.", ephemeral=True)
        return
    await interaction.response.send_message(embed=_gear_embed(hero_info, rec))


@tree.command(name="skills", description="A hero's personal skills")
@app_commands.describe(hero="Hero name")
@app_commands.autocomplete(hero=_hero_ac)
async def skills(interaction: discord.Interaction, hero: str):
    if not (hero_info := await _hero_or_reply(interaction, hero)):
        return
    hero_skills = data.SKILLS.get(hero_info["name"].lower())
    if not hero_skills:
        await interaction.response.send_message(
            f"No skill data found for **{hero_info['name']}**.", ephemeral=True)
        return
    await interaction.response.send_message(embed=_skills_embed(hero_info, hero_skills))


async def _lookup(interaction: discord.Interaction, table: dict, query: str, kind: str) -> dict | None:
    if not table:
        await interaction.response.send_message(_NOT_LOADED, ephemeral=True)
        return None
    key = data.best_match(query, list(table.keys()))
    if key is None:
        await interaction.response.send_message(f"{kind} `{query}` not found.", ephemeral=True)
        return None
    return table[key]


@tree.command(name="soldier", description="Stats and description for a soldier")
@app_commands.describe(name="Soldier name")
@app_commands.autocomplete(name=_soldier_ac)
async def soldier(interaction: discord.Interaction, name: str):
    if sold := await _lookup(interaction, data.SOLDIERS, name, "Soldier"):
        await interaction.response.send_message(embed=_soldier_embed(sold))


@tree.command(name="item", description="Stats and effect for a piece of common equipment")
@app_commands.describe(name="Item name")
@app_commands.autocomplete(name=_item_ac)
async def item(interaction: discord.Interaction, name: str):
    if found := await _lookup(interaction, data.ITEMS, name, "Item"):
        await interaction.response.send_message(embed=_item_embed(found))


@tree.command(name="enchant", description="Set bonuses for an enchantment")
@app_commands.describe(name="Enchantment name")
@app_commands.autocomplete(name=_enchant_ac)
async def enchant(interaction: discord.Interaction, name: str):
    if found := await _lookup(interaction, data.ENCHANTS, name, "Enchantment"):
        await interaction.response.send_message(embed=_enchant_embed(found))


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------

_started = False


@client.event
async def on_ready():
    # on_ready fires again after a full reconnect; the startup work must only run once
    global _started
    if _started:
        logger.info("Reconnected to Discord")
        return
    _started = True
    logger.info(f"Logged in as {client.user} — loading game data...")
    await asyncio.to_thread(data.load_all)

    try:
        await asyncio.to_thread(data.check_for_updates)
    except Exception as e:
        logger.warning(f"Could not seed commit SHA: {e}")

    await tree.sync()
    logger.info(
        f"Ready — {len(data.HEROES)} heroes, "
        f"{len(data.BONDS)} bonds, "
        f"{len(data.BUILDS)} builds loaded."
    )
    _set_refresh_interval()
    auto_refresh.start()
    await _report_health()


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

client.run(token)
