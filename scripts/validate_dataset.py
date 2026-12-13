"""Validate source snapshots, seasonal rules and the effective visitor data."""

from __future__ import annotations

import csv
import json
import math
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import settings
from src.rag.knowledge import build_knowledge_docs, load_intros
from src.transit import STATION_NAMES, arrival_choices, arrival_references, rail_stations, trip_stations
from src.visits import RULES_PATH, WEEKDAYS, load_attractions, minutes

REQUIRED = (
    "id", "name", "aliases", "category", "district", "address", "lat", "lng",
    "open_hours", "ticket_note", "ticket_price_cny", "recommended_duration_min",
    "tags", "suitable_for", "indoor", "source_urls", "snapshot_date",
    "verification_status", "osm_element", "reservation_required", "coord_system",
)


def validate_period(period: dict) -> None:
    date.fromisoformat(f"2001-{period['from']}")
    for prefix in ("", "core_", "weekend_"):
        if prefix and prefix + "hours" not in period:
            if prefix + "last_entry" in period:
                raise ValueError(f"{prefix}last_entry 缺少配套开放时间")
            continue
        start, end = map(minutes, period[prefix + "hours"].split("-"))
        cutoff = minutes(period[prefix + "last_entry"]) if prefix + "last_entry" in period else end
        if not 0 <= start < cutoff <= end <= 1440:
            raise ValueError(f"请核对 {prefix}开放、停止入场与闭园时间")
    price = period["price"]
    if type(price) is not int or price < 0:
        raise ValueError("门票须为非负整数")
    if "combo_price" in period and (type(period["combo_price"]) is not int or period["combo_price"] <= price):
        raise ValueError("联票价格须为高于大门票的整数")
    if "combo_last_entry" in period:
        if not period.get("combo_price") or minutes(period["combo_last_entry"]) > minutes(period["core_last_entry"]):
            raise ValueError("请核对联票入园截止时间")


def validate_rule(rule: dict) -> None:
    if rule.get("options_include_entry") and not rule.get("ticket_options"):
        raise ValueError("包含入场的项目须提供单项票价")
    for item in rule.get("ticket_options", ()):
        if not item["name"].strip() or type(item["price"]) is not int or item["price"] <= 0:
            raise ValueError("另选项目须有名称和有效价格")
    if guide := rule.get("booking"):
        link = urlsplit(guide["url"])
        if link.scheme != "https" or not link.hostname or not guide["channel"].strip():
            raise ValueError("请核对预约渠道及链接")
        if not 1 <= guide["days"] <= 365 or rule.get("advance_days", 0) > guide["days"]:
            raise ValueError("请核对可预约的日期范围")
        if "time" in guide and not 0 <= minutes(guide["time"]) < 1440:
            raise ValueError("请核对开放预约时间")
        if slots := guide.get("slots"):
            if slots != sorted(set(slots)) or any(
                p["hours"][:5] != slots[0] or minutes(slots[-1]) >= minutes(p["last_entry"])
                for p in rule["periods"]
            ):
                raise ValueError("预约时段应在可入场时间内，并按时间排列")
    points = rule.get("access_points", [])
    if points:
        if not rule.get("access_note") or any(all(p.get("use") == use for p in points) for use in ("in", "out")):
            raise ValueError("请提供到访说明，且至少有一个可进入、一个可离开的点")
        for p in points:
            if not p.get("name") or p.get("use", "both") not in {"in", "out", "both", "meet"}:
                raise ValueError("请核对到访点名称与通行方向")
            if not 39.4 <= p["lat"] <= 41.2 or not 115.7 <= p["lng"] <= 117.6:
                raise ValueError("到访点超过北京坐标范围")
            if not re.fullmatch(r"(?:node|way|relation)/\d+", p["osm"]):
                raise ValueError("到访点缺少 OSM 要素编号")
    if not rule["sources"]:
        raise ValueError("缺少参观规则来源")
    for url in rule["sources"]:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError(f"来源链接无效 {url}")
    starts = [p["from"] for p in rule["periods"]]
    if not starts or starts != sorted(set(starts)):
        raise ValueError("时段不能为空，且生效日必须递增、唯一")
    for period in rule["periods"]:
        validate_period(period)
        if bool(rule.get("combo_includes")) != bool(period.get("combo_price")):
            raise ValueError("需同时提供联票价格和适用范围")
        if bool(rule.get("core_label")) != bool(period.get("core_hours")):
            raise ValueError("园内独立时段与区域名称需要同时填写")
        if "core_hours" in period:
            start, end = map(minutes, period["hours"].split("-"))
            inner_start, inner_end = map(minutes, period["core_hours"].split("-"))
            if not start <= inner_start < inner_end <= end:
                raise ValueError("园内时段超出公园开放时段")
    special = rule.get("core_open_override")
    if special and (not rule.get("partial_close") or not special.get("scope")
                    or date.fromisoformat(special["end"]) < date.fromisoformat(special["start"])):
        raise ValueError("特殊开放公告需要范围及起止日期")
    for field in ("closed_days", "partial_close"):
        if rule.get(field) and rule[field] not in WEEKDAYS:
            raise ValueError(f"{field} 无效")
    if rule.get("partial_close") and not rule.get("note"):
        raise ValueError("部分闭馆应明确适用范围")


def validate_sources(csv_rows, json_rows, raw, intros, rules) -> list[str]:
    errors = []
    records = {row["id"]: row for row in json_rows}
    elements = {f"{r['type']}/{r['id']}": r for r in raw["raw_elements"]}
    ids = set(records)
    if len(records) != 40 or len(records) != len(json_rows):
        errors.append("景点应有 40 个唯一 ID")
    if len(csv_rows) != len(records):
        errors.append("CSV 与 JSON 记录数不同")
    for title, keys in (
        ("CSV", {row.get("id") for row in csv_rows}),
        ("原始坐标", set(raw["targets"])),
        ("简介", set(intros)),
        ("参观规则", set(rules)),
        ("到访交通", set(arrival_references()["places"])),
    ):
        if ids != keys:
            errors.append(f"{title} ID 不一致：{ids ^ keys}")
    for row in csv_rows:
        key = row.get("id")
        reference = records.get(key, {})
        missing = [field for field in REQUIRED if not str(row.get(field) or "").strip()]
        if missing:
            errors.append(f"{key} 缺少 {missing}")
        changed = [name for name in reference.keys() | row.keys() if str(reference.get(name)) != row.get(name)]
        if changed:
            errors.append(f"{key} CSV 与 JSON 不一致：{changed}")
        try:
            lat, lng = float(row["lat"]), float(row["lng"])
            if row["coord_system"] != "WGS-84" or not (39.4 <= lat <= 41.2 and 115.7 <= lng <= 117.6):
                raise ValueError("北京坐标范围或坐标系错误")
            match = raw["targets"][key]["best"]
            if (row["osm_element"] != f"{match['element_type']}/{match['element_id']}"
                    or not math.isclose(lat, match["lat"], abs_tol=1e-6)
                    or not math.isclose(lng, match["lon"], abs_tol=1e-6)):
                raise ValueError("坐标或要素与 OSM 快照不一致")
            if int(row["ticket_price_cny"]) < 0 or int(row["recommended_duration_min"]) <= 0:
                raise ValueError("票价或游览时长错误")
            if row["indoor"] not in {"室内", "室外", "半室内"}:
                raise ValueError("室内外属性错误")
            if not all(intros[key].get(field, "").strip() for field in ("intro", "highlights")):
                raise ValueError("缺少简介或看点")
            date.fromisoformat(row["snapshot_date"])
            validate_rule(rules[key])
            location = rules[key].get("location", {})
            selected = elements[location.get("osm", row["osm_element"])]
            tags = selected.get("tags", {})
            if tags.get("public_transport") or tags.get("type") == "route" or tags.get("highway") == "bus_stop":
                raise ValueError("景点定位匹配到了交通设施")
            if row["category"] == "商业街区" and tags.get("highway") not in {None, "pedestrian", "footway"}:
                raise ValueError("步行街定位误用了机动车道")
            if location:
                center = selected.get("center", selected)
                if (not location["note"] or not math.isclose(location["lat"], center["lat"], abs_tol=1e-6)
                        or not math.isclose(location["lng"], center["lon"], abs_tol=1e-6)):
                    raise ValueError("修订的景点定位与原始要素不一致")
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            errors.append(f"{key}：{exc}")
    return errors


def validate_arrivals(rules: dict) -> list[str]:
    errors = []
    tickets = [term.lower() for rule in rules.values() for item in rule.get("ticket_options", ())
               for term in [item["name"], *item.get("aliases", ())]]
    if len(set(tickets)) != len(tickets):
        errors.append("另选项目的名称和别名须唯一，避免预算重复计费")
    stations = trip_stations()
    if len(STATION_NAMES) != len(stations) or len(rail_stations()) != 8:
        errors.append("车站名称重复或铁路枢纽不全")
    for key, point in stations.items():
        if not (point["name"].endswith("站") and point["kind"] in {"rail", "metro", "bus"}
                and 39.4 <= point["lat"] <= 41.2 and 115.7 <= point["lng"] <= 117.6
                and re.fullmatch(r"https://www\.openstreetmap\.org/node/\d+", point["url"])):
            errors.append(f"{key} 车站类型、坐标或来源有误")
    refs = ((key, ref) for key, main in arrival_references()["places"].items()
            for ref in arrival_choices({"transit": main}))
    stops = set()
    for key, ref in refs:
        stops.add(ref.get("station"))
        gates = {p["name"] for p in rules.get(key, {}).get("access_points", []) if p.get("use") != "out"}
        if ref.get("gate") and ref["gate"] not in gates:
            errors.append(f"{key} 交通参考与入园门区不一致")
        if not (ref.get("station", "").endswith("站") and ref.get("lines") and ref.get("note")):
            errors.append(f"{key} 缺少下车站、线路或到访提示")
        if not ref.get("sources") or any(not url.startswith("https://") or not urlsplit(url).hostname
                                         for url in ref["sources"]):
            errors.append(f"{key} 公共交通缺少来源")
    if stops != set(arrival_references()["stops"]) or len(stations) != len(stops) + len(rail_stations()):
        errors.append("下车站与地图坐标未一一对应")
    return errors


def main() -> int:
    with settings.ATTRACTIONS_CSV.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    records = json.loads(settings.ATTRACTIONS_JSON.read_text(encoding="utf-8"))
    raw = json.loads(settings.OSM_RAW_JSON.read_text(encoding="utf-8"))
    config = json.loads(RULES_PATH.read_text(encoding="utf-8"))
    errors = validate_sources(rows, records, raw, load_intros(), config["places"])
    errors.extend(validate_arrivals(config["places"]))
    if config["reviewed_on"] != settings.SNAPSHOT_DATE:
        errors.append("参观规则与应用的核对日期不一致")
    if errors:
        print("\n".join(errors))
        return 1
    places = load_attractions()
    docs = build_knowledge_docs(places)
    stations = {ref["station"] for r in places for ref in arrival_choices(r)}
    print(f"通过校验：{len(places)} 个景点，{sum(len(r['periods']) for r in places)} 个开放时段，"
          f"{len(stations)} 个下车站，{len(trip_stations())} 个可选起止站，"
          f"{len(docs)} 条知识文档。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
