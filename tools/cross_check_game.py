"""Write game_name_fixes.json: BannerNews names that differ from the game's own English names.

Loads the live BannerNews data the way the bot does (with no fixes applied), reads the
game's English tables, and maps each BannerNews hero, soldier, item and skill name to the
game's spelling when the match is certain:
  - the names are equal apart from case, punctuation or accents ("Mjolnir" / "Mjölnir");
  - heroes: the hero's exclusive item is the same item in game ("Serene" / "Serena");
  - soldiers, items: exactly one game name within a typo or two ("Godlen Knight");
  - skills: a close game name whose description also agrees;
  - or a name in REVIEWED below, which were checked by hand.
Anything else is printed as unresolved and left as BannerNews has it.

Run on a Mac with Langrisser installed, after a game update (needs network):
    pip install -r tools/requirements.txt
    python tools/cross_check_game.py [/Applications/LANGRISSER.app]
then review the printed changes and commit game_name_fixes.json.
"""
import difflib
import json
import os
import plistlib
import re
import sys
import unicodedata

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
os.environ.setdefault("DISCORD_TOKEN", "unused")

import data  # noqa: E402
from extract_game_names import BUNDLE, EQUIP_HERO, ID, INNER, NAME, _records, _tables, _text  # noqa: E402

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "game_name_fixes.json")
DESC = 5                 # soldier and skill tables: description field
TYPO_RATIO = 0.9         # a name this close to exactly one game name is a typo
CLOSE_RATIO = 0.75       # skills: a name this close ...
DESC_RATIO = 0.6         # ... whose description is this similar is the same skill

# Checked by hand: BannerNews name (lowercase) -> game name
REVIEWED = {
    "soldiers": {
        "cyclope": "Cyclops",
        "touch of the underworld": "Touch of the Netherworld",
    },
    "items": {
        "azure's legend": "Azure Legend",
        "vampire's mask": "Vampire Mask",
        "mimir's war-axe": "Mimir's Warhammer",
    },
}
# Close name and description, but checked by hand to be a different skill
NOT_SAME = {"skills": {"received knowledge"}}


def norm(s: str) -> str:
    """Compare names ignoring case, accents, quote and dash styles, '&'/'and' and a final period."""
    s = unicodedata.normalize("NFKD", s.replace("\xa0", " "))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[`’‘]", "'", s).replace("–", "-").replace("—", "-").replace(" & ", " and ")
    s = re.sub(r"\s*-\s*", "-", s)
    return re.sub(r"\s+", " ", s).strip().rstrip(".").lower()


def norm_desc(s: str) -> str:
    return norm(re.sub(r"<[^>]+>|\*\*", "", s or ""))[:300]


def text(v: object) -> str:
    """Field text, or "" when the field holds binary data rather than text."""
    try:
        return _text(v)
    except UnicodeDecodeError:
        return ""


def ratio(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def game_tables() -> dict[str, list[tuple[str, str]]]:
    t = _tables(BUNDLE, {"ConfigDataHeroInfo", "ConfigDataSoldierInfo",
                         "ConfigDataEquipmentInfo", "ConfigDataSkillInfo"})

    def rows(table: str) -> list[tuple[str, str]]:
        out = []
        for r in _records(t[table]):
            name = text(r.get(NAME)).replace("\xa0", " ")
            if any(c.isalpha() for c in name):
                out.append((name, text(r.get(DESC))))
        return out

    heroes = {r[ID]: text(r[NAME]) for r in _records(t["ConfigDataHeroInfo"]) if ID in r and NAME in r}
    exclusive = [(heroes[r[EQUIP_HERO]], text(r.get(NAME))) for r in _records(t["ConfigDataEquipmentInfo"])
                 if r.get(EQUIP_HERO) in heroes]
    return {"heroes": [h for h in heroes.values() if h], "exclusive": exclusive,
            "soldiers": rows("ConfigDataSoldierInfo"), "items": rows("ConfigDataEquipmentInfo"),
            "skills": rows("ConfigDataSkillInfo")}


def match(category: str, shown: dict[str, str], game: list[tuple[str, str]],
          fixes: dict, unresolved: list) -> None:
    """shown: BannerNews name -> description. Adds certain renames to fixes[category]."""
    names = {n for n, _ in game}
    by_norm: dict[str, str] = {}
    descs: dict[str, list[str]] = {}
    for n, d in game:
        by_norm.setdefault(norm(n), n)
        descs.setdefault(n, []).append(norm_desc(d))
    taken = {norm(n) for n in shown}
    for bn, desc in sorted(shown.items()):
        if bn in names:
            continue
        target = REVIEWED.get(category, {}).get(bn.lower()) or by_norm.get(norm(bn))
        if not target:
            close = difflib.get_close_matches(norm(bn), list(by_norm), n=2, cutoff=CLOSE_RATIO)
            if close:
                best = by_norm[close[0]]
                if category == "skills":
                    agree = max((ratio(norm_desc(desc), g) for g in descs[best]), default=0)
                    target = best if agree >= DESC_RATIO else None
                elif ratio(norm(bn), close[0]) >= TYPO_RATIO and (
                        len(close) == 1 or ratio(norm(bn), close[1]) < TYPO_RATIO):
                    target = best
        if bn.lower() in NOT_SAME.get(category, set()):
            target = None
        if not target:
            unresolved.append((category, bn))
        # Never merge two BannerNews entries into one name
        elif target != bn and (norm(target) == norm(bn) or norm(target) not in taken):
            fixes[category][bn.lower()] = target


def main() -> None:
    game = game_tables()
    data._GAME_FIXES.clear()          # compare against BannerNews as published
    data.load_all()

    fixes: dict[str, dict[str, str]] = {"heroes": {}, "soldiers": {}, "items": {}, "skills": {}}
    unresolved: list[tuple[str, str]] = []

    # Heroes: same name apart from punctuation, or the same exclusive item
    game_heroes = {norm(h): h for h in game["heroes"]}
    by_item = {norm(item): hero for hero, item in game["exclusive"] if any(c.isalpha() for c in item)}
    for b in data.BUILDS.values():
        bn = b["name"]
        if bn in game_heroes.values():
            continue
        target = game_heroes.get(norm(bn)) or by_item.get(norm(b.get("item_name", "")))
        if target and target != bn:
            fixes["heroes"][bn.lower()] = target
        elif not target:
            unresolved.append(("heroes", bn))

    soldiers: dict[str, str] = {}
    for s in data.SOLDIERS.values():
        soldiers.setdefault(s["name"].removesuffix(" SP"), s.get("desc", ""))
    match("soldiers", soldiers, game["soldiers"], fixes, unresolved)
    match("items", {i["name"]: i.get("desc", "") for i in data.ITEMS.values()}, game["items"], fixes, unresolved)
    skills: dict[str, str] = {}
    for lst in data.SKILLS.values():
        for s in lst:
            skills.setdefault(s["name"], s.get("desc", ""))
    for b in data.BUILDS.values():
        if b.get("talent_name"):
            skills.setdefault(b["talent_name"], b.get("talent_desc", ""))
    match("skills", skills, game["skills"], fixes, unresolved)

    with open(os.path.join(INNER, "Info.plist"), "rb") as fh:
        version = plistlib.load(fh).get("CFBundleShortVersionString", "?")
    out = {"_game_version": version, **{k: dict(sorted(v.items())) for k, v in fixes.items()}}
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    for cat, m in fixes.items():
        print(f"\n{cat}: {len(m)} fixes")
        for k, v in m.items():
            print(f"  {k!r} -> {v!r}")
    print(f"\nUnresolved (left as BannerNews has them): {len(unresolved)}")
    for cat, n in unresolved:
        print(f"  {cat}: {n}")
    print(f"\nWrote {os.path.normpath(OUT)} from game {version}")


if __name__ == "__main__":
    main()
