"""Shared, date-sensitive admission rules over the original attraction snapshot.

Each period starts on its inclusive MM-DD and continues to the next boundary,
wrapping over New Year. Only the user-selected visit date decides the tariff.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from config import settings
from src.transit import arrival_choices, arrival_references

RULES_PATH = settings.ROOT / "config" / "visit_rules.json"
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def minutes(value: str) -> int:
    hour, minute = map(int, value.split(":"))
    if (hour, minute) == (24, 0):
        return 1440
    if not 0 <= hour < 24 or not 0 <= minute < 60:
        raise ValueError(f"无效时刻 {value}")
    return hour * 60 + minute


def _date_label(boundary: str, *, previous: bool = False) -> str:
    month, day = map(int, boundary.split("-"))
    value = date(2000, month, day) - timedelta(days=int(previous))
    return f"{value.month}月{value.day}日"


def period_label(periods: list[dict], index: int) -> str:
    if len(periods) == 1:
        return "全年"
    start = periods[index]["from"]
    end = periods[(index + 1) % len(periods)]["from"]
    if start.endswith("-01") and end.endswith("-01"):
        first = int(start[:2])
        last = (int(end[:2]) - 2) % 12 + 1
        if first > last:
            return f"{first}月至次年{last}月"
        return f"{first}月" if first == last else f"{first}–{last}月"
    year = "次年" if end < start and end != "01-01" else ""
    return f"{_date_label(start)}至{year}{_date_label(end, previous=True)}"


def _boundaries(periods: list[dict], keys: tuple[str, ...]) -> list[dict]:
    """Coalesce changes irrelevant to the field, including December to January."""
    return [
        period for i, period in enumerate(periods)
        if any(period.get(k) != periods[i - 1].get(k) for k in keys)
    ] or periods[:1]


def describe_hours(period: dict, prefix: str = "") -> str:
    hours = period[f"{prefix}hours"]
    if hours == "00:00-24:00":
        return "全天开放"
    cutoff = period.get(f"{prefix}last_entry")
    return hours + (f"（{cutoff} 停止入场）" if cutoff else "")


def opening_summary(periods: list[dict], core_label: str = "古建区") -> str:
    periods = _boundaries(periods, ("hours", "last_entry", "core_hours", "core_last_entry",
                                    "weekend_hours", "weekend_last_entry"))
    lines = []
    for index, period in enumerate(periods):
        label = period_label(periods, index) + " " if len(periods) > 1 else ""
        if "weekend_hours" in period:
            label += "周一至周五 "
        text = label + describe_hours(period)
        if "core_hours" in period:
            text += f"，{core_label} " + describe_hours(period, "core_")
        if "weekend_hours" in period:
            text += "，周末 " + describe_hours(period, "weekend_")
        lines.append(text)
    return "；".join(lines)


def price_summary(periods: list[dict], combo_name: str = "联票") -> str:
    periods = _boundaries(periods, ("price", "combo_price"))
    values = {period["price"] for period in periods}
    if len(values) == 1 and not any("combo_price" in p for p in periods):
        price = values.pop()
        return f"{price} 元" if price else "免费"
    lines = []
    for index, period in enumerate(periods):
        price = f"{period['price']} 元"
        if "combo_price" in period:
            price = f"大门票 {price}、{combo_name} {period['combo_price']} 元"
        lines.append(f"{period_label(periods, index)} {price}")
    return "；".join(lines)


def apply_rule(record: dict, rule: dict, reviewed_on: str) -> dict:
    periods = rule["periods"]
    aliases = dict.fromkeys([record["name"], *record["aliases"].split(";"),
                            *rule.get("aliases", []), *rule.get("combo_sights", [])])
    osm = [url for url in record["source_urls"].split(";") if "openstreetmap.org/" in url]
    if location := rule.get("location"):
        # A same-name transit stop or road can outrank the actual place in an old snapshot.
        record = {
            **record, "original_osm_element": record["osm_element"], "osm_element": location["osm"],
            "lat": location["lat"], "lng": location["lng"], "data_note": location["note"],
        }
        osm = ["https://www.openstreetmap.org/" + location["osm"]]
    access = rule.get("access_points", [])
    osm.extend("https://www.openstreetmap.org/" + point["osm"] for point in access)
    prices = [p["price"] for p in periods]
    transit = arrival_references()["places"].get(record["id"], {})
    travel = [url for ref in arrival_choices({"transit": transit}) for url in ref["sources"]]
    sources = dict.fromkeys([*rule["sources"], *travel, *osm])
    note = rule.get("note", "")
    combo = rule.get("combo_name", "联票")
    ticket = price_summary(periods, combo)
    label = rule.get("ticket_label", "")
    if label:
        ticket = f"{label} {ticket}"
    return {
        **record,
        "aliases": ";".join(filter(None, aliases)),
        "tags": ";".join(dict.fromkeys([*record["tags"].split(";"), *rule.get("tags", ())])),
        "periods": periods,
        "open_hours": opening_summary(periods, rule.get("core_label", "古建区")),
        "core_label": rule.get("core_label", ""),
        "core_open_override": rule.get("core_open_override"),
        "closed_days": rule.get("closed_days", record["closed_days"]),
        "partial_close": rule.get("partial_close", ""),
        "advance_days": rule.get("advance_days", 0),
        "booking": rule.get("booking", {}),
        "reservation_required": rule.get("reservation_required", record["reservation_required"]),
        "ticket_price_cny": max(prices),
        "price_text": ticket,
        "ticket_label": label,
        "ticket_options": rule.get("ticket_options", []),
        "options_include_entry": rule.get("options_include_entry", False),
        "scope_note": rule.get("scope_note", ""),
        "combo_name": combo,
        "combo_includes": rule.get("combo_includes", ""),
        "combo_sights": rule.get("combo_sights", []),
        "route_sights": rule.get("route_sights", ""),
        "combo_route_sights": rule.get("combo_route_sights", ""),
        "ticket_note": "。".join(filter(None, [ticket, note])),
        "visit_note": note,
        "access_points": access,
        "access_note": rule.get("access_note", ""),
        "transit": transit,
        "day_note": rule.get("day_note", ""),
        "original_date": record.get("snapshot_date", ""),
        "snapshot_date": reviewed_on,
        "intro_override": rule.get("intro", ""),
        "highlights_override": rule.get("highlights", ""),
        "lake_visit": rule.get("lake_visit", ""),
        "source_urls": ";".join(sources),
        "confidence": rule.get("confidence", "high"),
        "data_type": "reviewed_snapshot",
        "hours_source": "visit_rules",
        "ticket_source": "visit_rules",
        "verification_status": "osm_coordinates;public_schedule_snapshot",
    }


def load_attractions(path: Path = settings.ATTRACTIONS_JSON) -> list[dict]:
    path = Path(path)
    records = json.loads(path.read_text(encoding="utf-8"))
    if path.resolve() != settings.ATTRACTIONS_JSON.resolve():
        return records
    config = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    rules = config["places"]
    return [
        apply_rule(record, rules[record["id"]], config["reviewed_on"])
        if record["id"] in rules else record
        for record in records
    ]


def period_on(periods: list[dict], day: date) -> dict:
    boundary = day.strftime("%m-%d")
    for period in reversed(periods):
        if period["from"] <= boundary:
            return period
    return periods[-1]


def is_closed_on(record: dict, day: date) -> bool:
    weekday = WEEKDAYS[day.weekday()]
    closed = str(record.get("closed_days", ""))
    return weekday in closed and "部分" not in closed


def advance_notice(record: dict) -> str:
    if record.get("ticket_price_cny"):
        return "不售当日票，今天参观需已持票"
    return "单独参观须提前预约，今天出行请确认已有有效预约"


def booking_window(record: dict, day: date | None = None) -> str:
    """The published opening of reservations, never an assertion of availability."""
    rule = record.get("booking")
    if not rule or (day and is_closed_on(record, day)):
        return ""
    ahead = f"提前 {rule['days']} 天"
    if day:
        opens = day - timedelta(days=rule["days"])
        year = f"{opens.year}年" if opens.year != day.year else ""
        label = f"{year}{opens.month}月{opens.day}日"
    else:
        label = f"参观前 {rule['days']} 天"
    if at := rule.get("time"):
        label += f" {at}"
    return f"通常在{label} 开放预约" + (f"（{ahead}）" if day else "")


def booking_slot(record: dict, arrival: datetime) -> str:
    """Match the visitor's arrival to a published entry slot, including seasonal cutoffs."""
    starts = record.get("booking", {}).get("slots")
    if not starts:
        return ""
    period = period_on(record["periods"], arrival.date())
    now = arrival.strftime("%H:%M")
    for start, end in zip(starts, [*starts[1:], period["last_entry"]]):
        if start <= now < end:
            return f"按预计到达时间，选 {start}–{end} 入馆时段"
    return ""


def booking_guide(record: dict, day: date | None = None, arrival: datetime | None = None) -> str:
    if not (window := booking_window(record, day)):
        return ""
    slot = booking_slot(record, arrival) if arrival else ""
    line = f"{window}，可通过{record['booking']['channel']}办理"
    return line + ("。" + slot if slot else "")


def visit_on(record: dict, day: date) -> dict:
    """Return a private date-specific view, leaving the shared record untouched."""
    if not record.get("periods"):
        return record
    period = period_on(record["periods"], day)
    prefix = "weekend_" if day.weekday() >= 5 and "weekend_hours" in period else ""
    opening, closing = map(minutes, period[f"{prefix}hours"].split("-"))
    last_entry = period.get(f"{prefix}last_entry")
    partial = record.get("partial_close") == WEEKDAYS[day.weekday()]
    override = record.get("core_open_override") or {}
    special = ""
    if partial and override and override["start"] <= day.isoformat() <= override["end"]:
        # A published exception applies only to the named attractions and exact dates.
        special = f"当年暑期公告明确{override['scope']}周一开放，其余区域请另核实"
        partial = False
    core_label = record.get("core_label", "")
    inner = ""
    core_window = ()
    if core_label and period.get("core_hours"):
        if partial:
            inner = f"{core_label}通常关闭"
        else:
            core_start, core_end = map(minutes, period["core_hours"].split("-"))
            core_window = (core_start, minutes(period["core_last_entry"]) if period.get("core_last_entry") else core_end, core_end)
            inner = f"{core_label} {describe_hours(period, 'core_')}"
            if special:
                inner += "，" + special
    outer = describe_hours(period, prefix)
    note = record.get("visit_note", "")
    if not partial and not is_closed_on(record, day):
        note = record.get("day_note") or note
        note = "".join(sent + "。" for sent in note.split("。") if sent and not sent.startswith(
            ("周一通常闭馆", "周二通常闭馆", "周一闭馆", "周二闭馆")
        ))
    combo = period.get("combo_price")
    combo_name = record.get("combo_name", "联票")
    combo_cutoff = period.get("combo_last_entry", "")
    combo_info = ""
    if combo and not (partial or special or is_closed_on(record, day)):
        combo_info = f"{combo_name} {combo} 元"
        if includes := record.get("combo_includes"):
            combo_info += "，" + includes
        if combo_cutoff:
            combo_info += f"，持{combo_name}请在 {combo_cutoff} 前入园"
        combo_info += "。"
    return {
        **record,
        "ticket_price_cny": period["price"],
        "visit_window": (opening, closing),
        "last_entry": minutes(last_entry) if last_entry else closing,
        "partial_today": partial,
        "base_note": note,
        "visit_note": note + combo_info,
        "combo_note": combo_info,
        "combo_price": combo,
        "combo_cutoff": minutes(combo_cutoff) if combo_cutoff else None,
        "main_hours": outer,
        "core_window": core_window,
        "core_today": inner,
        "special_open": special,
        "visit_hours": "；".join(filter(None, (outer, inner))),
    }
