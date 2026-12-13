"""Published arrival options, not live directions or an exhaustive transit network."""

from __future__ import annotations

import json
import re
from functools import lru_cache

from config import settings

TRANSIT_PATH = settings.ROOT / "config" / "transit.json"


@lru_cache(maxsize=1)
def rail_stations() -> dict[str, dict]:
    """WGS84 terminal reference points for the first and last trip legs only."""
    path = settings.ROOT / "config" / "rail_stations.json"
    return json.loads(path.read_text(encoding="utf-8"))["stations"]


@lru_cache(maxsize=1)
def arrival_references() -> dict:
    return json.loads(TRANSIT_PATH.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def trip_stations() -> dict[str, dict]:
    """Station reference points, distinct from even identically named attractions."""
    stations = {key: {**value, "kind": "rail"} for key, value in rail_stations().items()}
    for name, data in arrival_references()["stops"].items():
        stations["stop_" + data["osm"].split("/")[-1]] = {
            **data, "name": name, "url": "https://www.openstreetmap.org/" + data["osm"],
        }
    return stations


STATION_NAMES = {ref["name"]: key for key, ref in trip_stations().items()}
STATION_PATTERN = re.compile("|".join(map(re.escape, sorted(STATION_NAMES, key=len, reverse=True))))


def arrival_choices(place: dict) -> tuple[dict, ...]:
    ref = place.get("transit")
    return (ref, *ref.get("alternatives", ())) if ref else ()


def arrival_for(place: dict, entry: str = "") -> dict:
    choices = arrival_choices(place)
    if entry:
        for ref in choices:
            if ref.get("gate") == entry:
                return ref
    return choices[0] if choices else {}


def transit_label(place: dict, entry: str = "") -> str:
    ref = arrival_for(place, entry)
    if not ref:
        return ""
    lines = ref["lines"]
    if all(line.startswith("地铁") for line in lines):
        routes = "地铁 " + "、".join(line.removeprefix("地铁").removesuffix("号线") for line in lines) + " 号线"
    else:
        routes = "、".join(lines)
    return routes + " · " + ref["station"]


def transit_guide(place: dict, entry: str = "") -> str:
    """Show gate differences so the station is never mistaken for the scheduled gate."""
    ref = arrival_for(place, entry)
    if not ref:
        return ""
    gate = ref.get("gate")
    extra = ref["note"]
    if entry and gate and gate != entry:
        extra = f"该站对应{gate}，本段选的是{entry}，请按行程入口查路线。"
    return transit_label(place, entry) + "。" + extra


def transit_options(place: dict) -> list[str]:
    choices = arrival_choices(place)
    if len(choices) <= 1:
        return [transit_guide(place)] if choices else []
    return [
        (ref.get("gate") or "常用站") + "　" + transit_label(place, ref.get("gate", ""))
        for ref in choices
    ]
