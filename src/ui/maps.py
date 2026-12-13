"""Shared, self-hosted Leaflet renderer for route stops and graph locations."""

from __future__ import annotations

from functools import partial
from pathlib import Path

import streamlit as st

from src.planner.route_planner import RoutePlan, clock, format_minutes
from src.ui.navigation import PICK_LIMIT, show_place, toggle_pick
from src.ui.places import booking_label, map_marker, photo_path, price_label

HERE = Path(__file__).parent
VENDOR = HERE / "vendor" / "leaflet"
COMPONENTS = HERE / "components"


def _script() -> str:
    # Keep the vendored UMD build and its licence intact; restore the page's L.
    code = (VENDOR / "leaflet.js").read_text(encoding="utf-8").split("//# sourceMappingURL")[0]
    return (
        "const L = (() => { const exports = {}, module = {exports};\n" + code
        + "\nreturn module.exports.noConflict(); })();\n"
        + (COMPONENTS / "local-map.js").read_text(encoding="utf-8") + "\n"
        + (COMPONENTS / "map.js").read_text(encoding="utf-8")
    )


_map = st.components.v2.component(
    "beijing_places_map",
    html='<section id="map-shell"><div class="geo"></div><div class="no-tiles" role="status" hidden></div></section>',
    css=(VENDOR / "leaflet.css").read_text(encoding="utf-8") + (COMPONENTS / "map.css").read_text(encoding="utf-8"),
    js=_script(),
)


def _selected(key: str, allowed: set[str], event_name: str) -> None:
    event = st.session_state.get(key)
    place = event.get(event_name) if event else None
    if place and place in allowed:
        if event_name == "mark":
            toggle_pick(place)
        else:
            show_place(place)


def _point(record: dict) -> dict:
    key = record.get("attraction_id") or record["id"]
    return {
        "id": key,
        "name": record["name"],
        "coords": [float(record["lat"]), float(record["lng"])],
        "marker": map_marker(record["name"], float(record["lat"]), float(record["lng"])),
        "markerLabel": "高德地图 · 位置参考",
        "detail": f"{record['district']} · {record['category']} · {booking_label(record.get('reservation_required', ''))}",
        "address": record.get("address", ""),
        "access": record.get("access_note", ""),
        "price": record.get("price_text", ""),
        "photo": photo_path(key),
    }


def _render(key: str, payload: dict, height: int) -> None:
    allowed = {p["id"] for p in payload["points"] if p.get("id")}
    marks = {"on_mark_change": partial(_selected, key, allowed, "mark")} if "picked" in payload else {}
    _map(key=key, data={**payload, "height": height}, height=height,
         on_pick_change=partial(_selected, key, allowed, "pick"), **marks)


def route_map(plan: RoutePlan, height: int = 402) -> None:
    points = []
    meal = plan.meal_stop
    for number, stop in enumerate(plan.attraction_stops, 1):
        p = _point(stop.attraction)
        p["access"] = stop.access
        if stop.entry:
            p["coords"] = list(stop.entry.coords)
            if stop.entry.name:
                p["marker"] = map_marker(stop.name + " · " + stop.entry.name, *stop.entry.coords)
                p["markerLabel"] = "高德地图 · " + stop.entry.name
        if stop.exit and stop.exit != stop.entry:
            p["exit"] = list(stop.exit.coords)
            p["exitLabel"] = stop.exit.name + ("附近" if stop.exit.use == "meet" else "出")
        p["label"] = str(number)
        p["time"] = f"{clock(stop.arrival)} – {clock(stop.departure)} · {format_minutes(stop.visit_minutes)}"
        p["price"] = " ".join(filter(None, (stop.ticket_kind, price_label(stop.ticket))))
        if meal and meal.attraction["address"] == f"{stop.name}附近":
            p["lunch"] = f"{clock(meal.arrival)} – {clock(meal.departure)} 附近午餐"
        points.append(p)
    returning = plan.return_stop
    origin = {"id": "", "name": plan.start_name, "label": "起", "time": f"{clock(plan.start_dt)} 出发",
              "marker": map_marker(plan.start_name, plan.start_lat, plan.start_lng), "markerLabel": "高德地图 · 起点附近",
              "coords": [plan.start_lat, plan.start_lng], "detail": "出发地标 · 仅用于估算交通"}
    destination = None
    if returning:
        if plan.request.separate_destination:
            ref = returning.attraction
            destination = {
                "id": "", "label": "终", "name": ref["address"], "time": f"{clock(returning.arrival)} 到达",
                "marker": map_marker(ref["address"], ref["lat"], ref["lng"]), "markerLabel": "高德地图 · 终点附近",
                "coords": [ref["lat"], ref["lng"]], "detail": "到达站区 · 请另留安检和候车时间",
            }
        else:
            origin["time"] += f" · {clock(returning.arrival)} 返回"
    _render("route_geo", {"points": points, "origin": origin, "labels": True,
                          "destination": destination, "returnLeg": bool(returning and returning.travel_minutes)}, height)


def graph_map(graph, days: dict[str, dict], labels: bool, height: int = 480) -> None:
    points = []
    for key in sorted(days):
        day = days[key]
        point = _point(day)
        point["price"] = price_label(day["ticket_price_cny"])
        hours = day["main_hours"].replace("（", "\n").rstrip("）").replace("-", " – ")
        point["time"] = "通常闭馆" if day["closed"] else hours
        if day["partial_today"] and not day["closed"]:
            point["time"] += " · 部分关闭"
        points.append(point)
    pairs = {}
    for left, right, edge in graph.edges(data=True):
        if left >= right or left not in days or right not in days:
            continue
        category = edge["relation"]
        if category not in {"NEAR", "RECOMMEND_WITH"}:
            continue
        pair = (graph.nodes[left]["attraction_id"], graph.nodes[right]["attraction_id"])
        if category == "RECOMMEND_WITH" or pair not in pairs:
            pairs[pair] = category
    _render("graph_geo", {
        "points": points,
        "pairs": [[left, right, rel] for (left, right), rel in pairs.items()],
        "picked": list(st.session_state.get("place_picks", ())),
        "pickLimit": PICK_LIMIT,
        "labels": labels,
    }, height)
