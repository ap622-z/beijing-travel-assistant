"""An offline, printable day pass built only when the user downloads it."""

from __future__ import annotations

from base64 import b64encode
from functools import lru_cache
from html import escape
from pathlib import Path

from config import settings
from src.planner.route_planner import RoutePlan, RouteStop, clock, format_distance, format_minutes, visit_tips
from src.planner.directions import Directions, route_directions
from src.planner.trip_file import trip_marker
from src.ui.places import (
    booking_label, direction_link, month_day, photo_credit, photo_filename, photos, price_label, source_links, stop_links,
)
from src.weather.client import WeatherDay

STYLE = Path(__file__).with_name("components") / "itinerary.css"


@lru_cache(maxsize=42)
def _inline_photo(key: str) -> str:
    file = settings.ROOT / "static" / photo_filename(key)
    return "data:image/jpeg;base64," + b64encode(file.read_bytes()).decode("ascii")


def _transfer(stop: RouteStop, directions: Directions | None) -> str:
    parts = []
    if stop.buffer_minutes:
        parts.append(f"缓冲 {stop.buffer_minutes} 分")
    if stop.travel_minutes:
        parts.append(f"路上约 {stop.travel_minutes} 分（直线 {format_distance(stop.distance_km)}）")
    if stop.wait_minutes:
        parts.append(f"等候 {stop.wait_minutes} 分")
    if directions:
        parts.append(direction_link(directions))
    return '<p class="transfer">' + " · ".join(parts) + "</p>" if parts else ""


def _station(stop: RouteStop, number: int) -> str:
    place = stop.attraction
    period = f"{clock(stop.arrival)} – {clock(stop.departure)}"
    address = escape(place.get("address", ""))
    if stop.access:
        address += f' · <b>{escape(stop.access.rstrip("。"))}</b>'
    if stop.is_meal:
        return (
            f'<aside><b>{period}</b>　午餐与休息'
            f'<small>{address} · 餐费另计</small></aside>'
        )
    required = place.get("reservation_required")
    reservation = booking_label(required)
    accent = "important" if required == "必须" else ""
    tip = visit_tips(stop)
    note = f'<p class="note">{escape(tip)}。</p>' if tip else ""
    if stop.booking:
        url = escape(place["booking"]["url"], quote=True)
        note += (f'<p class="booking"><strong>预约</strong>　{escape(stop.booking)}。'
                 f' <a href="{url}" target="_blank" rel="noopener noreferrer">官方指引 ↗</a></p>')
    hours = escape(place.get("visit_hours") or place.get("open_hours", ""))
    sights = f'<p class="sights"><b>看点</b>　{escape(stop.sights)}</p>' if stop.sights else ""
    transit = ""
    if stop.transit:
        link = escape(stop.transit_ref["sources"][0], quote=True)
        transit = (f'<p class="address"><a href="{link}" target="_blank" rel="noopener noreferrer">'
                   f'公共交通参考 ↗</a>　{escape(stop.transit)}</p>')
    return (
        f'<article id="stop-{number}"><span class="no">{number}</span>'
        f'<img src="{_inline_photo(place["id"])}" alt="">'
        f'<time>{period}</time><h2>{escape(stop.name)}</h2>'
        f'<div class="tags"><span>{format_minutes(stop.visit_minutes)}</span>'
        f'<span>{escape(stop.ticket_kind)} {price_label(stop.ticket)}</span><span class="{accent}">{escape(reservation)}</span></div>'
        f'{sights}<p class="address">{address}</p>{transit}{stop_links(stop)}<p class="hours">开放　{hours}</p>{note}'
        f'<details><summary>核实参观信息</summary>{source_links(place.get("source_urls", ""))}</details></article>'
    )


def _reminders(plan: RoutePlan, weather: WeatherDay | None, stale: bool) -> str:
    rows = []
    for code, label in (("必须", "须预约"), ("建议", "建议预约")):
        names = [s.name for s in plan.attraction_stops if s.attraction.get("reservation_required") == code]
        if names:
            rows.append(f'<p><b>{label}</b>{escape("、".join(names))}</p>')
    if weather and weather.day == plan.request.plan_date:
        source = "较早预报" if stale else "天气预报"
        rows.append(
            f'<p><b>{source}</b>{escape(weather.text)}　{escape(weather.temperature_text)}'
            f'　降水 {escape(weather.precipitation_text)}</p>'
            f'<small>{escape(" ".join(weather.advice))}　Open-Meteo · 保存时的预报，请出发前复核</small>'
        )
    return '<section class="reminders">' + "".join(rows) + "</section>" if rows else ""


def itinerary_html(plan: RoutePlan, weather: WeatherDay | None = None, *, stale: bool = False) -> str:
    """Embed text and photos. Only explicitly followed source links need a network."""
    stops = plan.attraction_stops
    if not stops:
        raise ValueError("行程中还没有可导出的景点。")
    keys = [stop.attraction["id"] for stop in stops]
    date = plan.request.plan_date
    start, end = clock(plan.start_dt), clock(plan.stops[-1].departure)
    title = f"{month_day(date)} · 北京一日游"
    sections = []
    count = 0
    directions = route_directions(plan)
    for stop in plan.stops:
        sections.append(_transfer(stop, directions.get(stop.order)))
        if stop.is_return:
            continue
        count += int(not stop.is_meal)
        sections.append(_station(stop, count))
    jumps = "".join(
        f'<a href="#stop-{i}">{i}　{escape(stop.name)}</a>' for i, stop in enumerate(stops, 1)
    )
    ending = plan.return_stop.name if plan.return_stop else f"在{stops[-1].name}附近结束，未计返程"
    credits = "".join(photo_credit(k) for k in dict.fromkeys(keys) if k in photos())
    notes = "".join(f"<li>{escape(note)}</li>" for note in plan.notes)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="beijing-itinerary" content="{trip_marker(plan)}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title} · 漫游北京</title>
<style>{STYLE.read_text(encoding="utf-8")}</style>
</head>
<body id="top"><main>
<header>
<img src="{_inline_photo(keys[0])}" alt="">
<div class="brand"><i>京</i>漫游北京　/　{date.year} 年</div>
<h1>{title}</h1>
<div class="stats"><strong>{start} – {end}</strong><span>{len(stops)} 处景点</span>
<span>门票 {price_label(plan.total_ticket)} / 人</span></div>
</header>
<nav aria-label="跳转至景点">{jumps}</nav>
{_reminders(plan, weather, stale)}
<section class="journey">
<p class="edge"><b>{start}</b>　从{escape(plan.start_name)}出发</p>
{"".join(sections)}
<p class="edge end"><b>{end}</b>　{escape(ending)}</p>
</section>
<footer>
<p>想继续调整这条路线，可在漫游北京的路线规划页选择“从文件继续”，打开这份原文件。</p>
<p>行程约 {format_minutes(plan.used_minutes)}。交通时间为估算，门票以普通成人入场计。参观规则核对至 {settings.SNAPSHOT_DATE}，请在出发前确认预约及临时安排。</p>
<details><summary>估算说明与照片来源</summary><ul>{notes}</ul>
<p>本页内容可离线查看，外部链接需要联网。景点照片来自 Wikimedia Commons，按版面裁切显示。地图位置来自 OpenStreetMap 贡献者。</p>
<ul>{credits}</ul></details>
<a class="back" href="#top">回到顶部 ↑</a>
</footer>
</main></body>
</html>
"""
