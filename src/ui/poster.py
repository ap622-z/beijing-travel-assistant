"""Produce a phone-sized, self-contained itinerary image on demand."""

from __future__ import annotations

import io
import json
import os
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps
from PIL.PngImagePlugin import PngInfo

from config import settings
from src.planner.route_planner import RoutePlan, RouteStop, clock
from src.planner.trip_file import trip_marker
from src.transit import transit_label
from src.ui.places import booking_label, photo_filename, photos, price_label, weekday
from src.weather.client import WeatherDay

WIDTH = 1080
PAPER, INK, MUTED = "#f8f6ef", "#132f2c", "#526964"
JADE, SEAL, OCHRE = "#155f55", "#ab3925", "#805722"
LINE = "#dce4dd"
WINDOWS = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
NOTO = Path("/usr/share/fonts/opentype/noto")
MAC = Path("/System/Library/Fonts")


@lru_cache(maxsize=1)
def font_pair() -> tuple[Path, Path] | None:
    for regular, bold in (
        (WINDOWS / "msyh.ttc", WINDOWS / "msyhbd.ttc"),
        (NOTO / "NotoSansCJK-Regular.ttc", NOTO / "NotoSansCJK-Bold.ttc"),
        (MAC / "PingFang.ttc", MAC / "PingFang.ttc"),
        (WINDOWS / "simhei.ttf", WINDOWS / "simhei.ttf"),
    ):
        if regular.is_file() and bold.is_file():
            return regular, bold
    return None


@lru_cache(maxsize=40)
def _font(size: int, bold: bool = False):
    pair = font_pair()
    if not pair:
        raise RuntimeError("导出长图需要中文字体。")
    path = pair[int(bold)]
    index = 2 if path.parent == NOTO else 0
    return ImageFont.truetype(str(path), size, index=index)


def _put(draw, left, middle, text, size, color=INK, *, bold=False, anchor="lm", width=0):
    font = _font(size, bold)
    if width and (length := font.getlength(text)) > width:
        font = _font(max(22, int(size * width / length)), bold)
    draw.text((left, middle), text, font=font, fill=color, anchor=anchor)


def _wrap(value: str, width: int, size: int) -> list[str]:
    """Keep clock values, prices and common punctuation on one line."""
    font = _font(size)
    if font.getlength(value) <= width:
        return [value]
    rows, line = [], ""
    for word in re.findall(r"(?:[0-9A-Za-z.:/%–¥-]+|.)[，。；！、）】》]?", value):
        if line and font.getlength(line + word) > width:
            rows.append(line.rstrip())
            line = ""
        line += word if line else word.lstrip()
    return [*rows, line.rstrip()]


def _picture(key: str, size: tuple[int, int]) -> Image.Image:
    with Image.open(settings.ROOT / "static" / photo_filename(key)) as source:
        return ImageOps.fit(source.convert("RGB"), size, method=Image.Resampling.LANCZOS)


def _duration(minutes: int) -> str:
    hours, rest = divmod(minutes, 60)
    return (f"{hours}小时" if hours else "") + (f"{rest}分" if rest else "")


def _heading(plan: RoutePlan, weather: WeatherDay | None) -> Image.Image:
    day = plan.request.plan_date
    cover = _picture(plan.attraction_stops[0].attraction["id"], (WIDTH, 410))
    shade = Image.linear_gradient("L").resize(cover.size).point(lambda n: 63 + (n / 255) ** 1.7 * 156)
    cover.paste("#061f1f", (0, 0, *cover.size), shade)
    draw = ImageDraw.Draw(cover)
    draw.rounded_rectangle((52, 47, 118, 113), radius=14, fill=SEAL)
    draw.rounded_rectangle((57, 52, 113, 108), radius=11, outline="#ffdfbd", width=2)
    _put(draw, 85, 78, "京", 42, "white", anchor="mm", bold=True)
    _put(draw, 138, 78, "漫游北京", 37, "white", bold=True)
    stamp = f"{day.year}.{day.month:02d}.{day.day:02d}  {weekday(day)}"
    _put(draw, 1023, 78, stamp, 35, "white", bold=True, anchor="rm")
    names = [s.name for s in plan.attraction_stops]
    title = " · ".join(names)
    if len(names) > 2:
        title = f"从{names[0]}到{names[-1]}"
    _put(draw, 53, 246, title, 72, "white", bold=True, width=972)
    schedule = f"{clock(plan.start_dt)} – {clock(plan.stops[-1].departure)}"
    status = "含返程" if plan.return_stop else "末站结束"
    _put(draw, 57, 342, f"{schedule}　·　{_duration(plan.used_minutes)}　·　{status}", 36, "#fffaf0")
    canvas = Image.new("RGB", (WIDTH, 410 + 128), PAPER)
    canvas.paste(cover)
    draw = ImageDraw.Draw(canvas)
    text = f"{len(names)} 处景点　·　成人门票 {price_label(plan.total_ticket)}"
    if weather and weather.day == day:
        right = f"{weather.text}　{weather.temperature_text}　降水 {weather.precipitation_text}"
    else:
        right = "含午餐时间" if plan.meal_stop else "未计午餐时间"
    _put(draw, 54, 473, text, 36, JADE, bold=True, width=532)
    _put(draw, 1026, 473, right, 32, MUTED, anchor="rm", width=424)
    draw.line((52, 534, WIDTH - 52, 534), fill=LINE, width=3)
    return canvas


def _line(height: int, *, start: bool = False, end: bool = False) -> Image.Image:
    block = Image.new("RGB", (WIDTH, height), PAPER)
    draw = ImageDraw.Draw(block)
    draw.line((73, height // 2 if start else 0, 73, height // 2 if end else height), fill="#9dbcb2", width=4)
    return block


def _checkpoint(label: str, *, start: bool = False) -> Image.Image:
    block = _line(112, start=start, end=not start)
    draw = ImageDraw.Draw(block)
    draw.ellipse((55, 38, 91, 74), fill=PAPER, outline=JADE, width=8)
    _put(draw, 130, 56, label, 38, bold=True, width=900)
    return block


def _transfer(stop: RouteStop) -> Image.Image | None:
    parts = []
    for minutes, label in ((stop.buffer_minutes, "缓冲"), (stop.travel_minutes, "路上约"), (stop.wait_minutes, "等候")):
        if minutes:
            parts.append(f"{label} {_duration(minutes)}")
    if not parts:
        return None
    block = _line(72)
    _put(ImageDraw.Draw(block), 132, 35, "　·　".join(parts), 30, MUTED, width=875)
    return block


def _meal(stop: RouteStop) -> Image.Image:
    block = _line(102)
    draw = ImageDraw.Draw(block)
    draw.ellipse((62, 40, 84, 62), fill="#c58e45")
    draw.rounded_rectangle((128, 5, 1030, 97), radius=20, fill="#f4e8d3")
    text = f"{clock(stop.arrival)} – {clock(stop.departure)}　午餐休息　{stop.attraction['address']}"
    _put(draw, 160, 51, text, 32, OCHRE, bold=True, width=840)
    return block


def _rows(stop: RouteStop) -> list[tuple[str, str]]:
    place = stop.attraction
    rows = []
    if stop.sights:
        rows.append(("看点", stop.sights))
    if stop.access and "地铁" not in stop.access:
        rows.append(("到访", stop.access.rstrip("。")))
    else:
        rows.append(("地址", place["address"]))
    if via := transit_label(place, stop.entry.name if stop.entry else ""):
        gate = stop.transit_ref.get("gate")
        if gate and stop.entry and stop.entry.name != gate:
            via += f"（近{gate}）"
        rows.append(("交通", via))
    if window := place.get("entry_window"):
        rows.append(("入场", f"指定时段 {window}，请按预约时间入场"))
    if place.get("reservation_required") == "必须" and (booking := place.get("booking")):
        rows.append(("预约", booking["channel"]))
    if stop.extra:
        rows.append(("费用", stop.extra.explanation))
    if place.get("partial_today"):
        rows.append(("提醒", (place.get("core_label") or "部分区域") + "通常关闭，开放以现场为准"))
    else:
        for warning in stop.warnings:
            if re.search(r"停止入场|逛外围|持票|有效预约|先去.*区", warning):
                rows.append(("提醒", warning.rstrip("。")))
    wrapped = []
    for label, value in rows:
        for index, line in enumerate(_wrap(value, 730, 32)):
            wrapped.append((label if not index else "", line))
    return wrapped


def _card(stop: RouteStop, number: int) -> Image.Image:
    rows = _rows(stop)
    block = _line(294 + len(rows) * 51)
    draw = ImageDraw.Draw(block)
    draw.rounded_rectangle((126, 6, WIDTH - 48, block.height - 6), radius=31, fill="white", outline=LINE, width=2)
    draw.ellipse((38, 31, 108, 101), fill=SEAL, outline=PAPER, width=4)
    _put(draw, 73, 64, str(number), 34, "white", bold=True, anchor="mm")
    title = f"{clock(stop.arrival)} – {clock(stop.departure)}   ·   {_duration(stop.visit_minutes)}"
    _put(draw, 164, 65, title, 34, JADE, bold=True)
    _put(draw, 162, 136, stop.name, 48, bold=True, width=590)
    ticket = (stop.ticket_kind + " " + price_label(stop.ticket)).strip()
    booking = booking_label(stop.attraction["reservation_required"])
    _put(draw, 164, 209, f"{ticket}　·　{booking}", 32, SEAL, width=590)
    picture = _picture(stop.attraction["id"], (212, 181))
    mask = Image.new("L", picture.size)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, picture.width - 1, picture.height - 1), radius=20, fill=255)
    block.paste(picture, (780, 43), mask)
    draw.line((163, 254, 995, 254), width=2, fill=LINE)
    for n, (label, value) in enumerate(rows):
        y = 300 + n * 51
        _put(draw, 165, y, label, 29, OCHRE if label == "提醒" else JADE, bold=True)
        _put(draw, 258, y, value, 32, INK, width=732)
    return block


def _footer(credits: dict, weather: bool, station_note: str = "") -> Image.Image:
    caption = "按已选成人门票估算，不含其他项目、交通和餐费。"
    info = "请核实当天的开放、预约及交通安排。"
    if weather:
        info += "　预报来自 Open-Meteo。"
    lines = ["照片经裁切展示，来源 Wikimedia Commons，原图与许可链接见图片信息。"]
    if station_note:
        lines[:0] = _wrap(station_note, WIDTH - 108, 23)
    for x in credits.values():
        lines.append(f"{x['place']}　/　{x['author']} · {x['license']}")
    block = Image.new("RGB", (WIDTH, 194 + len(lines) * 34), "#e7eee7")
    draw = ImageDraw.Draw(block)
    _put(draw, 54, 53, caption, 31, bold=True)
    _put(draw, 54, 104, info, 28, MUTED)
    for i, line in enumerate(lines):
        _put(draw, 54, 158 + i * 34, line, 23, MUTED)
    return block


def itinerary_png(plan: RoutePlan, weather: WeatherDay | None = None) -> bytes:
    """Render only the shareable parts of the saved trip, never budget or chat history."""
    if not plan.attraction_stops:
        raise ValueError("没有可导出的行程")
    if weather and weather.day != plan.request.plan_date:
        weather = None
    blocks = [_heading(plan, weather), _checkpoint(f"{clock(plan.start_dt)}　从{plan.start_name}出发", start=True)]
    credits = {}
    number = 0
    for stop in plan.stops:
        if movement := _transfer(stop):
            blocks.append(movement)
        if stop.is_return:
            continue
        if stop.is_meal:
            blocks.append(_meal(stop))
            continue
        key = stop.attraction["id"]
        if credit := photos().get(key):
            credits[key] = credit
        number += 1
        blocks.append(_card(stop, number))
    finish = plan.return_stop.name if plan.return_stop else f"在{plan.attraction_stops[-1].name}结束"
    blocks.append(_checkpoint(f"{clock(plan.stops[-1].departure)}　{finish}"))
    blocks.append(_footer(credits, bool(weather), plan.station_note))
    poster = Image.new("RGB", (WIDTH, sum(block.height for block in blocks)), PAPER)
    top = 0
    for block in blocks:
        poster.paste(block, (0, top))
        top += block.height
        block.close()
    meta = PngInfo()
    meta.add_text("Beijing itinerary", trip_marker(plan))
    meta.add_itxt("Photo credits", json.dumps(credits, ensure_ascii=False))
    output = io.BytesIO()
    poster.save(output, format="PNG", pnginfo=meta, compress_level=4)
    return output.getvalue()
