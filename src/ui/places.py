"""Display metadata shared by the route cards, map, graph and sources."""

from __future__ import annotations

import json
from functools import lru_cache
from html import escape
from typing import TYPE_CHECKING
from urllib.parse import urlencode, urlsplit

from config import settings

if TYPE_CHECKING:
    from src.planner.directions import Directions
    from src.planner.route_planner import RouteStop

PHOTOS = {"tower": "tower.jpg", "tiantan": "temple.jpg", "yiheyuan": "lake.jpg", "badaling": "wall.jpg"}
BOOKING = {"必须": "须预约", "建议": "建议预约", "否": "免预约"}
SITE_LABELS = {
    "www.openstreetmap.org": "地图坐标",
    "www.visitbeijing.com.cn": "北京旅游网",
    "s.visitbeijing.com.cn": "北京旅游网",
    "www.beijing.gov.cn": "北京市政府",
    "english.beijing.gov.cn": "北京市政府英文网",
    "www.bjsubway.com": "北京地铁",
    "gygl.beijing.gov.cn": "北京市公园管理中心",
    "whlyj.beijing.gov.cn": "北京市文旅局",
    "english.visitbeijing.com.cn": "北京旅游网英文版",
    "jtgl.beijing.gov.cn": "北京交管局",
    "gzw.beijing.gov.cn": "北京市国资委",
    "english.beijing.gov.cn": "北京市政府",
    "www.dpm.org.cn": "故宫博物院",
    "intl.dpm.org.cn": "故宫参观指南",
    "www.chnmuseum.cn": "中国国家博物馆",
    "pcticket.chnmuseum.cn": "国博预约",
    "www.pgm.org.cn": "恭王府博物馆",
    "www.namoc.cn": "中国美术馆",
    "tamgw.beijing.gov.cn": "天安门管委会",
    "xinwen.bjd.com.cn": "北京日报",
    "www.mutianyugreatwall.com": "慕田峪长城",
    "me.mutianyugreatwall.com": "慕田峪购票须知",
    "www.bjp.org.cn": "北京天文馆",
    "www.capitalmuseum.org.cn": "首都博物馆",
}


@lru_cache(maxsize=1)
def photos() -> dict:
    return json.loads((settings.ROOT / "assets" / "photo_credits.json").read_text(encoding="utf-8"))


def photo_filename(key: str) -> str:
    if key not in photos():
        return PHOTOS["tower"]
    return PHOTOS.get(key, f"places/{key}.jpg")


def photo_path(key: str) -> str:
    return "app/static/" + photo_filename(key)


def photo_credit(key: str) -> str:
    entry = photos()[key]
    license_name = escape(entry["license"])
    if entry["license_url"]:
        license_name = f'<a href="{escape(entry["license_url"])}" target="_blank" rel="noopener">{license_name}</a>'
    return (
        f'<li><a href="{escape(entry["source"])}" target="_blank" rel="noopener">{escape(entry["place"])} ↗</a>'
        f' · {escape(entry["author"])} · {license_name}</li>'
    )


def booking_label(value: str) -> str:
    return BOOKING.get(value, value or "请核实预约")


def price_label(amount: int) -> str:
    return f"¥{amount}" if amount else "免费"


def map_marker(name: str, lat: float, lng: float) -> str:
    """The provider accepts WGS-84 markers in longitude, latitude order."""
    args = {"position": f"{lng:.6f},{lat:.6f}", "name": name, "coordinate": "wgs84", "src": "beijing-trip"}
    return "https://uri.amap.com/marker?" + urlencode(args, safe=",")


def direction_link(directions: Directions | None) -> str:
    if not directions:
        return ""
    title = f"用百度地图{directions.label}路线 · {escape(directions.description)}"
    return (f'<a class="leg-link" target="_blank" rel="noopener noreferrer" '
            f'href="{escape(directions.url)}" title="{title}" aria-label="{title}">{directions.label} ↗</a>')


def stop_links(stop: RouteStop) -> str:
    """Separate physical gates from approximate site centres and meeting points."""
    entry, exit_point = stop.entry, stop.exit
    if not entry:
        return ""

    def link(point, label: str) -> str:
        name = stop.name + (" · " + point.name if point.name else "")
        url = escape(map_marker(name, *point.coords))
        return (f'<a href="{url}" target="_blank" rel="noopener noreferrer" '
                f'title="在高德地图查看{escape(name)}">{escape(label)} ↗</a>')

    if not entry.name:
        body = link(entry, "景点位置参考")
    elif exit_point and exit_point != entry:
        start = entry.name + ("附近" if entry.use == "meet" else "进")
        end = exit_point.name + ("附近" if exit_point.use == "meet" else "出")
        body = link(entry, start) + " → " + link(exit_point, end)
    else:
        body = link(entry, stop.access)
    return f'<div class="gate-links"><span>高德地图</span>{body}</div>'


def weekday(day) -> str:
    return "周" + "一二三四五六日"[day.weekday()]


def month_day(day) -> str:
    return f"{day.month}月{day.day}日 {weekday(day)}"


def source_links(urls: str, *, limit: int = 3) -> str:
    links = []
    for url in urls.split(";"):
        host = urlsplit(url).hostname
        if not host or not url.startswith(("http://", "https://")):
            continue
        label = SITE_LABELS.get(host, host.removeprefix("www."))
        if any(f">{label} " in tag for tag in links):
            label += f" {len(links) + 1}"
        links.append(f'<a href="{escape(url, quote=True)}" target="_blank" rel="noopener noreferrer">{escape(label)} ↗</a>')
    return '<span class="link-set">' + "".join(links[:limit]) + "</span>"
