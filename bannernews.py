"""Everything that knows BannerNews keys its data by Russian names.

The site's English files carry English text, but every cross-reference (bond
partners, build soldiers, recommended gear, skill owners, class stats) and every
image file name is the Russian name. This module turns those keys into English
names and finished image URLs while data.py loads; nothing Russian is kept
after a load, saved to the cache or shown to users.
"""
import re
import urllib.parse

_IMG = "https://bannernews.github.io/langrisser/images/"
_HERO_PAGE = "https://bannernews.github.io/langrisser/hero_en.html?name="
CHIBI_DIR = "images/heroes/heroes_list/"

# Faction codes in heroesDat; the English names match the game
FACTIONS = {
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
_FACTION_CODE = {en: code for code, en in FACTIONS.items()}
_GENDER = {"М": "Male", "Ж": "Female"}
_SKIP_CODES = {"ФБ"}

STORY = {
    "Л13": "Ch. 1-3", "Л45": "Ch. 4-5", "М1": "Mobile Ch. 1", "М2": "Mobile Ch. 2",
    "М3": "Mobile Ch. 3", "РЕИ": "Reincarnation", "Т": "Tactical", "Мил": "Militia",
}
MOVE_TYPE = {
    "ходьба": "Walking", "полет": "Flying", "пловец": "Swimming",
    "всадник": "Riding", "парение": "Hovering",
}
WEAPON = {
    "топор": "Axe", "копье": "Spear", "меч": "Sword", "лук": "Bow",
    "жезл": "Staff", "книга": "Tome", "кинжал": "Dagger", "молот": "Hammer",
    "коса": "Scythe", "посох": "Staff", "катана": "Katana", "нож": "Knife",
}
ARMOR = {
    "тяжелая": "Heavy", "легкая": "Light", "волшебная": "Magic",
    "водная": "Aqua", "обычная": "Normal", "тканевая": "Cloth",
}

# Heroes absent from heroesDat_en.js: supplement until BannerNews adds them
_HERO_SUPPLEMENT = {
    "гибискус": "Broken-Winged Bird",
    "рандель":  "Randele",
    "лейд":     "Laird",  # soldier files misspell Лэйд
    "дихардт":  "Dieharte",  # skill lists misspell these two
    "экселла":  "Excella",
}
# Short names the build table uses for enchantments
_ENCHANT_ALIASES = {"метеор": "метеорит"}
# "2+2 синих" / "2+2 красных": two pairs of blue or red enchantments
_ENCHANT_WORDS = {"синих": "blue", "красных": "red"}
# Names the site uses in builds but never defines; hidden without a health alert
KNOWN_GAPS = {"сплоченность"}
# Heroes whose talent icon is missing upstream; the embed falls back to the chibi
_NO_TALENT_ICON = {"девушка в доспехах"}
# Russian words left inside the English text
_TEXT_FIXES = {"вamage": "damage", "одно ring": "1 ring", "нет": "-"}

CYRILLIC = re.compile("[а-яА-ЯёЁ]")
# Cyrillic letters that look like Latin ones; English names sometimes contain them
_LOOKALIKES = str.maketrans("АВЕКМНОРСТХаеорсухі", "ABEKMHOPCTXaeopcyxi")
_MIXED_WORD = re.compile(r"\S*[A-Za-z0-9]\S*")


def latinize(s: str) -> str:
    return s.translate(_LOOKALIKES)


def english_text(s: str) -> str:
    """Fix Cyrillic typos in English text, including lookalikes inside Latin words ("МDEF")."""
    for ru, en in _TEXT_FIXES.items():
        s = s.replace(ru, en)
    return _MIXED_WORD.sub(lambda m: latinize(m.group()), s)


def _key(name: str) -> str:
    return name.strip().lower().replace("ё", "е")


def _keyed(table: dict[str, str]) -> dict[str, str]:
    return {_key(k): v for k, v in table.items()}


_STORY_K, _MOVE_K, _WEAPON_K, _ARMOR_K, _FACTIONS_K = map(_keyed, (STORY, MOVE_TYPE, WEAPON, ARMOR, FACTIONS))


def _fix_sp(s: str) -> str:
    """Upstream sometimes truncates the "SP" suffix to "S"."""
    return re.sub(r" S(?=,|$)", " SP", s)


def _parts(s: str) -> list[str]:
    return [p.strip() for p in s.split(",") if p.strip()] if s else []


def _quote(*parts: str) -> str:
    return urllib.parse.quote("".join(parts))


class Names:
    """Russian key -> English name tables for one load.

    Loaders add entries as they read each file; later files are translated with
    them, so heroes and soldiers must load before bonds and builds. A Russian
    name with no English entry is left out and remembered in `untranslated`.
    """

    def __init__(self) -> None:
        self.heroes: dict[str, str] = dict(_HERO_SUPPLEMENT)
        self.hero_ru: dict[str, str] = {}   # English key -> Russian name, for images
        self.soldiers: dict[str, str] = {}
        self.items: dict[str, str] = {}
        self.enchants: dict[str, str] = {}
        self.chibi_letter: dict[str, str] = {}
        self.untranslated: set[str] = set()

    def _look_up(self, table: dict[str, str], name: str) -> str:
        name = name.strip()
        if not CYRILLIC.search(name):
            return name
        if en := table.get(_key(name)):
            return en
        self.untranslated.add(name)
        return ""

    # --- filled by the loaders ---------------------------------------------

    def add_hero(self, ru: str, en: str) -> None:
        self.heroes[_key(ru)] = en
        self.hero_ru[en.lower()] = ru.strip()

    def add_soldier(self, ru: str, en: str) -> None:
        self.soldiers[_key(ru)] = en

    def add_item(self, ru: str, en: str) -> None:
        self.items[_key(ru)] = en

    def add_enchant(self, ru: str, en: str) -> None:
        self.enchants[_key(ru)] = en

    def add_chibi_letter(self, hero_ru: str, letter: str) -> None:
        self.chibi_letter.setdefault(_key(hero_ru), letter)

    # --- translation -------------------------------------------------------

    def hero(self, ru: str) -> str:
        return self._look_up(self.heroes, ru)

    def story(self, code: str) -> str:
        return self._look_up(_STORY_K, code)

    def move_type(self, code: str) -> str:
        return self._look_up(_MOVE_K, code)

    def armor(self, code: str) -> str:
        return self._look_up(_ARMOR_K, code)

    def heroes_in(self, s: str) -> list[str]:
        return [en for p in _parts(s) if (en := self._look_up(self.heroes, p))]

    def soldiers_in(self, s: str) -> list[str]:
        return [en for p in _parts(_fix_sp(s)) if (en := self._look_up(self.soldiers, p))]

    def weapons_in(self, s: str) -> list[str]:
        return [en for p in _parts(s) if (en := self._look_up(_WEAPON_K, p))]

    def gear_in(self, s: str, exclusive: dict[str, str]) -> list[str]:
        """Recommended gear; a hero's name stands for their exclusive item."""
        out = []
        for p in _parts(s):
            hero = self.heroes.get(_key(p), "").lower()
            if en := self.items.get(_key(p)) or exclusive.get(hero) or self._look_up({}, p):
                out.append(en)
        return out

    def enchants_in(self, s: str) -> list[str]:
        out = []
        for p in _parts(s):
            key = _ENCHANT_ALIASES.get(_key(p), _key(p))
            en = self.enchants.get(key) or self.soldiers.get(key)
            if not en:
                for ru, word in _ENCHANT_WORDS.items():
                    p = p.replace(ru, word)
                en = self._look_up({}, p)
            if en:
                out.append(en)
        return out

    def factions(self, raw: str) -> tuple[list[str], str | None]:
        """heroesDat's faction column: faction codes plus a gender code."""
        codes = _parts(raw)
        gender = next((_GENDER[c] for c in codes if c in _GENDER), None)
        rest = [c for c in codes if c not in _GENDER and c not in _SKIP_CODES]
        return [f for c in rest if (f := self._look_up(_FACTIONS_K, c))], gender

    def reported_gaps(self) -> list[str]:
        return sorted(n for n in self.untranslated if _key(n) not in KNOWN_GAPS)


# ---------------------------------------------------------------------------
# Image URLs (the site names image files after the Russian name)
# ---------------------------------------------------------------------------

def hero_images(ru: str) -> dict[str, str]:
    if not ru:
        return {"portrait": "", "page": "", "talent_icon": "", "item_icon": ""}
    return {
        "portrait":    _IMG + "head/" + _quote(ru, ".png"),
        "page":        _HERO_PAGE + _quote(ru),
        "talent_icon": "" if _key(ru) in _NO_TALENT_ICON else _IMG + "heroes/talent/" + _quote(ru, ".png"),
        "item_icon":   _IMG + "itemIcons/all/" + _quote(ru, ".png"),
    }


def sp_talent_icon(ru: str) -> str:
    return _IMG + "heroes/talent/" + _quote(ru.strip(), "SP.png") if ru.strip() else ""


def soldier_icon(ru: str) -> str:
    return _IMG + "soldIcons/all/" + _quote(ru.strip(), ".png") if ru.strip() else ""


def item_icon(ru: str) -> str:
    return _IMG + "itemIcons/all/" + _quote(ru.strip(), ".png") if ru.strip() else ""


def faction_icon(faction: str) -> str:
    code = _FACTION_CODE.get(faction, "")
    return _IMG + "hero_filter/factions/" + _quote(code, ".png") if code else ""


def chibi_paths(paths: list[str], names: Names) -> dict[str, str]:
    """Pick an existing chibi file per hero from the repo's file list.

    The folder is usually the hero's Russian name; some heroes only have folders
    named after a class variant. The file is 0<letter>.png, where the letter
    comes from classStats and may be blank. Returns {English key: path}.
    """
    files: dict[str, set[str]] = {}
    for p in paths:
        parts = p[len(CHIBI_DIR):].split("/") if p.startswith(CHIBI_DIR) else []
        if len(parts) == 3 and parts[1] == "Chibi":
            files.setdefault(parts[0], set()).add(parts[2])
    by_lower = {f.lower(): f for f in files}
    result = {}
    for en_key, ru in names.hero_ru.items():
        key = ru.lower()
        folder = by_lower.get(key) or next(
            (by_lower[f] for f in sorted(by_lower) if f.startswith(key + " ")), None)
        if not folder:
            continue
        have = files[folder]
        letter = names.chibi_letter.get(_key(ru), "A")
        pick = next((f for f in (f"0{letter}.png", "0.png", "0A.png") if f in have), sorted(have)[0])
        result[en_key] = chibi_url(f"{folder}/Chibi/{pick}")
    return result


def chibi_url(path: str) -> str:
    return _IMG + "heroes/heroes_list/" + urllib.parse.quote(path)


def guessed_chibi_url(en_key: str, names: Names) -> str:
    """Without a file list: the letter comes from classStats, blank means "0.png"."""
    ru = names.hero_ru.get(en_key, "")
    if not ru:
        return ""
    return chibi_url(f"{ru}/Chibi/0{names.chibi_letter.get(_key(ru), 'A')}.png")
