import os
import re
import html
import json
import datetime
import difflib
import logging
import urllib.parse
import urllib.request

import bannernews
from bannernews import Names

logger = logging.getLogger(__name__)

_BASE_URL          = "https://raw.githubusercontent.com/bannernews/langrisser/master/js/"
_GITHUB_API        = "https://api.github.com/repos/bannernews/langrisser/commits"
_GITHUB_TREE       = "https://api.github.com/repos/bannernews/langrisser/git/trees/HEAD?recursive=1"
_ENCHANT_ICON_BASE = "https://bannernews.github.io/langrisser/images/chants/"
_SITE              = "https://bannernews.github.io/langrisser/"
_CACHE_PATH        = os.getenv("CACHE_PATH", "cache.json")
# OFFLINE=1: serve only the saved copy at CACHE_PATH and never contact BannerNews or GitHub
_OFFLINE           = os.getenv("OFFLINE", "").strip().lower() in ("1", "true", "yes")
_UA                = {"User-Agent": "KillerWhalesBot"}

# English faction names, as in the game
FACTION_NAMES = list(bannernews.FACTIONS.values())

_ITEM_SLOT_EN = {"weapon": "Weapon", "body": "Armor", "hat": "Helmet", "accessoir": "Accessory"}

# Every file in the upstream js/ folder as of 2026-12-06; the health report flags new ones
_KNOWN_JS = {
    "bondDat.js", "bondDat_en.js", "data.js", "dataTable.js", "dataTableChrisLLR.js",
    "dataTableChrisLLR_en.js", "dataTableChrisLLR_en_mob.js", "dataTableChrisLLR_mob.js",
    "dataTable_en.js", "dataTable_en_mob.js", "dataTable_mob.js", "en_data.js", "hero.js",
    "hero_en.js", "heroesDat.js", "heroesDat_en.js", "heroesDat_en_mob.js", "heroesDat_mob.js",
    "itemDat.js", "itemDat_en.js", "itemDat_en_mob.js", "itemDat_mob.js", "main.js",
    "main_mob.js", "persItemDat.js", "persItemDat_en.js", "persItemDat_en_mob.js",
    "persItemDat_mob.js", "slider.js", "soldDat.js", "soldDat_en.js", "soldDat_en_mob.js",
    "soldDat_mob.js", "soldDat_sp.js", "soldDat_sp_en.js",
}

HEROES:     dict[str, dict]       = {}
BONDS:      dict[str, dict]       = {}
SOLDIERS:   dict[str, dict]       = {}
BUILDS:     dict[str, dict]       = {}
ITEMS:      dict[str, dict]       = {}
ENCHANTS:   dict[str, dict]       = {}
SKILLS:     dict[str, list[dict]] = {}
HERO_NAMES: list[str]             = []

# Translation tables of the last load; never cached
_names: Names = Names()
_last_commit_sha: str = ""
_load_ok: bool = False

# Everything the disk cache saves and restores
_CACHE_KEYS = (
    "HEROES", "BONDS", "SOLDIERS", "BUILDS", "ITEMS", "ENCHANTS", "SKILLS", "HERO_NAMES",
)


# ---------------------------------------------------------------------------
# Fetching & parsing
# ---------------------------------------------------------------------------

def _fetch_url(url: str) -> str:
    req = urllib.request.Request(url, headers=_UA)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read().decode()


def _api_get(url: str):
    """GitHub API call; an optional GITHUB_TOKEN raises the limit from 60 to 5,000 calls an hour."""
    headers = dict(_UA)
    if token := os.getenv("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20) as r:
        return json.loads(r.read())


def _fetch(filename: str) -> str:
    return _fetch_url(_BASE_URL + filename)


def _extract_array(js: str, var_name: str) -> list:
    """Locate a JS variable assignment and extract its array value as JSON."""
    m = re.search(rf'var\s+{re.escape(var_name)}\s*=', js)
    if not m:
        raise ValueError(f"Variable '{var_name}' not found in JS")
    start = js.index("[", m.end())
    depth, in_str, escape = 0, False, False
    i = start
    while i < len(js):
        c = js[i]
        if escape:
            escape = False
        elif c == "\\" and in_str:
            escape = True
        elif c == '"' and not in_str:
            in_str = True
        elif c == '"' and in_str:
            in_str = False
        elif not in_str:
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    break
        i += 1
    return json.loads(js[start : i + 1])


def _field(row: list, i: int) -> str:
    return row[i].strip() if i < len(row) and row[i] else ""


def _clean_html(s: str) -> str:
    """Turn the site's <br>/<b> markup into Discord text and drop any other tags."""
    s = re.sub(r"<\s*br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<\s*/?\s*b\s*>", "**", s, flags=re.I)
    return bannernews.english_text(html.unescape(re.sub(r"<[^>]*>", "", s)))


# Exclusive item names read from the game client (tools/extract_game_names.py).
# They win over BannerNews, which uses placeholders and has typos.
_GAME_NAMES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_item_names.json")
# BannerNews names that differ from the game's (tools/cross_check_game.py):
# {"heroes" | "soldiers" | "items" | "skills": {BannerNews name, lowercase: game name}}
_GAME_FIXES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "game_name_fixes.json")


def _load_game_fixes() -> dict[str, dict[str, str]]:
    try:
        with open(_GAME_FIXES_PATH, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as e:
        logger.warning(f"Could not read game name fixes: {e}")
        return {}
    return {k: v for k, v in raw.items() if not k.startswith("_") and isinstance(v, dict)}


_GAME_FIXES = _load_game_fixes()


def _game_fix(category: str, name: str) -> str:
    """The game's spelling of a BannerNews name; SP soldiers keep their " SP"."""
    fixes = _GAME_FIXES.get(category, {})
    if category == "soldiers" and name.endswith(" SP"):
        base = name.removesuffix(" SP")
        return fixes.get(base.lower(), base) + " SP"
    return fixes.get(name.lower(), name)


def _game_hero_key(name: str) -> str:
    """BannerNews mixes "&" and "and" in hero names; compare them the same way."""
    return name.lower().replace(" & ", " and ")


def _load_game_item_names() -> dict[str, str]:
    """{BannerNews hero key: exclusive item name}; empty if the file is missing."""
    try:
        with open(_GAME_NAMES_PATH, encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError) as e:
        logger.warning(f"Could not read game item names: {e}")
        return {}
    names = {}
    for hero, item in raw.items():
        if hero.startswith("_"):
            continue
        names[_game_hero_key(hero)] = item
    return names


def _item_name(s: str) -> str:
    """The site uses "Global - dd.mm.yyyy" as a placeholder until an item's name is listed."""
    m = re.fullmatch(r"Global\s*-\s*(\d{2}\.\d{2}\.\d{4})", s)
    if not m:
        return s
    d = datetime.datetime.strptime(m.group(1), "%d.%m.%Y")
    return f"Unnamed (global release {d:%b} {d.day}, {d.year})"


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------

def load_heroes() -> dict:
    rows = _extract_array(_fetch("heroesDat_en.js"), "heroesDat")
    heroes = {}
    for row in rows[1:]:
        if not (name_en := bannernews.latinize(row[1].strip())):
            continue
        name_en = _game_fix("heroes", name_en)
        _names.add_hero(row[0], name_en)
        factions, gender = _names.factions(row[2])
        heroes[name_en.lower()] = {
            "name":     name_en,
            "factions": factions,
            "gender":   gender,
            "rarity":   row[3],
            "forge":    row[4] == "forge",
            "sp":       row[5] == "SP",
            "story":    _names.story(row[6]),
            "chibi":    "",
            **bannernews.hero_images(row[0].strip()),
        }
    logger.info(f"Loaded {len(heroes)} heroes")
    return {"HEROES": heroes, "HERO_NAMES": sorted(h["name"] for h in heroes.values())}


def load_bonds() -> dict:
    # Bond partner fields can hold comma-separated lists
    partners = lambda s: ", ".join(_names.heroes_in(s)) or None
    rows = _extract_array(_fetch("bondDat_en.js"), "bondDat")
    bonds: dict[str, dict] = {}
    for row in rows[1:]:
        if not (name_en := _names.hero(row[0])):
            continue
        bonds[name_en.lower()] = {
            "name":           name_en,
            "def_bond":       partners(row[1]),
            "atk_bond":       partners(row[2]),
            "needed_for_def": _names.heroes_in(row[3]),
            "needed_for_atk": _names.heroes_in(row[4]),
        }
    logger.info(f"Loaded {len(bonds)} bond entries")
    return {"BONDS": bonds}


def load_soldiers() -> dict:
    # SP soldiers live in their own file with the same columns
    rows = [row for f in ("soldDat_en.js", "soldDat_sp_en.js")
            for row in _extract_array(_fetch(f), "soldDat")[1:]]
    soldiers = {}
    for row in rows:
        if not (name_en := _game_fix("soldiers", row[1].strip())):
            continue
        _names.add_soldier(row[0], name_en)
        soldiers[name_en.lower()] = {
            "name":        name_en,
            "hp":          row[2],
            "atk":         row[3],
            "def":         row[4],
            "mdef":        row[5],
            "mobility":    row[6],
            "range":       row[7],
            "desc":        _clean_html(row[9]),
            "troop_class": row[10],
            "heroes":      _names.heroes_in(row[11]),
            "move_type":   _names.move_type(_field(row, 12)),
            "icon":        bannernews.soldier_icon(row[0]),
        }
    logger.info(f"Loaded {len(soldiers)} soldiers")
    return {"SOLDIERS": soldiers}


def load_items() -> dict:
    items = {}
    for row in _extract_array(_fetch("itemDat_en.js"), "itemDat")[1:]:
        if not (name_en := _game_fix("items", _field(row, 1))):
            continue
        _names.add_item(_field(row, 0), name_en)
        items[name_en.lower()] = {
            "name":    name_en,
            "slot":    _ITEM_SLOT_EN.get(_field(row, 2), _field(row, 2)),
            "stats":   ", ".join(
                f"{lbl} +{v}"
                for lbl, idx in [("HP", 3), ("ATK", 4), ("INT", 5), ("DEF", 6), ("MDEF", 7), ("SKILL", 8)]
                if (v := _field(row, idx))
            ),
            "desc":    _clean_html(_field(row, 10)),
            "icon":    bannernews.item_icon(_field(row, 0)),
        }
    logger.info(f"Loaded {len(items)} items")
    return {"ITEMS": items}


_ENCHANT_RE = re.compile(
    r'images/chants/([^"]+)"[^>]*></td>\s*<td[^>]*><b>([^<]+)</b></td></tr>'
    r'\s*<tr><td[^>]*>(.*?)</td></tr>\s*<tr><td[^>]*>(.*?)</td></tr>',
    re.S,
)


def load_enchants() -> dict:
    """Enchantments only exist as HTML pages. Builds name them in Russian, so the
    Russian page is read only to pair each name with the English one by icon file."""
    ru_by_icon = {icon: name for icon, name, *_ in _ENCHANT_RE.findall(_fetch_url(_SITE + "chants.html"))}
    enchants = {}
    for icon, name, two, four in _ENCHANT_RE.findall(_fetch_url(_SITE + "chants_en.html")):
        name = name.strip()
        enchants[name.lower()] = {
            "name": name,
            "two":  _clean_html(two).strip(),
            "four": _clean_html(four).strip(),
            "icon": _ENCHANT_ICON_BASE + urllib.parse.quote(icon),
        }
        if icon in ru_by_icon:
            _names.add_enchant(ru_by_icon[icon], name)
    if not enchants:
        raise ValueError("No enchantments found in chants_en.html")
    logger.info(f"Loaded {len(enchants)} enchantments")
    return {"ENCHANTS": enchants}


def _build_entry(name_en: str, row: list) -> dict:
    return {
        "name":           name_en,
        "talent_name":    _game_fix("skills", _field(row, 6)),
        "talent_desc":    _clean_html(_field(row, 7)),
        "item_name":      _item_name(_field(row, 8)),
        "item_stats":     ", ".join(
            f"{lbl} +{v}"
            for lbl, idx in [("HP",10),("ATK",11),("INT",12),("DEF",13),("MDEF",14),("SKILL",15)]
            if (v := _field(row, idx))
        ),
        "item_desc":      _clean_html(_field(row, 16)),
        "sold_hp":        f"+{hp}%" if (hp := _field(row, 18)) else "",
        "sold_atk":       f"+{atk}%" if (atk := _field(row, 19)) else "",
        "sold_def":       f"+{df}%" if (df := _field(row, 20)) else "",
        "sold_mdef":      f"+{mdef}%" if (mdef := _field(row, 21)) else "",
        "soldiers":       _names.soldiers_in(_field(row, 22)),
        "soldiers_sp":    _names.soldiers_in(_field(row, 23)),
        "weapons":        _names.weapons_in(_field(row, 24)),
        "armor":          _names.armor(_field(row, 25)),
        "rec":            None,
        "sp_talent":      None,
    }


def _sp_talents(js: str) -> dict[str, dict]:
    """SPtalent: hero, Russian talent name, English description, English name.

    Matched by hero name, not by the dataTable index column, which is off for
    some heroes upstream. Returns {Russian hero key: talent}.
    """
    if "var SPtalent" not in js:
        return {}
    talents = {}
    for row in _extract_array(js, "SPtalent")[1:]:
        if (name := _field(row, 3)) and (hero := _field(row, 0)):
            desc = _clean_html(_field(row, 2))
            if bannernews.CYRILLIC.search(desc):   # not translated upstream yet: hide it
                _names.untranslated.add(f"{_names.hero(hero) or 'a hero'}'s SP talent text")
                desc = ""
            talents[hero.lower()] = {
                "name": _game_fix("skills", name),
                "desc": desc,
                "icon": bannernews.sp_talent_icon(hero),
            }
    return talents


def _rec_entry(row: list, exclusive: dict[str, str]) -> dict | None:
    """The site's "Rating and recommendations" panel: columns as in the `builds` header."""
    if not any(_field(row, i) for i in range(1, 9)):
        return None
    return {
        "enchants":  _names.enchants_in(_field(row, 1)),
        "pve":       _field(row, 2),
        "pvp":       _field(row, 3),
        "weapon":    _names.gear_in(_field(row, 4), exclusive),
        "armor":     _names.gear_in(_field(row, 5), exclusive),
        "helmet":    _names.gear_in(_field(row, 6), exclusive),
        "accessory": _names.gear_in(_field(row, 7), exclusive),
        "soldiers":  _names.soldiers_in(_field(row, 8)),
    }


def _skill_types(js: str) -> list[str]:
    m = re.search(r"var\s+skill_type\s*=\s*\[([^\]]*)\]", js)
    return re.findall(r"'([^']*)'", m.group(1)) if m else []


def _parse_skills(rows: list, types: list[str]) -> dict[str, list[dict]]:
    """persSkills: a row holding only a hero name starts that hero's skill list."""
    skills: dict[str, list[dict]] = {}
    current: list[dict] | None = None
    for row in rows[1:]:
        if not any(_field(row, i) for i in range(1, 8)):
            hero = _names.hero(_field(row, 0))
            current = skills.setdefault(hero.lower(), []) if hero else None
            continue
        if current is None or not _field(row, 0):
            continue
        t = _field(row, 3)
        current.append({
            "name":  _game_fix("skills", _field(row, 0)),
            "cost":  _field(row, 2),
            "type":  types[int(t)] if t.isdigit() and int(t) < len(types) else t,
            "range": bannernews.english_text(_field(row, 4)),
            "span":  bannernews.english_text(_field(row, 5)),
            "cd":    bannernews.english_text(_field(row, 6)),
            "desc":  _clean_html(_field(row, 7)),
        })
    return {k: v for k, v in skills.items() if v}


def load_builds() -> dict:
    """en_data.js holds builds, recommended builds, skills and class stats; read it once."""
    builds: dict[str, dict] = {}
    skills: dict[str, list[dict]] = {}
    game_names = _load_game_item_names()
    # Brightsummoner (ChrisLLR) has its own page and data file, same layout as en_data.js
    for f in ("en_data.js", "dataTableChrisLLR_en.js"):
        js = _fetch(f)
        exclusive = {}   # hero key -> exclusive item; recommended gear names the hero for it
        sp_talents = _sp_talents(js)
        for row in _extract_array(js, "dataTable")[1:]:
            if not (name_en := _names.hero(_field(row, 0))):
                continue
            entry = _build_entry(name_en, row)
            if _field(row, 4) == "SP":
                entry["sp_talent"] = sp_talents.get(_field(row, 0).lower())
            entry["item_name"] = game_names.get(_game_hero_key(name_en), entry["item_name"])
            builds[name_en.lower()] = entry
            item = entry["item_name"]
            exclusive[name_en.lower()] = item if item and not item.startswith("Unnamed") else f"{name_en}'s exclusive"
        for row in _extract_array(js, "builds")[1:]:
            key = _names.hero(_field(row, 0)).lower()
            if key in builds:
                builds[key]["rec"] = _rec_entry(row, exclusive)
        skills.update(_parse_skills(_extract_array(js, "persSkills"), _skill_types(js)))
        for row in _extract_array(js, "classStats")[1:]:
            _names.add_chibi_letter(_field(row, 0), _field(row, 14))
    logger.info(f"Loaded {len(builds)} build entries, {len(skills)} skill lists")
    return {"BUILDS": builds, "SKILLS": skills}


def _repo_files() -> list[str]:
    tree = _api_get(_GITHUB_TREE)
    if tree.get("truncated"):
        logger.warning("GitHub file list is truncated; some chibi images may be missed")
    return [e["path"] for e in tree.get("tree", [])]


def _attach_chibis(heroes: dict[str, dict], previous: dict[str, str]) -> None:
    """Link only chibi files that exist, from the repo file list; heroes without
    one get their portrait. If GitHub is unavailable, keep the last known links."""
    try:
        found = bannernews.chibi_paths(_repo_files(), _names)
    except Exception as e:
        logger.warning(f"Could not list chibi images: {e}")
        found = None
    for key, hero in heroes.items():
        if found is not None:
            hero["chibi"] = found.get(key) or hero.get("portrait", "")
        else:
            hero["chibi"] = previous.get(key) or bannernews.guessed_chibi_url(key, _names)
    if found is not None:
        logger.info(f"Found chibi images for {len(found)} heroes")


def _save_cache() -> None:
    tmp = _CACHE_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({k: globals()[k] for k in _CACHE_KEYS}, fh, ensure_ascii=False)
        os.replace(tmp, _CACHE_PATH)
    except OSError as e:
        logger.warning(f"Could not write data cache: {e}")


def _read_cache() -> dict:
    try:
        with open(_CACHE_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError) as e:
        logger.warning(f"No usable data cache: {e}")
        return {}


def _load_cache() -> bool:
    if not (cached := _read_cache()):
        return False
    globals().update({k: cached[k] for k in _CACHE_KEYS if k in cached})
    logger.info(f"Restored {len(HEROES)} heroes from the data cache")
    return True


def _known_chibis() -> dict[str, str]:
    """Chibi links from the heroes in memory, else from the saved copy."""
    heroes = HEROES or _read_cache().get("HEROES", {})
    return {k: h["chibi"] for k, h in heroes.items() if h.get("chibi")}


def load_all() -> bool:
    """Load everything. Returns True only if every loader succeeded.

    Tables go live together, only after every loader succeeded, so a command
    never sees half a reload. A full success is saved to disk. After a failure
    the bot keeps the data it has; with none in memory it restores the saved
    copy, or, without one, uses whatever did load.
    """
    global _load_ok, _names
    if _OFFLINE:
        _load_ok = _load_cache()
        return _load_ok
    _names = Names()
    fresh: dict = {}
    ok = True
    # Order matters: later loaders translate with names the earlier ones add
    for name, fn in [
        ("heroes",   load_heroes),
        ("bonds",    load_bonds),
        ("soldiers", load_soldiers),
        ("items",    load_items),
        ("enchants", load_enchants),
        ("builds",   load_builds),
    ]:
        try:
            fresh.update(fn())
        except Exception as e:
            logger.error(f"Failed to load {name}: {e}")
            ok = False
    if ok:
        _attach_chibis(fresh["HEROES"], _known_chibis())
        globals().update(fresh)
        _save_cache()
    elif not all((HEROES, BONDS, SOLDIERS, BUILDS)) and not _load_cache():
        if "HEROES" in fresh:
            _attach_chibis(fresh["HEROES"], {})
        globals().update(fresh)
    _load_ok = ok
    return ok


# ---------------------------------------------------------------------------
# Update detection
# ---------------------------------------------------------------------------

def _latest_data_sha() -> str:
    """Latest commit that touched js/, so image-only uploads don't trigger a reload."""
    return _api_get(f"{_GITHUB_API}?path=js&per_page=1")[0]["sha"]


def check_for_updates() -> tuple[bool, list[str]]:
    """
    Reload when upstream data changed, or when the last load failed. The first
    call after a good load only records the commit. The commit is recorded only
    after a reload succeeds, so a failed reload is retried on the next call.
    Returns (reloaded, new hero names and "<name> SP" / "<name> SSR" for new upgraded versions).
    """
    global _last_commit_sha
    if _OFFLINE:
        return False, []
    sha = _latest_data_sha()
    if _load_ok and (sha == _last_commit_sha or not _last_commit_sha):
        _last_commit_sha = sha
        return False, []
    ids = lambda heroes: {h.get(f) for h in heroes for f in ("name", "portrait")} - {None, ""}
    old = ids(HEROES.values())
    old_up = ids(_upgraded())
    if not load_all():
        return False, []
    _last_commit_sha = sha
    if not old:
        return True, []
    # A renamed hero keeps their portrait, so a hero is new only if both name and portrait are.
    # An upgraded version is part of the hero's existing entry; announce it as "<name> SP"/"SSR".
    news = []
    upgraded = {id(h) for h in _upgraded()}
    for h in sorted(HEROES.values(), key=lambda h: h["name"]):
        if h["name"] not in old and h["portrait"] not in old:
            news.append(h["name"])
        elif id(h) in upgraded and h["name"] not in old_up and h["portrait"] not in old_up:
            news.append(f"{h['name']} {upgrade_label(h)}")
    return True, news


def upgrade_label(hero: dict) -> str:
    """What a hero's upgraded version is called: R heroes get an SSR version, the rest SP.
    The SP flag wins, since a few R and N heroes do get an SP version."""
    return "SP" if hero.get("sp") or hero.get("rarity") != "R" else "SSR"


def _upgraded() -> list[dict]:
    """Heroes with an upgraded version: flagged SP, or with an SP/SSR talent in their build."""
    return [h for k, h in HEROES.items() if h.get("sp") or (BUILDS.get(k) or {}).get("sp_talent")]


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------

def get_faction_icon_url(faction: str) -> str:
    return bannernews.faction_icon(faction)


# ---------------------------------------------------------------------------
# Health report
# ---------------------------------------------------------------------------

_HTML_TAG = re.compile(r"<\s*/?[a-z]", re.I)
_URL_FIELDS = {"portrait", "page", "talent_icon", "item_icon", "chibi", "icon"}


def _unknown_data_files() -> list[str]:
    names = {f["name"] for f in _api_get("https://api.github.com/repos/bannernews/langrisser/contents/js")}
    return sorted(names - _KNOWN_JS)


def _cyrillic_entries() -> list[str]:
    """Entries with Cyrillic in anything a user can see."""
    def has(v) -> bool:
        if isinstance(v, str):
            return bool(bannernews.CYRILLIC.search(v))
        if isinstance(v, dict):
            return any(has(x) for k, x in v.items() if k not in _URL_FIELDS)
        return isinstance(v, list) and any(has(x) for x in v)
    tables = {"hero": HEROES, "bond": BONDS, "soldier": SOLDIERS, "build": BUILDS,
              "item": ITEMS, "enchant": ENCHANTS, "skills": SKILLS}
    return [f"{label} {key}" for label, t in tables.items() for key, v in t.items() if has(v)]


def health_report() -> list[str]:
    """Problems a user would see, one line each. Empty means healthy."""
    problems = []
    if gaps := _names.reported_gaps():
        problems.append(f"{len(gaps)} names without an English translation (hidden): {', '.join(gaps[:10])}")
    if leaks := _cyrillic_entries():
        problems.append(f"{len(leaks)} entries show Cyrillic text: {', '.join(leaks[:10])}")
    if no_sp := sorted(h["name"] for k, h in HEROES.items()
                       if h.get("sp") and k in BUILDS and not BUILDS[k].get("sp_talent")):
        problems.append(f"{len(no_sp)} SP heroes without an SP talent: {', '.join(no_sp[:10])}")
    if missing := [h["name"] for k, h in HEROES.items() if k not in BUILDS]:
        problems.append(f"{len(missing)} heroes without a build: {', '.join(missing[:10])}")
    texts = [b["talent_desc"] + b["item_desc"] for b in BUILDS.values()]
    texts += [s["desc"] for lst in SKILLS.values() for s in lst]
    if html := sum(1 for t in texts if _HTML_TAG.search(t)):
        problems.append(f"{html} descriptions still contain HTML")
    try:
        if not _OFFLINE and (new := _unknown_data_files()):
            problems.append(f"New upstream data files: {', '.join(new)}")
    except Exception as e:
        logger.warning(f"Could not list upstream files: {e}")
    return problems


# ---------------------------------------------------------------------------
# Matching helpers
# ---------------------------------------------------------------------------

def normalize(text: str) -> str:
    text = text.lower().strip()
    text = re.sub(r"[\s\-]+", "_", text)
    return re.sub(r"_+", "_", text)


def best_match(query: str, candidates: list[str]) -> str | None:
    if not candidates:
        return None
    q = normalize(query)
    norm = {normalize(c): c for c in candidates}
    if q in norm:
        return norm[q]
    subs = [orig for nk, orig in norm.items() if q in nk]
    if subs:
        return min(subs, key=len)
    close = difflib.get_close_matches(q, list(norm.keys()), n=1, cutoff=0.55)
    return norm[close[0]] if close else None


def find_hero(query: str) -> str | None:
    if not HEROES:
        return None
    q = query.strip().lower()
    return q if q in HEROES else best_match(query, list(HEROES.keys()))
