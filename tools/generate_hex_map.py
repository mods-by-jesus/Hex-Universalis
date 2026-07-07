"""Hex Universalis map generator v3.

4 symmetric hex continents, ONE COUNTRY PER LAND HEX (196 states), fully
randomized every run (--seed to reproduce): country colors, terrain,
religions, cultures, monarch stats and NATIONAL IDEAS drawn from a pool of
safe modifiers. Land provinces/countries are named from the user-provided
land name list, seas from the water list. Localisation is written for all
four vanilla languages so vanilla province names never bleed through.

All crash fixes from the v1/v2 debugging sessions are baked in:
- colonial_region stubs always own >=1 real province (empty lists crash);
- every province sits in exactly one trade node (vanilla nodes crash);
- religions holy_sites remapped to live provinces (same-name override);
- natives province lists stripped; advisors/wars/diplomacy/missions
  replace_path'ed empty;
- default.map keeps vanilla canal_definition blocks; map/random copied;
  map/lakes generated EMPTY (vanilla lake meshes float over the hex map!);
- colormaps repainted (vanilla world art showed through);
- land heights kept >95 (EU4 sea level) so water never renders over land;
- .mod descriptor written without BOM, path= last (BOM breaks the parser).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


REPLACE_PATHS = [
    "map",
    "common/bookmarks",
    "common/colonial_regions",
    "common/countries",
    "common/great_projects",
    "common/institutions",
    "common/mercenary_companies",
    "common/province_triggered_modifiers",
    "common/trade_companies",
    "common/natives",
    "common/ideas",
    "decisions",
    "history/provinces",
    "history/countries",
    "history/advisors",
    "history/wars",
    "history/diplomacy",
    "missions",
    "events",
    "common/estates",
    "common/estate_agendas",
    "common/estate_privileges",
    "common/estates_preload",
    "common/imperial_reforms",
    "common/new_diplomatic_actions",
    "common/on_actions",
    "common/province_names",
    "common/government_names",
    "common/church_aspects",
    "common/fetishist_cults",
    "common/personal_deities",
    "common/disasters",
    "common/rebel_types",
]

LAUNCHER_CHECKSUM_MIRROR_ROOTS = {"common", "history"}

TERRAIN_SPECS = {
    "grasslands": {"category": "grasslands", "index": 0, "palette": (86, 124, 27), "height": 102},
    "savannah": {"category": "savannah", "index": 20, "palette": (248, 199, 23), "height": 101},
    "woods": {"category": "woods", "index": 255, "palette": (41, 155, 22), "height": 104},
    "forest": {"category": "forest", "index": 12, "palette": (18, 74, 9), "height": 105},
    "hills": {"category": "hills", "index": 1, "palette": (53, 77, 17), "height": 116},
    "mountains": {"category": "mountain", "index": 6, "palette": (65, 42, 17), "height": 136},
    "marsh": {"category": "marsh", "index": 9, "palette": (75, 147, 174), "height": 100},
    "drylands": {"category": "drylands", "index": 22, "palette": (232, 172, 102), "height": 101},
}

TRADE_GOODS = ["grain", "livestock", "iron", "copper", "fur", "salt", "cloth", "wine", "fish", "naval_supplies"]

SAFE_CULTURES = ["english", "castillian", "cosmopolitan_french", "saxon", "prussian", "swedish", "andalucian"]
SAFE_RELIGIONS = ["catholic", "orthodox", "sunni"]

# (modifier, min, max, decimals) — safe country modifiers for random national ideas
IDEA_POOL = [
    ("discipline", 0.025, 0.05, 3),
    ("land_morale", 0.05, 0.10, 2),
    ("naval_morale", 0.05, 0.10, 2),
    ("infantry_power", 0.05, 0.10, 2),
    ("cavalry_power", 0.05, 0.10, 2),
    ("heavy_ship_power", 0.05, 0.10, 2),
    ("light_ship_power", 0.05, 0.10, 2),
    ("galley_power", 0.05, 0.15, 2),
    ("global_tax_modifier", 0.05, 0.10, 2),
    ("production_efficiency", 0.05, 0.10, 2),
    ("trade_efficiency", 0.05, 0.10, 2),
    ("global_trade_power", 0.05, 0.10, 2),
    ("global_own_trade_power", 0.10, 0.15, 2),
    ("trade_range_modifier", 0.15, 0.25, 2),
    ("caravan_power", 0.10, 0.20, 2),
    ("global_manpower_modifier", 0.10, 0.20, 2),
    ("manpower_recovery_speed", 0.10, 0.20, 2),
    ("land_forcelimit_modifier", 0.10, 0.20, 2),
    ("naval_forcelimit_modifier", 0.10, 0.20, 2),
    ("reinforce_speed", 0.15, 0.30, 2),
    ("land_attrition", -0.10, -0.20, 2),
    ("hostile_attrition", 1.0, 1.0, 0),
    ("defensiveness", 0.10, 0.20, 2),
    ("fort_maintenance_modifier", -0.10, -0.20, 2),
    ("garrison_size", 0.10, 0.25, 2),
    ("technology_cost", -0.025, -0.05, 3),
    ("idea_cost", -0.05, -0.10, 2),
    ("embracement_cost", -0.10, -0.20, 2),
    ("development_cost", -0.05, -0.10, 2),
    ("build_cost", -0.10, -0.15, 2),
    ("stability_cost_modifier", -0.10, -0.20, 2),
    ("advisor_cost", -0.10, -0.20, 2),
    ("diplomatic_reputation", 1, 2, 0),
    ("diplomatic_upkeep", 1, 2, 0),
    ("improve_relation_modifier", 0.15, 0.30, 2),
    ("ae_impact", -0.10, -0.15, 2),
    ("core_creation", -0.10, -0.15, 2),
    ("province_warscore_cost", -0.10, -0.15, 2),
    ("unjustified_demands", -0.10, -0.25, 2),
    ("legitimacy", 0.5, 1.0, 1),
    ("prestige", 0.5, 1.0, 1),
    ("global_unrest", -1, -2, 0),
    ("global_autonomy", -0.025, -0.05, 3),
    ("yearly_corruption", -0.05, -0.10, 2),
    ("interest", -0.5, -1.0, 1),
    ("inflation_reduction", 0.05, 0.10, 2),
    ("global_ship_cost", -0.05, -0.10, 2),
    ("global_regiment_cost", -0.05, -0.10, 2),
    ("land_maintenance_modifier", -0.05, -0.10, 2),
    ("naval_maintenance_modifier", -0.10, -0.20, 2),
    ("mercenary_discipline", 0.025, 0.05, 3),
    ("merc_maintenance_modifier", -0.10, -0.25, 2),
    ("army_tradition", 0.25, 0.5, 2),
    ("navy_tradition", 0.25, 0.5, 2),
    ("leader_land_fire", 1, 1, 0),
    ("leader_land_shock", 1, 1, 0),
    ("leader_land_manuever", 1, 1, 0),
    ("leader_siege", 1, 1, 0),
    ("leader_naval_fire", 1, 1, 0),
    ("global_spy_defence", 0.10, 0.25, 2),
    ("spy_offence", 0.10, 0.25, 2),
    ("global_missionary_strength", 0.01, 0.02, 2),
    ("missionaries", 1, 1, 0),
    ("religious_unity", 0.10, 0.25, 2),
    ("tolerance_own", 1, 2, 0),
    ("tolerance_heretic", 1, 2, 0),
    ("num_accepted_cultures", 1, 2, 0),
    ("war_exhaustion", -0.02, -0.05, 2),
    ("harsh_treatment_cost", -0.10, -0.25, 2),
    ("fabricate_claims_cost", -0.10, -0.25, 2),
    ("envoy_travel_time", -0.25, -0.25, 2),
    ("free_leader_pool", 1, 1, 0),
]

GENERATED_DIRS = [
    "common/bookmarks",
    "common/colonial_regions",
    "common/countries",
    "common/country_tags",
    "common/great_projects",
    "common/ideas",
    "common/institutions",
    "common/mercenary_companies",
    "common/natives",
    "common/province_triggered_modifiers",
    "common/religions",
    "common/trade_companies",
    "common/tradenodes",
    "common/triggered_modifiers",
    "decisions",
    "history/advisors",
    "history/countries",
    "history/diplomacy",
    "history/provinces",
    "history/wars",
    "missions",
    "events",
    "common/estates",
    "common/estate_agendas",
    "common/estate_privileges",
    "common/estates_preload",
    "common/imperial_reforms",
    "common/new_diplomatic_actions",
    "common/on_actions",
    "common/province_names",
    "common/government_names",
    "common/church_aspects",
    "common/fetishist_cults",
    "common/personal_deities",
    "common/disasters",
    "common/rebel_types",
    "common/tradegoods",
]

STALE_DIRS = [
    "common/on_actions",
    "common/province_names",
    "common/revolt_triggers",
    "common/scripted_effects",
    "common/scripted_functions",
    "localisation/replace",
]

LOCALISATION_LANGUAGES = ["english", "french", "german", "spanish"]


@dataclass(frozen=True)
class Province:
    province_id: int
    name: str
    row: int
    column: int
    center_x: float
    center_y: float
    color: tuple[int, int, int]
    terrain_key: str
    polygon: list[tuple[int, int]]
    continent: int = -1  # 0..3 for land, -1 for sea
    country: str = ""    # owner tag for land


@dataclass(frozen=True)
class Country:
    tag: str
    name: str
    continent: int
    color: tuple[int, int, int]
    culture: str
    religion: str
    capital_id: int
    monarch_adm: int
    monarch_dip: int
    monarch_mil: int


def root_dir() -> Path:
    return Path(__file__).resolve().parents[1]


def load_config(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_name_lists() -> dict:
    path = root_dir() / "tools" / "name_lists.json"
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def parse_vdf_paths(text: str) -> list[Path]:
    paths = []
    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        paths.append(Path(match.group(1).replace("\\\\", "\\")))
    return paths


def read_registry_steam_paths() -> list[Path]:
    if os.name != "nt":
        return []
    try:
        import winreg
    except ImportError:
        return []

    keys = [
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam"),
    ]
    results = []
    for hive, key_path in keys:
        try:
            with winreg.OpenKey(hive, key_path) as key:
                for value_name in ("SteamPath", "InstallPath"):
                    try:
                        value, _ = winreg.QueryValueEx(key, value_name)
                    except FileNotFoundError:
                        continue
                    if value:
                        results.append(Path(value))
        except FileNotFoundError:
            continue
    return results


def parse_acf_install_dir(path: Path) -> str | None:
    if not path.exists():
        return None
    text = path.read_text(encoding="utf-8", errors="ignore")
    match = re.search(r'"installdir"\s+"([^"]+)"', text)
    return match.group(1) if match else None


def find_eu4_install() -> Path:
    explicit = os.environ.get("EU4_INSTALL_PATH")
    candidates = []
    if explicit:
        candidates.append(Path(explicit))

    candidates.extend(
        [
            Path(r"C:\Program Files (x86)\Steam\steamapps\common\Europa Universalis IV"),
            Path(r"C:\Program Files\Steam\steamapps\common\Europa Universalis IV"),
            Path(r"D:\SteamLibrary\steamapps\common\Europa Universalis IV"),
            Path(r"E:\SteamLibrary\steamapps\common\Europa Universalis IV"),
            Path(r"D:\Steam\steamapps\common\Europa Universalis IV"),
            Path(r"C:\XboxGames\Europa Universalis IV"),
        ]
    )

    steam_roots = read_registry_steam_paths()
    for steam_root in steam_roots:
        library_file = steam_root / "steamapps" / "libraryfolders.vdf"
        if not library_file.exists():
            continue
        libraries = parse_vdf_paths(library_file.read_text(encoding="utf-8", errors="ignore"))
        for library in libraries:
            manifest = library / "steamapps" / "appmanifest_236850.acf"
            install_dir = parse_acf_install_dir(manifest)
            if install_dir:
                candidates.append(library / "steamapps" / "common" / install_dir)

    for candidate in candidates:
        if (candidate / "eu4.exe").exists() and (candidate / "map" / "default.map").exists():
            return candidate.resolve()

    raise RuntimeError(
        "Could not find a local Europa Universalis IV install. "
        "Set EU4_INSTALL_PATH to the game directory and run the generator again."
    )


def detect_supported_version(game_dir: Path) -> str:
    launcher_settings = game_dir / "launcher-settings.json"
    if launcher_settings.exists():
        data = json.loads(launcher_settings.read_text(encoding="utf-8"))
        raw = data.get("rawVersion", "").lstrip("v")
        if raw and all(part.isdigit() for part in raw.split(".")):
            return f"v{raw}"
    return "v1.37.*"


def ensure_dirs(base: Path, directories: list[str]) -> None:
    for directory in directories:
        (base / directory).mkdir(parents=True, exist_ok=True)


def reset_generated_dirs(base: Path) -> None:
    root = base.resolve()
    remove_stale_root_text_files(base)
    for directory in GENERATED_DIRS:
        target = (base / directory).resolve()
        if os.path.commonpath([str(root), str(target)]) != str(root):
            raise RuntimeError(f"Refusing to delete generated directory outside the mod root: {target}")
        if target.exists():
            shutil.rmtree(target)
        target.mkdir(parents=True, exist_ok=True)

    for directory in STALE_DIRS:
        target = (base / directory).resolve()
        if os.path.commonpath([str(root), str(target)]) != str(root):
            raise RuntimeError(f"Refusing to delete stale directory outside the mod root: {target}")
        if target.exists():
            shutil.rmtree(target)

    flags_dir = (base / "gfx" / "flags").resolve()
    if flags_dir.exists():
        shutil.rmtree(flags_dir)
    flags_dir.mkdir(parents=True, exist_ok=True)

    localisation_dir = (base / "localisation").resolve()
    if localisation_dir.exists():
        shutil.rmtree(localisation_dir)
    localisation_dir.mkdir(parents=True, exist_ok=True)


def remove_stale_root_text_files(base: Path) -> None:
    root = base.resolve()
    for directory in ("common", "history"):
        target = (base / directory).resolve()
        if os.path.commonpath([str(root), str(target)]) != str(root):
            raise RuntimeError(f"Refusing to clean stale root text files outside the mod root: {target}")
        if not target.exists():
            continue
        for source in target.glob("*.txt"):
            if source.is_file():
                source.unlink()


def launcher_checksum_mirror_dirs() -> list[str]:
    directories = []
    for replace_path in REPLACE_PATHS:
        parts = replace_path.split("/")
        if len(parts) == 2 and parts[0] in LAUNCHER_CHECKSUM_MIRROR_ROOTS:
            directories.append(replace_path)
    return directories


def launcher_checksum_mirror_names(base: Path) -> dict[str, set[str]]:
    names: dict[str, set[str]] = {root: set() for root in LAUNCHER_CHECKSUM_MIRROR_ROOTS}
    for directory in launcher_checksum_mirror_dirs():
        root_name = directory.split("/", 1)[0]
        source_dir = base / directory
        if not source_dir.exists():
            continue
        for source in source_dir.rglob("*.txt"):
            if source.is_file():
                names[root_name].add(source.name)
    return names


def write_launcher_checksum_mirrors(base: Path) -> None:
    # The Paradox launcher rewrites .mod descriptors before EU4 starts. On this
    # setup, nested replace_path entries then get checksummed as common/foo.txt
    # and history/foo.txt, so empty root mirrors keep launcher starts stable.
    remove_stale_root_text_files(base)
    for root_name, filenames in launcher_checksum_mirror_names(base).items():
        root_path = base / root_name
        root_path.mkdir(parents=True, exist_ok=True)
        for filename in sorted(filenames):
            write_text(root_path / filename, "")


def write_text(path: Path, content: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding=encoding, newline="\n")


def write_descriptor_file(path: Path, content: str) -> None:
    # NOTE: no BOM! EU4's .mod parser chokes on a BOM before the first token
    # and silently disables the mod.
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8", newline="\n")


def shadow_text_files(base: Path, game_dir: Path, directory: str, pattern: str = "*.txt") -> None:
    source_dir = game_dir / directory
    destination_dir = base / directory
    destination_dir.mkdir(parents=True, exist_ok=True)
    if not source_dir.exists():
        return
    for source in source_dir.glob(pattern):
        if source.is_file():
            write_text(destination_dir / source.name, "")


def space_join(ids: list[int], per_line: int = 16, indent: str = "\t") -> str:
    chunks = []
    for index in range(0, len(ids), per_line):
        chunks.append(indent + " ".join(str(item) for item in ids[index : index + per_line]))
    return "\n".join(chunks)


def province_color(province_id: int) -> tuple[int, int, int]:
    value = province_id * 9973
    color = (value & 255, (value >> 8) & 255, (value >> 16) & 255)
    if color in ((0, 0, 0), (255, 255, 255)):
        color = (color[0] ^ 8, color[1] ^ 8, color[2])
    return color


def hex_points(center_x: float, center_y: float, radius: float) -> list[tuple[int, int]]:
    points = []
    for degrees in (0, 60, 120, 180, 240, 300):
        radians = math.radians(degrees)
        points.append((round(center_x + radius * math.cos(radians)), round(center_y + radius * math.sin(radians))))
    return points


# ---------------------------------------------------------------------------
# Grid layout
# ---------------------------------------------------------------------------

def grid_geometry(config: dict) -> dict:
    map_config = config["map"]
    radius = map_config["hex_radius"]
    width = map_config["width"]
    height = map_config["height"]
    hex_height = math.sqrt(3) * radius

    total_columns = int((width - 2 * radius) / (1.5 * radius)) + 1
    total_rows = int((height - 1.5 * hex_height) / hex_height) + 1
    grid_width = 1.5 * radius * (total_columns - 1) + 2 * radius
    grid_height = (total_rows - 1) * hex_height + 1.5 * hex_height
    origin_x = (width - grid_width) / 2 + radius
    origin_y = (height - grid_height) / 2 + hex_height / 2

    return {
        "radius": radius,
        "hex_height": hex_height,
        "total_columns": total_columns,
        "total_rows": total_rows,
        "origin_x": origin_x,
        "origin_y": origin_y,
        "width": width,
        "height": height,
    }


def cell_center(geometry: dict, row: int, column: int) -> tuple[float, float]:
    x = geometry["origin_x"] + column * 1.5 * geometry["radius"]
    y = geometry["origin_y"] + row * geometry["hex_height"] + (column % 2) * (geometry["hex_height"] / 2)
    return x, y


def continent_offsets(config: dict, geometry: dict) -> list[tuple[int, int]]:
    span = config["map"]["grid_columns"]
    columns = geometry["total_columns"]
    rows = geometry["total_rows"]
    col_left = round(columns * 0.25) - span // 2
    col_right = round(columns * 0.75) - span // 2
    row_top = round(rows * 0.25) - span // 2
    row_bottom = round(rows * 0.75) - span // 2
    return [
        (row_top, col_left),
        (row_top, col_right),
        (row_bottom, col_left),
        (row_bottom, col_right),
    ]


VANILLA_Q_TAGS = {"QAR", "QAS", "QIC", "QIN", "QNG", "QOM", "QTO", "QUE", "QUI"}


def make_country_tags(count: int) -> list[str]:
    # NOTE: tags must be pure letters. Letter+digits tags (Z01, Y01...) collide
    # with EU4's dynamic-tag namespace (C01 colonial, D01 custom, K01 client...)
    # and crash campaign start while dynamic slots are initialised.
    tags = []
    for a in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        for b in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            tag = f"Q{a}{b}"
            if tag in VANILLA_Q_TAGS:
                continue
            tags.append(tag)
            if len(tags) >= count:
                return tags
    raise ValueError(f"Not enough tags for {count} countries")


def random_country_color(rng: random.Random) -> tuple[int, int, int]:
    return (rng.randint(30, 225), rng.randint(30, 225), rng.randint(30, 225))


def build_world(config: dict, rng: random.Random) -> tuple[list[Province], list[Province], list[Country], dict]:
    map_config = config["map"]
    if map_config["orientation"] != "flat_top":
        raise ValueError("Only flat_top hexes are implemented.")
    span = map_config["grid_columns"]
    if map_config["grid_rows"] != span:
        raise ValueError("Continents must be square (grid_columns == grid_rows).")

    geometry = grid_geometry(config)
    offsets = continent_offsets(config, geometry)
    terrain_keys = config["terrain_palette"]
    radius = geometry["radius"]

    names = load_name_lists()
    land_names = list(names["land"])
    sea_names = list(names["sea"])
    rng.shuffle(land_names)
    rng.shuffle(sea_names)

    land_count = 4 * span * span
    if len(land_names) < land_count:
        land_names.extend([f"{n} II" for n in land_names])
    tags = make_country_tags(land_count)

    land: list[Province] = []
    countries: list[Country] = []
    land_cells: set[tuple[int, int]] = set()
    province_id = map_config["province_start_id"]
    country_index = 0

    for continent_index, (row0, col0) in enumerate(offsets):
        for local_row in range(span):
            for local_col in range(span):
                row = row0 + local_row
                column = col0 + local_col
                land_cells.add((row, column))
                center_x, center_y = cell_center(geometry, row, column)
                terrain_key = rng.choice(terrain_keys)
                tag = tags[country_index]
                name = land_names[country_index]
                province = Province(
                    province_id=province_id,
                    name=name,
                    row=row,
                    column=column,
                    center_x=center_x,
                    center_y=center_y,
                    color=province_color(province_id),
                    terrain_key=terrain_key,
                    polygon=hex_points(center_x, center_y, radius),
                    continent=continent_index,
                    country=tag,
                )
                land.append(province)
                countries.append(
                    Country(
                        tag=tag,
                        name=name,
                        continent=continent_index,
                        color=random_country_color(rng),
                        culture=rng.choice(SAFE_CULTURES),
                        religion=rng.choice(SAFE_RELIGIONS),
                        capital_id=province_id,
                        monarch_adm=rng.randint(1, 6),
                        monarch_dip=rng.randint(1, 6),
                        monarch_mil=rng.randint(1, 6),
                    )
                )
                country_index += 1
                province_id += 1

    sea: list[Province] = []
    sea_name_index = 0
    for row in range(geometry["total_rows"]):
        for column in range(geometry["total_columns"]):
            if (row, column) in land_cells:
                continue
            center_x, center_y = cell_center(geometry, row, column)
            if sea_name_index < len(sea_names):
                name = sea_names[sea_name_index]
            else:
                name = f"Sea {province_id}"
            sea_name_index += 1
            sea.append(
                Province(
                    province_id=province_id,
                    name=name,
                    row=row,
                    column=column,
                    center_x=center_x,
                    center_y=center_y,
                    color=province_color(province_id),
                    terrain_key="ocean",
                    polygon=hex_points(center_x, center_y, radius),
                )
            )
            province_id += 1

    return land, sea, countries, geometry


# ---------------------------------------------------------------------------
# Images
# ---------------------------------------------------------------------------

def palette_with(entries: dict[int, tuple[int, int, int]], default: tuple[int, int, int] = (0, 0, 0)) -> list[int]:
    palette = []
    for index in range(256):
        palette.extend(entries.get(index, default))
    return palette


def save_indexed(path: Path, size: tuple[int, int], fill: int, palette: list[int]) -> Image.Image:
    image = Image.new("P", size, fill)
    image.putpalette(palette)
    path.parent.mkdir(parents=True, exist_ok=True)
    image.save(path)
    return image


def draw_hexes(draw: ImageDraw.ImageDraw, provinces: list[Province], fill_for) -> None:
    for province in provinces:
        draw.polygon(province.polygon, fill=fill_for(province))


def iter_pixels(image: Image.Image):
    if hasattr(image, "get_flattened_data"):
        return image.get_flattened_data()
    return image.getdata()


def generate_images(base: Path, config: dict, land: list[Province], sea: list[Province], countries: list[Country], rng: random.Random) -> None:
    map_config = config["map"]
    width = map_config["width"]
    height = map_config["height"]
    border_color = sea[0].color

    map_dir = base / "map"
    map_dir.mkdir(parents=True, exist_ok=True)

    provinces_bmp = Image.new("RGB", (width, height), border_color)
    draw_hexes(ImageDraw.Draw(provinces_bmp), sea, lambda province: province.color)
    draw_hexes(ImageDraw.Draw(provinces_bmp), land, lambda province: province.color)
    provinces_bmp.save(map_dir / "provinces.bmp")

    terrain_entries = {15: (8, 31, 130), 16: (255, 255, 255), 17: (55, 90, 220)}
    for spec in TERRAIN_SPECS.values():
        terrain_entries[spec["index"]] = spec["palette"]
    terrain_palette = palette_with(terrain_entries)
    terrain_bmp = save_indexed(map_dir / "terrain.bmp", (width, height), 15, terrain_palette)
    draw_hexes(
        ImageDraw.Draw(terrain_bmp),
        land,
        lambda province: TERRAIN_SPECS[province.terrain_key]["index"],
    )
    terrain_bmp.save(map_dir / "terrain.bmp")

    rivers_palette = palette_with(
        {
            0: (0, 255, 0),
            1: (255, 0, 0),
            2: (255, 252, 0),
            3: (0, 225, 255),
            254: (122, 122, 122),
            255: (255, 255, 255),
        }
    )
    save_indexed(map_dir / "rivers.bmp", (width, height), 254, rivers_palette)

    # trees: paint tree indices over forest/woods hexes (1/8-scale bitmap)
    tree_width = width // 8
    tree_height = round(height / (2048 / 293))
    trees_palette = palette_with(
        {
            0: (0, 0, 0),
            2: (30, 139, 109),
            3: (18, 100, 78),
            4: (8, 58, 44),
            5: (76, 156, 51),
            6: (47, 120, 24),
            7: (20, 85, 0),
        }
    )
    trees_bmp = Image.new("P", (tree_width, tree_height), 0)
    trees_bmp.putpalette(trees_palette)
    tree_draw = ImageDraw.Draw(trees_bmp)
    scale_x = tree_width / width
    scale_y = tree_height / height
    tree_index_for = {"forest": 3, "woods": 5}
    for province in land:
        index = tree_index_for.get(province.terrain_key)
        if index is None:
            continue
        scaled = [(round(x * scale_x), round(y * scale_y)) for x, y in province.polygon]
        tree_draw.polygon(scaled, fill=index)
    trees_bmp.save(map_dir / "trees.bmp")

    heightmap = Image.new("L", (width, height), 80)
    height_draw = ImageDraw.Draw(heightmap)
    draw_hexes(height_draw, land, lambda province: TERRAIN_SPECS[province.terrain_key]["height"])
    heightmap.save(map_dir / "heightmap.bmp")

    world_normal = Image.new("RGB", (width // 2, height // 2), (128, 128, 255))
    world_normal.save(map_dir / "world_normal.bmp")

    minimap = provinces_bmp.resize((256, 192), Image.Resampling.NEAREST)
    minimap.save(map_dir / "minimap_base.bmp")

    flags_dir = base / "gfx" / "flags"
    flags_dir.mkdir(parents=True, exist_ok=True)
    accent_pool = [(245, 235, 200), (30, 30, 30), (240, 240, 240), (200, 170, 60)]
    for country in countries:
        flag = Image.new("RGB", (128, 128), country.color)
        flag_draw = ImageDraw.Draw(flag)
        accent = rng.choice(accent_pool)
        style = rng.randint(0, 3)
        if style == 0:
            flag_draw.rectangle((0, 44, 127, 84), fill=accent)
        elif style == 1:
            flag_draw.rectangle((44, 0, 84, 127), fill=accent)
        elif style == 2:
            flag_draw.polygon(hex_points(64, 64, 40), fill=accent)
        else:
            flag_draw.ellipse((34, 34, 94, 94), fill=accent)
        flag.save(flags_dir / f"{country.tag}.tga")


def repaint_colormaps(base: Path) -> None:
    terrain_dir = base / "map" / "terrain"
    size = (2816, 1024)

    def noise_field(sigma: int, blur: int) -> Image.Image:
        return Image.effect_noise(size, sigma).filter(ImageFilter.GaussianBlur(blur))

    big = noise_field(64, 60)
    mid = noise_field(64, 18)
    fine = noise_field(64, 5)
    landscape = Image.blend(Image.blend(big, mid, 0.35), fine, 0.15)
    landscape = landscape.point(lambda v: max(0, min(255, int((v - 128) * 1.8 + 128))))

    def colorize(gray: Image.Image, c1: tuple[int, int, int], c2: tuple[int, int, int]) -> Image.Image:
        channels = []
        for i in range(3):
            a, b = c1[i], c2[i]
            channels.append(gray.point(lambda v, a=a, b=b: int(a + (b - a) * v / 255)))
        return Image.merge("RGB", channels)

    seasons = {
        "colormap_spring.dds": ((66, 104, 58), (126, 150, 92)),
        "colormap_summer.dds": ((76, 116, 52), (150, 158, 98)),
        "colormap_autumn.dds": ((106, 96, 54), (158, 128, 78)),
        "colormap_winter.dds": ((104, 110, 118), (150, 154, 162)),
    }
    for filename, (c1, c2) in seasons.items():
        colorize(landscape, c1, c2).save(terrain_dir / filename)

    water = colorize(noise_field(40, 40), (16, 52, 84), (26, 66, 100))
    water.save(terrain_dir / "colormap_water.dds")


# ---------------------------------------------------------------------------
# Map text files
# ---------------------------------------------------------------------------

def definition_csv(land: list[Province], sea: list[Province]) -> str:
    rows = ["province;red;green;blue;x;x"]
    for province in land + sea:
        red, green, blue = province.color
        rows.append(f"{province.province_id};{red};{green};{blue};{province.name};x")
    return "\n".join(rows) + "\n"


def vanilla_canal_definitions(game_dir: Path) -> str:
    text = (game_dir / "map" / "default.map").read_text(encoding="cp1252", errors="ignore")
    blocks = re.findall(r"canal_definition\s*=\s*\{[^}]*\}", text)
    return "\n".join(blocks)


def default_map(config: dict, sea: list[Province], game_dir: Path) -> str:
    width = config["map"]["width"]
    height = config["map"]["height"]
    # AURORA TRICK: max_provinces is the engine's province ARRAY CAPACITY.
    # Vanilla hardcodes province ids up to ~4941 in the exe and scripts;
    # with a small capacity those lookups run out of bounds and crash at
    # campaign start. Oversize the array — empty slots are handled gracefully.
    max_provinces = 5000
    sea_ids = [province.province_id for province in sea]
    canals = vanilla_canal_definitions(game_dir)
    return f"""width = {width}
height = {height}

max_provinces = {max_provinces}

sea_starts = {{
{space_join(sea_ids)}
}}

only_used_for_random = {{
}}

lakes = {{
}}

force_coastal = {{
}}

definitions = "definition.csv"
provinces = "provinces.bmp"
positions = "positions.txt"
terrain = "terrain.bmp"
rivers = "rivers.bmp"
terrain_definition = "terrain.txt"
heightmap = "heightmap.bmp"
tree_definition = "trees.bmp"
continent = "continent.txt"
adjacencies = "adjacencies.csv"
climate = "climate.txt"
region = "region.txt"
superregion = "superregion.txt"
area = "area.txt"
provincegroup = "provincegroup.txt"
ambient_object = "ambient_object.txt"
seasons = "seasons.txt"
trade_winds = "trade_winds.txt"

tree = {{ 3 4 7 10 }}

{canals}
"""


def terrain_txt(land: list[Province], sea: list[Province]) -> str:
    by_category: dict[str, list[int]] = defaultdict(list)
    for province in land:
        by_category[TERRAIN_SPECS[province.terrain_key]["category"]].append(province.province_id)

    def overrides(category: str) -> str:
        ids = by_category.get(category, [])
        if not ids:
            return ""
        return "\n\t\tterrain_override = {\n" + space_join(ids, per_line=12, indent="\t\t\t") + "\n\t\t}\n"

    sea_ids = [province.province_id for province in sea]
    return f"""categories = {{
\tpti = {{
\t\ttype = pti
\t}}

\tocean = {{
\t\tcolor = {{ 255 255 255 }}
\t\tsound_type = sea
\t\tis_water = yes
\t\tmovement_cost = 1.0
\t\tterrain_override = {{
{space_join(sea_ids, per_line=12, indent="\t\t\t")}
\t\t}}
\t}}

\tinland_ocean = {{
\t\tcolor = {{ 0 0 200 }}
\t\tsound_type = sea
\t\tis_water = yes
\t\tinland_sea = yes
\t\tmovement_cost = 1.0
\t}}

\tfarmlands = {{
\t\tcolor = {{ 179 255 64 }}
\t\ttype = plains
\t\tsound_type = plains
\t\tmovement_cost = 1.10
\t\tlocal_development_cost = -0.05
\t\tsupply_limit = 10
\t\tallowed_num_of_buildings = 1
\t\tnation_designer_cost_multiplier = 1.05
\t}}

\tforest = {{
\t\tcolor = {{ 18 74 9 }}
\t\ttype = forest
\t\tsound_type = forest
\t\tmovement_cost = 1.25
\t\tdefence = 1
\t\tsupply_limit = 4
\t\tlocal_development_cost = 0.2
\t\tnation_designer_cost_multiplier = 0.9
{overrides("forest")}\t}}

\twoods = {{
\t\tcolor = {{ 41 155 22 }}
\t\ttype = forest
\t\tsound_type = forest
\t\tmovement_cost = 1.10
\t\tdefence = 1
\t\tlocal_development_cost = 0.15
\t\tnation_designer_cost_multiplier = 0.9
\t\tsupply_limit = 6
{overrides("woods")}\t}}

\thills = {{
\t\tcolor = {{ 113 176 151 }}
\t\ttype = hills
\t\tsound_type = mountains
\t\tmovement_cost = 1.40
\t\tdefence = 1
\t\tlocal_defensiveness = 0.1
\t\tlocal_development_cost = 0.25
\t\tnation_designer_cost_multiplier = 0.85
\t\tsupply_limit = 5
{overrides("hills")}\t}}

\tmountain = {{
\t\tcolor = {{ 105 24 4 }}
\t\ttype = mountains
\t\tsound_type = mountains
\t\tmovement_cost = 1.5
\t\tdefence = 2
\t\tlocal_defensiveness = 0.25
\t\tlocal_development_cost = 0.35
\t\tnation_designer_cost_multiplier = 0.75
\t\tsupply_limit = 4
{overrides("mountain")}\t}}

\tgrasslands = {{
\t\tcolor = {{ 90 235 27 }}
\t\ttype = plains
\t\tsound_type = plains
\t\tmovement_cost = 1.0
\t\tsupply_limit = 8
\t\tallowed_num_of_buildings = 1
\t\tnation_designer_cost_multiplier = 1
{overrides("grasslands")}\t}}

\tmarsh = {{
\t\tcolor = {{ 13 189 130 }}
\t\ttype = marsh
\t\tsound_type = forest
\t\tmovement_cost = 1.3
\t\tdefence = 1
\t\tlocal_development_cost = 0.25
\t\tnation_designer_cost_multiplier = 0.85
\t\tsupply_limit = 5
{overrides("marsh")}\t}}

\tdrylands = {{
\t\tcolor = {{ 232 172 102 }}
\t\ttype = plains
\t\tsound_type = plains
\t\tmovement_cost = 1.00
\t\tlocal_development_cost = 0.05
\t\tnation_designer_cost_multiplier = 0.95
\t\tsupply_limit = 7
\t\tallowed_num_of_buildings = 1
{overrides("drylands")}\t}}

\tdesert = {{
\t\tcolor = {{ 206 169 99 }}
\t\ttype = desert
\t\tsound_type = desert
\t\tmovement_cost = 1.0
\t\tlocal_development_cost = 0.35
\t\tnation_designer_cost_multiplier = 0.9
\t\tsupply_limit = 4
\t}}

\tcoastline = {{
\t\tcolor = {{ 49 175 191 }}
\t\tsound_type = sea
\t\tmovement_cost = 1.0
\t\tlocal_development_cost = 0.15
\t\tnation_designer_cost_multiplier = 0.85
\t\tsupply_limit = 6
\t}}

\tcoastal_desert = {{
\t\tcolor = {{ 255 211 110 }}
\t\ttype = desert
\t\tsound_type = desert
\t\tmovement_cost = 1.0
\t\tlocal_development_cost = 0.35
\t\tnation_designer_cost_multiplier = 0.9
\t\tsupply_limit = 4
\t}}

\thighlands = {{
\t\tcolor = {{ 176 129 21 }}
\t\ttype = hills
\t\tsound_type = mountains
\t\tsupply_limit = 6
\t\tmovement_cost = 1.40
\t\tdefence = 1
\t\tlocal_defensiveness = 0.1
\t\tlocal_development_cost = 0.2
\t\tnation_designer_cost_multiplier = 0.9
\t}}

\tsavannah = {{
\t\tcolor = {{ 248 199 23 }}
\t\tsound_type = plains
\t\ttype = plains
\t\tsupply_limit = 6
\t\tmovement_cost = 1.00
\t\tlocal_development_cost = 0.15
\t\tnation_designer_cost_multiplier = 0.95
{overrides("savannah")}\t}}

\tsteppe = {{
\t\tcolor = {{ 191 179 85 }}
\t\tsound_type = plains
\t\ttype = plains
\t\tsupply_limit = 5
\t\tmovement_cost = 1.00
\t\tlocal_development_cost = 0.2
\t\tnation_designer_cost_multiplier = 0.9
\t}}

\tglacier = {{
\t\tcolor = {{ 210 230 240 }}
\t\tsound_type = mountains
\t\ttype = mountains
\t\tsupply_limit = 2
\t\tmovement_cost = 1.50
\t\tlocal_development_cost = 0.5
\t\tnation_designer_cost_multiplier = 0.5
\t}}

\tjungle = {{
\t\tcolor = {{ 33 94 15 }}
\t\ttype = jungle
\t\tsound_type = jungle
\t\tmovement_cost = 1.25
\t\tdefence = 1
\t\tlocal_development_cost = 0.25
\t\tnation_designer_cost_multiplier = 0.8
\t\tsupply_limit = 4
\t}}
}}

terrain = {{
\tgrasslands = {{ type = grasslands color = {{ 0 }} }}
\thills = {{ type = hills color = {{ 1 }} }}
\tdesert_mountain = {{ type = mountain color = {{ 2 }} }}
\tdesert = {{ type = desert color = {{ 3 }} }}
\tplains = {{ type = grasslands color = {{ 4 }} }}
\tterrain_5 = {{ type = grasslands color = {{ 5 }} }}
\tmountain = {{ type = mountain color = {{ 6 }} }}
\tdesert_mountain_low = {{ type = desert color = {{ 7 }} }}
\tterrain_8 = {{ type = hills color = {{ 8 }} }}
\tmarsh = {{ type = marsh color = {{ 9 }} }}
\tterrain_10 = {{ type = farmlands color = {{ 10 }} }}
\tterrain_11 = {{ type = farmlands color = {{ 11 }} }}
\tforest_12 = {{ type = forest color = {{ 12 }} }}
\tforest_13 = {{ type = forest color = {{ 13 }} }}
\tforest_14 = {{ type = forest color = {{ 14 }} }}
\tocean = {{ type = ocean color = {{ 15 }} }}
\tsnow = {{ type = mountain color = {{ 16 }} }}
\tinland_ocean_17 = {{ type = inland_ocean color = {{ 17 }} }}
\tcoastal_desert_18 = {{ type = coastal_desert color = {{ 19 }} }}
\tcoastline = {{ type = coastline color = {{ 35 }} }}
\tsavannah = {{ type = savannah color = {{ 20 }} }}
\tdrylands = {{ type = drylands color = {{ 22 }} }}
\thighlands = {{ type = highlands color = {{ 23 }} }}
\tdry_highlands = {{ type = highlands color = {{ 24 }} }}
\tsteppe = {{ type = steppe color = {{ 25 }} }}
\tglacier = {{ type = glacier color = {{ 26 }} }}
\twoods = {{ type = woods color = {{ 255 }} }}
\tjungle = {{ type = jungle color = {{ 254 }} }}
\tterrain_21 = {{ type = farmlands color = {{ 21 }} }}
}}

tree = {{
\tforest = {{ terrain = forest color = {{ 3 4 6 7 19 20 }} }}
\twoods = {{ terrain = woods color = {{ 2 5 8 18 }} }}
\tjungle = {{ terrain = jungle color = {{ 13 14 15 }} }}
\tpalms = {{ terrain = desert color = {{ 12 }} }}
\tsavana = {{ terrain = grasslands color = {{ 27 28 29 30 }} }}
}}
"""


def positions_txt(config: dict, land: list[Province], sea: list[Province]) -> str:
    height = config["map"]["height"]
    # port slot (4th position pair) must point toward the sea for coastal
    # provinces: blockade/port precompute at campaign start NULL-crashes when
    # the port point has no adjacent water.
    sea_by_cell = {(p.row, p.column): p for p in sea}

    def neighbors(row: int, column: int):
        odd = column % 2
        for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1), (-1 + odd, -1), (-1 + odd, 1)):
            yield row + dr, column + dc

    def port_point(province: Province) -> tuple[float, float]:
        for cell in neighbors(province.row, province.column):
            neighbor = sea_by_cell.get(cell)
            if neighbor is not None:
                return (
                    (province.center_x + neighbor.center_x) / 2,
                    (province.center_y + neighbor.center_y) / 2,
                )
        return province.center_x, province.center_y

    chunks = []
    for province in land + sea:
        x = province.center_x
        y = height - province.center_y
        port_x, port_y_raw = port_point(province)
        port_y = height - port_y_raw
        chunks.append(
            f"""{province.province_id}={{
\tposition={{
\t\t{x:.3f} {y:.3f} {x + 10:.3f} {y:.3f} {x:.3f} {y:.3f} {port_x:.3f} {port_y:.3f} {x:.3f} {y:.3f} {x + 10:.3f} {y + 10:.3f} {x:.3f} {y:.3f}
\t}}
\trotation={{
\t\t0.000 0.000 0.000 0.000 0.000 0.000 0.000
\t}}
\theight={{
\t\t0.000 0.000 1.000 0.000 0.000 0.000 0.000
\t}}
}}
"""
        )
    return "\n".join(chunks)


def top_level_keys(path: Path) -> list[str]:
    if not path.exists():
        return []
    keys = []
    for line in path.read_text(encoding="cp1252", errors="ignore").splitlines():
        match = re.match(r"^([A-Za-z0-9_]+)\s*=", line)
        if match:
            keys.append(match.group(1))
    return list(dict.fromkeys(keys))


def top_level_keys_from_dir(path: Path) -> list[str]:
    keys = []
    if not path.exists():
        return keys
    for source in sorted(path.glob("*.txt")):
        keys.extend(top_level_keys(source))
    return list(dict.fromkeys(keys))


def write_map_text_files(
    base: Path,
    game_dir: Path,
    config: dict,
    land: list[Province],
    sea: list[Province],
    geometry: dict,
) -> None:
    map_dir = base / "map"
    span = config["map"]["grid_columns"]
    land_ids = [province.province_id for province in land]
    sea_ids = [province.province_id for province in sea]

    write_text(map_dir / "definition.csv", definition_csv(land, sea), encoding="cp1252")
    write_text(map_dir / "default.map", default_map(config, sea, game_dir))
    write_text(map_dir / "terrain.txt", terrain_txt(land, sea))
    write_text(map_dir / "positions.txt", positions_txt(config, land, sea))

    vanilla_map_dir = game_dir / "map"
    vanilla_continents = top_level_keys(vanilla_map_dir / "continent.txt")
    vanilla_areas = top_level_keys(vanilla_map_dir / "area.txt")
    vanilla_regions = top_level_keys(vanilla_map_dir / "region.txt")
    vanilla_superregions = top_level_keys(vanilla_map_dir / "superregion.txt")

    continents: dict[int, list[int]] = defaultdict(list)
    for province in land:
        continents[province.continent].append(province.province_id)
    continent_names = [f"hex_continent_{index + 1}" for index in range(len(continents))]
    continent_chunks = []
    for index in range(len(continents)):
        continent_chunks.append(
            f"{continent_names[index]} = {{\n" + space_join(sorted(continents[index])) + "\n}\n"
        )
    # NOTE: no empty vanilla stubs — empty areas/regions/continents are an
    # anomaly vanilla never ships (Aurora/Anbennar write only real entries).
    write_text(map_dir / "continent.txt", "\n".join(continent_chunks))

    area_defs: list[tuple[str, list[int]]] = []
    for continent_index in sorted(continents):
        provinces = [p for p in land if p.continent == continent_index]
        provinces.sort(key=lambda p: p.province_id)
        for row_index in range(span):
            ids = [p.province_id for p in provinces[row_index * span : (row_index + 1) * span]]
            area_defs.append((f"hex_c{continent_index + 1}_area_{row_index + 1}", ids))
    sea_area_size = 10
    sea_area_names = []
    for chunk_index in range(0, len(sea_ids), sea_area_size):
        ids = sea_ids[chunk_index : chunk_index + sea_area_size]
        name = f"hex_sea_area_{chunk_index // sea_area_size + 1}"
        sea_area_names.append(name)
        area_defs.append((name, ids))

    write_text(
        map_dir / "area.txt",
        "\n".join(f"{name} = {{\n" + space_join(ids) + "\n}" for name, ids in area_defs) + "\n",
    )

    region_chunks = []
    region_names = []
    for continent_index in sorted(continents):
        name = f"hex_region_{continent_index + 1}"
        region_names.append(name)
        areas = [f"hex_c{continent_index + 1}_area_{row + 1}" for row in range(span)]
        region_chunks.append(name + " = {\n\tareas = {\n" + "".join(f"\t\t{a}\n" for a in areas) + "\t}\n}\n")
    region_names.append("hex_sea_region")
    region_chunks.append(
        "hex_sea_region = {\n\tareas = {\n" + "".join(f"\t\t{a}\n" for a in sea_area_names) + "\t}\n}\n"
    )
    write_text(map_dir / "region.txt", "\n".join(region_chunks))

    write_text(
        map_dir / "superregion.txt",
        "hex_superregion = {\n"
        + "".join(f"\t{name}\n" for name in region_names if name != "hex_sea_region")
        + "}\n\nhex_sea_superregion = {\n\thex_sea_region\n}\n",
    )

    write_text(
        map_dir / "climate.txt",
        "tropical = {\n}\n\n"
        "arid = {\n}\n\n"
        "arctic = {\n}\n\n"
        "mild_winter = {\n"
        + space_join(land_ids)
        + "\n}\n\n"
        "normal_winter = {\n}\n\n"
        "severe_winter = {\n}\n\n"
        "impassable = {\n"
        + "\n}\n",
    )
    # The strait FX object (gfx/FX/strait.lua) is built from sea adjacencies;
    # with ZERO straits the renderer dereferences NULL at campaign start —
    # this is what the original "technical hex strait" hack was for.
    # Build one GEOMETRICALLY VALID strait: two coastal land hexes that are
    # not adjacent to each other but share a sea-hex neighbour.
    land_cells = {(p.row, p.column): p for p in land}

    def hex_neighbors(row: int, column: int):
        odd = column % 2
        return [(row - 1, column), (row + 1, column),
                (row - 1 + odd, column - 1), (row + odd, column - 1),
                (row - 1 + odd, column + 1), (row + odd, column + 1)]

    strait_line = ""
    for sea_prov in sea:
        land_neigh = [land_cells[c] for c in hex_neighbors(sea_prov.row, sea_prov.column) if c in land_cells]
        if len(land_neigh) < 2:
            continue
        for i in range(len(land_neigh)):
            for j in range(i + 1, len(land_neigh)):
                a, b = land_neigh[i], land_neigh[j]
                if (b.row, b.column) not in hex_neighbors(a.row, a.column):
                    strait_line = f"{a.province_id};{b.province_id};sea;{sea_prov.province_id};-1;-1;-1;-1;hex strait\n"
                    break
            if strait_line:
                break
        if strait_line:
            break
    write_text(
        map_dir / "adjacencies.csv",
        "From;To;Type;Through;start_x;start_y;stop_x;stop_y;Comment\n"
        + strait_line
        + "-1;-1;;-1;-1;-1;-1;-1;-1;\n",
    )
    write_text(map_dir / "provincegroup.txt", "# Hex Universalis has no province groups.\n")
    write_text(map_dir / "ambient_object.txt", "")
    write_text(map_dir / "trade_winds.txt", "# Hex Universalis has no trade winds.\n")

    seasons_src = vanilla_map_dir / "seasons.txt"
    if seasons_src.exists():
        shutil.copy2(seasons_src, map_dir / "seasons.txt")
    else:
        write_text(map_dir / "seasons.txt", "summer = {\n\tstart_date=00.06.01\n\tend_date=00.09.10\n}\n")

    # RNW data is expected by DLC code; lakes must be EMPTY: vanilla lake
    # meshes are hardcoded map coordinates and float above the hex world.
    src_random = vanilla_map_dir / "random"
    dst_random = map_dir / "random"
    if src_random.exists():
        if dst_random.exists():
            shutil.rmtree(dst_random)
        shutil.copytree(src_random, dst_random)
    lakes_dir = map_dir / "lakes"
    if lakes_dir.exists():
        shutil.rmtree(lakes_dir)
    lakes_dir.mkdir(parents=True, exist_ok=True)
    # water/lakes FX (pdxwater.lua + map/lakes) also needs at least one entry
    write_text(
        lakes_dir / "00_lakes.txt",
        "# Minimal lake mesh: the water FX object needs at least one entry.\n"
        "lake = {\n"
        "\ttriangle_strip = { 10 10 30 10 10 30 30 30 }\n"
        "\theight = 0\n"
        "}\n",
    )

    for canal_bmp in ("kiel_canal_river.bmp", "panama_canal_river.bmp", "suez_canal_river.bmp"):
        src = vanilla_map_dir / canal_bmp
        if src.exists():
            shutil.copy2(src, map_dir / canal_bmp)


# ---------------------------------------------------------------------------
# Trade nodes
# ---------------------------------------------------------------------------

def build_trade_network(
    config: dict,
    land: list[Province],
    sea: list[Province],
    geometry: dict,
) -> tuple[str, dict[str, str]]:
    height = geometry["height"]
    width = geometry["width"]

    continents: dict[int, list[Province]] = defaultdict(list)
    for province in land:
        continents[province.continent].append(province)

    continent_centers: dict[int, tuple[float, float]] = {}
    for continent_index, provinces in continents.items():
        continent_centers[continent_index] = (
            sum(p.center_x for p in provinces) / len(provinces),
            sum(p.center_y for p in provinces) / len(provinces),
        )
    map_center = (width / 2, height / 2)

    def nearest_sea(target: tuple[float, float], exclude: set[int]) -> Province:
        best = None
        best_distance = float("inf")
        for province in sea:
            if province.province_id in exclude:
                continue
            distance = (province.center_x - target[0]) ** 2 + (province.center_y - target[1]) ** 2
            if distance < best_distance:
                best_distance = distance
                best = province
        return best

    used: set[int] = set()
    sea_node_locations: dict[int, Province] = {}
    for continent_index in sorted(continents):
        center = continent_centers[continent_index]
        toward = (
            center[0] + (map_center[0] - center[0]) * 0.45,
            center[1] + (map_center[1] - center[1]) * 0.45,
        )
        location = nearest_sea(toward, used)
        used.add(location.province_id)
        sea_node_locations[continent_index] = location

    central_location = nearest_sea(map_center, used)
    used.add(central_location.province_id)

    anchors: list[tuple[str, tuple[float, float]]] = []
    for continent_index in sorted(continents):
        anchor = sea_node_locations[continent_index]
        anchors.append((f"hex_sea_node_{continent_index + 1}", (anchor.center_x, anchor.center_y)))
    anchors.append(("hex_central_node", (central_location.center_x, central_location.center_y)))

    sea_members: dict[str, list[int]] = {key: [] for key, _ in anchors}
    for province in sea:
        best_key = None
        best_distance = float("inf")
        for key, (ax, ay) in anchors:
            distance = (province.center_x - ax) ** 2 + (province.center_y - ay) ** 2
            if distance < best_distance:
                best_distance = distance
                best_key = key
        sea_members[best_key].append(province.province_id)

    for continent_index in sorted(continents):
        key = f"hex_sea_node_{continent_index + 1}"
        location_id = sea_node_locations[continent_index].province_id
        if location_id not in sea_members[key]:
            for members in sea_members.values():
                if location_id in members:
                    members.remove(location_id)
            sea_members[key].append(location_id)
    if central_location.province_id not in sea_members["hex_central_node"]:
        for members in sea_members.values():
            if central_location.province_id in members:
                members.remove(central_location.province_id)
        sea_members["hex_central_node"].append(central_location.province_id)

    def map_y(y: float) -> float:
        return height - y

    node_colors = [(196, 90, 60), (90, 160, 80), (80, 120, 200), (190, 170, 70), (150, 90, 170)]
    chunks: list[str] = []
    display_names: dict[str, str] = {}

    for continent_index in sorted(continents):
        provinces = continents[continent_index]
        capital = min(
            provinces,
            key=lambda p: (p.center_x - continent_centers[continent_index][0]) ** 2
            + (p.center_y - continent_centers[continent_index][1]) ** 2,
        )
        key = f"hex_land_node_{continent_index + 1}"
        display_names[key] = f"Continent {continent_index + 1} Trade"
        sea_key = f"hex_sea_node_{continent_index + 1}"
        anchor = sea_node_locations[continent_index]
        color = node_colors[continent_index % len(node_colors)]
        member_ids = sorted(p.province_id for p in provinces)
        chunks.append(
            f"{key} = {{\n"
            f"\tlocation = {capital.province_id}\n"
            "\tinland = yes\n"
            f"\tcolor = {{ {color[0]} {color[1]} {color[2]} }}\n"
            "\tmembers = {\n" + space_join(member_ids, indent="\t\t") + "\n\t}\n"
            "\toutgoing = {\n"
            f"\t\tname = \"{sea_key}\"\n"
            f"\t\tpath = {{ {anchor.province_id} }}\n"
            f"\t\tcontrol = {{ {capital.center_x:.1f} {map_y(capital.center_y):.1f} {anchor.center_x:.1f} {map_y(anchor.center_y):.1f} }}\n"
            "\t}\n"
            "}\n"
        )

    for continent_index in sorted(continents):
        key = f"hex_sea_node_{continent_index + 1}"
        display_names[key] = f"Sea Lane {continent_index + 1}"
        anchor = sea_node_locations[continent_index]
        color = node_colors[(continent_index + 1) % len(node_colors)]
        chunks.append(
            f"{key} = {{\n"
            f"\tlocation = {anchor.province_id}\n"
            f"\tcolor = {{ {color[0]} {color[1]} {color[2]} }}\n"
            "\tmembers = {\n" + space_join(sorted(sea_members[key]), indent="\t\t") + "\n\t}\n"
            "\toutgoing = {\n"
            "\t\tname = \"hex_central_node\"\n"
            f"\t\tpath = {{ {central_location.province_id} }}\n"
            f"\t\tcontrol = {{ {anchor.center_x:.1f} {map_y(anchor.center_y):.1f} {central_location.center_x:.1f} {map_y(central_location.center_y):.1f} }}\n"
            "\t}\n"
            "}\n"
        )

    display_names["hex_central_node"] = "The Central Basin"
    chunks.append(
        "hex_central_node = {\n"
        f"\tlocation = {central_location.province_id}\n"
        "\tcolor = { 220 180 90 }\n"
        "\tmembers = {\n" + space_join(sorted(sea_members["hex_central_node"]), indent="\t\t") + "\n\t}\n"
        "}\n"
    )

    return "\n".join(chunks), display_names


# ---------------------------------------------------------------------------
# Countries, ideas, history, common
# ---------------------------------------------------------------------------

def country_file_name(country: Country) -> str:
    safe = re.sub(r"[^A-Za-z0-9 _-]", "", country.name)
    return f"{country.tag} - {safe}.txt"


def write_history(base: Path, config: dict, land: list[Province], countries: list[Country], rng: random.Random) -> None:
    start_date = config.get("start_date", "1444.11.11")

    # Centers of trade: pick N provinces per continent to be trade hubs, the
    # rest get none (a plain hex has no innate trade bonus).
    cot_per_continent = config["countries"].get("centers_of_trade_per_continent", 2)
    by_continent: dict[int, list[Province]] = defaultdict(list)
    for province in land:
        by_continent[province.continent].append(province)
    cot_ids: set[int] = set()
    for continent_index, provinces in by_continent.items():
        for hub in rng.sample(provinces, min(cot_per_continent, len(provinces))):
            cot_ids.add(hub.province_id)

    by_tag = {country.tag: country for country in countries}
    for province in land:
        country = by_tag[province.country]
        trade_good = rng.choice(TRADE_GOODS)
        cot_line = "\ncenter_of_trade = 1" if province.province_id in cot_ids else ""
        # Ownership goes in a DATED block at the start date: undated history is
        # the "dawn of history" (1.1.1) state, so with a year-0 start provinces
        # would be unowned (countries invisible on the map). Dating it to the
        # start date makes owners apply exactly at game start for any start date.
        content = f"""#{province.province_id} - {province.name}

culture = {country.culture}
religion = {country.religion}
hre = no
base_tax = {rng.randint(3, 6)}
base_production = {rng.randint(3, 6)}
base_manpower = {rng.randint(2, 5)}
trade_goods = {trade_good}
capital = "{province.name}"
is_city = yes
discovered_by = western{cot_line}

{start_date} = {{
\towner = {province.country}
\tcontroller = {province.country}
\tadd_core = {province.country}
}}
"""
        filename = f"{province.province_id} - {province.name}.txt"
        write_text(base / "history" / "provinces" / filename, content)

    for country in countries:
        content = f"""government = monarchy
add_government_reform = autocracy_reform
government_rank = 1
technology_group = western
religion = {country.religion}
primary_culture = {country.culture}
capital = {country.capital_id}

{start_date} = {{
\tmonarch = {{
\t\tname = "{country.name.split()[0]} I"
\t\tdynasty = "of {country.name}"
\t\tadm = {country.monarch_adm}
\t\tdip = {country.monarch_dip}
\t\tmil = {country.monarch_mil}
\t}}
}}
"""
        write_text(base / "history" / "countries" / country_file_name(country), content)

    for directory in ("history/advisors", "history/wars", "history/diplomacy", "missions", "events",
                      "common/estates", "common/estate_agendas", "common/estate_privileges",
                      "common/estates_preload", "common/imperial_reforms",
                      "common/new_diplomatic_actions", "common/on_actions",
                      ):
        (base / directory).mkdir(parents=True, exist_ok=True)


def country_definition(country: Country) -> str:
    first = country.name.split()[0]
    return f"""# Generated hex country {country.tag} ({country.name})

graphical_culture = westerngfx

color = {{ {country.color[0]} {country.color[1]} {country.color[2]} }}
revolutionary_colors = {{ 20 20 20 }}

historical_idea_groups = {{
\tdefensive_ideas
\teconomic_ideas
\ttrade_ideas
\tadministrative_ideas
\tquality_ideas
\tdiplomatic_ideas
\tinnovativeness_ideas
\toffensive_ideas
}}

historical_units = {{
\twestern_medieval_infantry
\twestern_medieval_knights
\twestern_men_at_arms
\twestern_longbow
}}

monarch_names = {{
\t"{first} #0" = 100
\t"Cartographer #0" = 40
\t"Surveyor #0" = 30
\t"Meridian #0" = 20
\t"Vertex #0" = 20
\t"Atlas #0" = 20
\t"Compass #0" = 10
\t"Radius #0" = 10
\t"Plotter #0" = 10
\t"Gridmaker #0" = 10
}}

leader_names = {{
\tGridmaker Hexbinder Cartline Surveyor Axial Meridian Compass Plotter Radius Vertex Atlas
}}

ship_names = {{
\t"{country.name} Pride" "Grid Runner" "Axial Star" "Cartographer" "Meridian" "Radius" "Vertex" "Compass" "Atlas" "Flat Top" "Sea Lane" "Basin Queen"
}}

army_names = {{
\t"Host of $PROVINCE$"
}}

fleet_names = {{
\t"Fleet of {country.name}" "Basin Squadron" "Lane Patrol"
}}
"""


def format_idea_value(value: float, decimals: int) -> str:
    if decimals == 0:
        return str(int(round(value)))
    return f"{value:.{decimals}f}"


@dataclass(frozen=True)
class IdeaModifier:
    name: str          # modifier key, e.g. "global_tax_modifier"
    per_level: float   # value added per level
    decimals: int      # formatting decimals for the value
    costs: tuple       # cost at level 1..max_level (index 0 = level 1)

    @property
    def max_level(self) -> int:
        return len(self.costs)


def load_custom_idea_costs(game_dir: Path) -> list[IdeaModifier]:
    """Parse common/custom_ideas — the nation-designer price list — so we can
    build point-budgeted national ideas (every country worth the same points,
    exactly like custom nations)."""
    meta = {"category", "default", "max_level", "chance", "mechanic", "trigger",
            "ai_will_do", "modifier", "factor", "always"}
    src_dir = game_dir / "common" / "custom_ideas"
    modifiers: dict[str, IdeaModifier] = {}
    for source in sorted(src_dir.glob("*.txt")):
        text = re.sub(r"#.*", "", source.read_text(encoding="latin-1"))
        # top-level custom idea entries: `custom_idea_x = { ... }`
        for m in re.finditer(r"([A-Za-z0-9_]+)\s*=\s*\{", text):
            name = m.group(1)
            if not name.startswith("custom_idea"):
                continue
            # balanced-brace body
            depth = 1
            i = m.end()
            while i < len(text) and depth:
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                i += 1
            body = text[m.end():i - 1]
            # strip nested blocks (chance {...}) so we only read scalar lines
            flat = re.sub(r"[A-Za-z0-9_]+\s*=\s*\{[^{}]*\}", "", body)
            scalars = dict(re.findall(r"([A-Za-z0-9_]+)\s*=\s*(-?\d+(?:\.\d+)?)", flat))
            # the modifier line is the first scalar whose key isn't meta/cost
            mod_key = None
            for key, val in scalars.items():
                if key in meta or key.startswith("level_cost"):
                    continue
                mod_key = key
                mod_val = val
                break
            if mod_key is None or mod_key in modifiers:
                continue
            per_level = float(mod_val)
            decimals = len(mod_val.split(".")[1]) if "." in mod_val else 0
            max_level = int(float(scalars.get("max_level", "4")))
            costs = []
            for level in range(1, max_level + 1):
                if level == 1:
                    c = scalars.get("default") or scalars.get("level_cost_1")
                else:
                    c = scalars.get(f"level_cost_{level}")
                if c is None:
                    c = round(level * level * 0.4)  # vanilla default formula
                costs.append(int(round(float(c))))
            modifiers[mod_key] = IdeaModifier(mod_key, per_level, decimals, tuple(costs))
    return list(modifiers.values())


def copy_safe_vanilla_ideas(base: Path, game_dir: Path) -> None:
    """common/ideas is replace_path'ed: keep only basic idea groups and the
    default fallback so no vanilla national/group idea set (germanic etc.)
    can outrank our per-tag random sets."""
    for filename in ("00_basic_ideas.txt", "zzz_default_idea.txt", "zzzz_compatibility.txt"):
        source = game_dir / "common" / "ideas" / filename
        if source.exists():
            shutil.copy2(source, base / "common" / "ideas" / filename)


def budgeted_idea_set(pool: list[IdeaModifier], budget: int, rng: random.Random) -> list[tuple[str, str]]:
    """Pick 10 distinct modifiers and raise their levels until the total
    nation-designer cost is as close to `budget` as possible (never over).
    Returns 10 (modifier_name, formatted_value) pairs."""
    chosen = rng.sample(pool, 10)
    levels = [1] * 10
    total = sum(mod.costs[0] for mod in chosen)
    # greedily upgrade random affordable slots until nothing else fits
    while True:
        candidates = [
            i for i, mod in enumerate(chosen)
            if levels[i] < mod.max_level
            and total + (mod.costs[levels[i]] - mod.costs[levels[i] - 1]) <= budget
        ]
        if not candidates:
            break
        i = rng.choice(candidates)
        total += chosen[i].costs[levels[i]] - chosen[i].costs[levels[i] - 1]
        levels[i] += 1
    result = []
    for mod, level in zip(chosen, levels):
        value = mod.per_level * level
        result.append((mod.name, format_idea_value(value, mod.decimals)))
    return result


def write_random_ideas(base: Path, game_dir: Path, config: dict, countries: list[Country], rng: random.Random) -> list[str]:
    pool = load_custom_idea_costs(game_dir)
    if len(pool) < 10:
        raise RuntimeError(f"Only {len(pool)} custom idea modifiers parsed — need >= 10")
    budget = int(config["countries"].get("idea_points", 150))

    chunks = []
    loc_lines: list[str] = []
    for country in countries:
        picks = budgeted_idea_set(pool, budget, rng)
        start_mods = picks[0:2]       # traditions (always active)
        ideas = picks[2:9]            # the 7 unlockable ideas
        bonus_mods = picks[9:10]      # ambition (all 7 unlocked)

        block = [f"{country.tag}_ideas = {{"]
        block.append("\tstart = {")
        for name, value in start_mods:
            block.append(f"\t\t{name} = {value}")
        block.append("\t}")
        block.append("\tbonus = {")
        for name, value in bonus_mods:
            block.append(f"\t\t{name} = {value}")
        block.append("\t}")
        block.append("\ttrigger = {")
        block.append(f"\t\ttag = {country.tag}")
        block.append("\t}")
        block.append("\tfree = yes")
        for index, (name, value) in enumerate(ideas):
            key = f"{country.tag}_idea_{index + 1}"
            block.append(f"\t{key} = {{")
            block.append(f"\t\t{name} = {value}")
            block.append("\t}")
            pretty = name.replace("custom_idea_", "").replace("_", " ").title()
            loc_lines.append(f'{key}:0 "{country.name} Doctrine {index + 1}"')
            loc_lines.append(f'{key}_desc:0 "{pretty}."')
        block.append("}")
        chunks.append("\n".join(block))

    write_text(base / "common" / "ideas" / "10_hex_random_ideas.txt", "\n\n".join(chunks) + "\n")
    return loc_lines


def dummy_colonial_region(name: str, province_id: int) -> str:
    # provinces list must never be empty — vanilla scripts reference these
    # regions by name and the game NULL-crashes resolving an empty list.
    return f"""{name} = {{
\tcolor = {{ 96 96 96 }}
\ttax_income = 0
\tnative_size = 0
\tnative_ferocity = 0
\tnative_hostileness = 0
\ttrade_goods = {{
\t\tgrain = 1
\t}}
\tculture = {{
\t\tenglish = 1
\t}}
\treligion = {{
\t\tcatholic = 1
\t}}
\tprovinces = {{
\t\t{province_id}
\t}}
}}
"""


def dummy_province_triggered_modifier(name: str) -> str:
    return f"""{name} = {{
\tpotential = {{
\t\talways = yes
\t}}
\ttrigger = {{
\t\talways = no
\t}}
\ton_activation = {{
\t}}
\ton_deactivation = {{
\t}}
}}
"""


def dummy_great_project(name: str, province_id: int) -> str:
    def tier_block(tier_name: str) -> str:
        return (
            f"\t{tier_name} = {{\n"
            "\t\tupgrade_time = {\n"
            "\t\t\tmonths = 0\n"
            "\t\t}\n"
            "\t\tcost_to_upgrade = {\n"
            "\t\t\tfactor = 0\n"
            "\t\t}\n"
            "\t\tprovince_modifiers = {\n"
            "\t\t}\n"
            "\t\tarea_modifier = {\n"
            "\t\t}\n"
            "\t\tcountry_modifiers = {\n"
            "\t\t}\n"
            "\t\ton_upgraded = {\n"
            "\t\t}\n"
            "\t}\n"
        )

    tiers = "".join(tier_block(f"tier_{index}") for index in range(4))
    return f"""{name} = {{
\tstart = {province_id}
\tdate = 9999.1.1
\ttime = {{
\t\tmonths = 1
\t}}
\tbuild_cost = 0
\tcan_be_moved = no
\tstarting_tier = 0
\ttype = monument
\tbuild_trigger = {{
\t\talways = no
\t}}
\tcan_use_modifiers_trigger = {{
\t\talways = no
\t}}
\tcan_upgrade_trigger = {{
\t\talways = no
\t}}
\tkeep_trigger = {{
\t\talways = yes
\t}}
{tiers}}}
"""


def institutions_txt() -> str:
    def institution(name: str, starting: bool) -> str:
        history = "always = yes" if starting else "always = no"
        return f"""{name} = {{
\tbonus = {{
\t}}
\thistory = {{
\t\t{history}
\t}}
\tcan_embrace = {{
\t\talways = yes
\t}}
\tembracement_speed = {{
\t\tmodifier = {{
\t\t\tfactor = 1
\t\t\tscale = yes
\t\t\talways = yes
\t\t}}
\t}}
\tai_will_do = {{
\t\tfactor = 1
\t}}
}}
"""

    return (
        "# Hex Universalis keeps the vanilla institution keys but removes old-map province references.\n\n"
        + institution("feudalism", True)
        + institution("renaissance", False)
        + institution("new_world_i", False)
        + institution("printing_press", False)
        + institution("global_trade", False)
        + institution("manufactories", False)
        + institution("enlightenment", False)
        + institution("industrialization", False)
    )


def write_defines_override(base: Path, game_dir: Path, sea: list[Province], config: dict) -> None:
    """Full copy of vanilla defines.lua with CIRCUMNAVIGATION_PROVINCE_1..6
    remapped to sea hexes that exist on this map. Vanilla hardcodes old-map
    province ids (1398..1697) and dereferences them at campaign start -> NULL
    crash. Anbennar does exactly the same override. Also sets the game
    START_DATE / END_DATE."""
    source = game_dir / "common" / "defines.lua"
    if not source.exists():
        return
    text = source.read_text(encoding="latin-1")
    # six spread-out sea provinces (corners + edges of the sea list)
    picks = [sea[0], sea[len(sea) // 5], sea[2 * len(sea) // 5], sea[3 * len(sea) // 5], sea[4 * len(sea) // 5], sea[-1]]
    for index, province in enumerate(picks, start=1):
        text, n = re.subn(
            rf"(CIRCUMNAVIGATION_PROVINCE_{index}\s*=\s*)\d+",
            rf"\g<1>{province.province_id}",
            text,
            count=1,
        )
        if n != 1:
            raise RuntimeError(f"CIRCUMNAVIGATION_PROVINCE_{index} not found in vanilla defines.lua")
    start_date = config.get("start_date", "1444.11.11")
    end_date = config.get("end_date", "1821.1.2")
    text = re.sub(r'(START_DATE\s*=\s*)"[^"]*"', rf'\g<1>"{start_date}"', text, count=1)
    text = re.sub(r'(END_DATE\s*=\s*)"[^"]*"', rf'\g<1>"{end_date}"', text, count=1)
    write_text(base / "common" / "defines.lua", text, encoding="latin-1")


def write_ages_override(base: Path, game_dir: Path, config: dict) -> None:
    """The game requires an active AGE at the start date. Vanilla's first age
    (age_of_discovery) starts in 1400; with a year-0 start no age would be
    active. Copy the vanilla ages and shift the first age's start to the
    start year (same-name override — common/ages is not replace_path'ed)."""
    source_dir = game_dir / "common" / "ages"
    if not source_dir.exists():
        return
    start_year = int(config.get("start_date", "1444.11.11").split(".")[0])
    for source in source_dir.glob("*.txt"):
        text = source.read_text(encoding="latin-1")
        # lower the earliest 'start = <year>' to the game start year so an age
        # is always active from turn one
        text = re.sub(r"(start\s*=\s*)1400\b", rf"\g<1>{start_year}", text, count=1)
        write_text(base / "common" / "ages" / source.name, text, encoding="latin-1")


def write_triggered_modifier_stubs(base: Path, game_dir: Path) -> None:
    """Vanilla triggered modifiers (east_indian_trade_route etc.) are evaluated
    per-country at campaign start and reference old-map provinces -> crash."""
    names = top_level_keys_from_dir(game_dir / "common" / "triggered_modifiers")
    stub = "%s = {\n\tpotential = {\n\t\talways = no\n\t}\n\ttrigger = {\n\t\talways = no\n\t}\n}\n"
    content = (
        "# Vanilla triggered modifiers reference old-map provinces and are\n"
        "# evaluated at campaign start. Stubbed out.\n\n"
        + "\n".join(stub % n for n in names)
    )
    write_text(base / "common" / "triggered_modifiers" / "00_triggered_modifiers.txt", content)


def write_tradegoods_override(base: Path, game_dir: Path, max_id: int) -> None:
    """Vanilla tradegoods latent-resource triggers reference old-map provinces
    (coal spawn checks). Copy with dead ids clamped to 1."""
    source = game_dir / "common" / "tradegoods" / "00_tradegoods.txt"
    if not source.exists():
        return
    text = source.read_text(encoding="latin-1")
    text = re.sub(r"(province_id\s*=\s*)(\d+)", lambda m: m.group(1) + (m.group(2) if int(m.group(2)) <= max_id else "1"), text)
    write_text(base / "common" / "tradegoods" / "00_tradegoods.txt", text, encoding="latin-1")


HEX_REBELS = '# Sanitised engine-required rebel types: no event/disaster/flag lookups.\n\nanti_tax_rebels = {\n\tcolor = { 40 140 210 }\n\n\tarea = nation\n\tgovernment = any\n\tdefection = none\n\tindependence = none\n\tdefect_delay = 120\n\tgfx_type = culture_province\n\tunit_transfer = no\n\twill_relocate = yes\n\n\tresilient = no\n\treinforcing = no\n\tgeneral = no\n\tsmart = no\n\n\tartillery = 0.0\n\tinfantry = 0.8\n\tcavalry = 0.2\n\tmorale = 0.8\n\n\thandle_action_negotiate = yes\n\thandle_action_stability = yes\n\thandle_action_build_core = yes\n\thandle_action_send_missionary = yes\n\n\tspawn_chance = {\n\t\tfactor = 2\n\t}\n\n\tmovement_evaluation = {\n\t\tfactor = 1\n\t\tmodifier = {\n\t\t\tfactor = 0.1\n\t\t\tunits_in_province = 1\n\t\t}\n\t\tmodifier = {\n\t\t\tfactor = 1.5\n\t\t\tunrest = 2\n\t\t}\n\t}\n\n\tsiege_won_trigger = {\n\t\talways = yes\n\t}\n\tsiege_won_effect = {\n\t\tadd_local_autonomy = 10\n\t}\n\n\tcan_negotiate_trigger = {\n\t\talways = yes\n\t}\n\tcan_enforce_trigger = {\n\t\talways = yes\n\t}\n\n\tdemands_description = "anti_tax_rebels_demand"\n\n\tdemands_enforced_effect = {\n\t\tadd_prestige = -20\n\t}\n}\n\nnationalist_rebels = {\n\tcolor = { 60 180 60 }\n\n\tarea = nation\n\tgovernment = any\n\tdefection = none\n\tindependence = none\n\tdefect_delay = 120\n\tgfx_type = culture_province\n\tunit_transfer = no\n\twill_relocate = yes\n\n\tresilient = yes\n\treinforcing = yes\n\tgeneral = yes\n\tsmart = yes\n\n\tartillery = 0.0\n\tinfantry = 0.8\n\tcavalry = 0.2\n\tmorale = 1.0\n\n\thandle_action_negotiate = yes\n\thandle_action_stability = yes\n\thandle_action_build_core = yes\n\thandle_action_send_missionary = yes\n\n\tspawn_chance = {\n\t\tfactor = 1\n\t}\n\n\tmovement_evaluation = {\n\t\tfactor = 1\n\t\tmodifier = {\n\t\t\tfactor = 0.1\n\t\t\tunits_in_province = 1\n\t\t}\n\t\tmodifier = {\n\t\t\tfactor = 1.5\n\t\t\tunrest = 2\n\t\t}\n\t}\n\n\tsiege_won_trigger = {\n\t\talways = yes\n\t}\n\tsiege_won_effect = {\n\t\tadd_local_autonomy = 10\n\t}\n\n\tcan_negotiate_trigger = {\n\t\talways = yes\n\t}\n\tcan_enforce_trigger = {\n\t\talways = yes\n\t}\n\n\tdemands_description = "nationalist_rebels_demand"\n\n\tdemands_enforced_effect = {\n\t\tadd_prestige = -20\n\t}\n}\n\npretender_rebels = {\n\tcolor = { 180 60 60 }\n\n\tarea = nation\n\tgovernment = monarchy\n\tdefection = none\n\tindependence = none\n\tdefect_delay = 120\n\tgfx_type = culture_province\n\tunit_transfer = no\n\twill_relocate = yes\n\n\tresilient = yes\n\treinforcing = yes\n\tgeneral = yes\n\tsmart = yes\n\n\tartillery = 0.0\n\tinfantry = 0.8\n\tcavalry = 0.2\n\tmorale = 1.1\n\n\thandle_action_negotiate = yes\n\thandle_action_stability = yes\n\thandle_action_build_core = yes\n\thandle_action_send_missionary = yes\n\n\tspawn_chance = {\n\t\tfactor = 1\n\t}\n\n\tmovement_evaluation = {\n\t\tfactor = 1\n\t\tmodifier = {\n\t\t\tfactor = 0.1\n\t\t\tunits_in_province = 1\n\t\t}\n\t\tmodifier = {\n\t\t\tfactor = 1.5\n\t\t\tunrest = 2\n\t\t}\n\t}\n\n\tsiege_won_trigger = {\n\t\talways = yes\n\t}\n\tsiege_won_effect = {\n\t\tadd_local_autonomy = 10\n\t}\n\n\tcan_negotiate_trigger = {\n\t\talways = yes\n\t}\n\tcan_enforce_trigger = {\n\t\talways = yes\n\t}\n\n\tdemands_description = "pretender_rebels_demand"\n\n\tdemands_enforced_effect = {\n\t\tadd_prestige = -20\n\t}\n}\n\nnoble_rebels = {\n\tcolor = { 150 120 40 }\n\n\tarea = nation\n\tgovernment = monarchy\n\tdefection = none\n\tindependence = none\n\tdefect_delay = 120\n\tgfx_type = culture_province\n\tunit_transfer = no\n\twill_relocate = yes\n\n\tresilient = no\n\treinforcing = yes\n\tgeneral = yes\n\tsmart = yes\n\n\tartillery = 0.0\n\tinfantry = 0.8\n\tcavalry = 0.2\n\tmorale = 1.0\n\n\thandle_action_negotiate = yes\n\thandle_action_stability = yes\n\thandle_action_build_core = yes\n\thandle_action_send_missionary = yes\n\n\tspawn_chance = {\n\t\tfactor = 1\n\t}\n\n\tmovement_evaluation = {\n\t\tfactor = 1\n\t\tmodifier = {\n\t\t\tfactor = 0.1\n\t\t\tunits_in_province = 1\n\t\t}\n\t\tmodifier = {\n\t\t\tfactor = 1.5\n\t\t\tunrest = 2\n\t\t}\n\t}\n\n\tsiege_won_trigger = {\n\t\talways = yes\n\t}\n\tsiege_won_effect = {\n\t\tadd_local_autonomy = 10\n\t}\n\n\tcan_negotiate_trigger = {\n\t\talways = yes\n\t}\n\tcan_enforce_trigger = {\n\t\talways = yes\n\t}\n\n\tdemands_description = "noble_rebels_demand"\n\n\tdemands_enforced_effect = {\n\t\tadd_prestige = -20\n\t}\n}\n\nparticularist_rebels = {\n\tcolor = { 120 60 160 }\n\n\tarea = nation\n\tgovernment = any\n\tdefection = none\n\tindependence = none\n\tdefect_delay = 120\n\tgfx_type = culture_province\n\tunit_transfer = no\n\twill_relocate = yes\n\n\tresilient = no\n\treinforcing = yes\n\tgeneral = yes\n\tsmart = yes\n\n\tartillery = 0.0\n\tinfantry = 0.8\n\tcavalry = 0.2\n\tmorale = 0.9\n\n\thandle_action_negotiate = yes\n\thandle_action_stability = yes\n\thandle_action_build_core = yes\n\thandle_action_send_missionary = yes\n\n\tspawn_chance = {\n\t\tfactor = 1\n\t}\n\n\tmovement_evaluation = {\n\t\tfactor = 1\n\t\tmodifier = {\n\t\t\tfactor = 0.1\n\t\t\tunits_in_province = 1\n\t\t}\n\t\tmodifier = {\n\t\t\tfactor = 1.5\n\t\t\tunrest = 2\n\t\t}\n\t}\n\n\tsiege_won_trigger = {\n\t\talways = yes\n\t}\n\tsiege_won_effect = {\n\t\tadd_local_autonomy = 10\n\t}\n\n\tcan_negotiate_trigger = {\n\t\talways = yes\n\t}\n\tcan_enforce_trigger = {\n\t\talways = yes\n\t}\n\n\tdemands_description = "particularist_rebels_demand"\n\n\tdemands_enforced_effect = {\n\t\tadd_prestige = -20\n\t}\n}\n'


def write_rebel_types(base: Path) -> None:
    """Engine requires the five base rebel types; vanilla ones lookup events
    and disasters we removed -> NULL at campaign start. Sanitised versions."""
    target = base / "common" / "rebel_types"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True, exist_ok=True)
    write_text(target / "00_hex_rebels.txt", HEX_REBELS)


def sanitize_vanilla_dir(base: Path, game_dir: Path, rel_dir: str, max_id: int,
                         clamp_ids: bool = True, strip_events: bool = True,
                         filter_id_lines: bool = False) -> None:
    """Copy a vanilla common dir, neutralising references our tiny map killed:
    - clamp province ids > max_id to 1 (owns/province_id/provinces lists);
    - replace country_event/province_event calls with a no-op (events removed);
    - optionally drop bare `<id> = "Name"` lines with dead ids (province_names).
    Registries must EXIST; deleting them turns every by-name reference in
    surviving vanilla scripts into a NULL crash at campaign start."""
    src = game_dir / rel_dir
    dst = base / rel_dir
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True, exist_ok=True)
    if not src.exists():
        return
    for source in src.glob("*.txt"):
        text = source.read_text(encoding="latin-1")
        if clamp_ids:
            def clamp(m):
                return m.group(1) + (m.group(2) if int(m.group(2)) <= max_id else "1")
            text = re.sub(r"((?:province_id|owns|owns_core_province|controls|capital|original_capital|set_capital|add_claim|add_core|add_permanent_claim|discover_province|remove_claim)\s*=\s*)(\d+)", clamp, text)
            text = re.sub(r"(provinces\s*=\s*\{)([^}]*)(\})",
                          lambda m: m.group(1) + re.sub(r"(\d+)", lambda n: n.group(1) if int(n.group(1)) <= max_id else "", m.group(2)) + m.group(3),
                          text)
        if strip_events:
            text = re.sub(r"(?:country_event|province_event)\s*=\s*\{[^{}]*\}", "add_prestige = 0", text)
        if filter_id_lines:
            kept = []
            for line in text.splitlines():
                m = re.match(r"\s*(\d+)\s*=", line)
                if m and int(m.group(1)) > max_id:
                    continue
                kept.append(line)
            text = "\n".join(kept)
        write_text(dst / source.name, text, encoding="latin-1")


def write_achievements_stub(base: Path) -> None:
    # vanilla achievements compile old-map triggers at session start
    write_text(base / "common" / "achievements.txt", "# no achievements on the hex map\n")


def write_natives_stub(base: Path, game_dir: Path) -> None:
    source = game_dir / "common" / "natives" / "00_natives.txt"
    if not source.exists():
        write_text(base / "common" / "natives" / "00_natives.txt", "")
        return
    text = source.read_text(encoding="cp1252", errors="ignore")
    text = re.sub(r"provinces\s*=\s*\{[^}]*\}", "provinces = {\n\t}", text)
    write_text(base / "common" / "natives" / "00_natives.txt", text, encoding="cp1252")


def write_religion_override(base: Path, game_dir: Path, land: list[Province]) -> None:
    source = game_dir / "common" / "religions" / "00_religion.txt"
    if not source.exists():
        return
    text = source.read_text(encoding="cp1252", errors="ignore")
    max_id = max(province.province_id for province in land)
    valid_pool = [province.province_id for province in land]
    replacement_index = 0

    def replace_sites(match: re.Match) -> str:
        nonlocal replacement_index
        ids = [int(x) for x in re.findall(r"\d+", match.group(0))]
        if all(i <= max_id for i in ids):
            return match.group(0)
        start = (replacement_index * 5) % max(1, len(valid_pool) - 5)
        replacement_index += 1
        picked = valid_pool[start : start + 5]
        return "holy_sites = { " + " ".join(str(i) for i in picked) + " }"

    text = re.sub(r"holy_sites\s*=\s*\{[^}]*\}", replace_sites, text)
    write_text(base / "common" / "religions" / "00_religion.txt", text, encoding="cp1252")


def copy_special_country_files(base: Path, game_dir: Path) -> None:
    for filename in ("Rebels.txt", "Pirates.txt", "Natives.txt", "Papal.txt"):
        source = game_dir / "common" / "countries" / filename
        if source.exists():
            shutil.copy2(source, base / "common" / "countries" / filename)

    for filename in ("REB - Rebel Scum.txt", "PIR - Pirates.txt", "NAT - Natives.txt"):
        source = game_dir / "history" / "countries" / filename
        if source.exists():
            shutil.copy2(source, base / "history" / "countries" / filename)

    # PAP must exist for the catholic curia; landless minimal history
    write_text(
        base / "history" / "countries" / "PAP - Papal.txt",
        "government = theocracy\ngovernment_rank = 1\ntechnology_group = western\n"
        "religion = catholic\nprimary_culture = english\ncapital = 1\n",
    )


def write_common_files(
    base: Path,
    game_dir: Path,
    config: dict,
    land: list[Province],
    countries: list[Country],
    tradenodes_text: str,
) -> None:
    land_ids = [province.province_id for province in land]

    write_text(base / "common" / "institutions" / "00_Core.txt", institutions_txt())

    # Same-name override of vanilla 00_countries.txt: kills all ~970 vanilla
    # tags (zombie countries without history crash campaign start), keeping
    # only the special tags the engine expects — the Anbennar pattern.
    write_text(
        base / "common" / "country_tags" / "00_countries.txt",
        "# Special countries..\n"
        'REB = "countries/Rebels.txt"\n'
        'PIR = "countries/Pirates.txt"\n'
        'NAT = "countries/Natives.txt"\n'
        'PAP = "countries/Papal.txt"\n',
    )
    tags_lines = [f'{country.tag} = "countries/{country_file_name(country)}"' for country in countries]
    write_text(base / "common" / "country_tags" / "01_hex_countries.txt", "\n".join(tags_lines) + "\n")

    for country in countries:
        write_text(base / "common" / "countries" / country_file_name(country), country_definition(country))

    bookmark_countries = "\n".join(f"\tcountry = {country.tag}" for country in countries)
    write_text(
        base / "common" / "bookmarks" / "00_hex_bookmarks.txt",
        f"""bookmark = {{
\tname = "HEX_BOOKMARK_NAME"
\tdesc = "HEX_BOOKMARK_DESC"
\tdate = {config.get("start_date", "1444.11.11")}
\tcenter = {countries[0].capital_id}
\tdefault = yes

{bookmark_countries}
\teasy_country = {countries[0].tag}
}}
""",
    )

    write_text(base / "common" / "tradenodes" / "00_tradenodes.txt", tradenodes_text)

    colonial_region_names = top_level_keys_from_dir(game_dir / "common" / "colonial_regions")
    write_text(
        base / "common" / "colonial_regions" / "00_hex_colonial_regions.txt",
        "# Vanilla compatibility stubs. provinces lists must stay non-empty (crash fix).\n\n"
        + "\n".join(
            dummy_colonial_region(name, land_ids[index % len(land_ids)])
            for index, name in enumerate(colonial_region_names)
        ),
    )
    write_text(base / "common" / "trade_companies" / "00_hex_trade_companies.txt", "# No trade companies on the hex map.\n")

    province_modifier_names = top_level_keys_from_dir(game_dir / "common" / "province_triggered_modifiers")
    write_text(
        base / "common" / "province_triggered_modifiers" / "00_hex_province_triggered_modifiers.txt",
        "# Vanilla compatibility stubs for script compilation on the hex map.\n\n"
        + "\n".join(dummy_province_triggered_modifier(name) for name in province_modifier_names),
    )

    write_text(
        base / "common" / "mercenary_companies" / "00_hex_mercenary_companies.txt",
        """merc__local_free_company = {
\tregiments_per_development = 0.025
\tcavalry_weight = 0.1
\tartillery_weight = 0.1
\tcavalry_cap = 2
\tcost_modifier = 0.75
\ttrigger = {
\t\tis_allowed_to_recruit_mercenaries = yes
\t}
}

merc__local_small_company = {
\tregiments_per_development = 0.05
\tcavalry_weight = 0.1
\tartillery_weight = 0.1
\tcavalry_cap = 2
\tcost_modifier = 0.5
\ttrigger = {
\t\tis_allowed_to_recruit_mercenaries = yes
\t}
}
""",
    )

    great_project_names = top_level_keys_from_dir(game_dir / "common" / "great_projects")
    write_text(
        base / "common" / "great_projects" / "00_hex_great_projects.txt",
        "# Vanilla compatibility stubs for script compilation on the hex map.\n\n"
        + "\n".join(
            dummy_great_project(name, land_ids[index % len(land_ids)])
            for index, name in enumerate(great_project_names)
        ),
    )

    write_natives_stub(base, game_dir)
    write_religion_override(base, game_dir, land)


def write_decisions(base: Path) -> None:
    write_text(
        base / "decisions" / "00_hex_decisions.txt",
        """country_decisions = {
\thex_startup_probe = {
\t\tpotential = {
\t\t\talways = no
\t\t}
\t\tallow = {
\t\t\talways = no
\t\t}
\t\teffect = {
\t\t\tadd_prestige = 0
\t\t}
\t\tai_will_do = {
\t\t\tfactor = 0
\t\t}
\t}
}
""",
    )


def localisation_body(
    config: dict,
    land: list[Province],
    sea: list[Province],
    countries: list[Country],
    node_names: dict[str, str],
    idea_locs: list[str],
) -> list[str]:
    lines = [
        ' HEX_BOOKMARK_NAME:0 "Hex Universalis"',
        ' HEX_BOOKMARK_DESC:0 "196 hex nations race for the Central Basin."',
        ' hex_startup_probe_title:0 "Inspect the Hex Grid"',
        ' hex_startup_probe_desc:0 "A disabled debug decision."',
        ' hex_superregion:0 "Hex World"',
        ' hex_sea_superregion:0 "Hex Oceans"',
        ' hex_sea_region:0 "The Great Basin"',
    ]
    span = config["map"]["grid_columns"]
    for index in range(4):
        lines.append(f' hex_continent_{index + 1}:0 "Continent {index + 1}"')
        lines.append(f' hex_region_{index + 1}:0 "Region {index + 1}"')
        for row in range(span):
            lines.append(f' hex_c{index + 1}_area_{row + 1}:0 "C{index + 1} March {row + 1}"')
    sea_area_count = math.ceil(len(sea) / 10)
    for index in range(sea_area_count):
        lines.append(f' hex_sea_area_{index + 1}:0 "Basin Sector {index + 1}"')
    for key, name in node_names.items():
        lines.append(f' {key}:0 "{name}"')
    for country in countries:
        lines.append(f' {country.tag}:0 "{country.name}"')
        lines.append(f' {country.tag}_ADJ:0 "{country.name.split()[0]}"')
    for province in land + sea:
        lines.append(f' PROV{province.province_id}:0 "{province.name}"')
        lines.append(f' PROV_ADJ{province.province_id}:0 "{province.name.split()[0]}"')
    for line in idea_locs:
        lines.append(" " + line)
    return lines


def write_localisation(
    base: Path,
    config: dict,
    land: list[Province],
    sea: list[Province],
    countries: list[Country],
    node_names: dict[str, str],
    idea_locs: list[str],
) -> None:
    body = localisation_body(config, land, sea, countries, node_names, idea_locs)
    for language in LOCALISATION_LANGUAGES:
        content = f"l_{language}:\n" + "\n".join(body) + "\n"
        write_text(
            base / "localisation" / f"hex_universalis_l_{language}.yml",
            content,
            encoding="utf-8-sig",
        )


def descriptor_text(config: dict, supported_version: str, include_path: str | None = None) -> str:
    rows = [
        f'name="{config["mod_name"]}"',
        f'version="{config["version"]}"',
        'tags={',
        '\t"Map"',
        '\t"Total Conversion"',
        "}",
        f'user_dir="{config["mod_slug"]}"',
    ]
    rows.extend(f'replace_path="{path}"' for path in REPLACE_PATHS)
    rows.append(f'supported_version="{supported_version}"')
    if include_path is not None:
        rows.append(f'path="{include_path}"')
    return "\n".join(rows) + "\n"


def install_mod_descriptor(base: Path, config: dict, supported_version: str) -> Path:
    docs_mod = documents_dir() / "Paradox Interactive" / "Europa Universalis IV" / "mod"
    docs_mod.mkdir(parents=True, exist_ok=True)
    slug = config["mod_slug"]
    link_path = docs_mod / slug
    descriptor_path = docs_mod / f"{slug}.mod"

    include_path = base.resolve().as_posix()
    if link_path.exists():
        try:
            if link_path.resolve() != base.resolve():
                print(f"WARNING: Existing launcher link does not point to {base.resolve()}: {link_path}", file=sys.stderr)
        except OSError:
            pass
    else:
        try:
            subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link_path), str(base.resolve())],
                check=True,
                capture_output=True,
                text=True,
            )
        except (subprocess.CalledProcessError, FileNotFoundError):
            pass

    write_descriptor_file(descriptor_path, descriptor_text(config, supported_version, include_path=include_path))
    return descriptor_path


def documents_dir() -> Path:
    if os.name == "nt":
        registry_paths = [
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders",
            r"Software\Microsoft\Windows\CurrentVersion\Explorer\Shell Folders",
        ]
        try:
            import winreg

            for key_path in registry_paths:
                try:
                    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                        value, _ = winreg.QueryValueEx(key, "Personal")
                        if value:
                            return Path(os.path.expandvars(value))
                except FileNotFoundError:
                    continue
        except ImportError:
            pass
    return Path.home() / "Documents"


def copy_terrain_assets(base: Path, game_dir: Path) -> None:
    source_dir = game_dir / "map" / "terrain"
    destination_dir = base / "map" / "terrain"
    if not source_dir.exists():
        return
    for source in source_dir.rglob("*"):
        if not source.is_file():
            continue
        relative = source.relative_to(source_dir)
        destination = destination_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------

def numbers_from_file(path: Path) -> set[int]:
    return {int(match) for match in re.findall(r"\b\d+\b", path.read_text(encoding="utf-8", errors="ignore"))}


def descriptor_replace_paths(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8")
    return re.findall(r'replace_path="([^"]+)"', text)


def generated_country_tags(base: Path) -> set[str]:
    tags = set()
    for source in (base / "common" / "country_tags").glob("*.txt"):
        for line in source.read_text(encoding="utf-8", errors="ignore").splitlines():
            match = re.match(r"\s*([A-Z0-9]{3})\s*=", line)
            if match:
                tags.add(match.group(1))
    return tags


def validate_generated(
    base: Path,
    config: dict,
    land: list[Province],
    sea: list[Province],
    countries: list[Country],
    descriptor_path: Path,
) -> list[str]:
    errors = []
    map_dir = base / "map"
    required_map_files = [
        "provinces.bmp", "definition.csv", "default.map", "terrain.txt", "terrain.bmp",
        "heightmap.bmp", "world_normal.bmp", "rivers.bmp", "trees.bmp", "positions.txt",
        "continent.txt", "area.txt", "region.txt", "superregion.txt", "climate.txt",
        "adjacencies.csv", "minimap_base.bmp", "provincegroup.txt", "ambient_object.txt",
        "seasons.txt", "trade_winds.txt",
    ]
    for filename in required_map_files:
        if not (map_dir / filename).exists():
            errors.append(f"Missing map/{filename}")
    for folder in ("random", "lakes", "terrain"):
        if not (map_dir / folder).is_dir():
            errors.append(f"Missing map/{folder}/")

    lakes_file = map_dir / "lakes" / "00_lakes.txt"
    if lakes_file.exists() and "Titicaca" in lakes_file.read_text(encoding="utf-8", errors="ignore"):
        errors.append("map/lakes contains vanilla lake meshes (they float over the hex map)")
    adjacencies_text = (map_dir / "adjacencies.csv").read_text(encoding="utf-8", errors="ignore")
    if ";sea;" not in adjacencies_text:
        errors.append("adjacencies.csv has no sea strait (strait FX NULL-crashes campaign start)")

    default_map_text = (map_dir / "default.map").read_text(encoding="utf-8")
    if "canal_definition" not in default_map_text:
        errors.append("default.map is missing canal_definition blocks")

    expected_ids = {p.province_id for p in land + sea}
    land_ids = {p.province_id for p in land}
    sea_ids = {p.province_id for p in sea}

    definition_colors = {}
    definition_text = (map_dir / "definition.csv").read_text(encoding="cp1252")
    for line in definition_text.splitlines()[1:]:
        if not line.strip():
            continue
        parts = line.split(";")
        definition_colors[int(parts[0])] = tuple(int(part) for part in parts[1:4])
    if set(definition_colors) != expected_ids:
        errors.append("definition.csv ids do not match generated provinces")

    provinces_bmp = Image.open(map_dir / "provinces.bmp")
    pixel_counts = Counter(iter_pixels(provinces_bmp))
    allowed_colors = set(definition_colors.values())
    extra_colors = set(pixel_counts) - allowed_colors
    if extra_colors:
        errors.append(f"provinces.bmp has colors not in definition.csv: {sorted(extra_colors)[:5]}")
    for province_id, color in definition_colors.items():
        if pixel_counts[color] == 0:
            errors.append(f"Province {province_id} has no pixels in provinces.bmp")

    max_provinces_match = re.search(r"max_provinces\s*=\s*(\d+)", default_map_text)
    if not max_provinces_match or int(max_provinces_match.group(1)) < 5000:
        errors.append("default.map max_provinces must be >= 5000 (engine hardcoded-id capacity)")

    sea_starts_match = re.search(r"sea_starts\s*=\s*\{(?P<body>.*?)\}", default_map_text, flags=re.DOTALL)
    if not sea_starts_match:
        errors.append("default.map missing sea_starts")
    else:
        sea_starts = {int(m) for m in re.findall(r"\b\d+\b", sea_starts_match.group("body"))}
        if sea_starts != sea_ids:
            errors.append("default.map sea_starts mismatch")

    continent_ids = numbers_from_file(map_dir / "continent.txt")
    if not land_ids.issubset(continent_ids):
        errors.append("continent.txt does not contain every land province")

    area_ids = numbers_from_file(map_dir / "area.txt")
    if not expected_ids.issubset(area_ids):
        errors.append("area.txt does not contain every province")

    positions_ids = {int(m) for m in re.findall(r"(?m)^(\d+)=", (map_dir / "positions.txt").read_text(encoding="utf-8"))}
    if positions_ids != expected_ids:
        errors.append("positions.txt ids mismatch")

    climate_ids = numbers_from_file(map_dir / "climate.txt")
    if not land_ids.issubset(climate_ids):
        errors.append("climate.txt does not contain every land province")

    node_text = (base / "common" / "tradenodes" / "00_tradenodes.txt").read_text(encoding="utf-8")
    member_blocks = re.findall(r"members\s*=\s*\{([^}]*)\}", node_text)
    node_members: list[int] = []
    for block in member_blocks:
        node_members.extend(int(m) for m in re.findall(r"\b\d+\b", block))
    if set(node_members) != expected_ids:
        missing = sorted(expected_ids - set(node_members))[:5]
        errors.append(f"tradenodes do not cover every province (missing e.g. {missing})")
    duplicated = [item for item, count in Counter(node_members).items() if count > 1]
    if duplicated:
        errors.append(f"provinces in more than one trade node: {sorted(duplicated)[:5]}")

    colonial_text = (base / "common" / "colonial_regions" / "00_hex_colonial_regions.txt").read_text(encoding="utf-8")
    if re.search(r"provinces\s*=\s*\{\s*\}", colonial_text):
        errors.append("colonial region stub with EMPTY provinces list (would crash)")

    religion_path = base / "common" / "religions" / "00_religion.txt"
    if not religion_path.exists():
        errors.append("Missing common/religions/00_religion.txt override")
    else:
        for match in re.finditer(r"holy_sites\s*=\s*\{([^}]*)\}", religion_path.read_text(encoding="cp1252", errors="ignore")):
            ids = [int(x) for x in re.findall(r"\d+", match.group(1))]
            if any(i not in expected_ids for i in ids):
                errors.append(f"religions override still has dead holy_sites: {ids}")

    natives_path = base / "common" / "natives" / "00_natives.txt"
    if not natives_path.exists():
        errors.append("Missing common/natives stub")
    elif re.search(r"provinces\s*=\s*\{[^}]*\b\d", natives_path.read_text(encoding="cp1252", errors="ignore")):
        errors.append("natives stub still lists provinces")

    for directory in ("history/advisors", "history/wars", "history/diplomacy", "missions", "events"):
        folder = base / directory
        if not folder.is_dir():
            errors.append(f"Missing {directory}/ (needed for replace_path)")
        elif list(folder.glob("*.txt")):
            errors.append(f"{directory}/ must stay empty")

    # sanitized vanilla registries must EXIST (emptying them turns by-name
    # references in surviving vanilla scripts into NULL crashes)
    for directory in ("common/estates", "common/estate_privileges", "common/disasters",
                      "common/rebel_types", "common/on_actions"):
        folder = base / directory
        if not folder.is_dir() or not list(folder.glob("*.txt")):
            errors.append(f"{directory}/ must contain sanitized content")

    defines_path = base / "common" / "defines.lua"
    if not defines_path.exists():
        errors.append("Missing common/defines.lua override (circumnavigation crash)")
    else:
        defines_text = defines_path.read_text(encoding="latin-1")
        for m in re.finditer(r"CIRCUMNAVIGATION_PROVINCE_\d\s*=\s*(\d+)", defines_text):
            if int(m.group(1)) not in expected_ids:
                errors.append(f"defines.lua circumnavigation province {m.group(1)} not on map")
    tm_path = base / "common" / "triggered_modifiers" / "00_triggered_modifiers.txt"
    if not tm_path.exists():
        errors.append("Missing triggered_modifiers stubs (campaign-start crash)")
    if not (base / "common" / "achievements.txt").exists():
        errors.append("Missing achievements stub")

    for forbidden in ("00_country_ideas.txt", "zz_group_ideas.txt"):
        if (base / "common" / "ideas" / forbidden).exists():
            errors.append(f"vanilla national idea file must not be copied: {forbidden}")
    for required_idea_file in ("00_basic_ideas.txt", "zzz_default_idea.txt"):
        if not (base / "common" / "ideas" / required_idea_file).exists():
            errors.append(f"missing required vanilla idea file copy: {required_idea_file}")

    known_tags = generated_country_tags(base)
    ideas_text = (base / "common" / "ideas" / "10_hex_random_ideas.txt").read_text(encoding="utf-8")
    for country in countries[:5] + countries[-5:]:
        if country.tag not in known_tags:
            errors.append(f"Missing country tag {country.tag}")
        if not (base / "common" / "countries" / country_file_name(country)).exists():
            errors.append(f"Missing common/countries file for {country.tag}")
        if not (base / "history" / "countries" / country_file_name(country)).exists():
            errors.append(f"Missing history for {country.tag}")
        if not (base / "gfx" / "flags" / f"{country.tag}.tga").exists():
            errors.append(f"Missing flag for {country.tag}")
        if f"{country.tag}_ideas" not in ideas_text:
            errors.append(f"Missing random ideas for {country.tag}")

    history_dir = base / "history" / "provinces"
    history_files = {path.name for path in history_dir.glob("*.txt")}
    expected_history_files = {f"{p.province_id} - {p.name}.txt" for p in land}
    if history_files != expected_history_files:
        errors.append(
            f"province history files mismatch: missing={sorted(expected_history_files - history_files)[:3]} "
            f"unexpected={sorted(history_files - expected_history_files)[:3]}"
        )

    for language in LOCALISATION_LANGUAGES:
        loc_path = base / "localisation" / f"hex_universalis_l_{language}.yml"
        if not loc_path.exists():
            errors.append(f"Missing localisation for {language}")

    if not descriptor_path.exists():
        errors.append("Installed .mod descriptor was not written")
    else:
        raw = descriptor_path.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            errors.append("Installed descriptor has a BOM (breaks EU4 parser)")
        installed = descriptor_replace_paths(descriptor_path)
        if installed != REPLACE_PATHS:
            errors.append(f"Installed descriptor replace_path mismatch: {installed}")
    local_descriptor = base / "descriptor.mod"
    if local_descriptor.exists() and descriptor_replace_paths(local_descriptor) != REPLACE_PATHS:
        errors.append("Local descriptor.mod replace_path mismatch")

    for image_name, expected_mode in {
        "terrain.bmp": "P",
        "rivers.bmp": "P",
        "trees.bmp": "P",
        "heightmap.bmp": "L",
        "world_normal.bmp": "RGB",
    }.items():
        image = Image.open(map_dir / image_name)
        if image.mode != expected_mode:
            errors.append(f"{image_name} mode is {image.mode}, expected {expected_mode}")

    return errors


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the Hex Universalis EU4 mod (v3: one country per hex).")
    parser.add_argument("--config", type=Path, default=root_dir() / "tools" / "hex_map_config.json")
    parser.add_argument("--seed", type=int, default=None, help="Random seed (default: random each run)")
    args = parser.parse_args()

    seed = args.seed if args.seed is not None else random.randrange(1, 10**9)
    rng = random.Random(seed)

    base = root_dir()
    config = load_config(args.config)
    game_dir = find_eu4_install()
    supported_version = detect_supported_version(game_dir)

    land, sea, countries, geometry = build_world(config, rng)
    print(
        f"World seed={seed}: {len(land)} land + {len(sea)} sea provinces, {len(countries)} countries, "
        f"grid {geometry['total_columns']}x{geometry['total_rows']} r={geometry['radius']}"
    )

    reset_generated_dirs(base)
    ensure_dirs(base, ["map", "map/terrain", "localisation", "gfx/flags"] + GENERATED_DIRS)

    write_decisions(base)
    for directory in (
        "common/bookmarks",
        "common/colonial_regions",
        "common/tradenodes",
        "common/mercenary_companies",
        "common/province_triggered_modifiers",
        "common/trade_companies",
        "common/great_projects",
    ):
        shadow_text_files(base, game_dir, directory)

    # engine requires standard rebel types / church aspects etc. — copy vanilla
    for vanilla_dir in ("common/church_aspects", "common/personal_deities", "common/fetishist_cults"):
        src = game_dir / vanilla_dir
        dst = base / vanilla_dir
        if src.exists():
            if dst.exists():
                shutil.rmtree(dst)
            shutil.copytree(src, dst)

    copy_terrain_assets(base, game_dir)
    repaint_colormaps(base)
    generate_images(base, config, land, sea, countries, rng)
    write_map_text_files(base, game_dir, config, land, sea, geometry)

    tradenodes_text, node_names = build_trade_network(config, land, sea, geometry)
    write_history(base, config, land, countries, rng)
    write_common_files(base, game_dir, config, land, countries, tradenodes_text)
    idea_locs = write_random_ideas(base, game_dir, config, countries, rng)
    copy_safe_vanilla_ideas(base, game_dir)
    write_defines_override(base, game_dir, sea, config)
    write_ages_override(base, game_dir, config)
    write_triggered_modifier_stubs(base, game_dir)
    write_rebel_types(base)
    map_max_id = max(p.province_id for p in sea)
    for rel in ("common/estates", "common/estate_agendas", "common/estate_privileges",
                "common/estates_preload", "common/disasters", "common/imperial_reforms",
                "common/new_diplomatic_actions", "common/on_actions", "common/government_names"):
        sanitize_vanilla_dir(base, game_dir, rel, map_max_id)
    sanitize_vanilla_dir(base, game_dir, "common/province_names", map_max_id, filter_id_lines=True)
    write_tradegoods_override(base, game_dir, max(p.province_id for p in sea))
    write_achievements_stub(base)
    copy_special_country_files(base, game_dir)
    write_localisation(base, config, land, sea, countries, node_names, idea_locs)
    write_launcher_checksum_mirrors(base)
    write_achievements_stub(base)
    write_descriptor_file(base / "descriptor.mod", descriptor_text(config, supported_version))
    descriptor_path = install_mod_descriptor(base, config, supported_version)

    errors = validate_generated(base, config, land, sea, countries, descriptor_path)
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1

    print(f"Generated {config['mod_name']} at {base} (seed {seed})")
    print(f"EU4 install: {game_dir}")
    print(f"Supported version: {supported_version}")
    print(f"Launcher descriptor: {descriptor_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
