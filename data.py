import os
import re
import html
import json
import datetime
import difflib
import logging
import urllib.parse
import urllib.request

logger = logging.getLogger(__name__)

_BASE_URL          = "https://raw.githubusercontent.com/bannernews/langrisser/master/js/"
_GITHUB_API        = "https://api.github.com/repos/bannernews/langrisser/commits"
_GITHUB_TREE       = "https://api.github.com/repos/bannernews/langrisser/git/trees/HEAD?recursive=1"
_CHIBI_DIR         = "images/heroes/heroes_list/"
_IMG               = "https://bannernews.github.io/langrisser/images/"
_PORTRAIT_BASE     = _IMG + "head/"
_HERO_PAGE_BASE    = "https://bannernews.github.io/langrisser/hero_en.html?name="
_CLASS_ICON_BASE   = _IMG + "classes/"
_SOLDIER_ICON_BASE = _IMG + "soldIcons/all/"
_FACTION_ICON_BASE = _IMG + "hero_filter/factions/"
_CHIBI_BASE        = _IMG + "heroes/heroes_list/"
_ITEM_ICON_BASE    = _IMG + "itemIcons/all/"
_TALENT_ICON_BASE  = _IMG + "heroes/talent/"
_ENCHANT_ICON_BASE = _IMG + "chants/"
_SITE              = "https://bannernews.github.io/langrisser/"
_CACHE_PATH        = os.getenv("CACHE_PATH", "cache.json")
# OFFLINE=1: serve only the saved copy at CACHE_PATH and never contact BannerNews or GitHub
_OFFLINE           = os.getenv("OFFLINE", "").strip().lower() in ("1", "true", "yes")
_UA                = {"User-Agent": "KillerWhalesBot"}

FACTION_MAP = {
    "ЛС":   "Legion of Glory",
    "ИМП":  "Empire's Honor",
    "АП":   "Princess Alliance",
    "ИС":   "Origins of Light",
    "МС":   "Strategic Masters",
    "ТР":   "Dark Reincarnation",
    "ГГ":   "Protagonists",
    "ГЙ":   "Yeless Legends",
    "МУ":   "Meteor Strike",
    "ТАИР": "Mythical Realm",
    "РЕ":   "Langrisser Re:Incarnation Tensei",
    "ГВ":   "Heroes of Time",
}

_GENDER     = {"М", "Ж"}
_SKIP_CODES = {"ФБ"}

_MOVE_TYPE_EN = {
    "ходьба":  "Walking",
    "полет":   "Flying",
    "пловец":  "Swimming",
    "всадник": "Riding",
    "парение": "Hovering",
}

STORY_MAP = {
    "Л13":  "Ch. 1-3",
    "Л45":  "Ch. 4-5",
    "М1":   "Mobile Ch. 1",
    "М2":   "Mobile Ch. 2",
    "М3":   "Mobile Ch. 3",
    "РЕИ":  "Reincarnation",
    "Т":    "Tactical",
    "Мил":  "Militia",
}

_WEAPON_EN = {
    "топор": "Axe", "копье": "Spear", "меч": "Sword", "лук": "Bow",
    "жезл": "Staff", "книга": "Tome", "кинжал": "Dagger", "молот": "Hammer",
    "коса": "Scythe", "посох": "Staff", "катана": "Katana", "нож": "Knife",
}

_ARMOR_EN = {
    "тяжелая": "Heavy", "легкая": "Light", "волшебная": "Magic",
    "водная": "Aqua", "обычная": "Normal", "тканевая": "Cloth",
}

# Heroes absent from heroesDat_en.js — supplement until bannernews adds them upstream
_RU_SUPPLEMENT = {
    "гибискус": "Broken-Winged Bird",
    "рандель":  "Randele",
    "лейд":     "Laird",  # soldier files misspell Лэйд
}

# Heroes whose talent icon is missing upstream; the embed falls back to the chibi image
_NO_TALENT_ICON = {"девушка в доспехах"}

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

_RU_TO_EN:      dict[str, str] = {}
_SOLDIER_RU_EN: dict[str, str] = {}
_ITEM_RU_EN:    dict[str, str] = {}
_ENCHANT_RU_EN: dict[str, str] = {}
_CHIBI_LETTER:  dict[str, str] = {}
_CHIBI_PATH:    dict[str, str] = {}   # hero ru name -> existing "<folder>/Chibi/<file>"
_last_commit_sha: str = ""
_load_ok: bool = False

# Everything the disk cache saves and restores
_CACHE_KEYS = (
    "HEROES", "BONDS", "SOLDIERS", "BUILDS", "ITEMS", "ENCHANTS", "SKILLS", "HERO_NAMES",
    "_RU_TO_EN", "_SOLDIER_RU_EN", "_ITEM_RU_EN", "_ENCHANT_RU_EN", "_CHIBI_LETTER", "_CHIBI_PATH",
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


def _parse_factions(raw: str) -> tuple[list[str], list[str], str | None]:
    codes = [c.strip() for c in raw.split(",") if c.strip()]
    faction_codes = [c for c in codes if c not in _GENDER and c not in _SKIP_CODES]
    factions = [FACTION_MAP.get(c, c) for c in faction_codes]
    gender = "Female" if "Ж" in codes else "Male" if "М" in codes else None
    return factions, faction_codes, gender


def _field(row: list, i: int) -> str:
    return row[i].strip() if i < len(row) and row[i] else ""


# Cyrillic letters that look like Latin ones; upstream English names sometimes contain them
_LOOKALIKES = str.maketrans("АВЕКМНОРСТХаеорсухі", "ABEKMHOPCTXaeopcyxi")


def _latinize(s: str) -> str:
    return s.translate(_LOOKALIKES)


def _fix_sp(s: str) -> str:
    """Upstream sometimes truncates the "SP" suffix to "S" (e.g. "Катапульта S")."""
    return re.sub(r" S(?=,|$)", " SP", s)


_MIXED_WORD = re.compile(r"\S*[A-Za-z0-9]\S*")


def _clean_html(s: str) -> str:
    """Turn the site's <br>/<b> markup into Discord text and drop any other tags."""
    s = re.sub(r"<\s*br\s*/?>", "\n", s, flags=re.I)
    s = re.sub(r"<\s*/?\s*b\s*>", "**", s, flags=re.I)
    s = html.unescape(re.sub(r"<[^>]*>", "", s))
    # Upstream English text sometimes has a Cyrillic lookalike inside a Latin word ("МDEF", "1.6х")
    return _MIXED_WORD.sub(lambda m: _latinize(m.group()), s)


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


def _split_ru(s: str, tr: dict[str, str]) -> list[str]:
    return [tr.get(p.strip().lower(), p.strip()) for p in s.split(",") if p.strip()] if s else []


# ---------------------------------------------------------------------------
# Loaders
# ---------------------------------------------------------------------------

def load_heroes() -> None:
    global HEROES, HERO_NAMES, _RU_TO_EN
    rows = _extract_array(_fetch("heroesDat_en.js"), "heroesDat")
    heroes, ru_map = {}, {}
    for row in rows[1:]:
        if not (name_en := _latinize(row[1].strip())):
            continue
        name_en = _game_fix("heroes", name_en)
        name_ru = row[0].strip()
        factions, faction_codes, gender = _parse_factions(row[2])
        heroes[name_en.lower()] = {
            "name":          name_en,
            "name_ru":       name_ru,
            "factions":      factions,
            "faction_codes": faction_codes,
            "gender":        gender,
            "rarity":        row[3],
            "forge":         row[4] == "forge",
            "sp":            row[5] == "SP",
            "story":         STORY_MAP.get(row[6], row[6]),
        }
        ru_map[name_ru.lower()] = name_en
    HEROES, HERO_NAMES, _RU_TO_EN = heroes, sorted(h["name"] for h in heroes.values()), {**_RU_SUPPLEMENT, **ru_map}
    logger.info(f"Loaded {len(HEROES)} heroes")


def load_bonds() -> None:
    global BONDS
    tr  = lambda s: _RU_TO_EN.get(s.strip().lower(), s.strip())
    # Bond partner fields can contain comma-separated lists; translate each name individually
    trp = lambda s: (", ".join(tr(p) for p in s.split(",") if p.strip())) if s else None
    rows = _extract_array(_fetch("bondDat_en.js"), "bondDat")
    bonds: dict[str, dict] = {}
    for row in rows[1:]:
        name_en = tr(row[0])
        bonds[name_en.lower()] = {
            "name":           name_en,
            "def_bond":       trp(row[1]),
            "atk_bond":       trp(row[2]),
            "needed_for_def": _split_ru(row[3], _RU_TO_EN),
            "needed_for_atk": _split_ru(row[4], _RU_TO_EN),
        }
    BONDS = bonds
    logger.info(f"Loaded {len(BONDS)} bond entries")


def load_soldiers() -> None:
    global SOLDIERS, _SOLDIER_RU_EN
    # SP soldiers live in their own file with the same columns
    rows = [row for f in ("soldDat_en.js", "soldDat_sp_en.js")
            for row in _extract_array(_fetch(f), "soldDat")[1:]]
    soldiers, ru_en = {}, {}
    for row in rows:
        if not (name_en := _game_fix("soldiers", row[1].strip())):
            continue
        name_ru = row[0].strip()
        ru_en[name_ru.lower()] = name_en
        soldiers[name_en.lower()] = {
            "name":        name_en,
            "name_ru":     name_ru,
            "hp":          row[2],
            "atk":         row[3],
            "def":         row[4],
            "mdef":        row[5],
            "mobility":    row[6],
            "range":       row[7],
            "desc":        row[9],
            "troop_class": row[10],
            "heroes":      _split_ru(row[11], _RU_TO_EN),
            "move_type":   _MOVE_TYPE_EN.get(v := _field(row, 12), v),
        }
    SOLDIERS, _SOLDIER_RU_EN = soldiers, ru_en
    logger.info(f"Loaded {len(SOLDIERS)} soldiers")


def load_items() -> None:
    global ITEMS, _ITEM_RU_EN
    items, ru_en = {}, {}
    for row in _extract_array(_fetch("itemDat_en.js"), "itemDat")[1:]:
        if not (name_en := _game_fix("items", _field(row, 1))):
            continue
        ru_en[_field(row, 0).lower()] = name_en
        items[name_en.lower()] = {
            "name":    name_en,
            "name_ru": _field(row, 0),
            "slot":    _ITEM_SLOT_EN.get(_field(row, 2), _field(row, 2)),
            "stats":   ", ".join(
                f"{lbl} +{v}"
                for lbl, idx in [("HP", 3), ("ATK", 4), ("INT", 5), ("DEF", 6), ("MDEF", 7), ("SKILL", 8)]
                if (v := _field(row, idx))
            ),
            "desc":    _clean_html(_field(row, 10)),
        }
    ITEMS, _ITEM_RU_EN = items, ru_en
    logger.info(f"Loaded {len(ITEMS)} items")


# Short names the build table uses for enchantments
_ENCHANT_ALIASES = {"метеор": "метеорит"}

# Names the site uses in builds but never defines, so there is nothing to translate them from
_KNOWN_UPSTREAM_GAPS = {"Сплоченность"}


def _ru_key(name: str) -> str:
    return name.strip().lower().replace("ё", "е")


_ENCHANT_RE = re.compile(
    r'images/chants/([^"]+)"[^>]*></td>\s*<td[^>]*><b>([^<]+)</b></td></tr>'
    r'\s*<tr><td[^>]*>(.*?)</td></tr>\s*<tr><td[^>]*>(.*?)</td></tr>',
    re.S,
)


def load_enchants() -> None:
    """Enchantments only exist as HTML pages; pair Russian and English entries by icon file."""
    global ENCHANTS, _ENCHANT_RU_EN
    ru_by_icon = {icon: name.strip() for icon, name, *_ in _ENCHANT_RE.findall(_fetch_url(_SITE + "chants.html"))}
    enchants, ru_en = {}, {}
    for icon, name, two, four in _ENCHANT_RE.findall(_fetch_url(_SITE + "chants_en.html")):
        name = name.strip()
        enchants[name.lower()] = {
            "name": name,
            "two":  _clean_html(two).strip(),
            "four": _clean_html(four).strip(),
            "icon": _ENCHANT_ICON_BASE + urllib.parse.quote(icon),
        }
        if icon in ru_by_icon:
            ru_en[_ru_key(ru_by_icon[icon])] = name
    if not enchants:
        raise ValueError("No enchantments found in chants_en.html")
    ENCHANTS, _ENCHANT_RU_EN = enchants, ru_en
    logger.info(f"Loaded {len(ENCHANTS)} enchantments")


def _build_entry(row: list) -> dict:
    return {
        "name":           _RU_TO_EN.get(_field(row, 0).lower(), _field(row, 0)),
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
        "soldiers":       _split_ru(_fix_sp(_field(row, 22)), _SOLDIER_RU_EN),
        "soldiers_sp":    _split_ru(_fix_sp(_field(row, 23)), _SOLDIER_RU_EN),
        "weapons":        _split_ru(_field(row, 24), _WEAPON_EN),
        "armor":          _ARMOR_EN.get(ar, ar) if (ar := _field(row, 25)) else "",
        "rec":            None,
    }


def _enchant_en(name: str) -> str:
    key = _ENCHANT_ALIASES.get(_ru_key(name), _ru_key(name))
    if en := _ENCHANT_RU_EN.get(key) or _SOLDIER_RU_EN.get(name.lower()):
        return en
    # "2+2 синих" / "2+2 красных": two pairs of blue or red enchantments
    return name.replace("синих", "blue").replace("красных", "red")


def _rec_entry(row: list, exclusive: dict[str, str]) -> dict | None:
    """The site's "Rating and recommendations" panel: columns as in the `builds` header."""
    if not any(_field(row, i) for i in range(1, 9)):
        return None

    def gear(i: int) -> list[str]:
        names = [p.strip() for p in _field(row, i).split(",") if p.strip()]
        return [_ITEM_RU_EN.get(n.lower()) or exclusive.get(n.lower()) or n for n in names]

    return {
        "enchants":  [_enchant_en(p.strip()) for p in _field(row, 1).split(",") if p.strip()],
        "pve":       _field(row, 2),
        "pvp":       _field(row, 3),
        "weapon":    gear(4),
        "armor":     gear(5),
        "helmet":    gear(6),
        "accessory": gear(7),
        "soldiers":  _split_ru(_fix_sp(_field(row, 8)), _SOLDIER_RU_EN),
    }


def _skill_types(js: str) -> list[str]:
    m = re.search(r"var\s+skill_type\s*=\s*\[([^\]]*)\]", js)
    return re.findall(r"'([^']*)'", m.group(1)) if m else []


def _parse_skills(rows: list, types: list[str]) -> dict[str, list[dict]]:
    """persSkills: a row holding only a Russian hero name starts that hero's skill list."""
    skills: dict[str, list[dict]] = {}
    current: list[dict] | None = None
    for row in rows[1:]:
        if not any(_field(row, i) for i in range(1, 8)):
            hero = _RU_TO_EN.get(_field(row, 0).lower())
            current = skills.setdefault(hero.lower(), []) if hero else None
            continue
        if current is None or not _field(row, 0):
            continue
        t = _field(row, 3)
        current.append({
            "name":  _game_fix("skills", _field(row, 0)),
            "cost":  _field(row, 2),
            "type":  types[int(t)] if t.isdigit() and int(t) < len(types) else t,
            "range": _field(row, 4),
            "span":  _field(row, 5),
            "cd":    _field(row, 6),
            "desc":  _clean_html(_field(row, 7)),
        })
    return {k: v for k, v in skills.items() if v}


def load_builds() -> None:
    """en_data.js holds builds, recommended builds, skills and class stats; read it once."""
    global BUILDS, SKILLS, _CHIBI_LETTER
    builds: dict[str, dict] = {}
    skills: dict[str, list[dict]] = {}
    chibi: dict[str, str] = {}
    game_names = _load_game_item_names()
    # Brightsummoner (ChrisLLR) has its own page and data file, same layout as en_data.js
    for f in ("en_data.js", "dataTableChrisLLR_en.js"):
        js = _fetch(f)
        rows = [r for r in _extract_array(js, "dataTable")[1:] if _field(r, 0)]
        exclusive = {}
        for row in rows:
            entry = _build_entry(row)
            entry["item_name"] = game_names.get(_game_hero_key(entry["name"]), entry["item_name"])
            builds[entry["name"].lower()] = entry
            item = entry["item_name"]
            exclusive[_field(row, 0).lower()] = (
                item if item and not item.startswith("Unnamed") else f"{entry['name']}'s exclusive"
            )
        for row in _extract_array(js, "builds")[1:]:
            key = _RU_TO_EN.get(_field(row, 0).lower(), "").lower()
            if key in builds:
                builds[key]["rec"] = _rec_entry(row, exclusive)
        skills.update(_parse_skills(_extract_array(js, "persSkills"), _skill_types(js)))
        for row in _extract_array(js, "classStats")[1:]:
            chibi.setdefault(_field(row, 0).lower(), _field(row, 14))
    BUILDS, SKILLS, _CHIBI_LETTER = builds, skills, chibi
    logger.info(f"Loaded {len(BUILDS)} build entries, {len(SKILLS)} skill lists")


def _chibi_paths(paths: list[str], letters: dict[str, str], names_ru: list[str]) -> dict[str, str]:
    """Pick an existing chibi file per hero from the repo's file list.

    The folder is usually the hero's Russian name; some heroes only have folders
    named after a class variant ("Метью Ас"). The file is 0<letter>.png, where the
    letter comes from classStats and may be blank.
    """
    files: dict[str, set[str]] = {}
    for p in paths:
        parts = p[len(_CHIBI_DIR):].split("/") if p.startswith(_CHIBI_DIR) else []
        if len(parts) == 3 and parts[1] == "Chibi":
            files.setdefault(parts[0], set()).add(parts[2])
    by_lower = {f.lower(): f for f in files}
    result = {}
    for ru in names_ru:
        key = ru.lower()
        folder = by_lower.get(key) or next(
            (by_lower[f] for f in sorted(by_lower) if f.startswith(key + " ")), None)
        if not folder:
            continue
        have = files[folder]
        pick = next((f for f in (f"0{letters.get(key, 'A')}.png", "0.png", "0A.png") if f in have),
                    sorted(have)[0])
        result[key] = f"{folder}/Chibi/{pick}"
    return result


def load_chibis() -> None:
    global _CHIBI_PATH
    tree = _api_get(_GITHUB_TREE)
    if tree.get("truncated"):
        logger.warning("GitHub file list is truncated; some chibi images may be missed")
    paths = [e["path"] for e in tree.get("tree", [])]
    _CHIBI_PATH = _chibi_paths(paths, _CHIBI_LETTER, [h["name_ru"] for h in HEROES.values()])
    logger.info(f"Found chibi images for {len(_CHIBI_PATH)} heroes")


def _save_cache() -> None:
    tmp = _CACHE_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({k: globals()[k] for k in _CACHE_KEYS}, fh, ensure_ascii=False)
        os.replace(tmp, _CACHE_PATH)
    except OSError as e:
        logger.warning(f"Could not write data cache: {e}")


def _load_cache() -> bool:
    try:
        with open(_CACHE_PATH, encoding="utf-8") as fh:
            cached = json.load(fh)
    except (OSError, ValueError) as e:
        logger.warning(f"No usable data cache: {e}")
        return False
    globals().update({k: cached[k] for k in _CACHE_KEYS if k in cached})
    logger.info(f"Restored {len(HEROES)} heroes from the data cache")
    return True


def _restore_chibi_paths() -> None:
    """Keep the last known chibi list rather than guessing file names."""
    global _CHIBI_PATH
    try:
        with open(_CACHE_PATH, encoding="utf-8") as fh:
            _CHIBI_PATH = json.load(fh).get("_CHIBI_PATH", {})
    except (OSError, ValueError):
        pass


def load_all() -> bool:
    """Load everything. Returns True only if every loader succeeded.

    A full success is saved to disk; after a failure, any data still missing is
    restored from that cache so the bot keeps answering while the site is down.
    """
    global _load_ok
    if _OFFLINE:
        _load_ok = _load_cache()
        return _load_ok
    ok = True
    # Order matters: later loaders translate with maps the earlier ones build
    for name, fn in [
        ("heroes",   load_heroes),
        ("bonds",    load_bonds),
        ("soldiers", load_soldiers),
        ("items",    load_items),
        ("enchants", load_enchants),
        ("builds",   load_builds),
    ]:
        try:
            fn()
        except Exception as e:
            logger.error(f"Failed to load {name}: {e}")
            ok = False
    # Chibi images are only a fallback; a GitHub API hiccup should not fail the load
    try:
        load_chibis()
    except Exception as e:
        logger.warning(f"Could not list chibi images: {e}")
        if not _CHIBI_PATH:
            _restore_chibi_paths()
    if ok:
        _save_cache()
    elif not all((HEROES, BONDS, SOLDIERS, BUILDS)):
        _load_cache()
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
    Returns (reloaded, new hero names).
    """
    global _last_commit_sha
    if _OFFLINE:
        return False, []
    sha = _latest_data_sha()
    if _load_ok and (sha == _last_commit_sha or not _last_commit_sha):
        _last_commit_sha = sha
        return False, []
    old_names = set(HERO_NAMES)
    if not load_all():
        return False, []
    _last_commit_sha = sha
    return True, [n for n in HERO_NAMES if old_names and n not in old_names]


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------

def get_portrait_url(hero: dict) -> str:
    name_ru = hero.get("name_ru", "")
    return (_PORTRAIT_BASE + urllib.parse.quote(name_ru + ".png")) if name_ru else ""


def get_hero_page_url(hero: dict) -> str:
    name_ru = hero.get("name_ru", "")
    return (_HERO_PAGE_BASE + urllib.parse.quote(name_ru)) if name_ru else ""


def get_class_icon_url(troop_class: str) -> str:
    return (_CLASS_ICON_BASE + troop_class.lower() + ".png") if troop_class else ""


def get_soldier_icon_url(soldier: dict) -> str:
    name_ru = soldier.get("name_ru", "")
    return (_SOLDIER_ICON_BASE + urllib.parse.quote(name_ru + ".png")) if name_ru else ""


def get_faction_icon_url(code: str) -> str:
    return (_FACTION_ICON_BASE + urllib.parse.quote(code + ".png")) if code else ""


def get_faction_code(faction_name: str) -> str:
    return next((code for code, name in FACTION_MAP.items() if name == faction_name), "")


def get_chibi_url(hero: dict) -> str:
    name_ru = hero.get("name_ru", "")
    if _CHIBI_PATH:
        # The repo file list is known: only link a chibi that exists, else the portrait
        path = _CHIBI_PATH.get(name_ru.lower())
        return _CHIBI_BASE + urllib.parse.quote(path) if path else get_portrait_url(hero)
    # No file list (GitHub API unavailable): the letter comes from classStats, blank means "0.png"
    letter = _CHIBI_LETTER.get(name_ru.lower(), "A")
    return (_CHIBI_BASE + urllib.parse.quote(name_ru) + f"/Chibi/0{letter}.png") if name_ru else ""


def get_common_item_icon_url(item: dict) -> str:
    name_ru = item.get("name_ru", "")
    return (_ITEM_ICON_BASE + urllib.parse.quote(name_ru + ".png")) if name_ru else ""


def get_item_icon_url(hero: dict) -> str:
    name_ru = hero.get("name_ru", "")
    return (_ITEM_ICON_BASE + urllib.parse.quote(name_ru + ".png")) if name_ru else ""


def get_talent_icon_url(hero: dict) -> str:
    name_ru = hero.get("name_ru", "")
    if name_ru.lower() in _NO_TALENT_ICON:
        return ""
    return (_TALENT_ICON_BASE + urllib.parse.quote(name_ru + ".png")) if name_ru else ""


# ---------------------------------------------------------------------------
# Health report
# ---------------------------------------------------------------------------

_CYRILLIC = re.compile("[а-яА-ЯёЁ]")
_HTML_TAG = re.compile(r"<\s*/?[a-z]", re.I)


def _unknown_data_files() -> list[str]:
    names = {f["name"] for f in _api_get("https://api.github.com/repos/bannernews/langrisser/contents/js")}
    return sorted(names - _KNOWN_JS)


def health_report() -> list[str]:
    """Problems a user would see, one line each. Empty means healthy."""
    problems = []
    shown = [b.get("soldiers", []) + b.get("soldiers_sp", []) for b in BUILDS.values()]
    shown += [r[k] for b in BUILDS.values() if (r := b.get("rec"))
              for k in ("enchants", "weapon", "armor", "helmet", "accessory", "soldiers")]
    russian = sorted({n for names in shown for n in names
                      if _CYRILLIC.search(n) and n not in _KNOWN_UPSTREAM_GAPS})
    if russian:
        problems.append(f"{len(russian)} untranslated names: {', '.join(russian[:10])}")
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
