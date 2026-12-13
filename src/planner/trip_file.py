"""Restore only the editable, public part of an itinerary from our own exports."""

from __future__ import annotations

import base64
import hashlib
import json
import re
from datetime import date, time

from config import settings
from src.planner.route_planner import RoutePlan, RouteRequest, transit_filter
from src.planner.timing import RAIL_RESERVES, EntryWindow, valid_trip_window
from src.transit import trip_stations

PREFIX_LIMIT = 8192
_MARKER = re.compile(rb"BJDAY1\.([A-Za-z0-9_-]{1,4096})\.([0-9a-f]{12})")


def trip_marker(plan: RoutePlan) -> str:
    """Never include budgets, rejected possibilities, chat history, or personal notes."""
    req = plan.request
    windows = {e.place_id: (e.start, e.end) for e in req.entry_windows}
    steps = []
    for stop in plan.attraction_stops:
        key = stop.attraction["id"]
        steps.append({
            "id": key, "stay": stop.visit_minutes, "slot": windows.get(key),
            "bundle": stop.uses_combo, "tickets": stop.extra.names if stop.extra else (),
        })
    trip = {
        "day": req.plan_date.isoformat(), "start": req.start_time.hour * 60 + req.start_time.minute,
        "duration": req.duration_min, "pace": req.pace, "origin": req.origin_id,
        "back": bool(plan.return_stop), "destination": req.destination_id,
        "reserve": req.station_reserve,
        "lunch": bool(plan.meal_stop), "via": next((f.via for f in req.filters if f.via), ""),
        "stops": steps,
    }
    raw = json.dumps(trip, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    payload = base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")
    return f"BJDAY1.{payload}.{hashlib.sha256(raw).hexdigest()[:12]}"


def _require(valid: bool) -> None:
    if not valid:
        raise ValueError("行程信息有误或当前版本已不支持这些条件。请使用导出时的原文件。")


def _request(trip: dict, places: list[dict]) -> RouteRequest:
    """Rebuild from local identifiers only. No embedded prices, URLs or markup are used."""
    catalog = {p["id"]: p for p in places}
    _require(type(trip) is dict and type(trip["stops"]) is list and 1 <= len(trip["stops"]) <= 5)
    day = date.fromisoformat(trip["day"])
    start, duration = trip["start"], trip["duration"]
    _require(type(start) is int and type(duration) is int and valid_trip_window(start, duration))
    _require(trip["pace"] in settings.ROUTE_PACE)
    _require(type(trip["back"]) is bool and type(trip["lunch"]) is bool)
    origin, destination = trip["origin"], trip["destination"]
    _require(origin == "" or origin in catalog or origin in trip_stations())
    _require(destination == "" or (trip["back"] and destination in trip_stations()))
    reserve = trip.get("reserve", 0)
    _require(type(reserve) is int and reserve in RAIL_RESERVES)
    _require(not reserve or (trip["back"] and trip_stations().get(destination or origin, {}).get("kind") == "rail"))
    keys, times, slots, combos, extras = [], [], [], [], []
    for entry in trip["stops"]:
        key = entry["id"]
        _require(key in catalog and key not in keys)
        keys.append(key)
        _require(type(entry["stay"]) is int and 1 <= entry["stay"] <= duration)
        times.append((key, entry["stay"]))
        _require(type(entry["bundle"]) is bool)
        if entry["bundle"]:
            _require(bool(catalog[key].get("combo_includes")))
            combos.append(key)
        options = {item["name"] for item in catalog[key].get("ticket_options", ())}
        choices = entry["tickets"]
        _require(type(choices) is list and len(choices) == len(set(choices)) and set(choices) <= options)
        extras.extend(choices)
        slot = entry["slot"]
        if slot is not None:
            _require(type(slot) is list and len(slot) == 2 and all(type(m) is int for m in slot))
            _require(0 <= slot[0] < slot[1] <= 1440)
            _require(slot[1] < 1440 or slot[0] == 720)
            slots.append(EntryWindow(key, *slot))
    _require(sum(v for _, v in times) <= duration - reserve)
    via = trip["via"]
    _require(type(via) is str)
    transit = transit_filter(via, places) if via else None
    _require(not transit or set(keys) <= transit.matches)
    return RouteRequest(
        day, time(*divmod(start, 60)), duration, 200, pace=trip["pace"], include_lunch=trip["lunch"],
        must_ids=tuple(keys), only_selected=True, keep_order=len(keys) > 1, visit_minutes=tuple(times),
        combo_ids=tuple(combos), extra_tickets=tuple(extras), entry_windows=tuple(slots),
        origin_id=origin, destination_id=destination, include_return=trip["back"], station_reserve=reserve,
        filters=(transit,) if transit else (),
    )


def read_trip(prefix: bytes, places: list[dict]) -> RouteRequest:
    """Read a small ASCII marker. Never open an image, run HTML or decompress the file."""
    found = _MARKER.search(prefix[:PREFIX_LIMIT])
    if not found:
        raise ValueError("没有找到可编辑的行程。请选择新版导出的原始长图或随身行程，截图、压缩图和旧版文件无法恢复。")
    try:
        raw = base64.urlsafe_b64decode(found[1] + b"=" * (-len(found[1]) % 4))
        # The short digest detects truncation only. Validate input even if it matches.
        _require(hashlib.sha256(raw).hexdigest()[:12] == found[2].decode("ascii"))
        return _request(json.loads(raw.decode("utf-8")), places)
    except (ValueError, TypeError, KeyError, RecursionError, OverflowError) as exc:
        raise ValueError("行程信息不完整或已不适用。请重新选择原文件，当前行程未改变。") from exc
