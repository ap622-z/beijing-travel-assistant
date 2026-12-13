"""Readable, self-contained Markdown and spreadsheet-friendly CSV itineraries."""

from __future__ import annotations

import csv
import io

from src.planner.directions import route_directions
from src.planner.route_planner import RoutePlan, clock, format_minutes, plan_to_dataframe_rows
from src.weather.client import WeatherDay

TIMELINE_HEADERS = ["顺序", "安排", "到达", "离开", "游览/用餐(分)", "交通(分)", "等候(分)", "缓冲(分)", "门票(元)", "预约"]
CSV_HEADERS = [*TIMELINE_HEADERS, "日期", "地点", "票型", "沿途看点", "公共交通参考", "当日时段", "预约方式", "参观提醒", "查路线"]


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


def _weather_line(weather: WeatherDay) -> str:
    summary = " · ".join([
        weather.text,
        weather.temperature_text,
        f"降水概率 {weather.precipitation_text}",
        f"最大风速 {weather.wind_text}",
        weather.risk_label,
    ])
    return summary + "。" + " ".join(weather.advice)


def plan_to_markdown(plan: RoutePlan, weather: WeatherDay | None = None, *, stale: bool = False) -> str:
    """Render a route plan as a self-contained Markdown document."""
    request = plan.request
    lines = [
        f"# 北京一日游行程 · {request.plan_date.isoformat()}",
        "",
        " → ".join(stop.name for stop in plan.attraction_stops),
        "",
        f"- {clock(plan.start_dt)} 从{plan.start_name}出发",
        f"- 可用 {format_minutes(request.duration_min)}，已安排 {format_minutes(plan.used_minutes)}",
        f"- {request.pace}节奏 · {len(plan.attraction_stops)} 个景点" + (" · 室内优先" if request.prefer_indoor else ""),
        f"- 兴趣偏好为{'、'.join(request.interests) or '不限'}，区域为{'、'.join(request.districts) or '不限'}",
        f"- 门票合计 {plan.total_ticket} 元，剩余预算 {plan.leftover_budget} 元",
    ]
    if request.filters:
        lines.append("- 出行要求为" + "、".join(f.label for f in request.filters))
    if weather and weather.day == request.plan_date:
        source = "较早的缓存预报，请复核" if stale else "逐日预报"
        lines.append(f"- 天气（{weather.day.isoformat()}，Open-Meteo {source}）{_weather_line(weather)}")
    lines.extend([
        "", "## 时间轴", "",
        "| " + " | ".join(TIMELINE_HEADERS) + " |",
        "|" + "---|" * len(TIMELINE_HEADERS),
    ])
    rows = plan_to_dataframe_rows(plan)
    for row in rows:
        lines.append("| " + " | ".join(_cell(row[header]) for header in TIMELINE_HEADERS) + " |")
    if rows:
        lines.extend(["", "## 沿途提醒", ""])
        directions = route_directions(plan)
        for stop, row in zip(plan.stops, rows):
            place = stop.attraction
            if leg := directions.get(stop.order):
                lines.append(f"- {leg.description}　[百度地图{leg.label} ↗]({leg.url})")
            if stop.is_return:
                lines.append(f"- **{clock(stop.arrival)} {stop.name}**　返程约 {format_minutes(stop.travel_minutes)}。")
                continue
            if stop.is_meal:
                lines.append(f"- **{clock(stop.arrival)} 午餐**　在{row['地点']}休息 {stop.visit_minutes} 分钟。")
                continue
            link = place.get("source_urls", "").split(";")[0]
            title = f"[{stop.name}]({link})" if link.startswith("https://") else stop.name
            ticket = f" · {stop.ticket_kind} {stop.ticket} 元" if stop.ticket_kind else ""
            lines.append(f"- **{title}**　{row['地点']} · {row['当日时段']} · {row['预约']}{ticket}")
            if stop.sights:
                lines.append(f"  - 看点　{stop.sights}")
            if stop.transit:
                lines.append(f"  - [公共交通参考]({stop.transit_ref['sources'][0]})　{stop.transit}")
            if stop.booking:
                lines.append(f"  - [预约指引]({place['booking']['url']})　{stop.booking}")
            if row["参观提醒"]:
                lines.append(f"  - {row['参观提醒']}。")
    if plan.notes:
        lines.extend(["", "## 安排说明", ""])
        lines.extend(f"- {note}" for note in plan.notes)
    return "\n".join(lines) + "\n"


def plan_to_csv(plan: RoutePlan) -> str:
    """Write a UTF-8 BOM so that Excel for Windows opens Chinese labels correctly."""
    buffer = io.StringIO(newline="")
    writer = csv.DictWriter(buffer, fieldnames=CSV_HEADERS)
    writer.writeheader()
    directions = route_directions(plan)
    for stop, row in zip(plan.stops, plan_to_dataframe_rows(plan)):
        if leg := directions.get(stop.order):
            row["查路线"] = leg.url
        writer.writerow(row)
    return "\ufeff" + buffer.getvalue()
