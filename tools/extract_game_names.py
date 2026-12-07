"""Write game_item_names.json: each hero's exclusive item name, read from the game client.

BannerNews shows "Global - dd.mm.yyyy" until it lists an item's English name, and has
some typos. The game's own English data has the real names, so the bot prefers them.

Run on a Mac with Langrisser installed (not on the VM), after a game update:
    pip install -r tools/requirements.txt
    python tools/extract_game_names.py [/Applications/LANGRISSER.app]
then commit game_item_names.json.

The data bundle is a standard Unity asset bundle. Its tables are lists of records, each a
4-byte big-endian length followed by a protobuf message (read here without a schema).
"""
import json
import os
import plistlib
import struct
import sys

import UnityPy

APP = sys.argv[1] if len(sys.argv) > 1 else "/Applications/LANGRISSER.app"
INNER = os.path.join(APP, "Wrapper", "LANGRISSER.app")
BUNDLE = os.path.join(INNER, "Data", "Raw", "ExportAssetBundle", "begin_configdata_configdata_abs.en")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "game_item_names.json")

# Record fields, found by matching known items (e.g. Leon's Blue Dragon Carapace)
ID, NAME = 2, 3      # both tables
EQUIP_HERO = 20      # equipment: owning hero's id, only on exclusive items


def _varint(b: bytes, i: int) -> tuple[int, int]:
    x = shift = 0
    while True:
        c = b[i]
        i += 1
        x |= (c & 0x7F) << shift
        shift += 7
        if c < 0x80:
            return x, i


def _fields(b: bytes) -> dict[int, object]:
    """First value of each field in one protobuf message."""
    out: dict[int, object] = {}
    i = 0
    while i < len(b):
        key, i = _varint(b, i)
        field, wire = key >> 3, key & 7
        if wire == 0:
            value, i = _varint(b, i)
        elif wire == 2:
            n, i = _varint(b, i)
            value, i = b[i:i + n], i + n
        elif wire == 5:
            value, i = struct.unpack("<I", b[i:i + 4])[0], i + 4
        elif wire == 1:
            value, i = struct.unpack("<Q", b[i:i + 8])[0], i + 8
        else:
            raise ValueError(f"unexpected protobuf wire type {wire}")
        out.setdefault(field, value)
    return out


def _records(blob: bytes):
    i = 0
    while i + 4 <= len(blob):
        n = struct.unpack(">I", blob[i:i + 4])[0]
        yield _fields(blob[i + 4:i + 4 + n])
        i += 4 + n


def _tables(path: str, names: set[str]) -> dict[str, bytes]:
    env = UnityPy.load(path)
    found = {}
    for obj in env.objects:
        if obj.type.name == "MonoBehaviour" and obj.peek_name() in names:
            found[obj.peek_name()] = bytes(obj.read_typetree()["m_bytes"])
    missing = names - set(found)
    if missing:
        sys.exit(f"Tables not found in {path}: {sorted(missing)}")
    return found


def _text(v: object) -> str:
    return v.decode("utf-8").strip() if isinstance(v, bytes) else ""


def main() -> None:
    if not os.path.exists(BUNDLE):
        sys.exit(f"Game data not found: {BUNDLE}")
    t = _tables(BUNDLE, {"ConfigDataHeroInfo", "ConfigDataEquipmentInfo"})
    heroes = {r[ID]: _text(r[NAME]) for r in _records(t["ConfigDataHeroInfo"]) if ID in r and NAME in r}
    items: dict[str, str] = {}
    for r in _records(t["ConfigDataEquipmentInfo"]):
        hero, name = heroes.get(r.get(EQUIP_HERO)), _text(r.get(NAME))
        # Some unreleased items are hidden in game as "■■■■"; skip names without letters
        if hero and any(ch.isalpha() for ch in name):
            items.setdefault(hero, name)
    with open(os.path.join(INNER, "Info.plist"), "rb") as fh:
        version = plistlib.load(fh).get("CFBundleShortVersionString", "?")
    out = {"_game_version": version, **dict(sorted(items.items()))}
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    print(f"Wrote {len(items)} exclusive item names from game {version} to {os.path.normpath(OUT)}")


if __name__ == "__main__":
    main()
